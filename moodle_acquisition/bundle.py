"""Acquire into private staging and publish a complete, token-free lecture bundle."""
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import uuid

from .audio import POLICY, encode, segment_audio, tool
from .download import download_file
from .errors import ErrorCode as E, ResolutionError
from .kaltura import acquire_kaltura_audio, extract_entry_id
from .lecture_resolver import lecture_summary
from .parsing import safe_text, stable_url


def identity(item):
    result = {'kind': item.kind, 'id': hashlib.sha256(stable_url(item.url).encode()).hexdigest()}
    if item.kind == 'kaltura':
        result['entry_id'] = extract_entry_id(item.url)
    return result


def create_bundle(client, resolved, output_dir='downloads/bundles', *, visible=False, timeout_seconds=180,
                  extraction_timeout=7200):
    if not resolved.lecture.date or resolved.lecture.date_status:
        raise ResolutionError(resolved.lecture.date_status or E.DATE_NOT_FOUND, 'A resolved lecture date is required.')
    tool('ffmpeg')
    tool('ffprobe')
    root = Path(output_dir).resolve()
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.bundle-', suffix='.staging', dir=root) as temporary:
            stage = Path(temporary)
            work = stage / '.work'
            work.mkdir()
            try:
                deck = download_file(client.session, resolved.slides.url, work, base=client.base)
                slides_name = 'slides.' + resolved.slides.kind
                deck.rename(stage / slides_name)
            except Exception:
                raise ResolutionError(E.DOWNLOAD_FAILED, 'Slides acquisition failed; no bundle was published.') from None
            recording = resolved.recording
            if recording.kind == 'kaltura':
                try:
                    audio = acquire_kaltura_audio(recording, work / 'recording.mp3',
                                                   visible=visible, timeout_seconds=timeout_seconds,
                                                   extraction_timeout=extraction_timeout)
                except Exception:
                    raise ResolutionError(E.KALTURA_ACQUISITION_FAILED, 'Kaltura audio acquisition failed; no bundle was published.') from None
            else:
                try:
                    source = download_file(client.session, recording.url, work, base=client.base)
                except Exception:
                    raise ResolutionError(E.DOWNLOAD_FAILED, 'Recording download failed; no bundle was published.') from None
                if recording.kind in {'mp4', 'webm'}:
                    audio = encode(source, work / 'recording.mp3')
                    source.unlink()
                else:
                    audio = source
            segments = segment_audio(audio, stage)
            metadata = {'schema_version': 1,
                        'course': {'id': resolved.course.id, 'name': safe_text(resolved.course.name)},
                        'lecture': lecture_summary(resolved.lecture),
                        'slides': {**identity(resolved.slides), 'filename': slides_name},
                        'recording': identity(recording), 'segmentation': POLICY, 'segments': segments}
            (stage / 'metadata.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
            # Only remove this newly created, checked private staging subdirectory.
            if work.resolve().parent != stage.resolve() or stage.parent != root:
                raise ResolutionError(E.BUNDLE_FAILED, 'Staging path validation failed.')
            shutil.rmtree(work)
            # Random suffix avoids concurrent writers and never reuses a user path.
            destination = root / f'{resolved.course.id}_{resolved.lecture.date}_{uuid.uuid4().hex}'
            if destination.exists():
                raise ResolutionError(E.BUNDLE_FAILED, 'Bundle destination already exists.')
            stage.rename(destination)
            return destination
    except ResolutionError:
        raise
    except OSError:
        raise ResolutionError(E.BUNDLE_FAILED, 'Bundle staging or publication failed; check disk space and permissions.') from None
