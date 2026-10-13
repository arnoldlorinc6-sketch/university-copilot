"""Bounded authenticated assignment reads. No alternate authentication or redirects."""
import json
import re
import time
from urllib.parse import parse_qs, urljoin, urlsplit

from .auth import BASE, authenticated, request


METHODS = frozenset({'core_courseformat_get_state', 'core_calendar_get_calendar_upcoming_view',
                     'core_calendar_get_action_events_by_course', 'core_get_fragment'})


class ReadFailure(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def numeric_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ReadFailure('invalid_id')
    if not re.fullmatch(r'[1-9][0-9]{0,10}', str(value)):
        raise ReadFailure('invalid_id')
    return int(value)


def assignment_id(url, base=BASE):
    """Accept only a canonical same-origin assignment navigation, never an action URL."""
    if not isinstance(url, str):
        raise ReadFailure('invalid_assignment_url')
    p, root = urlsplit(urljoin(base, url)), urlsplit(BASE)
    q = parse_qs(p.query, keep_blank_values=True)
    if (p.scheme, p.netloc, p.path) != ('https', root.netloc, root.path + 'mod/assign/view.php') or (
            p.username or p.password or p.fragment or set(q) != {'id'} or len(q['id']) != 1):
        raise ReadFailure('invalid_assignment_url')
    return numeric_id(q['id'][0])


class AssignmentTransport:
    def __init__(self, client, cancelled=lambda: False, max_requests=60, seconds=180):
        if client.base != BASE:
            raise ReadFailure('invalid_origin')
        self.client, self.cancelled = client, cancelled
        self.remaining = max_requests
        self.deadline = time.monotonic() + seconds

    def check(self):
        if self.cancelled():
            raise ReadFailure('cancelled')
        if self.remaining <= 0 or time.monotonic() >= self.deadline:
            raise ReadFailure('read_limit')

    def validate(self, method, url):
        p, root = urlsplit(url), urlsplit(BASE)
        if p.scheme != 'https' or p.netloc != root.netloc or p.username or p.password or p.fragment:
            raise ReadFailure('invalid_origin')
        if method == 'POST' and url == BASE + 'lib/ajax/service.php':
            return
        if method == 'GET' and url in (BASE, BASE + 'my/'):
            return
        if method == 'GET' and p.path in (root.path + 'course/view.php', root.path + 'mod/assign/view.php'):
            q = parse_qs(p.query, keep_blank_values=True)
            if set(q) == {'id'} and len(q['id']) == 1:
                numeric_id(q['id'][0])
                return
        raise ReadFailure('invalid_read_target')

    def fetch(self, method, url, **kwargs):
        self.check()
        self.validate(method, url)
        self.remaining -= 1
        try:
            with request(self.client.session, method, url, allow_redirects=False, **kwargs) as response:
                if 300 <= response.status_code < 400:
                    target = urlsplit(urljoin(url, response.headers.get('Location', '')))
                    if any(x in target.path.lower() for x in ('/login/', '/auth/', '/simplesaml/', '/shibboleth')):
                        raise ReadFailure('authentication_required')
                    # Even same-origin redirects are not needed by the observed read contract.
                    raise ReadFailure('redirect_rejected')
                if self.cancelled():
                    raise ReadFailure('cancelled')
                if method == 'GET':
                    html = response.text
                    if not authenticated(html):
                        raise ReadFailure('authentication_required')
                    return html
                try:
                    return response.json()
                except (ValueError, TypeError):
                    raise ReadFailure('unsupported_response') from None
        except ReadFailure:
            raise
        except Exception:
            raise ReadFailure('read_failed') from None

    def html(self, path):
        return self.fetch('GET', BASE + path)

    def ajax(self, method, args, page):
        if method not in METHODS:
            raise ReadFailure('invalid_read_method')
        if method == 'core_get_fragment' and (args.get('component'), args.get('callback')) != ('format_tiles', 'get_cm_list'):
            raise ReadFailure('invalid_read_method')
        match = re.search(r'["\']sesskey["\']\s*:\s*["\']([^"\']+)["\']', page)
        if not match:
            raise ReadFailure('authentication_required')
        body = self.fetch('POST', BASE + 'lib/ajax/service.php',
                          params={'sesskey': match[1], 'info': method},
                          json=[{'index': 0, 'methodname': method, 'args': args}])
        if not isinstance(body, list) or len(body) != 1 or not isinstance(body[0], dict):
            raise ReadFailure('unsupported_response')
        envelope = body[0]
        if envelope.get('error') is not False:
            error = envelope.get('exception')
            code = error.get('errorcode') if isinstance(error, dict) else None
            if code in ('invalidsesskey', 'requireloginerror', 'notloggedin', 'sessionerror'):
                raise ReadFailure('authentication_required')
            raise ReadFailure('service_unavailable')
        data = envelope.get('data')
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                raise ReadFailure('unsupported_response') from None
        if not isinstance(data, dict):
            raise ReadFailure('unsupported_response')
        return data
