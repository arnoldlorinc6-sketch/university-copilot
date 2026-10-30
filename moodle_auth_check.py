"""Host Moodle authentication checks using the REAL imported flow and fake HTTP."""
import json
import os
import threading
import time
import unittest
from dataclasses import asdict
from unittest.mock import MagicMock, Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QTimer, QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from companion.moodle_controller import MoodleSessionController
from companion.controller import SessionController
from companion.window import MainWindow
from companion.browser_view import QWebEngineView
from moodle_acquisition.auth import BASE, IDP


SECRET = 'SYNTHETIC_PRIVATE_SENTINEL'
LOGGED_IN = '<a href="/moodle/login/logout.php">Logout</a>'
COURSES = LOGGED_IN + '<a href="/moodle/course/view.php?id=42">' + SECRET + '</a>'


def response(html='', url=BASE):
    result = MagicMock()
    result.text, result.url = html, url
    result.__enter__.return_value = result
    result.__exit__.return_value = False
    return result


class MoodleAuthCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.controller = MoodleSessionController(self.app)
        self.neptun = SessionController(self.app)
        self.neptun._session = self.neptun_session = Mock()
        self.neptun.keepalive = Mock()
        self.states = []
        self.controller.changed.connect(self.states.append)
        self.sessions, self.threads = [], []
        self.gate = threading.Event()
        self.entered = threading.Event()
        self.block_at = None
        self.failure_at = None
        self.empty_courses = False
        self.patches = [
            patch('moodle_acquisition.auth.load_dotenv'),
            patch.dict(os.environ, {'MOODLE_USERNAME': SECRET, 'MOODLE_PASSWORD': SECRET}),
            patch('moodle_acquisition.auth.requests.Session', side_effect=self.new_session),
            patch('socket.socket.connect', side_effect=AssertionError('No network')),
        ]
        for p in self.patches:
            p.start()

    def new_session(self):
        session = Mock()
        session.headers = {'private': SECRET}
        session.cookies = {SECRET: SECRET}
        calls = []

        def request(method, url, **kwargs):
            self.threads.append(threading.get_ident())
            calls.append((method, url))
            index = len(calls)
            if self.block_at == index:
                self.entered.set()
                if not self.gate.wait(5):
                    raise RuntimeError('Fixture timeout')
            if self.failure_at == index:
                raise RuntimeError(SECRET + ' AuthState SAMLResponse RelayState sesskey cookies <html>')
            if index == 1:
                return response('<form method="post"><input name="username"><input name="password"><input name="AuthState" value="' + SECRET + '"></form>', url=IDP)
            if index == 2:
                return response('<form action="https://itc.semmelweis.hu/Shibboleth.sso/SAML2/POST">'
                    '<input name="SAMLResponse" value="' + SECRET + '">'
                    '<input name="RelayState" value="' + SECRET + '"></form>')
            if index == 3:
                return response()
            if index == 4:
                return response(LOGGED_IN)
            return response(LOGGED_IN if self.empty_courses else COURSES)

        session.request.side_effect = request
        self.sessions.append(session)
        return session

    def tearDown(self):
        self.gate.set()
        self.controller.finish_shutdown()
        self.neptun.close()
        for p in reversed(self.patches):
            p.stop()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def wait(self, predicate):
        end = time.monotonic() + 6
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), 'Fixture operation did not complete')

    def connect(self):
        self.controller.login()
        self.wait(lambda: not self.controller.busy)

    def test_real_login_then_verification_read_and_sanitized_transition(self):
        self.connect()
        self.assertTrue(self.controller.authenticated)
        self.assertEqual([s.phase for s in self.states], ['disconnected', 'signing_in', 'verifying', 'connected'])
        self.assertEqual([call.args[0] for call in self.sessions[0].request.call_args_list],
                         ['GET', 'POST', 'POST', 'GET', 'GET'])
        self.assertEqual(self.sessions[0].request.call_args.args, ('GET', BASE + 'my/'))
        self.assertIs(self.controller._client.session, self.sessions[0])
        self.assertTrue(all(t != threading.get_ident() for t in self.threads))
        self.sessions[0].close.assert_not_called()
        exposed = json.dumps([asdict(s) for s in self.states]) + repr([s.message for s in self.states])
        self.assertNotIn(SECRET, exposed)
        self.assertNotIn('<html>', exposed)
        self.assertEqual(set(asdict(self.controller.state)), {'phase', 'busy'})

    def test_authentication_failure_is_private_and_does_not_touch_neptun(self):
        self.failure_at = 2
        with self.assertNoLogs(level='DEBUG'):
            self.connect()
        self.assertEqual(self.controller.state.phase, 'authentication_failed')
        self.assertFalse(self.controller.authenticated)
        self.sessions[0].close.assert_called_once()
        self.assertIs(self.neptun._session, self.neptun_session)
        self.assertTrue(self.neptun.authenticated)
        self.neptun_session.close.assert_not_called()
        self.neptun.keepalive.session_reset.assert_not_called()
        for state in self.states:
            for secret in (SECRET, 'AuthState', 'SAMLResponse', 'RelayState', 'sesskey', '<html>'):
                self.assertNotIn(secret, json.dumps(asdict(state)) + state.message)

    def test_verification_failure_closes_nominally_authenticated_session(self):
        self.failure_at = 5
        self.connect()
        self.assertEqual(self.controller.state.phase, 'verification_failed')
        self.assertFalse(self.controller.authenticated)
        self.sessions[0].close.assert_called_once()
        self.assertNotIn('connected', [s.phase for s in self.states])

    def test_empty_course_discovery_fails_verification(self):
        self.empty_courses = True
        self.connect()
        self.assertEqual(self.controller.state.phase, 'verification_failed')
        self.sessions[0].close.assert_called_once()

    def test_logout_and_relogin_use_new_independent_session(self):
        self.connect()
        first = self.sessions[0]
        self.controller.reset()
        first.close.assert_called_once()
        self.assertFalse(self.controller.authenticated)
        self.connect()
        self.assertIsNot(first, self.controller._client.session)
        self.assertIsNot(self.neptun_session, self.controller._client.session)
        self.neptun.reset()
        self.assertTrue(self.controller.authenticated)
        self.sessions[1].close.assert_not_called()
        self.controller.close()
        self.sessions[1].close.assert_called_once()

    def test_failed_relogin_cannot_leave_previous_connected_session(self):
        self.connect()
        previous = self.controller._client.session
        self.failure_at = 2
        self.connect()
        self.assertFalse(self.controller.authenticated)
        self.assertIsNone(self.controller._client)
        previous.close.assert_called_once()
        self.sessions[1].close.assert_called_once()
        self.assertIsNot(previous, self.sessions[1])

    def test_reset_during_login_stays_responsive_and_discards_late_session(self):
        self.block_at = 2
        self.controller.login()
        self.wait(self.entered.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        self.controller.reset()
        self.controller.login()  # Still busy: no second concurrent Requests flow.
        self.wait(lambda: bool(ticks))
        self.assertEqual(len(self.sessions), 1)
        self.sessions[0].close.assert_not_called()
        self.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertFalse(self.controller.authenticated)
        self.sessions[0].close.assert_called_once()
        self.assertEqual(self.sessions[0].request.call_count, 4)  # No verification after cancellation.
        self.assertNotIn('connected', [s.phase for s in self.states])

    def test_reset_after_worker_success_before_queued_signal_discards_result(self):
        self.controller.login()
        self.assertTrue(self.controller._worker.wait(5000))
        self.controller.reset()
        self.wait(lambda: not self.controller.busy)
        self.assertFalse(self.controller.authenticated)
        self.sessions[0].close.assert_called_once()

    def test_close_during_verification_does_not_block_or_reconnect(self):
        self.block_at = 5
        self.controller.login()
        self.wait(self.entered.is_set)
        closed = []
        self.controller.closed.connect(lambda: closed.append(True))
        self.controller.close()
        self.assertTrue(self.controller.busy)
        self.assertFalse(closed)
        self.gate.set()
        self.wait(lambda: bool(closed))
        self.assertEqual(self.controller.state.phase, 'closed')
        self.sessions[0].close.assert_called_once()
        self.controller.login()
        self.assertEqual(len(self.sessions), 1)

    def test_explicit_app_shutdown_drains_with_qt_event_processing(self):
        self.block_at = 2
        self.controller.login()
        self.wait(self.entered.is_set)
        QTimer.singleShot(0, self.gate.set)
        self.controller.finish_shutdown()  # Completion requires Qt to run the timer.
        self.assertFalse(self.controller.busy)
        self.sessions[0].close.assert_called_once()

    def test_host_shows_four_independent_states_without_browser_changes(self):
        with patch.object(QWebEngineView, 'load'):
            window = MainWindow()
        window.attach_moodle(self.controller)
        window.show()
        self.addCleanup(window.close)
        profiles = (window.neptun._profile, window.moodle._profile)
        pages = (window.neptun.browser.page(), window.moodle.browser.page())
        with patch.object(QWebEngineView, 'load') as load, patch.object(QWebEngineView, 'setPage') as set_page:
            for neptun_connected in (False, True):
                self.neptun._session = self.neptun_session if neptun_connected else None
                window.set_login_complete(neptun_connected)
                for moodle_connected in (False, True):
                    if moodle_connected:
                        window.moodle.backend_login.click()
                        self.wait(lambda: not self.controller.busy)
                    else:
                        self.controller.reset()
                    self.assertEqual(self.controller.authenticated, moodle_connected)
                    self.assertEqual(self.neptun.authenticated, neptun_connected)
                    self.assertEqual(window.surface_buttons['Copilot'].isEnabled(), neptun_connected)
                    expected = 'connected' if moodle_connected else 'disconnected'
                    self.assertEqual(window.moodle_backend_status.text(), 'Moodle backend: ' + expected)
            load.assert_not_called()
            set_page.assert_not_called()
        self.assertEqual((window.neptun._profile, window.moodle._profile), profiles)
        self.assertEqual((window.neptun.browser.page(), window.moodle.browser.page()), pages)
        self.assertIsNot(profiles[0], profiles[1])
        self.assertIsNot(self.controller, self.neptun)
        self.assertIs(self.controller.parent(), self.app)
        self.assertNotIn(SECRET, window.moodle.backend_status.text())

    def test_host_close_waits_asynchronously_for_worker_cleanup(self):
        with patch.object(QWebEngineView, 'load'):
            window = MainWindow()
        window.attach_moodle(self.controller)
        window._keepalive = Mock()
        window.show()
        self.block_at = 2
        self.controller.login()
        self.wait(self.entered.is_set)
        window.close()
        self.assertTrue(window.isVisible())
        self.assertTrue(window._waiting_for_moodle_close)
        window._keepalive.close.assert_called_once()
        QTimer.singleShot(0, self.gate.set)
        self.wait(lambda: not window.isVisible())
        self.assertFalse(self.controller.busy)
        self.sessions[0].close.assert_called_once()


class SeKaFormCheck(unittest.TestCase):
    def form(self, action, hidden=''):
        return response('<form method="post" action="' + action + '">'
                        '<input name="username" type="text"><input name="password" type="password">'
                        + hidden + '</form>', url=IDP.removesuffix('.php') + '?AuthState=synthetic')

    def test_query_state_login_sequence(self):
        from moodle_acquisition.auth import login
        target = IDP.removesuffix('.php') + '?AuthState=synthetic%2Bstate%26value'
        session = Mock()
        session.request.side_effect = [self.form(target),
            response('<form action="https://itc.semmelweis.hu/Shibboleth.sso/SAML2/POST">'
                     '<input name="SAMLResponse" value="synthetic"><input name="RelayState" value="synthetic"></form>'),
            response(), response(LOGGED_IN)]
        with patch('moodle_acquisition.auth.requests.Session', return_value=session):
            self.assertIs(login(('synthetic-user', 'synthetic-password')), session)
        call = session.request.call_args_list[1]
        self.assertEqual(call.args, ('POST', target))
        self.assertEqual(call.kwargs['data'], {'username': 'synthetic-user', 'password': 'synthetic-password'})

    def test_unsafe_or_ambiguous_forms_rejected_before_credentials(self):
        from moodle_acquisition.auth import login, MoodleError
        for action, hidden in [
            ('https://evil.invalid/core/loginuserpass?AuthState=synthetic', ''),
            (IDP + '/unexpected?AuthState=synthetic', ''),
            (IDP, ''),
            (IDP + '?AuthState=', ''),
            (IDP + '?AuthState=one&AuthState=two', ''),
            (IDP + '?AuthState=one', '<input name="AuthState" value="different">'),
        ]:
            with self.subTest(action=action):
                session = Mock()
                session.request.return_value = self.form(action, hidden)
                with patch('moodle_acquisition.auth.requests.Session', return_value=session):
                    with self.assertRaises(MoodleError):
                        login(('synthetic-user', 'synthetic-password'))
                self.assertEqual(session.request.call_count, 1)
                session.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
