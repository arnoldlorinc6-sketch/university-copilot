from pydantic import BaseModel, ConfigDict, Field


class Schema(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, frozen=True)


class Context(Schema):
    term: str
    term_id: int
    semester: int = Field(ge=1, le=12)
    group: int = Field(ge=1, le=24)


class Meeting(Schema):
    day: int = Field(ge=1, le=7)
    start: int = Field(ge=0, lt=1440)
    end: int = Field(gt=0, le=1440)


class SubjectFact(Schema):
    reference: str
    title: str
    code: str
    category: str
    semester: str
    mandatory: bool
    registered: bool | None
    requirement_type: str = ''


class CourseFact(Schema):
    reference: str
    subject_reference: str
    code: str
    kind: str
    times: tuple[str, ...]
    meetings: tuple[Meeting, ...]
    time_unknown: bool
    lecturer: str = ''
    capacity: int | None = None
    enrolled: int | None = None
    free: int | None = None
    signed: bool | None = None


class Preferences(Schema):
    minimize_gaps: bool = False
    earliest_start: int = Field(default=0, ge=0, le=1439)


class OtherCourseChoice(Schema):
    subject_reference: str
    course_type: str
    course_code: str = Field(description='An exact returned course code, or SKIP to omit this optional/other type.')


class EvaluationRequest(Schema):
    subject_references: list[str] = Field(default_factory=list, max_length=30)
    preferences: Preferences = Field(default_factory=Preferences)
    max_options: int = Field(default=3, ge=1, le=3)
    course_choices: list[OtherCourseChoice] = Field(default_factory=list, max_length=30)


class Candidate(Schema):
    reference: str
    courses: tuple[CourseFact, ...]
    fixed: tuple[CourseFact, ...]
    unknowns: tuple[str, ...]
    trace: tuple[str, ...]
    gap_minutes: int
    early_minutes: int
    score: int
    verified: bool
    unresolved: tuple[str, ...] = ()
    complete: bool = True


class Evaluation(Schema):
    candidates: tuple[Candidate, ...]
    explanations: tuple[str, ...]
    truncated: bool
    visited: int
    coverage: str
