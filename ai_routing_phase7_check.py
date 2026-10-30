"""Explicit offline authoritative routing, consent, lecture and Plan checkpoint."""
from pathlib import Path
import subprocess
import sys

if __name__ == '__main__':
    raise SystemExit(subprocess.run([sys.executable, '-B', '-m', 'pytest', '-q',
        'tests/test_ai_routing_phase7.py', 'tests/test_ai_settings_phase7.py',
        'tests/test_chatgpt_provider_phase6.py', 'lecture_note_pipeline/tests'],
        cwd=Path(__file__).resolve().parent, check=False).returncode)
