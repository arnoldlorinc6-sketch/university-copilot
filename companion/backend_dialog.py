from __future__ import annotations

import platform

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout)

from .backend_client import BackendClient, BackendClientError
from .backend_config import BackendClientConfig
from .backend_connection import BackendDeviceConnection
from .backend_storage import (BackendCredentialStorageError,
                              WindowsBackendCredentialStore)


class _BackendWorker(QThread):
    succeeded = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, operation, config, token=None, payload=None, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.config = config
        self.token = token
        self.payload = payload or {}

    def run(self):
        client = BackendClient(self.config, self.token)
        try:
            if self.operation == "activate":
                value = client.activate_device(self.payload["invite_code"], self.payload.get("device_label"))
            elif self.operation == "me":
                value = client.me()
                client.health()  # Refresh configuration-only capability observations.
            elif self.operation == "job":
                created = client.create_connection_test()
                value = client.get_job(created["id"])
            elif self.operation == "health":
                value = client.health()
            elif self.operation == "balance":
                value = client.credit_balance()
            elif self.operation == 'refresh_ai':
                client.me()
                value = {'health': client.health(), 'balance': client.credit_balance()}
            else:
                raise BackendClientError("Unknown backend operation.")
            self.succeeded.emit(self.operation, value)
        except BackendClientError as error:
            self.failed.emit(self.operation, str(error))
        finally:
            client.close()


class BackendConnectionDialog(QDialog):
    status_changed = Signal(str)
    operation_finished = Signal()

    def __init__(self, parent=None, *, store=None, config=None):
        super().__init__(parent)
        self.setWindowTitle("University Copilot pilot connection")
        self.setMinimumWidth(540)
        self.store = store or WindowsBackendCredentialStore()
        self.connection = BackendDeviceConnection(self.store)
        self.config = config or BackendClientConfig.from_env()
        self._worker = None
        root = QVBoxLayout(self)
        root.addWidget(QLabel("Connect this device to the optional University Copilot pilot backend."))
        endpoint = QLabel("Backend: " + self.config.base_url)
        endpoint.setObjectName("muted")
        root.addWidget(endpoint)
        self.status = QLabel("Not connected")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        self.credits = QLabel("Copilot Credits — Available: —  Reserved: —")
        self.credits.setObjectName("muted")
        root.addWidget(self.credits)
        form = QFormLayout()
        self.invite = QLineEdit()
        self.invite.setEchoMode(QLineEdit.EchoMode.Password)
        self.invite.setPlaceholderText("One-time invite code")
        self.label = QLineEdit(platform.node() or "Windows device")
        form.addRow("Invite code", self.invite)
        form.addRow("Device label", self.label)
        root.addLayout(form)
        actions = QHBoxLayout()
        self.activate_button = QPushButton("Activate device")
        self.test_button = QPushButton("Test identity")
        self.job_button = QPushButton("Run connection test job")
        self.balance_button = QPushButton("Refresh credits")
        actions.addWidget(self.activate_button)
        actions.addWidget(self.test_button)
        actions.addWidget(self.job_button)
        actions.addWidget(self.balance_button)
        root.addLayout(actions)
        bottom = QHBoxLayout()
        self.disconnect_button = QPushButton("Disconnect this device")
        close = QPushButton("Close")
        bottom.addWidget(self.disconnect_button)
        bottom.addStretch(1)
        bottom.addWidget(close)
        root.addLayout(bottom)
        self.activate_button.clicked.connect(self.activate)
        self.test_button.clicked.connect(lambda: self._start("me"))
        self.job_button.clicked.connect(lambda: self._start("job"))
        self.balance_button.clicked.connect(lambda: self._start("balance"))
        self.disconnect_button.clicked.connect(self.disconnect)
        close.clicked.connect(self.close)
        self._refresh_local_state()

    def _token(self):
        try:
            return self.connection.token()
        except BackendCredentialStorageError as error:
            self.status.setText(str(error))
            self.status_changed.emit("error")
            return None

    def _refresh_local_state(self, update_message=True, emit_status=True):
        connected = self._token() is not None
        if update_message:
            self.status.setText("Device credential stored; use Test identity to verify it."
                                if connected else "Not connected")
        self.test_button.setEnabled(connected)
        self.job_button.setEnabled(connected)
        self.balance_button.setEnabled(connected)
        self.disconnect_button.setEnabled(connected)
        if emit_status:
            self.status_changed.emit("stored" if connected else "disconnected")

    def _set_busy(self, busy):
        for button in (self.activate_button, self.test_button, self.job_button,
                       self.balance_button, self.disconnect_button):
            button.setEnabled(not busy)
        if not busy:
            self._refresh_local_state(update_message=False, emit_status=False)

    def activate(self):
        code = self.invite.text().strip()
        if not code:
            self.status.setText("Enter the one-time invite code.")
            return
        self._start("activate", {"invite_code": code,
                                 "device_label": self.label.text().strip() or None}, token=None)

    def _start(self, operation, payload=None, token=Ellipsis):
        if self._worker is not None:
            return
        if token is Ellipsis:
            token = self._token()
            if not token:
                return
        self._set_busy(True)
        self.status.setText("Contacting backend…")
        worker = _BackendWorker(operation, self.config, token, payload, self)
        self._worker = worker
        worker.succeeded.connect(self._succeeded)
        worker.failed.connect(self._failed)
        worker.finished.connect(self._worker_finished)
        worker.start()

    def _succeeded(self, operation, value):
        if operation == "activate":
            try:
                user = self.connection.accept_activation(value)
            except (ValueError, BackendCredentialStorageError) as error:
                message = str(error)
                self.status.setText(message)
                self.status_changed.emit("error")
                return
            self.invite.clear()
            self.status.setText("Connected as " + (user.get("display_name") or user.get("id", "pilot user")))
        elif operation == "me":
            self.status.setText("Identity verified for " + (value.get("display_name") or value.get("id", "pilot user")))
        elif operation == "job":
            self.status.setText(value.get("result", {}).get("message", "Connection test completed."))
        elif operation == "balance":
            self.credits.setText(
                f"Copilot Credits — Available: {int(value.get('available', 0)):,}  "
                f"Reserved: {int(value.get('reserved', 0)):,}  "
                f"Posted: {int(value.get('posted', 0)):,}"
            )
            self.status.setText("Credit balance refreshed.")
        self.status_changed.emit("connected")

    def _failed(self, _operation, message):
        self.status.setText(message)
        self.status_changed.emit("error")

    def _worker_finished(self):
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.deleteLater()
        self._set_busy(False)
        self.operation_finished.emit()

    @property
    def busy(self):
        return self._worker is not None

    def disconnect(self):
        try:
            self.connection.disconnect()
        except BackendCredentialStorageError as error:
            self.status.setText(str(error))
            self.status_changed.emit("error")
            return
        self.credits.setText("Copilot Credits — Available: —  Reserved: —")
        self._refresh_local_state()
