"""Authenticated Calendar export bounds, separate from official teaching weeks."""
from datetime import date, datetime
from time import monotonic
from urllib.parse import urlsplit
import re
import requests
from companion.calendar_api import CalendarReader, CalendarError
from .timeline import BrowsingRange


def query_anchor(term_label):
    match = re.fullmatch(r'(20\d{2})/(\d{2}|20\d{2})/([12])', term_label)
    if not match:
        raise CalendarError('selection')
    first, last, half = match.groups()
    following = int(first) + 1
    if int(last) != (following if len(last) == 4 else following % 100):
        raise CalendarError('selection')
    # A point used to ask Neptun which export interval contains the chosen
    # academic half. It is NOT used as the returned bound or a fallback.
    return date(int(first), 9, 1) if half == '1' else date(following, 2, 1)


def parse_interval(data, anchor):
    if isinstance(data, list) and len(data) == 1:
        data = data[0]
    if not isinstance(data, dict):
        raise CalendarError('format')
    try:
        def parsed(key):
            value = data[key]
            if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?)?', value):
                raise ValueError()
            return datetime.fromisoformat(value).date()
        result = BrowsingRange(parsed('startingDate'), parsed('endingDate'))
        if not result.start <= anchor <= result.end:
            raise ValueError()
        return result
    except (KeyError, ValueError, TypeError):
        raise CalendarError('format') from None


class ExportIntervalReader(CalendarReader):
    def __init__(self, access, auth_generation=0, *, clock=monotonic):
        super().__init__(access, auth_generation, clock=clock)
        self._interval_cache = {}

    def read(self, term_id, term_label, cancelled, *, refresh=False):
        self._check()
        if cancelled.is_set():
            raise CalendarError('cancelled')
        anchor = query_anchor(term_label)
        trainings = tuple(t.source_id for t in self.list_trainings(refresh=True) if t.active)
        if len(trainings) != 1 or not term_id:
            raise CalendarError('selection')
        key = (self._auth_generation, str(term_id), term_label, trainings)
        cached = self._interval_cache.get(key)
        if not refresh and cached and self._clock() - cached[0] < 300:
            return cached[1]
        self._interval_cache.pop(key, None)
        result = self._call(lambda session: self._fetch(session, anchor, cancelled))
        if cancelled.is_set():
            raise CalendarError('cancelled')
        self._interval_cache[key] = (self._clock(), result)
        return result

    def _fetch(self, session, anchor, cancelled):
        from neptun_session import BASE_URL
        url = BASE_URL + '/Calendar/GetExportTermInterval'
        response = None
        try:
            params = {'startingDate': str(anchor) + 'T00:00:00', 'endingDate': str(anchor) + 'T23:59:59'}
            response = session.get(url, params=params, timeout=15, allow_redirects=False)
            self._check()
            if cancelled.is_set():
                raise CalendarError('cancelled')
            if response.status_code in (401, 403):
                raise CalendarError('auth_required')
            actual, expected = urlsplit(response.url), urlsplit(url)
            if response.history or 300 <= response.status_code < 400 or (
                    actual.scheme, actual.netloc, actual.path) != (expected.scheme, expected.netloc, expected.path):
                raise CalendarError('redirect')
            if response.status_code != 200:
                raise CalendarError('http')
            body = response.json()
            if not isinstance(body, dict) or 'notification' not in body or 'data' not in body:
                raise CalendarError('format')
            notes = body['notification']
            if notes is not None:
                if not isinstance(notes, list) or any(not isinstance(n, dict) or type(n.get('type')) is not int for n in notes):
                    raise CalendarError('format')
                if any(n['type'] == 3 for n in notes):
                    raise CalendarError('business')
            return parse_interval(body['data'], anchor)
        except CalendarError:
            raise
        except requests.Timeout:
            raise CalendarError('timeout') from None
        except requests.RequestException:
            raise CalendarError('network') from None
        except Exception:
            raise CalendarError('format') from None
        finally:
            if response is not None:
                response.close()
