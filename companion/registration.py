"""Deterministic registration protocol. Private payloads never leave this service.

Only the dedicated Register controller invokes execute; no Planner tool is added.
All calls run under the existing SessionAccess lock on a worker thread.
"""
from dataclasses import dataclass
import html
import re

from companion.subject_api import SubjectApi, CatalogueError, number
from planner.engine import normalize_meetings, overlaps


def normalized(value):
    return value.strip().casefold() if isinstance(value, str) else ''


def safe_message(value, session=None):
    if not isinstance(value, str):
        return ''
    value = html.unescape(value)
    if re.search(r'authorization|bearer|cookie|password|token|authstate|samlresponse|relaystate|sesskey', value, re.I):
        return '[Sensitive server message omitted.]'
    if session is not None:
        secrets = list(getattr(session, 'cookies', {}).values())
        auth = getattr(session, 'headers', {}).get('Authorization', '')
        if auth:
            secrets.append(auth.removeprefix('Bearer '))
        if any(isinstance(secret, str) and secret and secret in value for secret in secrets):
            return '[Sensitive server message omitted.]'
    value = re.sub(r'<[^>]*>', '', value)
    value = re.sub(r'https?://\S+', '[link omitted]', value)
    value = re.sub(r'\b[A-Za-z0-9_+/=-]{40,}\b', '[opaque value omitted]', value)
    return ' '.join(value.split())[:500]


@dataclass(frozen=True)
class CourseIntent:
    kind: str
    code: str


@dataclass(frozen=True)
class SubjectIntent:
    term: str
    category: str
    curriculum: str
    title: str
    code: str
    courses: tuple[CourseIntent, ...]
    blocked: str = ''


def queue_intent(entries):
    """Copy only display intent, never UI metadata or old server identifiers."""
    result = []
    for entry in entries:
        if not entry.courses:
            raise ValueError('Every queued subject needs selected courses.')
        c = entry.courses[0]
        if any(item.subject_key != c.subject_key for item in entry.courses):
            raise ValueError('A queue entry contains courses from different subjects.')
        result.append(SubjectIntent(c.term, c.category, c.curriculum, c.subject_title,
            c.subject_code, tuple(CourseIntent(item.course_type, item.course_code) for item in entry.courses),
            entry.blocked_reason))
    return tuple(result)


@dataclass(frozen=True)
class ItemReview:
    intent: SubjectIntent
    issues: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    # Each course has reliable normalized meetings only; no IDs or raw rows.
    meetings: tuple = ()


@dataclass(frozen=True)
class Review:
    items: tuple[ItemReview, ...]
    issues: tuple[str, ...] = ()

    @property
    def valid(self):
        return bool(self.items) and not self.issues and not any(i.issues for i in self.items)


@dataclass(frozen=True)
class Result:
    intent: SubjectIntent
    stage: str
    request_sent: bool = False  # True means attempted; delivery can be uncertain.
    http_status: int | None = None
    application_ok: bool = False
    messages: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class ValidationError(Exception):
    """Only fixed, safe validation messages are raised here."""


def check_cancel(cancelled):
    if cancelled.is_set():
        raise ValidationError('Registration cancelled; no further requests will be sent.')


def identifier(value):
    return (isinstance(value, str) and bool(value.strip())) or (type(value) is int and value > 0)


def unique(rows, predicate, message):
    matches = [row for row in rows if predicate(row)]
    if len(matches) != 1:
        raise ValidationError(message)
    return matches[0]


def resolve(session, intent, cancelled):
    """Always fresh term/category/curriculum/subject/courses and refreshed bearer."""
    check_cancel(cancelled)
    if intent.blocked:
        raise ValidationError('This queue entry is blocked; review the subject selection again.')
    if not intent.term or not intent.category or not (intent.title or intent.code) or not intent.courses:
        raise ValidationError('Incomplete human-readable registration intent.')
    from neptun_session import refresh_tokens
    try:
        refresh_tokens(session)
    except Exception:
        raise ValidationError('API session could not be refreshed. Sign in normally; nothing was submitted.') from None
    driver = SubjectApi()  # No catalogue caches from queue construction.
    def rows(endpoint, params=None):
        check_cancel(cancelled)
        return driver._rows(session, endpoint, params)
    term = unique(rows('Terms'), lambda r: normalized(r.get('text')) == normalized(intent.term),
                  'Term is missing or ambiguous.')
    kind = unique(rows('SubjectTypes'), lambda r: normalized(r.get('text')) == normalized(intent.category),
                  'Subject category is missing or ambiguous.')
    if not identifier(term.get('value')) or kind.get('value') not in (1, 2):
        raise ValidationError('Unsupported term or subject category.')
    params = {'request.hasCompletedSubjects': 'false', 'request.hasRegisteredSubjects': 'true',
              'request.hasScheduledSubjects': 'false', 'request.subjectType': kind['value'],
              'request.termId': term['value'], 'request.title': intent.code or intent.title,
              'sortAndPage.firstRow': 0, 'sortAndPage.lastRow': 50, 'sortAndPage.title': 'asc'}
    if kind['value'] == 2:
        curricula = rows('Curriculum', {'subjectType': kind['value'], 'termId': term['value']})
        curriculum = unique(curricula, lambda r: normalized(r.get('text')) == normalized(intent.curriculum)
                            if intent.curriculum else True, 'Choose an unambiguous curriculum and review again.')
        if not identifier(curriculum.get('value')):
            raise ValidationError('Curriculum identifier is missing.')
        params['request.curriculumTemplateId'] = curriculum['value']
    subjects = rows('SchedulableSubjects', params)
    if len(subjects) >= 50:
        raise ValidationError('Subject search was truncated; uniqueness cannot be verified.')
    subject = unique(subjects, lambda r: normalized(r.get('code')) == normalized(intent.code) if intent.code
                     else normalized(r.get('title')) == normalized(intent.title), 'Subject is missing or ambiguous.')
    if intent.title and normalized(subject.get('title')) != normalized(intent.title):
        raise ValidationError('Subject identity changed; review it again.')
    if not identifier(subject.get('id')) or not identifier(subject.get('termId')):
        raise ValidationError('Fresh subject/term identifiers are missing.')
    for key in ('curriculumTemplateId', 'curriculumTemplateLineId'):
        if subject.get(key) is not None and not identifier(subject[key]):
            raise ValidationError('Invalid curriculum relationship.')
    params = {k: subject.get(k) for k in ('termId', 'curriculumTemplateId', 'curriculumTemplateLineId')}
    params['subjectId'] = subject['id']
    available = rows('GetSubjectsCourses', {k: v for k, v in params.items() if v is not None})
    issues, warnings, selected, meetings = [], [], [], []
    if subject.get('isRegistered') is True:
        issues.append('Subject is already registered. No duplicate registration will be sent.')
    if subject.get('isRegistered') is not False:
        if not issues:
            issues.append('Subject registration state is unavailable.')
    required = {normalized(c.get('type')) for c in available} & {'elmélet', 'gyakorlat'}
    chosen = {(normalized(c.kind), normalized(c.code)) for c in intent.courses}
    if len(chosen) != len(intent.courses) or any(not a or not b for a, b in chosen):
        issues.append('Duplicate or incomplete course selections.')
    if required - {kind for kind, _ in chosen}:
        issues.append('Select every available Elmélet and Gyakorlat type before registration.')
    for wanted in intent.courses:
        course = unique(available, lambda r: normalized(r.get('code')) == normalized(wanted.code)
                        and normalized(r.get('type')) == normalized(wanted.kind),
                        'A selected course code/type is missing or ambiguous. No substitution was made.')
        if not identifier(course.get('id')) or course.get('subjectId') not in (None, subject['id']):
            issues.append('Selected course has an invalid subject relationship or missing identifier.')
        if course.get('termId') not in (None, subject['termId']):
            issues.append('Selected course belongs to a different term.')
        if course.get('isSigned') is True:
            issues.append('A selected course is already signed. No duplicate registration will be sent.')
        elif course.get('isSigned') is not False:
            issues.append('Selected course registration state is unavailable.')
        name = f'{wanted.kind} {wanted.code}'
        maximum, enrolled = number(course.get('maxLimit')), number(course.get('registeredStudentsCount'))
        if course.get('isFull') is True or maximum is not None and enrolled is not None and enrolled >= maximum:
            warnings.append(name + ': currently full; Neptun may reject registration.')
        if maximum is None or enrolled is None:
            warnings.append(name + ': capacity is unavailable.')
        if course.get('willBeOnWaitingList') is True:
            warnings.append(name + ': registration may place you on the waiting list.')
        if number(course.get('waitingStudentsCount')):
            warnings.append(name + ': students are already waiting.')
        if course.get('isNotStarted') is True:
            warnings.append(name + ': registration has not started; Neptun may reject registration.')
        requirement = safe_message(course.get('signinRequirementText'), session)
        if requirement:
            warnings.append(name + ': ' + requirement)
        normalized_times, unknown = normalize_meetings(course.get('classInstanceInfos'))
        if unknown:
            warnings.append(name + ': time unavailable or incomplete; conflicts cannot be fully checked.')
        meetings.append(normalized_times)
        selected.append(course)
    if len({c.get('id') for c in selected}) != len(selected):
        issues.append('Selected courses resolve to duplicate identifiers.')
    payload = {'courseIds': [c.get('id') for c in selected], 'subjectId': subject['id'],
               'termId': subject['termId'], 'curriculumTemplateId': subject.get('curriculumTemplateId'),
               'curriculumTemplateLineId': subject.get('curriculumTemplateLineId')}
    return ItemReview(intent, tuple(dict.fromkeys(issues)), tuple(dict.fromkeys(warnings)), tuple(meetings)), payload


def plan_issues(items):
    issues = []
    keys = [(normalized(i.intent.term), normalized(i.intent.code or i.intent.title)) for i in items]
    if len(set(keys)) != len(keys):
        issues.append('The same subject/term appears more than once in the queue.')
    entries = [(i, c, meetings) for i, item in enumerate(items) for c, meetings in enumerate(item.meetings)]
    for n, (a, ac, times_a) in enumerate(entries):
        for b, bc, times_b in entries[n + 1:]:
            if normalized(items[a].intent.term) != normalized(items[b].intent.term):
                continue
            if any(overlaps(x, y) for x in times_a for y in times_b):
                left, right = items[a].intent, items[b].intent
                issues.append(f'Timetable conflict: {left.title} / {left.courses[ac].kind} {left.courses[ac].code} and '
                              f'{right.title} / {right.courses[bc].kind} {right.courses[bc].code}.')
    return tuple(dict.fromkeys(issues))


def preflight(access, intents, cancelled):
    items = []
    for intent in intents:
        try:
            item, _ = access.call(lambda session: resolve(session, intent, cancelled), cancelled)
        except (ValidationError, CatalogueError) as error:
            item = ItemReview(intent, (str(error),))
        except Exception:
            item = ItemReview(intent, ('API session or fresh resolution unavailable. No registration was sent.',))
        items.append(item)
        if cancelled.is_set():
            break
    return Review(tuple(items), plan_issues(items) + (('Registration cancelled.',) if cancelled.is_set() else ()))


def signin(session, item, payload):
    from neptun_session import BASE_URL
    response = None
    attempted = False
    try:
        # Exactly one POST; redirects and retries are forbidden for this write.
        adapter = session.get_adapter(BASE_URL) if hasattr(session, 'get_adapter') else None
        retries = getattr(adapter, 'max_retries', None)
        if retries is not None and retries.total not in (0, False):
            return Result(item.intent, 'blocked', messages=('The session permits automatic HTTP retries; registration blocked.',), warnings=item.warnings)
        attempted = True
        response = session.post(BASE_URL + '/SubjectApplication/SubjectSignin', json=payload,
                                timeout=15, allow_redirects=False)
        status = response.status_code
        try:
            body = response.json()
        except Exception:
            body = None
        if not isinstance(body, dict):
            return Result(item.intent, 'unknown', True, status, messages=(
                'Unrecognized response; outcome is uncertain. Check Neptun before attempting again.',), warnings=item.warnings)
        notifications = body.get('notification', [])
        if not isinstance(notifications, list) or any(not isinstance(n, dict) for n in notifications):
            return Result(item.intent, 'unknown', True, status, messages=('Unrecognized response; verify registration in Neptun.',), warnings=item.warnings)
        messages = tuple(filter(None, (safe_message(n.get('description') or n.get('title'), session) for n in notifications[:20])))
        if isinstance(body.get('message'), str):
            messages += (safe_message(body['message'], session),)
        ok = 200 <= status < 300 and not any(n.get('type') == 3 for n in notifications)
        # Follow the reference contract (HTTP success without type=3 notification),
        # but reject empty/unrecognized objects and explicit negative outcomes.
        ok = ok and ('notification' in body or 'data' in body) and body.get('success') is not False and body.get('data') is not False
        stage = 'succeeded' if ok else 'business_rejected' if messages else 'failed'
        return Result(item.intent, stage, True, status, ok, messages or (
            'Neptun accepted the registration request.' if ok else 'Neptun did not confirm registration. Execution stopped.',), item.warnings)
    except Exception:
        return Result(item.intent, 'unknown' if attempted else 'blocked', attempted, messages=(
            'Request outcome is uncertain. No retry was made; check Neptun before attempting again.' if attempted else
            'The request could not be prepared. No registration was sent.',), warnings=item.warnings)
    finally:
        if response is not None:
            try:
                response.close()
            except Exception:
                pass


def execute(access, approved, cancelled, progress=lambda results: None, *, allow_refreshed_warnings=False):
    """Final whole-plan check, then fresh per-subject resolution and one write."""
    intents = tuple(i.intent for i in approved.items)
    results = [Result(i, 'not_attempted', messages=('Not attempted.',)) for i in intents]
    fresh = preflight(access, intents, cancelled)
    if not approved.valid or not fresh.valid:
        for n, item in enumerate(fresh.items):
            results[n] = Result(item.intent, 'blocked', messages=item.issues or fresh.issues or ('Plan validation failed; no writes sent.',), warnings=item.warnings)
        return tuple(results)
    for n, intent in enumerate(intents):
        def one(session):
            item, payload = resolve(session, intent, cancelled)
            previous = approved.items[n]
            issues = list(item.issues)
            # Human approval covers warnings and schedule, never server identifiers.
            if item.meetings != previous.meetings or (not allow_refreshed_warnings and set(item.warnings) - set(previous.warnings)):
                issues.append('Schedule or warnings changed after review. Review and arm again.')
            combined = list(fresh.items)
            combined[n] = item
            issues.extend(plan_issues(combined))
            if issues:
                return Result(intent, 'blocked', messages=tuple(issues), warnings=item.warnings)
            check_cancel(cancelled)
            return signin(session, item, payload)
        try:
            result = access.call(one, cancelled)
        except (ValidationError, CatalogueError) as error:
            result = Result(intent, 'blocked', messages=(str(error),))
        except Exception:
            result = Result(intent, 'blocked', messages=('Session or final validation unavailable. No request was sent for this subject.',))
        results[n] = result
        progress(tuple(results))
        if not result.application_ok:
            break
    return tuple(results)
