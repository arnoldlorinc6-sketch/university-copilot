from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Slide(StrictModel):
    slide_number: int = Field(ge=1)
    text: str
    normalized_text: str
    char_count: int = Field(ge=0)
    extraction_status: Literal["ok", "sparse_text"]


class SlidesDocument(StrictModel):
    schema_version: Literal["1"] = "1"
    fingerprint: str
    source_pdf: str
    source_sha256: str
    sparse_text_threshold: int = Field(ge=0)
    slides: list[Slide]


class TranscriptSegment(StrictModel):
    segment_id: str
    source_audio: str
    window_index: int = Field(ge=0)
    local_start_s: float = Field(ge=0)
    local_end_s: float = Field(gt=0)
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)
    text: str

    @model_validator(mode="after")
    def ordered_times(self):
        if self.local_end_s <= self.local_start_s or self.end_s <= self.start_s:
            raise ValueError("segment end must follow start")
        return self


class TranscriptDocument(StrictModel):
    schema_version: Literal["1"] = "1"
    fingerprint: str
    language: str
    transcription_model: str
    window_seconds: float = Field(gt=0)
    overlap_seconds: float = Field(ge=0)
    audio_files: list[str]
    audio_duration_s: float = Field(ge=0)
    segments: list[TranscriptSegment]


class AlignmentRecord(StrictModel):
    slide_number: int | None = Field(ge=1)
    start_s: float | None = Field(ge=0)
    end_s: float | None = Field(ge=0)
    segment_ids: list[str]
    status: Literal["aligned", "probable", "ambiguous", "unassigned"]
    rationale: str
    alignment_source: Literal["text_first", "visual_fallback"] = "text_first"
    fallback_trigger: Literal["same_slide_gap", "sparse_image_heavy", "ambiguous_transition"] | None = None
    first_pass_status: Literal["aligned", "probable", "ambiguous", "unassigned"] | None = None
    visual_fallback_decision: Literal["belongs", "does_not_belong", "ambiguous"] | None = None
    visual_evidence: list[str] = Field(default_factory=list)
    fallback_model: str | None = None

    @model_validator(mode="after")
    def valid_range(self):
        if (self.start_s is None) != (self.end_s is None):
            raise ValueError("alignment range must provide both bounds or neither")
        if self.start_s is not None and self.end_s is not None and self.end_s < self.start_s:
            raise ValueError("alignment end precedes start")
        if self.status == "unassigned" and self.slide_number is not None:
            raise ValueError("unassigned alignment cannot name a slide")
        if self.status != "unassigned" and self.slide_number is None:
            raise ValueError("assigned alignment requires a slide")
        return self


class AlignmentDocument(StrictModel):
    schema_version: Literal["1"] = "1"
    fingerprint: str
    alignment_model: str
    alignment_provider: str = "openai_api"
    records: list[AlignmentRecord]
    unassigned_segment_ids: list[str]


class NoteEvidence(StrictModel):
    segment_id: str
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)


class NoteBullet(StrictModel):
    text: str
    evidence: list[NoteEvidence] = Field(min_length=1)
    exam_critical: bool


class SlideNotes(StrictModel):
    slide_number: int = Field(ge=1)
    status: Literal["notes_added", "no_additional_content", "uncertain_alignment"]
    bullets: list[NoteBullet]

    @model_validator(mode="after")
    def status_matches_content(self):
        if self.status == "notes_added" and not self.bullets:
            raise ValueError("notes_added requires a bullet")
        if self.status == "no_additional_content" and self.bullets:
            raise ValueError("no_additional_content cannot contain bullets")
        return self


class NotesDocument(StrictModel):
    schema_version: Literal["1"] = "1"
    fingerprint: str
    notes_model: str
    notes_provider: str = "openai_api"
    language: Literal["hu"] = "hu"
    slides: list[SlideNotes]


class StageUsage(StrictModel):
    request_count: int = Field(default=0, ge=0)
    model: str
    provider: str = "openai_api"
    providers_used: list[str] = Field(default_factory=list)
    fallback_used: bool = False
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    latency_s: float = Field(default=0, ge=0)
    request_latencies_s: list[float] = Field(default_factory=list)
    multimodal: bool = False
    audio_duration_s: float = Field(default=0, ge=0)
    cache_hit: bool = False
    rendered_slides_inspected: int = Field(default=0, ge=0)


class UsageDocument(StrictModel):
    schema_version: Literal["1"] = "1"
    transcription: StageUsage
    alignment: StageUsage
    visual_alignment: StageUsage = Field(default_factory=lambda: StageUsage(model="gpt-5.6-sol"))
    notes: StageUsage


class AnnotationEvidence(StrictModel):
    segment_id: str
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)


class AnnotationBullet(StrictModel):
    note_id: str
    text: str
    evidence: list[AnnotationEvidence]


class AnnotationRect(StrictModel):
    x0: float
    y0: float
    x1: float
    y1: float


class AnnotationBox(StrictModel):
    category: str
    importance: Literal["ordinary", "exam_important"]
    palette_key: str
    rect: AnnotationRect
    heading_font_size: float = Field(gt=0)
    body_font_size: float = Field(gt=0)
    bullets: list[AnnotationBullet]


class AnnotationPageLayout(StrictModel):
    slide_number: int = Field(ge=1)
    modified: bool
    original_width: float = Field(gt=0)
    original_height: float = Field(gt=0)
    output_width: float = Field(gt=0)
    output_height: float = Field(gt=0)
    header: str | None
    provenance: str | None
    boxes: list[AnnotationBox]
    layout_status: Literal["unchanged", "fit", "layout_overflow"]


class AnnotationLayoutDocument(StrictModel):
    schema_version: Literal["1"] = "1"
    fingerprint: str
    source_pdf: str
    source_pdf_sha256: str
    notes_fingerprint: str
    pages: list[AnnotationPageLayout]


class AnnotationPageQA(StrictModel):
    slide_number: int = Field(ge=1)
    modified: bool
    passed: bool
    checks: dict[str, bool]
    warnings: list[str]


class AnnotationQADocument(StrictModel):
    schema_version: Literal["1"] = "1"
    passed: bool
    page_count: int = Field(ge=0)
    modified_pages: int = Field(ge=0)
    overflow_pages: list[int]
    pages: list[AnnotationPageQA]
