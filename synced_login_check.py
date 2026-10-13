"""Offline checks for the two-phase barrier, resets and challenge stop behavior."""
import os
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication
from companion.login import LoginOverlay
from companion.login_coordinator import LoginCoordinator
from companion.window import MainWindow
from companion.browser_view import QWebEngineView


class FakeApi(QObject):
    prepared = Signal(bool, str)
    login_finished = Signal(bool, str)
    idle = Signal()
    challenge_detected = Signal()
    verifying = Signal()

    def __init__(self):
        super().__init__()
        self.busy = self.ready = self.challenge = False
        self.preparations = self.resets = 0
        self.codes = []

    def prepare(self):
        self.preparations += 1
        self.busy = True

    def prepared_ok(self):
        self.busy = False
        self.ready = True
        self.prepared.emit(True, "")

    def login(self, code):
        self.codes.append(code)
        self.ready = False
        self.busy = True

    def finish(self, success):
        self.busy = False
        self.login_finished.emit(success, "" if success else "API sign-in failed.")
        self.idle.emit()

    def reset(self):
        self.resets += 1
        self.ready = False

    def close(self):
        pass


class FakeBrowser(QObject):
    ready_changed = Signal(bool)
    finished = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.ready = self.challenge = False
        self.preparations = self.resets = self.cancels = 0
        self.codes = []

    def prepare(self):
        self.preparations += 1

    def prepared_ok(self):
        self.ready = True
        self.ready_changed.emit(True)

    def start(self, code):
        self.codes.append(code)
        self.ready = False
        self.ready_changed.emit(False)

    def fail(self):
        self.ready = False
        self.ready_changed.emit(False)
        self.finished.emit(False, "Browser sign-in failed.")

    def reset(self):
        self.resets += 1
        self.ready = False
        self.ready_changed.emit(False)

    def cancel(self):
        self.cancels += 1

    def close(self):
        pass


class SyncedLoginCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.api, self.browser = FakeApi(), FakeBrowser()
        self.coordinator = LoginCoordinator(self.api, self.browser)
        self.dialog = LoginOverlay(self.coordinator)
        self.results = []
        self.coordinator.login_finished.connect(lambda ok, message: self.results.append(ok))

    def tearDown(self):
        self.coordinator.close()
        self.dialog.close()

    def ready_both(self):
        self.coordinator.prepare()
        self.api.prepared_ok()
        self.browser.prepared_ok()

    def test_code_hidden_until_both_ready(self):
        self.coordinator.prepare()
        self.browser.prepared_ok()
        self.assertTrue(self.dialog.code.isHidden())
        self.assertEqual(self.coordinator.neptun_status, "awaiting TOTP")
        self.assertEqual(self.coordinator.api_status, "preparing")
        self.api.prepared_ok()
        self.assertFalse(self.dialog.code.isHidden())
        self.assertEqual(self.coordinator.api_status, "awaiting TOTP")

    def test_both_results_required_and_statuses_independent(self):
        self.ready_both()
        self.dialog.code.setText("000000")
        self.dialog.submit()
        self.api.verifying.emit()
        self.browser.finished.emit(True, "")
        self.assertEqual(self.coordinator.neptun_status, "authenticated")
        self.assertEqual(self.coordinator.api_status, "verifying")
        self.assertFalse(self.results)
        self.assertEqual(self.dialog.code.text(), "")
        self.assertEqual(self.api.codes, self.browser.codes)
        self.api.finish(True)
        self.assertEqual(self.results, [True])
        self.assertTrue(self.dialog.isHidden())

    def test_neptun_preserved_when_api_fails_and_retry_is_explicit(self):
        self.ready_both()
        self.coordinator.login("000000")
        self.browser.finished.emit(True, "")
        self.api.finish(False)
        self.assertEqual(self.coordinator.stage, "Neptun connected; API agent unavailable")
        self.assertEqual(self.coordinator.neptun_status, "authenticated")
        self.assertEqual(self.browser.resets, 0)
        self.assertEqual(self.api.resets, 0)
        self.assertFalse(self.dialog.retry.isHidden())
        self.coordinator.retry()
        self.assertEqual((self.api.resets, self.browser.resets), (1, 1))
        self.assertEqual((self.api.preparations, self.browser.preparations), (2, 2))
        self.assertEqual(len(self.api.codes), 1)
        self.assertTrue(self.dialog.code.isHidden())

    def test_inverse_partial_state_preserves_api(self):
        self.ready_both()
        self.coordinator.login("000000")
        self.api.finish(True)
        self.browser.fail()
        self.assertEqual(self.coordinator.stage, "API agent connected; Neptun unavailable")
        self.assertEqual(self.api.resets, 0)
        self.assertEqual(self.coordinator.api_status, "authenticated")

    def test_manual_browser_login_preserves_pending_api_without_submission(self):
        self.ready_both()
        self.browser.finished.emit(True, "")
        self.assertEqual(self.coordinator.phase, "manual_neptun")
        self.assertEqual(self.coordinator.api_status, "awaiting code—not submitted")
        self.assertTrue(self.api.ready)
        self.assertEqual(self.api.resets, 0)
        self.assertEqual(self.api.codes, [])
        self.assertTrue(self.dialog.code.isHidden())
        self.assertFalse(self.dialog.retry.isHidden())
        self.coordinator.retry()
        self.assertEqual((self.api.resets, self.browser.resets), (1, 1))

    def test_manual_browser_login_before_api_preparation_and_expiry(self):
        self.coordinator.prepare()
        self.browser.finished.emit(True, "")
        self.api.prepared_ok()
        self.assertEqual(self.coordinator.api_status, "awaiting code—not submitted")
        self.assertEqual(self.api.resets, 0)
        self.coordinator._timed_out()
        self.assertEqual(self.api.resets, 1)
        self.assertEqual(self.coordinator.neptun_status, "authenticated")
        self.assertEqual(self.coordinator.api_status, "code not submitted; preparation expired")

    def test_code_forwarded_once_and_diagnostics_contain_no_code(self):
        with self.assertLogs("companion.login_coordinator", level="INFO") as captured:
            self.ready_both()
            self.dialog.code.setText("123456")
            self.dialog.submit()
            self.dialog.submit()
            self.api.verifying.emit()
            self.api.finish(True)
            self.browser.finished.emit(True, "")
        self.assertEqual(self.api.codes, ["123456"])
        self.assertEqual(self.browser.codes, ["123456"])
        self.assertNotIn("123456", "\n".join(captured.output))
        self.assertEqual(len(captured.output), 4)

    def test_late_neptun_success_corrects_partial_state(self):
        self.ready_both()
        self.coordinator.login("000000")
        self.browser.fail()
        self.api.finish(True)
        self.assertEqual(self.coordinator.phase, "partial")
        self.browser.finished.emit(True, "")
        self.assertEqual(self.coordinator.phase, "connected")
        self.assertEqual(self.results[-1], True)

    def test_challenge_does_not_offer_retry(self):
        self.ready_both()
        self.coordinator.login("000000")
        self.browser.challenge = True
        self.browser.fail()
        self.api.finish(False)
        self.assertFalse(self.coordinator.can_retry)
        self.assertTrue(self.dialog.retry.isHidden())
        self.coordinator.retry()
        self.assertEqual(self.browser.resets, 0)

    def test_preparation_failure_never_requests_code(self):
        self.coordinator.prepare()
        self.browser.fail()
        self.assertTrue(self.dialog.code.isHidden())
        self.assertFalse(self.api.codes or self.browser.codes)
        self.assertEqual(self.coordinator.phase, "failed")

    def test_visible_nonmodal_centered_popup_and_partial_failure(self):
        with patch.object(QWebEngineView, "load"):
            window = MainWindow()
        window.attach_login(self.coordinator)
        window.show()
        self.ready_both()
        self.app.processEvents()
        popup = window.login_overlay
        self.assertFalse(popup.isWindow())
        self.assertIsNone(self.app.activeModalWidget())
        self.assertTrue(window.neptun.browser.isVisible())
        self.assertFalse(window.neptun.browser.isEnabled())
        self.assertTrue(popup.code.isEnabled())
        self.assertLessEqual(abs(popup.geometry().center().x() - window.neptun.rect().center().x()), 1)
        self.assertLessEqual(abs(popup.geometry().center().y() - window.neptun.rect().center().y()), 1)
        self.coordinator.login("000000")
        self.browser.finished.emit(True, "")
        self.api.finish(False)
        self.assertTrue(window.neptun.browser.isVisible())
        self.assertFalse(window.surface_buttons['Copilot'].isEnabled())
        self.assertFalse(popup.retry.isHidden())
        self.assertTrue(window.neptun.browser.isEnabled())
        window.close()


if __name__ == "__main__":
    unittest.main()
