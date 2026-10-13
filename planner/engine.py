"""No model calls: bounded enumeration, hard rules and explicit integer scores."""
from itertools import product
import re
from planner.models import Meeting, Candidate, Evaluation

WEEKDAYS = ('Hétfő', 'Kedd', 'Szerda', 'Csütörtök', 'Péntek', 'Szombat', 'Vasárnap')


def normalize_meetings(infos):
    meetings, unknown = [], False
    if not isinstance(infos, list) or not infos:
        return (), True
    for info in infos:
        try:
            if not isinstance(info, dict):
                raise ValueError()
            day = info.get('dayOfWeek')
            label = str(info.get('dayOfWeekText', '')).casefold()
            label_day = next((i for i, name in enumerate(WEEKDAYS, 1) if name.casefold() == label), None)
            if type(day) is not int or not 1 <= day <= 7:
                day = label_day
            elif label_day is not None and day != label_day:
                raise ValueError()
            values = []
            for key in ('startTime', 'endTime'):
                match = re.fullmatch(r'([01]?\d|2[0-3]):([0-5]\d)(?::00)?', str(info.get(key, '')))
                if not match:
                    raise ValueError()
                values.append(int(match[1]) * 60 + int(match[2]))
            if values[0] >= values[1]:
                raise ValueError()
            meetings.append(Meeting(day=day, start=values[0], end=values[1]))
        except (ValueError, TypeError):
            unknown = True
    return tuple(sorted(set(meetings), key=lambda m: (m.day, m.start, m.end))), unknown or not meetings


def numeric_code(code):
    return int(code) if re.fullmatch(r'[0-9]+', code.strip()) else None


def eligible(course, group):
    kind = course.kind.strip().casefold()
    if kind == 'elmélet':
        return numeric_code(course.code) == (1 if group <= 12 else 2)
    if kind == 'gyakorlat':
        return numeric_code(course.code.split('/')[0]) == group
    return False


def overlaps(left, right):
    return left.day == right.day and left.start < right.end and right.start < left.end


def conflicts(courses):
    entries = [(c, m) for c in courses for m in c.meetings]
    return [(a, b) for i, (a, x) in enumerate(entries) for b, y in entries[i + 1:]
            if overlaps(x, y)]


def score(courses, preferences):
    gaps = early = 0
    for day in range(1, 8):
        intervals = sorted((m.start, m.end) for c in courses for m in c.meetings if m.day == day)
        gaps += sum(max(0, b[0] - a[1]) for a, b in zip(intervals, intervals[1:]))
        early += sum(max(0, preferences.earliest_start - start) for start, _ in intervals)
    return gaps, early, (gaps if preferences.minimize_gaps else 0) + early


def duplicate_key(subject):
    # Same title alone is insufficient. Only same-family codes in this confirmed
    # catalogue context can satisfy one another's missing-course requirement.
    family = re.sub(r'[0-9]+', '', subject.code).casefold()
    return (' '.join(subject.title.casefold().split()), subject.category, subject.semester, family) if subject.title and family else (subject.reference,)


def subject_choices(context, subject, available, other_choices):
    pools, issues, trace = [], [], []
    name = subject.title or subject.code
    if not available:
        return pools, [f'{name}: course list is empty.'], trace
    kinds = sorted({c.kind.strip().casefold() for c in available})
    for kind in kinds:
        group_courses = [c for c in available if c.kind.strip().casefold() == kind and c.signed is not True]
        display_kind = next(c.kind for c in available if c.kind.strip().casefold() == kind)
        selected = other_choices.get((subject.code, display_kind))
        if kind == 'vizsgakurzus' and selected in (None, 'SKIP'):
            trace.append(f'{name}: optional Vizsgakurzus omitted.')
            continue
        if kind in ('elmélet', 'gyakorlat'):
            if not subject.mandatory:
                choices = group_courses  # User-requested subjects outside Mintatantervi.
            elif kind == 'elmélet' and len(group_courses) == 1:
                choices = group_courses
                trace.append(f'{name}: sole lecture {choices[0].code} selected.')
            elif kind == 'elmélet' and len(group_courses) != 2:
                choices = []
                issues.append(f'{name}: expected one or two lectures; selection needs clarification.')
            else:
                choices = [c for c in group_courses if eligible(c, context.group)]
            if not choices:
                issues.append(f'{name} {display_kind}: no eligible course for group {context.group}.')
        else:
            if selected == 'SKIP':
                continue
            choices = [c for c in group_courses if c.code == selected]
            if not choices:
                issues.append(f'{name} {display_kind}: explicit user choice required; no automatic group rule.')
        if choices:
            pools.append(tuple(sorted(choices, key=lambda c: (c.code, c.reference))))
    return pools, issues, trace


def evaluate(context, subjects, courses, fixed, request, *, coverage, other_choices=None, limit=5000):
    other_choices = other_choices or {}
    subjects = list(subjects)
    by_ref = {s.reference: s for s in subjects}
    def label(c):
        s = by_ref.get(c.subject_reference)
        return f'{s.title or s.code if s else c.subject_reference} {c.kind} {c.code}'

    unknown_fixed = [f'Felvéve {label(c)}: time unavailable' for c in fixed if c.time_unknown]
    unresolved, notices, trace, pools = [], [], [], []
    if conflicts(fixed):
        unresolved.append('Already registered courses overlap; their fixed times are still displayed.')
    registered = {s.reference for s in subjects if s.registered is True or
                  any(c.signed is True for c in courses.get(s.reference, ()))}
    prepared = {s.reference: subject_choices(context, s, courses.get(s.reference, ()), other_choices)
                for s in subjects if s.reference not in registered and
                (s.category != 'Mintatantervi' or s.mandatory)}
    groups = {}
    for s in subjects:
        groups.setdefault(duplicate_key(s), []).append(s)
    ambiguous = set()
    for siblings in groups.values():
        usable = [s for s in siblings if s.reference in prepared and prepared[s.reference][0]
                  and not prepared[s.reference][1]]
        if len(usable) > 1 and not any(s.reference in registered for s in siblings):
            ambiguous.update(s.reference for s in siblings)
            unresolved.append(f'{siblings[0].title}: multiple suitable catalogue entries; choose an exact subject code.')

    for subject in subjects:
        name, ref = subject.title or subject.code, subject.reference
        if ref in registered:
            trace.append(f'{name}: Felvéve; fixed, not a new selection.')
            continue
        if subject.category == 'Mintatantervi' and not subject.mandatory:
            notices.append(f'{name}: {subject.requirement_type or "subject type unavailable"}; not included in mandatory selections.')
            continue
        if ref in ambiguous:
            continue
        subject_pools, issues, decisions = prepared[ref]
        siblings = [s for s in groups[duplicate_key(subject)] if s.reference != ref]
        registered_sibling = any(s.reference in registered for s in siblings)
        usable_sibling = any(s.reference in prepared and prepared[s.reference][0] and
                             not prepared[s.reference][1] for s in siblings)
        if registered_sibling or issues and usable_sibling:
            trace.append(f'{name}: duplicate entry covered by its registered or suitable counterpart.')
            continue
        if not subject.code:
            issues = [*issues, f'{name}: subject code unavailable; cannot save a registration selection.']
        if subject.registered is None:
            issues = [*issues, f'{name}: registration state unavailable.']
        unresolved.extend(issues)
        trace.extend(decisions)
        pools.extend(subject_pools)

    options, visited, truncated, rejected = [], 0, False, 0
    conflict_examples = []
    for combination in product(*pools):  # Includes one fixed-only layout when pools are empty.
        if visited >= limit:
            truncated = True
            break
        visited += 1
        collisions = [(a, b) for a, b in conflicts((*fixed, *combination))
                      if a in combination or b in combination]
        if collisions:
            rejected += 1
            if len(conflict_examples) < 5:
                a, b = collisions[0]
                conflict_examples.append(f'Collision: {label(a)} and {label(b)}.')
            continue
        unknowns = list(unknown_fixed)
        for c in combination:
            if c.time_unknown:
                unknowns.append(f'{label(c)}: time unavailable or partially invalid.')
            if c.signed is None:
                unknowns.append(f'{label(c)}: registration state unavailable.')
        gaps, early, total = score((*fixed, *combination), request.preferences)
        options.append(Candidate(reference='', courses=tuple(combination), fixed=tuple(fixed),
            unknowns=tuple(unknowns), unresolved=tuple(dict.fromkeys(unresolved)), complete=not unresolved,
            trace=tuple(trace), gap_minutes=gaps, early_minutes=early,
            score=total, verified=not unknowns and not unresolved))
        options.sort(key=lambda c: (not c.verified, len(c.unknowns), c.score, tuple(x.code for x in c.courses)))
        del options[request.max_options:]
    if not options:
        gaps, early, total = score(fixed, request.preferences)
        options.append(Candidate(reference='', courses=(), fixed=tuple(fixed), unknowns=tuple(unknown_fixed),
            unresolved=tuple(dict.fromkeys([*unresolved, 'No compatible new-course combination found; showing registered classes only.', *conflict_examples])),
            complete=False, verified=False, trace=tuple(trace), gap_minutes=gaps, early_minutes=early, score=total))
    explanations = [*notices, *dict.fromkeys(unresolved), f'{rejected} combinations rejected for overlaps.',
                    *dict.fromkeys(conflict_examples), *unknown_fixed]
    if truncated:
        explanations.append(f'Search truncated after {limit} combinations; ranking covers only explored combinations.')
    return Evaluation(candidates=tuple(c.model_copy(update={'reference': f'option-{i}'}) for i, c in enumerate(options, 1)),
                      explanations=tuple(explanations), truncated=truncated, visited=visited, coverage=coverage)


