"""OPT-IN real PostgreSQL; refuses nonlocal/nonempty/nonfixture targets. No provider calls."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone, timedelta
from io import BytesIO
import multiprocessing
import os
from threading import Barrier
import uuid
import wave

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, select, update, delete, text
from sqlalchemy.exc import IntegrityError, DataError, DBAPIError
from fastapi import UploadFile

from backend.app.db import Base, make_engine, make_session_factory
from backend.app.migrations import migration_config
from backend.app.models import (User, Job, CreditReservation, AIJobExecution, AIJobResolution,
    CreditLedgerEntry, TranscriptionJobDetail, utcnow)
from backend.app.credits import (PROMOTIONAL, InsufficientCredits, create_reservation,
    credit_balance, post_ledger_entry, settle_reservation)
from backend.app.services import create_user
from backend.postgres_acceptance import acceptance_url, verify_database


@pytest.fixture(autouse=True)
def no_real_provider(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('Real provider construction is forbidden in PostgreSQL acceptance')
    monkeypatch.setattr('openai.OpenAI', forbidden)
    monkeypatch.setattr('httpx.HTTPTransport.handle_request', forbidden)
    monkeypatch.setattr('httpx.AsyncHTTPTransport.handle_async_request', forbidden)


def _reserve_process(url, uid, key, barrier, results):
    engine = make_engine(url)
    sessions = make_session_factory(engine)
    try:
        barrier.wait(15)
        with sessions.begin() as session:
            create_reservation(session, user_id=uid, amount=80, idempotency_key=key)
        results.put('reserved')
    except InsufficientCredits:
        results.put('insufficient')
    except Exception:
        results.put('unexpected_failure')  # Never serialize DSNs or database errors.
    finally:
        engine.dispose()


@pytest.fixture(scope='module')
def pg():
    if os.getenv('UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE') != '1':
        pytest.skip('PostgreSQL acceptance UNEXECUTED: explicit opt-in required')
    if os.getenv('UNIVERSITY_COPILOT_POSTGRES_DISPOSABLE_CONFIRMED') != '1':
        pytest.fail('PostgreSQL acceptance requires disposable confirmation')
    raw = os.getenv('UNIVERSITY_COPILOT_POSTGRES_TEST_URL')
    if not raw:
        pytest.fail('PostgreSQL acceptance requested without a test URL')
    try:
        url = acceptance_url(raw)
        engine = make_engine(url)
        with engine.connect() as connection:
            verify_database(connection, url.database, empty=True)
        cfg = migration_config(url)
        command.upgrade(cfg, '8a1_initial')
        assert len(inspect(engine).get_table_names()) == 9
        sessions = make_session_factory(engine)
        with sessions.begin() as session:
            uid = create_user(session, 'Earlier-revision fixture').id
        command.upgrade(cfg, 'head')
    except Exception:
        raise AssertionError('PostgreSQL acceptance setup failed: verify a reachable NEW EMPTY local fixture database; no fallback is allowed.') from None
    yield engine, sessions, cfg, url, uid
    engine.dispose()  # No DROP DATABASE or deletion of existing user data.


def funded(pg):
    _, sessions, _, _, _ = pg
    with sessions.begin() as session:
        uid = create_user(session, 'Concurrent fixture').id
    with sessions.begin() as session:
        post_ledger_entry(session, user_id=uid, amount=100, entry_type=PROMOTIONAL, idempotency_key='seed')
    return uid


def test_real_migration_rerun_metadata_and_earlier_record(pg):
    engine, sessions, cfg, _, uid = pg
    command.upgrade(cfg, 'head')
    with engine.connect() as connection:
        assert MigrationContext.configure(connection).get_current_heads() == ('8a2_recovery',)
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
    with sessions() as session:
        assert session.get(User, uid).display_name == 'Earlier-revision fixture'


def test_real_constraints_indexes_timezone_uuid_and_numeric_rollback(pg):
    engine, sessions, _, _, _ = pg
    uid = funded(pg)
    with sessions() as session:
        user = session.get(User, uid)
        assert str(uuid.UUID(user.id)) == uid
        assert user.created_at.utcoffset() == timezone.utc.utcoffset(user.created_at)
    with pytest.raises(IntegrityError):
        with sessions.begin() as session:
            session.add(Job(user_id=str(uuid.uuid4()), type='fixture', status='completed'))
    with pytest.raises(DataError):
        with sessions.begin() as session:
            post_ledger_entry(session, user_id=uid, amount=2**40, entry_type=PROMOTIONAL, idempotency_key='overflow')
    inspector = inspect(engine)
    for table in Base.metadata.tables:
        expected = {index.name for index in Base.metadata.tables[table].indexes}
        assert expected.issubset({index['name'] for index in inspector.get_indexes(table)})
        assert len(inspector.get_foreign_keys(table)) == len(Base.metadata.tables[table].foreign_key_constraints)
        expected_checks = {constraint.name for constraint in Base.metadata.tables[table].constraints
                           if constraint.__class__.__name__ == 'CheckConstraint'}
        assert expected_checks.issubset({item['name'] for item in inspector.get_check_constraints(table)})
    with sessions() as session:
        assert credit_balance(session, uid).posted == 100


def test_real_separate_process_reservations_cannot_overspend(pg):
    _, sessions, _, url, _ = pg
    uid = funded(pg)
    ctx = multiprocessing.get_context('spawn')
    barrier, results = ctx.Barrier(2), ctx.Queue()
    processes = [ctx.Process(target=_reserve_process,
                 args=(url, uid, f'process-{n}', barrier, results)) for n in range(2)]
    try:
        for process in processes:
            process.start()
        outcomes = [results.get(timeout=25) for _ in processes]
        for process in processes:
            process.join(10)
            assert process.exitcode == 0
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
                process.join(5)
    assert sorted(outcomes) == ['insufficient', 'reserved']
    with sessions() as session:
        assert credit_balance(session, uid).available == 20


def test_real_concurrent_idempotent_paid_submission_calls_fake_provider_once(pg, tmp_path, monkeypatch):
    from backend.app.config import BackendSettings
    from backend.app.reasoning_config import ReasoningSettings
    from backend.app.main import create_app
    from backend.app.transcriptions import execute_transcription
    from backend.app.transcription_provider import ProviderTranscript
    engine, sessions, _, url, _ = pg
    uid = funded(pg)
    price = dict(input_credits_per_million=100, cached_input_credits_per_million=10, output_credits_per_million=200)
    app = create_app(BackendSettings(environment='production', database_url=url.render_as_string(hide_password=False),
        public_url='https://fixture.example.invalid', openai_api_key='synthetic-key', temp_directory=str(tmp_path),
        transcription_credits_per_minute=10, transcription_pricing_version='fixture',
        reasoning=ReasoningSettings(prices={'gpt-5.6-sol': price}, pricing_version='fixture')), engine=engine)
    # Both requests must pass the initial replay read before either reserves.
    # This exercises the cold uniqueness race, not just replay of an already-running job.
    from backend.app import transcriptions
    gate = Barrier(2)
    original_reserve = transcriptions.create_reservation
    def synchronized_reserve(*args, **kwargs):
        gate.wait(10)
        return original_reserve(*args, **kwargs)
    monkeypatch.setattr(transcriptions, 'create_reservation', synchronized_reserve)
    calls = []
    class FakeProvider:
        def transcribe(self, *args, **kwargs):
            calls.append(1)
            return ProviderTranscript('Fixture result', 'fixture-request', {'total_tokens': 1})
    app.state.transcription_provider = FakeProvider()
    output = BytesIO()
    with wave.open(output, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b'\0\0' * 8000)
    def submit():
        return execute_transcription(app=app, user_id=uid, upload=UploadFile(filename='fixture.wav',
            file=BytesIO(output.getvalue())), idempotency_key='same-paid-key', language=None, prompt=None)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(submit), executor.submit(submit)]
        responses = [future.result(timeout=20) for future in futures]
    assert responses[0]['id'] == responses[1]['id'] and len(calls) == 1
    assert any(result['status'] == 'completed' for result in responses)
    with sessions() as session:
        assert credit_balance(session, uid).posted == 99
        assert len(list(session.scalars(select(CreditLedgerEntry).where(CreditLedgerEntry.user_id == uid)))) == 2


def test_real_concurrent_settlement_exactly_once(pg):
    _, sessions, _, _, _ = pg
    uid = funded(pg)
    with sessions.begin() as session:
        rid = create_reservation(session, user_id=uid, amount=60, idempotency_key='settle-once').id
    def settle():
        with sessions.begin() as session:
            return settle_reservation(session, reservation_id=rid, actual_amount=40, idempotency_key='same-settlement')[1].id
    with ThreadPoolExecutor(max_workers=2) as executor:
        ids = list(executor.map(lambda _: settle(), range(2)))
    assert ids[0] == ids[1]
    with sessions() as session:
        assert credit_balance(session, uid).available == 60


def test_real_pool_dispose_reconnect_preserves_committed_state(pg):
    engine, sessions, _, _, _ = pg
    uid = funded(pg)
    engine.dispose()
    with sessions() as session:
        assert credit_balance(session, uid).posted == 100
    # This is a connection-pool reconnect test, not a PostgreSQL server-restart claim.


def test_real_immutable_audit_guard_prevents_direct_sql_mutation(pg):
    _, sessions, _, _, _ = pg
    uid = funded(pg)
    with sessions.begin() as session:
        rid = create_reservation(session, user_id=uid, amount=60, idempotency_key='audit-hold').id
        job = Job(user_id=uid, type='transcription', status='failed')
        session.add(job)
        session.flush()
        session.add(AIJobExecution(job_id=job.id, reservation_id=rid, phase='resolved'))
        session.flush()
        session.add(AIJobResolution(job_id=job.id, reference=str(uuid.uuid4()), decision='release',
            charged_credits=0, calculated_credits=0, waived_credits=0, reason='Fixture', evidence_reference='fixture-case',
            evidence_kind='provider_nonbillable_confirmation', usage_basis='Fixture', actor='fixture', fingerprint='a'*64))
        job_id = job.id
    for statement in (update(AIJobResolution).where(AIJobResolution.job_id == job_id).values(reason='tampered'),
                      delete(AIJobResolution).where(AIJobResolution.job_id == job_id)):
        with pytest.raises(DBAPIError):
            with sessions.begin() as session:
                session.execute(statement)


def production_fixture_settings(url, folder):
    from backend.app.config import BackendSettings
    from backend.app.reasoning_config import ReasoningSettings
    price = dict(input_credits_per_million=100, cached_input_credits_per_million=10,
                 output_credits_per_million=200)
    return BackendSettings(environment='production', database_url=url.render_as_string(hide_password=False),
        public_url='https://fixture.example.invalid', openai_api_key='synthetic-only',
        temp_directory=str(folder), transcription_credits_per_minute=10,
        transcription_pricing_version='fixture',
        reasoning=ReasoningSettings(prices={'gpt-5.6-sol': price}, pricing_version='fixture'))


def tiny_audio():
    content = BytesIO()
    with wave.open(content, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b'\0\0' * 8000)
    return content.getvalue()


@pytest.mark.parametrize('crash_at', ['reserved', 'running', 'measured'])
def test_real_process_death_restart_and_same_key_never_redispatch(pg, tmp_path, crash_at):
    import subprocess
    import sys
    from backend.app.main import create_app
    from backend.app.transcriptions import execute_transcription
    _, sessions, _, url, _ = pg
    uid = funded(pg)
    counter = tmp_path / 'fake-provider-count.txt'
    folder = tmp_path / 'audio'
    folder.mkdir()
    script = r'''
import os, sys
from pathlib import Path
from io import BytesIO
from fastapi import UploadFile
from sqlalchemy.engine import make_url
sys.path.insert(0, str(Path.cwd() / 'tests'))
from test_backend_phase8a2_postgres import production_fixture_settings, tiny_audio
from backend.postgres_acceptance import verify_database
from backend.app.db import make_engine
from backend.app.main import create_app
from backend.app import transcriptions
from backend.app.transcription_provider import ProviderTranscript
import openai, httpx
def forbidden(*a, **k): raise AssertionError('No real providers permitted')
openai.OpenAI = forbidden
httpx.HTTPTransport.handle_request = forbidden
url = make_url(os.environ['UNIVERSITY_COPILOT_POSTGRES_TEST_URL'])
uid, crash, counter, folder = sys.argv[1:]
engine = make_engine(url)
with engine.connect() as connection:
    verify_database(connection, os.environ['UNIVERSITY_COPILOT_POSTGRES_EXPECTED_DATABASE'])
app = create_app(production_fixture_settings(url, folder), engine=engine)
class Fake:
    def transcribe(self, *a, **k):
        Path(counter).write_text('1')
        if crash == 'running': os._exit(78)
        return ProviderTranscript('synthetic result', 'fixture', {'total_tokens': 1})
app.state.transcription_provider = Fake()
if crash == 'reserved':
    transcriptions.claim_dispatch = lambda *a: os._exit(78)
if crash == 'measured':
    original = transcriptions.record_measurement
    def measured(*a):
        original(*a)
        os._exit(78)
    transcriptions.record_measurement = measured
transcriptions.execute_transcription(app=app, user_id=uid,
    upload=UploadFile(filename='fixture.wav', file=BytesIO(tiny_audio())),
    idempotency_key='crash-fixture', language=None, prompt=None)
'''
    # DB credentials are inherited in memory, never command-line arguments.
    result = subprocess.run([sys.executable, '-B', '-c', script, uid, crash_at, str(counter), str(folder)],
        capture_output=True, text=True, timeout=90)
    assert result.returncode == 78, 'Synthetic crash process did not reach its expected boundary'
    with sessions.begin() as session:
        execution = session.scalar(select(AIJobExecution).join(Job).where(Job.user_id == uid))
        job_id, rid = execution.job_id, execution.reservation_id
        assert execution.phase == crash_at
        execution.lease_expires_at = utcnow() - timedelta(seconds=1)
        session.get(CreditReservation, rid).expires_at = utcnow() - timedelta(days=1)
    restarted_engine = make_engine(url)
    restarted = create_app(production_fixture_settings(url, folder), engine=restarted_engine)
    class ForbiddenReplay:
        def transcribe(self, *args, **kwargs):
            pytest.fail('Recovery/retry must not make another provider call')
    restarted.state.transcription_provider = ForbiddenReplay()
    try:
        response = execute_transcription(app=restarted, user_id=uid,
            upload=UploadFile(filename='fixture.wav', file=BytesIO(tiny_audio())),
            idempotency_key='crash-fixture', language=None, prompt=None)
        assert response['id'] == job_id
        with sessions() as session:
            balance = credit_balance(session, uid)
            assert balance.available == {'reserved': 100, 'running': 98, 'measured': 99}[crash_at]
            assert balance.reserved == (2 if crash_at == 'running' else 0)
            assert session.get(AIJobExecution, job_id).phase == {
                'reserved': 'known_failed', 'running': 'needs_reconciliation', 'measured': 'known_failed'}[crash_at]
        assert counter.exists() is (crash_at != 'reserved')
        if counter.exists():
            assert counter.read_text() == '1'
    finally:
        restarted_engine.dispose()
        for file in folder.iterdir():
            file.unlink()  # Only this synthetic process's disposable orphan audio.


@pytest.mark.parametrize('decision', ['release', 'settle'])
def test_real_manual_reconciliation_durable_idempotent_and_fences_worker(pg, decision):
    from backend.app.job_recovery import (register_execution, claim_dispatch, mark_uncertain,
        reconcile_jobs, resolve_job, record_measurement)
    from backend.app.credits import InvalidCreditOperation
    engine, sessions, _, _, _ = pg
    uid = funded(pg)
    with sessions.begin() as session:
        reservation = create_reservation(session, user_id=uid, amount=60, idempotency_key='recovery')
        job = Job(user_id=uid, type='transcription', status='reserved')
        session.add(job)
        session.flush()
        reservation.related_job_id = job.id
        session.add(TranscriptionJobDetail(job_id=job.id, user_id=uid, idempotency_key='recovery',
            request_fingerprint='a'*64, input_sha256='b'*64, input_size=100, duration_ms=1000,
            provider='openai', model='fixture', prompt_sha256='c'*64, reservation_id=reservation.id,
            pricing_json={'actual_credits': 40}))
        register_execution(session, job, reservation)
        job_id, rid = job.id, reservation.id
    token = claim_dispatch(sessions, job_id, 1)
    mark_uncertain(sessions, job_id, token)
    with sessions.begin() as session:
        session.get(AIJobExecution, job_id).lease_expires_at = utcnow() - timedelta(seconds=1)
        session.get(CreditReservation, rid).expires_at = utcnow() - timedelta(days=1)
    reconcile_jobs(sessions)
    with sessions() as session:
        assert credit_balance(session, uid).available == 40
    args = dict(job_id=job_id, decision=decision, amount=40 if decision == 'settle' else 0,
        reference='case-' + job_id, reason='Verified synthetic evidence', evidence_reference='fixture',
        evidence_kind='provider_metered_usage' if decision == 'settle' else 'provider_nonbillable_confirmation',
        usage_basis='Fixture duration' if decision == 'settle' else 'Fixture nonbillable confirmation',
        usage={'duration_ms': 1000} if decision == 'settle' else None,
        actor='fixture-admin', execution_stopped=True)
    with sessions.begin() as session:
        resolve_job(session, **args)
    engine.dispose()
    with sessions.begin() as session:
        resolve_job(session, **args)
    with sessions() as session:
        assert len(list(session.scalars(select(AIJobResolution).where(AIJobResolution.job_id == job_id)))) == 1
        assert session.get(AIJobExecution, job_id).phase == 'resolved'
        assert credit_balance(session, uid).available == (60 if decision == 'settle' else 100)
    with pytest.raises(InvalidCreditOperation):
        record_measurement(sessions, job_id, token, 40, {'duration_ms': 1000})


def test_real_statement_timeout_rolls_back_reservation_and_json_roundtrip(pg):
    _, sessions, _, _, _ = pg
    uid = funded(pg)
    with pytest.raises(DBAPIError):
        with sessions.begin() as session:
            create_reservation(session, user_id=uid, amount=80, idempotency_key='rolled-back')
            session.execute(text("SET LOCAL statement_timeout = '100ms'"))
            session.execute(text('SELECT pg_sleep(1)'))
    with sessions.begin() as session:
        assert credit_balance(session, uid).available == 100
        assert session.scalar(select(CreditReservation).where(CreditReservation.user_id == uid)) is None
        entry = post_ledger_entry(session, user_id=uid, amount=1, entry_type=PROMOTIONAL,
            idempotency_key='json-roundtrip', metadata={'nested': {'value': None}, 'items': [1, True, 'fixture']})
        entry_id = entry.id
    with sessions() as session:
        assert session.get(CreditLedgerEntry, entry_id).metadata_json == {
            'nested': {'value': None}, 'items': [1, True, 'fixture']}
