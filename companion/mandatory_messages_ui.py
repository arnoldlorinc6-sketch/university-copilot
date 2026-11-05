"""API-authoritative mandatory-message state and confirmed asynchronous processing."""
from threading import Event
from enum import Enum
import time

from PySide6.QtCore import QObject, QThread, QTimer, QEvent
from PySide6.QtWidgets import QPushButton, QMessageBox

from companion.mandatory_messages import MandatoryMessagesClient, MandatoryMessagesError
from companion.mandatory_messages_browser import BrowserMandatoryAccess
from companion.browser_keepalive import GUARD


class MandatoryState(str, Enum):
    UNKNOWN = 'unknown'
    CHECKING = 'checking'
    BLOCKED = 'blocked'
    NORMAL = 'normal'
    PROCESSING = 'processing'


SESSION_READY = "(() => { if (!(" + GUARD + ")) return false; " + \
    "return !!sessionStorage.getItem('access_token'); })()"


class _Worker(QThread):
    def __init__(self, operation, parent):
        super().__init__(parent)
        self.operation = operation
        self.result = None
        self.error = ''

    def run(self):
        try:
            self.result = self.operation()
        except MandatoryMessagesError as error:
            self.error = str(error)
        except Exception:
            self.error = 'Mandatory messages could not be updated. Try again.'


class MandatoryMessagesUI(QObject):
    def __init__(self, view, api, browser_login=None):
        super().__init__(view)
        self.view, self.api = view, api
        self.button = QPushButton('Skip all', view)
        self.button.setObjectName('mandatorySkipAll')
        self.button.setStyleSheet('''
            QPushButton#mandatorySkipAll {
                color: #7f2525;
                background-color: #e4d5d5;
                border: 2px solid #b74747;
                border-radius: 10px;
                padding: 10px 20px;
                font-weight: 600;
            }
            QPushButton#mandatorySkipAll:hover { background-color: #d9bebe; }
            QPushButton#mandatorySkipAll:pressed { background-color: #cfaeae; }
            QPushButton#mandatorySkipAll:focus { border-color: #8c2020; }
            QPushButton#mandatorySkipAll:disabled { color: #916969; border-color: #ba9292; }
        ''')
        self.button.ensurePolished()
        self.button.setFixedSize(self.button.sizeHint().expandedTo(self.button.minimumSizeHint()))
        view.installEventFilter(self)
        self.button.installEventFilter(self)
        self._position_button()
        self.button.hide()
        self.button.clicked.connect(self.confirm)
        self.client = None
        self.items = ()
        self.worker = None
        self.generation = 0
        self.cancelled = Event()
        self.state = MandatoryState.UNKNOWN
        self.pending = False
        self.ready = False
        self.failures = 0
        self.next_check = 0
        self.closed = False
        self.access = BrowserMandatoryAccess(lambda: self.view.browser.page(), self)
        self.dialog = None
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.observe)
        view.browser.loadStarted.connect(self.invalidate)
        view.browser.urlChanged.connect(self.invalidate)
        api.session_invalidated.connect(self.invalidate)
        api.login_finished.connect(self.session_changed)
        view.browser.loadFinished.connect(self.session_changed)
        if browser_login is not None:
            browser_login.finished.connect(self.session_changed)
        self.timer.start()

    def _position_button(self):
        self.button.move(min(16, max(0, self.view.width() - self.button.width())),
                         max(0, self.view.height() - self.button.height() - 16))
        self.button.raise_()

    def eventFilter(self, watched, event):
        if ((watched is self.view and event.type() in
             (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest)) or
                (watched is self.button and event.type() == QEvent.Type.Show)):
            self._position_button()
        return super().eventFilter(watched, event)

    def invalidate(self, *args):
        self.generation += 1
        self.cancelled.set()
        self.cancelled = Event()
        self.pending = False
        self.access.close()
        self.access = BrowserMandatoryAccess(lambda: self.view.browser.page(), self)
        self.client = None
        self.state = MandatoryState.UNKNOWN
        self.ready = False
        self.failures = 0
        self.next_check = 0
        self.items = ()
        self.button.hide()
        if self.dialog:
            self.dialog.reject()

    @property
    def blocked(self):
        return self.state is MandatoryState.BLOCKED

    def session_changed(self, *args):
        self.failures = 0
        self.next_check = 0
        self.observe()

    def observe(self):
        if self.closed or self.pending or self.worker or self.dialog:
            return
        self.pending = True
        generation = self.generation
        def observed(ready):
            if generation != self.generation or self.closed:
                return
            self.pending = False
            ready = ready is True
            if ready != self.ready:
                self.ready = ready
                self.failures = 0
                self.next_check = 0
                self.items = ()
                self.state = MandatoryState.UNKNOWN
                self.button.hide()
            if not ready or self.failures >= 3 or time.monotonic() < self.next_check:
                return
            if self.client is None:
                self.client = MandatoryMessagesClient(self.access)
            self.start(self.client.get_mandatory_messages, False)
        try:
            self.view.browser.page().runJavaScript(SESSION_READY, observed)
        except Exception:
            self.pending = False
            self.state = MandatoryState.UNKNOWN
            self.button.hide()

    def _notice(self, message):
        window = self.view.window()
        if hasattr(window, 'statusBar'):
            window.statusBar().showMessage(message, 10000)

    def start(self, operation, executing):
        if self.worker:
            return
        self.state = MandatoryState.PROCESSING if executing else MandatoryState.CHECKING
        self.button.setVisible(executing and bool(self.items))
        self.button.setEnabled(False)
        generation = self.generation
        worker = self.worker = _Worker(operation, self)
        def finished():
            self.worker = None
            worker.deleteLater()
            self.button.setEnabled(True)
            if generation != self.generation:
                return
            if worker.error:
                self.items = ()
                self.state = MandatoryState.UNKNOWN
                self.failures += 1
                self.next_check = time.monotonic() + 2
                self.button.hide()
                self._notice(worker.error + ' Mandatory-message state is unknown. '
                             'Checks pause after three failures until the session or page changes.')
                if executing:
                    QMessageBox.warning(self.view, 'Mandatory messages', worker.error +
                                        ' Some acknowledgements may already have succeeded; refresh before retrying.')
                return
            result = worker.result
            self.items = result.remaining if executing else result
            self.failures = 0
            self.next_check = time.monotonic() + 5
            self.state = MandatoryState.BLOCKED if self.items else MandatoryState.NORMAL
            self.button.setVisible(self.blocked)
            if executing:
                if result.complete:
                    self.button.hide()
                    self._notice('Mandatory messages processed.')
                    self.view.browser.reload()
                else:
                    QMessageBox.warning(self.view, 'Mandatory messages',
                        f'{result.succeeded} processed; {result.failed} not cleared; '
                        f'{len(result.remaining)} still pending. You can retry with a new confirmation.')
        worker.finished.connect(finished)
        worker.start()

    def confirm(self):
        if self.worker or self.dialog or not self.blocked or not self.items:
            return
        approved = self.items
        generation = self.generation
        client = self.client
        cancelled = self.cancelled
        dialog = self.dialog = QMessageBox(self.view)
        dialog.setWindowTitle('Skip all mandatory messages?')
        dialog.setText('This will mark all currently blocking Neptun messages as processed '
                       f'without opening them individually.\n\nMessages: {len(approved)}')
        dialog.setStandardButtons(QMessageBox.StandardButton.Cancel)
        skip = dialog.addButton('Skip all', QMessageBox.ButtonRole.AcceptRole)
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        dialog.exec()
        self.dialog = None
        confirmed = dialog.clickedButton() is skip
        dialog.deleteLater()
        if confirmed and generation == self.generation and self.client is client and self.access is client.access:
            self.start(lambda: client.skip_all_mandatory_messages(
                approved, confirmed=True, cancelled=cancelled.is_set), True)

    def close(self):
        self.closed = True
        self.timer.stop()
        self.invalidate()
        self.access.close()
        if self.worker:
            self.worker.wait()
