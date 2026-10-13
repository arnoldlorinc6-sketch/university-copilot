from PySide6.QtCore import QDateTime, QTime, Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QFormLayout, QComboBox, QStackedWidget,
    QTimeEdit, QDateTimeEdit, QSpinBox, QLabel, QPushButton,
)


class SessionView(QWidget):
    def __init__(self, connection_state=None, keepalive=None):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        self.connection_status = QLabel(
            "API agent authenticated" if connection_state and connection_state.connected else "API agent unavailable"
        )
        layout.addWidget(self.connection_status)
        self.training = QLabel(connection_state.training_name if connection_state else "")
        self.training.setTextFormat(Qt.TextFormat.PlainText)
        self.training.setAccessibleName("Active training")
        self.training.setWordWrap(True)
        layout.addWidget(self.training)
        warning = QLabel(connection_state.warning if connection_state else "")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        mode = QComboBox()
        mode.addItems(["Keep alive", "Timed session"])
        form = QFormLayout()
        form.addRow("Session mode", mode)
        layout.addLayout(form)
        pages = QStackedWidget()
        keep = QWidget()
        keep_form = QFormLayout(keep)
        self.keep_duration = QSpinBox()
        self.keep_duration.setRange(1, 120)
        self.keep_duration.setValue(60)
        self.keep_duration.setSuffix(" minutes")
        keep_form.addRow("Keepalive duration", self.keep_duration)
        self.start_keepalive = QPushButton("Start keepalive")
        self.stop_keepalive = QPushButton("Stop")
        keep_form.addRow(self.start_keepalive, self.stop_keepalive)
        self.keep_status = QLabel("Normal login required: API agent and Embedded Neptun.")
        self.keep_status.setTextFormat(Qt.TextFormat.PlainText)
        self.keep_status.setWordWrap(True)
        keep_form.addRow(self.keep_status)
        self.start_keepalive.setEnabled(False)
        self.stop_keepalive.setEnabled(False)
        timed = QWidget()
        timed_form = QFormLayout(timed)
        start = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600))
        start.setDisplayFormat("yyyy-MM-dd HH:mm")
        start.setCalendarPopup(True)
        duration = QSpinBox()
        duration.setRange(1, 120)
        duration.setValue(60)
        duration.setSuffix(" minutes")
        timed_form.addRow("API login / preparation (local)", start)
        timed_form.addRow("Keepalive duration (max. 2 hours)", duration)
        explanation = QLabel("Automatic TOTP is not implemented yet. A user TOTP prompt will still be required at the chosen time when scheduling is connected.")
        explanation.setWordWrap(True)
        timed_form.addRow(explanation)
        pages.addWidget(keep)
        pages.addWidget(timed)
        mode.currentIndexChanged.connect(pages.setCurrentIndex)
        layout.addWidget(pages)
        schedule = QPushButton("Schedule · unavailable in preview")
        schedule.setEnabled(False)
        layout.addWidget(schedule)
        status = QLabel("Timed login is not implemented. Keepalive starts only when you press Start keepalive after normal login.")
        status.setWordWrap(True)
        layout.addWidget(status)
        layout.addStretch()
        if keepalive is not None:
            self.bind_keepalive(keepalive)

    def bind_keepalive(self, controller):
        self._keepalive = controller
        self.start_keepalive.clicked.connect(lambda: controller.start(self.keep_duration.value()))
        self.stop_keepalive.clicked.connect(lambda: controller.stop())
        controller.changed.connect(self._keepalive_changed)
        self._keepalive_changed(controller.state)

    def _keepalive_changed(self, state):
        self.start_keepalive.setEnabled(state.can_start)
        self.stop_keepalive.setEnabled(state.running)
        self.keep_duration.setEnabled(not state.running)
        remaining = f"{state.remaining // 60}:{state.remaining % 60:02d}"
        next_refresh = f"{state.next_refresh // 60}:{state.next_refresh % 60:02d}"
        self.keep_status.setText(f"API agent: {state.api}\nEmbedded Neptun: {state.browser}\n"
                                 f"Remaining: {remaining} · Next refresh: {next_refresh}\n"
                                 f"Attempts: {state.attempts} · API successful: {state.api_successes} · "
                                 f"Browser successful: {state.browser_successes} · Failed: {state.failed_cycles}\n{state.message}")
