"""Dedicated secure storage for the opaque Copilot backend device token."""
from __future__ import annotations

from typing import Protocol


CREDENTIAL_TARGET = "UniversityCopilot/Backend/DeviceToken"


class BackendCredentialStorageError(RuntimeError):
    pass


class BackendCredentialStore(Protocol):
    def load(self) -> str | None: ...
    def save(self, token: str) -> None: ...
    def delete(self) -> None: ...


class WindowsBackendCredentialStore:
    def __init__(self, target: str = CREDENTIAL_TARGET):
        self.target = target

    @staticmethod
    def _api():
        try:
            import win32cred
            return win32cred
        except ImportError:
            raise BackendCredentialStorageError(
                "Secure backend credential storage is unavailable. Install pywin32 and retry."
            ) from None

    def load(self) -> str | None:
        api = self._api()
        try:
            item = api.CredRead(self.target, api.CRED_TYPE_GENERIC)
        except Exception as error:
            if getattr(error, "winerror", None) == 1168:
                return None
            raise BackendCredentialStorageError("The backend connection could not be read securely.") from None
        try:
            value = item["CredentialBlob"]
            if isinstance(value, bytes):
                value = value.decode("utf-16-le")
            value = str(value).strip()
            if len(value) < 32:
                raise ValueError
            return value
        except Exception:
            raise BackendCredentialStorageError("The stored backend connection is invalid.") from None

    def save(self, token: str) -> None:
        if not isinstance(token, str) or len(token) < 32:
            raise BackendCredentialStorageError("The backend returned an invalid device credential.")
        api = self._api()
        try:
            api.CredWrite({"Type": api.CRED_TYPE_GENERIC, "TargetName": self.target,
                           "UserName": "University Copilot device", "CredentialBlob": token,
                           "Persist": api.CRED_PERSIST_LOCAL_MACHINE,
                           "Comment": "University Copilot backend device credential"}, 0)
        except Exception:
            raise BackendCredentialStorageError("The backend connection could not be stored securely.") from None

    def delete(self) -> None:
        api = self._api()
        try:
            api.CredDelete(self.target, api.CRED_TYPE_GENERIC)
        except Exception as error:
            if getattr(error, "winerror", None) != 1168:
                raise BackendCredentialStorageError("The backend connection could not be removed.") from None

