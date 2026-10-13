"""Private staging and independently published, hash-verified components."""
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4
from .models import LocalArtifact, MaterialError, POLICY, identity
from .timeline import app_root
from moodle_acquisition.download import safe_filename


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


CATALOG = 'artifact_catalog.json'


def local_subject_id(target):
    """Return the persistent Academic binding identity, never a live Neptun ID."""
    return target.local_subject_id or str(target.binding_revision).split(':', 1)[0]


def lecture_key(target):
    """Stable local lecture identity independent of a Neptun login session."""
    when = target.occurrence_start_local or target.occurrence_date
    scope = ('topic' if target.undated else
             when.isoformat() if when and hasattr(when, 'isoformat') else str(when) if when else
             f'{target.start}:{target.end}')
    return identity(['lecture-v1', local_subject_id(target), target.term_label,
                     target.moodle_course_id, scope, target.course_code, target.course_type])


def bundle_key(target, source_id, component):
    """Durable component ID; display text and session IDs are intentionally absent."""
    return identity(['artifact-v2', local_subject_id(target), target.term_label,
                     target.moodle_course_id, source_id, component, POLICY])


def legacy_bundle_key(target, source_id, component):
    """v1 identity retained only for one-time note/source migration."""
    return identity([asdict(target), source_id, component, POLICY])


def prefix(target, source_id):
    name = safe_filename('https://local/' + target.subject_name.replace('/', '_').replace('\\', '_'))[:45]
    day = 'topic' if target.undated else str(target.occurrence_date or target.start)
    return f'{name}_{day}_{source_id[:10]}'


def _safe_part(value, limit=80):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value)).strip(' .')
    value = re.sub(r'\s+', ' ', value) or 'Material'
    if value.casefold() in {'con', 'prn', 'aux', 'nul'} or re.fullmatch(r'(com|lpt)[1-9]', value, re.I):
        value = '_' + value
    return value[:limit].rstrip(' .')


def material_date(target, date_hint=''):
    value = date_hint or target.occurrence_date or target.occurrence_start_local or target.start
    if target.undated or not value:
        return 'topic'
    if isinstance(value, str):
        value = value[:10]
        try:
            return datetime.fromisoformat(value).strftime('%Y.%m.%d')
        except ValueError:
            return _safe_part(value, 20)
    return value.strftime('%Y.%m.%d')


def folder_name(target, component, key, date_hint=''):
    kind = 'audio' if component == 'recording' else 'slides'
    base = f'{_safe_part(target.subject_name, 70)}-{material_date(target, date_hint)}-{kind}'
    if target.same_day_count > 1 and target.occurrence_start_local:
        base += '-' + target.occurrence_start_local.strftime('%H%M')
    return base[:150].rstrip(' .')


def lecture_notes_folder_name(target):
    """Readable note directory; durable identity remains the separate lecture key."""
    base = f'{_safe_part(target.subject_name, 90)} {material_date(target)} lecture notes'
    if target.same_day_count > 1 and target.occurrence_start_local:
        base += ' ' + target.occurrence_start_local.strftime('%H%M')
    return base[:180].rstrip(' .')


class ArtifactStore:
    def __init__(self, root=None):
        self.root = Path(root or app_root()).resolve()

    def owned(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise MaterialError('filesystem_failed')
        return path

    def valid(self, artifact):
        try:
            path = self.owned(artifact.root_relative_path)
            return path.is_file() and path.stat().st_size == artifact.byte_size and digest(path) == artifact.sha256
        except (OSError, MaterialError):
            return False

    def _catalog(self):
        try:
            path = self.owned(CATALOG)
            if not path.exists():
                return {}
            body = json.loads(path.read_text(encoding='utf-8'))
            if set(body) != {'version', 'entries'} or body['version'] != 1 or not isinstance(body['entries'], dict):
                return {}
            return {str(key): str(value) for key, value in body['entries'].items()
                    if re.fullmatch(r'[0-9a-f]{64}', str(key)) and isinstance(value, str)
                    and '/' not in value and '\\' not in value and value not in ('', '.', '..')}
        except (OSError, ValueError, TypeError, MaterialError):
            return {}

    def _save_catalog(self, entries):
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.owned(CATALOG)
        temporary = path.with_name('.artifact-catalog-' + uuid4().hex + '.tmp')
        try:
            temporary.write_text(json.dumps({'version': 1, 'entries': entries}, ensure_ascii=False,
                                            sort_keys=True, indent=2), encoding='utf-8')
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _manifest_dir(self, key):
        entries = self._catalog()
        candidates = []
        if key in entries:
            candidates.append(entries[key])
        candidates.append(key)  # v1 hash-named layout
        try:
            candidates.extend(child.name for child in self.root.iterdir() if child.is_dir()
                              and child.name not in ('.staging', 'lecture_notes'))
        except OSError:
            pass
        for name in dict.fromkeys(candidates):
            try:
                path = self.owned(name)
                data = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
                if data.get('key') == key:
                    return name, data
            except (OSError, ValueError, TypeError, MaterialError):
                continue
        return None, None

    def cached(self, key):
        try:
            _, data = self._manifest_dir(key)
            if data is None:
                return ()
            if data['key'] != key or data['policy'] != POLICY:
                return ()
            items = tuple(LocalArtifact(**a) for a in data['artifacts'])
            return items if items and all(self.valid(a) for a in items) else ()
        except (ValueError, OSError, KeyError, TypeError, MaterialError):
            return ()

    def cleanup(self):
        # Only old private staging. Never remove a published directory or another active job.
        stage_root = self.owned('.staging')
        if stage_root.exists():
            for child in stage_root.iterdir():
                resolved = child.resolve()
                if (resolved.is_relative_to(stage_root) and not child.is_symlink() and child.is_dir()
                        and datetime.now().timestamp() - child.stat().st_mtime > 86400):
                    shutil.rmtree(resolved)

    @contextmanager
    def staging(self):
        root = self.owned('.staging')
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='job-', dir=root) as name:
            yield Path(name)

    def _destination(self, target, component, key, date_hint=''):
        if not re.fullmatch(r'[0-9a-f]{64}', key):
            return key  # Small synthetic keys keep focused fixture paths readable.
        base = folder_name(target, component, key, date_hint)
        name = base
        index = 0
        while True:
            path = self.owned(name)
            if not path.exists():
                return name
            try:
                body = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
                if body.get('key') == key:
                    return name
            except (OSError, ValueError, TypeError):
                pass
            index += 1
            suffix = key[:8] if index == 1 else f'{key[:8]}-{index}'
            name = f'{base[:140]}-{suffix}'

    def publish(self, stage, key, source_id, files, target, cancelled, *, component='slides',
                date_hint='', replace=False):
        if cancelled():
            raise MaterialError('cancelled')
        cached = self.cached(key)
        if cached and not replace:
            return cached
        existing_name, _ = self._manifest_dir(key)
        name = existing_name or self._destination(target, component, key, date_hint)
        final = self.owned(name)
        if final.exists():
            # Preserve a damaged snapshot for inspection; do not blindly overwrite it.
            if not replace:
                raise MaterialError('filesystem_failed')
        items = []
        for path, kind, timing in files:
            if path.resolve().parent != stage.resolve() or not path.is_file() or path.stat().st_size <= 0:
                raise MaterialError('filesystem_failed')
            items.append(LocalArtifact(f'{name}/{path.name}', kind, path.stat().st_size, digest(path), source_id,
                                       datetime.now(timezone.utc).isoformat(), **timing))
        if not items:
            raise MaterialError('filesystem_failed')
        manifest = {'version': 2, 'key': key, 'policy': POLICY, 'component': component,
                    'lecture_key': lecture_key(target), 'target': asdict(target),
                    'source_identity': source_id, 'artifacts': [asdict(a) for a in items]}
        (stage / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, default=str), encoding='utf-8')
        if cancelled():
            raise MaterialError('cancelled')
        backup = None
        try:
            if final.exists():
                backup = self.owned('.staging') / ('replaced-' + uuid4().hex)
                final.rename(backup)
            stage.rename(final)
            entries = self._catalog()
            entries[key] = name
            self._save_catalog(entries)
        except Exception:
            if backup is not None and backup.exists():
                if final.exists():
                    shutil.rmtree(final, ignore_errors=True)
                backup.rename(final)
            raise MaterialError('filesystem_failed') from None
        if backup is not None and backup.exists():
            shutil.rmtree(backup)
        # TemporaryDirectory's original path no longer exists; published files are retained.
        return tuple(items)
