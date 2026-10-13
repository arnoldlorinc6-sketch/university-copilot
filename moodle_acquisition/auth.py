"""The verified requests/SimpleSAML/ACS flow, without diagnostic secret output."""
import os
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

BASE = "https://itc.semmelweis.hu/moodle/"
IDP = "https://seka.semmelweis.hu/simplesaml/module.php/core/loginuserpass.php"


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
        soup = BeautifulSoup(response.text, "html.parser")
        response = request(session, "POST", IDP, data={
            "username": username, "password": password,
            "AuthState": require_input(soup, "AuthState"),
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
