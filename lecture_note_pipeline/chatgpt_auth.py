"""ChatGPT-plan OAuth for the standalone lecture pipeline.

Secret credentials live in Windows Credential Manager.  The state file contains
only the stable host and issued public-client identifiers needed for subsequent
OAuth attempts.
"""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import time
from typing import Any, Protocol
from urllib.parse import parse_qs, urlencode, urlparse
import uuid
import webbrowser

import requests

from .errors import PlanAuthenticationError
from .storage import write_json


AUTH_BASE = "https://auth.openai.com"
AUTHORIZE_URL = f"{AUTH_BASE}/api/accounts/authorize"
TOKEN_URL = f"{AUTH_BASE}/api/accounts/oauth/token"
OIDC_CONFIG_URL = f"{AUTH_BASE}/.well-known/openid-configuration"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
REQUIRED_SCOPE = "chatgpt.tokens.use.direct"
DEFAULT_STATE_DIR = Path.home() / ".university_copilot" / "lecture_note_pipeline"
CREDENTIAL_TARGET = "UniversityCopilot/LectureNotePipeline/ChatGPTPlan"


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * ((-len(value)) % 4))


@dataclass(frozen=True)
class Registration:
    host_id: str
    client_id: str | None = None


@dataclass(frozen=True)
class PlanCredentials:
    access_token: str
    refresh_token: str
    id_token: str
    client_id: str
    subject: str
    scopes: tuple[str, ...]
    expires_at: float
    earliest_refresh_at: float = 0.0


class CredentialStore(Protocol):
    def load(self) -> PlanCredentials | None: ...
    def save(self, credentials: PlanCredentials) -> None: ...
    def clear(self) -> None: ...


class WindowsCredentialStore:
    """Small wrapper around the native generic-credential API."""

    def __init__(self, target: str = CREDENTIAL_TARGET):
        self.target = target

    @staticmethod
    def _api():
        try:
            import win32cred
            return win32cred
        except ImportError:
            raise PlanAuthenticationError(
                "Secure ChatGPT credential storage is unavailable. Install pywin32 and retry."
            ) from None

    def load(self) -> PlanCredentials | None:
        api = self._api()
        try:
            item = api.CredRead(self.target, api.CRED_TYPE_GENERIC)
        except Exception as error:
            code = getattr(error, "winerror", None)
            if code == 1168:  # ERROR_NOT_FOUND
                return None
            raise PlanAuthenticationError("ChatGPT credentials could not be read securely.") from None
        try:
            manifest_blob = item["CredentialBlob"]
            if isinstance(manifest_blob, bytes):
                manifest_blob = manifest_blob.decode("utf-16-le")
            manifest = json.loads(manifest_blob)
            if isinstance(manifest, dict) and manifest.get("version") == 1:
                parts = []
                for index in range(int(manifest["parts"])):
                    part = api.CredRead(f"{self.target}/part/{index:03d}", api.CRED_TYPE_GENERIC)
                    blob = part["CredentialBlob"]
                    parts.append(blob.decode("utf-16-le") if isinstance(blob, bytes) else blob)
                value = json.loads("".join(parts))
            else:  # backward-compatible single-entry shape
                value = manifest
            value["scopes"] = tuple(value.get("scopes", ()))
            return PlanCredentials(**value)
        except Exception:
            raise PlanAuthenticationError("Stored ChatGPT credentials are invalid; clear and sign in again.") from None

    def save(self, credentials: PlanCredentials) -> None:
        api = self._api()
        body = json.dumps(asdict(credentials), ensure_ascii=False)
        try:
            # Generic credential blobs are small on some Windows versions.
            # Split the encrypted-at-rest record without putting any part on disk.
            parts = [body[index:index + 800] for index in range(0, len(body), 800)]
            for index, part in enumerate(parts):
                api.CredWrite({"Type": api.CRED_TYPE_GENERIC,
                    "TargetName": f"{self.target}/part/{index:03d}",
                    "UserName": credentials.subject, "CredentialBlob": part,
                    "Persist": api.CRED_PERSIST_LOCAL_MACHINE,
                    "Comment": "ChatGPT-plan credential fragment"}, 0)
            api.CredWrite({"Type": api.CRED_TYPE_GENERIC, "TargetName": self.target,
                "UserName": credentials.subject,
                "CredentialBlob": json.dumps({"version": 1, "parts": len(parts)}),
                "Persist": api.CRED_PERSIST_LOCAL_MACHINE,
                "Comment": "ChatGPT-plan credentials for University Copilot lecture notes"}, 0)
        except Exception:
            raise PlanAuthenticationError("ChatGPT credentials could not be stored securely.") from None

    def clear(self) -> None:
        api = self._api()
        try:
            try:
                item = api.CredRead(self.target, api.CRED_TYPE_GENERIC)
                blob = item["CredentialBlob"]
                blob = blob.decode("utf-16-le") if isinstance(blob, bytes) else blob
                count = int(json.loads(blob).get("parts", 0))
            except Exception:
                count = 0
            for index in range(count):
                try:
                    api.CredDelete(f"{self.target}/part/{index:03d}", api.CRED_TYPE_GENERIC)
                except Exception:
                    pass
            api.CredDelete(self.target, api.CRED_TYPE_GENERIC)
        except Exception as error:
            if getattr(error, "winerror", None) != 1168:
                raise PlanAuthenticationError("ChatGPT credentials could not be cleared.") from None


class _CallbackHandler(BaseHTTPRequestHandler):
    result: dict[str, list[str]] | None = None

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path != "/auth/callback":
            self.send_response(404)
            self.end_headers()
            return
        type(self).result = parse_qs(parsed.query, keep_blank_values=True)
        body = (b"<html><body><h2>ChatGPT sign-in completed.</h2>"
                b"<p>You may close this tab and return to the lecture pipeline.</p></body></html>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        return


def parse_jwt(token: str) -> tuple[dict[str, Any], dict[str, Any], bytes, bytes]:
    parts = token.split(".")
    if len(parts) != 3:
        raise PlanAuthenticationError("OpenAI returned an invalid identity token.")
    try:
        header = json.loads(_b64url_decode(parts[0]))
        claims = json.loads(_b64url_decode(parts[1]))
        return header, claims, _b64url_decode(parts[2]), f"{parts[0]}.{parts[1]}".encode("ascii")
    except Exception:
        raise PlanAuthenticationError("OpenAI returned an invalid identity token.") from None


def validate_id_token(id_token: str, client_id: str, nonce: str | None,
                      *, session=requests, now: float | None = None) -> dict[str, Any]:
    """Verify signature, issuer, audience, expiry and (during authorization) nonce."""
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa

        oidc_response = session.get(OIDC_CONFIG_URL, timeout=(10, 20))
        oidc_response.raise_for_status()
        oidc = oidc_response.json()
        header, claims, signature, signed = parse_jwt(id_token)
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise PlanAuthenticationError("OpenAI returned an unsupported identity token.")
        jwks_response = session.get(oidc["jwks_uri"], timeout=(10, 20))
        jwks_response.raise_for_status()
        jwk = next((item for item in jwks_response.json().get("keys", [])
                    if item.get("kid") == header["kid"]), None)
        if jwk is None:
            raise PlanAuthenticationError("The OpenAI identity-token signing key was not found.")
        public_key = rsa.RSAPublicNumbers(
            int.from_bytes(_b64url_decode(jwk["e"]), "big"),
            int.from_bytes(_b64url_decode(jwk["n"]), "big"),
        ).public_key()
        public_key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    except PlanAuthenticationError:
        raise
    except Exception:
        raise PlanAuthenticationError("OpenAI identity-token validation failed.") from None

    current = int(now if now is not None else time.time())
    audience = claims.get("aud")
    audience_ok = audience == client_id or isinstance(audience, list) and client_id in audience
    if claims.get("iss") != oidc.get("issuer"):
        raise PlanAuthenticationError("OpenAI identity-token issuer validation failed.")
    if not audience_ok:
        raise PlanAuthenticationError("OpenAI identity-token audience validation failed.")
    if nonce is not None and claims.get("nonce") != nonce:
        raise PlanAuthenticationError("OpenAI sign-in nonce validation failed.")
    if not isinstance(claims.get("exp"), int) or claims["exp"] <= current:
        raise PlanAuthenticationError("The OpenAI identity token is expired.")
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise PlanAuthenticationError("The OpenAI identity token has no account identifier.")
    return claims


def validate_callback(result: dict[str, list[str]] | None, expected_state: str,
                      saved_client_id: str | None) -> tuple[str, str]:
    if not result:
        raise PlanAuthenticationError("ChatGPT sign-in timed out.")
    if result.get("state", [None])[0] != expected_state:
        raise PlanAuthenticationError("ChatGPT sign-in state validation failed.")
    if "error" in result:
        raise PlanAuthenticationError("ChatGPT sign-in was declined or could not be completed.")
    code = result.get("code", [None])[0]
    callback_client = result.get("client_id", [None])[0]
    if not code:
        raise PlanAuthenticationError("ChatGPT sign-in returned no authorization code.")
    if saved_client_id:
        if callback_client and callback_client != saved_client_id:
            raise PlanAuthenticationError("ChatGPT sign-in returned an unexpected client registration.")
        return code, saved_client_id
    if not callback_client:
        raise PlanAuthenticationError("ChatGPT client registration was incomplete.")
    return code, callback_client


class ChatGPTPlanAuth:
    def __init__(self, *, state_dir: Path = DEFAULT_STATE_DIR, store: CredentialStore | None = None,
                 session=None, clock=time.time, browser_open=webbrowser.open):
        self.state_dir = Path(state_dir)
        self.registration_path = self.state_dir / "registration.json"
        self.store = store or WindowsCredentialStore()
        self.session = session or requests.Session()
        self.clock = clock
        self.browser_open = browser_open

    def _registration(self) -> Registration:
        try:
            value = json.loads(self.registration_path.read_text(encoding="utf-8"))
            if set(value) <= {"host_id", "client_id"} and isinstance(value.get("host_id"), str):
                return Registration(value["host_id"], value.get("client_id"))
        except Exception:
            pass
        value = Registration(f"urn:uuid:{uuid.uuid4()}")
        self._save_registration(value)
        return value

    def _save_registration(self, registration: Registration) -> None:
        write_json(self.registration_path, asdict(registration))

    @staticmethod
    def _credentials(token_data: dict[str, Any], client_id: str, claims: dict[str, Any],
                     now: float, prior: PlanCredentials | None = None) -> PlanCredentials:
        scope_value = token_data.get("scope")
        scopes = (tuple(sorted(set(str(scope_value).split()))) if scope_value
                  else prior.scopes if prior else ())
        if REQUIRED_SCOPE not in scopes:
            raise PlanAuthenticationError("ChatGPT plan access was not granted. Reauthorize and enable plan use.")
        access = token_data.get("access_token")
        refresh = token_data.get("refresh_token") or (prior.refresh_token if prior else None)
        identity = token_data.get("id_token") or (prior.id_token if prior else None)
        if not all(isinstance(item, str) and item for item in (access, refresh, identity)):
            raise PlanAuthenticationError("OpenAI did not return reusable ChatGPT credentials.")
        expires_in = token_data.get("expires_in", 3600)
        earliest = token_data.get("earliest_refresh_at", 0)
        return PlanCredentials(access, refresh, identity, client_id, claims["sub"], scopes,
                               now + max(1, int(expires_in)), float(earliest or 0))

    def _refresh(self, current: PlanCredentials) -> PlanCredentials:
        try:
            response = self.session.post(TOKEN_URL, data={
                "grant_type": "refresh_token", "client_id": current.client_id,
                "refresh_token": current.refresh_token, "resource": RESOURCE,
            }, timeout=(10, 30))
            if not response.ok:
                raise PlanAuthenticationError("Stored ChatGPT authorization could not be refreshed.")
            token_data = response.json()
            id_token = token_data.get("id_token") or current.id_token
            claims = validate_id_token(id_token, current.client_id, None, session=self.session,
                                       now=self.clock())
            if claims["sub"] != current.subject:
                raise PlanAuthenticationError("The refreshed ChatGPT account did not match the saved account.")
            updated = self._credentials(token_data, current.client_id, claims, self.clock(), current)
            self.store.save(updated)
            return updated
        except PlanAuthenticationError:
            raise
        except Exception:
            raise PlanAuthenticationError("Stored ChatGPT authorization could not be refreshed.") from None

    def access_token(self, *, interactive: bool = True) -> str:
        current = self.store.load()
        if current is not None and current.expires_at > self.clock() + 60:
            return current.access_token
        if current is not None:
            try:
                return self._refresh(current).access_token
            except PlanAuthenticationError:
                if not interactive:
                    raise
        if not interactive:
            raise PlanAuthenticationError("ChatGPT plan is not authenticated. Run the authenticate command.")
        return self.authenticate().access_token

    def authenticate(self) -> PlanCredentials:
        registration = self._registration()
        state, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
        handler = type("PlanCallbackHandler", (_CallbackHandler,), {"result": None})
        server = HTTPServer(("127.0.0.1", 0), handler)
        redirect_uri = f"http://127.0.0.1:{server.server_port}/auth/callback"
        client_id = registration.client_id or "dynamic_agent_client"
        params = {"client_id": client_id, "ext_agent_host_id": registration.host_id,
                  "response_type": "code", "redirect_uri": redirect_uri, "scope": SCOPES,
                  "resource": RESOURCE, "state": state, "nonce": nonce,
                  "code_challenge_method": "S256", "code_challenge": challenge}
        if registration.client_id is None:
            params["agent_name_hint"] = "University Copilot Lecture Notes"
        current = self.store.load()
        if current is not None and current.client_id == registration.client_id:
            params["id_token_hint"] = current.id_token
        try:
            if not self.browser_open(f"{AUTHORIZE_URL}?{urlencode(params)}"):
                raise PlanAuthenticationError("The browser could not be opened for ChatGPT sign-in.")
            server.timeout = 300
            server.handle_request()
        finally:
            server.server_close()
        code, issued_client = validate_callback(handler.result, state, registration.client_id)
        try:
            response = self.session.post(TOKEN_URL, data={"grant_type": "authorization_code",
                "client_id": issued_client, "code": code, "code_verifier": verifier,
                "redirect_uri": redirect_uri, "resource": RESOURCE}, timeout=(10, 30))
            if not response.ok:
                raise PlanAuthenticationError("ChatGPT authorization-code exchange failed.")
            token_data = response.json()
            id_token = token_data.get("id_token")
            if not isinstance(id_token, str):
                raise PlanAuthenticationError("OpenAI returned no identity token.")
            claims = validate_id_token(id_token, issued_client, nonce, session=self.session,
                                       now=self.clock())
            credentials = self._credentials(token_data, issued_client, claims, self.clock())
            self.store.save(credentials)
            self._save_registration(Registration(registration.host_id, issued_client))
            return credentials
        except PlanAuthenticationError:
            raise
        except Exception:
            raise PlanAuthenticationError("ChatGPT credential exchange failed.") from None

    def clear(self) -> None:
        self.store.clear()
