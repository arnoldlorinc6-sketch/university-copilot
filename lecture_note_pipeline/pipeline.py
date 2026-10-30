from dataclasses import dataclass
from pathlib import Path

from .annotation import annotate_pdf
from .alignment import align, review_markdown as alignment_review
from .config import PipelineConfig
from .errors import InputError
from .models import StageUsage, UsageDocument
from .notes import extract_notes, review_markdown as notes_review
from .slides import extract_slides
from .storage import write_json
from .transcription import AudioTools, transcribe_audio
from .providers import build_reasoning_provider, provider_name


@dataclass(frozen=True)
class RunOptions:
    force_transcribe: bool = False
    force_align: bool = False
    force_notes: bool = False
    force_all: bool = False


class LectureNotePipeline:
    def __init__(self, config: PipelineConfig, *, transcriber=None, structured_adapter=None,
                 audio_tools: AudioTools | None = None):
        self.config = config
        if transcriber is None:
            from ai_runtime.execution import RoutedTranscriber
            transcriber = RoutedTranscriber()
        self.transcriber = transcriber
        self.structured_adapter = structured_adapter or build_reasoning_provider(config.reasoning)
        self.audio_tools = audio_tools or AudioTools(config=config.ffmpeg)

    def annotate(self, slides_path, notes_path, output_dir):
        return annotate_pdf(slides_path, notes_path, output_dir, self.config.annotation)

    def run(self, slides_path, audio_paths, output_dir, options: RunOptions = RunOptions(), progress=None):
        def report(stage, cached=None):
            if cached is True and hasattr(self.structured_adapter, 'stage_cached'):
                self.structured_adapter.stage_cached(stage)
            if progress is not None:
                progress(stage, cached)
        output = Path(output_dir)
        if output.exists() and not output.is_dir():
            raise InputError("Output path exists and is not a directory.")
        output.mkdir(parents=True, exist_ok=True)
        paths = {
            "slides": output / "slides.json",
            "transcript": output / "transcript.json",
            "alignment": output / "alignment.json",
            "alignment_review": output / "alignment_review.md",
            "notes": output / "notes.json",
            "notes_review": output / "notes_review.md",
            "usage": output / "usage.json",
        }
        try:
            usage = UsageDocument.model_validate_json(paths["usage"].read_text(encoding="utf-8"))
        except Exception:
            usage = UsageDocument(
                transcription=StageUsage(model=self.config.transcription.model, provider="openai_api"),
                alignment=StageUsage(model=self.config.alignment.model,
                                     provider=provider_name(self.structured_adapter)),
                notes=StageUsage(model=self.config.notes.model,
                                 provider=provider_name(self.structured_adapter)),
            )
        write_json(paths["usage"], usage)

        report("preparing_slides")
        slides, slides_cached = extract_slides(slides_path, paths["slides"], self.config.slides,
                                               force=options.force_all)
        report("preparing_slides", slides_cached)
        report("transcribing_recording")
        transcript, transcript_cached, transcript_usage = transcribe_audio(audio_paths, slides,
            paths["transcript"], self.config.transcription, self.transcriber, tools=self.audio_tools,
            force=options.force_all or options.force_transcribe, debug_dir=output / "debug_windows")
        usage.transcription = (usage.transcription.model_copy(update={"cache_hit": True}) if transcript_cached
            else StageUsage(model=self.config.transcription.model,
                provider=str(transcript_usage.get('provider') or 'openai_api'),
                request_count=int(transcript_usage.get("request_count", 0)),
                input_tokens=int(transcript_usage.get("input_tokens", 0)),
                output_tokens=int(transcript_usage.get("output_tokens", 0)),
                total_tokens=int(transcript_usage.get("total_tokens", 0)),
                audio_duration_s=transcript.audio_duration_s, cache_hit=False))
        write_json(paths["usage"], usage)
        report("transcribing_recording", transcript_cached)

        report("aligning_lecture")
        alignment, alignment_cached, alignment_usage = align(slides, transcript, paths["alignment"],
            self.config.alignment, self.structured_adapter, force=options.force_all or options.force_align,
            visual_config=self.config.visual_alignment, pdf_path=slides_path, progress=progress)
        paths["alignment_review"].write_text(alignment_review(alignment, transcript), encoding="utf-8")
        usage.alignment = (usage.alignment.model_copy(update={"cache_hit": True}) if alignment_cached
            else StageUsage(model=self.config.alignment.model,
                provider=str(alignment_usage.get("provider") or provider_name(self.structured_adapter)),
                providers_used=list(alignment_usage.get("providers_used", [])),
                fallback_used=bool(alignment_usage.get("fallback_used", False)),
                request_count=int(alignment_usage.get("request_count", 0)),
                input_tokens=int(alignment_usage.get("input_tokens", 0)),
                output_tokens=int(alignment_usage.get("output_tokens", 0)),
                reasoning_tokens=int(alignment_usage.get("reasoning_tokens", 0)),
                total_tokens=int(alignment_usage.get("total_tokens", 0)),
                latency_s=float(alignment_usage.get("latency_s", 0)),
                request_latencies_s=list(alignment_usage.get("request_latencies_s", [])),
                multimodal=False, cache_hit=False))
        visual_usage = alignment_usage.get("visual_fallback", {})
        usage.visual_alignment = StageUsage(model=self.config.visual_alignment.model,
            provider=str(visual_usage.get("provider") or provider_name(self.structured_adapter)),
            providers_used=list(visual_usage.get("providers_used", [])),
            fallback_used=bool(visual_usage.get("fallback_used", False)),
            request_count=int(visual_usage.get("request_count", 0)),
            input_tokens=int(visual_usage.get("input_tokens", 0)),
            output_tokens=int(visual_usage.get("output_tokens", 0)),
            reasoning_tokens=int(visual_usage.get("reasoning_tokens", 0)),
            total_tokens=int(visual_usage.get("total_tokens", 0)),
            latency_s=float(visual_usage.get("latency_s", 0)),
            request_latencies_s=list(visual_usage.get("request_latencies_s", [])),
            multimodal=True,
            cache_hit=bool(visual_usage.get("cache_hit", False)),
            rendered_slides_inspected=int(visual_usage.get("rendered_slides_inspected", 0)))
        write_json(paths["usage"], usage)
        report("aligning_lecture", alignment_cached)

        report("extracting_notes")
        notes, notes_cached, notes_usage = extract_notes(slides, transcript, alignment, paths["notes"],
            self.config.notes, self.structured_adapter, force=options.force_all or options.force_notes)
        paths["notes_review"].write_text(notes_review(notes), encoding="utf-8")
        usage.notes = (usage.notes.model_copy(update={"cache_hit": True}) if notes_cached
            else StageUsage(model=self.config.notes.model,
                provider=str(notes_usage.get("provider") or provider_name(self.structured_adapter)),
                providers_used=list(notes_usage.get("providers_used", [])),
                fallback_used=bool(notes_usage.get("fallback_used", False)),
                request_count=int(notes_usage.get("request_count", 0)),
                input_tokens=int(notes_usage.get("input_tokens", 0)),
                output_tokens=int(notes_usage.get("output_tokens", 0)),
                reasoning_tokens=int(notes_usage.get("reasoning_tokens", 0)),
                total_tokens=int(notes_usage.get("total_tokens", 0)),
                latency_s=float(notes_usage.get("latency_s", 0)),
                request_latencies_s=list(notes_usage.get("request_latencies_s", [])),
                multimodal=False, cache_hit=False))
        write_json(paths["usage"], usage)
        report("extracting_notes", notes_cached)
        return paths
