"""Offline integration checks with synthetic responses; no credential-file reads."""
import importlib
import os
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog
from companion.controller import SessionController
from companion.login import LoginOverlay
from companion.session_view import SessionView


def response(status, data):
    return SimpleNamespace(status_code=status, json=lambda: {"data": data},
                           raise_for_status=lambda: None)


class LoginIntegrationCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        # Intercept import-time credential loading before importing the live modules.
        with patch("dotenv.load_dotenv") as loader, patch("truststore.inject_into_ssl"):
            cls.session_module = importlib.import_module("neptun_session")
            loader.assert_called_once()
        cls.api_module = importlib.import_module("neptun_api")

    def wait_until(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(condition(), "Background operation did not complete")

    def fake_session(self, first=None, second=None):
        session = Mock()
        session.headers = {}
        session.post.side_effect = [
            first or response(202, {"isTwoFactorRequired": True}),
            second or response(200, {"accessToken": "synthetic-test-token"}),
        ]
        return session

    def prepare_controller(self, controller):
        with patch.object(self.session_module, "prepare_authentication", return_value=Mock()):
            controller.prepare()
            self.wait_until(lambda: controller.ready)

    def test_split_stages_retain_one_pending_session(self):
        session = self.fake_session()
        with patch.object(self.session_module, "_load_credentials", return_value=("synthetic", "synthetic")), \
             patch.object(self.session_module.requests, "Session", return_value=session):
            pending = self.session_module.prepare_authentication()
            self.assertEqual(session.post.call_count, 1)
            self.assertEqual(session.post.call_args.kwargs["json"]["token"], "")
            result = self.session_module.complete_authentication(pending, "000000")
            self.assertIs(result, session)
            self.assertEqual(session.post.call_count, 2)
            with self.assertRaises(RuntimeError):
                self.session_module.complete_authentication(pending, "000000")
            self.assertEqual(session.post.call_count, 2)

    def test_reset_discards_late_preparation_result(self):
        controller = SessionController()
        release = threading.Event()
        pending = Mock()
        emitted = []
        controller.prepared.connect(lambda *args: emitted.append(True))
        def prepare():
            release.wait(3)
            return pending
        with patch.object(self.session_module, "prepare_authentication", side_effect=prepare):
            controller.prepare()
            controller.reset()
            release.set()
            self.wait_until(lambda: not controller.busy)
        pending.close.assert_called_once()
        self.assertFalse(emitted)
        self.assertFalse(controller.ready)
        controller.close()

    def test_gui_and_cli_authentication_compatibility(self):
        for supplied in (True, False):
            session = self.fake_session()
            with patch.object(self.session_module, "_load_credentials", return_value=("synthetic-user", "synthetic-password")), \
                 patch.object(self.session_module.requests, "Session", return_value=session), \
                 patch("builtins.input", return_value="000000") as prompt:
                result = self.session_module.authenticate(totp_code="000000") if supplied else self.session_module.authenticate()
            self.assertIs(result, session)
            self.assertEqual(prompt.call_count, 0 if supplied else 1)
            self.assertEqual(session.post.call_count, 2)
            self.assertEqual(session.get.call_args.args[0], self.session_module.LOGIN_URL)
            self.assertEqual(session.post.call_args.args[0], self.session_module.AUTH_URL)
            self.assertEqual(session.headers["Authorization"], "Bearer synthetic-test-token")

    def test_authentication_safety_checks(self):
        cases = [
            (response(403, {}), None, "000000", 1),
            (response(202, {"isCaptchaRequired": True}), None, "000000", 1),
            (response(202, {"isTwoFactorRequired": False}), None, "000000", 1),
            (None, None, "123", 1),
            (None, response(401, {}), "000000", 2),
            (None, response(200, {}), "000000", 2),
            (None, response(200, {"accessToken": "synthetic", "isTwoFactorRequired": True}), "000000", 2),
        ]
        for first, second, code, calls in cases:
            session = self.fake_session(first, second)
            with patch.object(self.session_module, "_load_credentials", return_value=("synthetic", "synthetic")), \
                 patch.object(self.session_module.requests, "Session", return_value=session):
                with self.assertRaises(RuntimeError):
                    self.session_module.authenticate(totp_code=code)
            self.assertEqual(session.post.call_count, calls)

    def test_worker_responsiveness_success_and_cleanup(self):
        controller = SessionController()
        dialog = LoginOverlay(controller)
        dialog.show()
        session = Mock()
        release = threading.Event()
        worker_threads = []

        def authenticate(*args):
            worker_threads.append(threading.get_ident())
            if not release.wait(3):
                raise RuntimeError("Synthetic worker timeout")
            return session

        trainings = [{"name": "Inactive", "is_active": False},
                     {"name": "Example active training", "is_active": True}]
        try:
            with patch.object(self.session_module, "complete_authentication", side_effect=authenticate) as auth, \
                 patch.object(self.api_module, "get_student_trainings", return_value=trainings) as read:
                self.prepare_controller(controller)
                dialog.code.setText("000000")
                dialog.submit()
                self.assertFalse(dialog.button.isEnabled())
                self.assertEqual(dialog.code.text(), "")
                dialog.submit()
                dialog.close()
                self.assertTrue(dialog.isVisible())
                ticks = []
                QTimer.singleShot(0, lambda: ticks.append(True))
                self.wait_until(lambda: bool(ticks))
                self.assertTrue(controller.busy)
                release.set()
                self.wait_until(lambda: not controller.busy)
                self.assertEqual(auth.call_count, 1)
                read.assert_called_once_with(session)
            self.assertNotEqual(worker_threads[0], threading.get_ident())
            self.assertTrue(controller.authenticated)
            self.assertTrue(dialog.isHidden())
            view = SessionView(controller.state)
            self.assertEqual(view.training.text(), "Example active training")
            self.assertEqual(view.connection_status.text(), "API agent authenticated")
        finally:
            release.set()
            controller.close()
            dialog.close()
        session.close.assert_called_once()
        self.assertFalse(controller.authenticated)

    def test_failure_is_safe_and_retry_works(self):
        controller = SessionController()
        dialog = LoginOverlay(controller)
        with patch.object(self.session_module, "complete_authentication", side_effect=RuntimeError("SENSITIVE-SENTINEL")), \
             patch.object(self.api_module, "get_student_trainings") as read:
            self.prepare_controller(controller)
            dialog.code.setText("000000")
            dialog.submit()
            self.wait_until(lambda: not controller.busy)
            self.assertFalse(controller.authenticated)
            self.assertTrue(dialog.button.isEnabled())
            self.assertEqual(dialog.code.text(), "")
            self.assertNotIn("SENSITIVE-SENTINEL", dialog.error.text())
            read.assert_not_called()
        with patch.object(self.session_module, "complete_authentication", return_value=Mock()), \
             patch.object(self.api_module, "get_student_trainings", return_value=[]):
            self.prepare_controller(controller)
            dialog.code.setText("000000")
            dialog.submit()
            self.wait_until(lambda: not controller.busy)
            self.assertTrue(controller.authenticated)
            self.assertIn("No active training", controller.state.warning)
        controller.close()

    def test_training_read_failure_is_safe(self):
        controller = SessionController()
        with patch.object(self.session_module, "complete_authentication", return_value=Mock()), \
             patch.object(self.api_module, "get_student_trainings", side_effect=RuntimeError("SENSITIVE-SENTINEL")) as read:
            self.prepare_controller(controller)
            controller.login("000000")
            self.wait_until(lambda: not controller.busy)
            self.assertFalse(controller.authenticated)
            self.assertTrue(controller.state.warning)
            self.assertNotIn("SENSITIVE-SENTINEL", controller.state.warning)
            self.assertEqual(read.call_count, 1)
        controller.close()


if __name__ == "__main__":
    with patch("socket.socket.connect", side_effect=AssertionError("Network forbidden in offline checks")):
        unittest.main()
