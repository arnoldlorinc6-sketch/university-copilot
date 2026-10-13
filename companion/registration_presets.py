"""Per-user, sealed human intent and atomic, cross-process execution state.

DPAPI protects integrity under the current Windows account. It does not defend
against code already running as that user. No authentication material is stored.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import datetime
import base64
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
import uuid

from PySide6.QtCore import QLockFile
from companion.registration import CourseIntent, SubjectIntent

REGISTRATION_LATE_GRACE_SECONDS = 30
ACTIVE = frozenset({'installing', 'armed', 'executing'})
TERMINAL = frozenset({'completed', 'failed', 'blocked', 'missed', 'cancelled'})


class PresetError(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def valid_id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value):
        raise PresetError('Invalid registration preset identifier.')
    return value


def task_name(preset_id):
    return 'UniversityCopilot-Registration-' + valid_id(preset_id)


class WindowsDataProtector:
    """Seal non-secret preset bytes to this Windows account using DPAPI."""
    def _call(self, data, protect):
        if os.name != 'nt':
            raise PresetError('Persistent presets require Windows user data protection.')
        class Blob(ctypes.Structure):
            _fields_ = [('size', ctypes.c_ulong), ('data', ctypes.POINTER(ctypes.c_ubyte))]
        buffer = ctypes.create_string_buffer(data)
        source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
        result = Blob()
        library = ctypes.WinDLL('crypt32', use_last_error=True)
        function = library.CryptProtectData if protect else library.CryptUnprotectData
        function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(Blob)]
        function.restype = ctypes.c_int
        if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise PresetError('Preset protection could not be verified for this Windows user.')
        try:
            return ctypes.string_at(result.data, result.size)
        finally:
            free = ctypes.WinDLL('kernel32').LocalFree
            free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
            free(result.data)

    def seal(self, data):
        return self._call(data, True)

    def unseal(self, data):
        return self._call(data, False)


@dataclass(frozen=True)
class RegistrationPreset:
    schema: int
    id: str
    plan: tuple[SubjectIntent, ...]
    target: float
    wake_lead: int
    wake: float
    registration_local: str
    wake_local: str
    timezone: str
    armed_at: float
    task: str
    fingerprint: str
    state: str = 'installing'
    authorized: bool = True
    attempt_started_at: float | None = None
    late_seconds: float = 0
    summary: str = ''

    def binding(self):
        data = asdict(self)
        for key in ('fingerprint', 'state', 'authorized', 'attempt_started_at', 'late_seconds', 'summary'):
            data.pop(key)
        return data

    def digest(self):
        return hashlib.sha256(canonical(self.binding())).hexdigest()

    @classmethod
    def create(cls, plan, target, wake_lead=10, now=None):
        now = time.time() if now is None else now
        if type(wake_lead) is not int or not 1 <= wake_lead <= 30:
            raise PresetError('Wake lead must be 1–30 minutes.')
        wake = target - 60 * wake_lead
        if not math.isfinite(target) or wake <= now:
            raise PresetError('Choose a registration time with its wake time still in the future.')
        local = datetime.fromtimestamp(target).astimezone()
        wake_local = datetime.fromtimestamp(wake).astimezone()
        preset_id = uuid.uuid4().hex
        value = cls(1, preset_id, tuple(plan), target, wake_lead, wake, local.isoformat(),
                    wake_local.isoformat(), str(local.tzinfo), now, task_name(preset_id), '')
        return decode_preset(asdict(replace(value, fingerprint=value.digest())))


def decode_preset(data):
    """Strict whitelist; serialized dictionaries never become executor payloads."""
    try:
        if not isinstance(data, dict) or set(data) != set(RegistrationPreset.__dataclass_fields__):
            raise ValueError()
        data = dict(data)
        plan = []
        if not isinstance(data['plan'], (list, tuple)) or not 1 <= len(data['plan']) <= 100:
            raise ValueError()
        for row in data['plan']:
            if set(row) != set(SubjectIntent.__dataclass_fields__) or row['blocked']:
                raise ValueError()
            for key in ('term', 'category', 'curriculum', 'title', 'code', 'blocked'):
                if not isinstance(row[key], str) or len(row[key]) > 500 or any(ord(c) < 32 for c in row[key]):
                    raise ValueError()
            if not all(row[key].strip() for key in ('term', 'category', 'title', 'code')):
                raise ValueError()
            if not isinstance(row['courses'], (list, tuple)) or not 1 <= len(row['courses']) <= 30:
                raise ValueError()
            courses = []
            for course in row['courses']:
                if set(course) != {'kind', 'code'} or any(not isinstance(v, str) or not v.strip()
                        or len(v) > 200 or any(ord(c) < 32 for c in v) for v in course.values()):
                    raise ValueError()
                courses.append(CourseIntent(**course))
            plan.append(SubjectIntent(**dict(row, courses=tuple(courses))))
        data['plan'] = tuple(plan)
        p = RegistrationPreset(**data)
        valid_id(p.id)
        if type(p.schema) is not int or p.schema != 1 or p.task != task_name(p.id):
            raise ValueError()
        if p.state not in ACTIVE | TERMINAL or type(p.authorized) is not bool or p.authorized != (p.state in ACTIVE):
            raise ValueError()
        if type(p.wake_lead) is not int or not 1 <= p.wake_lead <= 30:
            raise ValueError()
        if any(type(v) not in (float, int) or not math.isfinite(v) for v in (p.target, p.wake, p.armed_at, p.late_seconds)):
            raise ValueError()
        if p.wake != p.target - p.wake_lead * 60 or not p.armed_at < p.wake < p.target:
            raise ValueError()
        if not isinstance(p.timezone, str) or not p.timezone or len(p.timezone) > 100:
            raise ValueError()
        for label, timestamp in ((p.registration_local, p.target), (p.wake_local, p.wake)):
            dt = datetime.fromisoformat(label)
            if dt.tzinfo is None or abs(dt.timestamp() - timestamp) > .001:
                raise ValueError()
        if p.attempt_started_at is not None and (type(p.attempt_started_at) not in (int, float)
                                                or not math.isfinite(p.attempt_started_at)):
            raise ValueError()
        if p.state == 'executing' and p.attempt_started_at is None:
            raise ValueError()
        if p.state in ('installing', 'armed') and p.attempt_started_at is not None:
            raise ValueError()
        if p.late_seconds < 0 or not isinstance(p.summary, str) or len(p.summary) > 100000:
            raise ValueError()
        if p.fingerprint != p.digest():
            raise ValueError()
        return p
    except (ValueError, TypeError, KeyError, OverflowError, OSError):
        raise PresetError('Preset is malformed or its authorization fingerprint does not match. No registration will run.') from None


class RegistrationPresetStore:
    def __init__(self, root=None, protector=None):
        base = os.environ.get('LOCALAPPDATA')
        self.root = Path(root) if root is not None else Path(base or Path.home() / 'AppData' / 'Local') / 'UniversityCopilot' / 'RegistrationPresets'
        self.protector = protector or WindowsDataProtector()

    def _path(self, preset_id):
        return self.root / (valid_id(preset_id) + '.json')

    @contextmanager
    def transaction(self):
        self.root.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(self.root / 'store.lock'))
        lock.setStaleLockTime(0)
        if not lock.tryLock(500):
            raise PresetError('Preset storage is busy. Try again after the other operation finishes.')
        try:
            yield
        finally:
            lock.unlock()

    def claim(self, preset_id):
        self.load(preset_id)
        lock = QLockFile(str(self.root / (valid_id(preset_id) + '.claim')))
        lock.setStaleLockTime(0)  # Dead-process detection remains; no age-based lock stealing.
        return lock if lock.tryLock(0) else None

    def load(self, preset_id):
        try:
            raw = self._path(preset_id).read_bytes()
            if len(raw) > 1500000:
                raise ValueError()
            wrapper = json.loads(raw)
            if set(wrapper) != {'preset', 'seal'}:
                raise ValueError()
            if self.protector.unseal(base64.b64decode(wrapper['seal'], validate=True)) != canonical(wrapper['preset']):
                raise ValueError()
            p = decode_preset(wrapper['preset'])
            if p.id != preset_id:
                raise ValueError()
            return p
        except Exception:
            raise PresetError('Preset could not be read or its authorization verified. No registration will run.') from None

    def all(self):
        return sorted((self.load(path.stem) for path in self.root.glob('*.json')), key=lambda p: p.armed_at)

    def _save(self, preset):
        preset = decode_preset(asdict(preset))
        data = asdict(preset)
        content = canonical({'preset': data, 'seal': base64.b64encode(self.protector.seal(canonical(data))).decode('ascii')})
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.root, prefix='.preset-', suffix='.tmp', delete=False) as stream:
                temporary = stream.name
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self._path(preset.id))
        finally:
            if temporary and os.path.exists(temporary):
                os.unlink(temporary)
        return preset

    def create(self, preset):
        with self.transaction():
            if any(p.state in ACTIVE for p in self.all()):
                raise PresetError('An active preset already exists. Cancel it before arming another.')
            if self._path(preset.id).exists():
                raise PresetError('This preset already exists.')
            return self._save(preset)

    def transition(self, preset_id, expected, state, **changes):
        if set(changes) - {'attempt_started_at', 'late_seconds', 'summary'}:
            raise PresetError('Authorized plan and times are immutable.')
        with self.transaction():
            p = self.load(preset_id)
            if p.state not in expected:
                raise PresetError('Preset state changed in another process; no new execution was authorized.')
            return self._save(replace(p, state=state, authorized=state in ACTIVE, **changes))
