"""Small reasoning-provider boundary for structured Sol requests."""

from __future__ import annotations

import base64
import json
from pathlib import Path
import time
from typing import Any, Protocol
import warnings

import requests
from pydantic import ValidationError

from .api import OpenAIStructuredAdapter
from .chatgpt_auth import ChatGPTPlanAuth, RESOURCE
from .errors import (APIRateLimitError, AlignmentError, NoteExtractionError,
                     ReasoningProviderError, StructuredOutputError)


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


def parse_sse(lines) -> tuple[str, dict[str, Any]]:
    parts: list[str] = []
    completed = None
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
        if kind == "response.output_text.delta" and isinstance(event.get("delta"), str):
            parts.append(event["delta"])
        elif kind == "response.failed":
            error = (event.get("response") or {}).get("error") or {}
            code = error.get("code") if isinstance(error, dict) else None
            raise ReasoningProviderError(f"ChatGPT-plan inference failed ({code or 'unknown_error'}).")
        elif kind == "response.incomplete":
            reason = ((event.get("response") or {}).get("incomplete_details") or {}).get("reason")
            raise ReasoningProviderError(f"ChatGPT-plan inference was incomplete ({reason or 'unknown_reason'}).")
        elif kind == "response.completed" and isinstance(event.get("response"), dict):
            completed = event["response"]
    if completed is None:
        raise ReasoningProviderError("ChatGPT-plan stream ended before response.completed.")
    return "".join(parts).strip(), completed


def _usage(response: dict[str, Any], latency: float, *, multimodal: bool) -> dict[str, Any]:
    raw = response.get("usage") or {}
    details = raw.get("output_tokens_details") or {}
    return {"input_tokens": int(raw.get("input_tokens", 0) or 0),
            "output_tokens": int(raw.get("output_tokens", 0) or 0),
            "reasoning_tokens": int(details.get("reasoning_tokens", 0) or 0),
            "total_tokens": int(raw.get("total_tokens", 0) or 0),
            "latency_s": float(latency), "multimodal": bool(multimodal),
            "provider": "chatgpt_plan", "model": str(response.get("model") or "")}


class ChatGPTPlanProvider:
    provider_name = "chatgpt_plan"

    def __init__(self, *, auth: ChatGPTPlanAuth | None = None, session=None,
                 connect_timeout: float = 20, read_timeout: float = 600, max_retries: int = 2):
        self.auth = auth or ChatGPTPlanAuth()
        self.session = session or requests.Session()
        self.connect_timeout = connect_timeout
        self.read_timeout = read_timeout
        self.max_retries = max_retries
        self._models: list[str] | None = None

    def models(self) -> list[str]:
        if self._models is not None:
            return self._models
        token = self.auth.access_token()
        try:
            response = self.session.get(f"{RESOURCE}/models",
                headers={"Authorization": f"Bearer {token}"}, timeout=(self.connect_timeout, 30))
            if not response.ok:
                raise ReasoningProviderError("The ChatGPT-plan model catalog is unavailable.")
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
            raise ReasoningProviderError(
                f"Configured reasoning model {choice!r} is not available to this ChatGPT account."
            )
        return choice

    def _send(self, payload: dict[str, Any], *, multimodal: bool) -> tuple[str, dict[str, Any]]:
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
                    raise APIRateLimitError("ChatGPT plan usage is temporarily rate limited. Retry later.")
                if not response.ok:
                    raise ReasoningProviderError(
                        f"ChatGPT-plan request failed with HTTP {response.status_code}."
                    )
                with response:
                    text, completed = parse_sse(response.iter_lines())
                return text, _usage(completed, time.perf_counter() - started,
                                    multimodal=multimodal)
            except (APIRateLimitError, ReasoningProviderError):
                raise
            except (requests.Timeout, requests.ConnectionError):
                if attempt >= self.max_retries:
                    raise ReasoningProviderError("ChatGPT-plan request timed out after bounded retries.") from None
                time.sleep(min(2 ** attempt, 4))
        raise ReasoningProviderError("ChatGPT-plan request failed.")

    def _request(self, *, model, effort, instructions, content, schema_name, schema,
                 result_model, error_type, multimodal):
        resolved = self.resolve_model(model)
        payload = {"model": resolved, "reasoning": {"effort": effort},
            "instructions": instructions, "input": [{"role": "user", "content": content}],
            "text": {"format": {"type": "json_schema", "name": schema_name,
                                  "strict": True, "schema": schema}},
            "store": False, "stream": True}
        try:
            raw, usage = self._send(payload, multimodal=multimodal)
            return result_model.model_validate_json(raw), usage
        except (ValidationError, json.JSONDecodeError, ValueError, TypeError):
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


def build_reasoning_provider(config):
    if config.provider == "openai_api":
        return OpenAIAPIProvider()
    primary = ChatGPTPlanProvider(connect_timeout=config.connect_timeout_s,
        read_timeout=config.read_timeout_s, max_retries=config.max_retries)
    if config.allow_api_fallback:
        return ExplicitFallbackProvider(primary, OpenAIAPIProvider())
    return primary


def provider_name(provider) -> str:
    return str(getattr(provider, "provider_name", "test_adapter"))
