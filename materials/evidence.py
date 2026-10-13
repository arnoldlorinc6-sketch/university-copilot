"""Material-specific evidence enrichment; reuse the acquisition date parser."""
from dataclasses import replace
import re
from urllib.parse import unquote, urlsplit

from moodle_acquisition.dates import course_years, resource_evidence, merge
from moodle_acquisition.parsing import normalized
from moodle_acquisition.assignments import display_text


def academic_years(title):
    """One explicit compatible academic year, never the selected/system year."""
    pairs = re.findall(r'(?<!\d)((?:19|20)\d{2})/((?:19|20)\d{2}|\d{2})(?!\d)', title)
    if len(set(pairs)) != 1:
        return ()
    first, last = pairs[0]
    if int(last) != (int(first) + 1 if len(last) == 4 else (int(first) + 1) % 100):
        return ()
    return course_years(first + '/' + last)


def filename(item):
    path = urlsplit(item.url).path
    return display_text(unquote(path.rsplit('/', 1)[-1])) if 'pluginfile.php/' in path else ''


def enrich(item, years, *, folder=False):
    parsed = resource_evidence(item.title, item.url, years)
    # The filename is typed evidence. Arbitrary numeric path segments are not.
    file_dates = {e.date for e in parsed if e.source_type == 'filename'}
    parsed = [e for e in parsed if e.source_type != 'stable_url_path' or e.date in file_dates]
    inherited = [e for e in item.date_evidence
                 if e.source_type not in ('filename', 'stable_url_path', 'resource_title')
                 and not (e.source_type == 'ancestor_container_text'
                          and (folder or e.origin.startswith('module-') or e.origin == 'resolved_lecture'))]
    return replace(item, date_evidence=merge(inherited, parsed))


def numbered_lecture(title):
    text = normalized(title)
    return bool(re.search(r'\blecture\s*\d+\b|\b\d+\.\s*eloadas\b|\beloadas\s*\d+\b', text))
