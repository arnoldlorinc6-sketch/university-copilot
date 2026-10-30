"""Explicit, tiny authoritative-router live checks; no university actions."""
import argparse
import asyncio
import os
from types import SimpleNamespace
from pathlib import Path
from ai_contracts.execution import FailureKind


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['chatgpt', 'api-only', 'simulate-off', 'fallback', 'plan'])
    parser.add_argument('--model', required=True)
    parser.add_argument('--image', type=Path, help='Optional tiny PNG for routed visual reasoning')
    args = parser.parse_args()
    if os.getenv('UNIVERSITY_COPILOT_RUN_LIVE_ROUTING') != '1':
        parser.error('Set UNIVERSITY_COPILOT_RUN_LIVE_ROUTING=1 to authorize this live check.')
    paid = args.mode in {'api-only', 'fallback'}
    if paid and os.getenv('UNIVERSITY_COPILOT_RUN_PAID_ROUTING') != '1':
        parser.error('Set UNIVERSITY_COPILOT_RUN_PAID_ROUTING=1 to authorize a real Copilot Credit charge.')
    from ai_runtime.execution import ExecutionSession, RoutedReasoning
    from companion.ai.settings import AISettings
    from companion.ai.providers import ProviderRegistry, chatgpt_plan_descriptor, copilot_api_descriptor
    from lecture_note_pipeline.providers import ChatGPTExecutionError, ChatGPTPlanProvider
    from lecture_note_pipeline.chatgpt_auth import ChatGPTPlanAuth
    from ai_contracts.reasoning import task_spec
    from lecture_note_pipeline.errors import ReasoningProviderError
    class LocalAuth(ChatGPTPlanAuth):
        def access_token(self, **kwargs): return super().access_token(interactive=False)
    class SimulatedLimit:
        auth = SimpleNamespace(access_token=lambda **kwargs: 'not-a-real-token')
        def request(self, **kwargs):
            raise ChatGPTExecutionError(FailureKind.USAGE_EXHAUSTED, 'Controlled synthetic limit')
        request_visual = request
    settings = AISettings('api_only' if args.mode == 'api-only' else 'hybrid', args.mode == 'fallback')
    session = ExecutionSession(settings=settings, chatgpt=(SimulatedLimit() if args.mode in {'fallback', 'simulate-off'}
                               else ChatGPTPlanProvider(auth=LocalAuth(), max_retries=0)))
    # Force the simulated failure path without altering real stored auth or
    # exhausting a plan. Backend identity/capabilities still refresh normally.
    if args.mode in {'fallback', 'simulate-off'}:
        session.registry = ProviderRegistry((chatgpt_plan_descriptor(True), copilot_api_descriptor(False)))
    if args.mode == 'simulate-off':
        session._injected = True  # Fully synthetic: no backend identity/health call.
    if args.mode == 'chatgpt' and not session.chatgpt.status().available:
        raise SystemExit('Connect ChatGPT first. This check will not use a paid API route.')
    if args.mode == 'chatgpt':
        # No backend route can become selected if local connection changes.
        session.registry = ProviderRegistry((chatgpt_plan_descriptor(True), copilot_api_descriptor(False)))
    try:
        if args.mode == 'plan':
            from agents import Agent, Runner, ModelSettings, RunConfig, function_tool
            from companion.ai.capabilities import FeatureStage
            executed = []
            @function_tool
            def list_test_terms() -> dict:
                """Read only synthetic academic terms; no university connection."""
                executed.append(True)
                return {'terms': ['Synthetic term']}
            async def run():
                agent = Agent(name='Routed Plan smoke', instructions='Read the test terms then acknowledge them.',
                    tools=[list_test_terms], model=session.plan_model(args.model),
                    model_settings=ModelSettings(store=False, parallel_tool_calls=False, tool_choice='required'),
                    reset_tool_choice=True)
                await Runner.run(agent, 'Read the terms.', max_turns=4,
                    run_config=RunConfig(tracing_disabled=True, trace_include_sensitive_data=False))
                if not executed:
                    raise RuntimeError('The read-only tool did not execute.')
            asyncio.run(run())
        else:
            segment = {'segment_id': 'smoke_1', 'start_s': 0.0, 'end_s': 2.0,
                       'text': 'Temperature changes reaction speed.'}
            task = 'visual_alignment_fallback' if args.image else 'lecture_alignment'
            payload = ({'candidate_slide': {'slide_number': 1, 'extracted_text': 'Reaction speed and temperature'},
                'unresolved_transcript': [segment], 'previous_alignment': None, 'next_alignment': None,
                'question': 'Does this transcript belong to this slide?'} if args.image else
                {'slides': [{'slide_number': 1, 'text': 'Reaction speed and temperature', 'status': 'ok'}], 'transcript': [segment]})
            spec = task_spec(task)
            kwargs = dict(model=args.model, effort='medium', instructions=spec.instructions, payload=payload,
                schema_name=task, schema=spec.result_model.model_json_schema(), result_model=spec.result_model,
                error_type=ReasoningProviderError)
            adapter = RoutedReasoning(session)
            if args.mode == 'simulate-off':
                try:
                    adapter.request(**kwargs)
                except ReasoningProviderError:
                    if any(d['provider'] == 'copilot_api' for d in session.diagnostics):
                        raise RuntimeError('Fallback-off test selected paid API.')
                    print('Simulated ChatGPT limit stopped without paid API execution.')
                    return
                raise RuntimeError('Simulated limit did not stop execution.')
            result, usage = (adapter.request_visual(image_path=args.image, **kwargs) if args.image
                             else adapter.request(**kwargs))
            if args.mode == 'fallback' and not usage.get('fallback_used'):
                raise RuntimeError('Expected controlled paid fallback did not occur.')
        print('Phase 7 routed smoke completed; private content and credentials are not printed.')
    finally:
        session.close()


if __name__ == '__main__':
    main()
