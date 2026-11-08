"""Offline Phase 5B execution, privacy, finance, restart, and provider contracts."""
import base64
from dataclasses import replace
from datetime import timedelta
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from backend.app.ai_jobs import ProviderNotStarted, ProviderOutcomeUnknown, ProviderRejected
from backend.app.config import BackendSettings
from backend.app.credits import PROMOTIONAL, credit_balance, post_ledger_entry
from backend.app.main import create_app
from backend.app.models import CreditReservation, Job, ReasoningJobDetail, utcnow
from backend.app.reasoning_config import ReasoningSettings, ModelPrice
from backend.app.reasoning_pricing import ReasoningUsage, charge_for_usage, reservation_amount
from backend.app.reasoning_provider import OpenAIReasoningProvider, ProviderReasoningResult
from backend.app.services import create_invite, create_user


SECRET = 'PRIVATE_INPUT_SENTINEL'
RATES = {'input_credits_per_million': 100, 'cached_input_credits_per_million': 10,
         'output_credits_per_million': 200}
USAGE = {'input_tokens': 100, 'cached_input_tokens': 20, 'output_tokens': 30,
         'reasoning_tokens': 10, 'total_tokens': 130}
ALIGNMENT = {'assignments': [{'segment_id': 'seg_1', 'slide_number': 1,
                              'status': 'aligned', 'rationale': 'Matched supplied evidence.'}]}


def request_body(key='request-1', visual=False):
    segment = {'segment_id': 'seg_1', 'start_s': 0.0, 'end_s': 10.0, 'text': SECRET}
    if visual:
        data = BytesIO()
        Image.new('RGB', (8, 8), color='white').save(data, format='PNG')
        return {'task_type': 'visual_alignment_fallback', 'idempotency_key': key,
                'structured_input': {'candidate_slide': {'slide_number': 1, 'extracted_text': 'Topic'},
                    'unresolved_transcript': [segment], 'previous_alignment': None,
                    'next_alignment': None, 'question': 'Does this transcript belong to this slide?'},
                'images': [{'media_type': 'image/png', 'data_base64': base64.b64encode(data.getvalue()).decode()}]}
    return {'task_type': 'lecture_alignment', 'idempotency_key': key,
            'structured_input': {'slides': [{'slide_number': 1, 'text': 'Topic', 'status': 'ok'}],
                                 'transcript': [segment]}}


class FakeProvider:
    def __init__(self, error=None, result=None, usage=USAGE, before=None, status='completed'):
        self.error, self.result, self.usage, self.before, self.status = error, result, usage, before, status
        self.calls = []

    def execute(self, **kwargs):
        self.calls.append(kwargs)
        if self.before:
            self.before()
        if self.error:
            raise self.error
        result = self.result
        if result is None:
            result = ({'slide_number': 1, 'segment_ids': ['seg_1'], 'decision': 'belongs',
                       'reason': 'Bounded visual match', 'visual_evidence': ['visible topic']}
                      if kwargs['spec'].visual else ALIGNMENT)
        return ProviderReasoningResult(json.dumps(result), self.usage, 'req_fixture', self.status)


@pytest.fixture
def env():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    config = ReasoningSettings(prices={'gpt-5.6-sol': RATES}, pricing_version='fixture-v1',
                                max_input_tokens=16000, max_output_tokens=256)
    app = create_app(BackendSettings(database_url='sqlite://', openai_api_key='synthetic-key',
                                     reasoning=config), engine=engine)
    sessions = app.state.session_factory
    with sessions.begin() as session:
        user = create_user(session, 'Reasoning fixture')
        user_id = user.id
        _, invite = create_invite(session, user_id)
    with sessions.begin() as session:
        post_ledger_entry(session, user_id=user_id, amount=100, entry_type=PROMOTIONAL,
                          idempotency_key='fixture-funding')
    with TestClient(app) as client:
        token = client.post('/activate-device', json={'invite_code': invite}).json()['device_token']
        app.state.reasoning_provider = FakeProvider()
        yield app, sessions, client, token, user_id
    engine.dispose()


def submit(env, body=None, visual=False, token=None):
    _, _, client, stored, _ = env
    return client.post('/reasoning/visual' if visual else '/reasoning/text',
                       headers={'Authorization': 'Bearer ' + (token or stored)},
                       json=body or request_body(visual=visual))


@pytest.mark.parametrize('visual', [False, True])
def test_success_reservation_usage_settlement_and_no_input_persistence(env, visual, caplog):
    app, sessions, client, token, user = env
    caplog.set_level('INFO', logger='university_copilot.reasoning')
    def before():
        with sessions() as s:
            d = s.scalar(select(ReasoningJobDetail))
            r = s.get(CreditReservation, d.reservation_id)
            assert r.status == 'active' and credit_balance(s, user).reserved == r.amount_reserved
            assert s.get(Job, d.job_id).status == 'running'
    app.state.reasoning_provider = FakeProvider(before=before)
    response = submit(env, visual=visual)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body['status'] == 'completed'
    assert body['type'] == ('structured_visual_reasoning' if visual else 'structured_text_reasoning')
    assert body['reasoning']['usage']['reasoning_tokens'] == 10
    assert body['reasoning']['retry_count'] == 0
    assert body['reasoning']['provider_request_id'] == 'req_fixture'
    assert body['reasoning']['pricing']['settled_credits'] == 1
    assert SECRET not in response.text and SECRET not in caplog.text and 'synthetic-key' not in response.text
    assert body['reasoning']['image_count'] == int(visual)
    with sessions() as s:
        d = s.get(ReasoningJobDetail, body['id'])
        assert SECRET not in json.dumps({c.name: getattr(d, c.name) for c in d.__table__.columns}, default=str)
        r = s.get(CreditReservation, d.reservation_id)
        assert r.status == 'settled' and r.amount_settled == 1
        assert credit_balance(s, user).posted == 99 and credit_balance(s, user).reserved == 0
    got = client.get('/jobs/' + body['id'], headers={'Authorization': 'Bearer ' + token}).json()
    assert got['reasoning']['usage'] == body['reasoning']['usage']


@pytest.mark.parametrize('visual', [False, True])
def test_missing_config_disables_capability_without_execution(env, visual):
    app, _, client, _, _ = env
    app.state.settings = replace(app.state.settings, reasoning=ReasoningSettings())
    caps = client.get('/health').json()['capabilities']
    assert caps['structured_text_reasoning'] is False
    assert caps['structured_visual_reasoning'] is False
    assert submit(env, visual=visual).status_code == 503
    assert not app.state.reasoning_provider.calls


def test_configuration_repr_does_not_expose_backend_key():
    assert 'PRIVATE_BACKEND_KEY' not in repr(BackendSettings(openai_api_key='PRIVATE_BACKEND_KEY'))


@pytest.mark.parametrize('error', [None, ProviderRejected('nonbillable'), ProviderOutcomeUnknown('unknown')])
def test_visual_bytes_never_touch_temporary_storage_and_are_dropped(env, error):
    app, _, _, _, _ = env
    provider = FakeProvider(error=error)
    app.state.reasoning_provider = provider
    with patch('tempfile.NamedTemporaryFile', side_effect=AssertionError('No visual temporary file')), \
         patch('tempfile.TemporaryDirectory', side_effect=AssertionError('No visual temporary directory')):
        response = submit(env, visual=True)
    assert response.status_code == 201
    assert provider.calls[0]['images'] == []


def test_auth_ownership_including_cross_user_admin(env):
    app, sessions, client, _, _ = env
    assert submit(env, token='not-a-device').status_code == 401
    job = submit(env).json()['id']
    with sessions.begin() as s:
        user = create_user(s, 'Other', role='admin')
        _, code = create_invite(s, user.id)
    token = client.post('/activate-device', json={'invite_code': code}).json()['device_token']
    assert client.get('/jobs/' + job, headers={'Authorization': 'Bearer ' + token}).status_code == 404
    assert client.get('/jobs', headers={'Authorization': 'Bearer ' + token}).json() == []


def test_insufficient_credits_and_unallowlisted_model_prevent_execution(env):
    app, sessions, _, _, user = env
    body = request_body()
    body['expected_model'] = 'unrestricted-provider-model'
    assert submit(env, body).status_code == 422
    config = replace(app.state.settings.reasoning, max_input_tokens=2_000_000)
    app.state.settings = replace(app.state.settings, reasoning=config)
    assert submit(env).status_code == 402
    assert not app.state.reasoning_provider.calls
    with sessions() as s:
        assert credit_balance(s, user).posted == 100
        assert s.scalar(select(ReasoningJobDetail)) is None


@pytest.mark.parametrize('error, category, released', [
    (ProviderRejected('PRIVATE_PROVIDER_ERROR'), 'provider_rejected', True),
    (ProviderNotStarted('PRIVATE_PROVIDER_ERROR'), 'validation_before_provider', True),
    (ProviderOutcomeUnknown('PRIVATE_PROVIDER_ERROR'), 'provider_outcome_unknown', False),
    (RuntimeError('PRIVATE_PROVIDER_ERROR'), 'provider_outcome_unknown', False),
])
def test_failures_are_sanitized_and_never_blindly_retried(env, error, category, released, caplog):
    app, sessions, _, _, user = env
    caplog.set_level('INFO', logger='university_copilot.reasoning')
    app.state.reasoning_provider = FakeProvider(error=error)
    response = submit(env)
    assert response.status_code == 201
    body = response.json()
    assert body['status'] == ('failed' if released else 'needs_reconciliation')
    assert body['reasoning']['failure_category'] == category
    assert 'PRIVATE_PROVIDER_ERROR' not in response.text + caplog.text
    replay = submit(env).json()
    assert replay['id'] == body['id'] and len(app.state.reasoning_provider.calls) == 1
    with sessions() as s:
        r = s.get(CreditReservation, body['reasoning']['reservation_id'])
        assert r.status == ('released' if released else 'active')
        assert credit_balance(s, user).posted == 100
        assert r.expires_at is not None


@pytest.mark.parametrize('result,status', [({'assignments': 'invalid'}, 'completed'),
                                         (ALIGNMENT, 'incomplete'),
                                         ({'assignments': []}, 'completed')])
def test_billable_malformed_or_incomplete_output_settles_known_usage(env, result, status):
    app, sessions, _, _, user = env
    app.state.reasoning_provider = FakeProvider(result=result, status=status)
    body = submit(env).json()
    assert body['status'] == 'failed'
    assert body['reasoning']['failure_category'] == 'invalid_structured_output'
    assert body['reasoning']['pricing']['settled_credits'] == 1
    assert body['result'] is None
    with sessions() as s:
        assert credit_balance(s, user).posted == 99


@pytest.mark.parametrize('usage,category', [(None, 'usage_unavailable'),
    ({**USAGE, 'total_tokens': 1}, 'usage_unavailable'),
    ({**USAGE, 'input_tokens': 99999, 'total_tokens': 100029}, 'usage_exceeds_reservation')])
def test_missing_or_unbounded_usage_keeps_reservation_for_reconciliation(env, usage, category):
    app, sessions, _, _, user = env
    app.state.reasoning_provider = FakeProvider(usage=usage)
    body = submit(env).json()
    assert body['reasoning']['failure_category'] == category
    assert body['reasoning']['pricing']['settled_credits'] is None
    with sessions() as s:
        assert credit_balance(s, user).posted == 100
        assert s.get(CreditReservation, body['reasoning']['reservation_id']).status == 'active'


def test_replay_conflict_effective_model_and_image_content_fingerprints(env):
    app, _, _, _, _ = env
    first = submit(env, visual=True).json()
    assert submit(env, visual=True).json()['id'] == first['id']
    body = request_body(visual=True)
    data = BytesIO()
    Image.new('RGB', (8, 8), color='black').save(data, format='PNG')
    body['images'][0]['data_base64'] = base64.b64encode(data.getvalue()).decode()
    assert submit(env, body, visual=True).status_code == 409
    body = request_body(visual=True)
    body['effort'] = 'high'
    assert submit(env, body, visual=True).status_code == 409
    assert len(app.state.reasoning_provider.calls) == 1


def test_expired_result_is_purged_without_allowing_paid_replay(env):
    app, sessions, client, token, _ = env
    body = submit(env).json()
    with sessions.begin() as s:
        s.get(ReasoningJobDetail, body['id']).result_expires_at = utcnow() - timedelta(seconds=1)
    got = client.get('/jobs/' + body['id'], headers={'Authorization': 'Bearer ' + token}).json()
    assert got['result'] is None and got['status'] == 'completed'
    assert submit(env).json()['result'] is None
    assert len(app.state.reasoning_provider.calls) == 1


@pytest.mark.parametrize('mutation, status', [
    ('wrong_task', 422), ('extra_secret', 422), ('schema', 422), ('sensitive', 422),
    ('bad_image', 422), ('image_mime', 422), ('too_many', 413), ('large_image', 413),
    ('no_image', 422), ('text_image', 422), ('extra_payload', 422),
])
def test_input_contract_and_image_limits_never_echo_private_input(env, mutation, status, tmp_path):
    app, _, _, _, _ = env
    visual = mutation not in {'wrong_task', 'extra_secret', 'schema', 'sensitive', 'extra_payload', 'text_image'}
    body = request_body(visual=visual)
    if mutation == 'wrong_task': body['task_type'] = 'arbitrary_model_execution'
    elif mutation == 'extra_secret': body['api_key'] = SECRET
    elif mutation == 'schema': body['schema_version'] = 'unknown'
    elif mutation == 'sensitive': body['structured_input']['password'] = SECRET
    elif mutation == 'extra_payload': body['structured_input']['extra'] = SECRET
    elif mutation == 'bad_image': body['images'][0]['data_base64'] = SECRET
    elif mutation == 'image_mime': body['images'][0]['media_type'] = 'image/jpeg'
    elif mutation == 'too_many': body['images'] *= 3
    elif mutation == 'large_image':
        app.state.settings = replace(app.state.settings, reasoning=replace(app.state.settings.reasoning, max_image_bytes=4))
    elif mutation == 'no_image': body['images'] = []
    elif mutation == 'text_image': body['images'] = request_body(visual=True)['images']
    response = submit(env, body, visual=visual)
    assert response.status_code == status, response.text
    assert SECRET not in response.text
    assert app.state.reasoning_provider.calls == []
    assert not list(tmp_path.iterdir())  # Visual data never creates temporary files.


def test_raw_body_text_and_token_limits(env):
    app, _, _, _, _ = env
    for field, limit in [('max_request_bytes', 32), ('max_input_bytes', 10), ('max_input_tokens', 30)]:
        original = app.state.settings
        app.state.settings = replace(original, reasoning=replace(original.reasoning, **{field: limit}))
        assert submit(env).status_code == 413
        app.state.settings = original
    assert not app.state.reasoning_provider.calls


def test_stage_model_mapping_is_server_owned_and_readiness_is_independent(env):
    app, _, client, _, _ = env
    original = app.state.settings
    config = replace(original.reasoning, stage_models={'lecture_notes': 'explicit-other-model'})
    app.state.settings = replace(original, reasoning=config)
    caps = client.get('/health').json()['capabilities']
    assert caps['structured_text_reasoning'] is False
    assert caps['structured_visual_reasoning'] is True
    config = replace(config, stage_models={'lecture_alignment': 'explicit-other-model'},
                     prices={**config.prices, 'explicit-other-model': RATES})
    app.state.settings = replace(original, reasoning=config)
    assert submit(env).json()['reasoning']['model'] == 'explicit-other-model'
    assert app.state.reasoning_provider.calls[0]['model'] == 'explicit-other-model'


def test_invalid_price_configuration_disables_reasoning(env):
    app, _, client, _, _ = env
    for bad in [{}, {**RATES, 'cached_input_credits_per_million': 101},
                {**RATES, 'output_credits_per_million': 0}]:
        app.state.settings = replace(app.state.settings,
            reasoning=replace(app.state.settings.reasoning, prices={'gpt-5.6-sol': bad}))
        assert client.get('/health').json()['capabilities']['structured_text_reasoning'] is False
        assert submit(env).status_code == 503
    assert not app.state.reasoning_provider.calls


@pytest.mark.parametrize('repair', [False, True])
def test_notes_and_citation_repair_use_the_existing_task_contracts(env, repair):
    app, _, _, _, _ = env
    result = {'slides': [{'slide_number': 1, 'status': 'notes_added', 'bullets': [
        {'text': 'An evidence-supported addition.', 'exam_critical': False,
         'evidence': [{'segment_id': 'seg_1', 'start_s': 0.0, 'end_s': 10.0}]}]}]}
    if repair:
        task = 'lecture_notes_evidence_repair'
        payload = {'original_notes': result, 'validation_error': 'Repair supplied citations',
                   'affected_slides': [1], 'allowed_evidence_ids': {'1': ['seg_1']}}
    else:
        task = 'lecture_notes'
        payload = {'slides': [{'slide_number': 1, 'text': 'Topic', 'extraction_status': 'ok',
            'alignment_statuses': ['aligned'], 'allowed_evidence_ids': ['seg_1'],
            'aligned_transcript': request_body()['structured_input']['transcript']}]}
    app.state.reasoning_provider = FakeProvider(result=result)
    response = submit(env, {'task_type': task, 'idempotency_key': task, 'structured_input': payload})
    assert response.status_code == 201, response.text
    assert response.json()['status'] == 'completed'
    assert response.json()['result'] == result
    assert app.state.reasoning_provider.calls[0]['spec'].task_type == task


def test_notes_evidence_timestamp_mismatch_is_a_billable_validation_failure(env):
    app, _, _, _, _ = env
    app.state.reasoning_provider = FakeProvider(result={'slides': [{'slide_number': 1, 'status': 'notes_added',
        'bullets': [{'text': 'Addition', 'exam_critical': False,
                    'evidence': [{'segment_id': 'seg_1', 'start_s': 0.5, 'end_s': 10.0}]}]}]})
    payload = {'slides': [{'slide_number': 1, 'text': 'Topic', 'extraction_status': 'ok',
        'alignment_statuses': ['aligned'], 'allowed_evidence_ids': ['seg_1'],
        'aligned_transcript': request_body()['structured_input']['transcript']}]}
    body = submit(env, {'task_type': 'lecture_notes', 'idempotency_key': 'notes-time-mismatch',
                        'structured_input': payload}).json()
    assert body['status'] == 'failed'
    assert body['reasoning']['failure_category'] == 'invalid_structured_output'
    assert body['reasoning']['pricing']['settled_credits'] == 1


def test_deterministic_pricing_counts_cached_input_but_not_reasoning_twice():
    price = ModelPrice.model_validate(RATES)
    usage = ReasoningUsage(input_tokens=1_000_000, cached_input_tokens=500_000,
                           output_tokens=100_000, reasoning_tokens=70_000, total_tokens=1_100_000)
    assert charge_for_usage(usage, price) == 75
    assert charge_for_usage(ReasoningUsage(input_tokens=0, cached_input_tokens=0,
        output_tokens=0, reasoning_tokens=0, total_tokens=0), price) == 0
    assert reservation_amount(ReasoningSettings(max_input_tokens=1_000_000, max_output_tokens=100_000), price) == 120


def test_provider_uses_server_schema_limits_no_storage_and_no_retry():
    from ai_contracts.reasoning import task_spec
    client = Mock()
    client.responses.create.return_value = SimpleNamespace(output_text=json.dumps(ALIGNMENT),
        usage=SimpleNamespace(model_dump=lambda **k: {'input_tokens': 100, 'output_tokens': 30,
            'total_tokens': 130, 'input_tokens_details': {'cached_tokens': 20},
            'output_tokens_details': {'reasoning_tokens': 10}}), _request_id='req_fixture', status='completed')
    with patch('openai.OpenAI', return_value=client) as factory:
        provider = OpenAIReasoningProvider(api_key='synthetic', timeout=10)
        result = provider.execute(spec=task_spec('lecture_alignment'), payload=request_body()['structured_input'],
                                   images=[], model='server-model', effort='medium', max_output_tokens=256)
    factory.assert_called_once_with(api_key='synthetic', timeout=10, max_retries=0)
    sent = client.responses.create.call_args.kwargs
    assert sent['store'] is False and sent['max_output_tokens'] == 256
    assert sent['model'] == 'server-model' and sent['text']['format']['strict'] is True
    assert result.usage['cached_input_tokens'] == 20 and result.usage['reasoning_tokens'] == 10


@pytest.mark.parametrize('status,kind', [(400, ProviderRejected), (429, ProviderRejected),
                                      (408, ProviderOutcomeUnknown), (500, ProviderOutcomeUnknown)])
def test_provider_error_classification_is_sanitized(status, kind):
    from ai_contracts.reasoning import task_spec
    client = Mock()
    error = RuntimeError(SECRET)
    error.status_code = status
    client.responses.create.side_effect = error
    with patch('openai.OpenAI', return_value=client):
        provider = OpenAIReasoningProvider(api_key='synthetic', timeout=10)
        with pytest.raises(kind) as caught:
            provider.execute(spec=task_spec('lecture_alignment'), payload={}, images=[],
                             model='server-model', effort='medium', max_output_tokens=256)
    assert SECRET not in str(caught.value)
    assert client.responses.create.call_count == 1


def file_environment(tmp_path):
    settings = BackendSettings(database_url='sqlite:///' + (tmp_path / 'pilot.db').as_posix(),
        openai_api_key='synthetic', reasoning=ReasoningSettings(prices={'gpt-5.6-sol': RATES},
            pricing_version='fixture-v1', max_input_tokens=16000, max_output_tokens=256))
    app = create_app(settings)
    sessions = app.state.session_factory
    with sessions.begin() as s:
        user = create_user(s, 'Persistent reasoning fixture')
        user_id = user.id
        _, invite = create_invite(s, user_id)
    with sessions.begin() as s:
        post_ledger_entry(s, user_id=user_id, amount=100, entry_type=PROMOTIONAL,
                          idempotency_key='persistent-funding')
    client = TestClient(app)
    token = client.post('/activate-device', json={'invite_code': invite}).json()['device_token']
    app.state.reasoning_provider = FakeProvider()
    return app, sessions, client, token, user_id


@pytest.mark.parametrize('ambiguous', [False, True])
def test_restart_preserves_jobs_results_and_active_reservations_without_provider_retry(tmp_path, ambiguous):
    env = file_environment(tmp_path)
    app, sessions, client, token, user = env
    if ambiguous:
        app.state.reasoning_provider = FakeProvider(error=ProviderOutcomeUnknown('unknown'))
    first = submit(env).json()
    settings = app.state.settings
    client.close()
    app.state.engine.dispose()
    restarted = create_app(settings)
    restarted.state.reasoning_provider = FakeProvider(error=AssertionError('Must not call after restart'))
    try:
        with TestClient(restarted) as new_client:
            replay = submit((restarted, restarted.state.session_factory, new_client, token, user)).json()
            assert replay['id'] == first['id'] and replay['status'] == first['status']
            assert replay['result'] == first['result']
        assert not restarted.state.reasoning_provider.calls
        with restarted.state.session_factory() as s:
            r = s.get(CreditReservation, first['reasoning']['reservation_id'])
            assert r.status == ('active' if ambiguous else 'settled')
            assert credit_balance(s, user).posted == (100 if ambiguous else 99)
    finally:
        restarted.state.engine.dispose()


def test_concurrent_duplicate_while_provider_running_cannot_execute_or_charge_twice(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    env = file_environment(tmp_path)
    app, sessions, client, _, user = env
    entered, release = Event(), Event()
    def wait():
        entered.set()
        assert release.wait(10)
    provider = FakeProvider(before=wait)
    app.state.reasoning_provider = provider
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(submit, env)
            try:
                assert entered.wait(10)
                running = submit(env).json()
                assert running['status'] == 'running'
                assert len(provider.calls) == 1
            finally:
                release.set()
            completed = future.result(timeout=10).json()
        assert completed['id'] == running['id'] and completed['status'] == 'completed'
        with sessions() as s:
            assert credit_balance(s, user).posted == 99
    finally:
        client.close()
        app.state.engine.dispose()


def test_shared_backend_contracts_do_not_import_desktop_or_university_modules(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys
    code = '''
import sys
from backend.app.main import create_app
from ai_contracts.reasoning import task_spec
task_spec('lecture_notes')
assert not any(n.split('.')[0] in {'companion', 'planner', 'neptun_session', 'moodle_acquisition', 'PySide6'} for n in sys.modules)
print('Neutral backend import passed')
'''
    environment = {k: v for k, v in os.environ.items() if not k.startswith(('OPENAI_', 'UNIVERSITY_COPILOT_'))}
    environment['PYTHONPATH'] = str(Path(__file__).resolve().parents[1])
    result = subprocess.run([sys.executable, '-B', '-c', code], env=environment,
                            cwd=tmp_path, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_additive_local_schema_upgrade_preserves_phase3_4_5a_records(tmp_path):
    from sqlalchemy import inspect
    from backend.app.db import Base, make_engine, make_session_factory
    from backend.app.models import TranscriptionJobDetail
    from backend.app.credits import create_reservation, settle_reservation
    url = 'sqlite:///' + (tmp_path / 'legacy.db').as_posix()
    engine = make_engine(url)
    Base.metadata.create_all(engine, tables=[t for t in Base.metadata.sorted_tables
                                             if t.name != 'reasoning_job_details'])
    assert 'reasoning_job_details' not in inspect(engine).get_table_names()
    sessions = make_session_factory(engine)
    with sessions.begin() as s:
        user = create_user(s, 'Legacy user')
        user_id = user.id
        _, code = create_invite(s, user_id)
    with sessions.begin() as s:
        post_ledger_entry(s, user_id=user_id, amount=100, entry_type=PROMOTIONAL,
                          idempotency_key='legacy-funding')
    with sessions.begin() as s:
        reservation = create_reservation(s, user_id=user_id, amount=2, idempotency_key='legacy-reserve')
        job = Job(user_id=user_id, type='transcription', status='completed', result_json={'text': 'legacy transcript'})
        s.add(job)
        s.flush()
        reservation.related_job_id = job.id
        job_id, reservation_id = job.id, reservation.id
        s.add(TranscriptionJobDetail(job_id=job_id, user_id=user_id, idempotency_key='legacy-transcription',
            request_fingerprint='0' * 64, input_sha256='1' * 64, input_size=100, duration_ms=1000,
            provider='openai', model='gpt-transcribe', prompt_sha256='2' * 64,
            reservation_id=reservation_id, usage_json={'seconds': 1}, pricing_json={'actual_credits': 1}))
    with sessions.begin() as s:
        # Seed historical pre-recovery state, not a current generic paid-job release path.
        settle_reservation(s, reservation_id=reservation_id, actual_amount=1,
                           idempotency_key='legacy-settle', recovery_authorized=True)
    engine.dispose()
    app = create_app(BackendSettings(database_url=url))
    try:
        assert 'reasoning_job_details' in inspect(app.state.engine).get_table_names()
        with app.state.session_factory() as s:
            assert s.get(Job, job_id).result_json == {'text': 'legacy transcript'}
            assert s.get(TranscriptionJobDetail, job_id).usage_json == {'seconds': 1}
            assert credit_balance(s, user_id).posted == credit_balance(s, user_id).available == 99
        with TestClient(app) as client:
            assert client.post('/activate-device', json={'invite_code': code}).status_code == 201
    finally:
        app.state.engine.dispose()
