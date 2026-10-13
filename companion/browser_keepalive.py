"""In-page refresh and Calendar activity; only safe measurements leave JS."""
import json
import time
from PySide6.QtCore import QObject, QTimer, Signal
from companion.browser_scripts import PROBE
from companion.keepalive_diagnostic import context_result, sanitize


GUARD = "location.origin === 'https://neptunweb.semmelweis.hu' && location.pathname.startsWith('/hallgato/')"
AUTH_PROBE = "(() => { if (!(" + GUARD + ")) return 'logged_out'; " + \
    "if (document.readyState !== 'complete') return 'loading'; " + \
    "if (!sessionStorage.getItem('access_token')) return 'logged_out'; " + \
    "const state = (" + PROBE + "); return state === 'authenticated' ? 'active' : " + \
    "(['credentials', 'two_factor', 'captcha'].includes(state) ? 'logged_out' : 'loading'); })()"


def refresh_script(job_id):
    return "(() => { const id = " + json.dumps(job_id) + ";" + r"""
    if (!(GUARD)) return 'failed';
    if (window.__copilotRefreshJob && window.__copilotRefreshJob.active) return 'failed';
    const job = {id, active: true, result: 'pending', abort: new AbortController()};
    const measurement = {
        refresh_http_status: null, new_token_received: false,
        session_timeout_minutes: null, calendar_activity_http_status: null,
        browser_token_storage_updated: false, ok: false, error_category: 'pending'
    };
    job.measurement = measurement;
    const httpError = status => status === 401 ? 'http_401' : status === 403 ? 'http_403' :
        status >= 500 && status <= 599 ? 'http_5xx' : 'http_error';
    window.__copilotRefreshJob = job;
    (async () => {
        const timeout = setTimeout(() => job.abort.abort(), 15000);
        try {
            measurement.error_category = 'storage_update_failed';
            const token = sessionStorage.getItem('access_token');
            measurement.error_category = 'missing_token';
            if (!token) throw new Error('failed');
            measurement.error_category = 'network_error';
            const response = await fetch('/hallgato/api/Account/GetNewTokens', {
                method: 'POST', credentials: 'include', redirect: 'error',
                headers: {Authorization: 'Bearer ' + token, Accept: 'application/json',
                          'Content-Type': 'application/json'},
                body: '{}', signal: job.abort.signal
            });
            measurement.refresh_http_status = response.status;
            if (!response.ok) {
                measurement.error_category = httpError(response.status);
                throw new Error('failed');
            }
            measurement.error_category = 'invalid_response';
            const data = await response.json();
            if (!data || typeof data !== 'object' || Array.isArray(data)) throw new Error('failed');
            measurement.new_token_received = typeof data.accessToken === 'string' && !!data.accessToken;
            const minutes = data.sessionTimeoutInMinutes;
            if (typeof minutes === 'number' && Number.isFinite(minutes) && minutes > 0 && minutes <= 10080)
                measurement.session_timeout_minutes = minutes;
            measurement.error_category = 'missing_token';
            if (typeof data.accessToken !== 'string' || !data.accessToken) throw new Error('failed');
            if (!job.active || job.abort.signal.aborted || !(GUARD) ||
                !sessionStorage.getItem('access_token')) {
                measurement.error_category = 'browser_page_unavailable';
                throw new Error('failed');
            }
            // Keep the bearer inside the page. No expiry-storage format has been
            // validated in this app, so leave those unrelated entries untouched.
            measurement.error_category = 'storage_update_failed';
            sessionStorage.setItem('access_token', data.accessToken);
            measurement.browser_token_storage_updated = sessionStorage.getItem('access_token') === data.accessToken;
            if (!measurement.browser_token_storage_updated) throw new Error('failed');
            measurement.error_category = 'network_error';
            const activity = await fetch('/hallgato/api/Calendar/GetNewAllAppointmentInvitations', {
                method: 'GET', credentials: 'include', redirect: 'error',
                headers: {Authorization: 'Bearer ' + sessionStorage.getItem('access_token'),
                          Accept: 'application/json'}, signal: job.abort.signal
            });
            measurement.calendar_activity_http_status = activity.status;
            if (!activity.ok) {
                measurement.error_category = httpError(activity.status);
                throw new Error('failed');
            }
            // Parse and discard locally. No Calendar data crosses the Qt boundary.
            measurement.error_category = 'invalid_response';
            if (activity.status !== 204 && activity.status !== 205) await activity.json();
            if (!job.active || job.abort.signal.aborted) return;
            measurement.ok = true;
            measurement.error_category = null;
            job.result = 'ok';
        } catch (_) {
            if (job.active) {
                measurement.ok = false;
                if (job.abort.signal.aborted) measurement.error_category = 'timeout';
                else if (measurement.error_category === 'pending') measurement.error_category = 'network_error';
                job.result = 'failed';
            }
        } finally {
            clearTimeout(timeout);
        }
    })();
    return 'started';
})()
""".replace("GUARD", GUARD)


def result_script(job_id):
    return "(() => { if (!(" + GUARD + ")) return 'failed'; const job = window.__copilotRefreshJob; " + \
        "if (!job || job.id !== " + json.dumps(job_id) + ") return 'failed'; " + \
        r"""
        const m = job.measurement;
        const status = value => Number.isInteger(value) && value >= 100 && value <= 599 ? value : null;
        const errors = ['http_401', 'http_403', 'http_5xx', 'http_error', 'network_error',
            'missing_token', 'browser_page_unavailable', 'invalid_response',
            'storage_update_failed', 'timeout', 'cancelled', 'pending'];
        return JSON.stringify({
            refresh_http_status: status(m.refresh_http_status),
            new_token_received: m.new_token_received === true,
            session_timeout_minutes: typeof m.session_timeout_minutes === 'number' &&
                m.session_timeout_minutes > 0 && m.session_timeout_minutes <= 10080 ? m.session_timeout_minutes : null,
            calendar_activity_http_status: status(m.calendar_activity_http_status),
            browser_token_storage_updated: m.browser_token_storage_updated === true,
            ok: job.result !== 'pending' && m.ok === true,
            error_category: job.result === 'pending' ? 'pending' : m.ok === true ? null :
                errors.includes(m.error_category) ? m.error_category : 'invalid_response'
        }); })()"""


def cancel_script(job_id):
    return "(() => { if (!(" + GUARD + ")) return; const job = window.__copilotRefreshJob; " + \
        "if (job && job.id === " + json.dumps(job_id) + ") { job.active = false; job.abort.abort(); " + \
        "delete window.__copilotRefreshJob; } })()"


class BrowserKeepalive(QObject):
    availability_changed = Signal(bool)
    finished = Signal(bool)

    def __init__(self, page_provider, parent=None):
        super().__init__(parent)
        self._page_provider = page_provider
        self.available = False
        self.busy = False
        self.last_diagnostic = context_result(True)
        self._closed = False
        self._job = 0
        self._page = None
        self._probe_pending = self._result_pending = False
        self._deadline = 0
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._next_probe = 0

    @staticmethod
    def _trusted(page):
        if page is None:
            return False
        try:
            url = page.url()
        except RuntimeError:
            return False
        return (url.scheme() == 'https' and url.host() == 'neptunweb.semmelweis.hu'
                and url.port(-1) in (-1, 443) and url.path().startswith('/hallgato/'))

    def _available(self, value):
        if self.available != value:
            self.available = value
            self.availability_changed.emit(value)

    def _tick(self):
        if self._closed:
            return
        page = self._page_provider()
        if not self._trusted(page):
            self._available(False)
            if self.busy:
                self._finish(False)
            return
        now = time.monotonic()
        if now >= self._next_probe and not self._probe_pending:
            self._next_probe = now + 1
            self._probe_pending = True
            def observed(result):
                self._probe_pending = False
                if self._closed or page is not self._page_provider():
                    return
                if result == 'active':
                    self._available(True)
                elif result == 'logged_out':
                    self._available(False)
                    if self.busy:
                        self._finish(False)
            try:
                page.runJavaScript(AUTH_PROBE, observed)
            except Exception:
                self._probe_pending = False
                self._available(False)
        if self.busy:
            if page is not self._page or now >= self._deadline:
                self._finish(False, 'timeout' if page is self._page else 'browser_page_unavailable')
            elif not self._result_pending:
                self._result_pending = True
                job = self._job
                def received(result):
                    if job != self._job or not self.busy:
                        return
                    self._result_pending = False
                    if isinstance(result, str) and result.startswith('{'):
                        try:
                            measurement = json.loads(result)
                        except (ValueError, TypeError):
                            self._finish(False, 'invalid_response')
                            return
                        self.last_diagnostic = sanitize(measurement, True)
                        if self.last_diagnostic['error_category'] != 'pending':
                            self._finish(self.last_diagnostic['ok'], None)
                    elif result == 'failed':
                        self._finish(False)
                try:
                    page.runJavaScript(result_script(job), received)
                except Exception:
                    self._finish(False)

    def start(self):
        if self.busy:
            return
        self.last_diagnostic = context_result(True)
        page = self._page_provider()
        if self._closed or not self.available or not self._trusted(page):
            self.last_diagnostic['error_category'] = 'browser_page_unavailable'
            self.finished.emit(False)
            return
        self._job += 1
        job = self._job
        self._page = page
        self.busy = True
        self._result_pending = True
        self._deadline = time.monotonic() + 25
        def started(result):
            if job != self._job or not self.busy:
                return
            self._result_pending = False
            if result != 'started':
                self._finish(False)
        try:
            page.runJavaScript(refresh_script(job), started)
        except Exception:
            self._finish(False)

    def _finish(self, success, error='browser_page_unavailable'):
        if error is not None and not success:
            self.last_diagnostic.update(ok=False, error_category=error)
        self.cancel()
        self.finished.emit(success)

    def cancel(self):
        if self.busy and self._trusted(self._page):
            try:
                self._page.runJavaScript(cancel_script(self._job))
            except Exception:
                pass
        self._job += 1
        self.busy = False
        self._result_pending = False

    def close(self):
        self._closed = True
        self._timer.stop()
        self.cancel()
