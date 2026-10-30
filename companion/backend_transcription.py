from __future__ import annotations

import hashlib
import json
from pathlib import Path

from lecture_note_pipeline.errors import TranscriptionError


class BackendTranscriber:
    """Maps backend-owned transcription into the pipeline's existing adapter seam."""

    def __init__(self, client=None):
        if client is None:
            from companion.backend_client import BackendClient
            from companion.backend_storage import WindowsBackendCredentialStore
            token = WindowsBackendCredentialStore().load()
            if not token:
                raise TranscriptionError("Connect this device to University Copilot before transcribing.")
            client = BackendClient(token=token)
        self.client = client

    @staticmethod
    def idempotency_key(audio_path, model, language, prompt):
        digest = hashlib.sha256()
        with open(audio_path, "rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        parameters = json.dumps({"content": digest.hexdigest(), "model": model,
                                 "language": language or None,
                                 "prompt": hashlib.sha256((prompt or "").encode()).hexdigest()},
                                sort_keys=True, separators=(",", ":"))
        return "audio:" + hashlib.sha256(parameters.encode()).hexdigest()

    def transcribe(self, audio_path, model, language, prompt):
        try:
            value = self.client.submit_transcription(
                Path(audio_path), idempotency_key=self.idempotency_key(
                    audio_path, model, language, prompt), language=language, prompt=prompt)
            if value.get("status") != "completed" or not isinstance(value.get("result"), dict):
                raise ValueError
            text = value["result"].get("text")
            if not isinstance(text, str):
                raise ValueError
            metadata = value.get("transcription") or {}
            usage = dict(metadata.get("usage") or {})
            usage["backend_job_id"] = value.get("id")
            usage["pricing"] = metadata.get("pricing")
            usage['provider'] = 'copilot_backend'
            usage['billing_domain'] = 'copilot_api'
            return text, usage
        except TranscriptionError:
            raise
        except Exception as error:
            if getattr(error, "status_code", None) == 402:
                raise TranscriptionError("Insufficient Copilot Credits. Add credits and retry this stage.") from None
            if getattr(error, "status_code", None) == 503:
                raise TranscriptionError("Backend transcription is unavailable. Check backend configuration.") from None
            raise TranscriptionError(
                "Backend transcription failed. Check the Copilot connection and credits, then retry this stage."
            ) from None


def direct_transcription_enabled() -> bool:
    import os
    # Preserve the existing local workflow in development. Explicit backend
    # selection never falls back to an unmetered local provider.
    return (os.getenv("UNIVERSITY_COPILOT_BUILD_MODE", "development").casefold() == "development"
            and not backend_transcription_enabled()
            and os.getenv("UNIVERSITY_COPILOT_ALLOW_DIRECT_TRANSCRIPTION", "1").casefold()
            in {"1", "true", "yes"})


def backend_transcription_enabled() -> bool:
    import os
    return os.getenv("UNIVERSITY_COPILOT_BACKEND_TRANSCRIPTION_ENABLED", "").casefold() \
        in {"1", "true", "yes"}


def configured_development_transcriber():
    if backend_transcription_enabled():
        return BackendTranscriber()
    if direct_transcription_enabled():
        from dotenv import load_dotenv
        load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=False)
        from lecture_note_pipeline.api import OpenAITranscriber
        return OpenAITranscriber()
    raise TranscriptionError(
        "Transcription is not enabled. Connect the backend, or enable local API transcription in development."
    )


def configured_transcriber():
    from companion.ai.execution import RoutedTranscriber
    return RoutedTranscriber()
