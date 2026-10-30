"""Offline native Qt settings/consent coverage; no credential reads or HTTP."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from types import SimpleNamespace
import pytest
from PySide6.QtWidgets import QApplication, QMessageBox, QLineEdit
from companion.ai.settings import AISettingsStore, AISettings


@pytest.fixture
def dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr('lecture_note_pipeline.providers.ChatGPTPlanProvider.status',
                        lambda self: SimpleNamespace(state='disconnected'))
    from companion.ai_dialog import AISettingsDialog
    store = SimpleNamespace(load=lambda: None, save=lambda token: None, delete=lambda: None)
    value = AISettingsDialog(store=store, preferences=AISettingsStore(tmp_path / 'ai.json'))
    yield value
    value.close()
    app.processEvents()


def test_default_off_and_no_api_key_field(dialog):
    assert not dialog.fallback.isChecked()
    assert 'Not connected' in dialog.chat_status.text()
    assert not dialog.preferences.path.exists()
    assert all('key' not in line.placeholderText().casefold() for line in dialog.findChildren(QLineEdit))


def test_enabling_requires_explicit_confirmation_and_persists(dialog, monkeypatch):
    calls = []
    def reject(*args, **kwargs):
        calls.append(args)
        return QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, 'question', reject)
    dialog.fallback.setChecked(True)
    assert not dialog.fallback.isChecked()
    assert not dialog.preferences.load().paid_fallback
    assert 'Copilot Credits' in calls[0][2]
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Yes)
    dialog.fallback.setChecked(True)
    assert dialog.preferences.load().paid_fallback
    dialog.fallback.setChecked(False)
    assert not dialog.preferences.load().paid_fallback


def test_mode_and_read_only_credit_status(dialog):
    dialog.mode.setCurrentIndex(1)
    assert dialog.preferences.load() == AISettings('api_only', False)
    dialog._succeeded('refresh_ai', {'health': {'transcription_available': True,
        'capabilities': {'structured_text_reasoning': True, 'structured_visual_reasoning': False}},
        'balance': {'available': 96, 'reserved': 0, 'posted': 96}})
    assert '96' in dialog.credits.text()
    assert 'text reasoning: ready' in dialog.capability_status.text()
    assert 'visual reasoning: unavailable' in dialog.capability_status.text()


def test_settings_write_failure_does_not_enable_consent(dialog, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'question', lambda *a, **k: QMessageBox.StandardButton.Yes)
    def failure(*args):
        raise OSError('private filesystem information')
    monkeypatch.setattr(dialog.preferences, 'save', failure)
    dialog.fallback.setChecked(True)
    assert not dialog.fallback.isChecked()
    assert 'private' not in dialog.status.text()


def test_api_only_plan_ui_reports_limitation_and_disables_actions(monkeypatch):
    from companion.ai import AIAvailability
    from companion.plan_view import PlanView
    app = QApplication.instance() or QApplication([])
    availability = AIAvailability.for_testing()
    availability.settings = AISettings('api_only', False)
    view = PlanView(availability)
    assert not view.approve.isEnabled() and not view.save.isEnabled()
    from PySide6.QtWidgets import QLabel
    assert 'not supported yet' in view.ai_required.findChildren(QLabel)[1].text()
    view.close()
