"""The verified requests/SimpleSAML/ACS flow, without diagnostic secret output."""
import os
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

BASE = "https://itc.semmelweis.hu/moodle/"
IDP = "https://seka.semmelweis.hu/simplesaml/module.php/core/loginuserpass.php"
IDP_PATHS = (urlsplit(IDP).path, urlsplit(IDP).path.removesuffix('.php'))


def login_submission(response):
    """Validate SeKA's form and retain query-carried state in its action URL."""
    soup = BeautifulSoup(response.text, 'html.parser')
    user = soup.find('input', attrs={'name': 'username'})
    form = user.find_parent('form') if user else None
    if form is None or form.get('method', '').lower() != 'post':
        raise MoodleError('Unrecognized SeKA login form.')
    destination = urljoin(response.url, form.get('action', ''))
    target, source, trusted = urlsplit(destination), urlsplit(response.url), urlsplit(IDP)
    for endpoint in (source, target):
        if (endpoint.scheme, endpoint.netloc) != (trusted.scheme, trusted.netloc) or endpoint.path not in IDP_PATHS:
            raise MoodleError('Unexpected SeKA login destination.')
    if len(form.select('input[name="username"]')) != 1 or len(form.select('input[name="password"]')) != 1:
        raise MoodleError('Unrecognized SeKA login form.')
    states = form.select('input[name="AuthState"]')
    query_states = parse_qs(target.query, keep_blank_values=True).get('AuthState', [])
    if len(states) > 1 or len(query_states) > 1:
        raise MoodleError('Ambiguous SeKA authentication state.')
    state = require_input(form, 'AuthState') if states else None
    if (query_states and not query_states[0]) or (not state and not query_states) or (state and query_states and state != query_states[0]):
        raise MoodleError('Missing or inconsistent SeKA authentication state.')
    return destination, {'AuthState': state} if state else {}


class MoodleError(RuntimeError):
    pass


def request(session, method, url, **kwargs):
    try:
        response = session.request(method, url, timeout=60, **kwargs)
        response.raise_for_status()
        return response
    except requests.RequestException:
        raise MoodleError("Moodle request failed (network or HTTP error).") from None


def require_input(soup, name):
    field = soup.find("input", attrs={"name": name})
    if field is None or not field.get("value"):
        raise MoodleError("Authentication form is missing a required field.")
    return field["value"]


def authenticated(html):
    soup = BeautifulSoup(html, "html.parser")
    return bool(soup.select_one('a[href*="/login/logout.php"]')) and not bool(
        soup.select_one('input[name="password"], input[name="SAMLResponse"]')
    )


def load_credentials():
    load_dotenv()
    username, password = os.getenv("MOODLE_USERNAME"), os.getenv("MOODLE_PASSWORD")
    if not username or not password:
        raise MoodleError("Set MOODLE_USERNAME and MOODLE_PASSWORD in environment/.env.")
    return username, password


def login(credentials=None):
    username, password = load_credentials() if credentials is None else credentials
    credentials = None
    if not isinstance(username, str) or not isinstance(password, str) or not username or not password:
        raise MoodleError('Moodle credentials are unavailable.')
    session = requests.Session()
    try:
        response = request(session, "GET", BASE + "auth/shibboleth/index.php")
        destination, state_fields = login_submission(response)
        response = request(session, "POST", destination, data={
            "username": username, "password": password,
            **state_fields,
        })
        username = password = None
        soup = BeautifulSoup(response.text, "html.parser")
        field = soup.find("input", attrs={"name": "SAMLResponse"})
        form = field.find_parent("form") if field else None
        if form is None or not form.get("action"):
            raise MoodleError("Login failed: SAML response form not found.")
        destination = urljoin(response.url, form["action"])
        if (urlsplit(destination).scheme, urlsplit(destination).netloc) != (
            "https", urlsplit(BASE).netloc
        ):
            raise MoodleError("Unexpected SAML destination origin.")
        request(session, "POST", destination, data={
            "SAMLResponse": require_input(form, "SAMLResponse"),
            "RelayState": require_input(form, "RelayState"),
        }).close()
        response = request(session, "GET", BASE + "my/")
        if not authenticated(response.text):
            raise MoodleError("Login could not be verified using Moodle's logout link.")
        return session
    except Exception:
        session.close()
        raise
