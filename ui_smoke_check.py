"""Explicit offline checks; never discover/import the live test scripts."""
import os
import sys
import unittest
from unittest.mock import patch, PropertyMock

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication, QPushButton, QDialog, QLineEdit

from companion.login import LoginOverlay, is_valid_totp
from companion.controller import SessionController
from companion.window import MainWindow
from companion.browser_view import LOGIN_URL, QWebEngineView, NeptunBrowser
from companion.moodle_view import MOODLE_URL
from companion.moodle_connect import MoodleConnectionState
from companion.services import SessionService, ReadOnlyNeptunTools, PlannerService, RegistrationPlanExecutor


class UiSmokeCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_gate(self):
        for invalid in ("", "12345", "1234567", "abcdef", "１２３４５６"):
            self.assertFalse(is_valid_totp(invalid))
        dialog = LoginOverlay(SessionController())
        self.assertEqual(dialog.code.echoMode(), QLineEdit.EchoMode.Password)
        dialog.code.setText("123")
        with patch.object(SessionController, "ready", new_callable=PropertyMock, return_value=True):
            dialog.submit()
        self.assertTrue(dialog.error.text())
        self.assertEqual(dialog.code.text(), "")

    def test_workspace(self):
        # Qt networking runs in Chromium, beyond Python socket mocks.
        # Intercept load itself so this check never requests the live website.
        with patch.object(QWebEngineView, "load") as load:
            window = MainWindow()
            self.assertEqual([c.args[0].toString() for c in load.call_args_list], [LOGIN_URL, MOODLE_URL])
        window.show()
        self.app.processEvents()
        self.assertEqual(window.pages.currentIndex(), 0)
        self.assertTrue(window.neptun.browser.page().profile().isOffTheRecord())
        window.neptun._loaded(True)
        self.assertTrue(window.neptun.indicator.isHidden())
        window.neptun._loaded(False)
        self.assertFalse(window.neptun.indicator.isHidden())
        self.assertFalse(window.neptun.retry.isHidden())
        with patch.object(QWebEngineView, "load") as load:
            window.neptun.retry.click()
            self.assertEqual(load.call_args.args[0].toString(), LOGIN_URL)
        window.set_login_complete(True)
        window.surface_buttons['Copilot'].click()
        self.assertIs(window.pages.currentWidget(), window.workspace)
        self.assertEqual([window.tabs.tabText(i) for i in range(4)], ["Keepalive", "Plan", "Register", "Academic"])
        register = window.tabs.widget(2)
        self.assertEqual(register.plan.count(), 0)
        self.assertEqual(register.term.count(), 0)
        self.assertEqual(register.kind.count(), 0)
        self.assertFalse(register.search_button.isEnabled())
        for index, prefix in ((0, "Schedule"), (2, "Confirm registration")):
            buttons = window.tabs.widget(index).findChildren(QPushButton)
            self.assertTrue(any(b.text().startswith(prefix) and not b.isEnabled() for b in buttons))
        plan = window.tabs.widget(1)
        plan.instruction.setText("<b>local instruction</b>")
        plan.send_message()
        self.assertIn("<b>local instruction</b>", plan.chat.toPlainText())
        window.return_button.click()
        self.assertEqual(window.pages.currentIndex(), 0)
        window.resize(700, 700)
        self.app.processEvents()
        self.assertFalse(hasattr(window.neptun, 'copilot'))
        self.assertNotIn("neptun_session", sys.modules)
        self.assertNotIn("neptun_api", sys.modules)
        window.close()

    def test_fixed_header_navigation_and_collapsible_sidebar_survive_resize(self):
        with patch.object(QWebEngineView, 'load'):
            window = MainWindow()
        self.addCleanup(window.close)
        window.set_login_complete(True)
        window.show()
        for width in (1180, 700, 1450):
            window.resize(width, 780)
            for name in ('Neptun', 'Moodle', 'Copilot'):
                window.surface_buttons[name].click()
                self.app.processEvents()
                self.assertTrue(window.header.isVisible())
                self.assertTrue(window.navigation.isVisible())
                self.assertGreater(window.pages.height(), 0)
        window.surface_buttons['Copilot'].click()
        window.tabs.setCurrentIndex(3)
        selected = window.tabs.currentIndex()
        window.sidebar_toggle.click()
        self.assertEqual(window.sidebar.width(), 64)
        self.assertEqual(window.tabs.currentIndex(), selected)
        self.assertEqual([b.text() for b in window.sidebar_buttons], list('KPRAM'))
        window.sidebar_toggle.click()
        self.assertEqual(window.sidebar.width(), 200)
        self.assertEqual(window.tabs.currentIndex(), selected)
        self.assertFalse(hasattr(window.neptun, 'copilot'))

    def test_moodle_controls_only_when_connection_needs_attention(self):
        with patch.object(QWebEngineView, 'load'):
            window = MainWindow()
        self.addCleanup(window.close)
        view = window.moodle
        self.assertTrue(view.connection_controls.isHidden())
        cases = [('disconnected', 'disconnected', False, False),
                 ('signing_in', 'checking', True, False),
                 ('connected', 'manual_required', False, True),
                 ('authentication_failed', 'connected', False, True),
                 ('connected', 'failed', False, True),
                 ('connected', 'connected', False, False),
                 ('disconnected', 'connected', False, True),
                 ('signing_in', 'checking', True, False),
                 ('connected', 'connected', False, False)]
        for backend, browser, busy, visible in cases:
            with self.subTest(backend=backend, browser=browser):
                view._connection_changed(MoodleConnectionState(backend, browser, busy, False))
                self.assertEqual(not view.connection_controls.isHidden(), visible)

    def test_services_fail_closed(self):
        calls = (
            lambda: SessionService().schedule(None, 60),
            lambda: ReadOnlyNeptunTools().search_courses("", ""),
            lambda: ReadOnlyNeptunTools().get_timetable(""),
            lambda: PlannerService().propose("", ()),
            lambda: RegistrationPlanExecutor().execute_and_verify(None),
        )
        for call in calls:
            with self.assertRaises(NotImplementedError):
                call()

    def test_missing_webengine_is_actionable(self):
        with patch("companion.browser_view.QWebEngineView", None):
            view = NeptunBrowser()
            self.assertIsNone(view.browser)
            self.assertIn("python -m pip install", view.status.text())
            self.assertIn("WebEngine is unavailable", view.status.text())
            view.close()


if __name__ == "__main__":
    with patch("socket.socket.connect", side_effect=AssertionError("Network forbidden in UI checks")):
        unittest.main()
