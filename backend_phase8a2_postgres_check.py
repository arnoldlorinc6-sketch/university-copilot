"""Explicit, optional local PostgreSQL acceptance; never imply a skipped run passed."""
import os
from pathlib import Path
import subprocess
import sys


if __name__ == '__main__':
    if (os.getenv('UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE') != '1' or
            os.getenv('UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED') != '1' or
            not os.getenv('UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE') or
            not os.getenv('UNIVERSITY_COPILOT_POSTGRES_TEST_URL')):
        raise SystemExit('PostgreSQL acceptance UNEXECUTED: opt-in, disposable confirmation, expected database identity and test URL are required.')
    raise SystemExit(subprocess.run([sys.executable, '-B', '-m', 'pytest', '-q', '-rs',
        'tests/test_backend_phase8a2_postgres.py'], cwd=Path(__file__).resolve().parent).returncode)
