"""Future service boundaries. All operations fail closed and are unconnected.

An agent may receive only ReadOnlyNeptunTools: never credentials, a session,
or generic HTTP access. Authentication belongs behind the session boundary.
The future executor must deterministically follow a human-approved ordered
fallback plan and verify each outcome; it must not be exposed as an agent tool.
"""
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class CourseSummary:
    course_id: str
    name: str
    weekday_time: str


@dataclass(frozen=True)
class ApprovedRegistrationPlan:
    ordered_course_ids: tuple[str, ...]
    approval_reference: str


class SessionService:
    def schedule(self, preparation_time: datetime, duration_minutes: int) -> None:
        raise NotImplementedError("Session scheduling is not connected.")


class ReadOnlyNeptunTools:
    def search_courses(self, name_or_code: str, term: str) -> tuple[CourseSummary, ...]:
        raise NotImplementedError("Read-only course retrieval is not connected.")

    def get_timetable(self, term: str) -> tuple[CourseSummary, ...]:
        raise NotImplementedError("Read-only timetable retrieval is not connected.")


class PlannerService:
    def propose(self, instruction: str, courses: tuple[CourseSummary, ...]) -> str:
        raise NotImplementedError("Planning is not connected.")


class RegistrationPlanExecutor:
    def execute_and_verify(self, plan: ApprovedRegistrationPlan) -> None:
        raise NotImplementedError("Registration execution is not connected.")
