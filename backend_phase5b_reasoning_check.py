"""Explicit offline Phase 5B check; no credentials or paid model requests."""
from pathlib import Path
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parent
    return subprocess.run([sys.executable, '-B', '-m', 'pytest', '-q',
        'tests/test_backend_phase5b_reasoning.py', 'tests/test_desktop_phase5b_reasoning.py',
        'tests/test_backend_phase5a_transcription.py', 'tests/test_desktop_phase5a_transcription.py',
        'tests/test_runtime_baseline.py'], cwd=root, check=False).returncode


if __name__ == '__main__':
    raise SystemExit(main())
