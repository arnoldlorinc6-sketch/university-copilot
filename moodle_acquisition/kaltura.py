"""Browser-mediated Kaltura acquisition. Transient playback URLs stay in memory."""
from contextlib import contextmanager, suppress
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .auth import MoodleError


_PLAYLIST_LIMIT = 2_000_000


def _origin(url):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.fragment):
        raise ValueError()
    return parsed.hostname.casefold(), parsed.port or 443


def _same_origin(first, second):
    try:
        return _origin(first) == _origin(second)
    except (ValueError, TypeError):
        return False


class _SameOriginRedirect(HTTPRedirectHandler):
    def __init__(self, origin_url):
        super().__init__()
        self.origin_url = origin_url

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _same_origin(self.origin_url, newurl):
            raise URLError('Cross-origin playlist redirect rejected')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_playlist(url, origin_url, timeout=30):
    """Read a bounded same-origin HLS playlist without exposing its URL."""
    if not _same_origin(origin_url, url):
        raise ValueError()
    opener = build_opener(_SameOriginRedirect(origin_url))
    request = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with opener.open(request, timeout=timeout) as response:
        if not _same_origin(origin_url, response.geturl()):
            raise ValueError()
        body = response.read(_PLAYLIST_LIMIT + 1)
    if len(body) > _PLAYLIST_LIMIT:
        raise ValueError()
    text = body.decode('utf-8', errors='strict')
    if not text.lstrip().startswith('#EXTM3U'):
        raise ValueError()
    return text


def select_lowest_bandwidth_variant(master_url, playlist):
    """Return the lowest-bandwidth same-origin child URI from an HLS master."""
    _origin(master_url)
    lines = [line.strip() for line in playlist.splitlines() if line.strip()]
    choices = []
    for index, line in enumerate(lines):
        if not line.startswith('#EXT-X-STREAM-INF:'):
            continue
        match = re.search(r'(?:^|,)BANDWIDTH=(\d+)(?:,|$)', line.split(':', 1)[1])
        if not match or index + 1 >= len(lines) or lines[index + 1].startswith('#'):
            continue
        candidate = urljoin(master_url, lines[index + 1])
        parsed = urlsplit(candidate)
        if (not _same_origin(master_url, candidate) or parsed.scheme != 'https'
                or not parsed.path.endswith('.m3u8')):
            continue
        choices.append((int(match.group(1)), candidate))
    if not choices:
        raise ValueError()
    return min(choices, key=lambda choice: choice[0])[1]


def lowest_bandwidth_manifest(master_url, *, timeout=30, cancelled=None):
    """Prefer a validated low-bandwidth media playlist; safely fall back."""
    def check_cancelled():
        if cancelled is not None and cancelled():
            raise MoodleError('Kaltura operation cancelled.')

    check_cancelled()
    try:
        master = _read_playlist(master_url, master_url, timeout)
        check_cancelled()
        selected = select_lowest_bandwidth_variant(master_url, master)
        child = _read_playlist(selected, master_url, timeout)
        check_cancelled()
        # A usable child is a media playlist, rather than another master.
        if '#EXTINF:' not in child:
            raise ValueError()
        return selected
    except MoodleError:
        raise
    except Exception:
        check_cancelled()
        return master_url


def extract_entry_id(page_url):
    try:
        parsed = urlsplit(page_url)
        valid = (parsed.scheme == 'https' and parsed.netloc == 'kaltura.semmelweis.hu'
                 and parsed.path.startswith('/media/') and not parsed.query and not parsed.fragment)
        entry = parsed.path.rstrip('/').rsplit('/', 1)[-1]
    except ValueError:
        valid, entry = False, ''
    if not valid or not re.fullmatch(r'[01]_[A-Za-z0-9]+', entry):
        raise MoodleError('Expected a stable HTTPS Semmelweis Kaltura media-page URL ending in an entry ID, without query parameters.')
    return entry


def is_target_manifest(url, entry_id):
    try:
        parsed = urlsplit(url)
        query = {k.casefold(): v for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
        return (parsed.scheme == 'https' and '/playManifest/' in parsed.path
                and f'/entryId/{entry_id}/' in parsed.path
                and '/format/applehttp/' in parsed.path
                and parsed.path.endswith('/a.m3u8')
                and all(v.casefold() != 'jsonp' for v in query.get('responseformat', []))
                and 'callback' not in query)
    except ValueError:
        return False


def try_start_playback(page):
    for frame in page.frames:
        with suppress(Exception):
            frame.evaluate('''() => {
                for (const video of document.querySelectorAll('video')) {
                    video.muted = true;
                    video.play().catch(() => {});
                }
            }''')


@contextmanager
def capture_manifest(page_url, entry_id, timeout_seconds=180, visible=False, *, cancelled=None):
    """Yield a fresh URL in memory; keep the temporary browser alive until exit.

    Never log the yielded value. The caller must consume it immediately.
    """
    if extract_entry_id(page_url) != entry_id:
        raise MoodleError('Kaltura resource entry ID does not match its media page.')
    if timeout_seconds <= 0:
        raise MoodleError('Capture timeout must be positive.')
    if os.environ.get('DEBUG') or os.environ.get('PWDEBUG'):
        raise MoodleError('Unset DEBUG and PWDEBUG before capture to prevent browser protocol logging.')
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise MoodleError('Playwright is missing. Install requirements-kaltura.txt first.') from None
    browser = context = None
    captured = []
    def check_cancelled():
        if cancelled is not None and cancelled():
            raise MoodleError('Kaltura operation cancelled.')
    try:
        check_cancelled()
        with sync_playwright() as playwright:
            try:
                deadline = time.monotonic() + timeout_seconds
                browser = playwright.chromium.launch(
                    channel='msedge', headless=not visible,
                    args=['--autoplay-policy=no-user-gesture-required'],
                    timeout=min(timeout_seconds * 1000, 60000))
                check_cancelled()
                context = browser.new_context(accept_downloads=False)
                page = context.new_page()

                def handle_response(response):
                    if not captured and 200 <= response.status < 300 and is_target_manifest(response.url, entry_id):
                        captured.append(response.url)

                context.on('response', handle_response)
                # Navigation failures can occur while the player still initializes.
                with suppress(Exception):
                    page.goto(page_url, wait_until='domcontentloaded',
                              timeout=max(1, min(60000, (deadline - time.monotonic()) * 1000)))
                next_playback = 0
                while not captured and time.monotonic() < deadline:
                    check_cancelled()
                    if time.monotonic() >= next_playback:
                        try_start_playback(page)
                        next_playback = time.monotonic() + 1
                    page.wait_for_timeout(250)
                if not captured:
                    raise MoodleError('No matching HLS playlist detected before timeout. Try --visible and start playback or sign in normally.')
                check_cancelled()
                yield captured[0]
            finally:
                captured.clear()
                if context is not None:
                    with suppress(Exception):
                        context.close()
                if browser is not None:
                    with suppress(Exception):
                        browser.close()
    except MoodleError:
        raise
    except Exception:
        # Playwright errors may embed request URLs; never forward their text.
        raise MoodleError('Kaltura browser operation failed. Confirm Microsoft Edge is installed; try --visible.') from None


class _AuthorizationFailure(MoodleError):
    pass


def _extract_audio(ffmpeg, manifest, temporary, timeout_seconds):
    command = [ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
               '-rw_timeout', '30000000', '-i', manifest, '-map', '0:a:0',
               '-vn', '-sn', '-dn', '-map_metadata', '-1', '-map_chapters', '-1',
               '-c:a', 'libmp3lame', '-b:a', '96k', '-ac', '1', '-ar', '44100',
               '-f', 'mp3', str(temporary)]
    # FFREPORT would otherwise write a log containing the input URL.
    environment = {k: v for k, v in os.environ.items() if k.upper() != 'FFREPORT'}
    try:
        result = subprocess.run(command, shell=False, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                env=environment, timeout=timeout_seconds, check=False)
    except FileNotFoundError:
        raise MoodleError('FFmpeg was not found. Install FFmpeg and add it to PATH.') from None
    except subprocess.TimeoutExpired:
        raise MoodleError('Audio extraction timed out; incomplete output removed.') from None
    except Exception:
        raise MoodleError('FFmpeg could not run; incomplete output removed.') from None
    if result.returncode:
        # Inspect only in memory and never print the command or raw stderr.
        error = result.stderr or b''
        auth_failure = bool(re.search(rb'\b(?:401|403|410)\b|unauthorized|forbidden|authorization.*expired', error, re.I))
        result.stderr = b''
        if auth_failure:
            raise _AuthorizationFailure('Playback authorization failed during audio extraction.')
        raise MoodleError('FFmpeg audio extraction failed; incomplete output removed. Check that the recording has an audio track and FFmpeg supports HTTPS/HLS and libmp3lame.')
    if not temporary.exists() or temporary.stat().st_size == 0:
        raise MoodleError('FFmpeg produced no audio; incomplete output removed.')


def _finalize(temporary, destination):
    """Atomic same-directory publication without replacing an existing file."""
    candidate = destination
    index = 0
    while True:
        try:
            os.link(temporary, candidate)
            return candidate
        except FileExistsError:
            index += 1
            candidate = destination.with_name(f'{destination.stem} ({index}){destination.suffix}')


def acquire_kaltura_audio(resource, output_path, *, visible=False,
                          timeout_seconds=180, extraction_timeout=7200):
    """Acquire a normalized Kaltura Resource as MP3; return the finalized Path."""
    if resource.kind != 'kaltura':
        raise MoodleError('Audio acquisition requires a Kaltura resource.')
    entry_id = extract_entry_id(resource.url)
    if resource.metadata.get('entry_id', entry_id) != entry_id:
        raise MoodleError('Kaltura resource entry ID does not match its media page.')
    destination = Path(output_path)
    if destination.suffix.lower() != '.mp3':
        raise MoodleError('Kaltura audio output must use the .mp3 extension.')
    if timeout_seconds <= 0 or extraction_timeout <= 0:
        raise MoodleError('Capture and extraction timeouts must be positive.')
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        raise MoodleError('FFmpeg was not found. Install FFmpeg and add it to PATH.')
    temporary = None
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(2):
            fd, name = tempfile.mkstemp(prefix='.kaltura-', suffix='.part.mp3', dir=destination.parent)
            os.close(fd)
            temporary = Path(name)
            try:
                with capture_manifest(resource.url, entry_id, timeout_seconds, visible) as manifest:
                    source = lowest_bandwidth_manifest(manifest)
                    _extract_audio(ffmpeg, source, temporary, extraction_timeout)
                return _finalize(temporary, destination)
            except _AuthorizationFailure:
                if attempt:
                    raise MoodleError('Playback authorization failed after one fresh-manifest retry; incomplete output removed.') from None
            finally:
                temporary.unlink(missing_ok=True)
                temporary = None
    except MoodleError:
        raise
    except OSError:
        raise MoodleError('Could not create or finalize the audio file. Check destination permissions and disk space.') from None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
