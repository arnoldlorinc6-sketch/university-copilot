import re
import unicodedata
from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlencode, unquote, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

from .models import Course, Lecture, LectureArea, Resource
from .dates import annotate, contextual_evidence, merge, resource_evidence


def number(value):
    return int(value) if str(value).isdigit() else None


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if not unicodedata.combining(c))


def stable_url(url):
    """Persist only known stable navigation parameters, never access tokens."""
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or p.username or p.password:
        return ""
    query = parse_qs(p.query)
    keep = {k: v for k, v in query.items()
            if k in {"id", "section", "sectionid", "forcedownload", "redirect"}
            and all(x.isdigit() for x in v)}
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(keep, doseq=True), ""))


def safe_text(text):
    # Moodle labels sometimes display a full URL as their visible link text.
    return re.sub(r'https?://[^\s<>"\']+', lambda m: stable_url(m[0]), text)


def courses(html, base):
    found = {}
    for a in BeautifulSoup(html, "html.parser").select("a[href]"):
        url = urljoin(base, a["href"])
        p = urlsplit(url)
        cid = number(parse_qs(p.query).get("id", [None])[0])
        if p.netloc == urlsplit(base).netloc and p.path == urlsplit(base).path + "course/view.php" and cid and cid > 1:
            title = safe_text(a.get_text(" ", strip=True))
            if title:
                found.setdefault(cid, Course(cid, title, stable_url(url)))
    return list(found.values())


def lecture_title(title):
    return bool(re.search(r"\b(eloadas\w*|lectures?)\b", normalized(title)))


def areas(html, course):
    soup = BeautifulSoup(html, "html.parser")
    result = []
    # Multiple contexts can belong to activities; never choose the first one.
    contexts = set(re.findall(r'["\']contextid["\']\s*:\s*(\d+)', html))
    course_context = int(next(iter(contexts))) if len(contexts) == 1 else None
    for node in soup.select('li.section, .tile, [data-sectionid]'):
        if any('modtype_subsection' in p.get('class', []) or p.get('data-modtype') == 'subsection'
               for p in node.find_parents('li', class_='activity')):
            continue
        heading = node.select_one(".sectionname, .section-title, .tile-text, .tiletitle, h3, h4")
        title = safe_text(node.get("data-title") or (heading.get_text(" ", strip=True) if heading else ""))
        if not lecture_title(title):
            continue
        is_tile = "tile" in node.get("class", []) or bool(node.find_parent(class_="tiles"))
        sid = number(node.get("data-sectionid"))
        if is_tile and sid is None:
            # Tiles and their hidden section containers share a section NUMBER.
            # The container carries the distinct database section ID for AJAX.
            section_number = number(node.get("data-section"))
            matching_ids = {
                number(section.get("data-sectionid"))
                for section in soup.select(".section[data-section][data-sectionid]")
                if section_number is not None
                and number(section.get("data-section")) == section_number
                and number(section.get("data-sectionid")) is not None
            }
            if len(matching_ids) == 1:
                sid = matching_ids.pop()
        ctx = number(node.get("data-contextid")) or course_context
        link = heading.find("a", href=True) if heading else None
        url = stable_url(urljoin(course.url, link["href"])) if link else course.url
        if sid is None and link:
            sid = number(parse_qs(urlsplit(url).query).get("sectionid", [None])[0])
        issue = "Tiles needs explicit data-sectionid and course/section contextid metadata." if is_tile and (sid is None or ctx is None) else None
        candidate = LectureArea(title, "tiles" if is_tile else "section", url, sid, ctx, node.get("id"), issue)
        if candidate not in result:
            result.append(candidate)
    # Some courses expose their lecture area directly as a folder activity.
    for a in soup.select('a[href*="/mod/folder/view.php"]'):
        title = safe_text(a.get_text(" ", strip=True))
        if lecture_title(title) and not a.find_parent("li", class_="section"):
            result.append(LectureArea(title, "folder", stable_url(urljoin(course.url, a["href"]))))
    return result


def resource(title, url, modtype=None):
    url = stable_url(url)
    if not url:
        return None
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    path = unquote(p.path)
    if path.lower().endswith((".m3u8", ".mpd")):
        return None
    metadata = {}
    extension = PurePosixPath(path).suffix.lower().lstrip(".")
    if host == "kaltura.semmelweis.hu" and path.startswith("/media/"):
        kind = "kaltura"
        entry = path.rstrip("/").rsplit("/", 1)[-1]
        if re.fullmatch(r"[01]_[A-Za-z0-9]+", entry):
            metadata["entry_id"] = entry
    elif host == "zoom.us" or host.endswith(".zoom.us"):
        kind = "zoom"
    elif "pluginfile.php/" in path:
        kind = extension if extension in {"pdf", "ppt", "pptx", "pps", "mp3", "mp4", "m4a", "wav", "webm", "ppsx", "docx"} else "generic_file"
    else:
        kind = "generic_link"
    return Resource(safe_text(title), url, kind, modtype, metadata,
                    resource_evidence(safe_text(title), url))


def links(node, base, modtype=None):
    result, seen = [], set()
    for a in node.select("a[href]"):
        item = resource(a.get_text(" ", strip=True), urljoin(base, a["href"]), modtype)
        if item:
            item.date_evidence = merge(item.date_evidence, [e for e in contextual_evidence(a, '')
                                                           if e.source_type == 'ancestor_container_text'])
        if item and item.url not in seen:
            result.append(item)
            seen.add(item.url)
        elif item:
            previous = next(r for r in result if r.url == item.url)
            previous.date_evidence = merge(previous.date_evidence, item.date_evidence)
    return result


def lectures(html, base):
    result = []
    for node in BeautifulSoup(html, "html.parser").select("li.activity"):
        # A logical parent already collects descendant anchors. Only suppress
        # children of explicit owning activities, never similarly named siblings.
        if any(parent.get('data-modtype') in {'subsection', 'label'}
               or {'modtype_subsection', 'modtype_label'} & set(parent.get('class', []))
               for parent in node.find_parents('li', class_='activity')):
            continue
        mod = node.get("data-modtype") or next((c[8:] for c in node.get("class", []) if c.startswith("modtype_")), None)
        cmid = number(node.get("data-cmid"))
        if cmid is None:
            match = re.fullmatch(r"module-(\d+)", node.get("id", ""))
            cmid = int(match[1]) if match else None
        if not mod and cmid is None:
            continue
        heading = node.select_one(".instancename, h3, h4, strong")
        title = node.get("data-title") or (heading.get_text(" ", strip=True) if heading else node.get_text(" ", strip=True))
        metadata = {k: node[k] for k in ("data-modtype", "data-cmid", "data-contextid") if k in node.attrs}
        resources = links(node, base, mod)
        if mod == 'subsection' and node.select('li.activity'):
            # Expanded subsections include course/back/section-heading links.
            # Only their child activities supply lecture resources.
            children = {}
            for child in node.select('li.activity'):
                for item in links(child, base, child.get('data-modtype')):
                    children.setdefault(item.url, item)
            resources = list(children.values())
        result.append(annotate(Lecture(safe_text(title) or "Untitled activity", cmid=cmid,
                              context_id=number(node.get("data-contextid")),
                              resources=resources, metadata=metadata,
                              date_evidence=contextual_evidence(node, title))))
    return result
