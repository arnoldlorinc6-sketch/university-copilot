"""Bounded task contracts shared by backend execution and desktop adapters."""
from dataclasses import dataclass
import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .lecture import ChunkAlignmentResponse, NotesResponse, VisualFallbackResponse


SCHEMA_VERSION = 'lecture-reasoning-v1'
TaskType = Literal['lecture_alignment', 'lecture_notes', 'lecture_notes_evidence_repair',
                   'visual_alignment_fallback']


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class ImageAttachment(Contract):
    media_type: Literal['image/png', 'image/jpeg']
    data_base64: str = Field(min_length=1)


class ReasoningRequest(Contract):
    task_type: TaskType
    schema_version: Literal['lecture-reasoning-v1'] = SCHEMA_VERSION
    structured_input: dict[str, Any]
    idempotency_key: str = Field(min_length=1, max_length=160)
    expected_model: str | None = Field(default=None, max_length=100)
    effort: Literal['low', 'medium', 'high'] = 'medium'
    images: list[ImageAttachment] = Field(default_factory=list, max_length=4)


class Segment(Contract):
    segment_id: str = Field(min_length=1, max_length=100)
    start_s: float = Field(ge=0)
    end_s: float = Field(ge=0)
    text: str

    @model_validator(mode='after')
    def ordered_times(self):
        if self.end_s <= self.start_s:
            raise ValueError('Segment end must follow start')
        return self


class AlignmentSlide(Contract):
    slide_number: int = Field(ge=1)
    text: str
    status: str


class AlignmentInput(Contract):
    slides: list[AlignmentSlide] = Field(min_length=1, max_length=100)
    transcript: list[Segment] = Field(min_length=1, max_length=1000)


class NotesSlide(Contract):
    slide_number: int = Field(ge=1)
    text: str
    extraction_status: str
    alignment_statuses: list[str]
    allowed_evidence_ids: list[str]
    aligned_transcript: list[Segment]


class NotesInput(Contract):
    slides: list[NotesSlide] = Field(min_length=1, max_length=100)


class RepairInput(Contract):
    original_notes: NotesResponse
    validation_error: str = Field(max_length=4096)
    affected_slides: list[int]
    allowed_evidence_ids: dict[str, list[str]]


class CandidateSlide(Contract):
    slide_number: int = Field(ge=1)
    extracted_text: str


class VisualInput(Contract):
    candidate_slide: CandidateSlide
    unresolved_transcript: list[Segment] = Field(min_length=1, max_length=1000)
    previous_alignment: dict[str, Any] | None
    next_alignment: dict[str, Any] | None
    question: Literal['Does this transcript belong to this slide?']


@dataclass(frozen=True)
class TaskSpec:
    task_type: str
    instructions: str
    input_model: type[BaseModel]
    result_model: type[BaseModel]
    visual: bool = False


def task_spec(task: str) -> TaskSpec:
    from . import lecture_prompts as prompts
    return {
        'lecture_alignment': TaskSpec(task, prompts.ALIGNMENT_INSTRUCTIONS, AlignmentInput, ChunkAlignmentResponse),
        'lecture_notes': TaskSpec(task, prompts.NOTES_INSTRUCTIONS + prompts.EVIDENCE_INSTRUCTIONS, NotesInput, NotesResponse),
        'lecture_notes_evidence_repair': TaskSpec(task, prompts.REPAIR_INSTRUCTIONS, RepairInput, NotesResponse),
        'visual_alignment_fallback': TaskSpec(task, prompts.VISUAL_INSTRUCTIONS, VisualInput, VisualFallbackResponse, True),
    }[task]


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def validate_result(spec, raw, payload):
    """Schema plus bounded identity/evidence checks; full pipeline checks remain local."""
    result = spec.result_model.model_validate_json(raw)
    if spec.task_type == 'lecture_alignment':
        expected = [s['segment_id'] for s in payload['transcript']]
        actual = [a.segment_id for a in result.assignments]
        slides = {s['slide_number'] for s in payload['slides']}
        if sorted(actual) != sorted(expected) or len(set(actual)) != len(actual):
            raise ValueError('Segment scope mismatch')
        if any(((a.slide_number is None) != (a.status == 'unassigned') or
                (a.slide_number is not None and a.slide_number not in slides))
               for a in result.assignments):
            raise ValueError('Slide scope mismatch')
    elif spec.visual:
        if result.slide_number != payload['candidate_slide']['slide_number'] or result.segment_ids != [s['segment_id'] for s in payload['unresolved_transcript']]:
            raise ValueError('Visual scope mismatch')
    else:
        slides = payload['slides'] if spec.task_type == 'lecture_notes' else payload['original_notes']['slides']
        if [s.slide_number for s in result.slides] != [s['slide_number'] for s in slides]:
            raise ValueError('Notes slide scope mismatch')
        for slide in result.slides:
            source = next(s for s in slides if s['slide_number'] == slide.slide_number)
            allowed = (source['allowed_evidence_ids'] if spec.task_type == 'lecture_notes'
                       else payload['allowed_evidence_ids'].get(str(slide.slide_number), []))
            for bullet in slide.bullets:
                if not bullet.evidence or any(e.segment_id not in allowed for e in bullet.evidence):
                    raise ValueError('Notes evidence scope mismatch')
                if spec.task_type == 'lecture_notes':
                    segments = {s['segment_id']: s for s in source['aligned_transcript']}
                    if any(e.segment_id not in segments or
                           (e.start_s, e.end_s) != (segments[e.segment_id]['start_s'], segments[e.segment_id]['end_s'])
                           for e in bullet.evidence):
                        raise ValueError('Notes evidence timestamp mismatch')
    return result.model_dump(mode='json')
