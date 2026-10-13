"""Bounded traversal of Moodle wrappers. External destinations are never fetched."""
import re
from dataclasses import replace
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup

from .auth import MoodleError, authenticated, request
from .parsing import links, resource
from .dates import merge, evidence, own_text


class ResourceResolver:
    def __init__(self, client, max_depth=10, max_resources=500):
        self.client = client
        self.max_depth = max_depth
        self.max_resources = max_resources
        self.visited = set()
        self.active = set()
        self.cache = {}

    def wrapper(self, url):
        p, base = urlsplit(url), urlsplit(self.client.base)
        if (p.scheme, p.netloc) != (base.scheme, base.netloc):
            return None
        relative = p.path.removeprefix(base.path)
        if not p.path.startswith(base.path):
            return None
        match = re.fullmatch(r'mod/(resource|url|folder|subsection)/view\.php', relative)
        if match:
            return match[1]
        if relative == 'course/section.php' or (
                relative == 'course/view.php' and {'section', 'sectionid'} & parse_qs(p.query).keys()):
            return 'section'
        return None

    def many(self, items, depth=0):
        found = {}
        for item in items:
            for terminal in self.resolve(item, depth):
                if terminal.url in found:
                    previous = found[terminal.url]
                    found[terminal.url] = replace(previous, date_evidence=merge(previous.date_evidence, terminal.date_evidence))
                else:
                    found[terminal.url] = terminal
        return list(found.values())

    def resolve(self, item, depth=0):
        # Reclassify even caller-supplied objects, excluding arbitrary metadata.
        inherited = item.date_evidence
        item = resource(item.title, item.url, item.modtype)
        if item is None:
            return []
        url = item.url
        if url in self.active:
            return []
        if url in self.cache:
            return [replace(r, date_evidence=merge(r.date_evidence, inherited)) for r in self.cache[url]]
        if depth >= self.max_depth or (url not in self.visited and len(self.visited) >= self.max_resources):
            raise MoodleError('Resource traversal limit reached; inspect a smaller container.')
        self.visited.add(url)
        kind = self.wrapper(url)
        if kind is None:
            # Login redirects must not masquerade as lecture resources.
            if re.search(r'/(login/|auth/|Shibboleth|simplesaml/)', urlsplit(url).path, re.I):
                raise MoodleError('Resource resolution reached an authentication page; log in again.')
            return [replace(item, date_evidence=merge(item.date_evidence, inherited))]
        self.active.add(url)
        try:
            children = self.targets(item, kind)
            resolved = self.many(children, depth + 1)
            self.cache[url] = resolved
            return [replace(r, date_evidence=merge(r.date_evidence, inherited)) for r in resolved]
        finally:
            self.active.remove(url)

    def targets(self, item, kind):
        url = item.url
        with request(self.client.session, 'GET', url, stream=True, allow_redirects=False) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get('Location')
                if not location:
                    raise MoodleError('Moodle wrapper redirect has no destination.')
                target = resource(item.title, urljoin(url, location), kind)
                return [target] if target else []
            html = response.text
        if not authenticated(html):
            raise MoodleError('Resource page is not authenticated.')
        soup = BeautifulSoup(html, 'html.parser')
        refresh = soup.find('meta', attrs={'http-equiv': re.compile('^refresh$', re.I)})
        if refresh:
            match = re.search(r'url\s*=\s*(.+)', refresh.get('content', ''), re.I)
            if match:
                target = resource(item.title, urljoin(url, match[1].strip(" \"'")), kind)
                return [target] if target else []
        # Prefer the precise resource container over its outer main region.
        container = (soup.select_one('.urlworkaround, .resourceworkaround, .resourcecontent')
                     or soup.select_one('.foldertree, .folder_tree, .foldercontent')
                     or soup.select_one('[role="main"], #region-main'))
        if container is None:
            raise MoodleError('Moodle wrapper destination could not be located in its content area.')
        if kind == 'section':
            query = parse_qs(urlsplit(url).query)
            sid = query.get('sectionid', query.get('id') if urlsplit(url).path.endswith('/section.php') else [])
            num = query.get('section', [])
            selected = (container.find(attrs={'data-sectionid': sid[0]}) if sid else
                        container.find(attrs={'data-section': num[0]}) if num else None)
            if selected is None:
                raise MoodleError('Linked Moodle section could not be uniquely located.')
            container = selected
        children = links(container, url, kind)
        for obj in container.select('object[data], iframe[src], embed[src]'):
            target = resource(item.title, urljoin(url, obj.get('data') or obj.get('src')), kind)
            if target:
                children.append(target)
        children = [child for child in children if child.url != url]
        if kind not in {'folder'}:
            context = evidence(own_text(container), 'ancestor_container_text', distance=1)
            children = [replace(child, date_evidence=merge(child.date_evidence, context)) for child in children]
        if not children and kind not in {'folder', 'section', 'subsection'}:
            raise MoodleError('Moodle wrapper has no discoverable destination.')
        return children
