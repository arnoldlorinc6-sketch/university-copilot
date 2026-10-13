"""GET-only registered-course inventory through SessionAccess; call on a worker."""
from dataclasses import dataclass
import math
import re
from urllib.parse import urlsplit

import requests


_MESSAGES = {
    'auth_required': 'Registered courses require Neptun sign-in. Sign in again through Copilot.',
    'timeout': 'Registered courses request timed out. Try again.',
    'network': 'Registered courses request failed. Check the connection and retry.',
    'format': 'Neptun returned an unsupported registered courses response.',
    'business': 'Neptun declined the registered courses request. Try again later.',
    'http': 'Neptun could not load registered courses. Try again later.',
    'redirect': 'Registered courses request was redirected. Sign in again through Copilot.',
    'term': 'Choose a term from the current Neptun session.',
    'cancelled': 'Registered courses read was cancelled. Refresh after signing in.',
    'unavailable': 'Registered courses are unavailable. Try again.',
}


class RegisteredCoursesError(Exception):
    def __init__(self, code):
        self.code = code if code in _MESSAGES else 'unavailable'
        super().__init__(_MESSAGES[self.code])


@dataclass(frozen=True)
class RegisteredCourse:
    subject_id: str
    subject_name: str
    subject_code: str
    course_id: str
    course_code: str = ''
    course_type: str = ''
    course_type_identifier: str | int | None = None
    classes_per_time_unit: int | float | None = None
    timetable_information: str = ''
    course_tutor: str = ''
    faculty: str = ''
    requires_approval: bool | None = None
    not_start: bool | None = None
    is_waiting: bool | None = None
    teaching_method: str = ''
    indexline_id: str = ''
    is_ranked: bool | None = None
    diagnostics: tuple[str, ...] = ()
    source: str = 'RegisteredCourses/GetRegisteredCourses'


@dataclass(frozen=True)
class RegisteredCoursesRead:
    courses: tuple[RegisteredCourse, ...]
    diagnostics: tuple[str, ...] = ()
    status: str = 'complete'


def _text(value):
    if not isinstance(value, str) or len(value) > 2000 or re.search(
            r'(?i)<|>|https?://|sesskey|authstate|samlresponse|relaystate|bearer|password|cookie|token[=:]', value):
        raise ValueError()
    return value


def _normalize(rows):
    courses, diagnostics, identities = {}, set(), {}
    for row in rows:
        if not isinstance(row, dict):
            diagnostics.add('invalid_row')
            continue
        try:
            required = {key: _text(row.get(key)) for key in ('subjectId', 'subjectName', 'courseId')}
            if any(not value.strip() or len(value) > 500 for value in required.values()):
                raise ValueError()
        except ValueError:
            diagnostics.add('invalid_required_field')
            continue
        optional = set()

        def text(key):
            try:
                return '' if row.get(key) is None else _text(row[key])
            except ValueError:
                optional.add('invalid_' + key)
                return ''

        def flag(key):
            value = row.get(key)
            if value is None or type(value) is bool:
                return value
            optional.add('invalid_' + key)
            return None

        amount = row.get('classesPerTimeUnit')
        if amount is not None and (type(amount) not in (int, float) or not math.isfinite(amount) or amount < 0):
            optional.add('invalid_classesPerTimeUnit')
            amount = None
        kind = row.get('courseTypeIdentifier')
        if isinstance(kind, str):
            kind = text('courseTypeIdentifier')
        elif kind is not None and type(kind) is not int:
            optional.add('invalid_courseTypeIdentifier')
            kind = None
        values = dict(subject_id=required['subjectId'], subject_name=required['subjectName'],
            subject_code=text('subjectCode'), course_id=required['courseId'], course_code=text('courseCode'),
            course_type=text('courseType'), course_type_identifier=kind, classes_per_time_unit=amount,
            timetable_information=text('timeTableInformation'), course_tutor=text('courseTutor'),
            faculty=text('faculty'), requires_approval=flag('requiresApproval'), not_start=flag('notStart'),
            is_waiting=flag('isWaiting'), teaching_method=text('teachingMethod'),
            indexline_id=text('indexlineId'), is_ranked=flag('isRanked'))
        course = RegisteredCourse(**values, diagnostics=tuple(sorted(optional)))
        diagnostics.update(optional)
        # Keep conflicting variants as source metadata rather than pick one.
        if course.course_id in identities and identities[course.course_id] != course:
            diagnostics.add('conflicting_course_metadata')
        identities[course.course_id] = course
        courses[course] = None
    ordered = tuple(sorted(courses, key=lambda c: (c.subject_name.casefold(), c.subject_id, c.course_id, repr(c))))
    return RegisteredCoursesRead(ordered, tuple(sorted(diagnostics)), 'partial' if diagnostics else 'complete')


class RegisteredCoursesReader:
    def __init__(self, access):
        self._access = access

    def read_terms(self, cancelled=None):
        rows = self._read('GetTerms', None, cancelled)
        found = {}
        try:
            for row in rows:
                label, value = _text(row['text']), row['value']
                if not label.strip() or len(label) > 500:
                    raise ValueError()
                if not (type(value) is int and value > 0):
                    if not _text(value).strip() or len(value) > 100:
                        raise ValueError()
                if label in found and found[label] != value:
                    raise ValueError()
                found[label] = value
            return tuple(found.items())
        except Exception:
            raise RegisteredCoursesError('format') from None

    def read_registered_courses(self, term_id, cancelled=None):
        if not (type(term_id) is int and term_id > 0):
            try:
                if not _text(term_id).strip() or len(term_id) > 100:
                    raise ValueError()
            except ValueError:
                raise RegisteredCoursesError('term') from None
        rows = self._read('GetRegisteredCourses', {'request.termId': term_id, 'sortAndPage.subjectName': 'asc'}, cancelled)
        try:
            return _normalize(rows)
        except Exception:
            raise RegisteredCoursesError('format') from None

    def _read(self, endpoint, params, cancelled):
        def read(session):
            from neptun_session import BASE_URL
            response = None
            try:
                url = BASE_URL + '/RegisteredCourses/' + endpoint
                response = session.get(url, params=params, timeout=15, allow_redirects=False)
                if cancelled is not None and cancelled.is_set():
                    raise RegisteredCoursesError('cancelled')
                if response.status_code in (401, 403):
                    raise RegisteredCoursesError('auth_required')
                actual, expected = urlsplit(response.url), urlsplit(url)
                if response.history or 300 <= response.status_code < 400 or (
                        actual.scheme, actual.netloc, actual.path) != (expected.scheme, expected.netloc, expected.path):
                    raise RegisteredCoursesError('redirect')
                if response.status_code != 200:
                    raise RegisteredCoursesError('http')
                try:
                    body = response.json()
                except Exception:
                    raise RegisteredCoursesError('format') from None
                if not isinstance(body, dict) or 'notification' not in body or 'data' not in body:
                    raise RegisteredCoursesError('format')
                notes = body['notification']
                if notes is not None:
                    if not isinstance(notes, list) or any(not isinstance(n, dict) or type(n.get('type')) is not int for n in notes):
                        raise RegisteredCoursesError('format')
                    if any(n['type'] == 3 for n in notes):
                        raise RegisteredCoursesError('business')
                if not isinstance(body['data'], list):
                    raise RegisteredCoursesError('format')
                return body['data']
            finally:
                if response is not None:
                    try:
                        response.close()
                    except Exception:
                        pass

        try:
            if cancelled is not None and cancelled.is_set():
                raise RegisteredCoursesError('cancelled')
            return self._access.call(read, cancelled)
        except RegisteredCoursesError:
            raise
        except requests.Timeout:
            raise RegisteredCoursesError('timeout') from None
        except requests.RequestException:
            raise RegisteredCoursesError('network') from None
        except Exception:
            raise RegisteredCoursesError('unavailable') from None
