from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lecture_note_pipeline.config import FFmpegConfig
from lecture_note_pipeline.errors import AudioToolError
from lecture_note_pipeline.executables import discover_ffmpeg, validate_executable


class ExecutableDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ffmpeg = self.root / "ffmpeg.exe"
        self.ffprobe = self.root / "ffprobe.exe"
        self.ffmpeg.write_bytes(b"x")
        self.ffprobe.write_bytes(b"x")
        self.checked = []

    def validator(self, path, name):
        self.checked.append((Path(path), name))
        return True

    def test_explicit_config_has_highest_precedence(self):
        result = discover_ffmpeg(FFmpegConfig(str(self.ffmpeg), str(self.ffprobe)),
            environ={"FFMPEG_PATH": "bad", "FFPROBE_PATH": "bad"},
            which=lambda name: "bad", localappdata=self.root, validator=self.validator)
        self.assertEqual((Path(result.ffmpeg), Path(result.ffprobe)),
                         (self.ffmpeg.resolve(), self.ffprobe.resolve()))

    def test_environment_overrides_path(self):
        result = discover_ffmpeg(FFmpegConfig(), environ={"FFMPEG_PATH": str(self.ffmpeg),
            "FFPROBE_PATH": str(self.ffprobe)}, which=lambda name: "bad",
            localappdata=self.root, validator=self.validator)
        self.assertEqual(Path(result.ffmpeg), self.ffmpeg.resolve())

    def test_path_lookup(self):
        result = discover_ffmpeg(FFmpegConfig(), environ={},
            which=lambda name: str(self.ffmpeg if name == "ffmpeg" else self.ffprobe),
            localappdata=self.root, validator=self.validator)
        self.assertEqual(Path(result.ffprobe), self.ffprobe)

    def test_bounded_winget_discovery(self):
        binary = self.root / "Microsoft/WinGet/Packages/Gyan.FFmpeg_source/ffmpeg-9/bin"
        binary.mkdir(parents=True)
        (binary / "ffmpeg.exe").write_bytes(b"x")
        (binary / "ffprobe.exe").write_bytes(b"x")
        result = discover_ffmpeg(FFmpegConfig(), environ={}, which=lambda name: None,
                                 localappdata=self.root, validator=self.validator)
        self.assertEqual(Path(result.ffmpeg), (binary / "ffmpeg.exe").resolve())

    def test_invalid_explicit_path_does_not_fall_through(self):
        with self.assertRaisesRegex(AudioToolError, "Configured ffmpeg"):
            discover_ffmpeg(FFmpegConfig(str(self.root / "missing.exe"), str(self.ffprobe)),
                environ={}, which=lambda name: str(self.ffmpeg), localappdata=self.root,
                validator=self.validator)

    def test_missing_ffprobe_is_reported_separately(self):
        with self.assertRaisesRegex(AudioToolError, "FFprobe was not found"):
            discover_ffmpeg(FFmpegConfig(), environ={},
                which=lambda name: str(self.ffmpeg) if name == "ffmpeg" else None,
                localappdata=self.root, validator=self.validator)

    def test_version_validation_failure(self):
        with self.assertRaisesRegex(AudioToolError, "failed its version check"):
            discover_ffmpeg(FFmpegConfig(str(self.ffmpeg), str(self.ffprobe)), environ={},
                which=lambda name: None, localappdata=self.root,
                validator=lambda path, name: name != "ffprobe")

    def test_validation_uses_argument_array(self):
        completed = SimpleNamespace(returncode=0, stdout="ffmpeg version 9.0\n", stderr="")
        with patch("lecture_note_pipeline.executables.subprocess.run", return_value=completed) as run:
            self.assertTrue(validate_executable(str(self.ffmpeg), "ffmpeg"))
        self.assertEqual(run.call_args.args[0], [str(self.ffmpeg), "-version"])
        self.assertFalse(run.call_args.kwargs["check"])


if __name__ == "__main__":
    unittest.main()

