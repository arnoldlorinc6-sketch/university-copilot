"""Deployment preparation only: synthetic settings, disposable databases, no provider/network."""
from dataclasses import replace
from io import StringIO, BytesIO
from pathlib import Path
import hashlib
import os
import subprocess
import sys
import traceback

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import CheckConstraint, inspect, select, text
from fastapi import UploadFile
from fastapi.testclient import TestClient

from backend.app.config import BackendSettings
from backend.app.deployment import BackendConfigurationError, database_url
from backend.app.db import Base, initialize_schema, make_engine, make_session_factory, prepare_schema
from backend.app.main import create_app
from backend.app.migrations import migration_config
from backend.app.reasoning_config import ReasoningSettings
from backend.app import models


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    for key in list(os.environ):
        if key.startswith(('UNIVERSITY_COPILOT_', 'OPENAI_')) or key == 'DATABASE_URL':
            monkeypatch.delenv(key)
    # A malformed provider client configuration must never make paid calls.
    monkeypatch.setattr('openai.OpenAI', lambda *a, **k: pytest.fail('No provider client in preparation tests'))


def production(tmp_path):
    price = dict(input_credits_per_million=100, cached_input_credits_per_million=10,
                 output_credits_per_million=200)
    return BackendSettings(environment='production',
        database_url='postgresql://fixture:fixture-secret@db.example.invalid:5432/fixture',
        public_url='https://fixture.up.railway.app', openai_api_key='synthetic-provider-key',
        temp_directory=str(tmp_path / 'audio'), transcription_credits_per_minute=10,
        transcription_pricing_version='fixture',
        reasoning=ReasoningSettings(prices={'gpt-5.6-sol': price}, pricing_version='fixture'))


def disposable(tmp_path, monkeypatch):
    monkeypatch.setenv('UNIVERSITY_COPILOT_ALLOW_DISPOSABLE_SQLITE_MIGRATION', '1')
    url = 'sqlite:///' + (tmp_path / 'empty-fixture.db').as_posix()
    return url, migration_config(url)


def test_development_defaults_and_no_railway_env_leak(monkeypatch):
    monkeypatch.setenv('DATABASE_URL', 'postgresql://not-used:secret@remote.invalid/ignored')
    settings = BackendSettings.from_env()
    assert settings.database_url == 'sqlite:///./backend/university_copilot_dev.db'
    assert settings.environment == 'development' and settings.temp_directory is None
    assert not settings.transcription_available


@pytest.mark.parametrize('override', [
    {'database_url': 'sqlite:///real-pilot.db'}, {'database_url': 'postgresql://user@host/db'},
    {'public_url': None}, {'public_url': 'http://fixture.up.railway.app'},
    {'public_url': 'https://localhost'}, {'public_url': 'https://127.0.0.1'},
    {'public_url': 'https://[::1]'}, {'public_url': 'https://a:b@host.example'},
    {'openai_api_key': None}, {'openai_api_key': 'bad\nkey'},
    {'device_token_days': None}, {'transcription_credits_per_minute': 0},
    {'transcription_pricing_version': 'unconfigured'},
    {'transcription_reservation_buffer_bps': 9999},
    {'transcription_timeout_seconds': float('nan')},
    {'reasoning': ReasoningSettings()}, {'temp_directory': 'relative/path'},
    {'environment': 'prod-typo'},
])
def test_invalid_production_settings_fail_before_any_engine(tmp_path, override, monkeypatch):
    def forbidden(*args):
        pytest.fail('Invalid production configuration reached database initialization')
    monkeypatch.setattr('backend.app.main.make_engine', forbidden)
    with pytest.raises(BackendConfigurationError):
        create_app(replace(production(tmp_path), **override))


def test_valid_production_settings_and_secret_safe_repr(tmp_path):
    settings = production(tmp_path)
    settings.validate()
    assert 'fixture-secret' not in repr(settings)
    assert 'synthetic-provider-key' not in repr(settings)


@pytest.mark.parametrize('name,value', [
    ('UNIVERSITY_COPILOT_DATABASE_URL', 'postgresql://u:secret-do-not-print@host:bad/db'),
    ('UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE', 'secret-do-not-print'),
    ('UNIVERSITY_COPILOT_REASONING_MAX_INPUT_TOKENS', 'secret-do-not-print'),
    ('UNIVERSITY_COPILOT_REASONING_STAGE_MODELS_JSON', 'secret-do-not-print'),
])
def test_env_parse_errors_are_secret_safe(monkeypatch, name, value):
    monkeypatch.setenv('UNIVERSITY_COPILOT_BACKEND_ENV', 'production')
    monkeypatch.setenv(name, value)
    with pytest.raises(BackendConfigurationError) as error:
        BackendSettings.from_env()
    assert 'secret-do-not-print' not in str(error.value)
    assert 'secret-do-not-print' not in ''.join(traceback.format_exception(error.value))


def test_production_env_database_url_fallback_and_explicit_precedence(tmp_path, monkeypatch):
    import json
    settings = production(tmp_path)
    monkeypatch.setenv('UNIVERSITY_COPILOT_BACKEND_ENV', 'production')
    monkeypatch.setenv('DATABASE_URL', settings.database_url)
    monkeypatch.setenv('UNIVERSITY_COPILOT_PUBLIC_URL', settings.public_url)
    monkeypatch.setenv('UNIVERSITY_COPILOT_TEMP_DIRECTORY', settings.temp_directory)
    monkeypatch.setenv('OPENAI_API_KEY', settings.openai_api_key)
    monkeypatch.setenv('UNIVERSITY_COPILOT_TRANSCRIPTION_CREDITS_PER_MINUTE', '10')
    monkeypatch.setenv('UNIVERSITY_COPILOT_TRANSCRIPTION_PRICING_VERSION', 'fixture')
    monkeypatch.setenv('UNIVERSITY_COPILOT_REASONING_PRICING_VERSION', 'fixture')
    monkeypatch.setenv('UNIVERSITY_COPILOT_REASONING_PRICING_JSON', json.dumps(settings.reasoning.prices))
    assert BackendSettings.from_env().database_url == settings.database_url
    monkeypatch.setenv('UNIVERSITY_COPILOT_DATABASE_URL', 'postgres://u:p@other.invalid/explicit')
    assert BackendSettings.from_env().database_url.endswith('/explicit')
    monkeypatch.setenv('UNIVERSITY_COPILOT_REASONING_STAGE_MODELS_JSON', '[]')
    with pytest.raises(BackendConfigurationError):
        BackendSettings.from_env()


@pytest.mark.parametrize('prefix', ['postgres://', 'postgresql://', 'postgresql+psycopg://'])
def test_postgres_driver_normalization_without_connection(prefix):
    import psycopg
    engine = make_engine(prefix + 'fixture:fixture@db.example.invalid/empty')
    try:
        assert engine.dialect.driver == 'psycopg'
        assert engine.dialect.name == 'postgresql'
        assert database_url(prefix + 'fixture:fixture@db.example.invalid/empty').drivername == 'postgresql+psycopg'
    finally:
        engine.dispose()


def test_migration_has_no_implicit_database(monkeypatch):
    monkeypatch.setenv('UNIVERSITY_COPILOT_DATABASE_URL', 'sqlite:///must-not-be-opened.db')
    with pytest.raises(BackendConfigurationError, match='MIGRATION_DATABASE_URL'):
        command.upgrade(migration_config(), 'head')
    assert not Path('must-not-be-opened.db').exists()


def test_sqlite_migration_requires_disposable_opt_in(tmp_path):
    target = tmp_path / 'not-created.db'
    with pytest.raises(BackendConfigurationError, match='opt-in'):
        command.upgrade(migration_config('sqlite:///' + target.as_posix()), 'head')
    assert not target.exists()


def test_initial_migration_matches_all_metadata_constraints_and_round_trip(tmp_path, monkeypatch):
    url, cfg = disposable(tmp_path, monkeypatch)
    command.upgrade(cfg, 'head')
    engine = make_engine(url)
    try:
        with engine.connect() as connection:
            context = MigrationContext.configure(connection)
            assert context.get_current_heads() == ('8a2_recovery',)
            differences = compare_metadata(context, Base.metadata)
            assert differences == []
            inspector = inspect(connection)
            assert set(inspector.get_table_names()) == set(Base.metadata.tables) | {'alembic_version'}
            for table in Base.metadata.sorted_tables:
                assert {col['name'] for col in inspector.get_columns(table.name)} == set(table.columns.keys())
                expected_checks = {c.name for c in table.constraints if isinstance(c, CheckConstraint)}
                assert expected_checks == {c['name'] for c in inspector.get_check_constraints(table.name)}
        command.downgrade(cfg, 'base')
        assert set(inspect(engine).get_table_names()) == {'alembic_version'}
        command.upgrade(cfg, 'head')
        assert 'users' in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_existing_unversioned_sqlite_refused_without_schema_mutation(tmp_path, monkeypatch):
    url, cfg = disposable(tmp_path, monkeypatch)
    engine = make_engine(url)
    initialize_schema(engine)
    engine.dispose()
    path = tmp_path / 'empty-fixture.db'
    before = hashlib.sha256(path.read_bytes()).digest()
    with pytest.raises(BackendConfigurationError, match='unversioned existing schema'):
        command.upgrade(cfg, 'head')
    assert hashlib.sha256(path.read_bytes()).digest() == before


def test_postgres_offline_sql_has_full_baseline_and_no_secret():
    config = migration_config('postgresql://fixture:secret-not-in-ddl@db.example.invalid/empty')
    config.output_buffer = output = StringIO()
    command.upgrade(config, 'head', sql=True)
    ddl = output.getvalue()
    assert 'secret-not-in-ddl' not in ddl
    for table in Base.metadata.tables:
        assert 'CREATE TABLE ' + table in ddl
    assert 'TIMESTAMP WITH TIME ZONE' in ddl and ' JSON' in ddl
    assert 'uq_credit_reservation_user_key' in ddl
    assert "CHECK (status = 'posted')" in ddl
    assert 'REFERENCES credit_reservations' in ddl


def test_production_startup_is_read_only_and_rejects_missing_schema(tmp_path, monkeypatch):
    url, cfg = disposable(tmp_path, monkeypatch)
    engine = make_engine(url)
    with pytest.raises(BackendConfigurationError, match='Alembic head'):
        prepare_schema(engine, production(tmp_path))
    assert inspect(engine).get_table_names() == []
    command.upgrade(cfg, 'head')
    monkeypatch.setattr('backend.app.db.initialize_schema', lambda *a: pytest.fail('Production ran create_all'))
    app = create_app(production(tmp_path), engine=engine)
    assert TestClient(app).get('/health').status_code == 200
    with engine.begin() as connection:
        connection.execute(text("UPDATE alembic_version SET version_num='wrong-version'"))
    with pytest.raises(BackendConfigurationError, match='Alembic head'):
        prepare_schema(engine, production(tmp_path))
    engine.dispose()


def test_production_admin_does_not_bootstrap_or_reset(tmp_path, monkeypatch):
    from backend import admin
    settings = production(tmp_path)
    monkeypatch.setattr(BackendSettings, 'from_env', classmethod(lambda cls: settings))
    monkeypatch.setattr(admin, 'make_engine', lambda *a: pytest.fail('Production reset reached database'))
    with pytest.raises(SystemExit, match='forbidden in production'):
        admin.main(['reset-dev-db', '--yes'])
    url, cfg = disposable(tmp_path, monkeypatch)
    command.upgrade(cfg, 'head')
    engine = make_engine(url)
    monkeypatch.setattr(admin, 'make_engine', lambda *a: engine)
    monkeypatch.setattr('backend.app.db.initialize_schema', lambda *a: pytest.fail('Admin create_all'))
    assert admin.main(['list-users']) == 0
    engine.dispose()


def test_migrated_database_retains_credit_invariants(tmp_path, monkeypatch):
    from backend.app.credits import PROMOTIONAL, credit_balance, post_ledger_entry, create_reservation, settle_reservation
    from backend.app.services import create_user
    url, cfg = disposable(tmp_path, monkeypatch)
    command.upgrade(cfg, 'head')
    engine = make_engine(url)
    sessions = make_session_factory(engine)
    with sessions.begin() as session:
        user_id = create_user(session, 'Synthetic migrated test').id
    with sessions.begin() as session:
        post_ledger_entry(session, user_id=user_id, amount=100, entry_type=PROMOTIONAL, idempotency_key='seed')
    with sessions.begin() as session:
        reservation_id = create_reservation(session, user_id=user_id, amount=60, idempotency_key='reserve').id
    for _ in range(2):
        with sessions.begin() as session:
            settle_reservation(session, reservation_id=reservation_id, actual_amount=40, idempotency_key='settle')
    with sessions() as session:
        assert credit_balance(session, user_id).available == 60
        assert len(list(session.scalars(select(models.CreditLedgerEntry)))) == 2
    engine.dispose()


def test_configured_audio_directory_and_cleanup(tmp_path):
    from backend.app.transcriptions import save_upload
    upload = UploadFile(filename='fixture.wav', file=BytesIO(b'fixture-content'))
    path, _, _ = save_upload(upload, limit=100, directory=tmp_path)
    try:
        assert path.parent == tmp_path
    finally:
        path.unlink()
    with pytest.raises(Exception):
        save_upload(UploadFile(filename='fixture.wav', file=BytesIO(b'over-limit')), limit=1, directory=tmp_path)
    assert not list(tmp_path.iterdir())


def test_development_launch_shape_with_explicit_env_file_and_disposable_data(tmp_path):
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith(('UNIVERSITY_COPILOT_', 'OPENAI_')) and k != 'DATABASE_URL'}
    environment['PYTHONPATH'] = str(ROOT)
    fixture = tmp_path / 'backend.env'
    fixture.write_text('UNIVERSITY_COPILOT_DATABASE_URL=sqlite:///' + (tmp_path / 'local.db').as_posix() + '\n')
    script = '''
from uvicorn import Config
from fastapi.testclient import TestClient
import sys
config = Config('backend.app.main:create_app', factory=True, env_file=sys.argv[1], host='127.0.0.1', port=8000)
config.load()
assert config.host == '127.0.0.1' and config.port == 8000
with TestClient(config.loaded_app) as client:
    assert client.get('/health').status_code == 200
print('Local factory startup passed')
'''
    result = subprocess.run([sys.executable, '-B', '-c', script, str(fixture)], cwd=tmp_path,
                            env=environment, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert 'Local factory startup passed' in result.stdout
