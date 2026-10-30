"""Fully offline Phase 5A backend-transcription boundary check."""
from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parent
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q",
         "tests/test_runtime_baseline.py",
         "tests/test_backend_phase5a_transcription.py",
         "tests/test_desktop_phase5a_transcription.py"],
        cwd=root, check=False,
    )
    if result.returncode:
        raise SystemExit(result.returncode)
    print("Phase 5A backend transcription check passed.")


if __name__ == "__main__":
    main()
