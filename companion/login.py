"""Non-modal in-window login overlay; credentials stay in the service layer."""
import re

from PySide6.QtCore import QRegularExpression, QTimer, Signal
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QVBoxLayout)

from totp.storage import WindowsTotpCredentialStore, TotpStorageError
from totp.auto_login import TotpCodeProvider


def is_valid_totp(value: str) -> bool:
    return re.fullmatch(r"[0-9]{6}", value) is not None


class LoginOverlay(QFrame):
    layout_changed = Signal()

    def __init__(self, controller, parent=None, totp_store=None, totp_provider=None):
        super().__init__(parent)
        self.controller = controller
        self.totp_store = totp_store or WindowsTotpCredentialStore()
        self.totp_provider = totp_provider or TotpCodeProvider(self.totp_store)
        self.enrollment_dialog = None
        self._manual_for_attempt = False
        self._automatic_attempted = False
        self._automatic_inflight = False
        self._auto_generation = 0
        self._automatic_configured = False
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
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(divider)
        automatic_title = QLabel('Automatic TOTP')
        automatic_title.setStyleSheet('font-weight: 650;')
        layout.addWidget(automatic_title)
        self.automatic_status = QLabel()
        self.automatic_status.setWordWrap(True)
        layout.addWidget(self.automatic_status)
        self.automatic_help = QLabel(
            'Use this only when you have access to the QR code shown during Neptun authenticator enrollment/reset.')
        self.automatic_help.setWordWrap(True)
        self.automatic_help.setObjectName('muted')
        layout.addWidget(self.automatic_help)
        automatic_actions = QHBoxLayout()
        self.setup_totp = QPushButton('Set up automatic TOTP')
        self.setup_totp.clicked.connect(self.open_totp_setup)
        self.remove_totp = QPushButton('Remove secret')
        self.remove_totp.setProperty('uiRole', 'danger')
        self.remove_totp.clicked.connect(self.remove_totp_secret)
        self.manual_override = QPushButton('Use manual code instead')
        self.manual_override.clicked.connect(self.use_manual_code)
        automatic_actions.addWidget(self.setup_totp)
        automatic_actions.addWidget(self.remove_totp)
        layout.addLayout(automatic_actions)
        layout.addWidget(self.manual_override)
        self.refresh_totp_state()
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

    def refresh_totp_state(self):
        try:
            configured = self.totp_store.load() is not None
            self._automatic_configured = configured
            self.automatic_status.setText('Automatic TOTP configured' if configured else 'Not configured')
            self.setup_totp.setText('Replace secret' if configured else 'Set up automatic TOTP')
            self.remove_totp.setVisible(configured)
            self.manual_override.setVisible(configured and not self._automatic_attempted)
            self.setup_totp.setEnabled(True)
            self.automatic_status.setToolTip('')
        except TotpStorageError as error:
            self._automatic_configured = False
            self.automatic_status.setText(str(error))
            self.setup_totp.setEnabled(False)
            self.remove_totp.hide()
            self.manual_override.hide()
        except Exception:
            self._automatic_configured = False
            self.automatic_status.setText('Automatic TOTP status is unavailable.')
            self.setup_totp.setEnabled(False)
            self.remove_totp.hide()
            self.manual_override.hide()
        self._reflow()

    def open_totp_setup(self):
        from companion.totp_enrollment import TotpEnrollmentDialog
        replacing = self.remove_totp.isVisible()
        self.enrollment_dialog = TotpEnrollmentDialog(self.totp_store, replacing, self)
        self.enrollment_dialog.saved.connect(self.refresh_totp_state)
        self.enrollment_dialog.finished.connect(self.refresh_totp_state)
        self.enrollment_dialog.open()

    def remove_totp_secret(self):
        answer = QMessageBox.question(
            self, 'Remove automatic TOTP',
            'Remove the stored automatic TOTP secret? This will not affect your username, password, or sessions.',
            QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.totp_store.delete()
        except TotpStorageError as error:
            QMessageBox.warning(self, 'Automatic TOTP', str(error))
        self.refresh_totp_state()

    def use_manual_code(self):
        if self._automatic_inflight:
            return
        self._manual_for_attempt = True
        self._auto_generation += 1
        self.manual_override.setEnabled(False)
        self.manual_override.setText('Manual code selected')
        if getattr(self.controller, 'ready', False):
            self._show_manual_entry()

    def _show_manual_entry(self, message=None):
        for widget in (self.prompt, self.note, self.code, self.button):
            widget.show()
        ready = getattr(self.controller, 'ready', False) and not self.controller.busy
        self.button.setEnabled(ready)
        self.code.setEnabled(ready)
        if message:
            self.error.setText(message)
        if ready:
            self.code.setFocus()
        self._reflow()

    def _automatic_ready(self):
        if self._manual_for_attempt or self._automatic_attempted:
            self._show_manual_entry()
            return
        decision = self.totp_provider.resolve()
        if decision.status == 'wait':
            generation = self._auto_generation = self._auto_generation + 1
            self.error.setText('Waiting for a fresh automatic TOTP code…')
            self.manual_override.show()
            QTimer.singleShot(decision.wait_ms, lambda: self._resume_automatic(generation))
            self._reflow()
            return
        if decision.status != 'ready':
            self._manual_for_attempt = True
            message = ('Automatic TOTP is unavailable. Enter the code manually.'
                       if decision.status == 'unavailable' else None)
            self._show_manual_entry(message)
            return
        self._automatic_attempted = True
        self._automatic_inflight = True
        self.manual_override.hide()
        self.error.setText('Using automatic TOTP…')
        self._submit_code(decision.code)

    def _resume_automatic(self, generation):
        if generation != self._auto_generation or self._manual_for_attempt:
            return
        if getattr(self.controller, 'ready', False) and not self.controller.busy:
            self._automatic_ready()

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
            widget.setVisible(ready and (self._manual_for_attempt or not self._automatic_configured))
        if not ready:
            self.code.clear()
            self.button.setEnabled(False)
            self.code.setEnabled(False)
        elif self._automatic_configured and not self._manual_for_attempt:
            self._automatic_ready()
        else:
            self._show_manual_entry()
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
        self._submit_code(code)

    def _submit_code(self, code):
        self.button.setEnabled(False)
        self.code.setEnabled(False)
        self.set_stage("Signing in…" if not self._automatic_inflight else 'Using automatic TOTP…')
        self.controller.login(code)

    def login_finished(self, success, message):
        self.code.clear()
        if success:
            self._automatic_inflight = False
            # A later authentication cycle may use automatic TOTP again. Manual
            # override and the one-attempt guard apply only through this login.
            self._manual_for_attempt = False
            self._automatic_attempted = False
            self._auto_generation += 1
            self.manual_override.setText('Use manual code instead')
            self.manual_override.setEnabled(True)
            self.refresh_totp_state()
            self.hide()
        else:
            automatic_failed = self._automatic_inflight
            self._automatic_inflight = False
            if automatic_failed:
                self._manual_for_attempt = True
                self._auto_generation += 1
                message = ('Automatic TOTP did not complete. Enter the code manually after preparing both logins again. '
                           'You may need to replace the saved authenticator.')
                self.manual_override.setText('Manual code selected')
                self.manual_override.setEnabled(False)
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
