"""State/visibility tests: page wording and HTTP-agent authentication are irrelevant."""
import os
import time
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QMessageBox

from companion.mandatory_messages import MandatoryMessage, MandatoryMessagesError, SkipResult
from companion.mandatory_messages_ui import MandatoryMessagesUI, MandatoryState, SESSION_READY


@pytest.fixture
def ui():
    app = QApplication.instance() or QApplication([])

    class Browser(QObject):
        loadStarted = Signal()
        urlChanged = Signal()
        loadFinished = Signal(bool)

        def __init__(self):
            super().__init__()
            self.ready = True
            self.reload = Mock()

        def page(self):
            return self

        def runJavaScript(self, script, callback):
            # There is deliberately no document, DOM, heading, button, or page text.
            assert script == SESSION_READY
            callback(self.ready)

    class Api(QObject):
        session_invalidated = Signal()
        login_finished = Signal(bool, str)
        authenticated = False  # Browser login must work independently of HTTP agent.

    view = QWidget()
    QVBoxLayout(view)
    view.browser = Browser()
    controller = MandatoryMessagesUI(view, Api())
    controller.timer.stop()
    yield controller
    controller.close()
    view.deleteLater()
    app.processEvents()


def finish(ui, operation, executing=False):
    ui.start(operation, executing)
    deadline = time.monotonic() + 3
    while ui.worker and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.001)
    assert ui.worker is None


@pytest.mark.parametrize('count', [0, 1, 2])
def test_api_controls_visibility_without_dom_or_http_login(ui, count):
    items = tuple(MandatoryMessage(f'm{n}', f'p{n}') for n in range(count))
    client = Mock()
    client.get_mandatory_messages.return_value = items
    ui.client = client
    ui.observe()
    deadline = time.monotonic() + 3
    while ui.worker and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.001)
    assert ui.items == items
    assert ui.state is (MandatoryState.BLOCKED if count else MandatoryState.NORMAL)
    assert ui.button.isHidden() is (count == 0)


def test_session_not_ready_then_established(ui):
    ui.view.browser.ready = False
    ui.observe()
    assert ui.state is MandatoryState.UNKNOWN
    assert ui.worker is None and ui.button.isHidden()
    client = Mock()
    client.get_mandatory_messages.return_value = (MandatoryMessage('m', 'p'),)
    ui.client = client
    ui.view.browser.ready = True
    ui.session_changed(True)
    deadline = time.monotonic() + 3
    while ui.worker and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.001)
    assert ui.state is MandatoryState.BLOCKED
    assert not ui.button.isHidden()


@pytest.mark.parametrize('status', [401, 403, 500, None])
def test_failure_is_unknown_and_retry_budget_is_bounded(ui, status):
    client = Mock()
    client.get_mandatory_messages.side_effect = MandatoryMessagesError(status)
    ui.client = client
    ui.ready = True
    for _ in range(3):
        finish(ui, client.get_mandatory_messages)
        assert ui.state is MandatoryState.UNKNOWN
        assert ui.button.isHidden()
    ui.next_check = 0
    ui.observe()
    assert client.get_mandatory_messages.call_count == 3
    client.get_mandatory_messages.side_effect = None
    client.get_mandatory_messages.return_value = ()
    ui.session_changed(True)
    deadline = time.monotonic() + 3
    while ui.worker and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.001)
    assert ui.state is MandatoryState.NORMAL


def test_final_empty_hides_and_refreshes(ui):
    ui.items = (MandatoryMessage('m', 'p'),)
    finish(ui, lambda: SkipResult(1, 0, ()), True)
    assert ui.state is MandatoryState.NORMAL
    assert ui.button.isHidden()
    ui.view.browser.reload.assert_called_once()


def test_partial_keeps_button_and_navigation_clears_it(ui, monkeypatch):
    monkeypatch.setattr(QMessageBox, 'warning', lambda *args: None)
    remaining = (MandatoryMessage('m', 'p'),)
    finish(ui, lambda: SkipResult(1, 1, remaining), True)
    assert ui.state is MandatoryState.BLOCKED and not ui.button.isHidden()
    ui.view.browser.urlChanged.emit()
    assert ui.state is MandatoryState.UNKNOWN and ui.button.isHidden()
    finish(ui, lambda: ())
    assert ui.state is MandatoryState.NORMAL and ui.button.isHidden()
    ui.api.session_invalidated.emit()
    finish(ui, lambda: remaining)
    assert ui.state is MandatoryState.BLOCKED and not ui.button.isHidden()


def test_old_navigation_result_is_discarded(ui):
    from threading import Event
    released = Event()
    ui.start(lambda: (released.wait(1), (MandatoryMessage('m', 'p'),))[1], False)
    ui.invalidate()
    released.set()
    deadline = time.monotonic() + 3
    while ui.worker and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(.001)
    assert ui.state is MandatoryState.UNKNOWN and ui.button.isHidden()
