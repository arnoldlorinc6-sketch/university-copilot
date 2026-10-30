"""Small synchronous HTTP boundary for the optional Copilot backend.

Callers run these methods in a worker thread. Exceptions contain only stable,
sanitized messages and never request headers, tokens, or raw response bodies.
"""
from __future__ import annotations

import requests

from .backend_config import BackendClientConfig


class BackendClientError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None):
        self.status_code = status_code
        super().__init__(message)


class BackendClient:
    def __init__(self, config=None, token=None, session=None):
        self.config = config or BackendClientConfig.from_env()
        self.token = token
        self.session = session or requests.Session()

    def _request(self, method: str, path: str, *, authenticated=False, json=None,
                 data=None, files=None, timeout=None):
        headers = {"Accept": "application/json"}
        if authenticated:
            if not self.token:
                raise BackendClientError("This device is not connected to University Copilot.")
            headers["Authorization"] = "Bearer " + self.token
        try:
            response = self.session.request(method, self.config.base_url + path, headers=headers,
                                            json=json, data=data, files=files,
                                            timeout=timeout or self.config.timeout_seconds)
        except requests.RequestException:
            raise BackendClientError("The University Copilot backend is unavailable.") from None
        if response.status_code == 401:
            from .backend_capabilities import forget_identity
            forget_identity(self.config.base_url, self.token)
            raise BackendClientError("The backend device connection is no longer valid.", status_code=401)
        if response.status_code == 402:
            raise BackendClientError("Insufficient Copilot Credits.", status_code=402)
        if response.status_code == 503:
            message = 'Backend reasoning is unavailable.' if path.startswith('/reasoning/') else 'Backend transcription is unavailable.'
            raise BackendClientError(message, status_code=503)
        if response.status_code >= 400:
            raise BackendClientError("The backend could not complete the request.",
                                     status_code=response.status_code)
        try:
            value = response.json()
        except (ValueError, TypeError):
            raise BackendClientError("The backend returned an invalid response.") from None
        if not isinstance(value, (dict, list)):
            raise BackendClientError("The backend returned an invalid response.")
        return value

    def health(self):
        value = self._request("GET", "/health")
        from .backend_capabilities import record_health
        record_health(self.config.base_url, value)
        return value

    def activate_device(self, invite_code: str, device_label: str | None = None):
        return self._request("POST", "/activate-device", json={
            "invite_code": invite_code, "device_label": device_label or None,
        })

    def me(self):
        value = self._request("GET", "/me", authenticated=True)
        from .backend_capabilities import record_identity
        record_identity(self.config.base_url, self.token)
        return value

    def submit_reasoning(self, body, *, visual=False):
        return self._request('POST', '/reasoning/visual' if visual else '/reasoning/text',
                             authenticated=True, json=body,
                             timeout=max(self.config.timeout_seconds, 180.0))

    def refresh_capabilities(self):
        self.me()
        self.health()
        from .backend_capabilities import cached_capabilities
        return cached_capabilities(self.config.base_url, self.token)

    def create_connection_test(self):
        return self._request("POST", "/jobs", authenticated=True,
                             json={"type": "connection_test"})

    def get_job(self, job_id: str):
        return self._request("GET", "/jobs/" + job_id, authenticated=True)

    def submit_transcription(self, audio_path, *, idempotency_key: str,
                             language: str | None = None, prompt: str | None = None):
        with open(audio_path, "rb") as stream:
            return self._request(
                "POST", "/transcriptions", authenticated=True,
                data={"idempotency_key": idempotency_key,
                      "language": language or "", "prompt": prompt or ""},
                files={"file": (getattr(audio_path, "name", None) or str(audio_path),
                                stream, "audio/mpeg")},
                timeout=max(self.config.timeout_seconds, 180.0),
            )

    def credit_balance(self):
        return self._request("GET", "/credits/balance", authenticated=True)

    def credit_ledger(self, *, offset=0, limit=20):
        return self._request("GET", f"/credits/ledger?offset={int(offset)}&limit={int(limit)}",
                             authenticated=True)

    def close(self):
        close = getattr(self.session, "close", None)
        if close:
            close()
