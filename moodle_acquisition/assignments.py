"""Assignment inventory and explicit date evidence; independent of lecture inference."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import re
import unicodedata
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from bs4 import BeautifulSoup

from .auth import BASE
from .assignment_transport import AssignmentTransport, ReadFailure, assignment_id, numeric_id
from .models import LectureArea
from .parsing import courses


@dataclass(frozen=True)
class DateProvenance:
    field: str
    source_type: str
    course_id: int
    cmid: int
    semantic: str
    retrieved_at: datetime
    instant: datetime | None = None
    local_value: str | None = None
    language: str | None = None
    timezone_basis: str = 'unverified'


@dataclass(frozen=True)
class MoodleAssignment:
    course_id: int
    course_name: str
    cmid: int
    module_type: str
    title: str
    url: str
    visible: bool | None
    user_visible: bool | None
    completion_state: int | None
    opens_at: datetime | None = None
    due_at: datetime | None = None
    field_provenance: tuple[DateProvenance, ...] = ()
    diagnostics: tuple[str, ...] = ()
    section_id: int | None = None


@dataclass(frozen=True)
class CourseChoice:
    course_id: int
    name: str


@dataclass(frozen=True)
class CourseNameMatch:
    query: str
    choices: tuple[CourseChoice, ...]


@dataclass(frozen=True)
class AssignmentReadResult:
    assignments: tuple[MoodleAssignment, ...] = ()
    status: str = 'complete'
    diagnostics: tuple[str, ...] = ()
    course_ids: tuple[int, ...] = ()
    course_matches: tuple[CourseNameMatch, ...] = ()


def display_text(value):
    if not isinstance(value, str):
        raise ReadFailure('unsupported_response')
    soup = BeautifulSoup(value, 'html.parser')
    for node in soup.select('script, style, input, textarea'):
        node.decompose()
    text = soup.get_text(' ', strip=True)
    if re.search(r'(?i)https?://|sesskey|authstate|samlresponse|relaystate|bearer|password|cookie|token[=:]', text):
        return '[redacted label]'
    return ' '.join(text.split())[:300]


def validate_course_names(names):
    if (not isinstance(names, (tuple, list)) or not 1 <= len(names) <= 5 or
            any(not isinstance(n, str) or not n.strip() or len(n) > 300 for n in names)):
        raise ReadFailure('invalid_course_names')
    return tuple(n.strip() for n in names)


def match_course_names(names, enrolled):
    def normalized(value):
        value = ''.join(c for c in unicodedata.normalize('NFKD', value.casefold())
                        if not unicodedata.combining(c))
        return ' '.join(value.split())

    options = tuple(CourseChoice(numeric_id(c.id), display_text(c.name)) for c in enrolled.values())
    options = tuple(c for c in options if c.name and c.name != '[redacted label]')
    matches = []
    for name in names:
        query = normalized(name)
        exact = tuple(c for c in options if normalized(c.name) == query)
        choices = exact or tuple(c for c in options if query in normalized(c.name))
        matches.append(CourseNameMatch(display_text(name), tuple(sorted(choices, key=lambda c: (c.name, c.course_id)))))
    return tuple(matches)


def inventory(state, course_id, name):
    if not isinstance(state.get('course'), dict) or numeric_id(state['course'].get('id')) != course_id:
        raise ReadFailure('course_mismatch')
    if not isinstance(state.get('cm'), list) or not isinstance(state.get('section'), list):
        raise ReadFailure('unsupported_response')
    if len(state['cm']) > 1000:
        raise ReadFailure('inventory_limit')
    found = {}
    for cm in state['cm']:
        if not isinstance(cm, dict):
            raise ReadFailure('unsupported_response')
        if cm.get('module') != 'assign':
            continue
        cmid = numeric_id(cm.get('id'))
        if cm.get('url') is not None and assignment_id(cm['url']) != cmid:
            raise ReadFailure('module_url_mismatch')
        for key in ('visible', 'uservisible'):
            if cm.get(key) is not None and type(cm[key]) is not bool:
                raise ReadFailure('unsupported_response')
        completion = cm.get('completionstate')
        if completion is not None and (type(completion) is not int or completion not in (0, 1, 2, 3)):
            raise ReadFailure('unsupported_response')
        item = MoodleAssignment(course_id, display_text(name), cmid, 'assign', display_text(cm.get('name')),
                                BASE + f'mod/assign/view.php?id={cmid}', cm.get('visible'), cm.get('uservisible'),
                                completion, section_id=numeric_id(cm['sectionid']) if cm.get('sectionid') else None,
                                diagnostics=('user_unavailable',) if cm.get('uservisible') is False else ())
        if cmid in found and found[cmid] != item:
            raise ReadFailure('ambiguous_module')
        found[cmid] = item
    return tuple(found.values())


def calendar_evidence(data, items, source, now):
    events = data.get('events')
    if not isinstance(events, list) or len(events) > 500:
        raise ReadFailure('unsupported_response')
    graph = {a.cmid: a for a in items}
    evidence, diagnostics = {}, []
    for event in events:
        if not isinstance(event, dict):
            raise ReadFailure('unsupported_response')
        if event.get('modulename') != 'assign' or event.get('eventtype') != 'due':
            continue
        try:
            cmid = assignment_id(event.get('url'))
            course = event.get('course')
            if not isinstance(course, dict) or cmid not in graph or numeric_id(course.get('id')) != graph[cmid].course_id:
                raise ReadFailure('calendar_join_rejected')
            action = event.get('action')
            if isinstance(action, dict) and action.get('url') is not None and assignment_id(action['url']) != cmid:
                raise ReadFailure('calendar_join_rejected')
            stamp = event.get('timestart')
            if type(stamp) is not int or stamp <= 0 or type(event.get('timeduration')) is not int or event['timeduration'] != 0:
                raise ReadFailure('unsupported_calendar_time')
            instant = datetime.fromtimestamp(stamp, ZoneInfo('Europe/Budapest'))
        except ZoneInfoNotFoundError:
            raise ReadFailure('timezone_data_unavailable') from None
        except (ReadFailure, ValueError, OverflowError, OSError):
            diagnostics.append('calendar_candidate_rejected')
            continue
        value = DateProvenance('due_at', source, graph[cmid].course_id, cmid, 'due', now,
                               instant=instant, timezone_basis='unix_epoch')
        if value not in evidence.setdefault(cmid, []):
            evidence[cmid].append(value)
    return evidence, tuple(sorted(set(diagnostics)))


EN_MONTHS = {name: n for n, name in enumerate(('january', 'february', 'march', 'april', 'may', 'june',
                'july', 'august', 'september', 'october', 'november', 'december'), 1)}
HU_MONTHS = {name: n for n, name in enumerate(('január', 'február', 'március', 'április', 'május', 'június',
                'július', 'augusztus', 'szeptember', 'október', 'november', 'december'), 1)}
LABELS = re.compile(r'(?i)(Opened|Opens|Due|Nyitva|Esedékes)\s*:')


def local_date(text, language):
    text = ' '.join(text.split()).strip()
    if language == 'en':
        m = re.fullmatch(r'(?:[A-Za-z]+, )?(\d{1,2}) ([A-Za-z]+) (\d{4}), (\d{1,2}):(\d{2}) (AM|PM)', text, re.I)
        if not m or m[2].lower() not in EN_MONTHS or not 1 <= int(m[4]) <= 12:
            raise ValueError()
        hour = int(m[4]) % 12 + (12 if m[6].upper() == 'PM' else 0)
        return datetime(int(m[3]), EN_MONTHS[m[2].lower()], int(m[1]), hour, int(m[5]))
    m = re.fullmatch(r'(\d{4})\. ([^\s]+) (\d{1,2})\., [^,]+, (\d{1,2}):(\d{2})', text)
    if not m or m[2].lower() not in HU_MONTHS:
        raise ValueError()
    return datetime(int(m[1]), HU_MONTHS[m[2].lower()], int(m[3]), int(m[4]), int(m[5]))


def module_node(node):
    return node.name == 'li' and 'activity' in node.get('class', []) or bool(
        node.get('data-cmid') or re.fullmatch(r'module-\d+', node.get('id', '')))


def activity_blocks(html, cmid, detail=False):
    soup = BeautifulSoup(html, 'html.parser')
    if detail:
        # Require the response's own assignment identity, not merely the requested URL.
        body = soup.body
        if body is None or body.get('id') != 'page-mod-assign-view' or f'cmid-{cmid}' not in body.get('class', []):
            return []
        main = soup.select_one('[role="main"], #region-main')
        if main is None:
            return []
        return [b for b in main.select('[data-region="activity-dates"]') if b.find_parent(module_node) is None]
    blocks = []
    for node in soup.find_all(module_node):
        identity = node.get('data-cmid') or node.get('id', '').removeprefix('module-')
        if str(identity) != str(cmid):
            continue
        if node.get('data-modtype') != 'assign' and 'modtype_assign' not in node.get('class', []):
            continue
        for block in node.select('[data-region="activity-dates"]'):
            if block.find_parent(module_node) is node:
                blocks.append(block)
    return blocks


def html_evidence(html, item, source, now, detail=False):
    """Interpret Moodle's displayed dates in the user-specified Budapest timezone."""
    blocks = activity_blocks(html, item.cmid, detail)
    evidence, diagnostics = [], []
    for block in blocks:
        text = block.get_text(' ', strip=True)
        labels = list(LABELS.finditer(text))
        for n, label in enumerate(labels):
            language = 'hu' if label[1].casefold() in ('nyitva', 'esedékes') else 'en'
            semantic = 'due' if label[1].casefold() in ('due', 'esedékes') else 'opening'
            part = text[label.end():labels[n + 1].start() if n + 1 < len(labels) else len(text)]
            try:
                local = local_date(part, language)
            except ValueError:
                diagnostics.append('unsupported_date_text')
                continue
            try:
                instant = local.replace(tzinfo=ZoneInfo('Europe/Budapest'))
            except ZoneInfoNotFoundError:
                instant = None
                diagnostics.append('timezone_data_unavailable')
            evidence.append(DateProvenance('due_at' if semantic == 'due' else 'opens_at', source,
                                          item.course_id, item.cmid, semantic, now,
                                          instant=instant, local_value=local.isoformat(), language=language,
                                          timezone_basis='user_specified_Europe/Budapest'))
    return tuple(dict.fromkeys(evidence)), tuple(sorted(set(diagnostics)))


def resolve(item, evidence, diagnostics):
    values = tuple(dict.fromkeys(evidence))
    calendar_due = {p.instant for p in values if p.field == 'due_at' and p.instant is not None
                    and p.source_type in ('calendar_upcoming', 'calendar_action')}
    due = calendar_due or {p.instant for p in values if p.field == 'due_at' and p.instant is not None}
    opening = {p.instant for p in values if p.field == 'opens_at' and p.instant is not None}
    local_due = {p.local_value for p in values if p.field == 'due_at' and p.local_value is not None}
    diag = set(item.diagnostics) | set(diagnostics)
    # Preserve calendar precedence and genuine conflicting-date handling.
    if len(due) > 1 or len(local_due) > 1:
        diag.add('calendar_conflict' if len(calendar_due) > 1 else 'html_date_conflict')
        definitive = None
    else:
        definitive = next(iter(due), None)
    if len(opening) > 1:
        diag.add('opening_date_conflict')
    if not any(p.field == 'opens_at' for p in values):
        diag.add('opening_not_exposed')
    if not values:
        diag.add('no_dates_exposed')
    if definitive is None:
        diag.add('due_unresolved')
    return replace(item, opens_at=next(iter(opening)) if len(opening) == 1 else None,
                   due_at=definitive, field_provenance=values, diagnostics=tuple(sorted(diag)))


class AssignmentReader:
    def __init__(self, client, cancelled=lambda: False):
        self.client = client
        self.transport = AssignmentTransport(client, cancelled)
        self.now = datetime.now(timezone.utc)

    def read(self, course_ids=(), *, course_names=None):
        result, diagnostics, selected = [], [], ()
        try:
            if course_names is not None:
                course_names = validate_course_names(course_names)
            else:
                if not isinstance(course_ids, (tuple, list)) or not 1 <= len(course_ids) <= 5:
                    raise ReadFailure('select_one_to_five_courses')
                selected = tuple(dict.fromkeys(numeric_id(x) for x in course_ids))
            # Reuse discovery parsing with the stricter read transport, not the broad HTML helper.
            discovered = courses(self.transport.html('my/'), BASE)
            if not discovered:
                discovered = courses(self.transport.html(''), BASE)
            enrolled = {c.id: c for c in discovered}
            if course_names is not None:
                matches = match_course_names(course_names, enrolled)
                if any(len(m.choices) != 1 for m in matches):
                    return AssignmentReadResult(status='selection_required', course_matches=matches)
                selected = tuple(dict.fromkeys(m.choices[0].course_id for m in matches))
            for course_id in selected:
                self.transport.check()
                if course_id not in enrolled:
                    diagnostics.append('selected_course_not_discovered')
                    continue
                try:
                    items, issues = self.read_course(course_id, enrolled[course_id].name)
                    result.extend(items)
                    diagnostics.extend(issues)
                    if 'authentication_required' in issues or 'cancelled' in issues or 'read_limit' in issues:
                        break
                except ReadFailure as exc:
                    diagnostics.append(exc.code)
                    if exc.code in ('authentication_required', 'cancelled', 'read_limit'):
                        break
        except ReadFailure as exc:
            diagnostics.append(exc.code)
        except Exception:
            diagnostics.append('read_failed')
        status = ('authentication_required' if 'authentication_required' in diagnostics else
                  'cancelled' if 'cancelled' in diagnostics else 'partial' if diagnostics else 'complete')
        return AssignmentReadResult(tuple(result), status, tuple(sorted(set(diagnostics))), selected)

    def read_course(self, course_id, name):
        page = self.transport.html(f'course/view.php?id={course_id}')
        ajax = lambda method, args: self.transport.ajax(method, args, page)
        state = ajax('core_courseformat_get_state', {'courseid': course_id})
        items = inventory(state, course_id, name)
        evidence = {a.cmid: [] for a in items}
        issues, feeds = [], {}
        stop = False
        for source, method, args in (
            ('calendar_upcoming', 'core_calendar_get_calendar_upcoming_view', {'courseid': course_id}),
            ('calendar_action', 'core_calendar_get_action_events_by_course', {'courseid': course_id, 'timesortfrom': 0, 'limitnum': 50})):
            if stop:
                break
            try:
                data = ajax(method, args)
                found, warnings = calendar_evidence(data, items, source, self.now)
                issues.extend(warnings)
                feeds[source] = found
                if source == 'calendar_action' and len(data['events']) >= 50:
                    issues.append('action_feed_limit')
                for cmid, rows in found.items():
                    evidence[cmid].extend(rows)
            except ReadFailure as exc:
                issues.append(exc.code)
                stop = exc.code in ('authentication_required', 'cancelled', 'read_limit')
        soup = BeautifulSoup(page, 'html.parser')
        tiles = bool(soup.select_one('body.format-tiles'))
        contexts = set(re.findall(r'["\']?courseContextId["\']?\s*:\s*["\']?(\d+)', page))
        section_ids = {numeric_id(s.get('id')) for s in state['section'] if isinstance(s, dict)}
        fragments = {}
        results = []
        for item in items:
            rows = evidence[item.cmid]
            diag = [f'{source}_due_omitted' for source, found in feeds.items() if item.cmid not in found]
            for source in ('calendar_upcoming', 'calendar_action'):
                if source not in feeds:
                    diag.append(source + '_unavailable')
            local, warnings = html_evidence(page, item, 'course_card_activity_dates', self.now)
            rows.extend(local)
            diag.extend(warnings)
            # Every operation is bounded; fragments are reused within this course.
            needs_dates = (not any(p.field == 'opens_at' for p in rows) or
                           not any(p.field == 'due_at' for p in rows) or
                           len({p.instant for p in rows if p.field == 'due_at' and p.instant is not None}) > 1)
            if needs_dates and tiles and item.user_visible is True and item.visible is not False and not stop:
                if len(contexts) == 1 and item.section_id in section_ids:
                    try:
                        if item.section_id not in fragments:
                            area = LectureArea('', 'tiles', BASE + f'course/view.php?id={course_id}',
                                               section_id=item.section_id, context_id=numeric_id(next(iter(contexts))))
                            fragments[item.section_id] = self.client.tile_fragment(area, page, read_ajax=ajax)
                        local, warnings = html_evidence(fragments[item.section_id], item, 'tiles_fragment_activity_dates', self.now)
                        rows.extend(local)
                        diag.extend(warnings)
                    except ReadFailure as exc:
                        issues.append(exc.code)
                        diag.append('tiles_read_failed')
                        stop = exc.code in ('authentication_required', 'cancelled', 'read_limit')
                else:
                    diag.append('tiles_context_unresolved')
            has_open = any(p.field == 'opens_at' for p in rows)
            has_due = any(p.field == 'due_at' for p in rows)
            conflicting = len({p.instant for p in rows if p.field == 'due_at' and p.instant is not None}) > 1
            if not has_open or not has_due or conflicting:
                if item.user_visible is True and item.visible is not False and not stop:
                    try:
                        detail = self.transport.html(f'mod/assign/view.php?id={item.cmid}')
                        local, warnings = html_evidence(detail, item, 'assignment_detail_activity_dates', self.now, detail=True)
                        rows.extend(local)
                        diag.extend(warnings)
                        if not local:
                            diag.append('detail_date_html_absent')
                    except ReadFailure as exc:
                        issues.append(exc.code)
                        diag.append('detail_read_failed')
                        stop = exc.code in ('authentication_required', 'cancelled', 'read_limit')
                else:
                    diag.append('detail_read_skipped')
            if not any(p.local_value is not None for p in rows):
                diag.append('date_html_absent')
            results.append(resolve(item, rows, diag))
        return tuple(results), tuple(sorted(set(issues)))
