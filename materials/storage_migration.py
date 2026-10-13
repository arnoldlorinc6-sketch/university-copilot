"""One-time migration for pre-readable Materials storage.

This module handles local files only. It never opens either authenticated session.
"""
from dataclasses import fields
from datetime import date, datetime
import hashlib
import json
from pathlib import Path
import re
import shutil

from .artifacts import ArtifactStore, lecture_key
from .models import MaterialTarget


HEX = re.compile(r'^[0-9a-f]{64}$')


def _target(raw):
    allowed = {item.name for item in fields(MaterialTarget)}
    values = {key: value for key, value in raw.items() if key in allowed}
    for key in ('start', 'end', 'occurrence_date'):
        if values.get(key) and isinstance(values[key], str):
            values[key] = date.fromisoformat(values[key][:10])
    for key in ('occurrence_start_local', 'occurrence_end_local'):
        if values.get(key) and isinstance(values[key], str):
            values[key] = datetime.fromisoformat(values[key])
    values.setdefault('local_subject_id', str(values.get('binding_revision', '')).split(':', 1)[0])
    return MaterialTarget(**values)


def _legacy_note_key(paths):
    data = [(str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns) for path in paths]
    return hashlib.sha256(json.dumps(data, ensure_ascii=True).encode()).hexdigest()


def migrate_notes(root=None, backup_root=None):
    """Attach existing note directories to stable lecture IDs and back them up."""
    store = ArtifactStore(root)
    notes = store.root / 'lecture_notes'
    report = {'backed_up': False, 'migrated': 0, 'archived': 0, 'unmatched': 0, 'collisions': 0}
    if not notes.is_dir():
        return report
    backup = Path(backup_root) if backup_root else store.root.parent / 'Backups' / 'lecture_notes-before-readable-storage'
    if not backup.exists():
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(notes, backup)
        report['backed_up'] = True

    grouped = {}
    for directory in store.root.iterdir():
        if not directory.is_dir() or not HEX.fullmatch(directory.name):
            continue
        try:
            manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
            target = _target(manifest['target'])
            artifacts = manifest['artifacts']
        except (OSError, ValueError, TypeError, KeyError):
            continue
        group = grouped.setdefault(lecture_key(target), {'target': target, 'slides': [], 'audio': []})
        for raw in artifacts:
            path = store.owned(raw['root_relative_path'])
            if not path.is_file():
                continue
            kind = 'slides' if ('pdf' in raw.get('media_type', '').casefold() or path.suffix.casefold() == '.pdf') else 'audio'
            group[kind].append(path)

    note_dirs = tuple(child for child in notes.iterdir() if child.is_dir() and HEX.fullmatch(child.name))
    assignments = {}
    for stable, group in grouped.items():
        if not group['slides'] or not group['audio']:
            continue
        # Exact v0 output key, considering every duplicate legacy snapshot.
        for slide in group['slides']:
            audio_sets = {}
            for item in group['audio']:
                audio_sets.setdefault(item.parent, []).append(item)
            for audio in audio_sets.values():
                ordered = sorted(audio, key=lambda p: tuple(int(x) if x.isdigit() else x.casefold()
                                 for x in re.split(r'(\d+)', p.name)))
                old = notes / _legacy_note_key((slide, *ordered))
                if old in note_dirs:
                    assignments[old] = stable

    # Manually selected source files have different paths but retain content/name
    # evidence inside the completed pipeline output. Accept only a unique lecture.
    for old in note_dirs:
        if old in assignments:
            continue
        try:
            slides = json.loads((old / 'slides.json').read_text(encoding='utf-8'))
            transcript = json.loads((old / 'transcript.json').read_text(encoding='utf-8'))
            pdf_hash = slides['source_sha256']
            audio_names = set(transcript['audio_files'])
        except (OSError, ValueError, TypeError, KeyError):
            continue
        candidates = set()
        for stable, group in grouped.items():
            matching_pdf = any(hashlib.sha256(path.read_bytes()).hexdigest() == pdf_hash for path in group['slides'])
            available_audio = {path.name for path in group['audio']}
            if matching_pdf and audio_names and audio_names <= available_audio:
                candidates.add(stable)
        if len(candidates) == 1:
            assignments[old] = candidates.pop()

    archive = notes / 'archive'
    for stable in sorted(set(assignments.values())):
        sources = sorted((path for path, value in assignments.items() if value == stable),
                         key=lambda path: path.stat().st_mtime_ns, reverse=True)
        destination = notes / stable
        if destination.exists() and destination not in sources:
            report['collisions'] += 1
            continue
        primary = sources[0]
        if primary != destination:
            primary.rename(destination)
            report['migrated'] += 1
        for old in sources[1:]:
            archive.mkdir(exist_ok=True)
            old.rename(archive / old.name)
            report['archived'] += 1
        group = grouped[stable]
        metadata = {'version': 1, 'lecture_key': stable,
                    'local_subject_id': group['target'].local_subject_id,
                    'subject_name': group['target'].subject_name,
                    'term_label': group['target'].term_label}
        (destination / 'lecture_identity.json').write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
    report['unmatched'] = sum(1 for child in note_dirs if child not in assignments)
    return report


def clear_legacy_downloads(root=None):
    """Remove only v1 manifest-owned downloads and private staging; keep notes and settings."""
    store = ArtifactStore(root)
    removed = []
    for directory in store.root.iterdir() if store.root.exists() else ():
        if not directory.is_dir() or not HEX.fullmatch(directory.name):
            continue
        try:
            body = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
            if not isinstance(body.get('artifacts'), list) or body.get('version') not in (1, 2):
                continue
        except (OSError, ValueError, TypeError):
            continue
        shutil.rmtree(directory)
        removed.append(directory.name)
    staging = store.root / '.staging'
    if staging.is_dir():
        shutil.rmtree(staging)
    catalog = store.root / 'artifact_catalog.json'
    if catalog.exists():
        catalog.unlink()
    return tuple(removed)
