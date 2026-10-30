"""Small reasoning-provider boundary for structured Sol requests."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import time
from typing import Any, Protocol
import warnings

import requests
from pydantic import ValidationError
from ai_contracts.capabilities import ProviderCapability
from ai_contracts.execution import ExecutionStatus, FailureKind

from .api import OpenAIStructuredAdapter
from .chatgpt_auth import ChatGPTPlanAuth, RESOURCE
from .errors import (APIRateLimitError, AlignmentError, NoteExtractionError,
                     ReasoningProviderError, StructuredOutputError, PlanAuthenticationError)


def classify_failure(error):
    if isinstance(error, requests.Timeout):
        return FailureKind.TIMEOUT
    if isinstance(error, requests.ConnectionError):
        return FailureKind.TEMPORARILY_UNAVAILABLE
    if isinstance(error, PlanAuthenticationError):
        return FailureKind.AUTHENTICATION_REQUIRED
    if isinstance(error, APIRateLimitError):
        return FailureKind.USAGE_EXHAUSTED
    if isinstance(error, StructuredOutputError):
        return FailureKind.MALFORMED_OUTPUT
    return getattr(error, 'failure_kind', FailureKind.UNKNOWN)


class ChatGPTExecutionError(ReasoningProviderError):
    def __init__(self, kind, message):
        super().__init__(message)
        self.failure_kind = kind


class ReasoningProvider(Protocol):
    provider_name: str
    def request(self, **kwargs): ...
    def request_visual(self, **kwargs): ...


def parse_model_catalog(payload: dict[str, Any]) -> list[str]:
    items = payload.get("models")
    if isinstance(items, list):
        values = [item.get("slug") for item in items if isinstance(item, dict)
                  and item.get("visibility", "list") == "list"]
        values = [item for item in values if isinstance(item, str) and item]
        if values:
            return values
    items = payload.get("data")
    if isinstance(items, list):
        values = [item.get("id") for item in items if isinstance(item, dict)]
        values = [item for item in values if isinstance(item, str) and item]
        if values:
            return sorted(values)
    raise ReasoningProviderError("OpenAI returned no usable model catalog.")


def parse_sse(lines, *, diagnostics=None) -> tuple[str, dict[str, Any]]:
    parts: list[str] = []
    completed = None
    finished_items: dict[int, dict[str, Any]] = {}
    for raw in lines:
        if not raw:
            continue
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            continue
        try:
            event = json.loads(data)
        except json.JSONDecodeError:
            continue
        kind = event.get("type")
        if diagnostics is not None:
            # Fixed counters only: never retain event bodies, arguments or text.
            if kind in {'response.output_item.added', 'response.output_item.done',
                        'response.function_call_arguments.delta',
                        'response.function_call_arguments.done', 'response.output_text.delta',
                        'response.completed'}:
                diagnostics[kind] = diagnostics.get(kind, 0) + 1
            if kind in {'response.output_item.added', 'response.output_item.done'}:
                item_type = (event.get('item') or {}).get('type')
                if item_type in {'function_call', 'message', 'reasoning'}:
                    key = kind + ':' + item_type
                    diagnostics[key] = diagnostics.get(key, 0) + 1
        if kind == "response.output_text.delta" and isinstance(event.get("delta"), str):
            parts.append(event["delta"])
        elif kind == 'response.output_item.done' and isinstance(event.get('item'), dict):
            # Some plan-backed streams omit output from the terminal envelope.
            # Only finalized items are safe to replay; added items/deltas may
            # still contain incomplete function arguments or reasoning content.
            index = event.get('output_index')
            if type(index) is not int or index < 0:
                index = len(finished_items)
            finished_items[index] = event['item']
        elif kind == "response.failed":
            error = (event.get("response") or {}).get("error") or {}
            code = error.get("code") if isinstance(error, dict) else None
            kind = {'insufficient_quota': FailureKind.USAGE_EXHAUSTED,
                    'rate_limit_exceeded': FailureKind.USAGE_EXHAUSTED,
                    'invalid_api_key': FailureKind.AUTHENTICATION_REQUIRED,
                    'permission_denied': FailureKind.ACCOUNT_INELIGIBLE}.get(code, FailureKind.UNKNOWN)
            raise ChatGPTExecutionError(kind, 'ChatGPT-plan inference failed.')
        elif kind == "response.incomplete":
            raise ChatGPTExecutionError(FailureKind.TEMPORARILY_UNAVAILABLE,
                                       'ChatGPT-plan inference was incomplete.')
        elif kind == "response.completed" and isinstance(event.get("response"), dict):
            completed = event["response"]
    if completed is None:
        raise ReasoningProviderError("ChatGPT-plan stream ended before response.completed.")
    if not completed.get('output') and finished_items:
        completed = dict(completed)
        completed['output'] = [finished_items[index] for index in sorted(finished_items)]
    return "".join(parts).strip(), completed


def _usage(response: dict[str, Any], latency: float, *, multimodal: bool) -> dict[str, Any]:
    raw = response.get("usage") or {}
    details = raw.get("output_tokens_details") or {}
    return {"input_tokens": int(raw.get("input_tokens", 0) or 0),
            "output_tokens": int(raw.get("output_tokens", 0) or 0),
            "reasoning_tokens": int(details.get("reasoning_tokens", 0) or 0),
            "total_tokens": int(raw.get("total_tokens", 0) or 0),
            "cached_input_tokens": int((raw.get('input_tokens_details') or {}).get('cached_tokens', 0) or 0),
            "request_id": response.get('_request_id') or response.get('id'),
            "billing_domain": "chatgpt_plan",
            "latency_s": float(latency), "multimodal": bool(multimodal),
            "provider": "chatgpt_plan", "model": str(response.get("model") or "")}


class ChatGPTPlanProvider:
    provider_name = "chatgpt_plan"
    billing_domain = 'chatgpt_plan'
    execution_surfaces = frozenset({'structured_reasoning', 'agent_session'})

    def __init__(self, *, auth: ChatGPTPlanAuth | None = None, session=None,
                 connect_timeout: float = 20, read_timeout: float = 600, max_retries: int = 2):
        self._auth = auth
        self._session = session
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.max_retries = max_retries
        self._models: list[str] | None = None
        self.last_failure = None
        self.last_usage = None
        self.last_stream_diagnostics = {}

    @property
    def auth(self):
        if self._auth is None:
            self._auth = ChatGPTPlanAuth()
        return self._auth

    @property
    def session(self):
        if self._session is None:
            self._session = requests.Session()
        return self._session

    def supports(self, capability):
        return capability in {ProviderCapability.STRUCTURED_TEXT_REASONING,
                              ProviderCapability.STRUCTURED_VISUAL_REASONING}

    def status(self):
        # Static inspection only: never refresh or open an OAuth browser here.
        try:
            from .chatgpt_auth import REQUIRED_SCOPE, WindowsCredentialStore
            credentials = (self._auth.store if self._auth is not None else WindowsCredentialStore()).load()
            if credentials is None:
                return ExecutionStatus('disconnected')
            if REQUIRED_SCOPE not in credentials.scopes:
                return ExecutionStatus('reauthentication_required', FailureKind.AUTHENTICATION_REQUIRED)
            now = self._auth.clock() if self._auth is not None else time.time()
            if credentials.expires_at <= now + 60:
                return (ExecutionStatus('expired_refreshable') if credentials.refresh_token else
                        ExecutionStatus('reauthentication_required', FailureKind.AUTHENTICATION_REQUIRED))
            if self.last_failure:
                return ExecutionStatus(self.last_failure.value, self.last_failure)
            return ExecutionStatus('connected')
        except Exception:
            return ExecutionStatus('disconnected')

    def agent_model(self, model):
        from .chatgpt_agent import ChatGPTAgentModel
        return ChatGPTAgentModel(self, model)

    def models(self) -> list[str]:
        if self._models is not None:
            return self._models
        token = self.auth.access_token()
        try:
            response = self.session.get(f"{RESOURCE}/models",
                headers={"Authorization": f"Bearer {token}"}, timeout=(self.connect_timeout, 30))
            if not response.ok:
                kind = {401: FailureKind.AUTHENTICATION_REQUIRED,
                        403: FailureKind.ACCOUNT_INELIGIBLE}.get(response.status_code,
                        FailureKind.TEMPORARILY_UNAVAILABLE)
                raise ChatGPTExecutionError(kind, "The ChatGPT-plan model catalog is unavailable.")
            self._models = parse_model_catalog(response.json())
            return self._models
        except ReasoningProviderError:
            raise
        except Exception:
            raise ReasoningProviderError("The ChatGPT-plan model catalog is unavailable.") from None

    def resolve_model(self, configured: str | None) -> str:
        available = self.models()
        choice = configured or "gpt-5.6-sol"
        if choice not in available:
            raise ChatGPTExecutionError(FailureKind.UNSUPPORTED_EXECUTION,
                f"Configured reasoning model {choice!r} is not available to this ChatGPT account."
            )
        return choice

    def _send_response(self, payload: dict[str, Any], *, multimodal: bool):
        transient = {408, 429, 500, 502, 503, 504}
        for attempt in range(self.max_retries + 1):
            token = self.auth.access_token()
            started = time.perf_counter()
            try:
                response = self.session.post(f"{RESOURCE}/responses",
                    headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                    json=payload, stream=True, timeout=(self.connect_timeout, self.read_timeout))
                if response.status_code in transient and attempt < self.max_retries:
                    response.close()
                    time.sleep(min(2 ** attempt, 4))
                    continue
                if response.status_code == 429:
                    response.close()
                    raise APIRateLimitError("ChatGPT plan usage is temporarily rate limited. Retry later.")
                if not response.ok:
                    kind = ({401: FailureKind.AUTHENTICATION_REQUIRED,
                             403: FailureKind.ACCOUNT_INELIGIBLE,
                             400: FailureKind.UNSUPPORTED_EXECUTION,
                             404: FailureKind.UNSUPPORTED_EXECUTION}.get(response.status_code,
                             FailureKind.TEMPORARILY_UNAVAILABLE if response.status_code >= 500 else FailureKind.UNKNOWN))
                    response.close()
                    raise ChatGPTExecutionError(kind,
                        f"ChatGPT-plan request failed with HTTP {response.status_code}."
                    )
                with response:
                    self.last_stream_diagnostics = {}
                    text, completed = parse_sse(response.iter_lines(), diagnostics=self.last_stream_diagnostics)
                completed['_request_id'] = getattr(response, 'headers', {}).get('x-request-id')
                self.last_failure = None
                self.last_usage = _usage(completed, time.perf_counter() - started, multimodal=multimodal)
                return text, completed, self.last_usage
            except (APIRateLimitError, ReasoningProviderError):
                raise
            except (requests.Timeout, requests.ConnectionError) as error:
                if attempt >= self.max_retries:
                    raise ChatGPTExecutionError(classify_failure(error), "ChatGPT-plan connection failed after bounded retries.") from None
                time.sleep(min(2 ** attempt, 4))
        raise ReasoningProviderError("ChatGPT-plan request failed.")

    def _send(self, payload, *, multimodal):
        try:
            text, _, usage = self._send_response(payload, multimodal=multimodal)
            return text, usage
        except Exception as error:
            self.last_failure = classify_failure(error)
            raise

    def _request(self, *, model, effort, instructions, content, schema_name, schema,
                 result_model, error_type, multimodal):
        try:
            resolved = self.resolve_model(model)
        except Exception as error:
            self.last_failure = classify_failure(error)
            raise
        payload = {"model": resolved, "reasoning": {"effort": effort},
            "instructions": instructions, "input": [{"role": "user", "content": content}],
            "text": {"format": {"type": "json_schema", "name": schema_name,
                                  "strict": True, "schema": schema}},
            "store": False, "stream": True}
        try:
            raw, usage = self._send(payload, multimodal=multimodal)
            return result_model.model_validate_json(raw), usage
        except (ValidationError, json.JSONDecodeError, ValueError, TypeError):
            self.last_failure = FailureKind.MALFORMED_OUTPUT
            raise StructuredOutputError("The model returned malformed structured output; this stage was not saved.") from None
        except (StructuredOutputError, APIRateLimitError, ReasoningProviderError):
            raise
        except Exception:
            raise error_type("ChatGPT-plan processing failed. Completed earlier stages were preserved.") from None

    def request(self, *, payload, **kwargs):
        return self._request(content=json.dumps(payload, ensure_ascii=False), multimodal=False,
                             **kwargs)

    def request_visual(self, *, payload, image_path, **kwargs):
        encoded = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        content = [{"type": "input_text", "text": json.dumps(payload, ensure_ascii=False)},
                   {"type": "input_image", "image_url": f"data:image/png;base64,{encoded}"}]
        return self._request(content=content, multimodal=True, **kwargs)


class OpenAIAPIProvider(OpenAIStructuredAdapter):
    provider_name = "openai_api"


class ExplicitFallbackProvider:
    provider_name = "chatgpt_plan_with_openai_api_fallback"

    def __init__(self, primary, fallback):
        self.primary, self.fallback = primary, fallback

    def _call(self, method, kwargs):
        try:
            return getattr(self.primary, method)(**kwargs)
        except (ReasoningProviderError, APIRateLimitError) as error:
            warnings.warn(f"ChatGPT-plan reasoning failed; using explicitly enabled paid API fallback: {error}",
                          RuntimeWarning, stacklevel=3)
            value, usage = getattr(self.fallback, method)(**kwargs)
            usage = dict(usage)
            usage.update({"provider": "openai_api_fallback", "fallback_used": True})
            return value, usage

    def request(self, **kwargs):
        return self._call("request", kwargs)

    def request_visual(self, **kwargs):
        return self._call("request_visual", kwargs)


def build_development_reasoning_provider(config):
    if config.provider == 'openai_api' or config.allow_api_fallback:
        if (os.getenv('UNIVERSITY_COPILOT_BUILD_MODE', 'development').casefold() != 'development'
                or os.getenv('UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING', '').casefold() not in {'1', 'true', 'yes'}):
            raise ReasoningProviderError(
                'Direct API reasoning requires explicit development compatibility opt-in. '
                'Backend reasoning is available through its separate opt-in adapter.')
    if config.provider == "openai_api":
        return OpenAIAPIProvider()
    primary = ChatGPTPlanProvider(connect_timeout=config.connect_timeout_s,
        read_timeout=config.read_timeout_s, max_retries=config.max_retries)
    if config.allow_api_fallback:
        return ExplicitFallbackProvider(primary, OpenAIAPIProvider())
    return primary


def build_reasoning_provider(config):
    # Normal product execution always uses the router. Historical selectors
    # remain in a separately named, explicitly development-only factory.
    from ai_runtime.execution import RoutedReasoning
    return RoutedReasoning()


def provider_name(provider) -> str:
    return str(getattr(provider, "provider_name", "test_adapter"))
