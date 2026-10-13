"""Independent, read-only FFmpeg discovery with no application imports."""
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess

from .config import FFmpegConfig
from .errors import AudioToolError


@dataclass(frozen=True)
class FFmpegExecutables:
    ffmpeg: str
    ffprobe: str


def validate_executable(path: str, name: str) -> bool:
    try:
        result = subprocess.run([path, "-version"], capture_output=True, text=True,
                                timeout=15, check=False)
        first = (result.stdout or result.stderr).splitlines()[0].casefold()
        return result.returncode == 0 and first.startswith(name.casefold() + " version")
    except (OSError, subprocess.SubprocessError, IndexError):
        return False


def _candidate(name: str, configured: str, environ, which, localappdata: Path):
    if configured.strip():
        path = Path(configured).expanduser()
        if not path.is_file():
            raise AudioToolError(f"Configured {name} executable does not exist.")
        return str(path.resolve())
    environment = str(environ.get(name.upper() + "_PATH", "")).strip()
    if environment:
        path = Path(environment).expanduser()
        if not path.is_file():
            raise AudioToolError(f"{name.upper()}_PATH does not point to a file.")
        return str(path.resolve())
    if found := which(name):
        return found
    links = localappdata / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"
    if links.is_file():
        return str(links.resolve())
    packages = localappdata / "Microsoft" / "WinGet" / "Packages"
    matches = sorted(packages.glob(f"Gyan.FFmpeg_*/ffmpeg-*/bin/{name}.exe"), reverse=True)
    return str(matches[0].resolve()) if matches else ""


def discover_ffmpeg(config: FFmpegConfig, *, environ=None, which=None,
                    localappdata: str | Path | None = None, validator=validate_executable) -> FFmpegExecutables:
    environ = os.environ if environ is None else environ
    which = shutil.which if which is None else which
    base = Path(localappdata if localappdata is not None else environ.get("LOCALAPPDATA", ""))
    ffmpeg = _candidate("ffmpeg", config.ffmpeg_path, environ, which, base)
    ffprobe = _candidate("ffprobe", config.ffprobe_path, environ, which, base)
    if not ffmpeg:
        raise AudioToolError("FFmpeg was not found. Configure ffmpeg.ffmpeg_path or FFMPEG_PATH.")
    if not ffprobe:
        raise AudioToolError("FFprobe was not found. Configure ffmpeg.ffprobe_path or FFPROBE_PATH.")
    if not validator(ffmpeg, "ffmpeg"):
        raise AudioToolError("The discovered FFmpeg executable failed its version check.")
    if not validator(ffprobe, "ffprobe"):
        raise AudioToolError("The discovered FFprobe executable failed its version check.")
    return FFmpegExecutables(ffmpeg, ffprobe)

