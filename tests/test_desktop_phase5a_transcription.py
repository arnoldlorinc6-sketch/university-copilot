from pathlib import Path

import pytest

from companion.backend_transcription import (BackendTranscriber,
                                                          direct_transcription_enabled)
from lecture_note_pipeline.errors import TranscriptionError
from companion.backend_client import BackendClientError


class FakeClient:
    def __init__(self, value=None, error=None):
        self.value, self.error, self.calls = value, error, []

    def submit_transcription(self, path, **kwargs):
        self.calls.append((path, kwargs))
        if self.error:
            raise self.error
        return self.value


def test_backend_adapter_preserves_pipeline_contract_and_content_idempotency(tmp_path):
    audio = tmp_path / "chunk.mp3"
    audio.write_bytes(b"audio")
    client = FakeClient({"id": "job-1", "status": "completed", "result": {"text": "hello"},
                         "transcription": {"usage": {"total_tokens": 2}, "pricing": {"actual_credits": 1}}})
    adapter = BackendTranscriber(client)
    text, usage = adapter.transcribe(audio, "gpt-transcribe", "hu", "terms")
    assert text == "hello" and usage["backend_job_id"] == "job-1"
    first = client.calls[0][1]["idempotency_key"]
    renamed = tmp_path / "renamed.mp3"
    renamed.write_bytes(audio.read_bytes())
    assert adapter.idempotency_key(renamed, "gpt-transcribe", "hu", "terms") == first


def test_backend_adapter_sanitizes_client_failure(tmp_path):
    audio = tmp_path / "chunk.mp3"
    audio.write_bytes(b"audio")
    with pytest.raises(TranscriptionError, match="Backend transcription failed") as caught:
        BackendTranscriber(FakeClient(error=RuntimeError("token=secret"))).transcribe(
            audio, "model", "hu", "prompt")
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize(("status", "message"), [
    (402, "Insufficient Copilot Credits"),
    (503, "Backend transcription is unavailable"),
])
def test_backend_adapter_surfaces_actionable_backend_state(tmp_path, status, message):
    audio = tmp_path / "chunk.mp3"
    audio.write_bytes(b"audio")
    error = BackendClientError("sanitized", status_code=status)
    with pytest.raises(TranscriptionError, match=message):
        BackendTranscriber(FakeClient(error=error)).transcribe(audio, "model", "hu", "prompt")


def test_direct_compatibility_requires_development_and_honors_switch(monkeypatch):
    monkeypatch.setenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", "1")
    monkeypatch.setenv("UNIVERSITY_COPILOT_BUILD_MODE", "pilot")
    assert not direct_transcription_enabled()
    monkeypatch.setenv("UNIVERSITY_COPILOT_BUILD_MODE", "development")
    assert direct_transcription_enabled()


def test_existing_development_workflow_does_not_require_new_switch(monkeypatch):
    monkeypatch.delenv("UNIVERSITY_COPILOT_BUILD_MODE", raising=False)
    monkeypatch.delenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", raising=False)
    monkeypatch.delenv("UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED", raising=False)
    assert direct_transcription_enabled()
    monkeypatch.setenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", "0")
    assert not direct_transcription_enabled()


@pytest.mark.parametrize("mode", ["pilot", "production"])
def test_local_default_never_enables_direct_transcription_in_pilot(monkeypatch, mode):
    monkeypatch.setenv("UNIVERSITY_COPILOT_BUILD_MODE", mode)
    monkeypatch.delenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", raising=False)
    assert not direct_transcription_enabled()


def test_backend_selection_never_falls_back_to_local_api(monkeypatch):
    from unittest.mock import patch
    from companion.backend_transcription import configured_development_transcriber as configured_transcriber
    monkeypatch.setenv("UNIVERSITY_COPILOT_BUILD_MODE", "development")
    monkeypatch.setenv("UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED", "1")
    monkeypatch.setenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", "1")
    assert not direct_transcription_enabled()
    with patch("companion.backend_storage.WindowsBackendCredentialStore.load", return_value=None), \
         patch("lecture_note_pipeline.api.OpenAITranscriber", side_effect=AssertionError("No fallback")):
        with pytest.raises(TranscriptionError, match="Connect this device"):
            configured_transcriber()


def test_local_adapter_loads_existing_configuration_only_when_selected(monkeypatch):
    from unittest.mock import patch
    from companion.backend_transcription import configured_development_transcriber as configured_transcriber
    monkeypatch.setenv("UNIVERSITY_COPILOT_BUILD_MODE", "development")
    monkeypatch.delenv("UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED", raising=False)
    monkeypatch.delenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", raising=False)
    with patch("dotenv.load_dotenv") as load, \
         patch("lecture_note_pipeline.api.OpenAITranscriber") as factory:
        assert configured_transcriber() is factory.return_value
    load.assert_called_once_with(Path(__file__).resolve().parents[1] / '.env', override=False)


def test_availability_recognizes_existing_local_api_and_chatgpt(monkeypatch):
    from unittest.mock import patch
    from companion.ai import AIAvailability, FeatureCapability
    monkeypatch.setenv("UNIVERSITY_COPILOT_BUILD_MODE", "development")
    monkeypatch.delenv("UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED", raising=False)
    monkeypatch.delenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", raising=False)
    with patch("companion.ai.availability._local_openai_key_present", return_value=True), \
         patch("companion.ai.availability._chatgpt_credentials_present", return_value=True), \
         patch("companion.ai.availability._plan_api_configured", return_value=False):
        from companion.ai.availability import _detect_development_registry
        state = AIAvailability(_detect_development_registry(), _detect_development_registry)
        assert state.feature_available(FeatureCapability.LECTURE_NOTES)
        monkeypatch.setenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", "0")
        state.refresh()
        assert not state.feature_available(FeatureCapability.LECTURE_NOTES)

