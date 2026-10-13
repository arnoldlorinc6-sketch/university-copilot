"""Temporary, allowlisted keepalive measurements; never persist response data."""
import json
from pathlib import Path


REPORT_PATH = Path(__file__).resolve().parent.parent / 'debug' / 'keepalive_diagnostic.json'
ERRORS = frozenset({
    'http_401', 'http_403', 'http_5xx', 'http_error', 'network_error',
    'missing_token', 'browser_page_unavailable', 'calendar_activity_failed',
    'refresh_failed', 'invalid_response', 'storage_update_failed',
    'timeout', 'cancelled', 'pending',
})


def http_error(status):
    if status in (401, 403):
        return f'http_{status}'
    return 'http_5xx' if type(status) is int and 500 <= status <= 599 else 'http_error'


def context_result(browser=False, error='pending'):
    result = dict(refresh_http_status=None, new_token_received=False,
                  session_timeout_minutes=None, calendar_activity_http_status=None)
    if browser:
        result['browser_token_storage_updated'] = False
    result.update(ok=False, error_category=error)
    return result


def sanitize(value, browser=False):
    """Rebuild the exact schema; unknown values and extra keys cannot reach disk."""
    result = context_result(browser, 'invalid_response')
    if not isinstance(value, dict):
        return result
    for key in ('refresh_http_status', 'calendar_activity_http_status'):
        status = value.get(key)
        if type(status) is int and 100 <= status <= 599:
            result[key] = status
    minutes = value.get('session_timeout_minutes')
    if type(minutes) in (int, float) and 0 < minutes <= 10080:
        result['session_timeout_minutes'] = minutes
    result['new_token_received'] = value.get('new_token_received') is True
    if browser:
        result['browser_token_storage_updated'] = value.get('browser_token_storage_updated') is True
    probe = result['calendar_activity_http_status']
    result['ok'] = (value.get('ok') is True and result['refresh_http_status'] == 200
                    and result['new_token_received'] and probe is not None and 200 <= probe < 300
                    and (not browser or result['browser_token_storage_updated']))
    error = value.get('error_category')
    result['error_category'] = None if result['ok'] else (error if isinstance(error, str) and error in ERRORS else 'invalid_response')
    return result


class DiagnosticReport:
    def __init__(self, path=REPORT_PATH):
        self.path = Path(path)
        self.entries = []

    def reset(self):
        self.entries = []
        self._write()

    def record(self, attempt, elapsed, api, browser):
        api, browser = sanitize(api), sanitize(browser, True)
        entry = dict(elapsed_seconds=round(max(0, elapsed), 2), api_agent=api,
                     embedded_browser=browser, overall_ok=api['ok'] and browser['ok'])
        if attempt == len(self.entries) + 1:
            self.entries.append(entry)
        else:
            self.entries[attempt - 1] = entry
        self._write()

    def _write(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(self.entries, ensure_ascii=True, indent=2) + '\n', encoding='utf-8')
        temporary.replace(self.path)
