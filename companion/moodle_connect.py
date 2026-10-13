"""Coordinate transient credentials and sanitized status, never session material."""
from dataclasses import dataclass
from PySide6.QtCore import QObject, QThread, Signal, QEventLoop


def configured_credentials():
    # The host uses the same university credentials as both Neptun contexts.
    # Loading runs in our own worker; no Neptun session/controller is accessed.
    from neptun_session import _load_credentials
    return _load_credentials()


class _CredentialWorker(QThread):
    def __init__(self, parent, source, generation):
        super().__init__(parent)
        self.source, self.generation = source, generation
        self.result = None

    def run(self):
        try:
            value = self.source()
            if isinstance(value, (tuple, list)) and len(value) == 2 and all(isinstance(v, str) and v for v in value):
                self.result = tuple(value)
        except Exception:
            pass
        finally:
            self.source = None


@dataclass(frozen=True)
class MoodleConnectionState:
    backend: str
    browser: str
    busy: bool
    closed: bool

    @property
    def connected(self):
        return self.backend == self.browser == 'connected'


class MoodleConnectCoordinator(QObject):
    changed = Signal(object)
    closed = Signal()
    manual_required = Signal()

    def __init__(self, backend, browser, parent=None, credential_source=configured_credentials):
        super().__init__(parent)
        self.backend, self.browser = backend, browser
        self._source = credential_source
        self._worker = None
        self._generation = 0
        self._closed = False
        backend.changed.connect(self._publish)
        browser.changed.connect(self._publish)
        browser.manual_required.connect(self.manual_required)
        backend.closed.connect(self._maybe_closed)

    @property
    def busy(self):
        return self._worker is not None or self.backend.busy or self.browser.busy

    @property
    def state(self):
        return MoodleConnectionState(self.backend.state.phase, self.browser.state.phase, self.busy, self._closed)

    def _publish(self, *unused):
        self.changed.emit(self.state)

    def connect_moodle(self):
        if self._closed or self.busy:
            return
        self._generation += 1
        self._worker = _CredentialWorker(self, self._source, self._generation)
        self._worker.finished.connect(self._ready)
        self._publish()
        self._worker.start()

    def _ready(self):
        worker, self._worker = self._worker, None
        credentials, worker.result = worker.result, None
        worker.deleteLater()
        if not self._closed and worker.generation == self._generation:
            if not self.backend.authenticated:
                if credentials is not None:
                    self.backend.login(credentials)
                else:
                    self.backend.credentials_unavailable()
            # Verification can still reuse an already signed-in browser when configuration failed.
            self.browser.start(credentials)
        credentials = None
        self._publish()
        self._maybe_closed()

    def cancel(self):
        self._generation += 1
        self.browser.cancel()
        if self.backend.busy:
            self.backend.reset()
        self._publish()

    def close(self):
        self._closed = True
        self._generation += 1
        self.browser.close()
        self.backend.close()
        self._publish()
        self._maybe_closed()

    def _maybe_closed(self):
        if self._closed and not self.busy:
            self.closed.emit()

    def finish_shutdown(self):
        self.close()
        if self.busy:
            loop = QEventLoop()
            self.closed.connect(loop.quit)
            loop.exec()
            self.closed.disconnect(loop.quit)
