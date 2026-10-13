"""Explicit context gate and term-specific group persistence; no credential data."""
import json
import re
from pathlib import Path
from planner.models import Context

DATA_DIR = Path(__file__).resolve().parent.parent / 'data'


class ContextQuestion(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


class ContextStore:
    def __init__(self, path=None):
        self.path = Path(path) if path else DATA_DIR / 'planning_context.json'

    def groups(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            return {k: v for k, v in data.items() if re.fullmatch(r'[0-9]{4}/[0-9]{2}/[12]', k)
                    and type(v) is int and 1 <= v <= 24}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def save(self, context):
        data = self.groups()
        data[context.term] = context.group
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
        temporary.replace(self.path)


def resolve_context(term, semester, group, terms):
    matches = [t for t in terms if t['label'] == term]
    if len(matches) != 1:
        raise ContextQuestion('term', 'Which academic term? Choose one exact live term label (for example 2026/27/1).')
    if type(semester) is not int or not 1 <= semester <= 12:
        raise ContextQuestion('semester', 'Which recommended semester? Enter a positive integer (1–12).')
    if type(group) is not int or not 1 <= group <= 24:
        raise ContextQuestion('group', 'Which student group for this academic term? Enter an integer from 1 to 24.')
    return Context(term=term, term_id=matches[0]['term_id'], semester=semester, group=group)


ORDINALS = dict(zip(('first second third fourth fifth sixth seventh eighth ninth tenth '
    'eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth '
    'nineteenth twentieth').split(), range(1, 21)))
ORDINALS.update({'első': 1, 'második': 2, 'harmadik': 3, 'negyedik': 4, 'ötödik': 5, 'hatodik': 6})
NUMBER = r'[+-]?[0-9]+(?:\.[0-9]+)?(?:st|nd|rd|th)?|' + '|'.join(ORDINALS)


def context_number(value):
    value = value.casefold()
    if value in ORDINALS:
        return ORDINALS[value]
    value = re.sub(r'(?:st|nd|rd|th)$', '', value)
    return value if '.' in value else int(value)


def context_from_text(message, draft, pending_field=None):
    patterns = {'term': None, 'semester': 'semester|félév', 'group': 'group|csoport'}
    result = dict(draft)
    for key, words in patterns.items():
        if key == 'term':
            values = set(re.findall(r'\b[0-9]{4}/[0-9]{2}/[0-9]+\b', message))
        else:
            primary = list(re.finditer(r'\b(?:' + words + r')\s*(?:is\s+|[:=]\s*)?(' + NUMBER + r')\b', message, re.I))
            suffix = [m for m in re.finditer(r'\b(' + NUMBER + r')\.?\s*(?:' + words + r')\b', message, re.I)
                      if not any(m.start() < p.end() and p.start() < m.end() for p in primary)]
            values = {context_number(m[1]) for m in (*primary, *suffix)}
        if len(values) > 1:
            result[key] = 'ambiguous'
        elif values:
            value = values.pop()
            if key == 'term' and value != result.get('term'):
                result['group'] = None
                result['semester'] = None
            result[key] = value
    # Only a direct answer to a specific pending numeric question can be bare.
    # Numbers in schedule preferences (e.g. "after 9") must not become context.
    if pending_field in ('semester', 'group'):
        answer = re.fullmatch(r"\s*(?:(?:it is|it's|the)\s+)?(" + NUMBER + r')[.!]?\s*', message, re.I)
        if answer:
            result[pending_field] = context_number(answer[1])
    return result
