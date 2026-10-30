"""One Responses call, server-controlled model/schema, no SDK automatic retries."""
import base64
from dataclasses import dataclass

from ai_contracts.reasoning import canonical_json
from .ai_jobs import ProviderOutcomeUnknown, ProviderRejected


@dataclass(frozen=True)
class ProviderReasoningResult:
    text: str
    usage: dict | None
    request_id: str | None = None
    status: str = 'completed'
    model: str | None = None


class OpenAIReasoningProvider:
    def __init__(self, *, api_key, timeout):
        from openai import OpenAI
        self.client = OpenAI(api_key=api_key, timeout=timeout, max_retries=0)

    def close(self):
        self.client.close()

    def execute(self, *, spec, payload, images, model, effort, max_output_tokens):
        content = [{'type': 'input_text', 'text': canonical_json(payload)}]
        for media_type, data in images:
            content.append({'type': 'input_image', 'image_url': 'data:' + media_type + ';base64,'
                            + base64.b64encode(data).decode('ascii'), 'detail': 'high'})
        try:
            response = self.client.responses.create(
                model=model, instructions=spec.instructions,
                input=[{'role': 'user', 'content': content}],
                reasoning={'effort': effort}, max_output_tokens=max_output_tokens,
                store=False, text={'format': {'type': 'json_schema', 'name': spec.task_type,
                                            'strict': True, 'schema': spec.result_model.model_json_schema()}})
        except Exception as error:
            if getattr(error, 'status_code', None) in {400, 401, 403, 404, 413, 422, 429}:
                raise ProviderRejected('Provider rejected reasoning before useful work.') from None
            raise ProviderOutcomeUnknown('Reasoning provider outcome is unknown.') from None
        raw = getattr(response, 'usage', None)
        if hasattr(raw, 'model_dump'):
            raw = raw.model_dump(exclude_none=True)
        usage = None
        if isinstance(raw, dict):
            usage = {k: raw.get(k) for k in ('input_tokens', 'output_tokens', 'total_tokens')}
            inputs, outputs = raw.get('input_tokens_details') or {}, raw.get('output_tokens_details') or {}
            usage.update(cached_input_tokens=inputs.get('cached_tokens', 0),
                         reasoning_tokens=outputs.get('reasoning_tokens', 0),
                         image_tokens=inputs.get('image_tokens'))
        return ProviderReasoningResult(getattr(response, 'output_text', '') or '', usage,
                                       getattr(response, '_request_id', None) or getattr(response, 'id', None),
                                       getattr(response, 'status', 'unknown'),
                                       getattr(response, 'model', None))
