from __future__ import annotations

import logging

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool

from backend.app.config import BackendSettings
from backend.app.db import initialize_schema, make_session_factory
from backend.app.main import create_app
from backend.app.services import create_invite, create_user, revoke_device
from companion.backend_client import BackendClient, BackendClientError
from companion.backend_config import BackendClientConfig
from companion.backend_connection import BackendDeviceConnection
from companion.backend_storage import (CREDENTIAL_TARGET,
                                       WindowsBackendCredentialStore)


class MemoryStore:
    def __init__(self):
        self.value = None

    def load(self): return self.value
    def save(self, value): self.value = value
    def delete(self): self.value = None


class LocalClientSession:
    def __init__(self, client):
        self.client = client
        self.last_headers = None

    def request(self, method, url, **kwargs):
        self.last_headers = dict(kwargs.get("headers", {}))
        path = "/" + url.split("/", 3)[-1] if url.count("/") >= 3 else "/"
        kwargs.pop("timeout", None)
        return self.client.request(method, path, **kwargs)

    def close(self): pass


@pytest.fixture()
def local_backend():
    from sqlalchemy import create_engine
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    initialize_schema(engine)
    sessions = make_session_factory(engine)
    app = create_app(BackendSettings(database_url="sqlite://"), engine=engine)
    with sessions.begin() as session:
        user = create_user(session, "Desktop Pilot")
        _invite, code = create_invite(session, user.id)
    return TestClient(app), sessions, code


def test_configurable_url_activation_storage_me_job_and_disconnect(local_backend, monkeypatch):
    test_client, _sessions, code = local_backend
    monkeypatch.setenv("UNIVERSITY_COPILOT_BACKEND_URL", "https://local.test:8123")
    config = BackendClientConfig.from_env()
    assert config.base_url == "https://local.test:8123"
    transport = LocalClientSession(test_client)
    client = BackendClient(config, session=transport)
    activated = client.activate_device(code, "fixture device")
    store = MemoryStore()
    connection = BackendDeviceConnection(store)
    user = connection.accept_activation(activated)
    assert connection.state().connected_locally
    assert user["display_name"] == "Desktop Pilot"
    authenticated = BackendClient(config, store.load(), transport)
    assert authenticated.me()["id"] == user["id"]
    assert transport.last_headers["Authorization"] == "Bearer " + store.load()
    created = authenticated.create_connection_test()
    assert authenticated.get_job(created["id"])["status"] == "completed"
    connection.disconnect()
    assert not connection.state().connected_locally


def test_remote_plain_http_backend_is_rejected(monkeypatch):
    monkeypatch.setenv("UNIVERSITY_COPILOT_BACKEND_URL", "http://pilot.example.test")
    with pytest.raises(ValueError, match="must use HTTPS"):
        BackendClientConfig.from_env()


def test_windows_credential_namespace_save_load_remove(monkeypatch):
    class Missing(Exception):
        winerror = 1168
    class FakeCred:
        CRED_TYPE_GENERIC = 1
        CRED_PERSIST_LOCAL_MACHINE = 2
        values = {}
        @classmethod
        def CredWrite(cls, value, _flags): cls.values[value["TargetName"]] = value
        @classmethod
        def CredRead(cls, target, _type):
            if target not in cls.values: raise Missing()
            return cls.values[target]
        @classmethod
        def CredDelete(cls, target, _type):
            if target not in cls.values: raise Missing()
            del cls.values[target]
    monkeypatch.setattr(WindowsBackendCredentialStore, "_api", staticmethod(lambda: FakeCred))
    store = WindowsBackendCredentialStore()
    token = "fixture-device-token-" + "x" * 32
    store.save(token)
    assert store.load() == token
    assert CREDENTIAL_TARGET in FakeCred.values
    assert "TOTP" not in CREDENTIAL_TARGET and "ChatGPT" not in CREDENTIAL_TARGET
    store.delete()
    assert store.load() is None


def test_client_never_logs_token(local_backend, caplog):
    test_client, _sessions, code = local_backend
    transport = LocalClientSession(test_client)
    token = BackendClient(session=transport).activate_device(code)["device_token"]
    with caplog.at_level(logging.DEBUG):
        BackendClient(token=token, session=transport).me()
    assert token not in caplog.text


def test_unavailable_backend_is_sanitized():
    class Unavailable:
        def request(self, *args, **kwargs):
            raise requests.ConnectionError("secret internal network detail")
        def close(self): pass
    with pytest.raises(BackendClientError, match="backend is unavailable") as caught:
        BackendClient(session=Unavailable()).health()
    assert "secret internal" not in str(caught.value)


def test_revocation_stops_desktop_client(local_backend):
    test_client, sessions, code = local_backend
    transport = LocalClientSession(test_client)
    token = BackendClient(session=transport).activate_device(code)["device_token"]
    from backend.app.models import DeviceSession
    from sqlalchemy import select
    with sessions.begin() as session:
        device = session.scalar(select(DeviceSession))
        revoke_device(session, device.id)
    with pytest.raises(BackendClientError, match="no longer valid"):
        BackendClient(token=token, session=transport).me()


def test_backend_modules_do_not_import_desktop_or_university_automation():
    import ast
    from pathlib import Path
    forbidden = {'PySide6', 'companion', 'totp', 'moodle_acquisition', 'neptun_session'}
    for path in Path('backend').rglob('*.py'):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
            assert all(name.split('.')[0] not in forbidden for name in names), str(path)
