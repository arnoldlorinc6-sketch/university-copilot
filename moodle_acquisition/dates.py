"""Strict calendar dates and small, token-free evidence excerpts."""
from datetime import date
import re
from urllib.parse import unquote, urlsplit

from bs4 import BeautifulSoup
from .models import DateEvidence

PATTERN = re.compile(r'(?<!\d)(?:(\d{4})([./-])(\d{2})\2(\d{2})|((?:19|20)\d{2})(\d{2})(\d{2}))(?!\d)')
PRIORITY = {'lecture_container_text': 0, 'activity_title': 1, 'resource_title': 2,
            'filename': 3, 'stable_url_path': 4, 'ancestor_container_text': 5}


def evidence(text, source_type, origin='', distance=0):
    found = []
    for match in PATTERN.finditer(text):
        parts = (match[1], match[3], match[4]) if match[1] else (match[5], match[6], match[7])
        try:
            value = date(*map(int, parts)).isoformat()
        except ValueError:
            continue
        # Only the matched date token is retained, never raw HTML or nearby secrets.
        item = DateEvidence(value, source_type, match[0], origin, distance)
        if item not in found:
            found.append(item)
    return found


def merge(*groups):
    return list(dict.fromkeys(e for group in groups for e in group))


def course_years(title):
    """Explicit years only; a two-digit date never borrows the current year."""
    years = {int(y) for y in re.findall(r'(?<!\d)((?:19|20)\d{2})(?!\d)', title)}
    for start, end in re.findall(r'((?:19|20)\d{2})/(\d{2})(?!\d)', title):
        following = int(start) + 1
        if following % 100 == int(end):
            years.add(following)
    return years


def short_filename_evidence(filename, years):
    found = []
    for match in re.finditer(r'(?<![A-Za-z0-9])(\d{2})(\d{2})(\d{2})(?![A-Za-z0-9])', filename):
        matching = [year for year in years if year % 100 == int(match[1])]
        if len(matching) != 1:
            continue
        try:
            value = date(matching[0], int(match[2]), int(match[3])).isoformat()
        except ValueError:
            continue
        found.append(DateEvidence(value, 'filename', match[0], f'course_year:{matching[0]}'))
    return found


def resource_evidence(title, url, years=()):
    path = unquote(urlsplit(url).path)
    # Moodle's context identifier is not a calendar date, even if eight digits.
    path = re.sub(r'(pluginfile\.php/)\d+/', r'\1', path)
    if 'kaltura.semmelweis.hu' == urlsplit(url).hostname:
        path = path.rsplit('/', 1)[0]
    return merge(evidence(title, 'resource_title'),
                 evidence(path.rsplit('/', 1)[-1], 'filename'),
                 evidence(path, 'stable_url_path'),
                 short_filename_evidence(path.rsplit('/', 1)[-1], years))


def own_text(node):
    copy = BeautifulSoup(str(node), 'html.parser')
    root = copy.find()
    if root is None:
        return ''
    for child in list(root.select('li.activity, a, script, style, nav, .activity-dates')):
        if child.parent is not None:
            child.decompose()
    return root.get_text(' ', strip=True)


def contextual_evidence(node, title):
    origin = node.get('id', '')
    # Only stable numeric Moodle DOM IDs can become provenance identifiers.
    origin = origin if re.fullmatch(r'(module|section|tile)-\d+', origin) else ''
    found = merge(evidence(own_text(node), 'lecture_container_text', origin),
                  evidence(title, 'activity_title', origin))
    for distance, parent in enumerate(node.parents, 1):
        if parent.name in {'body', 'html', '[document]'}:
            break
        classes = set(parent.get('class', []))
        if classes & {'section', 'course-section', 'activity', 'subsection'}:
            inherited = evidence(own_text(parent), 'ancestor_container_text', '', distance)
            if inherited:
                found = merge(found, inherited)
                break
    return found


def resolve_date(items):
    items = merge(items)
    if not items:
        return None, 'DATE_NOT_FOUND'
    local = [e for e in items if e.source_type != 'ancestor_container_text']
    if local:
        chosen = local
        inherited = [e for e in items if e.source_type == 'ancestor_container_text']
        # A wrapper/ancestor date conflicting with a file date is material. A
        # directly dated lecture can instead supersede a broader parent heading.
        if inherited and not any(e.source_type in {'lecture_container_text', 'activity_title'} for e in local):
            nearest = min(e.distance for e in inherited)
            chosen += [e for e in inherited if e.distance == nearest]
    else:
        distance = min(e.distance for e in items)
        chosen = [e for e in items if e.distance == distance]
    values = {e.date for e in chosen}
    if len(values) == 1:
        return next(iter(values)), None
    best = min(PRIORITY.get(e.source_type, 9) for e in chosen)
    leading = {e.date for e in chosen if PRIORITY.get(e.source_type, 9) == best}
    return None, 'DATE_AMBIGUOUS' if len(leading) > 1 else 'DATE_CONFLICT'


def annotate(lecture):
    lecture.date_evidence = merge(lecture.date_evidence,
                                  evidence(lecture.title, 'activity_title'),
                                  *(r.date_evidence for r in lecture.resources))
    lecture.date, lecture.date_status = resolve_date(lecture.date_evidence)
    is_folder = (lecture.metadata.get('data-modtype') == 'folder'
                 or any(r.modtype == 'folder' for r in lecture.resources))
    if lecture.date and not is_folder:
        inherited = DateEvidence(lecture.date, 'ancestor_container_text', lecture.date,
                                 f'module-{lecture.cmid}' if lecture.cmid is not None else 'resolved_lecture', 1)
        for item in lecture.resources:
            item.date_evidence = merge(item.date_evidence, [inherited])
    return lecture
