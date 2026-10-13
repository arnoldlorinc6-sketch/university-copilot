"""Atomic primary bindings with explicit manual or deterministic-match provenance."""
from dataclasses import asdict
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

from .models import SourceBinding
from .matching import resolve, normalized_name


class BindingError(Exception):
    def __init__(self):
        super().__init__('Academic bindings could not be read or saved. The existing file was preserved.')


def clean_text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 500:
        raise ValueError()
    if re.search(r'(?i)<|>|https?://|sesskey|authstate|samlresponse|relaystate|bearer|password|cookie|token[=:]', value):
        raise ValueError()
    return value


def suggestions(name, courses):
    wanted = normalized_name(name)
    return tuple(c for c in courses if wanted and normalized_name(c.name) == wanted)


class BindingStore:
    def __init__(self, path=None):
        base = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
        self.path = Path(path) if path is not None else base / 'UniversityCopilot' / 'Academic' / 'bindings.json'
        self._records = self._load()

    @staticmethod
    def _validate(value):
        if not isinstance(value, dict) or set(value) != set(SourceBinding.__dataclass_fields__):
            raise ValueError()
        for key, item in value.items():
            if key == 'moodle_course_id':
                if type(item) is not int or item <= 1:
                    raise ValueError()
            else:
                clean_text(item)
        if (value['binding_status'], value['role']) != ('confirmed', 'primary') or value['provenance'] not in ('user_confirmed', 'automatic_name_v1'):
            raise ValueError()
        datetime.fromisoformat(value['created_at'])
        datetime.fromisoformat(value['updated_at'])
        return SourceBinding(**value)

    def _load(self):
        try:
            if not self.path.exists():
                return {}
            if self.path.stat().st_size > 1_000_000:
                raise ValueError()
            body = json.loads(self.path.read_text(encoding='utf-8'))
            if set(body) != {'version', 'bindings'} or body['version'] != 1 or not isinstance(body['bindings'], list):
                raise ValueError()
            records = {}
            for raw in body['bindings']:
                record = self._validate(raw)
                key = (record.term_label, record.neptun_subject_id)
                if key in records:
                    raise ValueError()
                records[key] = record
            return records
        except Exception:
            raise BindingError() from None

    def get(self, term, subject_id):
        return self._records.get((term, subject_id))

    def for_term(self, term):
        return tuple(value for key, value in sorted(self._records.items()) if key[0] == term)

    def _save(self, records):
        temporary = None
        try:
            # Validate every persisted field, including records loaded previously.
            rows = [asdict(records[k]) for k in sorted(records)]
            for row in rows:
                self._validate(row)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.path.parent,
                                             prefix='.bindings-', suffix='.tmp', delete=False) as stream:
                temporary = stream.name
                json.dump({'version': 1, 'bindings': rows}, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            self._records = records
        except Exception:
            raise BindingError() from None
        finally:
            if temporary and os.path.exists(temporary):
                try:
                    os.unlink(temporary)
                except OSError:
                    pass  # Preserve the sanitized save error if cleanup also fails.

    def set(self, subject, course):
        key = (subject.term_label, subject.neptun_subject_id)
        old = self._records.get(key)
        now = datetime.now().isoformat(timespec='seconds')
        record = SourceBinding(old.binding_id if old else uuid4().hex, subject.neptun_subject_id,
            subject.neptun_subject_name, subject.term_label, course.course_id, course.name,
            old.created_at if old else now, now)
        self._save(dict(self._records) | {key: record})
        return record

    def remove(self, term, subject_id):
        records = dict(self._records)
        records.pop((term, subject_id), None)
        self._save(records)

    def bind_unique(self, subjects, courses, training_name=''):
        """One atomic batch using the current inventory as the subject-ID authority."""
        subjects = tuple(subjects)
        live_keys = {(subject.term_label, subject.neptun_subject_id) for subject in subjects}
        records = dict(self._records)
        changed = False

        # Neptun can return a new subject ID for a subject seen in an earlier
        # session. Once the current ID already has a binding, discard only
        # equivalent historical claimants that are absent from this inventory.
        for subject in subjects:
            key = (subject.term_label, subject.neptun_subject_id)
            current = records.get(key)
            if current is None:
                continue
            wanted = normalized_name(subject.neptun_subject_name)
            stale = [old_key for old_key, binding in records.items()
                if old_key != key and old_key not in live_keys
                and binding.term_label == subject.term_label
                and binding.moodle_course_id == current.moodle_course_id
                and normalized_name(binding.neptun_subject_name) == wanted]
            for old_key in stale:
                records.pop(old_key)
                changed = True

        proposals = {}
        for subject in subjects:
            if self.get(subject.term_label, subject.neptun_subject_id):
                continue
            resolution = resolve(subject, courses, training_name)
            if resolution.status == 'unique':
                course = resolution.candidates[0]
                proposals.setdefault((subject.term_label, course.course_id), []).append((subject, course))
        added = []
        for (term, course_id), matches in proposals.items():
            if len(matches) != 1:
                continue
            subject, course = matches[0]
            wanted = normalized_name(subject.neptun_subject_name)
            occupants = [(key, binding) for key, binding in records.items()
                if binding.term_label == term and binding.moodle_course_id == course_id]
            stale = [(key, binding) for key, binding in occupants
                if key not in live_keys and normalized_name(binding.neptun_subject_name) == wanted]
            stale_keys = {key for key, _ in stale}
            if any(key not in stale_keys for key, _ in occupants):
                continue
            inherited = max((binding for _, binding in stale),
                key=lambda binding: (binding.provenance == 'user_confirmed', binding.updated_at), default=None)
            for old_key in stale_keys:
                records.pop(old_key)
            now = datetime.now().isoformat(timespec='microseconds')
            record = SourceBinding(inherited.binding_id if inherited else uuid4().hex,
                subject.neptun_subject_id, subject.neptun_subject_name, term, course.course_id, course.name,
                inherited.created_at if inherited else now, now,
                provenance=inherited.provenance if inherited else 'automatic_name_v1')
            records[(term, subject.neptun_subject_id)] = record
            added.append(record)
            changed = True
        if changed:
            self._save(records)
        return tuple(added)
