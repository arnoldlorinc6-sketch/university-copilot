"""Non-modal in-window login overlay; credentials stay in the service layer."""
import re

from PySide6.QtCore import QRegularExpression, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QPushButton, QVBoxLayout


def is_valid_totp(value: str) -> bool:
    return re.fullmatch(r"[0-9]{6}", value) is not None


class LoginOverlay(QFrame):
    layout_changed = Signal()

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        self.setObjectName("loginOverlay")
        self.setStyleSheet("QFrame#loginOverlay { background: #f5f7f8; border: 1px solid #b9cbd1; border-radius: 8px; }")
        self.setAccessibleName("Copilot coordinated login")
        self.setMinimumWidth(280)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        self.error = QLabel("Preparing Neptun login…")
        self.error.setWordWrap(True)
        self.session_status = QLabel()
        self.session_status.setWordWrap(True)
        self.prompt = QLabel("Copilot — enter code for both sessions")
        self.code = QLineEdit()
        self.code.setAccessibleName(self.prompt.text())
        self.prompt.setBuddy(self.code)
        self.code.setEchoMode(QLineEdit.EchoMode.Password)
        self.code.setMaxLength(6)
        self.code.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{0,6}"), self))
        self.note = QLabel("Enter your current Microsoft Authenticator code here. Copilot sends it to both Neptun and the API agent.")
        self.note.setWordWrap(True)
        self.note.setObjectName("muted")
        self.button = QPushButton("Sign in to both sessions")
        self.button.clicked.connect(self.submit)
        self.code.returnPressed.connect(self.submit)
        self.dismiss = QPushButton("Dismiss message")
        self.dismiss.clicked.connect(self.hide)
        self.dismiss.hide()
        self.retry = QPushButton("Retry both logins")
        self.retry.hide()
        if hasattr(controller, "retry"):
            self.retry.clicked.connect(controller.retry)
        for widget in (self.session_status, self.error, self.prompt, self.code, self.note, self.button, self.retry, self.dismiss):
            layout.addWidget(widget)
        controller.login_finished.connect(self.login_finished)
        if hasattr(controller, "statuses_changed"):
            controller.statuses_changed.connect(self.set_statuses)
            self.set_statuses(controller.neptun_status, controller.api_status)
        if hasattr(controller, "stage_changed"):
            controller.stage_changed.connect(self.set_stage)
            self.set_stage(controller.stage)
        if hasattr(controller, "ready_changed"):
            controller.ready_changed.connect(self.readiness_changed)
            self.readiness_changed(controller.ready)
        if hasattr(controller, "manual_required"):
            controller.manual_required.connect(self.show_manual_browser)

    def _reflow(self):
        self.layout().activate()
        self.layout_changed.emit()

    def set_statuses(self, neptun, api):
        self.session_status.setText(f"Neptun: {neptun}\nAPI agent: {api}")
        self._reflow()

    def set_stage(self, stage):
        self.error.setText(stage)
        self.dismiss.hide()
        self.retry.hide()
        self.show()
        self._reflow()

    def show_manual_browser(self, message):
        self.login_finished(False, message)

    def readiness_changed(self, ready):
        for widget in (self.prompt, self.note, self.code, self.button):
            widget.setVisible(ready)
        if not ready:
            self.code.clear()
        self.button.setEnabled(ready and not self.controller.busy)
        self.code.setEnabled(ready and not self.controller.busy)
        if ready:
            self.code.setFocus()
        self._reflow()

    def submit(self):
        if self.controller.busy or not getattr(self.controller, "ready", True):
            return
        code = self.code.text()
        self.code.clear()
        if not is_valid_totp(code):
            self.error.setText("Enter exactly six digits (0–9).")
            self.code.setFocus()
            self._reflow()
            return
        self.button.setEnabled(False)
        self.code.setEnabled(False)
        self.set_stage("Signing in…")
        self.controller.login(code)

    def login_finished(self, success, message):
        self.code.clear()
        if success:
            self.hide()
        else:
            if hasattr(self.controller, "stage_changed"):
                self.readiness_changed(False)
            else:
                self.button.setEnabled(True)
                self.code.setEnabled(True)
            self.error.setText(message)
            self.retry.setVisible(getattr(self.controller, "can_retry", False))
            self.dismiss.setVisible(not hasattr(self.controller, "statuses_changed"))
            self.show()
        self._reflow()

    def closeEvent(self, event):
        self.code.clear()
        if self.controller.busy:
            event.ignore()
        else:
            super().closeEvent(event)
