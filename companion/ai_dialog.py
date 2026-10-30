"""Optional pilot AI settings. Secrets remain in the existing secure stores."""
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QCheckBox, QComboBox, QMessageBox
from .backend_dialog import BackendConnectionDialog
from .ai.settings import AISettings, AISettingsStore


class _ChatGPTWorker(QThread):
    succeeded = Signal()
    failed = Signal()
    def run(self):
        try:
            from lecture_note_pipeline.chatgpt_auth import ChatGPTPlanAuth
            ChatGPTPlanAuth().authenticate()
            self.succeeded.emit()
        except Exception:
            self.failed.emit()


class AISettingsDialog(BackendConnectionDialog):
    def __init__(self, parent=None, *, preferences=None, **kwargs):
        super().__init__(parent, **kwargs)
        self.setWindowTitle('AI settings')
        self.layout().itemAt(0).widget().setText('Copilot API: connect this device with your pilot invite code. AI setup is optional.')
        self.test_button.setText('Verify connection')
        self.job_button.hide()  # Developer connection-job probe stays in the legacy dialog.
        self.preferences = preferences or AISettingsStore()
        self._chat_worker = None
        layout = self.layout()
        self.chat_status = QLabel()
        self.chat_status.setWordWrap(True)
        layout.insertWidget(0, self.chat_status)
        self.chat_connect = QPushButton('Connect / reconnect ChatGPT')
        self.chat_disconnect = QPushButton('Disconnect ChatGPT')
        layout.insertWidget(1, self.chat_connect)
        layout.insertWidget(2, self.chat_disconnect)
        self.mode = QComboBox()
        self.mode.addItem('ChatGPT + Copilot API', 'hybrid')
        self.mode.addItem('Copilot API only (lecture AI; Plan unavailable)', 'api_only')
        self.mode.setToolTip('Copilot API tasks consume Copilot Credits. AI setup is optional.')
        value = self.preferences.load()
        self.mode.setCurrentIndex(1 if value.mode == 'api_only' else 0)
        layout.insertWidget(3, self.mode)
        self.fallback = QCheckBox('Allow paid Copilot API fallback when ChatGPT cannot complete reasoning')
        self.fallback.setChecked(value.paid_fallback)
        layout.insertWidget(4, self.fallback)
        explanation = QLabel('Fallback is off by default. Enabling it authorizes eligible reasoning retries to use '
            'Copilot Credits. API-only mode uses Copilot Credits for all AI tasks, independently of this toggle. '
            'Transcription always uses Copilot API. ChatGPT does not transcribe recordings. '
            'Copilot API planning is not supported yet. You can use all non-AI features without setup.')
        explanation.setWordWrap(True)
        layout.insertWidget(5, explanation)
        self.capability_status = QLabel('Copilot API capability status: refresh to verify configuration.')
        self.capability_status.setWordWrap(True)
        layout.insertWidget(6, self.capability_status)
        self.refresh_ai = QPushButton('Refresh Copilot API status and credits')
        layout.insertWidget(7, self.refresh_ai)
        self.refresh_ai.clicked.connect(lambda: self._start('refresh_ai'))
        self.chat_connect.clicked.connect(self._connect_chatgpt)
        self.chat_disconnect.clicked.connect(self._disconnect_chatgpt)
        self.fallback.toggled.connect(self._fallback_changed)
        self.mode.currentIndexChanged.connect(lambda: self._save())
        self._refresh_chatgpt()

    def _refresh_chatgpt(self):
        from lecture_note_pipeline.providers import ChatGPTPlanProvider
        from planner.runtime import configured_plan_model
        state = ChatGPTPlanProvider().status().state
        label = {'connected': 'Connected', 'expired_refreshable': 'Connected (refresh needed)',
                 'disconnected': 'Not connected'}.get(state, 'Reauthentication required')
        try:
            model_info = ' Plan model: ' + configured_plan_model() + '.'
        except ValueError:
            model_info = ' Plan model configuration is invalid.'
        self.chat_status.setText('ChatGPT: ' + label + '. Text, visual and Plan reasoning; no transcription.' + model_info)
        self.chat_disconnect.setEnabled(state != 'disconnected')

    def _fallback_changed(self, enabled):
        if enabled and QMessageBox.question(self, 'Allow paid fallback?',
            'Allow eligible reasoning tasks to use Copilot API when ChatGPT is unavailable? '
            'This can consume Copilot Credits until you turn this setting off.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            self.fallback.blockSignals(True)
            self.fallback.setChecked(False)
            self.fallback.blockSignals(False)
            return
        self._save()

    def _save(self):
        try:
            self.preferences.save(AISettings(self.mode.currentData(), self.fallback.isChecked()))
        except (OSError, ValueError):
            self.status.setText('AI preferences could not be saved. Previous preferences remain in effect.')
            value = self.preferences.load()
            self.fallback.blockSignals(True)
            self.fallback.setChecked(value.paid_fallback)
            self.fallback.blockSignals(False)
            self.mode.blockSignals(True)
            self.mode.setCurrentIndex(1 if value.mode == 'api_only' else 0)
            self.mode.blockSignals(False)
            return
        self.status_changed.emit('settings')

    def _connect_chatgpt(self):
        if self.busy:
            return
        self._chat_worker = _ChatGPTWorker(self)
        self.chat_connect.setEnabled(False)
        self.chat_disconnect.setEnabled(False)
        self._chat_worker.succeeded.connect(lambda: self.status.setText('ChatGPT connected.'))
        self._chat_worker.failed.connect(lambda: self.status.setText('ChatGPT connection failed. Try reconnecting.'))
        self._chat_worker.finished.connect(self._chat_finished)
        self._chat_worker.start()

    def _chat_finished(self):
        worker, self._chat_worker = self._chat_worker, None
        worker.deleteLater()
        self.chat_connect.setEnabled(True)
        self._refresh_chatgpt()
        self.status_changed.emit('settings')
        self.operation_finished.emit()

    def _disconnect_chatgpt(self):
        if self.busy:
            return
        try:
            from lecture_note_pipeline.chatgpt_auth import ChatGPTPlanAuth
            ChatGPTPlanAuth().clear()
            self._refresh_chatgpt()
            self.status_changed.emit('settings')
        except Exception:
            self.status.setText('ChatGPT authorization could not be cleared securely.')

    def _succeeded(self, operation, value):
        if operation == 'refresh_ai':
            caps = value['health'].get('capabilities') or {}
            self.capability_status.setText('Copilot API - Transcription: ' +
                ('ready' if value['health'].get('transcription_available') else 'unavailable') +
                '; text reasoning: ' + ('ready' if caps.get('structured_text_reasoning') else 'unavailable') +
                '; visual reasoning: ' + ('ready' if caps.get('structured_visual_reasoning') else 'unavailable') +
                '. Configuration verified; provider execution may still fail.')
            super()._succeeded('balance', value['balance'])
        else:
            super()._succeeded(operation, value)

    @property
    def busy(self):
        return self._worker is not None or self._chat_worker is not None

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            event.accept()
