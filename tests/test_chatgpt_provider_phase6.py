"""Offline provider and real Agents Runner coverage; no credential store access."""
import asyncio
import json
import threading
from types import SimpleNamespace
import pytest
from pydantic import BaseModel
from ai_contracts.capabilities import ProviderCapability
from ai_contracts.execution import FailureKind
from lecture_note_pipeline.errors import (ReasoningProviderError, StructuredOutputError,
                                          PlanAuthenticationError, APIRateLimitError)
from lecture_note_pipeline.providers import ChatGPTPlanProvider, classify_failure


class Result(BaseModel):
    answer: str


class Auth:
    def __init__(self, credentials=True):
        self.value = SimpleNamespace(scopes=('chatgpt.tokens.use.direct',), expires_at=1000,
                                     refresh_token='local-refresh') if credentials else None
        self.store = SimpleNamespace(load=lambda: self.value)
        self.clock = lambda: 0
        self.calls = 0
    def access_token(self, **kwargs):
        self.calls += 1
        return 'local-chatgpt-token'


def completed(output=None):
    return dict(id='resp_test', created_at=1, model='existing-model', object='response',
                output=output or [], parallel_tool_calls=False, tool_choice='auto', tools=[],
                usage=dict(input_tokens=10, output_tokens=3, total_tokens=13,
                           input_tokens_details={'cached_tokens': 2},
                           output_tokens_details={'reasoning_tokens': 1}))


class Response:
    headers = {'x-request-id': 'opaque-request'}
    def __init__(self, status=200, text='{"answer":"ok"}', output=None, stream_only=False):
        self.status_code = status
        self.ok = status == 200
        self.text, self.output = text, output
        self.stream_only = stream_only
    def close(self): pass
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def iter_lines(self):
        if self.stream_only:
            for index, item in enumerate(self.output or []):
                yield 'data: ' + json.dumps({'type': 'response.output_item.added', 'output_index': index,
                    'item': dict(item, arguments='') if item['type'] == 'function_call' else item})
                if item['type'] == 'function_call':
                    for kind in ('delta', 'done'):
                        yield 'data: ' + json.dumps({'type': 'response.function_call_arguments.' + kind,
                            'output_index': index, 'arguments': item['arguments'], 'delta': item['arguments']})
                yield 'data: ' + json.dumps({'type': 'response.output_item.done', 'output_index': index, 'item': item})
        yield 'data: ' + json.dumps({'type': 'response.output_text.delta', 'delta': self.text})
        yield 'data: ' + json.dumps({'type': 'response.completed', 'response': completed([] if self.stream_only else self.output)})


class Session:
    def __init__(self, responses):
        self.responses, self.calls = iter(responses), []
    def post(self, url, **kwargs):
        assert url == 'https://api.openai.com/v1/responses'
        assert kwargs['headers']['Authorization'] == 'Bearer local-chatgpt-token'
        self.calls.append(kwargs['json'])
        value = next(self.responses)
        if isinstance(value, Exception): raise value
        return value


def provider(responses=(), auth=None):
    value = ChatGPTPlanProvider(auth=auth or Auth(), session=Session(responses), max_retries=0)
    value._models = ['existing-model']
    return value


def arguments():
    return dict(model='existing-model', effort='medium', instructions='unchanged prompt',
                payload={'source': 'input'}, schema_name='result', schema=Result.model_json_schema(),
                result_model=Result, error_type=ReasoningProviderError)


def test_static_status_capabilities_and_expiry():
    p = provider(auth=Auth(False))
    assert p.status().state == 'disconnected'
    assert p.auth.calls == 0
    p = provider()
    assert p.status().available
    assert p.supports(ProviderCapability.STRUCTURED_TEXT_REASONING)
    assert p.supports(ProviderCapability.STRUCTURED_VISUAL_REASONING)
    assert not p.supports(ProviderCapability.AUDIO_TRANSCRIPTION)
    p.auth.value.expires_at = 0
    assert p.status().state == 'expired_refreshable'
    p.auth.value.refresh_token = ''
    assert p.status().state == 'reauthentication_required'
    assert p.auth.calls == 0


def test_text_visual_preserve_payload_and_usage(tmp_path):
    p = provider([Response(), Response()])
    result, usage = p.request(**arguments())
    assert result.answer == 'ok'
    assert usage['cached_input_tokens'] == 2
    assert usage['billing_domain'] == 'chatgpt_plan'
    assert usage['request_id'] == 'opaque-request'
    assert p.last_usage == usage
    assert not any('credit' in key for key in usage)
    image = tmp_path / 'slide.png'
    image.write_bytes(b'fake-png')
    _, visual_usage = p.request_visual(image_path=image, **arguments())
    text, visual = p.session.calls
    assert text['instructions'] == 'unchanged prompt'
    assert text['text']['format']['schema'] == Result.model_json_schema()
    assert text['input'][0]['content'] == json.dumps({'source': 'input'})
    assert visual['input'][0]['content'][1]['image_url'].startswith('data:image/png;base64,')
    assert visual_usage['multimodal']
    assert p.auth.calls == 2


@pytest.mark.parametrize('status,kind', [(401, FailureKind.AUTHENTICATION_REQUIRED),
    (403, FailureKind.ACCOUNT_INELIGIBLE), (429, FailureKind.USAGE_EXHAUSTED),
    (503, FailureKind.TEMPORARILY_UNAVAILABLE), (400, FailureKind.UNSUPPORTED_EXECUTION)])
def test_http_failure_classification(status, kind):
    p = provider([Response(status)])
    with pytest.raises(Exception) as raised:
        p.request(**arguments())
    assert classify_failure(raised.value) == kind
    assert p.status().failure == kind
    assert 'local-chatgpt-token' not in str(raised.value)


def test_timeout_schema_auth_and_unknown():
    import requests
    p = provider([requests.Timeout('secret')])
    with pytest.raises(Exception) as error: p.request(**arguments())
    assert classify_failure(error.value) == FailureKind.TIMEOUT
    p = provider([Response(text='not json')])
    with pytest.raises(StructuredOutputError): p.request(**arguments())
    assert p.last_failure == FailureKind.MALFORMED_OUTPUT
    assert classify_failure(PlanAuthenticationError('safe')) == FailureKind.AUTHENTICATION_REQUIRED
    assert classify_failure(RuntimeError()) == FailureKind.UNKNOWN


def test_plan_real_runner_tool_loop_and_history(monkeypatch):
    from planner.runtime import run_chat
    monkeypatch.setattr('planner.runtime.configured_plan_model', lambda: 'existing-model')
    function = dict(type='function_call', id='fc_1', call_id='call_1',
                    name='list_terms', arguments='{}', status='completed')
    answer = dict(type='message', id='msg_1', role='assistant', status='completed',
                  content=[dict(type='output_text', text='Verified answer', annotations=[])])
    p = provider([Response(output=[function]), Response(output=[answer]), Response(output=[answer])])
    calls = []
    service = SimpleNamespace(context=None, history=[], reader=SimpleNamespace(subjects={}, courses={}),
                              list_terms=lambda: calls.append('read') or {'terms': []})
    assert asyncio.run(run_chat(service, 'First', threading.Event(), provider=p)) == 'Verified answer'
    assert calls == ['read']
    assert len(p.session.calls) == 2
    first, second = p.session.calls
    assert {t['name'] for t in first['tools']} == {'list_terms', 'get_mandatory_subjects',
        'search_subjects', 'get_subject_courses', 'get_registered_timetable_context', 'evaluate_schedule'}
    assert first['parallel_tool_calls'] is False and first['store'] is False
    assert 'reasoning.encrypted_content' in first['include']
    assert any(i.get('type') == 'function_call_output' and i['call_id'] == 'call_1'
               for i in second['input'])
    previous = list(service.history)
    asyncio.run(run_chat(service, 'Second', threading.Event(), provider=p))
    assert len(service.history) > len(previous)
    assert p.agent_model('existing-model').provider is p


def test_direct_plan_requires_explicit_development(monkeypatch):
    from planner.runtime import direct_plan_enabled
    monkeypatch.delenv('UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING', raising=False)
    assert not direct_plan_enabled()
    monkeypatch.setenv('UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING', '1')
    monkeypatch.setenv('UNIVERSITY_COPILOT_BUILD_MODE', 'pilot')
    assert not direct_plan_enabled()


def test_registry_execution_is_explicit():
    from companion.ai.providers import ProviderRegistry, ProviderId, chatgpt_plan_descriptor
    p = provider()
    registry = ProviderRegistry([chatgpt_plan_descriptor(True)], executors={ProviderId.CHATGPT_PLAN: p})
    assert registry.executor(ProviderId.CHATGPT_PLAN) is p
    assert registry.executor(ProviderId.COPILOT_API) is None
    assert not p.session.calls


@pytest.mark.parametrize('schema_name,model_name,value,visual', [
    ('lecture_alignment', 'ChunkAlignmentResponse', {'assignments': []}, False),
    ('lecture_notes', 'NotesResponse', {'slides': []}, False),
    ('lecture_notes_evidence_repair', 'NotesResponse', {'slides': []}, False),
    ('visual_alignment_fallback', 'VisualFallbackResponse', dict(slide_number=1,
        segment_ids=[], decision='ambiguous', reason='No evidence', visual_evidence=[]), True)])
def test_lecture_stage_contracts(schema_name, model_name, value, visual, tmp_path):
    from ai_contracts import lecture
    model = getattr(lecture, model_name)
    p = provider([Response(text=json.dumps(value))])
    kwargs = arguments() | dict(schema_name=schema_name, schema=model.model_json_schema(), result_model=model)
    if visual:
        image = tmp_path / 'slide.png'
        image.write_bytes(b'png')
        result, _ = p.request_visual(image_path=image, **kwargs)
    else:
        result, _ = p.request(**kwargs)
    assert result.model_dump() == value
    assert p.session.calls[0]['text']['format']['name'] == schema_name


def test_routing_failure_mapping_no_automatic_fallback():
    from companion.ai import AIAvailability, FeatureCapability, FeatureStage
    from companion.ai.providers import ProviderId
    from companion.ai.routing import RuntimeFailure, RouteOutcome
    available = AIAvailability.for_testing(chatgpt=True, api=True)
    route = available.route(FeatureCapability.PLAN_ASSISTANT)
    assert all(s.selected_provider == ProviderId.CHATGPT_PLAN for s in route.decisions)
    for kind in FailureKind:
        failure = RuntimeFailure(kind.routing_failure)
        route = available.route(FeatureCapability.PLAN_ASSISTANT,
                                runtime_failures={FeatureStage.PLAN_REASONING: failure})
        assert not route.available
        assert all(s.outcome in {RouteOutcome.AUTHORIZATION_REQUIRED, RouteOutcome.UNAVAILABLE} for s in route.decisions)


def test_no_backend_token_or_prompt_logging(monkeypatch, caplog):
    def forbidden(*args, **kwargs):
        raise AssertionError('ChatGPT must never instantiate a backend client')
    monkeypatch.setattr('companion.backend_client.BackendClient.__init__', forbidden)
    p = provider([Response()])
    p.request(**arguments())
    assert 'local-chatgpt-token' not in caplog.text
    assert 'unchanged prompt' not in caplog.text


def test_agent_transport_cancel_does_not_wait_for_socket():
    from lecture_note_pipeline.chatgpt_agent import _local_call
    entered, release = threading.Event(), threading.Event()
    def blocked():
        entered.set()
        release.wait(3)
    async def run():
        task = asyncio.create_task(_local_call(blocked))
        while not entered.is_set():
            await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, .2)
    try:
        asyncio.run(run())
    finally:
        release.set()


def test_registry_detection_does_not_create_http_clients(monkeypatch):
    from companion.ai.availability import AIAvailability
    def forbidden(*args, **kwargs):
        raise AssertionError('Static detection must not instantiate HTTP clients')
    monkeypatch.setattr('requests.Session', forbidden)
    monkeypatch.setattr('lecture_note_pipeline.chatgpt_auth.WindowsCredentialStore.load', lambda self: None)
    monkeypatch.setattr('companion.ai.availability._local_openai_key_present', lambda: False)
    monkeypatch.setattr('companion.ai.availability._plan_api_configured', lambda: False)
    monkeypatch.setattr('companion.ai.availability._backend_transcription_ready', lambda: False)
    monkeypatch.setattr('companion.ai.availability._direct_transcription_ready', lambda: False)
    monkeypatch.setattr('companion.backend_reasoning.backend_reasoning_enabled', lambda: False)
    from companion.ai.providers import ProviderId
    registry = AIAvailability.detect().registry
    assert registry.executor(ProviderId.CHATGPT_PLAN).status().state == 'disconnected'


def test_live_smoke_requires_opt_in(monkeypatch):
    import chatgpt_provider_phase6_live_smoke as smoke
    monkeypatch.delenv('UNIVERSITY_COPILOT_RUN_LIVE_CHATGPT', raising=False)
    monkeypatch.setattr('sys.argv', ['smoke', 'text', '--model', 'existing-model'])
    with pytest.raises(SystemExit) as error:
        smoke.main()
    assert error.value.code == 2


@pytest.mark.parametrize('mode', ['text', 'visual'])
def test_live_smoke_uses_strict_schema(mode, monkeypatch, tmp_path, capsys):
    import chatgpt_provider_phase6_live_smoke as smoke
    monkeypatch.setenv('UNIVERSITY_COPILOT_RUN_LIVE_CHATGPT', '1')
    args = ['smoke', mode, '--model', 'existing-model']
    if mode == 'visual':
        image = tmp_path / 'slide.png'
        image.write_bytes(b'fake-png')
        args.extend(['--image', str(image)])
    monkeypatch.setattr('sys.argv', args)
    p = provider([Response(text='{"ok":true}')])
    monkeypatch.setattr('lecture_note_pipeline.providers.ChatGPTPlanProvider', lambda **kwargs: p)
    smoke.main()
    schema = p.session.calls[0]['text']['format']['schema']
    assert schema['additionalProperties'] is False
    assert schema['required'] == ['ok']
    assert 'Local ChatGPT smoke completed' in capsys.readouterr().out


@pytest.mark.parametrize('calls_tool', [True, False])
@pytest.mark.parametrize('stream_only', [True, False])
def test_plan_live_smoke_requires_actual_tool_execution(calls_tool, stream_only, monkeypatch, capsys):
    import chatgpt_provider_phase6_live_smoke as smoke
    monkeypatch.setenv('UNIVERSITY_COPILOT_RUN_LIVE_CHATGPT', '1')
    monkeypatch.setattr('sys.argv', ['smoke', 'plan', '--model', 'existing-model'])
    function = dict(type='function_call', id='fc_smoke', call_id='call_smoke',
                    name='list_test_terms', arguments='{}', status='completed')
    answer = dict(type='message', id='msg_smoke', role='assistant', status='completed',
                  content=[dict(type='output_text', text='Acknowledged', annotations=[])])
    responses = ([Response(output=[function], stream_only=stream_only), Response(output=[answer], stream_only=stream_only)]
                 if calls_tool else [Response(output=[answer], stream_only=stream_only)])
    p = provider(responses)
    monkeypatch.setattr('lecture_note_pipeline.providers.ChatGPTPlanProvider', lambda **kwargs: p)
    if calls_tool:
        smoke.main()
        assert p.session.calls[0]['tool_choice'] == 'required'
        assert p.session.calls[1].get('tool_choice', 'auto') == 'auto'
        assert any(item.get('type') == 'function_call_output' and item['call_id'] == 'call_smoke'
                   for item in p.session.calls[1]['input'])
        assert 'Local ChatGPT smoke completed' in capsys.readouterr().out
    else:
        with pytest.raises(RuntimeError, match='did not execute'):
            smoke.main()
        printed = capsys.readouterr().out
        assert 'Local ChatGPT smoke completed' not in printed
        summary = json.loads(printed.split('Safe Plan diagnostics: ', 1)[1])
        assert not summary['tool_executed']
        assert summary['turns'][0]['tools_sent'] == 1
        assert summary['turns'][0]['tool_choice'] == 'required'
        assert summary['turns'][0]['messages'] == 1
        assert summary['turns'][0]['function_calls'] == 0
        assert 'Acknowledged' not in printed
        assert 'local-chatgpt-token' not in printed


def test_stream_diagnostics_only_contain_safe_counts():
    from lecture_note_pipeline.providers import parse_sse
    diagnostics = {}
    events = [
        {'type': 'response.output_item.done', 'item': {'type': 'function_call', 'arguments': 'private argument'}},
        {'type': 'response.function_call_arguments.delta', 'delta': 'private delta'},
        {'type': 'response.output_text.delta', 'delta': 'private response'},
        {'type': 'response.completed', 'response': completed()},
    ]
    parse_sse(['data: ' + json.dumps(event) for event in events], diagnostics=diagnostics)
    assert diagnostics['response.output_item.done:function_call'] == 1
    assert diagnostics['response.function_call_arguments.delta'] == 1
    assert all(isinstance(value, int) for value in diagnostics.values())
    assert 'private' not in json.dumps(diagnostics)


@pytest.mark.parametrize('terminal_output', ['empty', 'missing', 'populated'])
def test_stream_finalized_output_recovery_preserves_order_and_terminal_authority(terminal_output):
    from lecture_note_pipeline.providers import parse_sse
    reasoning = dict(type='reasoning', id='reason_1', encrypted_content='opaque-content', summary=[])
    function = dict(type='function_call', id='fc_1', call_id='call_1', name='list_test_terms', arguments='{}')
    terminal = completed()
    if terminal_output == 'missing':
        terminal.pop('output')
    elif terminal_output == 'populated':
        terminal['output'] = [dict(function, arguments='{"terminal":true}')]
    events = [
        {'type': 'response.output_item.added', 'output_index': 2,
         'item': dict(function, arguments='unfinished')},
        {'type': 'response.output_item.done', 'output_index': 1, 'item': function},
        {'type': 'response.output_item.done', 'output_index': 0, 'item': reasoning},
        {'type': 'response.output_item.done', 'output_index': 1, 'item': function},
        {'type': 'response.completed', 'response': terminal},
    ]
    lines = ['data: ' + json.dumps(event) for event in events]
    _, response = parse_sse(lines)
    assert response['output'] == (terminal['output'] if terminal_output == 'populated' else [reasoning, function])
    with pytest.raises(ReasoningProviderError, match='before response.completed'):
        parse_sse(lines[:-1])
