"""Short-lived, in-memory capability observations. Rendering never makes HTTP calls."""
import hashlib
import time
from threading import Lock

from ai_contracts.capabilities import ProviderCapability

_lock = Lock()
_identities = {}
_health = {}
TTL_SECONDS = 300


def _key(url, token):
    return url.rstrip('/'), hashlib.sha256((token or '').encode()).hexdigest()


def record_identity(url, token):
    with _lock:
        _identities[_key(url, token)] = time.monotonic()


def record_health(url, value):
    raw = value.get('capabilities') or {}
    if not isinstance(raw, dict):
        raw = {}
    capabilities = {cap.value: raw.get(cap.value) is True for cap in ProviderCapability}
    # Compatibility with the Phase 5A health response.
    capabilities[ProviderCapability.AUDIO_TRANSCRIPTION.value] = value.get('transcription_available') is True
    with _lock:
        _health[url.rstrip('/')] = (time.monotonic(), capabilities)


def forget_identity(url, token):
    with _lock:
        _identities.pop(_key(url, token), None)


def cached_capabilities(url, token):
    if not token:
        return {}
    now = time.monotonic()
    with _lock:
        identity = _identities.get(_key(url, token))
        health = _health.get(url.rstrip('/'))
        if identity is None or now - identity > TTL_SECONDS or health is None or now - health[0] > TTL_SECONDS:
            return {}
        return dict(health[1])
