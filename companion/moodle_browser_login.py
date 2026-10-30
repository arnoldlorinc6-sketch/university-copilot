"""Bounded Moodle browser login on the existing page/profile; no Requests access."""
from dataclasses import dataclass
import time
import uuid

from PySide6.QtCore import QObject, QTimer, Signal, QUrl
from companion import moodle_browser_scripts as scripts


@dataclass(frozen=True)
class MoodleBrowserState:
    phase: str = 'disconnected'

    @property
    def connected(self):
        return self.phase == 'connected'

    @property
    def busy(self):
        return self.phase in ('checking', 'signing_in')


class MoodleBrowserLoginCoordinator(QObject):
    changed = Signal(object)
    manual_required = Signal()
    WORLD = 1  # QWebEngineScript.ApplicationWorld; no WebEngine dependency if unavailable.

    def __init__(self, page, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self.page = page
        self._clock = clock
        self.state = MoodleBrowserState()
        self._closed = False
        self._generation = self._navigation = self._request = 0
        self._pending = self._watching = self._navigated = self._submitted = False
        self._loading = False
        self._credentials = None
        self._deadline = 0
        self._timer = QTimer(self)
        self._timer.setInterval(750)
        self._timer.timeout.connect(self._poll)
        if page is not None:
            page.loadStarted.connect(self._load_started)
            page.urlChanged.connect(self._moved)
            page.loadFinished.connect(self._load_finished)
            page.renderProcessTerminated.connect(self._failed)

    @property
    def busy(self):
        return self.state.busy

    def _state(self, phase):
        if phase == self.state.phase:
            return
        self.state = MoodleBrowserState(phase)
        self.changed.emit(self.state)

    def _allowed(self, idp_only=False):
        try:
            url = self.page.url()
            if url.userName() or url.password():
                return False
            origin = QUrl(scripts.IDP_ORIGIN)
            idp = url.scheme() == origin.scheme() and url.host() == origin.host() and url.port(-1) == origin.port(-1) and url.path() in scripts.IDP_PATHS
            if idp_only:
                return idp
            origin = QUrl(scripts.MOODLE_ORIGIN)
            moodle = url.scheme() == origin.scheme() and url.host() == origin.host() and url.port(-1) == origin.port(-1) and (
                url.path().startswith(scripts.MOODLE_PATH) or url.path() == scripts.ACS_PATH)
            return idp or moodle
        except (RuntimeError, AttributeError):
            return False

    def start(self, credentials=None):
        if self._closed or self.busy:
            return
        self.cancel()
        if self.page is None:
            self._state('failed')
            return
        self._credentials = credentials
        self._navigated = self._submitted = False
        self._watching = True
        self._deadline = self._clock() + 60
        self._state('checking')
        self._timer.start()
        self._poll()

    def _moved(self, *unused):
        self._navigation += 1
        self._request += 1
        self._pending = False

    def _load_started(self):
        self._loading = True
        self._moved()

    def _load_finished(self, *unused):
        self._loading = False
        self._poll()

    def _run(self, script, callback):
        generation, navigation = self._generation, self._navigation
        self._request += 1
        request = self._request
        self._pending = True

        def received(result):
            if self._closed or not self._watching or (generation, navigation, request) != (
                    self._generation, self._navigation, self._request):
                return
            self._pending = False
            callback(result)
        try:
            self.page.runJavaScript(script, self.WORLD, received)
        except Exception:
            self._failed()

    def _entry(self):
        self._navigated = True
        self._state('signing_in')
        self._moved()
        try:
            self.page.load(QUrl(scripts.MOODLE_ORIGIN + scripts.MOODLE_PATH + 'auth/shibboleth/index.php'))
        except Exception:
            self._failed()

    def _poll(self, *unused):
        if self._closed or not self._watching:
            return
        if self.busy and self._clock() >= self._deadline:
            self._manual()
            return
        # During navigation Chromium may still expose the previous complete
        # document. Do not mistake its submitted form for a new login challenge.
        if self._pending or self._loading:
            return
        if not self._allowed():
            if self.state.phase == 'checking' and not self._navigated:
                self._entry()
            elif self.busy or self.state.connected:
                self._manual()
            return
        permit = uuid.uuid4().hex

        def observed(result):
            if result == 'loading':
                return
            if result == 'authenticated':
                self._credentials = None
                self._state('connected')
                return
            if self.state.phase == 'manual_required':
                return  # Passive verification only; never submit after a challenge.
            if self.state.phase == 'checking' and not self._navigated:
                self._entry()
                return
            if self.state.connected:
                self._manual()
                return
            if result == 'form':
                if self._submitted or self._credentials is None or not self._allowed(idp_only=True):
                    self._manual()
                    return
                credentials, self._credentials = self._credentials, None
                self._submitted = True
                self._run(scripts.submit_script(permit, credentials), self._submitted_result)
                credentials = None
            elif result not in ('guest', 'redirecting'):
                self._manual()
        self._run(scripts.probe_script(permit), observed)

    def _submitted_result(self, result):
        if result != 'submitted':
            self._manual()

    def _manual(self):
        self._credentials = None
        self._clear_permit()
        self._state('manual_required')
        self.manual_required.emit()

    def _failed(self, *unused):
        if self._closed:
            return
        self._credentials = None
        self._watching = False
        self._timer.stop()
        self._state('failed')

    def _clear_permit(self):
        if self.page is not None:
            try:
                self.page.runJavaScript(scripts.CLEAR_PERMIT, self.WORLD)
            except Exception:
                pass

    def cancel(self):
        self._generation += 1
        self._request += 1
        self._credentials = None
        self._watching = self._pending = False
        self._timer.stop()
        self._clear_permit()
        self._state('closed' if self._closed else 'disconnected')

    def close(self):
        self._closed = True
        self.cancel()
