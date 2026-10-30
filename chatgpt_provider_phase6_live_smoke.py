"""Explicit local ChatGPT smoke. Never uses Copilot backend or an API key."""
import argparse
import asyncio
import os
import json
from pathlib import Path
from pydantic import BaseModel, ConfigDict


class SmokeResult(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ok: bool


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['text', 'visual', 'plan'])
    parser.add_argument('--model', required=True, help='Existing account-accessible model; no substitution')
    parser.add_argument('--image', type=Path)
    args = parser.parse_args()
    if os.getenv('UNIVERSITY_COPILOT_RUN_LIVE_CHATGPT') != '1':
        parser.error('Set UNIVERSITY_COPILOT_RUN_LIVE_CHATGPT=1 explicitly first.')
    if args.mode == 'visual' and not args.image:
        parser.error('Visual smoke requires --image with a disposable PNG.')
    from lecture_note_pipeline.providers import ChatGPTPlanProvider
    from lecture_note_pipeline.errors import ReasoningProviderError
    from lecture_note_pipeline.chatgpt_auth import ChatGPTPlanAuth

    class NoninteractiveAuth(ChatGPTPlanAuth):
        def access_token(self, **kwargs):
            return super().access_token(interactive=False)

    provider = ChatGPTPlanProvider(auth=NoninteractiveAuth(), max_retries=0)
    if args.mode == 'plan':
        from agents import Agent, Runner, RunConfig, function_tool, ModelSettings
        tool_executed = False
        @function_tool
        def list_test_terms() -> dict:
            """Read only synthetic smoke fixture terms; no university connection."""
            nonlocal tool_executed
            tool_executed = True
            return {'terms': ['Synthetic smoke term']}
        async def run():
            model = provider.agent_model(args.model)
            agent = Agent(name='Plan provider smoke', instructions='Call list_test_terms, then acknowledge the result.',
                tools=[list_test_terms], model=model,
                model_settings=ModelSettings(parallel_tool_calls=False, store=False, tool_choice='required'),
                reset_tool_choice=True)
            result = await Runner.run(agent, 'Read the test terms.', max_turns=4,
                run_config=RunConfig(tracing_disabled=True, trace_include_sensitive_data=False))
            if not tool_executed or not any(getattr(item, 'type', '') == 'tool_call_output_item'
                                            for item in result.new_items):
                print('Safe Plan diagnostics: ' + json.dumps({
                    'tool_executed': tool_executed,
                    'sdk_tool_outputs': sum(getattr(item, 'type', '') == 'tool_call_output_item'
                                            for item in result.new_items),
                    'turns': model.diagnostics,
                }, sort_keys=True))
                raise RuntimeError('Plan smoke did not execute its read-only tool.')
        asyncio.run(run())
    else:
        kwargs = dict(model=args.model, effort='medium', instructions='Return ok=true. No other content.',
            payload={'test': 'disposable smoke'}, schema_name='phase6_smoke', schema=SmokeResult.model_json_schema(),
            result_model=SmokeResult, error_type=ReasoningProviderError)
        result, _ = (provider.request_visual(image_path=args.image, **kwargs) if args.mode == 'visual'
                     else provider.request(**kwargs))
        if not result.ok:
            raise RuntimeError('Smoke response did not acknowledge the request.')
    print('Local ChatGPT smoke completed; tokens, prompts and responses are not printed.')


if __name__ == '__main__':
    main()
