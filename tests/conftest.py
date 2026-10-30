"""Phase 5B checks must not escape their fake provider or in-process transport."""
import pytest


@pytest.fixture(autouse=True)
def reasoning_no_external_http(request, monkeypatch, tmp_path):
    if not any(phase in request.module.__name__ for phase in ('phase5b', 'phase6', 'phase7')):
        return
    def forbidden(*args, **kwargs):
        raise AssertionError('External HTTP is forbidden in Phase 5B offline tests')
    import httpx
    import requests
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', forbidden)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', forbidden)
    monkeypatch.setattr(requests.Session, 'request', forbidden)
    from companion.ai.settings import AISettingsStore
    original_init = AISettingsStore.__init__
    def isolated_settings(self, path=None):
        original_init(self, path if path is not None else tmp_path / 'ai-preferences.json')
    monkeypatch.setattr(AISettingsStore, '__init__', isolated_settings)
    monkeypatch.setattr('lecture_note_pipeline.chatgpt_auth.WindowsCredentialStore.load', lambda self: None)
    monkeypatch.setattr('companion.backend_storage.WindowsBackendCredentialStore.load', lambda self: None)
