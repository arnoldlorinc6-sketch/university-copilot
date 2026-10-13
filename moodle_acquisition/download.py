import re
from email.message import Message
from pathlib import Path
from urllib.parse import unquote, urlsplit, urljoin

from .auth import BASE, MoodleError, request


def safe_filename(url, content_disposition=""):
    message = Message()
    message["Content-Disposition"] = content_disposition
    filename = message.get_filename() or unquote(urlsplit(url).path.rsplit("/", 1)[-1])
    filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
    filename = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", filename).strip(" .")
    if not filename:
        filename = "download"
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", filename, re.I):
        filename = "_" + filename
    suffix = Path(filename).suffix[:20]
    return filename if len(filename) <= 180 else filename[:160] + suffix


def download_file(session, url, output_dir="downloads", base=BASE, *, cancelled=None,
                  progress=None, max_bytes=None, strict_redirects=False):
    p = urlsplit(url)
    if (p.scheme != "https" or p.netloc != urlsplit(base).netloc
            or not p.path.startswith(urlsplit(base).path) or "pluginfile.php/" not in p.path):
        raise MoodleError("Downloader accepts only ordinary Moodle pluginfile URLs.")
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    destination = None
    try:
        def check():
            if cancelled is not None and cancelled():
                raise MoodleError('Download cancelled.')

        check()
        response = None
        if strict_redirects:
            next_url = url
            for _ in range(5):
                check()
                target = urlsplit(next_url)
                if (target.scheme != 'https' or target.netloc != p.netloc or target.username
                        or not target.path.startswith(urlsplit(base).path + 'pluginfile.php/')
                        or target.fragment):
                    raise MoodleError('Download redirect rejected.')
                response = request(session, 'GET', next_url, stream=True, allow_redirects=False)
                if not 300 <= response.status_code < 400:
                    break
                next_url = urljoin(next_url, response.headers.get('Location', ''))
                response.close()
                response = None
            if response is None:
                raise MoodleError('Download redirect limit exceeded.')
        else:
            response = request(session, "GET", url, stream=True)
        with response:
            final = urlsplit(response.url)
            if (final.netloc != p.netloc or "pluginfile.php/" not in final.path
                    or "html" in response.headers.get("Content-Type", "").lower()):
                raise MoodleError("Download returned a login page or HTML instead of a file.")
            chunks = response.iter_content(chunk_size=64 * 1024)
            first = next((chunk for chunk in chunks if chunk), b"")
            probe = first.lstrip(b"\xef\xbb\xbf \r\n\t").lower()
            if not first or any(tag in probe[:4096] for tag in (b"<!doctype html", b"<html", b"<form")):
                raise MoodleError("Download is empty or appears to contain HTML.")
            name = safe_filename(response.url, response.headers.get("Content-Disposition", ""))
            candidate = output / name
            count = 0
            while True:
                try:
                    handle = candidate.open("xb")
                    destination = candidate
                    break
                except FileExistsError:
                    count += 1
                    candidate = output / f"{Path(name).stem} ({count}){Path(name).suffix}"
            with handle:
                check()
                total = len(first)
                if max_bytes is not None and total > max_bytes:
                    raise MoodleError('Download size limit exceeded.')
                handle.write(first)
                for chunk in chunks:
                    check()
                    if chunk:
                        total += len(chunk)
                        if max_bytes is not None and total > max_bytes:
                            raise MoodleError('Download size limit exceeded.')
                        handle.write(chunk)
                        if progress is not None:
                            progress(total)
                check()
        return destination
    except Exception as exc:
        if destination is not None:
            destination.unlink(missing_ok=True)
        if isinstance(exc, MoodleError):
            raise
        raise MoodleError("Download failed; incomplete output removed.") from None
