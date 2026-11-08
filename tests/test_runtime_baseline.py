"""Reproducible startup contracts; synthetic configuration, no provider calls."""
import importlib
from importlib.metadata import version
import os
from pathlib import Path
import subprocess
import sys

from packaging.requirements import Requirement
import pytest


ROOT = Path(__file__).resolve().parents[1]


def declared_requirements(path):
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.split('#', 1)[0].strip()
        if line.startswith('-r '):
            yield from declared_requirements(path.parent / line[3:].strip())
        elif line:
            yield Requirement(line)


@pytest.mark.parametrize(('manifest', 'distribution', 'module'), [
    ('requirements.txt', 'PyMuPDF', 'pymupdf'),
    ('requirements.txt', 'playwright', 'playwright.sync_api'),
    ('requirements.txt', 'cryptography', 'cryptography.hazmat.primitives.asymmetric.rsa'),
    ('requirements-backend.txt', 'python-dotenv', 'dotenv'),
    ('requirements-backend.txt', 'uvicorn', 'uvicorn'),
    ('requirements-backend.txt', 'mutagen', 'mutagen'),
    ('requirements-backend.txt', 'Pillow', 'PIL.Image'),
    ('requirements-backend.txt', 'psycopg', 'psycopg'),
    ('requirements-backend.txt', 'alembic', 'alembic'),
    ('requirements-dev.txt', 'pytest', 'pytest'),
])
def test_runtime_dependency_is_declared_installed_and_importable(manifest, distribution, module):
    requirements = list(declared_requirements(ROOT / manifest))
    requirement = next(r for r in requirements if r.name.casefold() == distribution.casefold())
    assert version(distribution) in requirement.specifier
    importlib.import_module(module)


def test_documented_env_file_loads_before_app_factory_and_shell_takes_precedence(tmp_path):
    fixture = tmp_path / 'backend.env'
    fixture.write_text('OPENAI_API_KEY=synthetic-file-key\n'
                       'UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE=10\n'
                       'UNIVERSITY_COPILOT_TRANSCRIPTION_PRICING_VERSION=fixture-v1\n')
    script = '''
from unittest.mock import patch
patch("openai.OpenAI", side_effect=AssertionError("No provider calls")).start()
from uvicorn import Config
from backend.app.config import BackendSettings
from backend.app.main import create_app
from backend.app.db import make_engine
from fastapi.testclient import TestClient
import os, sys
assert not BackendSettings.from_env().transcription_available
Config("backend.app.main:create_app", factory=True, env_file=sys.argv[1])
settings = BackendSettings.from_env()
assert settings.openai_api_key == "synthetic-file-key"
assert settings.transcription_pricing_version == "fixture-v1"
app = create_app(settings, engine=make_engine("sqlite://"))
assert TestClient(app).get("/health").json()["transcription_available"] is True
os.environ["OPENAI_API_KEY"] = "synthetic-shell-key"
Config("backend.app.main:create_app", factory=True, env_file=sys.argv[1])
assert BackendSettings.from_env().openai_api_key == "synthetic-shell-key"
assert app.state.settings.openai_api_key == "synthetic-file-key"
os.environ.pop("OPENAI_API_KEY")
assert not BackendSettings.from_env().transcription_available
os.environ["OPENAI_API_KEY"] = "synthetic-file-key"
os.environ["UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE"] = "0"
assert not BackendSettings.from_env().transcription_available
print("Startup environment contract passed")
'''
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith(('OPENAI_', 'UNIVERSITY_COPILOT_'))}
    environment['PYTHONPATH'] = str(ROOT)
    result = subprocess.run([sys.executable, '-B', '-c', script, str(fixture)],
                            cwd=tmp_path, env=environment, capture_output=True,
                            text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert 'Startup environment contract passed' in result.stdout


def test_file_database_preserves_identity_credits_and_replay_after_restart(tmp_path):
    from backend.app.config import BackendSettings
    from backend.app.credits import PROMOTIONAL, credit_balance, post_ledger_entry
    from backend.app.main import create_app
    from backend.app.services import create_invite, create_user
    from fastapi.testclient import TestClient

    settings = BackendSettings(database_url='sqlite:///' + (tmp_path / 'pilot.db').as_posix())
    app = create_app(settings)
    with app.state.session_factory.begin() as session:
        user = create_user(session, 'Synthetic restart test')
        user_id = user.id
        _, code = create_invite(session, user_id)
    with app.state.session_factory.begin() as session:
        original = post_ledger_entry(session, user_id=user_id, amount=100,
                                     entry_type=PROMOTIONAL, idempotency_key='restart-topup')
        original_id = original.id
    with TestClient(app) as client:
        token = client.post('/activate-device', json={'invite_code': code}).json()['device_token']
    app.state.engine.dispose()

    restarted = create_app(settings)
    try:
        with TestClient(restarted) as client:
            assert client.get('/me', headers={'Authorization': 'Bearer ' + token}).json()['id'] == user_id
        with restarted.state.session_factory.begin() as session:
            replay = post_ledger_entry(session, user_id=user_id, amount=100,
                                        entry_type=PROMOTIONAL, idempotency_key='restart-topup')
            assert replay.id == original_id
            balance = credit_balance(session, user_id)
            assert balance.posted == balance.available == 100
            assert balance.reserved == 0
    finally:
        restarted.state.engine.dispose()
