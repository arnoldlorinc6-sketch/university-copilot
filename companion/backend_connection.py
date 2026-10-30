from __future__ import annotations

from dataclasses import dataclass

from .backend_storage import BackendCredentialStore


@dataclass(frozen=True)
class BackendConnectionState:
    connected_locally: bool


class BackendDeviceConnection:
    """Owns only the desktop's local opaque backend credential lifecycle."""

    def __init__(self, store: BackendCredentialStore):
        self.store = store

    def state(self) -> BackendConnectionState:
        return BackendConnectionState(self.store.load() is not None)

    def token(self) -> str | None:
        return self.store.load()

    def accept_activation(self, response: dict) -> dict:
        token = response.get("device_token")
        user = response.get("user")
        if not isinstance(token, str) or len(token) < 32 or not isinstance(user, dict):
            raise ValueError("Activation returned an invalid result.")
        self.store.save(token)
        return user

    def disconnect(self) -> None:
        self.store.delete()

