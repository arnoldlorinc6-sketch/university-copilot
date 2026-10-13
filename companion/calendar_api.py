"""GET-only dated classes. All datetimes are naive Budapest-local wall times.

One reader belongs to one SessionAccess/auth generation. Call from a worker,
not the Qt UI thread. No catalogue enrichment or browser state is involved.
"""
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, time
import re
from threading import Event
from time import monotonic
from urllib.parse import urlsplit

import requests


VISIBILITY = (
    ("isClassesVisible", "true"), ("isExamsVisible", "false"),
    ("isFinalExamsVisible", "false"), ("isOnlineMeetingsVisible", "false"),
    ("isOtherEventsVisible", "false"), ("isPeriodsVisible", "false"),
    ("isTasksVisible", "false"),
)
MAX_RANGE_DAYS = 35
CACHE_SECONDS = 60
CACHE_ENTRIES = 8
_MESSAGES = {
    "auth_required": "API session unavailable or access denied. Sign in again through Copilot.",
    "timeout": "Calendar request timed out. Try again.",
    "network": "Calendar request failed. Check the connection and try again.",
    "redirect": "Calendar request was redirected or reached an unexpected endpoint. Sign in again through Copilot.",
    "format": "Neptun returned an unsupported Calendar response.",
    "business": "Neptun declined this Calendar request. Try again later.",
    "http": "Neptun could not load the Calendar. Try again later.",
    "selection": "Choose an unambiguous training from the current Neptun session.",
    "range": "Choose an inclusive Calendar date range of 1 to 35 days.",
    "cancelled": "Calendar session changed. Read again after signing in.",
    "unavailable": "Calendar could not be loaded. Try again.",
}


class CalendarError(Exception):
    """Only allowlisted messages cross the worker boundary."""
    def __init__(self, code):
        self.code = code if code in _MESSAGES else "unavailable"
        super().__init__(_MESSAGES[self.code])


@dataclass(frozen=True)
class CalendarTraining:
    source_id: str
    name: str
    active: bool


@dataclass(frozen=True)
class CalendarDiagnostic:
    code: str
    row_index: int | None = None


@dataclass(frozen=True)
class CalendarProvenance:
    start_date: date
    end_date: date
    training_ids: tuple[str, ...]
    auth_generation: int
    fetched_local: datetime
    endpoint: str = "Calendar/GetCalendarEvents"
    visibility: tuple[tuple[str, str], ...] = VISIBILITY


@dataclass(frozen=True)
class NeptunTeachingEvent:
    source_event_id: str
    training_source_id: str
    subject_source_id: str
    course_source_id: str
    subject_name: str
    course_type: str
    course_code: str
    tutor_display: str
    location_display: str
    start_local: datetime
    end_local: datetime
    source_start: str
    source_end: str
    is_online: bool | None
    waiting_list: bool | None
    from_other_training: bool | None
    webex_meeting_id: str | int | None
    curriculum_id: str | None
    curriculum_template_line_id: str | None
    event_type_id: int
    provenance: CalendarProvenance
    diagnostics: tuple[str, ...] = ()


@dataclass(frozen=True)
class CalendarRead:
    events: tuple[NeptunTeachingEvent, ...]
    diagnostics: tuple[CalendarDiagnostic, ...]
    provenance: CalendarProvenance
    status: str  # complete (including a valid empty result), or partial


def _identifier(value):
    return isinstance(value, str) and bool(value.strip())


def _local_datetime(value):
    # Deliberately reject offset-bearing/ambiguous formats; never convert them.
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?", value):
        raise ValueError()
    return datetime.fromisoformat(value)


def _normalize(rows, provenance):
    diagnostics, events, conflicts = [], {}, set()
    lower = datetime.combine(provenance.start_date, time.min)
    upper = datetime.combine(provenance.end_date, time.max)
    for index, row in enumerate(rows):
        def reject(code):
            diagnostics.append(CalendarDiagnostic(code, index))

        if not isinstance(row, dict):
            reject("invalid_row")
            continue
        required = ("classInstanceId", "studentTrainingId", "subjectId", "courseId")
        missing = [key for key in required if not _identifier(row.get(key))]
        if missing:
            for key in missing:
                reject("invalid_" + key)
            continue
        if type(row.get("eventTypeId")) is not int or row["eventTypeId"] != 0:
            reject("unexpected_event_type")
            continue
        if row["studentTrainingId"] not in provenance.training_ids:
            reject("unexpected_training")
            continue
        try:
            start, end = _local_datetime(row.get("startDate")), _local_datetime(row.get("endDate"))
            if end < start:
                raise ValueError()
        except (ValueError, OverflowError):
            reject("invalid_interval")
            continue
        if start < lower or end > upper:
            reject("outside_requested_range")
            continue
        optional = []

        def display(key):
            value = row.get(key)
            if value is None:
                return ""
            if isinstance(value, str):
                return value
            optional.append("invalid_" + key)
            return ""

        def flag(key):
            value = row.get(key)
            if value is None or type(value) is bool:
                return value
            optional.append("invalid_" + key)
            return None

        def optional_id(key):
            value = row.get(key)
            if value is None or _identifier(value):
                return value
            # The deployment sample has only null Webex IDs; retain a scalar,
            # never accept arbitrary objects or construct meeting URLs.
            if key == "webexMeetingId" and type(value) is int and value >= 0:
                return value
            optional.append("invalid_" + key)
            return None

        event = NeptunTeachingEvent(
            row["classInstanceId"], row["studentTrainingId"], row["subjectId"], row["courseId"],
            display("name"), display("courseType"), display("courseCode"),
            display("courseTutor"), display("rooms"), start, end, row["startDate"], row["endDate"],
            flag("isOnline"), flag("onWaitingList"), flag("fromOtherTraining"),
            optional_id("webexMeetingId"), optional_id("curriculumId"),
            optional_id("curriculumTemplateLineId"), 0, provenance, tuple(optional),
        )
        for code in optional:
            reject(code)
        key = (event.training_source_id, event.source_event_id)
        if key in conflicts:
            continue
        if key in events and events[key] != event:
            # Neither version is trustworthy. Do not choose by response order.
            del events[key]
            conflicts.add(key)
            reject("conflicting_occurrence")
        else:
            events[key] = event
    ordered = tuple(sorted(events.values(), key=lambda e: (
        e.start_local, e.end_local, e.subject_name, e.course_type, e.course_code,
        e.source_event_id, e.training_source_id,
    )))
    return CalendarRead(ordered, tuple(diagnostics), provenance, "partial" if diagnostics else "complete")


class CalendarReader:
    """Immutable results; short-lived caches confined to one auth/session scope.

    Dates are inclusive date objects (not datetimes), at most 35 days. No
    arbitrary-window padding is offered in v0.1. Failed refreshes evict cached
    data and raise, so callers cannot mistake failure for empty/stale success.
    """
    def __init__(self, access, auth_generation=0, *, clock=monotonic):
        self._access = access
        self._auth_generation = auth_generation
        self._clock = clock
        self._cancelled = Event()
        self._trainings = None
        self._trainings_at = 0
        self._cache = OrderedDict()

    def invalidate(self):
        # Called from the owner thread. Old caches become unreachable to reads;
        # do not mutate worker-owned dictionaries while a request is in flight.
        self._cancelled.set()

    def _check(self):
        if self._cancelled.is_set():
            raise CalendarError("cancelled")

    def _call(self, operation):
        try:
            self._check()
            result = self._access.call(operation, cancelled=self._cancelled)
            self._check()
            return result
        except CalendarError:
            raise
        except Exception:
            self._check()
            raise CalendarError("unavailable") from None

    def _get(self, session, endpoint, params=None):
        from neptun_session import BASE_URL
        self._check()
        response = None
        try:
            url = BASE_URL + "/Calendar/" + endpoint
            response = session.get(url, params=params, timeout=15, allow_redirects=False)
            self._check()
            if response.status_code in (401, 403):
                raise CalendarError("auth_required")
            actual = urlsplit(response.url)
            expected = urlsplit(url)
            if response.history or (actual.scheme, actual.netloc, actual.path) != (
                    expected.scheme, expected.netloc, expected.path) or 300 <= response.status_code < 400:
                raise CalendarError("redirect")
            if response.status_code != 200:
                raise CalendarError("http")
            try:
                body = response.json()
            except Exception:
                raise CalendarError("format") from None
            if not isinstance(body, dict) or "notification" not in body or "data" not in body:
                raise CalendarError("format")
            notes = body["notification"]
            if notes is not None:
                if not isinstance(notes, list) or any(not isinstance(n, dict) or type(n.get("type")) is not int for n in notes):
                    raise CalendarError("format")
                if any(n["type"] == 3 for n in notes):
                    raise CalendarError("business")
            if not isinstance(body["data"], list):
                raise CalendarError("format")
            return body["data"]
        except CalendarError:
            raise
        except requests.Timeout:
            raise CalendarError("timeout") from None
        except requests.RequestException:
            raise CalendarError("network") from None
        except Exception:
            raise CalendarError("unavailable") from None
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass

    def _load_trainings(self, session, refresh):
        if not refresh and self._trainings is not None and self._clock() - self._trainings_at < CACHE_SECONDS:
            return self._trainings
        self._trainings = None
        self._cache.clear()
        rows = self._get(session, "GetStudentTrainings")
        found = {}
        for row in rows:
            if (not isinstance(row, dict) or not _identifier(row.get("studentTrainingId"))
                    or type(row.get("actualStudentTraining")) is not bool):
                raise CalendarError("format")
            entry = CalendarTraining(row["studentTrainingId"],
                row.get("studentTrainingName") if isinstance(row.get("studentTrainingName"), str) else "",
                row["actualStudentTraining"])
            if entry.source_id in found and found[entry.source_id] != entry:
                raise CalendarError("format")
            found[entry.source_id] = entry
        self._trainings = tuple(sorted(found.values(), key=lambda t: t.source_id))
        self._trainings_at = self._clock()
        return self._trainings

    def list_trainings(self, *, refresh=False):
        return self._call(lambda session: self._load_trainings(session, refresh))

    def read_classes(self, start_date, end_date, training_ids=None, *, refresh=False):
        if (type(start_date) is not date or type(end_date) is not date
                or not 1 <= (end_date - start_date).days + 1 <= MAX_RANGE_DAYS):
            raise CalendarError("range")
        # Freeze caller input before queuing/reading; reject strings and empty lists.
        if training_ids is not None:
            if (not isinstance(training_ids, (list, tuple)) or not training_ids
                    or any(not _identifier(i) for i in training_ids)):
                raise CalendarError("selection")
            training_ids = tuple(sorted(set(training_ids)))

        def read(session):
            trainings = self._load_trainings(session, refresh)
            selected = training_ids
            if selected is None:
                selected = tuple(t.source_id for t in trainings if t.active)
                if len(selected) != 1:
                    raise CalendarError("selection")
            if not set(selected) <= {t.source_id for t in trainings}:
                raise CalendarError("selection")
            key = (self._auth_generation, selected, start_date, end_date, VISIBILITY)
            cached = self._cache.pop(key, None)
            if not refresh and cached is not None and self._clock() - cached[0] < CACHE_SECONDS:
                self._cache[key] = cached
                return cached[1]
            params = dict(VISIBILITY)
            params.update(startDate=start_date.isoformat() + "T00:00:00.000",
                          endDate=end_date.isoformat() + "T23:59:59.999")
            params.update({f"studentTrainingIds[{index}]": value for index, value in enumerate(selected)})
            rows = self._get(session, "GetCalendarEvents", params)
            provenance = CalendarProvenance(start_date, end_date, selected,
                                           self._auth_generation, datetime.now())
            result = _normalize(rows, provenance)
            self._check()
            self._cache[key] = (self._clock(), result)
            while len(self._cache) > CACHE_ENTRIES:
                self._cache.popitem(last=False)
            return result

        return self._call(read)
