from dataclasses import dataclass
from datetime import datetime
from companion.registered_courses_api import RegisteredCourse


@dataclass(frozen=True)
class SourceBinding:
    binding_id: str
    neptun_subject_id: str
    neptun_subject_name: str
    term_label: str
    moodle_course_id: int
    moodle_course_name: str
    created_at: str
    updated_at: str
    binding_status: str = 'confirmed'
    provenance: str = 'user_confirmed'
    role: str = 'primary'


@dataclass(frozen=True)
class AcademicSubject:
    academic_subject_id: str
    display_name: str
    term_label: str
    neptun_subject_id: str
    neptun_subject_name: str
    moodle_binding: SourceBinding | None = None
    diagnostics: tuple[str, ...] = ()
    neptun_subject_code: str = ''
    registered_courses: tuple[RegisteredCourse, ...] = ()


@dataclass(frozen=True)
class AcademicInventory:
    subjects: tuple[AcademicSubject, ...]
    diagnostics: tuple[str, ...] = ()
    status: str = 'complete'


@dataclass(frozen=True)
class MoodleCandidate:
    course_id: int
    name: str


@dataclass(frozen=True)
class AcademicClass:
    source_event_id: str
    academic_subject_id: str
    start_local: datetime
    end_local: datetime
    course_type: str
    course_code: str
    tutor_display: str
    location_display: str
    is_online: bool | None
    waiting_list: bool | None
    training_source_id: str
    course_source_id: str
    source: str = 'neptun'
    provenance: str = 'Calendar/GetCalendarEvents'


@dataclass(frozen=True)
class AcademicTask:
    source_task_id: int
    academic_subject_id: str
    title: str
    opens_at: datetime | None
    due_at: datetime | None
    completion_state: int | None
    url: str
    course_id: int
    diagnostics: tuple[str, ...] = ()
    source: str = 'moodle'
    provenance: str = 'assignment_reader_v01'


@dataclass(frozen=True)
class Section:
    status: str = 'idle'
    items: tuple = ()
    message: str = ''


def subject(identifier, name, term):
    return AcademicSubject('neptun:' + identifier, name, term, identifier, name)
