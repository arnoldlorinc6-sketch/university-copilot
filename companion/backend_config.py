from __future__ import annotations

from dataclasses import dataclass
import os
from urllib.parse import urlparse


DEFAULT_BACKEND_URL = "http://127.0.0.1:8000"


@dataclass(frozen=True)
class BackendClientConfig:
    base_url: str = DEFAULT_BACKEND_URL
    timeout_seconds: float = 8.0

    @classmethod
    def from_env(cls):
        base_url = os.getenv("UNIVERSITY_COPILOT_BACKEND_URL", DEFAULT_BACKEND_URL).rstrip("/")
        parsed = urlparse(base_url)
        loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("UNIVERSITY_COPILOT_BACKEND_URL must be an HTTP(S) URL")
        if parsed.scheme != "https" and not loopback:
            raise ValueError("A hosted University Copilot backend must use HTTPS")
        timeout = float(os.getenv("UNIVERSITY_COPILOT_BACKEND_TIMEOUT", "8"))
        if timeout <= 0:
            raise ValueError("UNIVERSITY_COPILOT_BACKEND_TIMEOUT must be positive")
        return cls(base_url=base_url, timeout_seconds=timeout)
