"""One bounded ordinary browser login attempt, independent of the API session."""
import time
import math

from PySide6.QtCore import QObject, QThread, QTimer, Signal, QUrl

from companion.browser_scripts import PROBE, fill_script, submit_script
from companion.browser_view import LOGIN_URL


class _CredentialsWorker(QThread):
    def __init__(self, parent):
        super().__init__(parent)
        self.credentials = None

    def run(self):
        try:
            # Reuse local loading without exposing credentials to any widget/signal.
            from neptun_session import _load_credentials
            self.credentials = _load_credentials()
        except Exception:
            pass


class BrowserLoginService(QObject):
    ready_changed = Signal(bool)
    finished = Signal(bool, str)

    def __init__(self, page, parent=None, reset_page=None):
        super().__init__(parent)
        self.page = page
        self._reset_page = reset_page
        self.challenge = False
        self.ready = False
        self._phase = "idle"
        self._code = None
        self._worker = None
        self._pending = False
        self._generation = 0
        self._attempted = False
        self._loaded = False
        self._deadline = 0
        self._authenticated_checks = 0
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._poll)
        self._watch = QTimer(self)
        self._watch.setInterval(750)
        self._watch.timeout.connect(self._observe_manual_completion)
        self._watch_pending = False
        if page is not None:
            page.loadStarted.connect(self._load_started)
            page.loadFinished.connect(self._load_finished)
            page.renderProcessTerminated.connect(lambda *args: self.cancel())

    def prepare(self):
        if self.page is None:
            self._stop(False, "Browser unavailable. Repair WebEngine and restart the app.")
            return
        self.challenge = False
        self._attempted = False
        self._authenticated_checks = 0
        self._phase = "preparing"
        self._deadline = time.monotonic() + 45
        self._timer.start()
        self._poll()

    def start(self, code):
        if not self.ready or self._attempted:
            self._stop(False, "Browser not ready. Complete sign-in manually or restart with a fresh code.")
            return
        self._attempted = True
        self.ready = False
        self.ready_changed.emit(False)
        # Invalidate an observational probe that may still be queued at the gate.
        self._generation += 1
        self._pending = False
        self._phase = "filling_code"
        self._deadline = time.monotonic() + 25
        self._run(fill_script("two_factor", [code]), self._code_filled)

    def _prepare_credentials(self):
        self._phase = "credentials_loading"
        self._worker = _CredentialsWorker(self)
        self._worker.generation = self._generation
        self._worker.finished.connect(self._credentials_ready)
        self._worker.start()

    def _credentials_ready(self):
        worker = self.sender()
        if self._worker is worker:
            self._worker = None
        credentials = worker.credentials
        worker.credentials = None
        worker.deleteLater()
        if self._phase != "credentials_loading" or worker.generation != self._generation:
            return
        if credentials is None:
            self._stop(False, "Local sign-in settings could not be loaded. Complete browser sign-in manually.")
            return
        self._phase = "filling_credentials"
        self._run(fill_script("credentials", list(credentials)), self._credentials_filled)

    def _credentials_filled(self, result):
        if result != "filled":
            self._unexpected(result)
            return
        # A separate event-loop turn lets Angular update the button state.
        self._phase = "submit_credentials"

    def _code_filled(self, result):
        if result != "filled":
            self._unexpected(result)
            return
        self._phase = "submit_code"

    def _submitted(self, result):
        if result != "submitted":
            self._unexpected(result)

    def _run(self, script, callback):
        if self._pending or self.page is None or self._phase == "stopped":
            return
        if time.monotonic() >= self._deadline:
            self.cancel()
            return
        if math.isfinite(self._deadline):
            expires = int((time.time() + self._deadline - time.monotonic()) * 1000)
            script = f"(() => {{ if (Date.now() >= {expires}) return 'expired'; return ({script}); }})()"
        self._pending = True
        generation = self._generation

        def receive(result):
            if generation != self._generation:
                return
            self._pending = False
            if self._phase == "stopped":
                return
            if time.monotonic() >= self._deadline:
                self.cancel()
                return
            callback(result)

        try:
            self.page.runJavaScript(script, receive)
        except Exception:
            self._pending = False
            self.cancel()

    def _poll(self):
        if self._phase in ("idle", "stopped"):
            return
        if time.monotonic() >= self._deadline:
            self.cancel()
            return
        if self._pending:
            return
        # The initial about:blank document is not the login page. Wait for the
        # actual load before checking origin or touching any form controls.
        if not self._loaded:
            return
        if self._phase == "submit_credentials":
            self._phase = "waiting_two_factor"
            self._run(submit_script("credentials"), self._submitted)
        elif self._phase == "submit_code":
            self._phase = "waiting_authenticated"
            self._run(submit_script("two_factor"), self._submitted)
        elif self._phase not in ("credentials_loading", "filling_credentials", "filling_code"):
            self._run(PROBE, self._observed)

    def _observed(self, result):
        if result == "authenticated" and self._loaded:
            self._authenticated_checks += 1
            if self._authenticated_checks >= 2:
                self._stop(True, "")
            return
        self._authenticated_checks = 0
        if result in ("captcha", "untrusted", "error", "expired"):
            self._unexpected(result)
            return
        if self._phase == "preparing":
            if result == "credentials" and self._loaded:
                self._prepare_credentials()
        elif self._phase == "ready":
            if result != "two_factor":
                self._unexpected(result)
        elif self._phase == "waiting_two_factor":
            if result == "two_factor":
                self._phase = "ready"
                self._deadline = time.monotonic() + 120
                self.ready = True
                self.ready_changed.emit(True)
            elif result not in ("credentials", "loading"):
                self._unexpected(result)
        elif self._phase == "waiting_authenticated":
            self._authenticated_checks = 0

    def _load_started(self):
        self._loaded = False
        if self._phase == "ready":
            self._stop(False, "Browser preparation changed. Sign-in stopped.")

    def _load_finished(self, ok):
        self._loaded = ok
        if not ok and self._phase not in ("idle", "stopped"):
            self._stop(False, "Browser page could not load. Complete sign-in manually.")

    def _unexpected(self, result):
        self.challenge = result == "captcha"
        message = ("CAPTCHA or an anti-bot check appeared. Automation stopped; manual completion is required."
                   if result == "captcha" else
                   "Browser sign-in did not complete as expected. Complete it manually or restart with a fresh code.")
        self._stop(False, message)

    def cancel(self):
        if self._phase != "stopped":
            self._stop(False, "Automatic browser sign-in stopped. Complete it manually or restart with a fresh code.")

    def _stop(self, success, message):
        self._code = None
        self._phase = "stopped"
        self._generation += 1
        self._pending = False
        self.ready = False
        self._timer.stop()
        if not success and self.page is not None:
            self._authenticated_checks = 0
            self._watch.start()
        else:
            self._watch.stop()
        self.ready_changed.emit(False)
        self.finished.emit(success, message)

    def _observe_manual_completion(self):
        """Read-only DOM observation: no forms, requests, or session refresh."""
        if self.page is None or self._watch_pending:
            return
        self._watch_pending = True
        generation = self._generation
        def observed(result):
            if generation != self._generation:
                return
            self._watch_pending = False
            self._authenticated_checks = self._authenticated_checks + 1 if result == "authenticated" else 0
            if self._authenticated_checks >= 2:
                self._stop(True, "")
        try:
            self.page.runJavaScript(PROBE, observed)
        except Exception:
            self._watch_pending = False

    def close(self):
        self._watch.stop()
        self._code = None
        self._phase = "stopped"
        self._generation += 1
        self._timer.stop()
        for worker in self.findChildren(_CredentialsWorker):
            worker.wait()
            worker.credentials = None

    def reset(self):
        """Cancel callbacks and replace the entire pending browser profile."""
        self._code = None
        self._watch.stop()
        self._watch_pending = False
        self._phase = "stopped"
        self._generation += 1
        self._pending = False
        self._timer.stop()
        self.ready = False
        self.ready_changed.emit(False)
        if self.page is not None:
            self.page.loadStarted.disconnect(self._load_started)
            self.page.loadFinished.disconnect(self._load_finished)
            self.page.renderProcessTerminated.disconnect()
            self.page.triggerAction(self.page.WebAction.Stop)
        self.page = self._reset_page() if self._reset_page is not None else None
        self._loaded = False
        if self.page is not None:
            self.page.loadStarted.connect(self._load_started)
            self.page.loadFinished.connect(self._load_finished)
            self.page.renderProcessTerminated.connect(lambda *args: self.cancel())
            self.page.load(QUrl(LOGIN_URL))
