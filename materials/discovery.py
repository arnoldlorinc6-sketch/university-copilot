"""Bounded read-only discovery under the existing Moodle owner's worker."""
from datetime import date
from types import SimpleNamespace
from urllib.parse import urlsplit, parse_qs
import re

from bs4 import BeautifulSoup
from moodle_acquisition.auth import BASE
from moodle_acquisition.assignment_transport import AssignmentTransport, ReadFailure, numeric_id
from moodle_acquisition.assignments import display_text
from moodle_acquisition.models import LectureArea, DateEvidence
from moodle_acquisition.parsing import lectures, resource, lecture_title, normalized
from moodle_acquisition.dates import evidence, merge, resolve_date
from moodle_acquisition.resolution import ResourceResolver
from .models import MaterialCandidate, ComponentResult, SearchResult, identity
from .evidence import academic_years, enrich, filename, numbered_lecture
from .linked_sources import LinkedSource, course_title

SLIDES = {'pdf', 'ppt', 'pptx', 'pps', 'ppsx'}
RECORDINGS = {'kaltura', 'mp3', 'm4a', 'mp4', 'wav', 'webm'}
MODULES = {'resource', 'url', 'folder', 'subsection', 'label', 'kalvidres', 'page'}


def component(candidates, incomplete=False):
    candidates = tuple(candidates)
    dated = tuple(c for c in candidates if c.match_status == 'matched' and c.supported)
    numbered = tuple(c for c in candidates if c.match_status == 'numbered' and c.supported)
    if dated:
        candidates = dated + numbered
    elif numbered:
        candidates = numbered
    if incomplete or any(not c.supported for c in candidates):
        state = 'unresolved'
    elif len(candidates) == 1 and candidates[0].match_status in ('matched', 'numbered'):
        state = 'found'
    elif len(candidates) > 1:
        state = 'ambiguous'
    elif candidates:
        state = 'unresolved'
    else:
        state = 'not_found'
    return ComponentResult(state, candidates)


def match(target, context_evidence, item, lecture_context, *, number_dates=None, title=''):
    """No fuzzy or ordering-based dates. Optional explicit number mapping only."""
    rows = merge(context_evidence, item.date_evidence)
    numbered = False
    if number_dates and not rows:
        number = re.search(r'(?:lecture|week|előadás|hét)\s*(\d+)|(\d+)\.\s*(?:előadás|hét)', title, re.I)
        number = number or re.search(
            r'(?:lecture|week|eloadas|het)\s*(\d+)|(\d+)\.\s*(?:lecture|week|eloadas|het)',
            normalized(title), re.I)
        if number:
            day = number_dates.get(int(number[1] or number[2]))
            if day:
                rows = evidence(str(day), 'lecture_number_calendar')
                numbered = True
    day, issue = resolve_date(rows)
    dates = tuple(sorted({(e.date, e.source_type) for e in rows}))
    if target.undated:
        return 'manual', 'Topic selection; choose a candidate explicitly.', dates
    if day:
        value = date.fromisoformat(day)
        if not target.start or not target.start <= value <= target.end or (
                target.occurrence_date and target.occurrence_date != value):
            return 'excluded', '', dates
        if target.same_day_count > 1:
            return 'manual', 'Several lectures share this date; choose the material explicitly.', dates
        if item.kind in {'docx', 'generic_file'} or item.kind in SLIDES and not lecture_context:
            return 'manual', 'Document outside a verified lecture container; choose explicitly.', dates
        if numbered:
            return 'numbered', 'Lecture number maps to this live Calendar occurrence.', dates
        return 'matched', 'Teaching date matches the selected range and owning container.', dates
    return 'manual', ('Conflicting teaching dates; choose explicitly.' if issue != 'DATE_NOT_FOUND'
                      else 'No verified teaching date; choose explicitly.'), dates


def prune(html, allowed):
    soup = BeautifulSoup(html, 'html.parser')
    for node in list(soup.select('li.activity, [data-cmid]')):
        if node.parent is None:
            continue
        mid = node.get('data-cmid') or node.get('id', '').removeprefix('module-')
        if str(mid).isdigit() and int(mid) not in allowed:
            node.decompose()
    for node in list(soup.select('[hidden], .hidden, .dimmed, .availabilityinfo')):
        if node.parent is not None:
            node.decompose()
    return str(soup)


class _PageResponse:
    def __init__(self, response, text):
        self.response, self.text = response, text
        self.status_code, self.headers = response.status_code, response.headers

    def raise_for_status(self):
        self.response.raise_for_status()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.response.close()


class _WrapperSession:
    """Owner-private adapter: reuse ResourceResolver without unbounded reads."""
    def __init__(self, transport, allowed, sections, course_id, linked=None):
        self.transport, self.allowed, self.sections, self.course_id = transport, allowed, sections, course_id
        self.linked = linked

    def request(self, method, url, **kwargs):
        p, q = urlsplit(url), parse_qs(urlsplit(url).query)
        root = urlsplit(BASE)
        valid = p.scheme == 'https' and p.netloc == root.netloc and not p.fragment and not p.username
        mid = q.get('id', [''])[0]
        module = re.fullmatch(re.escape(root.path) + r'mod/(resource|url|folder|subsection)/view\.php', p.path)
        valid = valid and method == 'GET' and (
            bool(module and set(q) == {'id'} and mid.isdigit() and int(mid) in self.allowed)
            or (p.path == root.path + 'course/section.php' and set(q) == {'id'} and mid.isdigit() and int(mid) in self.sections))
        if not valid:
            if self.linked is not None and method == 'GET' and url == self.linked.expected:
                return self.linked.open(url, self._read)
            raise ReadFailure('unsupported_wrapper')
        response = self._read(url, self.allowed)
        if self.linked is not None:
            self.linked.observe(url, response)
        return response

    def _read(self, url, allowed):
        self.transport.check()
        self.transport.remaining -= 1
        response = self.transport.client.session.request('GET', url, timeout=20, stream=True, allow_redirects=False)
        try:
            if response.status_code in (401, 403):
                raise ReadFailure('authentication_required')
            response.raise_for_status()
            if 300 <= response.status_code < 400:
                return _PageResponse(response, '')
            data = bytearray()
            for chunk in response.iter_content(65536):
                if self.transport.cancelled():
                    raise ReadFailure('cancelled')
                data.extend(chunk)
                if len(data) > 3_000_000:
                    raise ReadFailure('read_limit')
            return _PageResponse(response, prune(data.decode(response.encoding or 'utf-8', errors='replace'), allowed))
        except Exception:
            response.close()
            raise


class Discovery:
    def __init__(self, client, cancelled=lambda: False):
        self.client = client
        self.transport = AssignmentTransport(client, cancelled, max_requests=36, seconds=180)
        self.sources = {}  # Raw Resource objects NEVER cross the owner boundary.

    def search(self, target):
        slides, recording, diagnostics = {}, {}, set()
        try:
            page = self.transport.html(f'course/view.php?id={numeric_id(target.moodle_course_id)}')
            years = academic_years(course_title(page))
            state = self.transport.ajax('core_courseformat_get_state', {'courseid': target.moodle_course_id}, page)
            if numeric_id(state.get('course', {}).get('id')) != target.moodle_course_id:
                raise ReadFailure('binding_unavailable')
            sections = {numeric_id(s['id']): s for s in state['section']}
            modules = {numeric_id(m['id']): m for m in state['cm']}
            if len(modules) > 1000:
                raise ReadFailure('read_limit')

            def chain(sid):
                found, seen = [], set()
                while sid in sections and sid not in seen:
                    seen.add(sid)
                    found.append(sections[sid])
                    sid = int(sections[sid].get('parentsectionid') or 0)
                return found

            allowed = {mid for mid, m in modules.items() if m.get('uservisible') is True
                       and m.get('visible') is not False and m.get('module') in MODULES
                       and all(s.get('visible') is not False and s.get('uservisible') is not False
                               for s in chain(int(m.get('sectionid') or 0)))}
            # Prefer explicit lecture areas over unrelated practical/reference sections.
            # Topic-only courses remain inspectable through the manual fallback.
            scoped = {mid for mid in allowed if lecture_title(display_text(modules[mid].get('name') or modules[mid].get('title') or ''))
                      or any(lecture_title(display_text(s.get('title') or s.get('name') or ''))
                             for s in chain(int(modules[mid].get('sectionid') or 0)))}
            if scoped and not target.undated:
                allowed = scoped
            wrapper = _WrapperSession(self.transport, allowed, sections, target.moodle_course_id)
            resolver = ResourceResolver(SimpleNamespace(base=BASE, session=wrapper), max_depth=6, max_resources=100)
            groups = {g.cmid: g for g in lectures(prune(page, allowed), BASE) if g.cmid in allowed}
            if BeautifulSoup(page, 'html.parser').select_one('body.format-tiles'):
                contexts = set(re.findall(r'["\']?courseContextId["\']?\s*:\s*["\']?(\d+)', page))
                for sid, section in sections.items():
                    title = display_text(section.get('title') or section.get('name') or '')
                    relevant = target.undated or lecture_title(title) or bool(evidence(title, 'activity_title'))
                    if not relevant or section.get('visible') is False:
                        continue
                    if len(contexts) != 1:
                        diagnostics.add('incomplete_scope')
                        continue
                    area = LectureArea(title, 'tiles', BASE + f'course/view.php?id={target.moodle_course_id}', sid, int(next(iter(contexts))))
                    fragment = self.client.tile_fragment(area, page, read_ajax=lambda method, args: self.transport.ajax(method, args, page))
                    groups.update({g.cmid: g for g in lectures(prune(fragment, allowed), BASE) if g.cmid in allowed})
            covered = set()
            for group in groups.values():
                for item in group.resources:
                    p = urlsplit(item.url)
                    ids = parse_qs(p.query).get('id', [])
                    if '/mod/' in p.path and ids and ids[0].isdigit() and int(ids[0]) != group.cmid:
                        covered.add(int(ids[0]))
            resolved = []
            linked_budget = [4]
            for mid in sorted(allowed):
                if mid in covered:
                    continue
                self.transport.check()
                module = modules[mid]
                sid = int(module.get('sectionid') or 0)
                ancestry = chain(sid)
                names = [display_text(s.get('title') or s.get('name') or '') for s in ancestry]
                name = display_text(module.get('name') or module.get('title') or 'Untitled material')
                group = groups.get(mid)
                # Keep actual heading/context evidence, not the parser's preliminary
                # aggregation of unresolved child resources. Resolve siblings first.
                group_context = [e for e in group.date_evidence if e.source_type in
                                 {'lecture_container_text', 'activity_title', 'ancestor_container_text'}] if group else []
                context = merge(*(evidence(n, 'lecture_container_text') for n in names),
                                group_context, evidence(name, 'activity_title'))
                lecture_context = any(lecture_title(n) for n in names + [name])
                group_title = group.title if group else name
                module_group = module.get('module') in ('label', 'subsection')
                narrow = lecture_context and (
                    module_group and (numbered_lecture(group_title) or numbered_lecture(name)
                                      or resolve_date(evidence(group_title, 'activity_title'))[0] is not None)
                    or not module_group and bool(names) and numbered_lecture(names[0])
                    and not any(int(s.get('parentsectionid') or 0) == sid for s in sections.values()))
                container_id = f'module:{mid}' if module_group else f'section:{sid}'
                is_label = module.get('module') == 'label'
                items = group.resources if group and group.resources else []
                if not items and not is_label and module.get('url'):
                    item = resource(name, module['url'], module.get('module'))
                    items = [item] if item else []
                if not items and module.get('module') not in ('label', 'subsection'):
                    diagnostics.add('incomplete_scope')
                for item in items:
                    # Embedded anchors may point at unavailable or out-of-scope activities.
                    p, q = urlsplit(item.url), parse_qs(urlsplit(item.url).query)
                    child_id = None
                    if p.netloc == urlsplit(BASE).netloc and '/mod/' in p.path:
                        ids = q.get('id', [])
                        if not ids or not ids[0].isdigit() or int(ids[0]) not in allowed:
                            diagnostics.add('unsupported_wrapper')
                            continue
                        child_id = int(ids[0])
                    if '/course/view.php' in p.path:
                        diagnostics.add('unsupported_wrapper')
                        continue
                    try:
                        linked = None
                        item_resolver = resolver
                        if (lecture_context and child_id in modules
                                and modules[child_id].get('module') == 'url'):
                            linked = LinkedSource(self.transport, target.moodle_course_id, child_id, linked_budget)
                            adapter = _WrapperSession(self.transport, allowed, sections, target.moodle_course_id, linked)
                            item_resolver = ResourceResolver(SimpleNamespace(base=BASE, session=adapter), max_depth=6, max_resources=100)
                        terminals = item_resolver.resolve(item)
                    except ReadFailure as error:
                        if error.code in ('authentication_required', 'cancelled', 'read_limit'):
                            raise
                        diagnostics.add('incomplete_scope')
                        terminals = [item]
                    except Exception:
                        diagnostics.add('incomplete_scope')
                        terminals = [item]
                    for terminal in terminals:
                        if terminal.kind not in SLIDES | RECORDINGS | {'docx', 'generic_file', 'generic_link', 'zoom'}:
                            continue
                        supported = terminal.kind in SLIDES | RECORDINGS | {'docx'}
                        if terminal.kind != 'kaltura' and supported and urlsplit(terminal.url).netloc != urlsplit(BASE).netloc:
                            supported = False
                        edge = linked.edge if linked is not None else None
                        folder = module.get('module') == 'folder' or '/mod/folder/' in item.url or bool(edge and linked.kind == 'folder')
                        terminal = enrich(terminal, academic_years(linked.title) if edge else years, folder=folder)
                        item_context = [] if folder else context
                        owner_title = ' / '.join(reversed(names)) or name
                        if module_group:
                            owner_title += ' / ' + display_text(group_title)
                        if edge:
                            owner_title += ' / ' + linked.title + ' / ' + linked.module_title
                        resolved.append(dict(item=terminal, context=item_context, narrow=narrow and not folder and not edge,
                            container=container_id, owner_title=owner_title, section=sid, module=mid,
                            child=child_id, edge=edge, supported=supported, lecture=lecture_context,
                            source_course=edge.destination_course_id if edge else target.moodle_course_id,
                            source_section=linked.section_id if edge else sid))
                        if not supported:
                            diagnostics.add('unsupported_wrapper')
            # Associate all resolved siblings BEFORE any target exclusion. Broad
            # sections/folders never seed an inherited teaching date.
            containers = {}
            for row in resolved:
                if row['narrow'] and row['supported']:
                    containers.setdefault(row['container'], []).extend(merge(row['context'], row['item'].date_evidence))
            for row in resolved:
                terminal, context = row['item'], row['context']
                inherited_date = ''
                if row['narrow'] and row['supported'] and not merge(context, terminal.date_evidence):
                    day, _ = resolve_date(containers.get(row['container'], []))
                    if day:
                        inherited_date = day
                        context = [DateEvidence(day, 'lecture_container_text', day, row['container'])]
                number_title = ' / '.join((row['owner_title'], terminal.title, filename(terminal)))
                status, reason, dates = match(target, context, terminal, row['lecture'],
                                              number_dates=dict(target.number_dates), title=number_title)
                if status == 'excluded':
                    continue
                if inherited_date:
                    reason = 'Same evidenced lecture container. ' + reason
                edge = row['edge']
                key = identity([target.moodle_course_id, row['section'], row['module'], terminal.url])
                candidate = MaterialCandidate(key, target.moodle_course_id, row['source_section'], row['module'],
                    display_text(terminal.title), terminal.kind, row['owner_title'], identity(terminal.url),
                    dates, status, reason, row['supported'], () if row['supported'] else ('unsupported_wrapper',),
                    container_identity=f'linked:{edge.destination_course_id}:{edge.destination_module_id}' if edge else row['container'],
                    source_course_id=row['source_course'], child_module_id=edge.destination_module_id if edge else row['child'],
                    container_title=row['owner_title'], terminal_filename=filename(terminal),
                    evidence_details=tuple(merge(context, terminal.date_evidence)),
                    association=('lecture_number' if status == 'numbered' else
                                 'inherited_container' if inherited_date else 'direct'), inherited_date=inherited_date,
                    source_edge=edge)
                destination = recording if terminal.kind in RECORDINGS | {'zoom'} or '/mod/kalvidres/' in terminal.url else slides
                destination[key] = candidate
                if row['supported']:
                    self.sources[key] = terminal
            incomplete = bool(diagnostics)
            return SearchResult(component(slides.values(), incomplete), component(recording.values(), incomplete),
                                'partial' if incomplete else 'complete', tuple(sorted(diagnostics)))
        except Exception as error:
            code = getattr(error, 'code', 'read_failed')
            code = code if code in {'authentication_required', 'binding_unavailable', 'cancelled', 'read_limit'} else 'read_failed'
            failure_status = 'unresolved' if code in ('read_limit', 'cancelled') else 'failed'
            return SearchResult(ComponentResult(failure_status, tuple(slides.values())), ComponentResult(failure_status, tuple(recording.values())),
                                code if code in ('authentication_required', 'cancelled') else 'failed', (code,))
