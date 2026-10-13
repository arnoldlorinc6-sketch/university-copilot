"""Local FFmpeg audio normalization and fixed-duration overlapping segments."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess

from .errors import ErrorCode as E, ResolutionError

POLICY = {'version': 'fixed-overlap-v1', 'stride_seconds': 900, 'overlap_seconds': 5,
          'tail_merge_seconds': 1, 'codec': 'mp3', 'bitrate': '96k', 'channels': 1, 'sample_rate': 44100}


def tool(name):
    executable = shutil.which(name)
    if not executable:
        raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, f'{name} is missing from PATH.')
    return executable


def run(arguments):
    try:
        result = subprocess.run(arguments, shell=False, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env={k: v for k, v in os.environ.items() if k.upper() != 'FFREPORT'},
                                timeout=7200, check=False)
        if result.returncode:
            raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'Local audio processing failed.')
        return result.stdout
    except (OSError, subprocess.SubprocessError):
        raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'Local audio tool failed or timed out.') from None


def duration(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'Local audio input is missing.')
    raw = run([tool('ffprobe'), '-v', 'error', '-show_entries',
               'format=duration:stream=codec_type', '-of', 'json', str(path)])
    try:
        data = json.loads(raw)
        seconds = float(data['format']['duration'])
        if not math.isfinite(seconds) or seconds <= 0 or not any(s['codec_type'] == 'audio' for s in data['streams']):
            raise ValueError()
        return seconds
    except (ValueError, KeyError, TypeError):
        raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'Could not measure a valid audio stream.') from None


def segment_plan(seconds, stride=900, overlap=5, min_tail=1):
    if not math.isfinite(seconds) or seconds <= 0 or stride <= 0 or not 0 <= overlap < stride:
        raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'Invalid audio duration or segmentation policy.')
    parts, start = [], 0
    while start < seconds:
        end = min(seconds, start + stride + overlap)
        if seconds - end <= min_tail:
            end = seconds
        parts.append((float(start), float(end)))
        if end >= seconds:
            break
        start += stride
    return parts


def encode(source, target, start=None, length=None):
    source, target = Path(source).resolve(), Path(target).resolve()
    if not source.is_file():
        raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'Local recording input is missing.')
    args = [tool('ffmpeg'), '-hide_banner', '-loglevel', 'error', '-nostdin', '-n']
    if start is not None:
        args += ['-ss', str(start)]
    args += ['-i', str(source)]
    if length is not None:
        args += ['-t', str(length)]
    args += ['-map', '0:a:0', '-vn', '-sn', '-dn', '-map_metadata', '-1', '-map_chapters', '-1',
             '-c:a', 'libmp3lame', '-b:a', '96k', '-ac', '1', '-ar', '44100', '-f', 'mp3', str(target)]
    run(args)
    if not target.is_file() or not target.stat().st_size:
        raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'Audio encoding produced no output.')
    return target


def segment_audio(source, output_dir):
    """Caller owns a private staging directory; failures are never published."""
    output = Path(output_dir)
    total = duration(source)
    result = []
    for index, (start, end) in enumerate(segment_plan(total), 1):
        filename = f'audio_part_{index:02d}.mp3'
        target = encode(source, output / filename, start, end - start)
        measured = duration(target)
        if abs(measured - (end - start)) > 0.25:
            raise ResolutionError(E.AUDIO_SEGMENTATION_FAILED, 'Encoded segment duration differs from its requested interval.')
        result.append({'filename': filename, 'start_seconds': start, 'end_seconds': end,
                       'encoded_duration_seconds': measured})
    return result
