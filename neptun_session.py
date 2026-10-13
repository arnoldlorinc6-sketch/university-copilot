import os

import requests
import truststore
from dotenv import load_dotenv


truststore.inject_into_ssl()
load_dotenv()


BASE_URL = "https://neptunweb.semmelweis.hu/hallgato/api"
LOGIN_URL = "https://neptunweb.semmelweis.hu/hallgato/login"
AUTH_URL = BASE_URL + "/Account/Authenticate"


def _load_credentials():
    username = os.getenv("NEPTUN_USERNAME")
    password = os.getenv("NEPTUN_PASSWORD")

    if not username or not password:
        raise RuntimeError(
            "NEPTUN_USERNAME or NEPTUN_PASSWORD is missing from .env"
        )

    return username, password


class AuthenticationChallenge(RuntimeError):
    """A CAPTCHA or anti-bot challenge requires manual completion."""


class PendingAuthentication:
    """Single-use pending API session. Never serialize or expose to widgets."""
    def __init__(self, session, username, password):
        self._session = session
        self._username = username
        self._password = password

    def take(self):
        if self._session is None:
            raise RuntimeError("The pending login is no longer available.")
        result = self._session, self._username, self._password
        self._session = self._username = self._password = None
        return result

    def close(self):
        session = self._session
        self._session = self._username = self._password = None
        if session is not None:
            session.close()


def prepare_authentication():
    """Perform only the existing username/password stage; do not request a code."""
    username, password = _load_credentials()
    session = requests.Session()
    try:
        login_response = session.get(LOGIN_URL, timeout=15)
        login_response.raise_for_status()
        first_payload = {
            "userName": username, "password": password,
            "captcha": "", "captchaIdentifier": "", "token": "", "LCID": 1038,
        }
        first_response = session.post(AUTH_URL, json=first_payload, timeout=15)
        if first_response.status_code in (403, 429):
            raise AuthenticationChallenge("Sign-in was blocked; manual completion is required.")
        if first_response.status_code != 202:
            raise RuntimeError("First authentication stage failed.")
        first_data = first_response.json().get("data", {})
        if first_data.get("isCaptchaRequired"):
            raise AuthenticationChallenge("Manual CAPTCHA completion is required.")
        if not first_data.get("isTwoFactorRequired"):
            raise RuntimeError("Neptun did not request two-factor authentication as expected.")
        return PendingAuthentication(session, username, password)
    except Exception:
        session.close()
        raise


def complete_authentication(pending, totp_code):
    """Consume a pending session once and perform only its second-stage request."""
    session, username, password = pending.take()
    try:
        if not isinstance(totp_code, str) or not (totp_code.isdigit() and len(totp_code) == 6):
            raise RuntimeError("TOTP must be exactly 6 digits.")
        second_payload = {
            "userName": username, "password": password,
            "captcha": "", "captchaIdentifier": "", "token": totp_code, "LCID": 1038,
        }
        second_response = session.post(AUTH_URL, json=second_payload, timeout=15)
        if second_response.status_code in (403, 429):
            raise AuthenticationChallenge("Sign-in was blocked; manual completion is required.")
        if second_response.status_code != 200:
            # A challenge may also be reported with the ordinary 202 response.
            if second_response.status_code == 202 and second_response.json().get("data", {}).get("isCaptchaRequired"):
                raise AuthenticationChallenge("Manual CAPTCHA completion is required.")
            raise RuntimeError("Second authentication stage failed.")
        second_data = second_response.json().get("data", {})
        if second_data.get("isCaptchaRequired"):
            raise AuthenticationChallenge("Manual CAPTCHA completion is required.")
        access_token = second_data.get("accessToken")
        if not access_token:
            raise RuntimeError("Authentication succeeded but no access token was returned.")
        if second_data.get("isTwoFactorRequired"):
            raise RuntimeError("Neptun still requires two-factor authentication.")
        session.headers.update({"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
        return session
    except Exception:
        session.close()
        raise


def authenticate(totp_code=None):
    """Backwards-compatible CLI entry point composed from the two API stages."""
    pending = prepare_authentication()
    try:
        if totp_code is None:
            totp_code = input("Enter current 6-digit Microsoft Authenticator code: ").strip()
        return complete_authentication(pending, totp_code)
    finally:
        pending.close()


def refresh_tokens(session, diagnostic=None):
    url = BASE_URL + "/Account/GetNewTokens"

    response = session.post(
        url,
        json={},
        timeout=15,
        allow_redirects=False,
    )

    if diagnostic is not None:
        diagnostic['refresh_http_status'] = response.status_code

    if response.status_code != 200:
        raise RuntimeError(f"Token refresh failed with HTTP {response.status_code}.")

    try:
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError('Invalid refresh response.')
    except ValueError:
        if diagnostic is not None:
            diagnostic['error_category'] = 'invalid_response'
        raise RuntimeError('Invalid refresh response.') from None

    new_access_token = data.get("accessToken")

    if diagnostic is not None:
        diagnostic['new_token_received'] = isinstance(new_access_token, str) and bool(new_access_token.strip())
        minutes = data.get('sessionTimeoutInMinutes')
        if type(minutes) in (int, float) and 0 < minutes <= 10080:
            diagnostic['session_timeout_minutes'] = minutes

    if not isinstance(new_access_token, str) or not new_access_token.strip():
        raise RuntimeError(
            "GetNewTokens did not return an access token."
        )

    session.headers.update(
        {
            "Authorization": f"Bearer {new_access_token}"
        }
    )

    # requests.Session automatically processes Set-Cookie
    # and keeps the refreshed session cookies.

    return session
