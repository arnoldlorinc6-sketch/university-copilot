"""Explicitly opt-in live smoke test; never runs during the offline suite."""
import os
import hashlib
from pathlib import Path


def main():
    if os.getenv("UNIVERSITY_COPILOT_RUN_LIVE_TRANSCRIPTION") != "1":
        raise SystemExit("Set UNIVERSITY_COPILOT_RUN_LIVE_TRANSCRIPTION=1 to opt in.")
    fixture = Path(os.environ["UNIVERSITY_COPILOT_LIVE_AUDIO_FIXTURE"])
    if not fixture.is_file():
        raise SystemExit("UNIVERSITY_COPILOT_LIVE_AUDIO_FIXTURE must name a tiny audio fixture.")
    from companion.backend_client import BackendClient
    from companion.backend_storage import WindowsBackendCredentialStore
    token = WindowsBackendCredentialStore().load()
    if not token:
        raise SystemExit("Connect this device to the backend first.")
    digest = hashlib.sha256(fixture.read_bytes()).hexdigest()
    result = BackendClient(token=token).submit_transcription(
        fixture, idempotency_key="live-smoke:" + digest, language="hu")
    if result.get("status") != "completed":
        raise SystemExit("Live transcription did not complete.")
    print("Live Phase 5A transcription smoke test completed; transcript text is not printed.")


if __name__ == "__main__":
    main()
