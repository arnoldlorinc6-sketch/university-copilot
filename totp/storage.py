"""Secure persistence for an explicitly confirmed Neptun TOTP configuration."""
from __future__ import annotations

import json
from typing import Protocol

from .models import TotpConfig
from .service import generate_totp_preview


CREDENTIAL_TARGET = 'UniversityCopilot/Neptun/TOTP'


class TotpStorageError(RuntimeError):
    """A sanitized secure-storage failure."""


class TotpCredentialStore(Protocol):
    def load(self) -> TotpConfig | None: ...
    def save(self, config: TotpConfig) -> None: ...
    def delete(self) -> None: ...


class WindowsTotpCredentialStore:
    """Small adapter around the same Windows generic-credential API used elsewhere."""

    def __init__(self, target: str = CREDENTIAL_TARGET):
        self.target = target

    @staticmethod
    def _api():
        try:
            import win32cred
            return win32cred
        except ImportError:
            raise TotpStorageError('Secure TOTP storage is unavailable. Install pywin32 and retry.') from None

    @staticmethod
    def _decode(blob):
        if isinstance(blob, bytes):
            blob = blob.decode('utf-16-le')
        value = json.loads(blob)
        if not isinstance(value, dict) or value.get('version') != 1:
            raise ValueError
        config = TotpConfig(secret=str(value['secret']), digits=int(value.get('digits', 6)),
                            period=int(value.get('period', 30)),
                            algorithm=str(value.get('algorithm', 'SHA1')))
        # Reuse Part 1 validation without rebuilding or exposing an otpauth URI.
        generate_totp_preview(config, 0)
        return config

    def load(self):
        api = self._api()
        try:
            item = api.CredRead(self.target, api.CRED_TYPE_GENERIC)
        except Exception as error:
            if getattr(error, 'winerror', None) == 1168:
                return None
            raise TotpStorageError('The automatic TOTP setting could not be read securely.') from None
        try:
            return self._decode(item['CredentialBlob'])
        except Exception:
            raise TotpStorageError('The stored automatic TOTP setting is invalid. Remove it and set it up again.') from None

    def save(self, config):
        # Validate before replacing the existing credential. CredWrite replaces this
        # single generic credential only after the new value has been built.
        generate_totp_preview(config, 0)
        body = json.dumps({'version': 1, 'secret': config.secret, 'digits': config.digits,
                           'period': config.period, 'algorithm': config.algorithm},
                          separators=(',', ':'))
        api = self._api()
        try:
            api.CredWrite({'Type': api.CRED_TYPE_GENERIC, 'TargetName': self.target,
                           'UserName': 'Neptun TOTP', 'CredentialBlob': body,
                           'Persist': api.CRED_PERSIST_LOCAL_MACHINE,
                           'Comment': 'University Copilot automatic Neptun TOTP'}, 0)
        except Exception:
            raise TotpStorageError('The automatic TOTP setting could not be stored securely.') from None

    def delete(self):
        api = self._api()
        try:
            api.CredDelete(self.target, api.CRED_TYPE_GENERIC)
        except Exception as error:
            if getattr(error, 'winerror', None) != 1168:
                raise TotpStorageError('The automatic TOTP setting could not be removed.') from None


_default_store = WindowsTotpCredentialStore()


def load_neptun_totp_config(store=None):
    return (store or _default_store).load()


def has_neptun_totp_secret(store=None):
    return load_neptun_totp_config(store) is not None


def save_neptun_totp_config(config, store=None):
    (store or _default_store).save(config)


def delete_neptun_totp_config(store=None):
    (store or _default_store).delete()
