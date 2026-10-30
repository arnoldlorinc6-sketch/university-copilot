from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QComboBox, QDateTimeEdit, QSpinBox, QLabel, QPushButton)

from companion.ui_components import heading, card, banner, set_button_role


class SessionView(QWidget):
    def __init__(self, connection_state=None, keepalive=None):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(14)
        layout.addWidget(heading('Keepalive', 'Keep both Neptun contexts active during an intentional session.'))
        status_banner, status_layout = banner('success' if connection_state and connection_state.connected else 'warning')
        self.connection_status = QLabel('API agent authenticated' if connection_state and connection_state.connected else 'API agent unavailable')
        self.connection_status.setWordWrap(True)
        status_layout.addWidget(self.connection_status)
        self.training = QLabel(connection_state.training_name if connection_state else '')
        self.training.setTextFormat(Qt.TextFormat.PlainText)
        self.training.setAccessibleName('Active training')
        self.training.setWordWrap(True)
        status_layout.addWidget(self.training)
        warning = QLabel(connection_state.warning if connection_state else '')
        warning.setWordWrap(True)
        status_layout.addWidget(warning)
        layout.addWidget(status_banner)

        cards = QHBoxLayout()
        session_card, session_layout = card('Session', 'Choose how the active Neptun session should be maintained.')
        self.mode = QComboBox(); self.mode.addItems(['Keep alive', 'Timed session'])
        session_form = QFormLayout(); session_form.addRow('Session mode', self.mode)
        self.keep_duration = QSpinBox(); self.keep_duration.setRange(1, 120); self.keep_duration.setValue(60); self.keep_duration.setSuffix(' minutes')
        session_form.addRow('Duration', self.keep_duration)
        session_layout.addLayout(session_form)
        start_row = QHBoxLayout()
        self.start_keepalive = QPushButton('Start keepalive'); set_button_role(self.start_keepalive, 'primary')
        self.stop_keepalive = QPushButton('Stop')
        start_row.addWidget(self.start_keepalive); start_row.addWidget(self.stop_keepalive); start_row.addStretch()
        session_layout.addLayout(start_row); cards.addWidget(session_card, 3)

        live_card, live_layout = card('Live status', 'Both Neptun contexts are verified independently.')
        self.keep_status = QLabel('Normal login required: API agent and Embedded Neptun.')
        self.keep_status.setTextFormat(Qt.TextFormat.PlainText); self.keep_status.setWordWrap(True)
        live_layout.addWidget(self.keep_status); live_layout.addStretch(); cards.addWidget(live_card, 2)
        layout.addLayout(cards)
        self.start_keepalive.setEnabled(False); self.stop_keepalive.setEnabled(False)

        timed_card, timed_layout = card('Timed session', 'Preview only — automatic timed login is not implemented.')
        timed_form = QFormLayout()
        self.timed_start = QDateTimeEdit(QDateTime.currentDateTime().addSecs(3600)); self.timed_start.setDisplayFormat('yyyy-MM-dd HH:mm'); self.timed_start.setCalendarPopup(True)
        self.timed_duration = QSpinBox(); self.timed_duration.setRange(1, 120); self.timed_duration.setValue(60); self.timed_duration.setSuffix(' minutes')
        timed_form.addRow('Start', self.timed_start); timed_form.addRow('Duration', self.timed_duration); timed_layout.addLayout(timed_form)
        self.schedule = QPushButton('Schedule · unavailable in preview'); self.schedule.setEnabled(False)
        timed_layout.addWidget(self.schedule, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(timed_card); layout.addStretch()
        if keepalive is not None: self.bind_keepalive(keepalive)

    def bind_keepalive(self, controller):
        self._keepalive = controller
        self.start_keepalive.clicked.connect(lambda: controller.start(self.keep_duration.value()))
        self.stop_keepalive.clicked.connect(lambda: controller.stop())
        controller.changed.connect(self._keepalive_changed)
        self._keepalive_changed(controller.state)

    def _keepalive_changed(self, state):
        self.start_keepalive.setEnabled(state.can_start); self.stop_keepalive.setEnabled(state.running); self.keep_duration.setEnabled(not state.running)
        remaining = f'{state.remaining // 60}:{state.remaining % 60:02d}'; next_refresh = f'{state.next_refresh // 60}:{state.next_refresh % 60:02d}'
        self.keep_status.setText(f'API agent: {state.api}\nEmbedded Neptun: {state.browser}\nRemaining: {remaining} · Next refresh: {next_refresh}\nAttempts: {state.attempts} · API successful: {state.api_successes} · Browser successful: {state.browser_successes} · Failed: {state.failed_cycles}\n{state.message}')
