"""Moodle presentation only: one independent, in-memory browser lifetime."""
from PySide6.QtCore import QUrl
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
except (ImportError, OSError):
    QWebEngineView = None


# Supplied acquisition package's site root, without importing its auth/client code.
MOODLE_URL = 'https://itc.semmelweis.hu/moodle/'


if QWebEngineView is not None:
    class _MoodlePage(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, message, line_number, source_id):
            pass  # Website console content never enters application logs.


class MoodleBrowser(QWidget):
    def __init__(self):
        super().__init__()
        self.browser = self._profile = None
        self._closed = False
        self._connection_attempted = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.connection_controls = backend = QWidget(self)
        backend_layout = QVBoxLayout(backend)
        # Leave room for the floating navigation when recovery controls appear.
        backend_layout.setContentsMargins(9, 58, 9, 9)
        controls = QHBoxLayout()
        self.backend_status = QLabel('Moodle backend is disconnected.')
        self.backend_status.setTextFormat(Qt.TextFormat.PlainText)
        self.backend_status.setWordWrap(True)
        self.backend_login = QPushButton('Connect Moodle backend')
        self.backend_login.setToolTip('Uses the configured sign-in credentials.')
        self.backend_logout = QPushButton('Disconnect Moodle backend')
        self.cancel_connect = QPushButton('Cancel Moodle connect')
        self.cancel_connect.hide()
        self.backend_login.setEnabled(False)
        self.backend_logout.setEnabled(False)
        controls.addWidget(self.backend_status, 1)
        controls.addWidget(self.backend_login)
        controls.addWidget(self.backend_logout)
        controls.addWidget(self.cancel_connect)
        backend_layout.addLayout(controls)
        self.browser_status = browser_note = QLabel('Browser: sign in interactively in Moodle. Its login is independent of the backend connection.')
        browser_note.setTextFormat(Qt.TextFormat.PlainText)
        browser_note.setWordWrap(True)
        backend_layout.addWidget(browser_note)
        layout.addWidget(backend)
        backend.hide()
        self.indicator = QWidget(self)
        row = QHBoxLayout(self.indicator)
        self.status = QLabel('Loading Moodle…')
        self.status.setWordWrap(True)
        self.status.setAccessibleName('Moodle browser loading status')
        self.retry = QPushButton('Retry')
        self.retry.setAccessibleName('Retry loading Moodle')
        self.retry.clicked.connect(self.load_home)
        self.retry.hide()
        row.addWidget(self.status, 1)
        row.addWidget(self.retry)
        layout.addWidget(self.indicator)
        if QWebEngineView is None:
            self.status.setText('WebEngine is unavailable. Run: python -m pip install --upgrade --force-reinstall -r requirements.txt')
            layout.addStretch()
            return

        self.browser = QWebEngineView(self)
        self.browser.setAccessibleName('Semmelweis Moodle website')
        # An unnamed profile is off-the-record. Never use the default or Neptun profile.
        self._profile = QWebEngineProfile()
        page = _MoodlePage(self._profile, self.browser)
        page.destroyed.connect(self._profile.deleteLater)
        page.renderProcessTerminated.connect(self._renderer_failed)
        self.browser.setPage(page)
        self.browser.loadStarted.connect(self._loading)
        self.browser.loadFinished.connect(self._loaded)
        layout.addWidget(self.browser, 1)
        self.load_home()

    def load_home(self):
        if self.browser is not None and not self._closed:
            self.browser.load(QUrl(MOODLE_URL))

    def bind_backend(self, controller):
        self.backend_login.clicked.connect(lambda: controller.login())
        self.backend_logout.clicked.connect(controller.reset)
        controller.changed.connect(self._backend_changed)
        self._backend_changed(controller.state)

    def bind_connection(self, coordinator):
        self.backend_login.setText('Connect Moodle')
        self.backend_login.clicked.connect(coordinator.connect_moodle)
        self.backend_logout.clicked.connect(coordinator.backend.reset)
        self.cancel_connect.clicked.connect(coordinator.cancel)
        self.cancel_connect.show()
        coordinator.changed.connect(self._connection_changed)
        self._connection_changed(coordinator.state)

    def _connection_changed(self, state):
        labels = {'connected': 'connected', 'disconnected': 'disconnected', 'closed': 'closed',
                  'signing_in': 'signing in', 'checking': 'checking', 'verifying': 'verifying',
                  'failed': 'failed', 'authentication_failed': 'sign-in failed',
                  'verification_failed': 'verification failed', 'manual_required': 'manual action required'}
        self.backend_status.setText('Backend: ' + labels.get(state.backend, 'disconnected'))
        browser = 'Browser: ' + labels.get(state.browser, 'disconnected')
        if state.browser == 'manual_required':
            browser += '. Complete the normal sign-in or security step in the page below.'
        self.browser_status.setText(browser)
        self.backend_login.setEnabled(not state.closed and not state.busy and not state.connected)
        self.backend_logout.setEnabled(not state.closed and state.backend in ('connected', 'signing_in', 'verifying'))
        self.cancel_connect.setEnabled(not state.closed and (state.busy or state.browser == 'manual_required'))
        if state.busy or state.backend != 'disconnected' or state.browser != 'disconnected':
            self._connection_attempted = True
        attention = {'failed', 'authentication_failed', 'verification_failed', 'manual_required'}
        self.connection_controls.setVisible(not state.closed and (
            state.backend in attention or state.browser in attention or
            (self._connection_attempted and not state.busy and not state.connected)))

    def _backend_changed(self, state):
        self.backend_status.setText(state.message + (' Waiting for the current operation to finish.'
                                    if state.busy and state.phase in ('disconnected', 'closed') else ''))
        self.backend_login.setEnabled(not state.busy and state.phase != 'closed' and not state.connected)
        self.backend_logout.setEnabled(state.phase != 'closed' and (state.busy or state.connected))
        if state.busy or state.phase != 'disconnected':
            self._connection_attempted = True
        self.connection_controls.setVisible(self._connection_attempted and not state.busy
                                           and not state.connected and state.phase != 'closed')

    def _loading(self):
        self.status.setText('Loading Moodle…')
        self.retry.hide()
        self.indicator.show()

    def _loaded(self, success):
        if success:
            self.indicator.hide()
        else:
            self.status.setText('Moodle could not load. Check your connection and try again.')
            self.retry.show()
            self.indicator.show()

    def _renderer_failed(self, *unused):
        self.status.setText('The Moodle browser stopped. Retry to reload Moodle.')
        self.retry.show()
        self.indicator.show()

    def shutdown(self):
        if not self._closed and self.browser is not None:
            self.browser.stop()
            self.browser.page().deleteLater()
        self._closed = True
