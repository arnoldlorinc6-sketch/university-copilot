"""Explicit independent Neptun and API-agent authentication states."""
import logging

from PySide6.QtCore import QObject, QTimer, Signal


logger = logging.getLogger(__name__)


class LoginCoordinator(QObject):
    login_finished = Signal(bool, str)
    ready_changed = Signal(bool)
    stage_changed = Signal(str)
    statuses_changed = Signal(str, str)
    manual_required = Signal(str)
    show_browser_on_failure = False

    def __init__(self, api, browser, parent=None):
        super().__init__(parent)
        self.api, self.browser = api, browser
        self.phase = "idle"
        self.busy = self.ready = False
        self.stage = "Preparing Neptun and API agent…"
        self.neptun_status = self.api_status = "preparing"
        self._api_result = self._browser_result = None
        self._blocked = False
        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self._timed_out)
        api.prepared.connect(self._api_prepared)
        api.login_finished.connect(self._api_finished)
        api.verifying.connect(self._api_verifying)
        api.idle.connect(self._resume_retry)
        api.challenge_detected.connect(self._late_challenge)
        browser.finished.connect(self._browser_finished)
        browser.ready_changed.connect(self._browser_ready)

    @property
    def can_retry(self):
        return self.phase in ("failed", "partial", "manual_neptun") and not (self._blocked or self.api.challenge or self.browser.challenge)

    def _status(self, message):
        self.stage = message
        self.statuses_changed.emit(self.neptun_status, self.api_status)
        self.stage_changed.emit(message)

    def prepare(self):
        if self.api.busy or self.phase not in ("idle", "resetting"):
            return
        self.phase = "preparing"
        self.busy = True
        self.ready = False
        self._api_result = self._browser_result = None
        self.neptun_status = self.api_status = "preparing"
        self.ready_changed.emit(False)
        self._status("Preparing Neptun and API agent…")
        self._timeout.start(45000)
        self.api.prepare()
        if self.phase == "preparing":
            self.browser.prepare()

    def _api_prepared(self, success, message):
        if self.phase not in ("preparing", "manual_neptun"):
            return
        logger.info("API first authentication phase passed: %s", bool(success))
        self.api_status = "awaiting TOTP" if success else "failed"
        if not success:
            self._preparation_failed(message)
        elif self.phase == "manual_neptun":
            self._manual_neptun_authenticated()
        else:
            self._barrier()

    def _browser_ready(self, ready):
        if self.phase == "preparing" and ready:
            self.neptun_status = "awaiting TOTP"
            self._barrier()
        # False is followed by a concrete completion/failure signal. Do not
        # infer failure from readiness becoming false during normal submission.

    def _barrier(self):
        if self.api.ready and self.browser.ready:
            self.phase = "ready"
            self.ready = True
            self.busy = False
            self._timeout.start(120000)
            self._status("Ready for TOTP")
            self.ready_changed.emit(True)
        else:
            self._status("Waiting for both sessions to reach TOTP…")

    def login(self, code):
        if self.phase != "ready" or not self.ready:
            return
        if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
            return
        self.phase = "signing"
        self.busy = True
        self.ready = False
        self.ready_changed.emit(False)
        self.neptun_status = "preparing"
        self.api_status = "verifying"
        self._status("Signing in…")
        self._timeout.start(45000)
        logger.info("Copilot received TOTP; API second authentication phase starting")
        self.api.login(code)
        self.browser.start(code)

    def _api_verifying(self):
        if self.phase == "signing":
            logger.info("API second authentication phase passed; training verification starting")
            self.api_status = "verifying"
            self._status("Verifying API agent with the active-training read…")

    def _api_finished(self, success, message):
        if self.phase != "signing":
            return
        self._api_result = success
        logger.info("API login including training verification succeeded: %s", bool(success))
        self.api_status = "authenticated" if success else "failed"
        self._settle()

    def _browser_finished(self, success, message):
        if self.phase in ("closed", "resetting", "idle", "connected"):
            return
        if self._browser_result is True and not success:
            return
        if self.phase in ("failed", "partial") and not success:
            return
        self._browser_result = success
        self.neptun_status = "authenticated" if success else "failed"
        if self.phase in ("preparing", "ready"):
            if success:
                self._manual_neptun_authenticated()
            else:
                self._preparation_failed(message or "Preparation changed; retry the full login flow.")
        elif self.phase == "manual_neptun":
            return
        else:
            self._settle()

    def _manual_neptun_authenticated(self):
        # A browser-only login did not submit an API code. Preserve the pending
        # first phase until explicit retry or expiry, without claiming failure.
        self.phase = "manual_neptun"
        self.busy = self.ready = False
        self.ready_changed.emit(False)
        self.api_status = "awaiting code—not submitted" if self.api.ready else "preparing; code not submitted"
        self._timeout.start(120000)
        logger.info("Neptun authenticated manually; API TOTP not submitted")
        self._status("Neptun connected; API code not submitted. Retry both logins and enter a fresh code in Copilot.")
        self.login_finished.emit(False, self.stage)

    def _settle(self):
        if self._api_result is None or self._browser_result is None:
            self._status("Waiting for the independent login results…")
            return
        self._timeout.stop()
        self.busy = False
        if self._api_result and self._browser_result:
            self.phase = "connected"
            self._status("Connected")
            self.login_finished.emit(True, "")
        else:
            self.phase = "partial" if self._api_result or self._browser_result else "failed"
            if self._browser_result:
                message = "Neptun connected; API agent unavailable"
            elif self._api_result:
                message = "API agent connected; Neptun unavailable"
            else:
                message = "Neither session connected. Retry the full preparation flow with a fresh code."
            if self.api.challenge or self.browser.challenge:
                message += ". Manual completion is required; automation stopped."
            self._status(message)
            self.login_finished.emit(False, message)

    def _preparation_failed(self, message):
        self._blocked = self._blocked or self.api.challenge or self.browser.challenge
        self.phase = "partial" if self._browser_result is True else "failed"
        self.busy = self.ready = False
        self._timeout.stop()
        self.ready_changed.emit(False)
        if self._browser_result is not True:
            self.neptun_status = "failed"
            self._browser_result = False
            self.browser.cancel()
        self.api_status = "failed"
        self._api_result = False
        self.api.reset()
        self._status("Neptun connected; API agent unavailable" if self._browser_result is True else message or "Preparation failed. No code was submitted.")
        self.login_finished.emit(False, self.stage)

    def _timed_out(self):
        if self.phase == "manual_neptun":
            self.api.reset()
            self.phase = "partial"
            self.api_status = "code not submitted; preparation expired"
            self._status("Neptun connected; API preparation expired without a code. Retry both logins through Copilot.")
            self.login_finished.emit(False, self.stage)
        elif self.phase in ("preparing", "ready"):
            self._preparation_failed("Preparation timed out. No code will be requested.")
        elif self.phase == "signing":
            if self._api_result is None:
                self.api.reset()
                self._api_result = False
                self.api_status = "failed"
            if self._browser_result is None:
                self._browser_result = False
                self.neptun_status = "failed"
                self.browser.cancel()
            self._settle()

    def retry(self):
        if not self.can_retry:
            return
        self.phase = "resetting"
        self.busy = True
        self.ready = False
        self.ready_changed.emit(False)
        self.api.reset()
        self.browser.reset()
        self.neptun_status = self.api_status = "preparing"
        self._status("Restarting both preparations; a new code will be required…")
        self._resume_retry()

    def _resume_retry(self):
        if self.phase == "resetting" and not self.api.busy:
            self.prepare()

    def _late_challenge(self):
        self._blocked = True
        if self.phase == "resetting":
            self.phase = "failed"
            self.busy = False
            self.browser.cancel()
            self.api_status = "failed"
            self._status("Manual completion required; automatic retry stopped.")
            self.login_finished.emit(False, self.stage)
        elif self.phase in ("partial", "failed"):
            self._status(self.stage + ". Manual completion required; retry is disabled.")
            self.login_finished.emit(False, self.stage)

    def close(self):
        self.phase = "closed"
        self._timeout.stop()
        self.browser.close()
        self.api.close()
