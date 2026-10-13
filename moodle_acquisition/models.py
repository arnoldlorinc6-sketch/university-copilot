from dataclasses import dataclass, field


@dataclass(frozen=True)
class DateEvidence:
    date: str
    source_type: str
    source_text: str
    origin: str = ''
    distance: int = 0


@dataclass
class Course:
    id: int
    name: str
    url: str


@dataclass
class LectureArea:
    title: str
    strategy: str
    url: str
    section_id: int | None = None
    context_id: int | None = None
    dom_id: str | None = None
    unresolved: str | None = None


@dataclass
class Resource:
    title: str
    url: str
    kind: str
    modtype: str | None = None
    metadata: dict = field(default_factory=dict)
    date_evidence: list[DateEvidence] = field(default_factory=list)


@dataclass
class Lecture:
    title: str
    date: str | None = None
    cmid: int | None = None
    context_id: int | None = None
    resources: list[Resource] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    date_evidence: list[DateEvidence] = field(default_factory=list)
    date_status: str | None = None
