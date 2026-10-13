"""Validate one explicitly linked Moodle module; never crawl its source course."""
import re
from urllib.parse import urlsplit, parse_qs, urljoin
from bs4 import BeautifulSoup
from moodle_acquisition.auth import BASE, authenticated
from moodle_acquisition.assignment_transport import ReadFailure, numeric_id
from moodle_acquisition.assignments import display_text
from .models import MaterialSourceEdge


def module_destination(url):
    p, root = urlsplit(url), urlsplit(BASE)
    q = parse_qs(p.query, keep_blank_values=True)
    route = re.fullmatch(re.escape(root.path) + r'mod/(folder|resource)/view\.php', p.path)
    if ((p.scheme, p.netloc) != (root.scheme, root.netloc) or p.username or p.password or p.fragment
            or not route or set(q) != {'id'} or len(q['id']) != 1):
        return None
    try:
        return route[1], numeric_id(q['id'][0])
    except ReadFailure:
        return None


def course_title(page):
    soup = BeautifulSoup(page, 'html.parser')
    heading = soup.select_one('h1') or soup.title
    return display_text(heading.get_text(' ', strip=True)) if heading else ''


class LinkedSource:
    def __init__(self, transport, enrolled_id, source_link_id, budget):
        self.transport, self.enrolled_id, self.source_link_id = transport, enrolled_id, source_link_id
        self.budget = budget
        self.expected = None
        self.edge = None
        self.title = self.module_title = ''
        self.section_id = 0
        self.kind = ''

    def observe(self, url, response):
        """Only this visible lecture URL module can establish the explicit edge."""
        if url != BASE + f'mod/url/view.php?id={self.source_link_id}':
            return
        if 300 <= response.status_code < 400:
            destinations = [urljoin(url, response.headers.get('Location', ''))]
        else:
            soup = BeautifulSoup(response.text, 'html.parser')
            node = soup.select_one('.urlworkaround, .resourceworkaround, .resourcecontent')
            destinations = [urljoin(url, a['href']) for a in node.select('a[href]')] if node else []
        # More than one destination is not an unambiguous source edge.
        destinations = set(destinations)
        if len(destinations) == 1:
            destination = destinations.pop()
            if module_destination(destination):
                self.expected = destination

    def open(self, url, read_page):
        if url != self.expected or self.edge is not None or self.budget[0] <= 0:
            raise ReadFailure('unsupported_wrapper')
        self.budget[0] -= 1
        kind, mid = module_destination(url)
        page = read_page(url, {mid})
        try:
            if page.status_code != 200 or not authenticated(page.text):
                raise ReadFailure('unsupported_wrapper')
            soup = BeautifulSoup(page.text, 'html.parser')
            body_ids = {int(m[1]) for value in (soup.body.get('class', []) if soup.body else [])
                        if (m := re.fullmatch(r'course-([1-9]\d*)', value))}
            nav_ids = set()
            for a in soup.select('nav a[href], .breadcrumb a[href]'):
                p = urlsplit(urljoin(BASE, a['href']))
                q = parse_qs(p.query)
                if (p.scheme, p.netloc, p.path) == (urlsplit(BASE).scheme, urlsplit(BASE).netloc,
                                                  urlsplit(BASE).path + 'course/view.php'):
                    values = q.get('id', [])
                    if len(values) == 1 and values[0].isdigit() and int(values[0]) > 1:
                        nav_ids.add(int(values[0]))
            owners = body_ids | nav_ids
            if len(owners) != 1:
                raise ReadFailure('unsupported_wrapper')
            cid = owners.pop()
            # Reading the destination inventory verifies membership/visibility;
            # its other activities are never resolved or enumerated as candidates.
            course_page = self.transport.html(f'course/view.php?id={cid}')
            state = self.transport.ajax('core_courseformat_get_state', {'courseid': cid}, course_page)
            if numeric_id(state.get('course', {}).get('id')) != cid:
                raise ReadFailure('unsupported_wrapper')
            modules = [m for m in state['cm'] if numeric_id(m['id']) == mid]
            if len(modules) != 1:
                raise ReadFailure('unsupported_wrapper')
            module = modules[0]
            if module.get('module') != kind or module.get('uservisible') is not True or module.get('visible') is False:
                raise ReadFailure('unsupported_wrapper')
            sections = {numeric_id(s['id']): s for s in state['section']}
            sid = numeric_id(module['sectionid'])
            current, seen = sid, set()
            while current:
                if current in seen or current not in sections:
                    raise ReadFailure('unsupported_wrapper')
                seen.add(current)
                section = sections[current]
                if section.get('visible') is False or section.get('uservisible') is False:
                    raise ReadFailure('unsupported_wrapper')
                current = int(section.get('parentsectionid') or 0)
            self.edge = MaterialSourceEdge(self.enrolled_id, self.source_link_id, cid, mid)
            self.title = course_title(course_page)
            self.module_title = display_text(module.get('name') or module.get('title') or '')
            self.section_id, self.kind = sid, kind
            return page
        except Exception:
            page.response.close()
            raise
