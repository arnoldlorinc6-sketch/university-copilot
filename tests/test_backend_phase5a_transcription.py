from __future__ import annotations

import io
import wave

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from backend.app.config import BackendSettings
from backend.app.credits import PROMOTIONAL, credit_balance, post_ledger_entry
from backend.app.db import initialize_schema, make_session_factory
from backend.app.main import create_app
from backend.app.models import CreditReservation, Job, TranscriptionJobDetail
from backend.app.services import create_invite, create_user
from backend.app.transcription_provider import (ProviderOutcomeUnknown, ProviderRejected,
                                                ProviderTranscript)


def wav_bytes(seconds=1):
    output = io.BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(b"\0\0" * 8000 * seconds)
    return output.getvalue()


class FakeProvider:
    def __init__(self, error=None, before_return=None):
        self.error, self.before_return = error, before_return
        self.calls = []

    def transcribe(self, path, **kwargs):
        self.calls.append((path, kwargs))
        if self.before_return:
            self.before_return(path)
        if self.error:
            raise self.error
        return ProviderTranscript("verified transcript", "provider-request", {"total_tokens": 17})


@pytest.fixture()
def environment():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    initialize_schema(engine)
    sessions = make_session_factory(engine)
    settings = BackendSettings(
        database_url="sqlite://", openai_api_key="test-only-not-real",
        transcription_credits_per_minute=10, transcription_minimum_credits=1,
        transcription_reservation_buffer_bps=12000,
        transcription_provider_microdollars_per_minute=600,
        transcription_pricing_version="test-v1",
    )
    app = create_app(settings, engine=engine)
    provider = FakeProvider()
    app.state.transcription_provider = provider
    with sessions.begin() as session:
        user = create_user(session, "Transcript Pilot")
        invite, code = create_invite(session, user.id)
        user_id = user.id
    client = TestClient(app)
    token = client.post("/activate-device", json={"invite_code": code}).json()["device_token"]
    with sessions.begin() as session:
        post_ledger_entry(session, user_id=user_id, amount=100, entry_type=PROMOTIONAL,
                          idempotency_key="seed", created_by="test")
    return app, sessions, client, token, user_id, provider


def submit(client, token, key="lecture-window-1", content=None):
    return client.post("/transcriptions", headers={"Authorization": "Bearer " + token},
                       data={"idempotency_key": key, "language": "hu", "prompt": "glossary"},
                       files={"file": ("window.wav", content or wav_bytes(), "audio/wav")})


def test_success_reserves_then_settles_and_returns_sanitized_metadata(environment):
    _app, sessions, client, token, user_id, provider = environment
    response = submit(client, token)
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "completed" and body["result"] == {"text": "verified transcript"}
    assert body["transcription"]["usage"] == {"total_tokens": 17}
    assert body["transcription"]["pricing"]["actual_credits"] == 1
    assert len(provider.calls) == 1
    assert not provider.calls[0][0].exists()
    with sessions() as session:
        detail = session.get(TranscriptionJobDetail, body["id"])
        reservation = session.get(CreditReservation, detail.reservation_id)
        assert reservation.status == "settled" and reservation.amount_settled == 1
        assert credit_balance(session, user_id).posted == 99
        assert detail.provider_request_id == "provider-request"


def test_idempotent_duplicate_does_not_call_or_charge_twice_and_conflict_is_rejected(environment):
    _app, sessions, client, token, user_id, provider = environment
    first = submit(client, token).json()
    second = submit(client, token).json()
    assert second["id"] == first["id"] and len(provider.calls) == 1
    assert submit(client, token, content=wav_bytes(2)).status_code == 409
    with sessions() as session:
        assert credit_balance(session, user_id).posted == 99


def test_provider_rejection_releases_reservation_without_charge(environment, caplog):
    caplog.set_level("INFO", logger="university_copilot.transcription")
    app, sessions, client, token, user_id, _provider = environment
    app.state.transcription_provider = FakeProvider(ProviderRejected("secret raw body"))
    response = submit(client, token)
    assert response.status_code == 502 and "secret raw body" not in response.text
    assert "secret raw body" not in caplog.text
    with sessions() as session:
        detail = session.scalar(select(TranscriptionJobDetail))
        assert "secret raw body" not in (detail.failure_message or "")
        assert session.get(Job, detail.job_id).status == "failed"
        assert session.get(CreditReservation, detail.reservation_id).status == "released"
        assert credit_balance(session, user_id).posted == 100
    assert not app.state.transcription_provider.calls[0][0].exists()


def test_ambiguous_provider_failure_keeps_expiring_reservation_and_never_retries(environment):
    app, sessions, client, token, user_id, _provider = environment
    provider = FakeProvider(ProviderOutcomeUnknown("provider details"))
    app.state.transcription_provider = provider
    response = submit(client, token)
    assert response.status_code == 502 and len(provider.calls) == 1
    assert "provider details" not in response.text
    with sessions() as session:
        detail = session.scalar(select(TranscriptionJobDetail))
        reservation = session.get(CreditReservation, detail.reservation_id)
        assert reservation.status == "active" and reservation.expires_at is not None
        assert credit_balance(session, user_id).reserved == reservation.amount_reserved


def test_auth_size_type_and_insufficient_credit_boundaries(environment):
    app, sessions, client, token, user_id, provider = environment
    assert submit(client, "x" * 43).status_code == 401
    bad = client.post("/transcriptions", headers={"Authorization": "Bearer " + token},
                      data={"idempotency_key": "bad"},
                      files={"file": ("bad.txt", b"words", "text/plain")})
    assert bad.status_code == 415
    original = app.state.settings
    app.state.settings = BackendSettings(
        database_url="sqlite://", openai_api_key="key", transcription_credits_per_minute=10,
        transcription_max_upload_bytes=10)
    assert submit(client, token, key="too-large").status_code == 413
    app.state.settings = original
    malformed = client.post("/transcriptions", headers={"Authorization": "Bearer " + token},
                            data={"idempotency_key": "malformed"},
                            files={"file": ("bad.wav", b"not-a-wave", "audio/wav")})
    assert malformed.status_code == 422
    app.state.settings = BackendSettings(
        database_url="sqlite://", openai_api_key="key", transcription_credits_per_minute=1000,
        transcription_minimum_credits=1000)
    assert submit(client, token, key="too-expensive").status_code == 402
    assert provider.calls == []


def test_key_absent_disables_transcription_safely(environment):
    app, _sessions, client, token, _user_id, provider = environment
    app.state.settings = BackendSettings(database_url="sqlite://",
                                         transcription_credits_per_minute=10)
    assert client.get("/health").json()["transcription_available"] is False
    response = submit(client, token)
    assert response.status_code == 503 and provider.calls == []


def test_reservation_exists_before_provider_execution(environment):
    app, sessions, client, token, user_id, _provider = environment

    def verify_reserved(path):
        assert path.is_file()
        with sessions() as session:
            reservation = session.scalar(select(CreditReservation))
            detail = session.scalar(select(TranscriptionJobDetail))
            assert reservation.status == "active"
            assert session.get(Job, detail.job_id).status == "running"
            assert credit_balance(session, user_id).reserved == reservation.amount_reserved

    app.state.transcription_provider = FakeProvider(before_return=verify_reserved)
    assert submit(client, token).status_code == 201


def test_pricing_conversion_is_deterministic():
    from backend.app.transcription_pricing import price_transcription
    value = price_transcription(duration_ms=90_001, credits_per_minute=10,
                                minimum_credits=1, reservation_buffer_bps=12_000,
                                provider_microdollars_per_minute=600, version="v1")
    assert value.actual_credits == 16
    assert value.reserved_credits == 20
    assert value.provider_cost_microdollars == 901


def test_cross_user_cannot_read_transcription_job(environment):
    _app, sessions, client, token, _user_id, _provider = environment
    job_id = submit(client, token).json()["id"]
    with sessions.begin() as session:
        other = create_user(session, "Other")
        _invite, code = create_invite(session, other.id)
    other_token = client.post("/activate-device", json={"invite_code": code}).json()["device_token"]
    assert client.get("/jobs/" + job_id,
                      headers={"Authorization": "Bearer " + other_token}).status_code == 404
