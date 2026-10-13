"""Deterministic selection above Moodle discovery; no course-specific IDs."""
from dataclasses import asdict, dataclass, replace
from datetime import date

from .auth import MoodleError
from .dates import annotate, merge, resolve_date
from .errors import ErrorCode as E, ResolutionError
from .models import Course, Lecture, Resource
from .parsing import normalized, safe_text, stable_url

SLIDES = {'pdf', 'ppt', 'pptx', 'pps', 'ppsx'}
RECORDINGS = {'kaltura', 'mp3', 'm4a', 'mp4', 'wav', 'webm'}


@dataclass
class ResolvedLecture:
    course: Course
    lecture: Lecture
    slides: Resource
    recording: Resource


def lecture_summary(lecture):
    return {'title': safe_text(lecture.title), 'cmid': lecture.cmid, 'date': lecture.date,
            'date_status': lecture.date_status,
            'date_evidence': [asdict(e) for e in lecture.date_evidence]}


def select_course(courses, course_id=None, query=None):
    if (course_id is None) == (query is None) or (query is not None and not query.strip()):
        raise ResolutionError(E.INVALID_REQUEST, 'Supply one course ID or nonempty course query.')
    matches = [c for c in courses if c.id == course_id] if course_id is not None else [
        c for c in courses if normalized(query) in normalized(c.name)]
    if not matches:
        raise ResolutionError(E.COURSE_NOT_FOUND, 'No matching course was discovered.')
    if len(matches) > 1:
        raise ResolutionError(E.COURSE_AMBIGUOUS, 'Multiple courses match.',
                              [{'id': c.id, 'name': safe_text(c.name)} for c in matches])
    return matches[0]


def date_range(exact=None, start=None, end=None):
    if (exact and (start or end)) or (not exact and not (start and end)):
        raise ResolutionError(E.INVALID_REQUEST, 'Supply --date or both --from and --to.')
    try:
        first, last = date.fromisoformat(exact or start), date.fromisoformat(exact or end)
        if first > last or first.isoformat() != (exact or start) or last.isoformat() != (exact or end):
            raise ValueError()
        return first.isoformat(), last.isoformat()
    except (ValueError, TypeError):
        raise ResolutionError(E.INVALID_REQUEST, 'Dates must be valid YYYY-MM-DD values in chronological order.') from None


def dated_candidates(lectures):
    """Project dated folder contents without guessing A/B streams or file pairing."""
    result = []
    for lecture in lectures:
        is_folder = (lecture.metadata.get('data-modtype') == 'folder'
                     or any(r.modtype == 'folder' for r in lecture.resources))
        if not is_folder:
            result.append(annotate(lecture))
            continue
        buckets, unresolved = {}, []
        for item in lecture.resources:
            day, status = resolve_date(item.date_evidence)
            if status:
                unresolved.append(item)
            else:
                buckets.setdefault(day, []).append(item)
        for day, resources in sorted(buckets.items()):
            candidate = replace(lecture, date=day,
                                resources=resources, date_evidence=merge(*(r.date_evidence for r in resources)))
            result.append(annotate(candidate))
        if unresolved or not buckets:
            result.append(annotate(replace(lecture, resources=unresolved, date_evidence=[])))
    return result


def select_lecture(lectures, first, last):
    candidates = dated_candidates(lectures)
    matches = [l for l in candidates if l.date and first <= l.date <= last]
    uncertain = [l for l in candidates if l.date_status in {'DATE_CONFLICT', 'DATE_AMBIGUOUS'}
                 and any(first <= e.date <= last for e in l.date_evidence)]
    if uncertain:
        code = E.DATE_CONFLICT if any(l.date_status == 'DATE_CONFLICT' for l in uncertain) else E.DATE_AMBIGUOUS
        raise ResolutionError(code, 'Competing date evidence affects this request.', [lecture_summary(l) for l in uncertain])
    if len(matches) > 1:
        raise ResolutionError(E.LECTURE_AMBIGUOUS, 'Multiple lectures match the requested dates.', [lecture_summary(l) for l in matches])
    if matches:
        return matches[0]
    if candidates and not any(l.date for l in candidates):
        code = next((l.date_status for l in candidates if l.date_status != 'DATE_NOT_FOUND'), E.DATE_NOT_FOUND)
        raise ResolutionError(code, 'Lecture dates could not be resolved.', [lecture_summary(l) for l in candidates])
    raise ResolutionError(E.LECTURE_NOT_FOUND, 'No dated lecture matches the requested interval.')


def select_resource(lecture, kinds, missing, ambiguous):
    matches = list({stable_url(r.url): r for r in lecture.resources if r.kind in kinds}.values())
    if not matches:
        raise ResolutionError(missing, 'The lecture exists but the requested resource is absent.')
    if len(matches) > 1:
        raise ResolutionError(ambiguous, 'Multiple plausible resources belong to this lecture.',
                              [{'index': i, 'title': safe_text(r.title), 'kind': r.kind} for i, r in enumerate(matches)])
    return matches[0]


def select_resources(course, lecture):
    return ResolvedLecture(course, lecture,
        select_resource(lecture, SLIDES, E.SLIDES_NOT_FOUND, E.SLIDES_AMBIGUOUS),
        select_resource(lecture, RECORDINGS, E.RECORDING_NOT_FOUND, E.RECORDING_AMBIGUOUS))


def resolve_lecture(client, *, course_id=None, query=None, exact=None, start=None, end=None, area_index=None):
    first, last = date_range(exact, start, end)
    try:
        course = select_course(client.list_courses(), course_id, query)
        course, areas = client.inspect(course.id)
        if not areas:
            raise ResolutionError(E.LECTURE_AREA_NOT_FOUND, 'No lecture area was discovered.')
        if area_index is None and len(areas) != 1:
            raise ResolutionError(E.LECTURE_AREA_AMBIGUOUS, 'Select an explicit lecture area.',
                                  [{'index': i, 'title': a.title, 'section_id': a.section_id} for i, a in enumerate(areas)])
        index = area_index if area_index is not None else 0
        if index < 0 or index >= len(areas):
            raise ResolutionError(E.LECTURE_AREA_NOT_FOUND, 'Requested lecture area does not exist.')
        lectures = client.list_lectures(course, areas[index])
        lecture = select_lecture(lectures, first, last)
        return select_resources(course, lecture)
    except ResolutionError:
        raise
    except MoodleError:
        raise ResolutionError(E.RESOURCE_RESOLUTION_FAILED, 'Authenticated Moodle discovery or resource resolution failed.') from None
