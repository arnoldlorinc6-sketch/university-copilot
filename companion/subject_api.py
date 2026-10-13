"""Validated GET-only catalogue driver. Neptun identifiers remain private here."""
from dataclasses import dataclass
import re


class CatalogueError(Exception):
    """Only fixed, user-safe messages may cross the service boundary."""


@dataclass(frozen=True)
class Subject:
    title: str
    code: str
    category: str
    semester: str
    is_registered: bool = False


@dataclass(frozen=True)
class Course:
    code: str
    kind: str
    times: tuple[str, ...]
    instructor: str
    language: str
    capacity: int | None
    enrolled: int | None
    free: int | None
    warnings: tuple[str, ...]
    is_signed: bool = False


def text(value):
    return value.strip() if isinstance(value, str) else ""


def number(value):
    return value if type(value) is int and value >= 0 else None


def course_times(infos):
    """Present validated intervals in weekday, start-time, then end-time order."""
    weekdays = ("Hétfő", "Kedd", "Szerda", "Csütörtök", "Péntek", "Szombat", "Vasárnap")
    weekday_order = {name.casefold(): day for day, name in enumerate(weekdays, 1)}

    def clock(value):
        value = text(value)
        if not re.fullmatch(r"(?:[01]?[0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?", value):
            return ""
        hour, minute = value.split(":")[:2]
        return f"{int(hour):02d}:{minute}"

    result = []
    for info in infos if isinstance(infos, list) else []:
        if not isinstance(info, dict):
            continue
        weekday = text(info.get("dayOfWeekText"))
        day_number = info.get("dayOfWeek")
        if not weekday and type(day_number) is int and 1 <= day_number <= 7:
            weekday = weekdays[day_number - 1]
        start, end = clock(info.get("startTime")), clock(info.get("endTime"))
        if weekday and start and end:
            day = weekday_order.get(weekday.casefold(),
                                    day_number if type(day_number) is int and 1 <= day_number <= 7 else 8)
            result.append((day, start, end, f"{weekday} {start}–{end}"))
    return tuple(interval[3] for interval in sorted(result, key=lambda interval: interval[:3])) or ("Time not available",)


class SubjectApi:
    def __init__(self):
        self._policy = None
        self._terms = self._types = None
        self._curricula = {}
        self._groups = {}
        self._subjects = []

    def _get(self, session, endpoint, params=None):
        from neptun_session import BASE_URL
        try:
            response = session.get(BASE_URL + "/SubjectApplication/" + endpoint,
                                   params=params, timeout=15, allow_redirects=False)
            if response.status_code in (401, 403):
                raise CatalogueError("API session unavailable or access denied. Sign in again through Copilot.")
            if response.status_code != 200:
                raise CatalogueError("Neptun could not load the catalogue. Try again later.")
            body = response.json()
            if not isinstance(body, dict) or "data" not in body:
                raise CatalogueError("Neptun returned an unsupported catalogue format.")
            if any(isinstance(n, dict) and n.get("type") == 3 for n in (body.get("notification") or [])):
                raise CatalogueError("Neptun declined this catalogue request. Try another filter or try again later.")
            return body["data"]
        except CatalogueError:
            raise
        except Exception:
            raise CatalogueError("Catalogue request failed. Check the connection and try again.") from None

    def _rows(self, session, endpoint, params=None):
        data = self._get(session, endpoint, params)
        if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
            raise CatalogueError("Neptun returned an unsupported catalogue format.")
        return data

    @staticmethod
    def _resolve(rows, label):
        matches = [r for r in rows if text(r.get("text")) == label and type(r.get("value")) is int]
        if len(matches) != 1:
            raise CatalogueError("Choose an unambiguous catalogue option before searching.")
        return matches[0]["value"]

    def open(self, session):
        if self._policy is None:
            policy = self._get(session, "SystemParameters")
            if not isinstance(policy, dict):
                raise CatalogueError("Neptun returned unsupported catalogue metadata.")
            self._policy = policy  # Internal only; no enforcement or preflight.
        if self._terms is None:
            self._terms = self._rows(session, "Terms")
        if self._types is None:
            self._types = self._rows(session, "SubjectTypes")
        return (tuple(text(r.get("text")) for r in self._terms if text(r.get("text")) and type(r.get("value")) is int),
                tuple(text(r.get("text")) for r in self._types if text(r.get("text")) and r.get("value") in (1, 2)))

    def curricula(self, session, term, category):
        term_id = self._resolve(self._terms or [], term)
        kind = self._resolve(self._types or [], category)
        if kind != 2:
            return False, ()
        if term_id not in self._curricula:
            self._curricula[term_id] = self._rows(session, "Curriculum", {"subjectType": kind, "termId": term_id})
        return True, tuple(text(r.get("text")) for r in self._curricula[term_id]
                           if text(r.get("text")) and type(r.get("value")) is int)

    def subject_groups(self, session, term, category):
        """Optional internal metadata; deliberately absent from the UI/search chain."""
        key = (self._resolve(self._terms or [], term), self._resolve(self._types or [], category))
        if key not in self._groups:
            self._groups[key] = self._rows(session, "SubjectGroup", {"termId": key[0], "subjectType": key[1]})

    def search(self, session, term, category, curriculum, title, semester):
        self._subjects = []
        term_id = self._resolve(self._terms or [], term)
        kind = self._resolve(self._types or [], category)
        params = {"request.hasCompletedSubjects": "false", "request.subjectType": kind,
                  "request.termId": term_id, "request.hasRegisteredSubjects": "true",
                  "request.hasScheduledSubjects": "false", "sortAndPage.firstRow": 0,
                  "sortAndPage.lastRow": 50, "sortAndPage.title": "asc"}
        if kind == 2:
            params["request.curriculumTemplateId"] = self._resolve(self._curricula.get(term_id, []), curriculum)
        if text(title):
            params["request.title"] = title.strip()
        if semester:
            if not str(semester).isascii() or not str(semester).isdigit() or int(semester) < 1:
                raise CatalogueError("Recommended semester must be a positive number or empty.")
            params["request.suggestedTermNumber"] = int(semester)
        rows = self._rows(session, "SchedulableSubjects", params)
        self._subjects = rows
        return tuple(Subject(text(r.get("title")), text(r.get("code")), category,
                             str(r["suggestedTermNumber"]) if number(r.get("suggestedTermNumber")) else "",
                             r.get("isRegistered") is True) for r in rows)

    def courses(self, session, index):
        if type(index) is not int or not 0 <= index < len(self._subjects):
            raise CatalogueError("Search again before opening this subject.")
        subject = self._subjects[index]
        params = {"subjectId": subject.get("id"), "termId": subject.get("termId"),
                  "curriculumTemplateId": subject.get("curriculumTemplateId"),
                  "curriculumTemplateLineId": subject.get("curriculumTemplateLineId")}
        if not params["subjectId"] or not params["termId"]:
            raise CatalogueError("Neptun did not return enough information to load these courses.")
        rows = self._rows(session, "GetSubjectsCourses", {k: v for k, v in params.items() if v is not None})
        result = []
        for row in rows:
            if row.get("subjectId") not in (None, subject["id"]):
                raise CatalogueError("Neptun returned courses for a different subject. Search again.")
            capacity, enrolled = number(row.get("maxLimit")), number(row.get("registeredStudentsCount"))
            warnings = [label for key, label in (("isFull", "Full"), ("willBeOnWaitingList", "Waiting list"),
                        ("isNotStarted", "Registration has not started")) if row.get(key) is True]
            waiting = number(row.get("waitingStudentsCount"))
            if waiting:
                warnings.append(f"Waiting students: {waiting}")
            if text(row.get("signinRequirementText")):
                warnings.append(text(row["signinRequirementText"]))
            result.append(Course(text(row.get("code")), text(row.get("type")), course_times(row.get("classInstanceInfos")),
                                 text(row.get("tutorName")), text(row.get("language")), capacity, enrolled,
                                 max(0, capacity - enrolled) if capacity is not None and enrolled is not None else None,
                                 tuple(warnings), row.get("isSigned") is True))
        return tuple(result)
