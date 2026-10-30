"""Explicit Phase 5B adapter, deliberately not wired into production routing."""
import base64
import hashlib
import os
from pathlib import Path

from ai_contracts.reasoning import (ImageAttachment, ReasoningRequest, SCHEMA_VERSION,
                                   canonical_json, task_spec, validate_result)
from lecture_note_pipeline.errors import ReasoningProviderError, StructuredOutputError


class BackendReasoningProvider:
    provider_name = 'copilot_backend'

    def __init__(self, client=None):
        if client is None:
            from .backend_client import BackendClient
            from .backend_storage import WindowsBackendCredentialStore
            token = WindowsBackendCredentialStore().load()
            if not token:
                raise ReasoningProviderError('Connect this device to University Copilot before using backend reasoning.')
            client = BackendClient(token=token)
        self.client = client

    def request(self, **kwargs):
        return self._request(images=[], **kwargs)

    def request_visual(self, *, image_path, **kwargs):
        try:
            path = Path(image_path)
            if path.stat().st_size > 1024 * 1024 or path.suffix.casefold() not in {'.png', '.jpg', '.jpeg'}:
                raise ValueError()
            image = ImageAttachment(media_type='image/png' if path.suffix.casefold() == '.png' else 'image/jpeg',
                                    data_base64=base64.b64encode(path.read_bytes()).decode('ascii'))
        except Exception:
            raise ReasoningProviderError('Choose a PNG/JPEG image no larger than 1 MiB for backend reasoning.') from None
        return self._request(images=[image], **kwargs)

    def _request(self, *, model, effort, instructions, payload, schema_name, schema,
                 result_model, error_type, images):
        try:
            spec = task_spec(schema_name)
            if (instructions != spec.instructions or canonical_json(schema) != canonical_json(spec.result_model.model_json_schema())
                    or canonical_json(result_model.model_json_schema()) != canonical_json(schema)
                    or bool(images) != spec.visual):
                raise ValueError()
            normalized = spec.input_model.model_validate(payload).model_dump(mode='json')
            parameters = {'task_type': schema_name, 'schema_version': SCHEMA_VERSION,
                          'structured_input': normalized, 'expected_model': model, 'effort': effort,
                          'images': [image.model_dump() for image in images]}
            key = 'reasoning:' + hashlib.sha256(canonical_json(parameters).encode()).hexdigest()
            body = ReasoningRequest(idempotency_key=key, **parameters).model_dump(mode='json')
        except Exception:
            raise error_type('Unsupported backend reasoning task, prompt, schema, or input contract.') from None
        try:
            response = self.client.submit_reasoning(body, visual=spec.visual)
        except Exception as error:
            code = getattr(error, 'status_code', None)
            messages = {402: 'Insufficient Copilot Credits for reasoning.',
                        503: 'Backend reasoning is unavailable. Check server capability configuration.',
                        409: 'Backend reasoning idempotency conflict. Check the effective request.'}
            raise error_type(messages.get(code, 'Backend reasoning request failed. No local API fallback was made.')) from None
        if response.get('status') != 'completed' or not isinstance(response.get('result'), dict):
            category = (response.get('reasoning') or {}).get('failure_category')
            if category == 'invalid_structured_output':
                raise StructuredOutputError('Backend reasoning output was invalid; reported provider usage may have been charged.')
            raise error_type('Backend reasoning did not return a completed retained result. Inspect the job before retrying.')
        try:
            checked = validate_result(spec, canonical_json(response['result']), normalized)
            result = result_model.model_validate(checked)
            metadata = response.get('reasoning') or {}
            usage = dict(metadata.get('usage') or {})
            usage.update(provider=self.provider_name, model=metadata.get('model'),
                         backend_job_id=response['id'], pricing=metadata.get('pricing'),
                         latency_s=(metadata.get('latency_ms') or 0) / 1000,
                         multimodal=spec.visual, request_count=1, fallback_used=False)
            return result, usage
        except Exception:
            raise StructuredOutputError('The backend returned an invalid structured reasoning result.') from None

    def close(self):
        self.client.close()


def backend_reasoning_enabled():
    return (os.getenv('UNIVERSITY_COPILOT_BUILD_MODE', 'development').casefold() == 'development'
            and os.getenv('UNIVERSITY_COPILOT_BACKEND_REASONING_ENABLED', '').casefold() in {'1', 'true', 'yes'})


def backend_reasoning_for_development():
    if not backend_reasoning_enabled():
        raise ReasoningProviderError('Backend reasoning development mode requires explicit opt-in.')
    return BackendReasoningProvider()
