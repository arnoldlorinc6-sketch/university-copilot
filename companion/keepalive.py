"""User-started dual-session refresh and Calendar activity every five minutes."""
from dataclasses import dataclass
from threading import Event
import math
import time
from PySide6.QtCore import QObject, QThread, QTimer, Signal
from companion.keepalive_diagnostic import DiagnosticReport, context_result, http_error, sanitize
from companion.sleep_inhibitor import SleepInhibitor


@dataclass(frozen=True)
class KeepaliveState:
    running: bool
    can_start: bool
    remaining: int
    next_refresh: int
    api: str
    browser: str
    message: str
    cycles: int
    attempts: int
    api_successes: int
    browser_successes: int
    failed_cycles: int


class _RefreshWorker(QThread):
    def __init__(self, parent, access, generation):
        super().__init__(parent)
        self.access, self.generation = access, generation
        self.cancelled = Event()
        self.ok = False
        self.diagnostic = context_result()

    def _measure(self, session):
        from neptun_session import BASE_URL, refresh_tokens
        from requests.exceptions import RequestException, Timeout
        result = self.diagnostic
        phase = 'refresh'
        try:
            refresh_tokens(session, diagnostic=result)
            if self.cancelled.is_set():
                result['error_category'] = 'cancelled'
                return
            phase = 'calendar'
            response = session.get(BASE_URL + '/Calendar/GetNewAllAppointmentInvitations', timeout=15,
                                   allow_redirects=False, stream=True)
            try:
                result['calendar_activity_http_status'] = response.status_code
                result['ok'] = 200 <= response.status_code < 300
                result['error_category'] = None if result['ok'] else http_error(response.status_code)
            finally:
                response.close()  # No Calendar body is retained by the API agent.
        except Timeout:
            result['ok'] = False
            result['error_category'] = 'timeout'
        except RequestException:
            result['ok'] = False
            result['error_category'] = 'network_error'
        except Exception:
            result['ok'] = False
            status = result['refresh_http_status']
            result['error_category'] = ('calendar_activity_failed' if phase == 'calendar' else
                'invalid_response' if result['error_category'] == 'invalid_response' else
                http_error(status) if status is not None and status != 200 else
                'missing_token' if status == 200 and not result['new_token_received'] else 'refresh_failed')
        if self.cancelled.is_set():
            result.update(ok=False, error_category='cancelled')
        self.diagnostic = sanitize(result)

    def run(self):
        try:
            self.access.call(self._measure, self.cancelled)
            self.ok = self.diagnostic['ok'] and not self.cancelled.is_set()
        except Exception:
            self.diagnostic['error_category'] = 'cancelled' if self.cancelled.is_set() else 'refresh_failed'
        finally:
            self.access = None


class KeepaliveController(QObject):
    changed = Signal(object)
    CADENCE = 300

    def __init__(self, owner, browser, clock=time.monotonic, report=None, sleep_inhibitor=None):
        super().__init__(owner)
        self.owner, self.browser, self._clock = owner, browser, clock
        self.sleep_inhibitor = sleep_inhibitor if sleep_inhibitor is not None else SleepInhibitor()
        self.running = False
        self._closed = self._blocked = False
        self._worker = None
        self._generation = 0
        self._end = self._next = self._cycle_deadline = 0
        self._api_result = self._browser_result = None
        self._in_cycle = False
        self.cycles = 0
        self.attempts = self.api_successes = self.browser_successes = self.failed_cycles = 0
        self._report = report if report is not None else DiagnosticReport()
        self._report_error = False
        self._started_at = 0
        self._api_diagnostic = context_result()
        self._browser_diagnostic = context_result(True)
        self.api_status = 'active' if owner.authenticated else 'unavailable'
        self.browser_status = 'active' if browser.available else 'unavailable'
        self.message = 'Start after both sessions have completed normal login.'
        browser.finished.connect(self._browser_finished)
        browser.availability_changed.connect(self._browser_available)
        owner.login_finished.connect(self._login_finished)
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    @property
    def state(self):
        now = self._clock()
        return KeepaliveState(self.running,
            not (self._closed or self._blocked or self.running or self._worker or self.browser.busy)
            and self.owner.authenticated and self.browser.available,
            max(0, math.ceil(self._end - now)) if self.running else 0,
            max(0, math.ceil(self._next - now)) if self.running else 0,
            self.api_status, self.browser_status,
            self.message + (' ' + self.sleep_inhibitor.status if self.sleep_inhibitor.status else '')
            + (' Diagnostic report could not be written.' if self._report_error else ''),
            self.cycles, self.attempts, self.api_successes, self.browser_successes, self.failed_cycles)

    def _record(self):
        try:
            self._report.record(self.attempts, self._clock() - self._started_at,
                                self._api_diagnostic, self._browser_diagnostic)
        except OSError:
            self._report_error = True

    def _publish(self):
        self.changed.emit(self.state)

    def _login_finished(self, success, message):
        if success:
            self._blocked = False
            self.api_status = 'active'
            self.browser_status = 'active' if self.browser.available else 'unavailable'
            self.message = 'Ready when both sessions are authenticated.'
        self._publish()

    def _browser_available(self, available):
        if self.running and not available:
            self._fail('browser', 'Embedded Neptun logged out or became unavailable. Complete normal login before starting again.')
        elif not self._blocked:
            self.browser_status = 'active' if available else 'unavailable'
            self._publish()

    def start(self, minutes):
        if type(minutes) is not int or not 1 <= minutes <= 120:
            return
        if not self.state.can_start:
            if self._blocked:
                self.message = 'A refresh failed. Complete normal login before starting a fresh run.'
            else:
                missing = []
                if not self.owner.authenticated:
                    missing.append('API agent')
                if not self.browser.available:
                    missing.append('Embedded Neptun')
                self.message = ('Normal login required: ' + ', '.join(missing)) if missing else 'A session operation is still finishing.'
            self._publish()
            return
        self._generation += 1
        self.running = True
        self.sleep_inhibitor.acquire()
        self.cycles = 0
        self.attempts = self.api_successes = self.browser_successes = self.failed_cycles = 0
        self._started_at = self._clock()
        self._report_error = False
        try:
            self._report.reset()
        except OSError:
            self._report_error = True
        self.api_status = self.browser_status = 'active'
        self._end = self._clock() + minutes * 60
        self._next = self._started_at  # One immediate cycle, then five-minute slots.
        self._tick()

    def _tick(self):
        if self._closed:
            return
        now = self._clock()
        if self.running:
            if now >= self._end:
                self.stop('Keepalive duration completed.')
                return
            if not self.owner.authenticated:
                self.session_reset()
                return
            if self._in_cycle and now >= self._cycle_deadline:
                if self._api_result is None:
                    self.api_status = 'failed'
                    self._api_diagnostic['error_category'] = 'timeout'
                if self._browser_result is None:
                    self.browser_status = 'failed'
                    self._browser_diagnostic['error_category'] = 'timeout'
                self._blocked = True
                self.stop('Refresh timed out. Complete normal login before starting again.')
                return
            if not self._in_cycle and self._worker is None and now >= self._next:
                self._in_cycle = True
                self._api_result = self._browser_result = None
                self.attempts += 1
                self._api_diagnostic = context_result()
                self._browser_diagnostic = context_result(True)
                self._record()
                self._cycle_deadline = min(self._end, now + 60)
                self._next = self._started_at + (math.floor((now - self._started_at) / self.CADENCE) + 1) * self.CADENCE
                self.message = 'Refreshing both sessions independently…'
                self._worker = _RefreshWorker(self, self.owner.session_access, self._generation)
                self._worker.finished.connect(self._api_finished)
                self._worker.start()
                self.browser.start()
        elif not self._blocked:
            missing = []
            if not self.owner.authenticated:
                missing.append('API agent')
            if not self.browser.available:
                missing.append('Embedded Neptun')
            if missing:
                self.message = 'Normal login required: ' + ', '.join(missing)
        self._publish()

    def _api_finished(self):
        if self._worker is None:
            return
        worker, self._worker = self._worker, None
        worker.deleteLater()
        if self.running and worker.generation == self._generation:
            self._api_diagnostic = sanitize(worker.diagnostic)
            self._api_result = worker.ok and self._api_diagnostic['ok']
            self.api_successes += int(self._api_diagnostic['ok'])
            self._record()
            if not self._api_result:
                self._fail('api', 'API-agent refresh or Calendar activity failed. Complete normal login before starting again.')
            else:
                self._settle()
        self._publish()

    def _browser_finished(self, success):
        if not self.running or not self._in_cycle:
            return
        self._browser_diagnostic = sanitize(self.browser.last_diagnostic, True)
        self._browser_result = success and self._browser_diagnostic['ok']
        self.browser_successes += int(self._browser_diagnostic['ok'])
        self._record()
        if not self._browser_result:
            self._fail('browser', 'Embedded Neptun refresh or Calendar activity failed. Complete normal login before starting again.')
        else:
            self._settle()

    def _settle(self):
        if self._api_result is True and self._browser_result is True:
            self.cycles += 1
            self._in_cycle = False
            self.message = 'Both sessions refreshed and independently verified Calendar activity.'
            self._publish()

    def _fail(self, context, message):
        if context == 'api':
            self.api_status = 'failed'
        else:
            self.browser_status = 'failed'
            if self._in_cycle and self._browser_result is None:
                self._browser_diagnostic['error_category'] = 'browser_page_unavailable'
        self._blocked = True
        self.stop(message)

    def stop(self, message='Keepalive stopped.'):
        if self._in_cycle:
            if self._api_result is None and self._worker is not None:
                result = sanitize(self._worker.diagnostic)
                if self._api_diagnostic['error_category'] != 'pending':
                    result.update(ok=False, error_category=self._api_diagnostic['error_category'])
                self._api_diagnostic = result
                self.api_successes += int(result['ok'])
            if self._browser_result is None:
                result = sanitize(self.browser.last_diagnostic, True)
                if self._browser_diagnostic['error_category'] != 'pending':
                    result.update(ok=False, error_category=self._browser_diagnostic['error_category'])
                self._browser_diagnostic = result
                self.browser_successes += int(result['ok'])
            # Stop remains immediate. Pending contexts are explicitly unverified,
            # never inferred successful from a timer or a previously valid token.
            for result in (self._api_diagnostic, self._browser_diagnostic):
                if result['error_category'] == 'pending':
                    result['error_category'] = 'cancelled'
            if self._api_diagnostic['ok'] and self._browser_diagnostic['ok']:
                self.cycles += 1
            else:
                self.failed_cycles += 1
            self._record()
        self.running = False
        self.sleep_inhibitor.release()
        self._generation += 1
        self._in_cycle = False
        if self._worker is not None:
            self._worker.cancelled.set()
        self.browser.cancel()
        self.message = message
        self._publish()

    def session_reset(self):
        self.api_status = 'unavailable'
        self.stop('API session ended. Normal login is required.')

    def close(self):
        self._closed = True
        self._timer.stop()
        self.stop('Keepalive closed.')
        self.browser.close()
        if self._worker is not None:
            self._worker.wait()
            self._worker.finished.disconnect(self._api_finished)
            self._api_finished()
