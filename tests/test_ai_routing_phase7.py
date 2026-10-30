"""Offline authoritative execution and consent tests. All transports are fake."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from ai_contracts.execution import FailureKind
from companion.ai.settings import AISettings, AISettingsStore
from companion.ai.execution import ExecutionSession, RoutedReasoning, RoutedTranscriber, AIExecutionError
from companion.ai.providers import (ProviderRegistry, ProviderId, ProviderAvailability,
    chatgpt_plan_descriptor, copilot_api_descriptor)
from companion.ai.capabilities import FeatureStage, FeatureCapability, ProviderCapability
from lecture_note_pipeline.providers import ChatGPTExecutionError
from lecture_note_pipeline.errors import StructuredOutputError


TEXT = FeatureStage.LECTURE_TEXT_REASONING
VISUAL = FeatureStage.LECTURE_VISUAL_REASONING
AUDIO = FeatureStage.LECTURE_TRANSCRIPTION
PLAN = FeatureStage.PLAN_REASONING


def registry(chat=True, api=True, state=None):
    return ProviderRegistry((chatgpt_plan_descriptor(chat, availability=state), copilot_api_descriptor(api)))


def session(*, chat=True, api=True, failure=None, fallback=False, mode='hybrid', credits=100):
    primary = Mock()
    primary.request.return_value = primary.request_visual.return_value = ('chatgpt', {'provider': 'chatgpt_plan'})
    if failure:
        primary.request.side_effect = primary.request_visual.side_effect = failure
    backend = Mock()
    backend.request.return_value = backend.request_visual.return_value = ('backend', {'provider': 'copilot_backend'})
    client = Mock()
    client.credit_balance.return_value = {'available': credits}
    transcriber = Mock()
    transcriber.transcribe.return_value = ('transcript', {})
    value = ExecutionSession(registry=registry(chat, api), settings=AISettings(mode, fallback),
        client=client, chatgpt=primary, backend_reasoning=backend, backend_transcriber=transcriber)
    return value


@pytest.mark.parametrize('stage', [TEXT, VISUAL])
def test_chatgpt_first_and_api_only(stage):
    value = session()
    assert value.select(stage).selected_provider == ProviderId.CHATGPT_PLAN
    value.backend.credit_balance.assert_not_called()
    value = session(mode='api_only')
    assert value.select(stage).selected_provider == ProviderId.COPILOT_API
    value = session(chat=False, mode='api_only')
    assert value.select(stage).selected_provider == ProviderId.COPILOT_API


def test_transcription_is_backend_and_missing_providers_stop():
    value = session()
    assert value.select(AUDIO).selected_provider == ProviderId.COPILOT_API
    RoutedTranscriber(value).transcribe('audio', 'model', None, None)
    value._transcriber.transcribe.assert_called_once()
    value._chatgpt.request.assert_not_called()
    with pytest.raises(AIExecutionError, match='AI connection required'):
        session(chat=False, api=False).select(TEXT)


@pytest.mark.parametrize('consent', [False, True])
def test_disconnected_hybrid_never_silently_becomes_api_only(consent):
    value = session(chat=False, fallback=consent)
    with pytest.raises(AIExecutionError, match='explicitly select Copilot API only'):
        RoutedReasoning(value).request()
    value._reasoning.request.assert_not_called()
    value.backend.credit_balance.assert_not_called()


def test_plan_chatgpt_model_is_independent_of_legacy_api_settings(tmp_path, monkeypatch):
    from planner import runtime
    from lecture_note_pipeline.config import ReasoningConfig
    from tests.test_chatgpt_provider_phase6 import provider
    old = tmp_path / 'research'
    old.mkdir()
    legacy = old / 'settings.yaml'
    legacy.write_text('model: gpt-5.5\n', encoding='utf-8')
    settings = tmp_path / 'planner_settings.json'
    settings.write_text(json.dumps({'research_directory': str(old)}), encoding='utf-8')
    monkeypatch.setattr(runtime, 'SETTINGS_PATH', settings)
    model = runtime.configured_plan_model()
    assert model == ReasoningConfig().model
    p = provider()
    p._models = [ReasoningConfig().model]
    assert p.resolve_model(model) == model
    assert legacy.read_text(encoding='utf-8') == 'model: gpt-5.5\n'
    settings.write_text(json.dumps({'chatgpt_model': 'explicit-chatgpt-model'}), encoding='utf-8')
    assert runtime.configured_plan_model() == 'explicit-chatgpt-model'
    settings.unlink()
    assert runtime.configured_plan_model() == ReasoningConfig().model


@pytest.mark.parametrize('model', ['', None, 42, []])
def test_invalid_plan_model_is_safe(tmp_path, monkeypatch, model):
    from planner import runtime
    settings = tmp_path / 'planner_settings.json'
    settings.write_text(json.dumps({'chatgpt_model': model}), encoding='utf-8')
    monkeypatch.setattr(runtime, 'SETTINGS_PATH', settings)
    with pytest.raises(ValueError, match='Plan ChatGPT model setting is invalid'):
        runtime.configured_plan_model()


@pytest.mark.parametrize('kind', [FailureKind.UNSUPPORTED_EXECUTION, FailureKind.AUTHENTICATION_REQUIRED,
                                 FailureKind.MALFORMED_OUTPUT, FailureKind.UNKNOWN])
def test_nonfallback_error_exposes_safe_category_not_upstream_content(kind):
    value = session(failure=ChatGPTExecutionError(kind, 'private upstream token and response'), fallback=False)
    with pytest.raises(AIExecutionError) as error:
        RoutedReasoning(value).request()
    assert kind.value in str(error.value)
    assert 'private upstream' not in str(error.value)
    value._reasoning.request.assert_not_called()


@pytest.mark.parametrize('kind', list(FailureKind))
@pytest.mark.parametrize('consent', [False, True])
def test_exact_failure_matrix_and_consent(kind, consent):
    error = ChatGPTExecutionError(kind, 'private upstream response')
    value = session(failure=error, fallback=consent)
    eligible = kind in {FailureKind.USAGE_EXHAUSTED, FailureKind.TEMPORARILY_UNAVAILABLE, FailureKind.TIMEOUT}
    if consent and eligible:
        result, usage = RoutedReasoning(value).request(payload={'private': 'input'})
        assert result == 'backend' and usage['fallback_used']
        value._reasoning.request.assert_called_once_with(payload={'private': 'input'})
        assert value.diagnostics[-1]['fallback']
    else:
        with pytest.raises(AIExecutionError) as raised:
            RoutedReasoning(value).request(payload={'private': 'input'})
        assert 'private' not in str(raised.value)
        value._reasoning.request.assert_not_called()
        value.backend.credit_balance.assert_not_called()
    value._chatgpt.request.assert_called_once()


@pytest.mark.parametrize('error', [ValueError('bad input'), StructuredOutputError('schema defect'),
                                 RuntimeError('unknown failure')])
def test_input_programming_unknown_errors_never_fallback(error):
    value = session(failure=error, fallback=True)
    with pytest.raises(AIExecutionError):
        RoutedReasoning(value).request()
    value._reasoning.request.assert_not_called()


def test_cancellation_never_falls_back():
    value = session(failure=asyncio.CancelledError(), fallback=True)
    with pytest.raises(asyncio.CancelledError):
        RoutedReasoning(value).request()
    value._reasoning.request.assert_not_called()


@pytest.mark.parametrize('state', [ProviderAvailability.AUTH_REQUIRED, ProviderAvailability.INELIGIBLE])
def test_static_auth_and_eligibility_require_reconnect_or_explicit_mode(state):
    value = session(fallback=True)
    value.registry = registry(state=state)
    with pytest.raises(AIExecutionError, match='Reconnect'):
        value.select(TEXT)
    value.backend.credit_balance.assert_not_called()
    value.settings = AISettings('api_only', False)
    assert value.select(TEXT).selected_provider == ProviderId.COPILOT_API


def test_zero_credit_blocks_execution_and_no_retry():
    value = session(chat=False, credits=0, mode='api_only')
    with pytest.raises(AIExecutionError, match='Not enough Copilot Credits'):
        RoutedReasoning(value).request()
    value._reasoning.request.assert_not_called()
    value = session(chat=False, mode='api_only')
    value._reasoning.request.side_effect = AIExecutionError('Insufficient Copilot Credits')
    with pytest.raises(AIExecutionError, match='Insufficient'):
        RoutedReasoning(value).request()
    value._reasoning.request.assert_called_once()


def test_cached_stages_bypass_every_provider_and_credit_read():
    value = session(chat=False, api=False, credits=0)
    for stage in (TEXT, VISUAL, AUDIO, PLAN):
        assert value.select(stage, cached=True) is None
    value.backend.credit_balance.assert_not_called()
    assert all(d['cached'] for d in value.diagnostics)
    from companion.ai.routing import AIRouter, RoutingContext
    route = AIRouter(value.registry).route_feature(FeatureCapability.LECTURE_NOTES,
        RoutingContext(cached_stages=frozenset({TEXT, VISUAL, AUDIO})))
    assert route.available and not route.decisions


def test_plan_api_only_and_failover_are_explicitly_unsupported():
    value = session(chat=False, fallback=True, mode='api_only')
    with pytest.raises(AIExecutionError, match='not supported yet'):
        value.select(PLAN, plan=True)
    value.backend.credit_balance.assert_not_called()
    value = session(fallback=True)
    with pytest.raises(AIExecutionError, match='not supported yet'):
        value.select(PLAN, failure=ChatGPTExecutionError(FailureKind.USAGE_EXHAUSTED, 'limit'), plan=True)
    value._reasoning.request.assert_not_called()


def test_settings_default_off_persistence_and_corrupt_fail_closed(tmp_path):
    store = AISettingsStore(tmp_path / 'settings.json')
    assert store.load() == AISettings()
    store.save(AISettings('hybrid', True))
    assert AISettingsStore(store.path).load().paid_fallback
    assert json.loads(store.path.read_text()) == {'mode': 'hybrid', 'paid_fallback': True}
    store.path.write_text('{"mode":"hybrid", "paid_fallback":"false"}')
    assert not store.load().paid_fallback
    store.path.write_text('{"mode":"hybrid", "paid_fallback":true, "token":"secret"}')
    assert store.load() == AISettings()


def test_normal_factories_ignore_legacy_environment_flags(monkeypatch):
    from lecture_note_pipeline.providers import build_reasoning_provider
    from lecture_note_pipeline.config import ReasoningConfig
    from companion.backend_transcription import configured_transcriber
    monkeypatch.setenv('UNIVERSITY_COPILOT_PLAN_PROVIDER', 'legacy_api')
    monkeypatch.setenv('UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING', '1')
    monkeypatch.setenv('UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION', '1')
    monkeypatch.setattr('ai_runtime.execution.ExecutionSession', lambda: session())
    assert isinstance(build_reasoning_provider(ReasoningConfig(provider='openai_api', allow_api_fallback=True)), RoutedReasoning)
    assert isinstance(configured_transcriber(), RoutedTranscriber)


def test_diagnostics_never_include_private_inputs_or_tokens(caplog):
    caplog.set_level('INFO', logger='ai_runtime.execution')
    value = session(failure=ChatGPTExecutionError(FailureKind.USAGE_EXHAUSTED, 'secret-token'), fallback=True)
    RoutedReasoning(value).request(payload={'transcript': 'private lecture'})
    assert 'secret-token' not in caplog.text and 'private lecture' not in caplog.text
    assert 'api_fallback' in caplog.text


def test_visual_failure_routes_independently_once():
    value = session(fallback=True)
    value._chatgpt.request_visual.side_effect = ChatGPTExecutionError(FailureKind.TIMEOUT, 'timeout')
    adapter = RoutedReasoning(value)
    assert adapter.request()[0] == 'chatgpt'
    assert adapter.request_visual(image_path='private.png')[0] == 'backend'
    value._reasoning.request.assert_not_called()
    value._reasoning.request_visual.assert_called_once()


@pytest.mark.parametrize('fail_after_read', [False, True])
def test_plan_real_runner_uses_authoritative_route_without_environment(monkeypatch, fail_after_read):
    import threading
    from agents.models.interface import Model
    from agents.items import ModelResponse
    from agents.usage import Usage
    from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
    from planner.runtime import run_chat
    class FakeModel(Model):
        def __init__(self): self.turns = 0
        async def get_response(self, *args, **kwargs):
            self.turns += 1
            if self.turns == 1:
                output = [ResponseFunctionToolCall(type='function_call', id='fc', call_id='call',
                                                   name='list_terms', arguments='{}')]
            else:
                if fail_after_read:
                    raise ChatGPTExecutionError(FailureKind.USAGE_EXHAUSTED, 'controlled limit after read')
                output = [ResponseOutputMessage(type='message', id='message', role='assistant', status='completed',
                    content=[ResponseOutputText(type='output_text', text='Verified plan', annotations=[])])]
            return ModelResponse(output=output, usage=Usage(), response_id=None)
        async def stream_response(self, *args, **kwargs):
            raise AssertionError('Not used')
            yield
    fake = FakeModel()
    value = session(fallback=True)
    value._chatgpt.agent_model.return_value = fake
    monkeypatch.setattr('companion.ai.execution.ExecutionSession', lambda: value)
    monkeypatch.setattr('planner.runtime.configured_plan_model', lambda: 'existing-model')
    monkeypatch.setenv('UNIVERSITY_COPILOT_PLAN_PROVIDER', 'legacy_api')
    reads = []
    prepared = object()
    service = SimpleNamespace(context=None, history=[], reader=SimpleNamespace(subjects={}, courses={}),
                              approved=prepared, list_terms=lambda: reads.append(True) or {'terms': []})
    if fail_after_read:
        with pytest.raises(AIExecutionError, match='not supported yet'):
            asyncio.run(run_chat(service, 'Read terms', threading.Event()))
        assert service.history == []
        value._reasoning.request.assert_not_called()
    else:
        answer = asyncio.run(run_chat(service, 'Read terms', threading.Event()))
        assert answer == 'Verified plan' and service.history
        assert all(d['provider'] == 'chatgpt_plan' for d in value.diagnostics)
    assert fake.turns == 2 and reads == [True]
    assert service.approved is prepared
    value.backend.credit_balance.assert_not_called()


@pytest.mark.parametrize('api_only', [False, True])
def test_full_lecture_mixed_api_only_and_cache_without_providers(api_only):
    from lecture_note_pipeline.tests.test_pipeline import PipelineTest, FakeStructured, FakeTranscriber
    from lecture_note_pipeline.pipeline import LectureNotePipeline
    fixture = PipelineTest()
    fixture.setUp()
    try:
        value = session(chat=not api_only, mode='api_only' if api_only else 'hybrid')
        structured, transcriber = FakeStructured(), FakeTranscriber()
        if api_only:
            value._reasoning = structured
        else:
            structured.auth = Mock()
            value._chatgpt = structured
        value._transcriber = transcriber
        pipeline = LectureNotePipeline(fixture.config, transcriber=RoutedTranscriber(value),
            structured_adapter=RoutedReasoning(value), audio_tools=fixture.tools)
        output = fixture.root / 'routed'
        paths = pipeline.run(fixture.pdf, [fixture.audio1, fixture.audio2], output)
        assert paths['notes'].is_file()
        assert value.diagnostics[0]['provider'] == 'copilot_api'
        calls = len(structured.calls), len(transcriber.calls)
        value.registry = registry(chat=False, api=False)
        value._client.credit_balance.side_effect = AssertionError('Cached work must not fetch credits')
        pipeline.run(fixture.pdf, [fixture.audio1, fixture.audio2], output)
        assert (len(structured.calls), len(transcriber.calls)) == calls
        # Characterize the exact annotation input against the previous injected
        # pipeline. Rendering/QA is covered by the existing annotation suite.
        original_adapter = FakeStructured()
        original_adapter.provider_name = 'chatgpt_plan'
        baseline = LectureNotePipeline(fixture.config, transcriber=FakeTranscriber(),
            structured_adapter=original_adapter, audio_tools=fixture.tools).run(
                fixture.pdf, [fixture.audio1, fixture.audio2], fixture.root / 'baseline')
        assert json.loads(paths['notes'].read_text(encoding='utf-8')) == json.loads(
            baseline['notes'].read_text(encoding='utf-8'))
    finally:
        fixture.doCleanups()


def test_fallback_keeps_existing_backend_idempotency(monkeypatch):
    from tests.test_desktop_phase5b_reasoning import FakeClient, adapter_call
    from companion.backend_reasoning import BackendReasoningProvider
    value = session(failure=ChatGPTExecutionError(FailureKind.USAGE_EXHAUSTED, 'limit'), fallback=True)
    client = FakeClient()
    value._reasoning = BackendReasoningProvider(client)
    adapter = RoutedReasoning(value)
    adapter_call(adapter)
    adapter_call(adapter)
    assert len(client.calls) == 2
    assert client.calls[0][0]['idempotency_key'] == client.calls[1][0]['idempotency_key']
    assert client.calls[0][0]['structured_input'] == client.calls[1][0]['structured_input']
    value._chatgpt.request.assert_called_once()


def test_consent_revocation_is_checked_before_next_paid_stage(monkeypatch):
    value = session(failure=ChatGPTExecutionError(FailureKind.USAGE_EXHAUSTED, 'limit'), fallback=True)
    RoutedReasoning(value).request()
    value._stored_consent = True
    monkeypatch.setattr(AISettingsStore, 'load', lambda self: AISettings('hybrid', False))
    with pytest.raises(AIExecutionError, match='enable paid'):
        RoutedReasoning(value).request()
    value._reasoning.request.assert_called_once()
    value._chatgpt.request.assert_called_once()


@pytest.mark.parametrize('mode', ['chatgpt', 'api-only', 'fallback', 'plan'])
def test_live_checks_require_explicit_opt_in(mode, monkeypatch):
    import ai_routing_phase7_live_smoke as smoke
    monkeypatch.setattr('sys.argv', ['smoke', mode, '--model', 'existing-model'])
    monkeypatch.delenv('UNIVERSITY_COPILOT_RUN_LIVE_ROUTING', raising=False)
    with pytest.raises(SystemExit) as error: smoke.main()
    assert error.value.code == 2
    if mode in {'api-only', 'fallback'}:
        monkeypatch.setenv('UNIVERSITY_COPILOT_RUN_LIVE_ROUTING', '1')
        monkeypatch.delenv('UNIVERSITY_COPILOT_RUN_PAID_ROUTING', raising=False)
        with pytest.raises(SystemExit) as error: smoke.main()
        assert error.value.code == 2
