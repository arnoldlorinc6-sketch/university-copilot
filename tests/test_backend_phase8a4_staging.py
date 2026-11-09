"""Offline staging contracts; disposable SQLite injection is NOT hosted evidence."""
import asyncio
from dataclasses import replace
import json
import logging
import os
from pathlib import Path

from alembic import command
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from ai_contracts.reasoning import ReasoningRequest
from backend.app.config import BackendSettings
from backend.app.db import make_engine
from backend.app.deployment import BackendConfigurationError
from backend.app.main import create_app
from backend.app.migrations import migration_config
from backend.app.models import CreditLedgerEntry, CreditReservation
from backend.app.hosted_http import HostedBodyLimitMiddleware
from backend.app.reasoning import capabilities, execute_reasoning
from backend.app.services import create_user, create_invite
from backend.railway_runtime import staging_settings, main, SafeFormatter, cleanup_orphan_audio


@pytest.fixture(autouse=True)
def no_real_environment(monkeypatch):
    for key in list(os.environ):
        if key.startswith(('UNIVERSITY_COPILOT_', 'OPENAI_')) or key in {'DATABASE_URL', 'PORT'}:
            monkeypatch.delenv(key)
    monkeypatch.setattr('openai.OpenAI', lambda *a, **k: pytest.fail('No real provider'))


def stage_environment(monkeypatch, tmp_path):
    for key, value in dict(UNIVERSITY_COPILOT_BACKEND_ENV='production',
        UNIVERSITY_COPILOT_DEPLOYMENT_LABEL='staging', UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED='0',
        DATABASE_URL='postgresql://fixture:private-fixture-secret@postgres.railway.internal/railway',
        UNIVERSITY_COPILOT_EXPECTED_DATABASE='railway',
        UNIVERSITY_COPILOT_PUBLIC_URL='https://fixture.up.railway.app',
        UNIVERSITY_COPILOT_TEMP_DIRECTORY=str(tmp_path / 'audio'), PORT='8181').items():
        monkeypatch.setenv(key, value)


@pytest.fixture
def api(tmp_path, monkeypatch):
    stage_environment(monkeypatch, tmp_path)
    monkeypatch.setenv('UNIVERSITY_COPILOT_ALLOW_DISPOSABLE_SQLITE_MIGRATION', '1')
    local = 'sqlite:///' + (tmp_path / 'staging-fixture.db').as_posix()
    command.upgrade(migration_config(local), 'head')
    engine = make_engine(local)
    app = create_app(staging_settings(), engine=engine)
    yield app
    engine.dispose()


def test_keyless_production_staging_is_explicit_and_capabilities_unavailable(tmp_path, monkeypatch):
    stage_environment(monkeypatch, tmp_path)
    settings = staging_settings()
    assert settings.environment == 'production' and not settings.ai_execution_enabled
    assert settings.openai_api_key is None
    assert not any(capabilities(settings).values())
    assert settings.transcription_credits_per_minute == 0
    assert settings.reasoning.pricing_version == 'unconfigured'
    # Even a stray key/valid prices cannot bypass the execution switch.
    assert not any(capabilities(replace(settings, openai_api_key='synthetic',
        transcription_credits_per_minute=10)).values())


def test_explicit_database_trust_file_enables_hostname_verification(tmp_path,monkeypatch):
    from backend.app.deployment import database_url
    stage_environment(monkeypatch,tmp_path)
    public_ca=str(Path(__file__).resolve().parents[1]/'backend/certificates/railway-staging-root-ca.crt')
    monkeypatch.setenv('UNIVERSITY_COPILOT_DATABASE_SSL_ROOT_CERT',public_ca)
    url=database_url(staging_settings().database_url)
    assert url.query['sslmode']=='verify-full'
    assert url.query['sslrootcert']==public_ca
    assert url.query['connect_timeout']=='5'


@pytest.mark.parametrize('kind',['relative','missing','invalid'])
def test_invalid_database_trust_file_fails_closed_without_connecting(tmp_path,monkeypatch,kind):
    stage_environment(monkeypatch,tmp_path)
    path=tmp_path/'invalid-ca.pem';path.write_text('synthetic-private-input')
    value={'relative':'relative.pem','missing':str(tmp_path/'missing.pem'),'invalid':str(path)}[kind]
    monkeypatch.setenv('UNIVERSITY_COPILOT_DATABASE_SSL_ROOT_CERT',value)
    monkeypatch.setattr('backend.railway_runtime.make_engine',lambda *a:pytest.fail('No database access'))
    with pytest.raises(BackendConfigurationError) as error:main(['serve'])
    assert 'synthetic-private-input' not in str(error.value) and value not in str(error.value)


@pytest.mark.parametrize('key,value', [
    ('UNIVERSITY_COPILOT_BACKEND_ENV', 'development'),
    ('UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED', '1'),
    ('UNIVERSITY_COPILOT_AI_EXECUTION_ENABLED', 'no'),
    ('UNIVERSITY_COPILOT_DEPLOYMENT_LABEL', 'production'),
    ('UNIVERSITY_COPILOT_EXPECTED_DATABASE', 'other'),
    ('DATABASE_URL', 'postgresql://u:p@public.example/railway'),
    ('DATABASE_URL', 'sqlite:///real-pilot.db'),
])
def test_hosted_guard_rejects_unsafe_mode_or_target_before_connection(tmp_path, monkeypatch, key, value):
    stage_environment(monkeypatch, tmp_path)
    monkeypatch.setenv(key, value)
    monkeypatch.setattr('backend.railway_runtime.make_engine', lambda *a: pytest.fail('No database access'))
    with pytest.raises(BackendConfigurationError):
        main(['serve'])


def test_missing_port_and_missing_migration_confirmation_stop_before_engine(tmp_path, monkeypatch):
    stage_environment(monkeypatch, tmp_path)
    monkeypatch.delenv('PORT')
    monkeypatch.setattr('backend.railway_runtime.make_engine', lambda *a: pytest.fail('No database access'))
    for arguments in (['serve'], ['migrate'], ['admin', 'create-user']):
        with pytest.raises(BackendConfigurationError):
            main(arguments)


def test_ready_checks_current_schema_and_fails_without_secret_details(api, monkeypatch):
    client = TestClient(api)
    assert client.get('/ready').json() == {'status': 'ready', 'deployment': 'staging'}
    assert not any(client.get('/health').json()['capabilities'].values())
    assert client.get('/health/', follow_redirects=False).status_code == 404
    def broken(*a):
        raise RuntimeError('private-fixture-secret postgres://private')
    monkeypatch.setattr('backend.app.routes.health.prepare_schema', broken)
    response = client.get('/ready')
    assert response.status_code == 503 and response.json() == {'status': 'not_ready'}


def activate(api):
    with api.state.session_factory.begin() as session:
        user = create_user(session, 'Synthetic staging user')
        _, code = create_invite(session, user.id)
    response = TestClient(api).post('/activate-device', json={'invite_code': code})
    assert response.status_code == 201
    return {'Authorization': 'Bearer ' + response.json()['device_token']}


def test_keyless_uploads_and_reasoning_do_not_reserve_or_construct_provider(api):
    client = TestClient(api)
    headers = activate(api)
    response = client.post('/transcriptions', headers=headers,
        files={'file': ('fixture.wav', b'synthetic', 'audio/wav')}, data={'idempotency_key': 'no-paid-work'})
    assert response.status_code == 503
    body = ReasoningRequest(task_type='lecture_notes', structured_input={}, idempotency_key='disabled')
    with pytest.raises(Exception) as error:
        execute_reasoning(app=api, user_id='unused-fixture', body=body, visual=False)
    assert error.value.status_code == 503
    with api.state.session_factory() as session:
        assert list(session.scalars(select(CreditReservation))) == []
        assert list(session.scalars(select(CreditLedgerEntry))) == []


def test_hosted_invalid_contract_and_internal_errors_are_sanitized(api):
    client = TestClient(api, raise_server_exceptions=False)
    response = client.post('/activate-device', json={'invite_code': 'private-secret'})
    assert response.status_code == 422 and 'private-secret' not in response.text
    @api.get('/fixture-error')
    def crash():
        raise RuntimeError('private-secret postgres://credentials')
    response = client.get('/fixture-error')
    assert response.status_code == 500 and response.json() == {'detail': 'Backend request failed.'}


def test_hosted_content_length_and_content_type_reject_before_parsing(api):
    client = TestClient(api)
    response = client.post('/transcriptions', content=b'fixture', headers={'Content-Length': str(20 * 1024 * 1024)})
    assert response.status_code == 413
    assert client.post('/transcriptions', content=b'fixture').status_code == 415


@pytest.mark.parametrize('mode,status', [('oversized', 413), ('slow', 408), ('disconnect', None)])
def test_chunked_no_length_deadline_and_disconnect_never_reach_parser(api, mode, status):
    async def run():
        sent, reached = [], []
        async def downstream(*args):
            reached.append(True)
        async def receive():
            if mode == 'slow':
                await asyncio.sleep(1)
            if mode == 'disconnect':
                return {'type': 'http.disconnect'}
            return {'type': 'http.request', 'body': b'x' * 40000, 'more_body': True}
        async def send(message):
            sent.append(message)
        await HostedBodyLimitMiddleware(downstream, deadline_seconds=0.01)(
            {'type': 'http', 'app': api, 'path': '/activate-device', 'method': 'POST', 'headers': []}, receive, send)
        assert not reached
        assert ([item['status'] for item in sent if item['type'] == 'http.response.start'] ==
                ([] if status is None else [status]))
    asyncio.run(run())


def test_safe_logging_omits_messages_arguments_and_exception_values():
    try:
        raise ValueError('private-fixture-secret')
    except ValueError:
        import sys
        record = logging.LogRecord('uvicorn.error', logging.ERROR, __file__, 1,
            'Authorization Bearer %s', ('private-fixture-secret',), sys.exc_info())
    text = SafeFormatter().format(record)
    assert json.loads(text)['exception_type'] == 'ValueError'
    assert 'private-fixture-secret' not in text and 'Bearer' not in text


def test_concurrency_warning_has_safe_specific_event_without_message_or_arguments():
    record=logging.LogRecord('uvicorn.error',logging.WARNING,__file__,1,
        'Exceeded concurrency limit.',(),None)
    assert json.loads(SafeFormatter().format(record))=={
        'level':'WARNING','event':'http_concurrency_rejected'}
    record.args=('synthetic-private-input',)
    safe=SafeFormatter().format(record)
    assert 'synthetic-private-input' not in safe and json.loads(safe)['event']=='backend_runtime'


def test_staging_audio_sweep_removes_only_known_files(tmp_path):
    settings = BackendSettings(temp_directory=str(tmp_path))
    audio = tmp_path / 'uc-transcription-synthetic.wav'
    untouched = tmp_path / 'unrelated.txt'
    audio.write_bytes(b'fixture')
    untouched.write_text('retain')
    cleanup_orphan_audio(settings)
    assert not audio.exists() and untouched.read_text() == 'retain'


def test_deployment_manifest_single_replica_readiness_and_no_automatic_migration():
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / 'railway.json').read_text())
    assert config['deploy']['numReplicas'] == 1
    assert config['deploy']['healthcheckPath'] == '/ready'
    assert 'preDeployCommand' not in config['deploy']
    assert config['deploy']['startCommand'].endswith('railway_runtime serve')
    image = (root / 'backend/Dockerfile').read_text()
    assert 'python:3.12-' in image and 'USER copilot' in image
    assert 'COPY . ' not in image and 'requirements-staging.txt' in image


@pytest.mark.parametrize('flag', ['--database-url', '--database-u'])
def test_guarded_admin_rejects_full_and_abbreviated_target_override(api, monkeypatch, flag):
    monkeypatch.setattr('backend.railway_runtime.make_engine', lambda *a: api.state.engine)
    monkeypatch.setattr('backend.railway_runtime.verify_target', lambda *a: None)
    with pytest.raises(BackendConfigurationError, match='cannot override'):
        main(['--confirm-staging-target', 'admin', '--', flag, 'sqlite:///wrong.db', 'list-users'])


def test_restart_preserves_identity_credits_and_inert_job_but_holds_uncertain_work(api):
    from datetime import timedelta
    from backend.app.credits import post_ledger_entry, create_reservation, credit_balance, PROMOTIONAL
    from backend.app.services import create_connection_job
    from backend.app.models import Job, User, AIJobExecution, utcnow
    from backend.app.job_recovery import register_execution, claim_dispatch
    factory = api.state.session_factory
    with factory.begin() as session:
        uid = create_user(session, 'Synthetic restart user').id
    with factory.begin() as session:
        post_ledger_entry(session, user_id=uid, amount=100, entry_type=PROMOTIONAL, idempotency_key='seed')
        inert = create_connection_job(session, session.get(User, uid)).id
        jobs = []
        for key in ('unstarted', 'uncertain'):
            hold = create_reservation(session, user_id=uid, amount=20, idempotency_key=key)
            job = Job(user_id=uid, type='transcription', status='reserved')
            session.add(job)
            session.flush()
            hold.related_job_id = job.id
            register_execution(session, job, hold)
            jobs.append(job.id)
    claim_dispatch(factory, jobs[1], 1)
    with factory.begin() as session:
        session.get(AIJobExecution, jobs[1]).lease_expires_at = utcnow() - timedelta(seconds=1)
    restarted_engine = make_engine(api.state.engine.url)
    try:
        restarted = create_app(api.state.settings, engine=restarted_engine)
        with restarted.state.session_factory() as session:
            assert session.get(Job, inert).status == 'completed'
            assert session.get(Job, jobs[0]).status == 'failed'
            assert session.get(Job, jobs[1]).status == 'needs_reconciliation'
            assert credit_balance(session, uid).posted == 100
            assert credit_balance(session, uid).available == 80
    finally:
        restarted_engine.dispose()
