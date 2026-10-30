"""Agents SDK transport adapter. OAuth and all requests remain on the desktop."""
import asyncio
from threading import Thread
from agents import OpenAIResponsesModel
from agents.items import ModelResponse
from agents.models.openai_responses import _response_usage_to_usage
from agents.usage import Usage
from openai import Omit, NotGiven
from openai.types.responses import Response
from pydantic import ValidationError
from ai_contracts.execution import FailureKind
from .errors import StructuredOutputError
from .providers import ChatGPTExecutionError, classify_failure


async def _local_call(function, *args, **kwargs):
    """Keep cancellation responsive without asyncio.run joining a blocked socket.

    A cancelled read-only request may finish up to the configured socket timeout;
    its result is discarded and can never cause another tool turn.
    """
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    def finish(value, error):
        if not future.done():
            if error is not None:
                future.set_exception(error)
            else:
                future.set_result(value)
    def run():
        try:
            value, error = function(*args, **kwargs), None
        except Exception as exc:
            value, error = None, exc
        try:
            loop.call_soon_threadsafe(finish, value, error)
        except RuntimeError:
            pass  # Cancelled run already closed its event loop.
    Thread(target=run, daemon=True, name='chatgpt-local-request').start()
    return await future


class ChatGPTAgentModel(OpenAIResponsesModel):
    """Keep SDK tool conversion and Runner execution, replacing only transport.

    No AsyncOpenAI client, API key, backend client, tracing or response logging.
    Non-streaming Runner calls consume the existing local SSE transport.
    """
    def __init__(self, provider, model):
        super().__init__(model=model, openai_client=None)
        self.provider = provider
        self.last_usage = None
        self.diagnostics = []

    def _supports_default_prompt_cache_key(self):
        return False

    def _get_client(self):
        raise RuntimeError('ChatGPT execution does not use an API-key client.')

    async def get_response(self, system_instructions, input, model_settings, tools,
                           output_schema, handoffs, tracing, previous_response_id=None,
                           conversation_id=None, prompt=None):
        # SDK conversion can log prompts in debug mode. Disable model-data logs
        # for this local user-owned provider, including tool serialization.
        from agents import _debug
        _debug.DONT_LOG_MODEL_DATA = True
        kwargs = self._build_response_create_kwargs(
            system_instructions, input, model_settings, tools, output_schema,
            handoffs, stream=False, prompt=prompt)
        payload = {key: value for key, value in kwargs.items()
                   if value is not None and not isinstance(value, (Omit, NotGiven))
                   and not key.startswith('extra_')}
        payload['include'] = sorted(set(payload.get('include', [])) | {'reasoning.encrypted_content'})
        try:
            payload.update(model=self.provider.resolve_model(self.model), store=False, stream=True)
            _, completed, self.last_usage = await _local_call(
                self.provider._send_response, payload, multimodal=False)
            output = completed.get('output') or []
            self.diagnostics.append({
                'tools_sent': len(payload.get('tools', [])),
                'tool_choice': payload.get('tool_choice', 'auto') if isinstance(payload.get('tool_choice', 'auto'), str) else 'named',
                'output_items': len(output),
                'function_calls': sum(item.get('type') == 'function_call' for item in output if isinstance(item, dict)),
                'messages': sum(item.get('type') == 'message' for item in output if isinstance(item, dict)),
                'reasoning_items': sum(item.get('type') == 'reasoning' for item in output if isinstance(item, dict)),
                'stream_counts': dict(self.provider.last_stream_diagnostics),
            })
            # Older Responses servers omit the newer SDK cache-write counter.
            if completed.get('usage'):
                completed['usage'].setdefault('input_tokens_details', {}).setdefault('cache_write_tokens', 0)
            response = Response.model_validate(completed)
            return ModelResponse(output=response.output,
                usage=_response_usage_to_usage(response.usage) if response.usage else Usage(),
                response_id=None, request_id=completed.get('_request_id'))
        except ValidationError:
            self.provider.last_failure = FailureKind.MALFORMED_OUTPUT
            raise StructuredOutputError('ChatGPT returned an invalid agent response.') from None
        except Exception as error:
            self.provider.last_failure = classify_failure(error)
            raise

    async def stream_response(self, *args, **kwargs):
        raise ChatGPTExecutionError(FailureKind.UNSUPPORTED_EXECUTION,
                                    'Streaming agent execution is not supported.')
        yield  # Required async iterator interface; Plan uses Runner.run.
