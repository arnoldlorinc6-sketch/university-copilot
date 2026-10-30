from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.pool import StaticPool

from backend.app.config import BackendSettings
from backend.app.db import initialize_schema, make_session_factory
from backend.app.main import create_app
from backend.app.models import DeviceSession, Invite, Job, User, utcnow
from backend.app.security import secret_hash
from backend.app.services import (create_invite, create_user, disable_user,
                                  revoke_device, revoke_invite)


@pytest.fixture()
def environment():
    from sqlalchemy import create_engine
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    initialize_schema(engine)
    sessions = make_session_factory(engine)
    app = create_app(BackendSettings(database_url="sqlite://", device_token_days=30), engine=engine)
    return app, sessions


def make_user_invite(sessions, name="Pilot", role="user", hours=24):
    with sessions.begin() as session:
        user = create_user(session, name, None, role)
        invite, code = create_invite(session, user.id, hours=hours, created_by="test-admin")
        return user.id, invite.id, code


def activate(client, code, label="test device"):
    return client.post("/activate-device", json={"invite_code": code, "device_label": label})


def auth(token):
    return {"Authorization": "Bearer " + token}


def test_health_and_admin_user_creation(environment):
    app, sessions = environment
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy", "version": "phase5b",
                               "transcription_available": False,
                               "capabilities": {'structured_text_reasoning': False,
                                                'structured_visual_reasoning': False,
                                                'audio_transcription': False}}
    user_id, _, _ = make_user_invite(sessions)
    with sessions() as session:
        user = session.get(User, user_id)
        assert user.display_name == "Pilot"
        assert user.role == "user"


def test_invite_entropy_hash_expiry_and_single_use(environment):
    app, sessions = environment
    _user_id, invite_id, code = make_user_invite(sessions)
    assert len(code) >= 40
    with sessions() as session:
        invite = session.get(Invite, invite_id)
        assert invite.code_hash == secret_hash(code)
        assert code not in invite.code_hash
    client = TestClient(app)
    first = activate(client, code)
    assert first.status_code == 201
    assert activate(client, code).status_code == 400
    _user_id, expired_id, expired = make_user_invite(sessions)
    with sessions.begin() as session:
        session.get(Invite, expired_id).expires_at = utcnow() - timedelta(seconds=1)
    assert activate(client, expired).status_code == 400
    _user_id, revoked_id, revoked = make_user_invite(sessions)
    with sessions.begin() as session:
        assert revoke_invite(session, revoked_id)
    assert activate(client, revoked).status_code == 400


def test_activation_token_authentication_and_no_plaintext_persistence(environment):
    app, sessions = environment
    user_id, _invite_id, code = make_user_invite(sessions)
    response = activate(TestClient(app), code)
    token = response.json()["device_token"]
    assert len(token) >= 40
    with sessions() as session:
        device = session.scalar(select(DeviceSession).where(DeviceSession.user_id == user_id))
        assert device.token_hash == secret_hash(token)
        assert token not in device.token_hash
    client = TestClient(app)
    assert client.get("/me", headers=auth(token)).json()["id"] == user_id
    assert client.get("/me", headers=auth("x" * 43)).status_code == 401


def test_revoked_device_and_disabled_user_are_rejected(environment):
    app, sessions = environment
    user_id, _invite_id, code = make_user_invite(sessions)
    token = activate(TestClient(app), code).json()["device_token"]
    with sessions.begin() as session:
        device = session.scalar(select(DeviceSession).where(DeviceSession.user_id == user_id))
        assert revoke_device(session, device.id)
    assert TestClient(app).get("/me", headers=auth(token)).status_code == 401
    user2, _invite2, code2 = make_user_invite(sessions, "Disabled later")
    token2 = activate(TestClient(app), code2).json()["device_token"]
    with sessions.begin() as session:
        assert disable_user(session, user2)
    assert TestClient(app).get("/me", headers=auth(token2)).status_code == 401


def test_connection_job_roundtrip_and_ownership(environment):
    app, sessions = environment
    user1, _, code1 = make_user_invite(sessions, "One")
    user2, _, code2 = make_user_invite(sessions, "Two")
    client = TestClient(app)
    token1 = activate(client, code1).json()["device_token"]
    token2 = activate(client, code2).json()["device_token"]
    created = client.post("/jobs", headers=auth(token1), json={"type": "connection_test"})
    assert created.status_code == 201
    job = created.json()
    assert job["status"] == "completed"
    assert job["result"] == {"message": "Backend connection successful"}
    assert client.get(f"/jobs/{job['id']}", headers=auth(token1)).status_code == 200
    assert client.get(f"/jobs/{job['id']}", headers=auth(token2)).status_code == 404
    listed = client.get("/jobs", headers=auth(token1)).json()
    assert [item["id"] for item in listed] == [job["id"]]
    with sessions() as session:
        persisted = session.get(Job, job["id"])
        assert persisted.user_id == user1
        assert persisted.user_id != user2


def test_admin_may_inspect_another_users_job(environment):
    app, sessions = environment
    _user, _, code = make_user_invite(sessions, "User")
    _admin, _, admin_code = make_user_invite(sessions, "Admin", role="admin")
    client = TestClient(app)
    token = activate(client, code).json()["device_token"]
    admin_token = activate(client, admin_code).json()["device_token"]
    job_id = client.post("/jobs", headers=auth(token), json={"type": "connection_test"}).json()["id"]
    assert client.get(f"/jobs/{job_id}", headers=auth(admin_token)).status_code == 200


def test_failed_transaction_rolls_back(environment):
    _app, sessions = environment
    with pytest.raises(RuntimeError):
        with sessions.begin() as session:
            session.add(User(display_name="Never committed", role="user", status="active"))
            raise RuntimeError("rollback")
    with sessions() as session:
        assert session.scalar(select(User).where(User.display_name == "Never committed")) is None
