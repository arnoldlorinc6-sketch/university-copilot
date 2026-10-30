from dataclasses import asdict, dataclass
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from .config import FFmpegConfig, TranscriptionConfig
from .errors import AudioToolError, InputError, TranscriptionError
from .executables import discover_ffmpeg
from .models import SlidesDocument, TranscriptDocument, TranscriptSegment
from .slides import glossary
from .storage import file_sha256, fingerprint, read_cached, write_json


POLICY_VERSION = "transcription-v1"


@dataclass(frozen=True)
class AudioInfo:
    path: Path
    duration_s: float
    sha256: str


@dataclass(frozen=True)
class AudioWindow:
    source: AudioInfo
    window_index: int
    local_start_s: float
    local_end_s: float
    global_start_s: float
    global_end_s: float


class AudioTools:
    def __init__(self, ffmpeg: str | None = None, ffprobe: str | None = None,
                 config: FFmpegConfig | None = None):
        if ffmpeg is None or ffprobe is None:
            found = discover_ffmpeg(config or FFmpegConfig())
            ffmpeg, ffprobe = found.ffmpeg, found.ffprobe
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe

    def probe(self, path: Path) -> float:
        try:
            result = subprocess.run([self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                "-of", "json", str(path)], capture_output=True, text=True, timeout=30, check=False)
            duration = float(json.loads(result.stdout)["format"]["duration"])
            if result.returncode or duration <= 0:
                raise ValueError()
            return duration
        except AudioToolError:
            raise
        except Exception:
            raise AudioToolError(f"Audio file could not be decoded: {path.name}") from None

    def extract(self, source: Path, start_s: float, duration_s: float, destination: Path) -> None:
        result = subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{start_s:.3f}", "-t", f"{duration_s:.3f}", "-i", str(source),
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "libmp3lame", "-b:a", "48k", str(destination)],
            capture_output=True, timeout=120, check=False)
        if result.returncode or not destination.is_file() or destination.stat().st_size == 0:
            raise AudioToolError(f"Audio window could not be decoded: {source.name}")


def inspect_audio(paths, tools: AudioTools) -> list[AudioInfo]:
    if not paths:
        raise InputError("At least one audio file is required.")
    result, seen = [], set()
    for value in paths:
        path = Path(value)
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            raise InputError(f"Audio file was not found: {path.name}") from None
        if not resolved.is_file() or resolved in seen:
            raise InputError("Audio inputs must be distinct files.")
        seen.add(resolved)
        result.append(AudioInfo(resolved, tools.probe(resolved), file_sha256(resolved)))
    return result


def make_windows(audio: list[AudioInfo], window_seconds: float, overlap_seconds: float) -> list[AudioWindow]:
    windows, global_offset = [], 0.0
    for source in audio:
        start, index = 0.0, 0
        while start < source.duration_s:
            end = min(start + window_seconds, source.duration_s)
            windows.append(AudioWindow(source, index, start, end, global_offset + start, global_offset + end))
            if end >= source.duration_s:
                break
            start = end - overlap_seconds
            index += 1
        global_offset += source.duration_s
    return windows


def prompt_for(terms: list[str]) -> str:
    base = ("Magyar nyelvű orvosi egyetemi előadás. Írd le az elhangzott beszédet az eredeti nyelven; "
            "ne fordítsd le és ne egészítsd ki külső tudással.")
    return base if not terms else base + " Várható szakkifejezések: " + ", ".join(terms) + "."


def transcript_fingerprint(audio: list[AudioInfo], config: TranscriptionConfig, terms: list[str]) -> str:
    return fingerprint({"policy": POLICY_VERSION, "audio": [{"name": a.path.name, "sha256": a.sha256,
        "duration_s": round(a.duration_s, 6)} for a in audio], "config": asdict(config), "glossary": terms})


def transcribe_audio(audio_paths, slides: SlidesDocument, output_path: str | Path, config: TranscriptionConfig,
                     adapter, *, tools: AudioTools | None = None, force: bool = False,
                     debug_dir: str | Path | None = None) -> tuple[TranscriptDocument, bool, dict]:
    tools = tools or AudioTools()
    audio = inspect_audio(audio_paths, tools)
    terms = glossary(slides, config.max_glossary_terms)
    stage_fingerprint = transcript_fingerprint(audio, config, terms)
    output = Path(output_path)
    if not force and (cached := read_cached(output, TranscriptDocument, stage_fingerprint)) is not None:
        return cached, True, {}
    if adapter is None:
        from ai_runtime.execution import RoutedTranscriber
        adapter = RoutedTranscriber()
    windows = make_windows(audio, config.window_seconds, config.overlap_seconds)
    segments, usage = [], {"request_count": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
    debug = Path(debug_dir) if debug_dir else output.parent / "debug_windows"
    try:
        with tempfile.TemporaryDirectory(prefix="lecture-note-audio-") as temporary:
            for number, window in enumerate(windows, 1):
                chunk = Path(temporary) / f"window_{number:04d}.mp3"
                tools.extract(window.source.path, window.local_start_s,
                              window.local_end_s - window.local_start_s, chunk)
                text, request_usage = adapter.transcribe(chunk, config.model, config.language, prompt_for(terms))
                if config.retain_debug_windows:
                    debug.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(chunk, debug / chunk.name)
                clean = " ".join(str(text).split())
                segments.append(TranscriptSegment(segment_id=f"seg_{number:04d}",
                    source_audio=window.source.path.name, window_index=window.window_index,
                    local_start_s=window.local_start_s, local_end_s=window.local_end_s,
                    start_s=window.global_start_s, end_s=window.global_end_s, text=clean))
                usage["request_count"] += 1
                for key in ("input_tokens", "output_tokens", "total_tokens"):
                    usage[key] += int(request_usage.get(key, 0) or 0)
    except (AudioToolError, TranscriptionError):
        raise
    except Exception:
        raise TranscriptionError("Audio transcription failed. Completed earlier stages were preserved.") from None
    document = TranscriptDocument(fingerprint=stage_fingerprint, language=config.language,
        transcription_model=config.model, window_seconds=config.window_seconds,
        overlap_seconds=config.overlap_seconds, audio_files=[a.path.name for a in audio],
        audio_duration_s=sum(a.duration_s for a in audio), segments=segments)
    write_json(output, document)
    return document, False, usage
