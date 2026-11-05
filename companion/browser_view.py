"""Browser presentation only; login automation belongs to the browser service."""
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
except (ImportError, OSError):
    QWebEngineView = None


LOGIN_URL = "https://neptunweb.semmelweis.hu/hallgato/login"
INSTALL_HELP = "WebEngine is unavailable. Run: python -m pip install --upgrade --force-reinstall -r requirements.txt"


if QWebEngineView is not None:
    class _QuietPage(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, message, line_number, source_id):
            # Do not forward website console content to application logs.
            pass


class NeptunBrowser(QWidget):
    def __init__(self):
        super().__init__()
        self.browser = None
        self._profile = None
        self._login_message = ""
        self.login_overlay = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.indicator = QWidget()
        indicator_layout = QHBoxLayout(self.indicator)
        indicator_layout.setContentsMargins(12, 4, 12, 4)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Browser loading status")
        self.retry = QPushButton("Retry")
        self.retry.clicked.connect(self.load_login_page)
        indicator_layout.addWidget(self.status, 1)
        indicator_layout.addWidget(self.retry)
        layout.addWidget(self.indicator)

        if QWebEngineView is None:
            self.status.setText(INSTALL_HELP)
            self.retry.hide()
            layout.addStretch()
            return

        self.browser = QWebEngineView(self)
        self.browser.setAccessibleName("Semmelweis Neptun website")
        # Unnamed profile is off-the-record and belongs only to this browser.
        # Keep it alive until its page is destroyed; no requests.Session is passed in.
        self.browser.loadStarted.connect(self._loading)
        self.browser.loadFinished.connect(self._loaded)
        layout.addWidget(self.browser, 1)
        self.fresh_page()
        self.load_login_page()

    def fresh_page(self):
        """Discard the old browser attempt by creating an independent empty profile."""
        if self.browser is None:
            return None
        old = self.browser.page() if self._profile is not None else None
        self.browser.stop()
        self._profile = QWebEngineProfile()
        page = _QuietPage(self._profile, self.browser)
        page.destroyed.connect(self._profile.deleteLater)
        page.renderProcessTerminated.connect(self._renderer_failed)
        self.browser.setPage(page)
        if old is not None:
            old.deleteLater()
        self._login_message = ""
        return page

    def load_login_page(self):
        if self.browser is not None:
            self._loading()
            self.browser.load(QUrl(LOGIN_URL))

    def _loading(self):
        self.status.setText(self._login_message or "Loading Neptun…")
        self.retry.hide()
        self.indicator.show()

    def _loaded(self, success):
        if self._login_message:
            self.show_login_result(False, self._login_message)
            return
        if success:
            self.indicator.hide()
        else:
            self.status.setText("Neptun could not load. Check your connection and try again.")
            self.retry.show()
            self.indicator.show()

    def show_login_result(self, success, message):
        self._login_message = "" if success else message
        if self._login_message:
            self.status.setText(self._login_message)
            self.retry.hide()
            self.indicator.show()
        else:
            self.indicator.hide()

    def _renderer_failed(self, *unused):
        self.status.setText("The browser stopped. Retry to reload Neptun.")
        self.retry.show()
        self.indicator.show()

    def resizeEvent(self, event):
        self._position_overlay()
        super().resizeEvent(event)

    def attach_login_overlay(self, overlay):
        self.login_overlay = overlay
        overlay.setParent(self)
        overlay.layout_changed.connect(self._position_overlay)
        overlay.show()
        self._position_overlay()

    def _position_overlay(self):
        if self.login_overlay is not None:
            phase = getattr(self.login_overlay.controller, "phase", "idle")
            if self.browser is not None:
                # Disable native user input while automation coordinates both
                # sessions. Page JavaScript and loading continue normally.
                self.browser.setEnabled(phase not in ("preparing", "ready", "signing", "resetting"))
            self.login_overlay.setFixedWidth(min(420, max(280, self.width() - 32)))
            self.login_overlay.adjustSize()
            centered = self.login_overlay.controller.phase in ("ready", "signing") if hasattr(self.login_overlay.controller, "phase") else False
            x = max(16, (self.width() - self.login_overlay.width()) // 2) if centered else max(16, self.width() - self.login_overlay.width() - 16)
            y = max(16, (self.height() - self.login_overlay.height()) // 2) if centered else 16
            self.login_overlay.move(x, y)
            self.login_overlay.raise_()

    def shutdown(self):
        if hasattr(self, 'mandatory_messages'):
            self.mandatory_messages.close()
        if self.browser is not None:
            self.browser.stop()
            # Delete the page before its separate profile, including on app exit.
            self.browser.page().deleteLater()
