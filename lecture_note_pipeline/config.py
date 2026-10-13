from dataclasses import asdict, dataclass, fields
from pathlib import Path
import tomllib

from .errors import InputError


@dataclass(frozen=True)
class ReasoningConfig:
    provider: str = "chatgpt_plan"
    model: str = "gpt-5.6-sol"
    allow_api_fallback: bool = False
    connect_timeout_s: float = 20.0
    read_timeout_s: float = 600.0
    max_retries: int = 2


@dataclass(frozen=True)
class TranscriptionConfig:
    model: str = "gpt-transcribe"
    language: str = "hu"
    window_seconds: float = 90.0
    overlap_seconds: float = 2.0
    max_glossary_terms: int = 80
    retain_debug_windows: bool = False


@dataclass(frozen=True)
class AlignmentConfig:
    model: str = "gpt-5.6-sol"
    reasoning_effort: str = "medium"
    chunk_slides: int = 6
    slide_overlap: int = 2
    chunk_segments: int = 9
    segment_overlap: int = 2


@dataclass(frozen=True)
class VisualAlignmentConfig:
    enabled: bool = True
    model: str = "gpt-5.6-sol"
    reasoning_effort: str = "medium"
    dpi: int = 160
    max_same_slide_gap_segments: int = 4
    max_sparse_gap_segments: int = 2
    max_candidates: int = 4
    non_background_ratio: float = 0.01
    retain_debug_renders: bool = False


@dataclass(frozen=True)
class NotesConfig:
    model: str = "gpt-5.6-sol"
    reasoning_effort: str = "medium"
    batch_slides: int = 4


@dataclass(frozen=True)
class SlidesConfig:
    sparse_text_threshold: int = 24


@dataclass(frozen=True)
class FFmpegConfig:
    ffmpeg_path: str = ""
    ffprobe_path: str = ""


@dataclass(frozen=True)
class AnnotationConfig:
    column_ratio: float = 380 / 960
    column_margin: float = 20.0
    header_height: float = 78.0
    box_gap: float = 12.0
    box_padding: float = 12.0
    preferred_body_font_size: float = 11.0
    minimum_body_font_size: float = 6.5
    font_step: float = 0.5
    preview_scale: float = 1.25


@dataclass(frozen=True)
class PipelineConfig:
    reasoning: ReasoningConfig = ReasoningConfig()
    transcription: TranscriptionConfig = TranscriptionConfig()
    alignment: AlignmentConfig = AlignmentConfig()
    visual_alignment: VisualAlignmentConfig = VisualAlignmentConfig()
    notes: NotesConfig = NotesConfig()
    slides: SlidesConfig = SlidesConfig()
    ffmpeg: FFmpegConfig = FFmpegConfig()
    annotation: AnnotationConfig = AnnotationConfig()

    def as_dict(self):
        return asdict(self)


def _section(kind, values):
    if not isinstance(values, dict):
        raise InputError("Configuration sections must be TOML tables.")
    allowed = {field.name for field in fields(kind)}
    if set(values) - allowed:
        raise InputError("Configuration contains an unsupported option.")
    try:
        return kind(**values)
    except (TypeError, ValueError):
        raise InputError("Configuration contains an invalid value.") from None


def load_config(path: str | Path | None = None) -> PipelineConfig:
    if path is None:
        config = PipelineConfig()
    else:
        target = Path(path)
        if not target.is_file():
            raise InputError("Configuration file was not found.")
        try:
            body = tomllib.loads(target.read_text(encoding="utf-8"))
        except Exception:
            raise InputError("Configuration file is not valid TOML.") from None
        allowed = {"reasoning", "transcription", "alignment", "visual_alignment", "notes", "slides", "ffmpeg", "annotation"}
        if set(body) - allowed:
            raise InputError("Configuration contains an unsupported section.")
        config = PipelineConfig(
            reasoning=_section(ReasoningConfig, body.get("reasoning", {})),
            transcription=_section(TranscriptionConfig, body.get("transcription", {})),
            alignment=_section(AlignmentConfig, body.get("alignment", {})),
            visual_alignment=_section(VisualAlignmentConfig, body.get("visual_alignment", {})),
            notes=_section(NotesConfig, body.get("notes", {})),
            slides=_section(SlidesConfig, body.get("slides", {})),
            ffmpeg=_section(FFmpegConfig, body.get("ffmpeg", {})),
            annotation=_section(AnnotationConfig, body.get("annotation", {})),
        )
    if config.transcription.window_seconds <= 0 or not 0 <= config.transcription.overlap_seconds < config.transcription.window_seconds:
        raise InputError("Audio overlap must be non-negative and shorter than the window.")
    if config.transcription.max_glossary_terms < 0 or not 1 <= config.notes.batch_slides <= 20:
        raise InputError("Configuration contains an out-of-range value.")
    if config.slides.sparse_text_threshold < 0:
        raise InputError("Sparse-text threshold cannot be negative.")
    reasoning = config.reasoning
    if (reasoning.provider not in {"chatgpt_plan", "openai_api"}
            or not reasoning.model or reasoning.connect_timeout_s <= 0
            or reasoning.read_timeout_s <= 0 or not 0 <= reasoning.max_retries <= 5):
        raise InputError("Reasoning-provider configuration is invalid.")
    alignment = config.alignment
    if (not 6 <= alignment.chunk_slides <= 10
            or not 1 <= alignment.slide_overlap < alignment.chunk_slides
            or alignment.chunk_segments < 2
            or not 1 <= alignment.segment_overlap < alignment.chunk_segments):
        raise InputError("Alignment chunk configuration is invalid.")
    visual = config.visual_alignment
    if (visual.dpi < 72 or visual.dpi > 300 or visual.max_same_slide_gap_segments < 1
            or visual.max_sparse_gap_segments < 1 or visual.max_candidates < 1
            or not 0 <= visual.non_background_ratio <= 1):
        raise InputError("Visual-alignment configuration contains an out-of-range value.")
    annotation = config.annotation
    if (not 0.2 <= annotation.column_ratio <= 0.8 or annotation.column_margin < 0
            or annotation.header_height < 30 or annotation.box_gap < 0 or annotation.box_padding < 2
            or annotation.minimum_body_font_size < 5
            or annotation.preferred_body_font_size < annotation.minimum_body_font_size
            or annotation.font_step <= 0 or annotation.preview_scale <= 0):
        raise InputError("Annotation configuration contains an out-of-range value.")
    return config
