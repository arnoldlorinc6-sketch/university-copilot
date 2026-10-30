"""No real credentials or requests: adapters, policy, schema identity, availability."""
import base64
from io import BytesIO
from unittest.mock import Mock, patch

from PIL import Image
import pytest

from ai_contracts.reasoning import task_spec, validate_result
from ai_contracts.lecture import ChunkAlignmentResponse, NotesResponse, VisualFallbackResponse
from companion.backend_client import BackendClient, BackendClientError
from companion.backend_config import BackendClientConfig
from companion.backend_reasoning import (BackendReasoningProvider, backend_reasoning_for_development)
from lecture_note_pipeline.errors import AlignmentError, NoteExtractionError, ReasoningProviderError, StructuredOutputError
from tests.test_backend_phase5b_reasoning import ALIGNMENT, USAGE, request_body


def adapter_call(adapter, task='lecture_alignment', payload=None, image=None):
    spec = task_spec(task)
    kwargs = dict(model='gpt-5.6-sol', effort='medium', instructions=spec.instructions,
                  payload=payload or request_body()['structured_input'], schema_name=task,
                  schema=spec.result_model.model_json_schema(), result_model=spec.result_model,
                  error_type=AlignmentError if task != 'lecture_notes' else NoteExtractionError)
    return adapter.request_visual(image_path=image, **kwargs) if image else adapter.request(**kwargs)


class FakeClient:
    def __init__(self, result=ALIGNMENT, error=None, status='completed'):
        self.result, self.error, self.status, self.calls = result, error, status, []

    def submit_reasoning(self, body, **kwargs):
        self.calls.append((body, kwargs))
        if self.error:
            raise self.error
        return {'id': 'job_fixture', 'status': self.status, 'result': self.result,
                'reasoning': {'model': 'gpt-5.6-sol', 'usage': USAGE, 'pricing': {'actual_credits': 1}, 'latency_ms': 100}}


def test_text_adapter_matches_existing_schema_usage_and_content_idempotency():
    client = FakeClient()
    adapter = BackendReasoningProvider(client)
    value, usage = adapter_call(adapter)
    assert isinstance(value, ChunkAlignmentResponse)
    assert usage['backend_job_id'] == 'job_fixture' and usage['latency_s'] == 0.1
    assert usage['provider'] == 'copilot_backend' and usage['fallback_used'] is False
    adapter_call(adapter)
    assert client.calls[0][0]['idempotency_key'] == client.calls[1][0]['idempotency_key']
    body = client.calls[0][0]
    assert 'instructions' not in body and 'schema' not in body and 'api_key' not in body


def test_notes_adapter_preserves_current_result_schema():
    result = {'slides': [{'slide_number': 1, 'status': 'no_additional_content', 'bullets': []}]}
    payload = {'slides': [{'slide_number': 1, 'text': 'Topic', 'extraction_status': 'ok',
                          'alignment_statuses': [], 'allowed_evidence_ids': [], 'aligned_transcript': []}]}
    value, _ = adapter_call(BackendReasoningProvider(FakeClient(result)), 'lecture_notes', payload)
    assert isinstance(value, NotesResponse)


def test_visual_adapter_ignores_filenames_and_hashes_content(tmp_path):
    body = request_body(visual=True)
    image = tmp_path / 'one.png'
    image.write_bytes(base64.b64decode(body['images'][0]['data_base64']))
    result = {'slide_number': 1, 'segment_ids': ['seg_1'], 'decision': 'belongs',
              'reason': 'Visible', 'visual_evidence': ['topic']}
    client = FakeClient(result)
    adapter = BackendReasoningProvider(client)
    value, _ = adapter_call(adapter, 'visual_alignment_fallback', body['structured_input'], image)
    assert isinstance(value, VisualFallbackResponse)
    renamed = tmp_path / 'renamed.png'
    renamed.write_bytes(image.read_bytes())
    adapter_call(adapter, 'visual_alignment_fallback', body['structured_input'], renamed)
    assert client.calls[0][0]['idempotency_key'] == client.calls[1][0]['idempotency_key']
    assert client.calls[0][1] == {'visual': True}
    Image.new('RGB', (8, 8), color='black').save(renamed)
    adapter_call(adapter, 'visual_alignment_fallback', body['structured_input'], renamed)
    assert client.calls[2][0]['idempotency_key'] != client.calls[0][0]['idempotency_key']


@pytest.mark.parametrize('code,message', [(402, 'Insufficient Copilot Credits'), (503, 'unavailable'),
                                       (409, 'idempotency conflict'), (401, 'No local API fallback')])
def test_adapter_surfaces_sanitized_failures_without_fallback(code, message):
    client = FakeClient(error=BackendClientError('PRIVATE_PROVIDER_SENTINEL', status_code=code))
    with patch('openai.OpenAI', side_effect=AssertionError('No local fallback')):
        with pytest.raises(AlignmentError, match=message) as caught:
            adapter_call(BackendReasoningProvider(client))
    assert 'PRIVATE_PROVIDER_SENTINEL' not in str(caught.value)


def test_invalid_or_failed_results_do_not_reach_pipeline():
    for client in [FakeClient({'assignments': []}), FakeClient(status='failed')]:
        with pytest.raises((StructuredOutputError, AlignmentError)):
            adapter_call(BackendReasoningProvider(client))


@pytest.mark.parametrize('mode,flag,allowed', [('development', '1', True),
    ('development', '0', False), ('pilot', '1', False), ('production', '1', False)])
def test_explicit_development_execution_only(monkeypatch, mode, flag, allowed):
    monkeypatch.setenv('UNIVERSITY_COPILOT_BUILD_MODE', mode)
    monkeypatch.setenv('UNIVERSITY_COPILOT_BACKEND_REASONING_ENABLED', flag)
    with patch('companion.backend_reasoning.BackendReasoningProvider') as factory:
        if allowed:
            assert backend_reasoning_for_development() is factory.return_value
        else:
            with pytest.raises(ReasoningProviderError):
                backend_reasoning_for_development()
            factory.assert_not_called()


def test_existing_chatgpt_and_explicit_api_paths_are_not_rerouted(monkeypatch):
    from lecture_note_pipeline.config import ReasoningConfig
    from lecture_note_pipeline.providers import build_development_reasoning_provider as build_reasoning_provider
    monkeypatch.setenv('UNIVERSITY_COPILOT_BACKEND_REASONING_ENABLED', '1')
    monkeypatch.setenv('UNIVERSITY_COPILOT_BUILD_MODE', 'development')
    monkeypatch.setenv('UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING', '1')
    with patch('lecture_note_pipeline.providers.ChatGPTPlanProvider') as chatgpt, \
         patch('lecture_note_pipeline.providers.OpenAIAPIProvider') as direct, \
         patch('companion.backend_reasoning.BackendReasoningProvider', side_effect=AssertionError('No automatic route')):
        assert build_reasoning_provider(ReasoningConfig()) is chatgpt.return_value
        assert build_reasoning_provider(ReasoningConfig(provider='openai_api')) is direct.return_value


@pytest.mark.parametrize('mode,flag', [('development', '0'), ('pilot', '1'), ('production', '1')])
def test_direct_lecture_api_reasoning_is_only_explicit_development_compatibility(monkeypatch, mode, flag):
    from lecture_note_pipeline.config import ReasoningConfig
    from lecture_note_pipeline.providers import build_development_reasoning_provider as build_reasoning_provider
    monkeypatch.setenv('UNIVERSITY_COPILOT_BUILD_MODE', mode)
    monkeypatch.setenv('UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING', flag)
    with patch('lecture_note_pipeline.providers.OpenAIAPIProvider', side_effect=AssertionError('No direct execution')):
        with pytest.raises(ReasoningProviderError, match='development compatibility'):
            build_reasoning_provider(ReasoningConfig(provider='openai_api'))
        with pytest.raises(ReasoningProviderError, match='development compatibility'):
            build_reasoning_provider(ReasoningConfig(allow_api_fallback=True))


def test_capability_observation_requires_identity_and_fresh_health_without_network(monkeypatch):
    from companion import backend_capabilities as cache
    from companion.ai import AIAvailability, FeatureCapability, ProviderCapability, FeatureStage, ProviderId
    token, url = 'synthetic-device', 'http://127.0.0.1:8099'
    monkeypatch.setattr(cache, '_identities', {})
    monkeypatch.setattr(cache, '_health', {})
    monkeypatch.setenv('UNIVERSITY_COPILOT_BACKEND_URL', url)
    monkeypatch.setenv('UNIVERSITY_COPILOT_BACKEND_REASONING_ENABLED', '1')
    monkeypatch.setenv('UNIVERSITY_COPILOT_BUILD_MODE', 'development')
    cache.record_health(url, {'capabilities': {'structured_text_reasoning': True, 'structured_visual_reasoning': True}})
    assert cache.cached_capabilities(url, token) == {}
    cache.record_identity(url, token)
    with patch('companion.backend_storage.WindowsBackendCredentialStore.load', return_value=token), \
         patch('companion.ai.availability._local_openai_key_present', return_value=False), \
         patch('companion.ai.availability._plan_api_configured', return_value=False), \
         patch('companion.ai.availability._chatgpt_credentials_present', return_value=True), \
         patch('requests.Session.request', side_effect=AssertionError('No network on render')):
        state = AIAvailability.detect()
        api = state.registry.get(ProviderId.COPILOT_API)
        assert api.can_supply(ProviderCapability.STRUCTURED_TEXT_REASONING)
        assert api.can_supply(ProviderCapability.STRUCTURED_VISUAL_REASONING)
        assert state.route(FeatureCapability.PLAN_ASSISTANT).for_stage(FeatureStage.PLAN_REASONING).selected_provider == ProviderId.CHATGPT_PLAN
    with patch.object(cache.time, 'monotonic', return_value=cache.time.monotonic() + cache.TTL_SECONDS + 1):
        assert cache.cached_capabilities(url, token) == {}
    cache.forget_identity(url, token)
    assert cache.cached_capabilities(url, token) == {}


def test_client_reasoning_endpoint_timeout_auth_and_capability_refresh():
    session = Mock()
    session.request.return_value = Mock(status_code=201, json=lambda: {'status': 'completed'})
    client = BackendClient(BackendClientConfig('http://127.0.0.1:8099'), token='synthetic', session=session)
    client.submit_reasoning({'task_type': 'lecture_alignment'})
    kwargs = session.request.call_args.kwargs
    assert kwargs['headers']['Authorization'] == 'Bearer synthetic'
    assert kwargs['timeout'] >= 180
    assert session.request.call_args.args[1].endswith('/reasoning/text')


def test_schema_class_identity_remains_compatible_with_existing_imports():
    from lecture_note_pipeline.alignment import ChunkAlignmentResponse as old_alignment
    from lecture_note_pipeline.notes import NotesResponse as old_notes
    from lecture_note_pipeline.alignment import VisualFallbackResponse as old_visual
    assert old_alignment is ChunkAlignmentResponse and old_notes is NotesResponse and old_visual is VisualFallbackResponse


def test_live_smoke_requires_explicit_paid_opt_in_before_loading_device(monkeypatch):
    import backend_phase5b_live_smoke
    monkeypatch.delenv('UNIVERSITY_COPILOT_RUN_LIVE_REASONING', raising=False)
    with patch('companion.backend_storage.WindowsBackendCredentialStore.load', side_effect=AssertionError('No credential reads')):
        with pytest.raises(SystemExit, match='opt in'):
            backend_phase5b_live_smoke.main()
