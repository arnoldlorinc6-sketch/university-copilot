"""Cancellable owner-private acquisition, retaining the existing Kaltura resolver."""
from dataclasses import replace
from importlib.util import find_spec
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
from threading import Thread
import time

from moodle_acquisition.download import download_file
from moodle_acquisition.kaltura import capture_manifest, extract_entry_id, lowest_bandwidth_manifest
from .models import LectureBundle, MaterialError
from .artifacts import ArtifactStore, bundle_key, prefix


def executable(name):
    configured = os.environ.get('MATERIALS_' + name.upper())
    if configured:
        path = Path(configured)
        return str(path.resolve()) if path.is_file() else None
    found = shutil.which(name)
    if found:
        return found
    # Read-only discovery of the common existing WinGet installation; no PATH edits.
    base = Path(os.environ.get('LOCALAPPDATA', '')) / 'Microsoft' / 'WinGet' / 'Packages'
    return next((str(p) for p in sorted(base.glob(f'Gyan.FFmpeg_*/ffmpeg-*/bin/{name}.exe'), reverse=True)), None)


def preflight(kaltura=False):
    ffmpeg, ffprobe = executable('ffmpeg'), executable('ffprobe')
    if not ffmpeg or not ffprobe:
        raise MaterialError('dependencies_ffmpeg')
    if kaltura:
        if find_spec('playwright') is None:
            raise MaterialError('dependencies_playwright')
        edges = [Path(os.environ.get(k, '')) / 'Microsoft/Edge/Application/msedge.exe'
                 for k in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA')]
        if not shutil.which('msedge') and not any(p.is_file() for p in edges):
            raise MaterialError('dependencies_edge')
    return ffmpeg, ffprobe


def _stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(3)


def run_process(args, cancelled, progress=lambda stage, value: None, timeout=7200):
    """Drain pipes without retaining/logging commands, source URLs or raw errors."""
    if cancelled():
        raise MaterialError('cancelled')
    environment = {k: v for k, v in os.environ.items() if k.upper() != 'FFREPORT'}
    process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               shell=False, env=environment, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    values, expired = queue.Queue(maxsize=64), []

    def output():
        for line in iter(process.stdout.readline, b''):
            if line.startswith(b'out_time_us='):
                try:
                    values.put_nowait(max(0, int(line.split(b'=', 1)[1]) / 1_000_000))
                except (ValueError, queue.Full):
                    pass

    def errors():
        for line in iter(process.stderr.readline, b''):
            if not expired and re.search(rb'\b(?:401|403|410)\b|unauthorized|forbidden', line, re.I):
                expired.append(True)

    threads = [Thread(target=output, daemon=True), Thread(target=errors, daemon=True)]
    for thread in threads:
        thread.start()
    started = time.monotonic()
    try:
        while process.poll() is None:
            if cancelled():
                raise MaterialError('cancelled')
            if time.monotonic() - started > timeout:
                raise MaterialError('audio_failed')
            try:
                progress('audio', values.get(timeout=.1))
            except queue.Empty:
                pass
        if cancelled():
            raise MaterialError('cancelled')
        for thread in threads:
            thread.join(2)
        if process.returncode:
            raise MaterialError('manifest_expired' if expired else 'audio_failed')
    finally:
        _stop(process)
        for thread in threads:
            thread.join(2)
        process.stdout.close()
        process.stderr.close()


def segment(source, output, name, tools, cancelled, progress, *, input_args=(), limit=None):
    ffmpeg, ffprobe = tools
    args = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin', '-n', '-progress', 'pipe:1']
    if str(source).startswith('https://'):
        args += ['-rw_timeout', '30000000']
    args += list(input_args) + ['-i', str(source)]
    if limit is not None:
        args += ['-t', str(limit)]
    args += ['-map', '0:a:0', '-vn', '-sn', '-dn', '-map_metadata', '-1', '-map_chapters', '-1',
             '-c:a', 'libmp3lame', '-b:a', '96k', '-ac', '1', '-ar', '44100', '-f', 'segment',
             '-segment_time', '900', '-reset_timestamps', '1', '-segment_start_number', '1',
             '-segment_format', 'mp3', str(output / (name + '_audio_%03d.mp3'))]
    run_process(args, cancelled, progress)
    files, offset = [], 0.0
    for index, path in enumerate(sorted(output.glob(name + '_audio_*.mp3')), 1):
        if cancelled():
            raise MaterialError('cancelled')
        result = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format=duration:stream=codec_name,codec_type,sample_rate,channels',
                                 '-of', 'json', str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            data = json.loads(result.stdout)
            duration = float(data['format']['duration'])
            stream = data['streams'][0]
            if result.returncode or not 0 < duration <= 900.2 or (stream['codec_name'], stream['channels'], stream['sample_rate']) != ('mp3', 1, '44100'):
                raise ValueError()
        except (ValueError, KeyError, IndexError):
            raise MaterialError('audio_failed') from None
        files.append((path, 'audio/mpeg', dict(chunk_index=index, chunk_start=offset, chunk_end=offset + duration, duration=duration)))
        offset += duration
    if not files:
        raise MaterialError('audio_failed')
    return files


def recording_files(item, client, stage, name, cancelled, progress):
    tools = preflight(item.kind == 'kaltura')
    if item.kind == 'kaltura':
        entry = extract_entry_id(item.url)
        for attempt in range(2):
            try:
                progress('resolving_recording', 0)
                with capture_manifest(item.url, entry, cancelled=cancelled) as manifest:
                    source = lowest_bandwidth_manifest(manifest, cancelled=cancelled)
                    return segment(source, stage, name, tools, cancelled, progress)
            except MaterialError as error:
                if error.code != 'manifest_expired' or attempt:
                    raise
                # Only our private attempt's chunks, never published files.
                for partial in stage.glob(name + '_audio_*.mp3'):
                    partial.unlink()
            except Exception:
                raise MaterialError('cancelled' if cancelled() else 'kaltura_failed') from None
    progress('downloading_recording', 0)
    source = download_file(client.session, item.url, stage, client.base, cancelled=cancelled,
                           progress=lambda n: progress('downloading_recording', n), max_bytes=2_000_000_000, strict_redirects=True)
    try:
        return segment(source, stage, name, tools, cancelled, progress)
    finally:
        source.unlink(missing_ok=True)


def _candidate_date(candidate, target):
    dates = sorted({value for value, _ in candidate.date_evidence if value})
    return dates[0] if len(dates) == 1 else str(target.occurrence_date or target.start or '')


def acquire(client, target, selected, sources, cancelled, progress=lambda stage, value: None, root=None,
            replace_existing=False):
    store = ArtifactStore(root)
    result = LectureBundle(target)
    diagnostics = []
    for kind in ('slides', 'recording'):
        candidate = selected.get(kind)
        if candidate is None:
            continue
        field = 'slide_status' if kind == 'slides' else 'recording_status'
        if cancelled():
            return replace(result, status='cancelled', diagnostics=('cancelled',))
        item = sources.get(candidate.candidate_id)
        if item is None or not candidate.supported:
            result = replace(result, **{field: 'failed'})
            diagnostics.append('stale_selection')
            continue
        key = bundle_key(target, candidate.stable_source_identity, kind)
        try:
            cached = () if replace_existing else store.cached(key)
            if cached:
                files = cached
                progress('local_snapshot', 0)
            else:
                store.cleanup()
                with store.staging() as stage:
                    if shutil.disk_usage(stage).free < 100_000_000:
                        raise MaterialError('filesystem_failed')
                    name = prefix(target, candidate.stable_source_identity)
                    if kind == 'slides':
                        progress('downloading_slides', 0)
                        source = download_file(client.session, item.url, stage, client.base, cancelled=cancelled,
                            progress=lambda n: progress('downloading_slides', n), max_bytes=250_000_000, strict_redirects=True)
                        destination = stage / (name + '_slides.' + item.kind)
                        source.rename(destination)
                        local = [(destination, 'application/' + item.kind, {})]
                    else:
                        local = recording_files(item, client, stage, name, cancelled, progress)
                    files = store.publish(stage, key, candidate.stable_source_identity, local, target, cancelled,
                                          component=kind, date_hint=_candidate_date(candidate, target),
                                          replace=replace_existing)
            if kind == 'slides':
                result = replace(result, slide_candidate_id=candidate.candidate_id, slide_artifact=files[0], slide_status='ready')
            else:
                result = replace(result, recording_candidate_id=candidate.candidate_id, audio_artifacts=files, recording_status='ready')
        except Exception as error:
            code = 'cancelled' if cancelled() else getattr(error, 'code', 'filesystem_failed' if isinstance(error, OSError)
                                                         else 'download_failed' if kind == 'slides' else 'audio_failed')
            if code == 'manifest_expired':
                code = 'kaltura_failed'
            diagnostics.append(code)
            result = replace(result, **{field: 'failed'})
    ready = result.slide_artifact is not None or bool(result.audio_artifacts)
    return replace(result, status='partial' if diagnostics and ready else 'failed' if diagnostics else 'complete',
                   diagnostics=tuple(diagnostics))
