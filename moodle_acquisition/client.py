import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from .auth import BASE, MoodleError, authenticated, login, request
from .models import Course, Lecture
from .parsing import areas, courses, lectures, links, safe_text
from .dates import annotate, merge, resource_evidence, course_years


class MoodleClient:
    def __init__(self, session, base=BASE):
        self.session = session
        self.base = base

    @classmethod
    def connect(cls, credentials=None):
        return cls(login() if credentials is None else login(credentials=credentials))

    def close(self):
        self.session.close()

    def html(self, url):
        if urlsplit(url).netloc != urlsplit(self.base).netloc:
            raise MoodleError("Only Moodle-hosted pages can be inspected.")
        with request(self.session, "GET", url) as response:
            if not authenticated(response.text):
                raise MoodleError("Moodle session expired or authenticated page unavailable.")
            return response.text

    def list_courses(self):
        found = courses(self.html(self.base + "my/"), self.base)
        if not found:
            # This installation renders course links on the site home, while
            # the dashboard's overview is populated by JavaScript.
            found = courses(self.html(self.base), self.base)
        if not found:
            raise MoodleError("No course links found on dashboard or site home; course listing may require AJAX.")
        return found

    def inspect(self, course_id):
        if course_id <= 1:
            raise MoodleError("A positive course ID greater than 1 is required.")
        url = self.base + f"course/view.php?id={course_id}"
        html = self.html(url)
        soup = BeautifulSoup(html, "html.parser")
        title = soup.select_one("h1") or soup.title
        course = Course(course_id, safe_text(title.get_text(" ", strip=True)) if title else str(course_id), url)
        return course, areas(html, course)

    def tile_fragment(self, area, html, *, read_ajax=None):
        if area.section_id is None or area.context_id is None:
            raise MoodleError(area.unresolved or "Tiles section/context ID is unresolved.")
        if read_ajax is not None:
            # Assignment reads reuse this verified payload with their stricter transport.
            data = read_ajax('core_get_fragment', {
                'component': 'format_tiles', 'callback': 'get_cm_list',
                'contextid': area.context_id,
                'args': [{'name': 'sectionid', 'value': area.section_id}],
            })
            if not isinstance(data, dict) or not isinstance(data.get('html'), str):
                from .assignment_transport import ReadFailure
                raise ReadFailure('unsupported_response')
            return data['html']
        match = re.search(r'["\']sesskey["\']\s*:\s*["\']([^"\']+)["\']', html)
        if not match:
            raise MoodleError("Current course page does not expose a Moodle sesskey.")
        payload = [{"index": 0, "methodname": "core_get_fragment", "args": {
            "component": "format_tiles", "callback": "get_cm_list",
            "contextid": area.context_id,
            "args": [{"name": "sectionid", "value": area.section_id}],
        }}]
        with request(self.session, "POST", self.base + "lib/ajax/service.php",
                     params={"sesskey": match[1], "info": "core_get_fragment"}, json=payload) as response:
            try:
                data = response.json()
            except ValueError:
                raise MoodleError("Tiles returned invalid JSON; session may have expired.") from None
        if (not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict)
                or data[0].get("error") is not False or not isinstance(data[0].get("data"), dict)
                or not isinstance(data[0]["data"].get("html"), str)):
            raise MoodleError("Tiles fragment failed or returned an unexpected structure.")
        return data[0]["data"]["html"]

    def list_lectures(self, course, area):
        html = self.html(course.url)
        if area.strategy == "tiles":
            content = self.tile_fragment(area, html)
        elif area.strategy == "folder":
            found = self.folder(area.url, area.title)
            for lecture in found:
                for item in lecture.resources:
                    item.date_evidence = merge(item.date_evidence, resource_evidence(item.title, item.url, course_years(course.name)))
                annotate(lecture)
            return found
        else:
            if area.url != course.url:
                html = self.html(area.url)
            soup = BeautifulSoup(html, "html.parser")
            node = soup.find(id=area.dom_id) if area.dom_id else None
            if node is None and area.section_id is not None:
                node = soup.find(attrs={"data-sectionid": str(area.section_id)})
            if node is None:
                candidates = [n for n in soup.select("li.section, .section")
                              if (h := n.select_one(".sectionname, .section-title, h3, h4"))
                              and h.get_text(" ", strip=True) == area.title]
                if len(candidates) == 1:
                    node = candidates[0]
            if node is None:
                raise MoodleError("Selected section cannot be uniquely located in current HTML.")
            content = str(node)
        found = lectures(content, area.url)
        if not found:
            found = [Lecture(area.title, resources=links(BeautifulSoup(content, "html.parser"), area.url))]
        from .resolution import ResourceResolver
        resolver = ResourceResolver(self)
        for lecture in found:
            lecture.resources = resolver.many(lecture.resources)
            for item in lecture.resources:
                item.date_evidence = merge(item.date_evidence, resource_evidence(item.title, item.url, course_years(course.name)))
            annotate(lecture)
        return found

    def resolve_resources(self, items, *, max_depth=10, max_resources=500):
        from .resolution import ResourceResolver
        return ResourceResolver(self, max_depth, max_resources).many(items)

    def resolve_resource(self, item, **limits):
        return self.resolve_resources([item], **limits)

    def resource_page(self, url):
        from .parsing import resource
        item = resource("Moodle file", url, "resource")
        return self.resolve_resource(item) if item else []

    def folder(self, url, title="Folder"):
        from .parsing import resource
        item = resource(title, url, "folder")
        return [annotate(Lecture(title, resources=self.resolve_resource(item), metadata={'data-modtype': 'folder'}))] if item else []
