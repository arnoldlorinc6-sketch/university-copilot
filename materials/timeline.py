"""Explicit semester ranges and bounded Calendar composition; no inferred bounds."""
from dataclasses import dataclass, asdict
from datetime import date, timedelta
import json
import os
from pathlib import Path
from time import monotonic
from .models import identity
from moodle_acquisition.parsing import normalized


def app_root():
    return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / 'UniversityCopilot' / 'Materials'


@dataclass(frozen=True)
class SemesterRange:
    start: date
    end: date
    numbered: bool = False
    provenance: str = 'user_confirmed_teaching_period'

    def __post_init__(self):
        if not 1 <= (self.end - self.start).days + 1 <= 240:
            raise ValueError('Choose a teaching period of 1 to 240 days.')
        if self.provenance != 'user_confirmed_teaching_period':
            raise ValueError('Unverified teaching period.')


@dataclass(frozen=True)
class BrowsingRange:
    start: date
    end: date
    numbered: bool = False
    provenance: str = 'export_term_interval'

    def __post_init__(self):
        if not 1 <= (self.end - self.start).days + 1 <= 240 or self.numbered or self.provenance != 'export_term_interval':
            raise ValueError('Invalid export browsing interval.')


class RangeStore:
    def __init__(self, root=None):
        self.path = Path(root or app_root()) / 'teaching_ranges.json'

    def load(self, scope):
        try:
            raw = json.loads(self.path.read_text(encoding='utf-8'))[identity(scope)]
            return SemesterRange(date.fromisoformat(raw['start']), date.fromisoformat(raw['end']),
                                 raw['numbered'] is True, raw['provenance'])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self, scope, interval):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8')) if self.path.exists() else {}
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, OSError):
            raise ValueError('Saved teaching ranges could not be read; existing file preserved.') from None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data[identity(scope)] = asdict(interval)
        temporary = self.path.with_suffix('.tmp')
        try:
            temporary.write_text(json.dumps(data, default=str), encoding='utf-8')
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)


def windows(start, end, days=28):
    if not 1 <= days <= 35:
        raise ValueError('Calendar window exceeds the safe limit.')
    while start <= end:
        last = min(end, start + timedelta(days=days - 1))
        yield start, last
        start = last + timedelta(days=1)


def weeks(interval):
    monday = interval.start - timedelta(days=interval.start.weekday())
    result = []
    index = 1
    while monday <= interval.end:
        start, end = max(monday, interval.start), min(monday + timedelta(days=6), interval.end)
        label = (f'{start:%b %d, %Y}–{end:%b %d, %Y}' if start.year != end.year
                 else f'{start:%b %d}–{end:%b %d, %Y}')
        result.append((('Week ' + str(index) + ' — ' if interval.numbered else '') + label, start, end))
        monday += timedelta(days=7)
        index += 1
    return tuple(result)


@dataclass(frozen=True)
class Coverage:
    start: date
    end: date
    status: str


@dataclass(frozen=True)
class Timeline:
    events: tuple = ()
    coverage: tuple[Coverage, ...] = ()
    training_ids: tuple = ()


class SemesterReader:
    def __init__(self, reader, generation, term_id, cache=None):
        self.reader, self.generation, self.term_id = reader, generation, term_id
        self.cache = {} if cache is None else cache

    def read(self, interval, cancelled, refresh=False):
        trainings = tuple(t.source_id for t in self.reader.list_trainings() if t.active)
        if len(trainings) != 1:
            raise ValueError('Ambiguous training')
        events, coverage = {}, []
        stopped = False
        for index, (start, end) in enumerate(windows(interval.start, interval.end)):
            if stopped or cancelled.is_set():
                coverage.append(Coverage(start, end, 'unloaded'))
                continue
            if index and cancelled.wait(.3):
                coverage.append(Coverage(start, end, 'unloaded'))
                continue
            key = (self.generation, trainings, self.term_id, start, end)
            try:
                cached = self.cache.get(key)
                if refresh or cached is None or monotonic() - cached[0] > 300:
                    result = self.reader.read_classes(start, end, trainings, refresh=refresh)
                    self.cache[key] = (monotonic(), result)
                else:
                    result = cached[1]
                coverage.append(Coverage(start, end, result.status))
                for event in result.events:
                    events[(event.training_source_id, event.source_event_id)] = event
            except Exception as error:
                self.cache.pop(key, None)
                coverage.append(Coverage(start, end, 'failed'))
                stopped = getattr(error, 'code', '') in ('auth_required', 'cancelled')
        return Timeline(tuple(sorted(events.values(), key=lambda e: (e.start_local, e.source_event_id))), tuple(coverage), trainings)


def occurrences(timeline, subject_id, start, end):
    return tuple(e for e in timeline.events if e.subject_source_id == subject_id
                 and start <= e.start_local.date() <= end
                 and normalized(e.course_type).strip() in ('elmelet', 'lecture', 'eloadas'))


def lecture_number_dates(timeline, subject_id, interval, selected=None):
    """Build a session-local lecture-number/date map from live Calendar events."""
    if interval is None or selected is None:
        return ()
    if timeline.coverage and any(item.status != 'complete' for item in timeline.coverage):
        return ()
    rows = list(occurrences(timeline, subject_id, interval.start, interval.end))
    course_id = getattr(selected, 'course_source_id', '')
    course_code = getattr(selected, 'course_code', '')
    narrowed = [e for e in rows if course_id and getattr(e, 'course_source_id', '') == course_id]
    if not narrowed:
        narrowed = [e for e in rows if course_code and getattr(e, 'course_code', '') == course_code]
    if narrowed:
        rows = narrowed
    rows.sort(key=lambda e: (e.start_local, e.source_event_id))
    return tuple((index, event.start_local.date()) for index, event in enumerate(rows, 1))
