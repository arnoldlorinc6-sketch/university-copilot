import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from companion.backend_client import BackendClient
from companion.backend_dialog import BackendConnectionDialog


class MemoryStore:
    def __init__(self, value=None): self.value = value
    def load(self): return self.value
    def save(self, value): self.value = value
    def delete(self): self.value = None


class FakeResponse:
    status_code = 200
    def json(self): return {"posted": 2000, "reserved": 125, "available": 1875}


class FakeSession:
    def __init__(self): self.url = None; self.headers = None
    def request(self, _method, url, **kwargs):
        self.url, self.headers = url, kwargs["headers"]
        return FakeResponse()
    def close(self): pass


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_connected_client_fetches_authenticated_credit_balance():
    session = FakeSession()
    token = "device-token-" + "x" * 32
    value = BackendClient(token=token, session=session).credit_balance()
    assert value == {"posted": 2000, "reserved": 125, "available": 1875}
    assert session.url.endswith("/credits/balance")
    assert session.headers["Authorization"] == "Bearer " + token


def test_dialog_renders_credit_balance(app):
    token = "device-token-" + "x" * 32
    dialog = BackendConnectionDialog(store=MemoryStore(token))
    assert dialog.balance_button.isEnabled()
    dialog._succeeded("balance", {"posted": 2000, "reserved": 125, "available": 1875})
    assert "1,875" in dialog.credits.text()
    assert "125" in dialog.credits.text()
    dialog.close()


def test_disconnected_dialog_does_not_require_backend(app):
    dialog = BackendConnectionDialog(store=MemoryStore())
    assert not dialog.balance_button.isEnabled()
    assert "Available: —" in dialog.credits.text()
    dialog.close()
