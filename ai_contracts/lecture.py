"""Shared response schemas; re-exported by the original lecture modules."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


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





class PrimaryAlignmentRecord(StrictModel):
    slide_number: int | None = Field(ge=1)
    start_s: float | None = Field(ge=0)
    end_s: float | None = Field(ge=0)
    segment_ids: list[str]
    status: Literal["aligned", "probable", "ambiguous", "unassigned"]
    rationale: str


class AlignmentResponse(StrictModel):
    records: list[PrimaryAlignmentRecord]
    unassigned_segment_ids: list[str]

    @field_validator("records", mode="before")
    @classmethod
    def accept_saved_records_in_tests_and_migrations(cls, value):
        return [item.model_dump(include=set(PrimaryAlignmentRecord.model_fields))
                if isinstance(item, BaseModel) else item for item in value]


class ChunkAssignment(StrictModel):
    segment_id: str
    slide_number: int | None = Field(ge=1)
    status: Literal["aligned", "probable", "ambiguous", "unassigned"]
    rationale: str


class ChunkAlignmentResponse(StrictModel):
    assignments: list[ChunkAssignment]


class VisualFallbackResponse(StrictModel):
    slide_number: int = Field(ge=1)
    segment_ids: list[str]
    decision: Literal["belongs", "does_not_belong", "ambiguous"]
    reason: str
    visual_evidence: list[str]


class NotesResponse(StrictModel):
    slides: list[SlideNotes]


