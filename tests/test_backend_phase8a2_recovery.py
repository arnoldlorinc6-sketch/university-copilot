"""Offline hard-failure boundaries; all databases and provider results are synthetic."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
import json
from threading import Barrier

import pytest
from sqlalchemy import select, update, delete
from sqlalchemy.exc import DBAPIError

from backend.app.config import BackendSettings
from backend.app.credits import (PROMOTIONAL, InvalidCreditOperation, IdempotencyConflict,
    create_reservation, post_ledger_entry, credit_balance, release_reservation, settle_reservation)
from backend.app.job_recovery import (register_execution, claim_dispatch, record_measurement,
    mark_uncertain, finish_execution, reconcile_jobs, inspect_recovery, resolve_job)
from backend.app.main import create_app
from backend.app.models import (Job, CreditReservation, AIJobExecution, AIJobResolution,
    CreditLedgerEntry, TranscriptionJobDetail, utcnow)
from backend.app.services import create_user


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr('openai.OpenAI', lambda *a, **k: pytest.fail('No paid calls'))
    settings = BackendSettings(database_url='sqlite:///' + (tmp_path / 'recovery.db').as_posix())
    app = create_app(settings)
    factory = app.state.session_factory
    with factory.begin() as session:
        uid = create_user(session, 'Synthetic recovery user').id
    with factory.begin() as session:
        post_ledger_entry(session, user_id=uid, amount=100, entry_type=PROMOTIONAL, idempotency_key='seed')
    yield app, factory, uid, settings
    app.state.engine.dispose()


def reserved(env, *, key='fixture', legacy=False):
    _, factory, uid, _ = env
    with factory.begin() as session:
        reservation = create_reservation(session, user_id=uid, amount=60, idempotency_key=key)
        job = Job(user_id=uid, type='transcription', status='running', result_json=None)
        session.add(job)
        session.flush()
        reservation.related_job_id = job.id
        session.add(TranscriptionJobDetail(job_id=job.id, user_id=uid, idempotency_key=key,
            request_fingerprint='a'*64, input_sha256='b'*64, input_size=100, duration_ms=1000,
            provider='openai', model='fixture', prompt_sha256='c'*64, reservation_id=reservation.id,
            pricing_json={'actual_credits': 40}))
        if not legacy:
            register_execution(session, job, reservation)
        return job.id, reservation.id


def expire(factory, job_id, reservation_id):
    with factory.begin() as session:
        session.get(CreditReservation, reservation_id).expires_at = utcnow() - timedelta(days=1)
        execution = session.get(AIJobExecution, job_id)
        if execution:
            execution.lease_expires_at = utcnow() - timedelta(seconds=1)


def balance(env):
    with env[1]() as session:
        return credit_balance(session, env[2])


def resolution(job_id, *, settle=False):
    return dict(job_id=job_id, decision='settle' if settle else 'release', amount=40 if settle else 0,
        reference='case-1', reason='Synthetic evidence confirmed by operator', evidence_reference='case-fixture-1',
        evidence_kind='provider_metered_usage' if settle else 'provider_nonbillable_confirmation',
        usage_basis='Measured duration at saved service price' if settle else 'Provider confirmed no billable work',
        usage={'duration_ms': 1000} if settle else None, actor='fixture-admin', execution_stopped=True)


def test_reserved_but_unstarted_restart_releases_without_dispatch(env):
    job_id, rid = reserved(env)
    expire(env[1], job_id, rid)
    restarted = create_app(env[3])
    try:
        with restarted.state.session_factory() as session:
            assert session.get(Job, job_id).status == 'failed'
            assert session.get(CreditReservation, rid).status == 'released'
        assert balance(env).available == 100
        with pytest.raises(InvalidCreditOperation):
            claim_dispatch(env[1], job_id, 1)
    finally:
        restarted.state.engine.dispose()


def test_expired_running_or_ambiguous_hold_stays_nonspendable_after_restart(env):
    job_id, rid = reserved(env)
    token = claim_dispatch(env[1], job_id, 1)
    expire(env[1], job_id, rid)
    assert balance(env).available == 40 and balance(env).reserved == 60
    restarted = create_app(env[3])
    restarted.state.engine.dispose()
    with env[1]() as session:
        assert session.get(AIJobExecution, job_id).phase == 'needs_reconciliation'
        assert session.get(Job, job_id).status == 'needs_reconciliation'
        assert session.get(CreditReservation, rid).status == 'active'
    assert balance(env).available == 40
    for operation in (lambda s: release_reservation(s, reservation_id=rid, idempotency_key='bypass'),
                      lambda s: settle_reservation(s, reservation_id=rid, actual_amount=30, idempotency_key='bypass')):
        with pytest.raises(InvalidCreditOperation, match='reconciliation'):
            with env[1].begin() as session:
                operation(session)


def test_metered_receipt_survives_crash_before_validation_and_settles_once(env):
    job_id, rid = reserved(env)
    token = claim_dispatch(env[1], job_id, 1)
    record_measurement(env[1], job_id, token, 40, {'duration_ms': 1000})
    expire(env[1], job_id, rid)
    assert reconcile_jobs(env[1])['settled_measured'] == 1
    assert reconcile_jobs(env[1])['settled_measured'] == 0
    assert balance(env).posted == balance(env).available == 60
    with env[1]() as session:
        assert session.get(Job, job_id).result_json is None
        detail = session.get(TranscriptionJobDetail, job_id)
        assert detail.failure_category == 'result_interrupted'
        assert detail.usage_json == {'duration_ms': 1000}
        assert len(list(session.scalars(select(CreditLedgerEntry)))) == 2


def test_live_measurement_not_taken_over_until_lease_expires(env):
    job_id, rid = reserved(env)
    token = claim_dispatch(env[1], job_id, 30)
    record_measurement(env[1], job_id, token, 40, {'duration_ms': 1000})
    assert reconcile_jobs(env[1])['settled_measured'] == 0
    for _ in range(2):
        with env[1].begin() as session:
            finish_execution(session, job_id, token=token, failure='invalid_output')
    assert balance(env).posted == 60


@pytest.mark.parametrize('settle', [False, True])
def test_manual_resolution_is_validated_audited_idempotent_and_fences_old_worker(env, settle):
    job_id, rid = reserved(env)
    token = claim_dispatch(env[1], job_id, 1)
    mark_uncertain(env[1], job_id, token)
    expire(env[1], job_id, rid)
    args = resolution(job_id, settle=settle)
    for _ in range(2):
        with env[1].begin() as session:
            resolve_job(session, **args)
    assert balance(env).posted == (60 if settle else 100)
    assert balance(env).reserved == 0
    with env[1]() as session:
        assert len(list(session.scalars(select(AIJobResolution)))) == 1
        assert session.get(AIJobExecution, job_id).phase == 'resolved'
    with pytest.raises(IdempotencyConflict):
        with env[1].begin() as session:
            resolve_job(session, **{**args, 'reason': 'Different decision'})
    with pytest.raises(InvalidCreditOperation, match='fenced'):
        record_measurement(env[1], job_id, token, 40, {'duration_ms': 1000})
    for action in ('update', 'delete'):
        with pytest.raises(ValueError, match='immutable'):
            with env[1].begin() as session:
                audit = session.get(AIJobResolution, job_id)
                if action == 'delete':
                    session.delete(audit)
                else:
                    audit.reason = 'Mutated'
    for statement in (update(AIJobResolution).values(reason='Direct SQL mutation'), delete(AIJobResolution)):
        with pytest.raises(DBAPIError, match='immutable'):
            with env[1].begin() as session:
                session.execute(statement)


@pytest.mark.parametrize('mutation', [
    {'execution_stopped': False}, {'evidence_kind': 'guess'}, {'reason': ''},
    {'usage': None}, {'usage': {'duration_ms': 99}}, {'amount': 61}, {'amount': 20},
])
def test_unfounded_manual_settlement_is_rejected(env, mutation):
    job_id, rid = reserved(env)
    token = claim_dispatch(env[1], job_id, 1)
    mark_uncertain(env[1], job_id, token)
    expire(env[1], job_id, rid)
    with pytest.raises(InvalidCreditOperation):
        with env[1].begin() as session:
            resolve_job(session, **{**resolution(job_id, settle=True), **mutation})
    assert balance(env).reserved == 60 and balance(env).posted == 100


def test_legacy_expired_paid_hold_is_imported_as_uncertain_never_retried(env):
    job_id, rid = reserved(env, legacy=True)
    expire(env[1], job_id, rid)
    assert balance(env).reserved == 60
    assert reconcile_jobs(env[1])['uncertain'] == 1
    assert reconcile_jobs(env[1])['uncertain'] == 0
    assert balance(env).reserved == 60


def test_verified_overage_requires_explicit_audited_writeoff_never_extra_debit(env):
    job_id, rid = reserved(env)
    token = claim_dispatch(env[1], job_id, 1)
    mark_uncertain(env[1], job_id, token)
    expire(env[1], job_id, rid)
    with env[1].begin() as session:
        detail = session.get(TranscriptionJobDetail, job_id)
        detail.pricing_json = {'actual_credits': 80}  # Synthetic earlier under-reservation edge case.
    args = {**resolution(job_id, settle=True), 'amount': 60}
    with pytest.raises(InvalidCreditOperation):
        with env[1].begin() as session:
            resolve_job(session, **args)
    with env[1].begin() as session:
        audit = resolve_job(session, **args, cap_to_reservation=True)
        assert (audit.calculated_credits, audit.charged_credits, audit.waived_credits) == (80, 60, 20)
    assert balance(env).available == balance(env).posted == 40
    with env[1]() as session:
        assert session.get(AIJobExecution, job_id).measured_credits == 80


def test_concurrent_dispatch_claim_is_single_winner(env):
    job_id, rid = reserved(env)
    barrier = Barrier(2)
    def claim():
        barrier.wait(5)
        try:
            claim_dispatch(env[1], job_id, 1)
            return 'claimed'
        except InvalidCreditOperation:
            return 'fenced'
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: claim(), range(2)))
    assert sorted(results) == ['claimed', 'fenced']


def test_irrecoverable_outcome_requires_explicit_risk_acceptance_without_invented_usage(env):
    job_id, rid = reserved(env)
    token = claim_dispatch(env[1], job_id, 1)
    mark_uncertain(env[1], job_id, token)
    expire(env[1], job_id, rid)
    args = {**resolution(job_id), 'decision': 'waive_uncertain',
            'evidence_kind': 'operator_risk_acceptance',
            'usage_basis': 'Usage unrecoverable; operator accepts unknown expense'}
    with pytest.raises(InvalidCreditOperation, match='explicit acceptance'):
        with env[1].begin() as session:
            resolve_job(session, **args)
    for _ in range(2):
        with env[1].begin() as session:
            audit = resolve_job(session, **args, accept_unknown_cost=True)
            assert audit.charged_credits == 0
            assert audit.calculated_credits is None and audit.waived_credits is None and audit.usage_json is None
    assert balance(env).available == balance(env).posted == 100
    with pytest.raises(InvalidCreditOperation, match='fenced'):
        record_measurement(env[1], job_id, token, 40, {'duration_ms': 1000})


def test_standalone_reservation_keeps_legacy_expiry(env):
    with env[1].begin() as session:
        rid = create_reservation(session, user_id=env[2], amount=60, idempotency_key='standalone').id
    with env[1].begin() as session:
        session.get(CreditReservation, rid).expires_at = utcnow() - timedelta(seconds=1)
    assert balance(env).reserved == 0


def test_controlled_8a1_upgrade_preserves_earlier_data_and_fences_legacy_hold(tmp_path, monkeypatch):
    from alembic import command
    from sqlalchemy import inspect
    from backend.app.db import make_engine, make_session_factory
    from backend.app.migrations import migration_config
    monkeypatch.setenv('UNIVERSITY_COPILOT_ALLOW_DISPOSABLE_SQLITE_MIGRATION', '1')
    url = 'sqlite:///' + (tmp_path / 'earlier-revision.db').as_posix()
    cfg = migration_config(url)
    command.upgrade(cfg, '8a1_initial')
    engine = make_engine(url)
    assert len(inspect(engine).get_table_names()) == 9
    factory = make_session_factory(engine)
    with factory.begin() as session:
        uid = create_user(session, 'Preserved fixture').id
    with factory.begin() as session:
        post_ledger_entry(session, user_id=uid, amount=100, entry_type=PROMOTIONAL, idempotency_key='seed')
    # Build a genuinely older paid job without any recovery tables.
    with factory.begin() as session:
        reservation = create_reservation(session, user_id=uid, amount=60, idempotency_key='older')
        job = Job(user_id=uid, type='transcription', status='running')
        session.add(job)
        session.flush()
        reservation.related_job_id = job.id
        job_id = job.id
        reservation.expires_at = utcnow() - timedelta(days=1)
    command.upgrade(cfg, 'head')
    command.upgrade(cfg, 'head')
    assert len(inspect(engine).get_table_names()) == 11
    assert reconcile_jobs(factory)['uncertain'] == 1
    with factory() as session:
        assert credit_balance(session, uid).available == 40
        assert session.get(Job, job_id).status == 'needs_reconciliation'
    with pytest.raises(RuntimeError, match='nonempty execution history'):
        command.downgrade(cfg, '8a1_initial')
    engine.dispose()


def test_current_job_recovery_get_is_owner_scoped_and_sanitized(env):
    from fastapi.testclient import TestClient
    from backend.app.services import create_invite
    app, factory, uid, _ = env
    job_id, rid = reserved(env)
    claim_dispatch(factory, job_id, 1)
    expire(factory, job_id, rid)
    reconcile_jobs(factory)
    with factory.begin() as session:
        _, owner_code = create_invite(session, uid)
        other_uid = create_user(session, 'Other fixture').id
        _, other_code = create_invite(session, other_uid)
    client = TestClient(app)
    token = client.post('/activate-device', json={'invite_code': owner_code}).json()['device_token']
    other = client.post('/activate-device', json={'invite_code': other_code}).json()['device_token']
    result = client.get('/jobs/' + job_id, headers={'Authorization': 'Bearer ' + token})
    assert result.json()['recovery'] == {'phase': 'needs_reconciliation', 'requires_admin_review': True, 'measured_credits': None}
    assert 'claim_token' not in result.text and 'usage_basis' not in result.text
    assert client.get('/jobs/' + job_id, headers={'Authorization': 'Bearer ' + other}).status_code == 404


def test_inspection_and_admin_output_do_not_disclose_evidence_or_content(env, capsys, monkeypatch):
    from backend import admin
    job_id, rid = reserved(env)
    claim_dispatch(env[1], job_id, 1)
    expire(env[1], job_id, rid)
    reconcile_jobs(env[1])
    with env[1]() as session:
        assert set(inspect_recovery(session)[0]) == {'job_id', 'phase', 'held_credits', 'measured_credits', 'lease_expires_at'}
    monkeypatch.setattr(BackendSettings, 'from_env', classmethod(lambda cls: env[3]))
    args = resolution(job_id)
    args['reason'] = 'PRIVATE_EVIDENCE_SENTINEL'
    with env[1].begin() as session:
        resolve_job(session, **args)
    admin.main(['inspect-ai-resolutions'])
    output = capsys.readouterr().out
    assert 'PRIVATE_EVIDENCE_SENTINEL' not in output and 'provider_nonbillable_confirmation' not in output
    assert json.loads(output)[0]['job_id'] == job_id


def test_missing_optional_postgres_optin_fails_loudly_in_explicit_runner(tmp_path):
    import os, subprocess, sys
    environment = {k: v for k, v in os.environ.items() if not k.startswith('UNIVERSITY_COPILOT_POSTGRES')}
    environment.pop('UNIVERSITY_COPILOT_RUN_POSTGRES_ACCEPTANCE', None)
    result = subprocess.run([sys.executable, '-B', 'backend_phase8a2_postgres_check.py'],
                            env=environment, capture_output=True, text=True, timeout=15)
    assert result.returncode != 0 and 'UNEXECUTED' in result.stdout + result.stderr


@pytest.mark.parametrize('crash_at', ['reserved', 'running', 'measured'])
def test_hard_process_death_and_new_process_restart_do_not_reexecute(env, tmp_path, crash_at):
    import os, subprocess, sys
    counter = tmp_path / 'provider-call-count.txt'
    audio = tmp_path / 'ephemeral'
    audio.mkdir()
    script = r'''
from pathlib import Path
from io import BytesIO
import sys, os, wave, tempfile
from fastapi import UploadFile
from backend.app.config import BackendSettings
from backend.app.main import create_app
from backend.app.transcription_provider import ProviderTranscript
from backend.app import transcriptions
url, uid, crash, counter, folder = sys.argv[1:]
tempfile.tempdir = folder
app = create_app(BackendSettings(database_url=url, openai_api_key='synthetic-only', transcription_credits_per_minute=10))
class Fake:
    def transcribe(self, *args, **kwargs):
        Path(counter).write_text('1')
        if crash == 'running': os._exit(78)
        return ProviderTranscript('synthetic result', 'fixture', {'total_tokens': 1})
app.state.transcription_provider = Fake()
if crash == 'reserved':
    transcriptions.claim_dispatch = lambda *args: os._exit(78)
if crash == 'measured':
    original = transcriptions.record_measurement
    def measured(*args):
        original(*args)
        os._exit(78)
    transcriptions.record_measurement = measured
content = BytesIO()
with wave.open(content, 'wb') as output:
    output.setnchannels(1); output.setsampwidth(2); output.setframerate(8000)
    output.writeframes(b'\0\0' * 8000)
transcriptions.execute_transcription(app=app, user_id=uid,
    upload=UploadFile(filename='fixture.wav', file=BytesIO(content.getvalue())),
    idempotency_key='crash-fixture', language=None, prompt=None)
'''
    environment = {k: v for k, v in os.environ.items() if not k.startswith(('OPENAI_', 'UNIVERSITY_COPILOT_'))}
    result = subprocess.run([sys.executable, '-B', '-c', script, env[3].database_url,
        env[2], crash_at, str(counter), str(audio)], env=environment, capture_output=True, text=True, timeout=25)
    assert result.returncode == 78, result.stderr
    with env[1]() as session:
        execution = session.scalar(select(AIJobExecution))
        job_id, rid = execution.job_id, execution.reservation_id
        assert execution.phase == crash_at
    expire(env[1], job_id, rid)
    # New factory/new connections are the startup boundary; no provider is attached.
    restarted = create_app(env[3])
    restarted.state.engine.dispose()
    assert counter.exists() is (crash_at != 'reserved')
    if counter.exists():
        assert counter.read_text() == '1'
    assert balance(env).available == {'reserved': 100, 'running': 98, 'measured': 99}[crash_at]
    for path in audio.iterdir():
        path.unlink()  # Disposable synthetic orphan illustrates SIGKILL cleanup limitation.
