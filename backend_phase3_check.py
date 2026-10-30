"""Fully local Phase 3 identity and inert-job boundary check."""
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

from backend.app.config import BackendSettings
from backend.app.db import initialize_schema, make_session_factory
from backend.app.main import create_app
from backend.app.models import DeviceSession
from backend.app.services import create_invite, create_user, revoke_device


def main():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    initialize_schema(engine)
    sessions = make_session_factory(engine)
    app = create_app(BackendSettings(database_url="sqlite://"), engine=engine)
    with sessions.begin() as session:
        user = create_user(session, "Local check user")
        _invite, code = create_invite(session, user.id, created_by="phase3-check")
    client = TestClient(app)
    activation = client.post("/activate-device", json={
        "invite_code": code, "device_label": "offline check",
    })
    assert activation.status_code == 201
    token = activation.json()["device_token"]
    headers = {"Authorization": "Bearer " + token}
    assert client.get("/me", headers=headers).status_code == 200
    job = client.post("/jobs", headers=headers, json={"type": "connection_test"})
    assert job.status_code == 201
    assert client.get("/jobs/" + job.json()["id"], headers=headers).status_code == 200
    with sessions.begin() as session:
        device = session.scalar(select(DeviceSession))
        revoke_device(session, device.id)
    assert client.get("/me", headers=headers).status_code == 401
    print("Phase 3 local backend boundary check passed.")


if __name__ == "__main__":
    main()

