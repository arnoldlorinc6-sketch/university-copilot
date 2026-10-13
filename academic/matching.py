"""Deterministic course-name matching; no fuzzy guesses or translated aliases."""
from dataclasses import dataclass
import re
import unicodedata


def normalized_name(value):
    value = unicodedata.normalize('NFKC', value).casefold()
    # Parenthesized course annotations are not part of the matching name.
    # Repeat for nested annotations; leave unmatched parentheses conservative.
    while re.search(r'\([^()]*\)', value):
        value = re.sub(r'\([^()]*\)', ' ', value)
    return ' '.join(''.join(' ' if unicodedata.category(c).startswith('P') else c for c in value).split())


YEAR = re.compile(r'(?<!\d)(20\d{2})\s*/\s*(20\d{2}|\d{2})(?:\s*/\s*([12]))?(?!\d)')
FACULTIES = {'aok', 'fok', 'gytk', 'etk', 'ekk'}


def faculty_tokens(text):
    plain = ''.join(c for c in unicodedata.normalize('NFKD', text.casefold()) if not unicodedata.combining(c))
    return frozenset(re.findall(r'(?<![a-z])(?:aok|fok|gytk|etk|ekk)(?![a-z])', plain))


def course_identity(name):
    years, semesters, valid = set(), set(), True
    for match in YEAR.finditer(name):
        start, end = int(match[1]), int(match[2])
        if end != (start + 1 if len(match[2]) == 4 else (start + 1) % 100):
            valid = False
        years.add(start)
        if match[3]:
            semesters.add(int(match[3]))
    core = YEAR.sub('', name)
    faculties = set()
    # Strip only known metadata, not language/group/program/lecture qualifiers.
    def metadata(match):
        text = match[1]
        tokens = faculty_tokens(text)
        rest = normalized_name(''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c)))
        if not rest or set(rest.split()) <= FACULTIES:
            faculties.update(tokens)
            return ''
        return match[0]
    core = re.sub(r'\(([^()]*)\)', metadata, core)
    return normalized_name(core), years, semesters, frozenset(faculties), valid


@dataclass(frozen=True)
class Resolution:
    status: str
    candidates: tuple = ()
    reason: str = ''


def resolve(subject, courses, training_name=''):
    term = re.fullmatch(r'(20\d{2})/(\d{2})/([12])', subject.term_label)
    if not term or (int(term[1]) + 1) % 100 != int(term[2]) or subject.diagnostics:
        return Resolution('manual', reason='Subject or term information needs confirmation.')
    wanted = normalized_name(subject.display_name)
    plausible = {}
    for course in courses:
        if not wanted or normalized_name(course.name) != wanted:
            continue
        plausible[course.course_id] = course
    choices = tuple(plausible.values())
    if len(choices) == 1:
        return Resolution('unique', choices, 'Unique name match, ignoring parentheses and letter case.')
    return Resolution('manual', choices, 'Several Moodle courses fit; choose one.' if len(choices) > 1 else
                      'No unambiguous name match. Choose the Moodle course for this subject.')


def binding_presentation(store, selected, subject_status, courses, course_status, training_name='', error=''):
    if subject_status == 'loading':
        return 'loading', 'Loading registered subjects…'
    if subject_status == 'error':
        return 'error', 'Registered subjects could not be loaded. Check Neptun sign-in and retry.'
    if selected is None:
        return 'idle', 'Select a registered subject.' if subject_status == 'idle' else 'No registered subjects available for this term.'
    if store is None or error:
        return 'error', error or 'Saved Moodle links could not be read. The existing file has been preserved.'
    binding = store.get(selected.term_label, selected.neptun_subject_id)
    if binding:
        if course_status == 'complete' and not any(c.course_id == binding.moodle_course_id for c in courses):
            return 'manual', 'Saved Moodle course is unavailable. Choose a replacement; the saved link has been preserved.'
        return 'linked', 'Moodle: ' + binding.moodle_course_name + (' · automatically linked' if binding.provenance == 'automatic_name_v1' else '')
    if course_status in ('idle', 'loading'):
        return 'loading', 'Loading Moodle courses to find a matching course…'
    if course_status != 'complete':
        return 'error', 'Moodle courses could not be loaded. Sign in to Moodle or reload its courses.'
    if subject_status == 'partial':
        return 'manual', 'Subject information is incomplete. Confirm the Moodle course for this subject.'
    return 'manual', resolve(selected, courses, training_name).reason
