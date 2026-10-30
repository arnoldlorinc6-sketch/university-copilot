"""Parallel Moodle login: real WebEngine loopback flow plus imported backend fixtures."""
import json
import logging
import os
import threading
import time
import unittest
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
from PySide6.QtCore import QCoreApplication, QEvent, QTimer, QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
from requests import Session as RealSession
from companion.window import MainWindow
from companion.browser_view import QWebEngineView
from companion.moodle_controller import MoodleSessionController
from companion.moodle_connect import MoodleConnectCoordinator
from companion.moodle_browser_login import MoodleBrowserLoginCoordinator
from companion import moodle_browser_scripts as scripts
from moodle_auth_check import response
from neptun_app import start_authentication
from companion.login_coordinator import LoginCoordinator
from synced_login_check import FakeApi, FakeBrowser


USER = 'synthetic USERNAME PASSWORD CREDENTIALS " \\ user'
PASSWORD = 'synthetic password " \\ </script> árvíz value'
PAIR = (USER, PASSWORD)


class LocalOnly(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        if info.requestUrl().host() not in ('127.0.0.1', 'localhost'):
            info.block(True)


class MoodleParallelCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.mode = 'normal'
        self.image_submit = False
        self.query_state = False
        self.browser_queries = []
        self.idp_delay = 0
        self.browser_posts = []
        self.sessions = []
        self.backend_failure = False
        self.backend_gate = None
        self.backend_entered = threading.Event()
        self.source_gate = None
        self.source_entered = threading.Event()
        self.source_calls = 0
        self.source_failure = False
        self.states = []
        self.browser_states = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *unused):
                pass

            def redirect(self, target, cookie=False):
                self.send_response(302)
                self.send_header('Location', target)
                if cookie:
                    self.send_header('Set-Cookie', 'browser_only=synthetic-browser; Path=/; HttpOnly')
                self.end_headers()

            def html(self, value):
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.end_headers()
                self.wfile.write(value.encode())

            def do_GET(self):
                path = urlsplit(self.path).path
                if path == '/moodle/auth/shibboleth/index.php':
                    target = outer.idp + (scripts.IDP_PATH.removesuffix('.php') if outer.query_state else scripts.IDP_PATH) + '?AuthState=synthetic-browser-state'
                    if outer.mode == 'external':
                        target = target.replace('127.0.0.1', 'localhost')
                    elif outer.mode == 'unexpected_path':
                        target = outer.idp + '/unexpected'
                    self.redirect(target)
                    return
                if path in (*scripts.IDP_PATHS, '/unexpected'):
                    action = outer.idp + (scripts.IDP_PATH.removesuffix('.php') if outer.query_state else scripts.IDP_PATH)
                    if outer.query_state:
                        action += '?AuthState=synthetic-browser-state'
                    state_input = '' if outer.query_state else '<input name="AuthState" type="hidden" value="synthetic-browser-state">'
                    if outer.mode == 'missing_state':
                        action = action.split('?')[0]
                        state_input = ''
                    elif outer.mode == 'duplicate_state':
                        action += '&AuthState=another-state'
                    if outer.mode == 'unsafe_action':
                        action = outer.moodle + '/steal'
                    user_name = 'unknown_user' if outer.mode == 'unknown_form' else 'username'
                    extra = '<div class="g-recaptcha" data-sitekey="synthetic"></div>' if outer.mode == 'captcha' else ''
                    if outer.mode == 'mfa':
                        extra = '<input name="otp" autocomplete="one-time-code">'
                    submit = ('<input type="image" alt="Login" src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==">'
                              if outer.image_submit else '<button type="submit">Sign in</button>')
                    self.html('<html><body><form method="post" action="' + action + '">'
                              '<input name="' + user_name + '" type="text"><input name="password" type="password">'
                              + state_input + extra +
                              submit + '</form></body></html>')
                    return
                if path == '/moodle/manual-complete':
                    self.redirect(outer.moodle + '/moodle/my/', cookie=True)
                    return
                if path.startswith('/moodle/'):
                    if 'browser_only=synthetic-browser' in self.headers.get('Cookie', ''):
                        self.html('<a href="/moodle/login/logout.php?sesskey=synthetic-browser-key">Logout</a>')
                    else:
                        self.html('<a href="/moodle/auth/shibboleth/index.php">Login</a>')
                    return
                self.html('<p>Unknown page</p>')

            def do_POST(self):
                fields = parse_qs(self.rfile.read(int(self.headers.get('Content-Length', '0'))).decode())
                outer.browser_queries.append(parse_qs(urlsplit(self.path).query))
                outer.browser_posts.append((urlsplit(self.path).path, fields, self.headers.get('Cookie', '')))
                if urlsplit(self.path).path in scripts.IDP_PATHS:
                    time.sleep(outer.idp_delay)
                    # This is the SITE'S normal SAML auto-submit, not the coordinator.
                    self.html('<form method="post" action="' + outer.moodle + scripts.ACS_PATH + '">'
                              '<input name="SAMLResponse" value="synthetic-browser-assertion" type="hidden">'
                              '<input name="RelayState" value="synthetic-browser-relay" type="hidden">'
                              '</form><script>document.forms[0].submit();</script>')
                else:
                    self.redirect(outer.moodle + '/moodle/my/', cookie=True)

        self.servers = [ThreadingHTTPServer(('127.0.0.1', 0), Handler) for _ in range(2)]
        for server in self.servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        self.moodle, self.idp = [f'http://127.0.0.1:{s.server_port}' for s in self.servers]
        self.patches = [patch.object(scripts, 'MOODLE_ORIGIN', self.moodle), patch.object(scripts, 'IDP_ORIGIN', self.idp),
                        patch('moodle_acquisition.auth.load_dotenv', side_effect=AssertionError('Snapshot must be reused')),
                        patch('moodle_acquisition.auth.requests.Session', side_effect=self.backend_session),
                        patch('socket.socket.connect', side_effect=AssertionError('No external Python network'))]
        for p in self.patches:
            p.start()
        with patch.object(QWebEngineView, 'load'):
            self.window = MainWindow()
        self.window.show()
        self.page = self.window.moodle.browser.page()
        self.interceptor = LocalOnly(self.window.moodle._profile)
        self.window.moodle._profile.setUrlRequestInterceptor(self.interceptor)
        self.backend = MoodleSessionController(self.app)
        self.browser = MoodleBrowserLoginCoordinator(self.page, self.app)
        self.connection = MoodleConnectCoordinator(self.backend, self.browser, self.app, self.credentials)
        self.window.attach_moodle(self.backend, self.connection)
        self.window.surface_buttons['Moodle'].click()
        self.connection.changed.connect(self.states.append)
        self.browser.changed.connect(self.browser_states.append)
        self.load(self.moodle + '/moodle/')

    def backend_session(self):
        session = RealSession()
        session.cookies.set('backend_only', 'synthetic-backend')
        close = session.close
        session.close = Mock(wraps=close)
        calls = []

        def request(method, url, **kwargs):
            calls.append((method, url))
            self.backend_entered.set()
            if self.backend_gate and not self.backend_gate.wait(6):
                raise RuntimeError('fixture timeout')
            if self.backend_failure:
                raise RuntimeError(PASSWORD + ' AuthState SAMLResponse RelayState sesskey')
            if len(calls) == 1:
                return response('<form method="post"><input name="username"><input name="password"><input name="AuthState" value="synthetic-backend-state"></form>', url='https://seka.semmelweis.hu/simplesaml/module.php/core/loginuserpass.php')
            if len(calls) == 2:
                self.assertTrue(kwargs['data']['username'] == USER and kwargs['data']['password'] == PASSWORD)
                return response('<form action="https://itc.semmelweis.hu/Shibboleth.sso/SAML2/POST">'
                                '<input name="SAMLResponse" value="synthetic-backend-assertion">'
                                '<input name="RelayState" value="synthetic-backend-relay"></form>')
            if len(calls) == 3:
                return response()
            return response('<a href="/moodle/login/logout.php">Logout</a><a href="/moodle/course/view.php?id=42">Synthetic course</a>')

        session.request = Mock(side_effect=request)
        self.sessions.append(session)
        return session

    def credentials(self):
        self.source_calls += 1
        self.source_entered.set()
        if self.source_gate and not self.source_gate.wait(6):
            raise RuntimeError('fixture timeout')
        if self.source_failure:
            raise RuntimeError(PASSWORD)
        return PAIR

    def tearDown(self):
        if self.backend_gate:
            self.backend_gate.set()
        if self.source_gate:
            self.source_gate.set()
        self.connection.finish_shutdown()
        self.window.close()
        for _ in range(3):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        for p in reversed(self.patches):
            p.stop()
        for server in self.servers:
            server.shutdown()
            server.server_close()

    def wait(self, predicate):
        end = time.monotonic() + 12
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), 'Synthetic parallel check timed out')

    def load(self, url):
        results = []
        self.page.loadFinished.connect(results.append)
        self.page.load(QUrl(url))
        self.wait(lambda: bool(results))
        self.page.loadFinished.disconnect(results.append)
        self.assertTrue(results[-1])

    def js(self, script):
        result = []
        self.page.runJavaScript(script, result.append)
        self.wait(lambda: bool(result))
        return result[0]

    def connect(self):
        self.window.moodle.backend_login.click()
        self.wait(lambda: not self.connection.busy)

    def test_one_action_parallel_normal_flow_fresh_session_material_and_privacy(self):
        self.backend_gate = threading.Event()
        self.window.moodle.backend_login.click()
        self.wait(lambda: self.browser.state.connected)
        self.assertTrue(self.backend.busy)  # Browser progresses while backend is blocked.
        self.connection.connect_moodle()  # Duplicate action cannot start another attempt.
        self.backend_gate.set()
        self.wait(lambda: self.connection.state.connected)
        self.assertEqual(self.source_calls, 1)
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(len(self.browser_posts), 2)
        submitted = self.browser_posts[0][1]
        self.assertTrue(submitted['username'] == [USER] and submitted['password'] == [PASSWORD])
        self.assertTrue(submitted['AuthState'] == ['synthetic-browser-state'])
        self.assertTrue(self.browser_posts[1][1]['SAMLResponse'] == ['synthetic-browser-assertion'])
        self.assertIsNone(self.browser._credentials)
        self.assertIsNone(self.connection._worker)
        serialized = json.dumps([asdict(s) for s in self.states + self.browser_states])
        self.assertFalse(any(secret in serialized for secret in (USER, PASSWORD, 'AuthState', 'SAMLResponse', 'RelayState', 'sesskey')))
        self.assertEqual(self.window.moodle_backend_status.text(), 'Moodle: connected')

    def test_backend_failure_does_not_log_out_successful_browser(self):
        self.backend_failure = True
        with self.assertNoLogs(level=logging.DEBUG):
            self.connect()
        self.assertTrue(self.browser.state.connected)
        self.assertEqual(self.backend.state.phase, 'authentication_failed')
        self.assertFalse(self.connection.state.connected)
        self.assertTrue(self.js("!!document.querySelector('a[href*=logout]')"))
        self.assertFalse(PASSWORD in self.window.moodle.backend_status.text())

    def test_current_seka_query_state_and_extensionless_path(self):
        self.query_state = self.image_submit = True
        self.connect()
        self.assertTrue(self.connection.state.connected)
        self.assertEqual(self.browser_posts[0][0], scripts.IDP_PATH.removesuffix('.php'))
        self.assertEqual(self.browser_queries[0], {'AuthState': ['synthetic-browser-state']})
        self.assertNotIn('AuthState', self.browser_posts[0][1])
        self.assertEqual(self.browser_posts[0][1]['password'], [PASSWORD])

    def test_query_form_without_state_never_submits(self):
        self.query_state = True
        self.mode = 'missing_state'
        self.connect()
        self.assertEqual(self.browser.state.phase, 'manual_required')
        self.assertFalse(self.browser_posts)

    def test_query_form_with_duplicate_state_never_submits(self):
        self.query_state = True
        self.mode = 'duplicate_state'
        self.connect()
        self.assertEqual(self.browser.state.phase, 'manual_required')
        self.assertFalse(self.browser_posts)

    def test_seka_image_login_button_completes_browser_authentication(self):
        self.image_submit = True
        self.connect()
        self.assertTrue(self.connection.state.connected)
        self.assertNotIn('manual_required', [state.phase for state in self.browser_states])
        self.assertEqual(len(self.browser_posts), 2)
        submitted = self.browser_posts[0][1]
        self.assertTrue(submitted['username'] == [USER] and submitted['password'] == [PASSWORD])
        self.assertTrue(submitted['AuthState'] == ['synthetic-browser-state'])
        self.assertIsNone(self.browser._credentials)

    def test_image_form_challenge_preserves_neptun_totp_surface_and_manual_completion(self):
        self.image_submit = True
        self.mode = 'mfa'
        api, browser = FakeApi(), FakeBrowser()
        neptun = LoginCoordinator(api, browser)
        self.window.attach_login(neptun)
        self.window.surface_buttons['Neptun'].click()
        try:
            start_authentication(neptun, self.connection)
            api.prepared_ok()
            browser.prepared_ok()
            self.wait(lambda: not self.connection.busy)
            self.assertEqual(self.browser.state.phase, 'manual_required')
            self.assertTrue(self.backend.authenticated)
            self.assertFalse(self.browser_posts)
            self.assertIsNone(self.browser._credentials)
            self.assertIs(self.window.pages.currentWidget(), self.window.neptun)
            self.assertTrue(neptun.ready)
            self.assertTrue(self.window.login_overlay.code.isVisible())
            self.assertIn('manual action required', self.window.moodle_backend_status.text())
            # The user can still open Moodle and finish its legitimate challenge.
            self.window.surface_buttons['Moodle'].click()
            self.assertTrue(self.js("document.querySelector('input[name=password]').value === ''"))
            self.load(self.moodle + '/moodle/manual-complete')
            self.wait(lambda: self.browser.state.connected)
            self.assertTrue(neptun.ready)
            self.assertFalse(self.window.surface_buttons['Copilot'].isEnabled())
        finally:
            neptun.close()

    def test_pending_idp_response_is_not_mistaken_for_a_second_login_form(self):
        self.idp_delay = 1.5
        self.backend_failure = True
        self.connect()
        self.assertTrue(self.browser.state.connected, self.browser.state.phase)
        self.assertNotIn('manual_required', [state.phase for state in self.browser_states])
        self.assertEqual(len(self.browser_posts), 2)

    def test_startup_runs_all_four_flows_without_moodle_button_or_neptun_totp(self):
        api, browser = FakeApi(), FakeBrowser()
        neptun = LoginCoordinator(api, browser)
        neptun.login_finished.connect(self.window.set_login_complete)
        self.window.surface_buttons['Neptun'].click()
        self.backend_gate = threading.Event()
        try:
            start_authentication(neptun, self.connection)
            self.assertEqual((api.preparations, browser.preparations), (1, 1))
            self.wait(lambda: self.browser.state.connected)
            self.assertTrue(self.backend.busy)
            self.assertIs(self.window.pages.currentWidget(), self.window.neptun)
            self.assertFalse(self.window.surface_buttons['Copilot'].isEnabled())
            api.prepared_ok()
            self.assertFalse(neptun.ready)
            browser.prepared_ok()
            self.assertTrue(neptun.ready)
            neptun.login('123456')
            self.assertEqual(api.codes, ['123456'])
            self.assertEqual(browser.codes, ['123456'])
            api.finish(True)
            browser.finished.emit(True, '')
            self.assertTrue(self.window.surface_buttons['Copilot'].isEnabled())
            # A Moodle failure after Neptun success cannot undo the gate/login.
            self.backend_failure = True
            self.backend_gate.set()
            self.wait(lambda: not self.connection.busy)
            self.assertEqual(self.backend.state.phase, 'authentication_failed')
            self.assertEqual(neptun.phase, 'connected')
            self.assertTrue(self.window.surface_buttons['Copilot'].isEnabled())
            self.assertTrue(self.browser.state.connected)
        finally:
            self.backend_gate.set()
            neptun.close()

    def test_browser_failure_does_not_reset_successful_backend(self):
        with patch.object(self.page, 'runJavaScript', side_effect=RuntimeError(PASSWORD)):
            self.connect()
        self.assertEqual(self.browser.state.phase, 'failed')
        self.assertTrue(self.backend.authenticated)
        self.sessions[0].close.assert_not_called()
        self.assertFalse(self.connection.state.connected)

    def test_already_authenticated_browser_is_verified_without_post_or_reload(self):
        self.load(self.moodle + '/moodle/manual-complete')
        posts = len(self.browser_posts)
        with patch.object(self.page, 'load') as load:
            self.connect()
            load.assert_not_called()
        self.assertTrue(self.connection.state.connected)
        self.assertEqual(len(self.browser_posts), posts)

    def assert_manual(self, mode):
        self.mode = mode
        self.connect()
        self.assertEqual(self.browser.state.phase, 'manual_required')
        self.assertTrue(self.backend.authenticated)
        self.assertFalse(self.browser_posts)
        self.assertIsNone(self.browser._credentials)
        self.assertTrue(self.js("Array.from(document.querySelectorAll('input:not([type=hidden])')).every(e => !e.value)"))
        self.assertIs(self.window.pages.currentWidget(), self.window.moodle)
        self.sessions[0].close.assert_not_called()

    def test_unrecognized_origin_never_receives_credentials(self):
        self.assert_manual('external')

    def test_expected_origin_unexpected_path_is_manual(self):
        self.assert_manual('unexpected_path')

    def test_unexpected_form_fails_closed(self):
        self.assert_manual('unknown_form')

    def test_untrusted_form_action_fails_closed(self):
        self.assert_manual('unsafe_action')

    def test_captcha_has_no_bypass_and_manual_completion_is_verified(self):
        self.assert_manual('captcha')
        self.load(self.moodle + '/moodle/manual-complete')
        self.wait(lambda: self.browser.state.connected)
        self.assertTrue(self.connection.state.connected)
        self.assertFalse(self.browser_posts)

    def test_mfa_is_manual_no_submission(self):
        self.assert_manual('mfa')

    def test_form_is_revalidated_immediately_before_fill(self):
        original = scripts.submit_script
        def changed(permit, credentials):
            return "document.querySelector('form').action = 'https://untrusted.invalid/';" + original(permit, credentials)
        with patch.object(scripts, 'submit_script', side_effect=changed):
            self.connect()
        self.assertEqual(self.browser.state.phase, 'manual_required')
        self.assertFalse(self.browser_posts)
        self.assertTrue(self.js("document.querySelector('input[name=password]').value === ''"))

    def test_retry_keeps_exact_browser_page_profile_and_successful_backend(self):
        self.assert_manual('mfa')
        browser, page, profile = self.window.moodle.browser, self.page, self.window.moodle._profile
        session = self.backend._client.session
        self.mode = 'normal'
        self.connect()
        self.assertTrue(self.connection.state.connected)
        self.assertIs(self.window.moodle.browser, browser)
        self.assertIs(browser.page(), page)
        self.assertIs(page.profile(), profile)
        self.assertIs(self.backend._client.session, session)
        self.assertEqual(len(self.sessions), 1)

    def test_stale_javascript_callbacks_after_cancel_and_retry_are_ignored(self):
        callbacks = []
        def capture(script, *args):
            if args and callable(args[-1]):
                callbacks.append(args[-1])
        with patch.object(self.page, 'runJavaScript', side_effect=capture):
            self.browser.start(PAIR)
            old = callbacks[-1]
            self.browser.cancel()
            old('authenticated')
            self.assertEqual(self.browser.state.phase, 'disconnected')
            self.browser.start(PAIR)
            current = callbacks[-1]
            old('form')
            old('authenticated')
            self.assertEqual(self.browser.state.phase, 'checking')
            current('authenticated')
            self.assertTrue(self.browser.state.connected)
        self.assertFalse(self.browser_posts)

    def test_stale_load_events_after_cancel_cannot_reconnect(self):
        self.browser.start(PAIR)
        self.browser.cancel()
        self.page.loadFinished.emit(True)
        self.page.urlChanged.emit(QUrl(self.moodle + '/moodle/my/'))
        self.app.processEvents()
        self.assertEqual(self.browser.state.phase, 'disconnected')
        self.assertIsNone(self.browser._credentials)

    def test_browser_backend_cookies_and_neptun_profile_stay_isolated(self):
        self.connect()
        self.assertTrue(self.connection.state.connected)
        self.assertEqual(set(self.sessions[0].cookies.keys()), {'backend_only'})
        self.assertTrue(all('backend_only' not in cookie for _, _, cookie in self.browser_posts))
        self.assertTrue(self.js("document.cookie.indexOf('backend_only') === -1"))
        self.assertIsNot(self.window.neptun._profile, self.window.moodle._profile)
        self.assertFalse(self.window.surface_buttons['Copilot'].isEnabled())
        self.window.set_login_complete(True)
        self.backend.reset()
        self.assertTrue(self.window.surface_buttons['Copilot'].isEnabled())
        self.assertTrue(self.browser.state.connected)

    def test_cancel_source_discards_credentials_without_starting_either_flow(self):
        self.source_gate = threading.Event()
        self.connection.connect_moodle()
        self.wait(self.source_entered.is_set)
        self.connection.cancel()
        self.source_gate.set()
        self.wait(lambda: not self.connection.busy)
        self.assertFalse(self.sessions)
        self.assertFalse(self.browser_posts)
        self.assertIsNone(self.connection._worker)
        self.assertIsNone(self.browser._credentials)

    def test_missing_credentials_still_verifies_existing_browser(self):
        self.source_failure = True
        self.load(self.moodle + '/moodle/manual-complete')
        self.connect()
        self.assertTrue(self.browser.state.connected)
        self.assertEqual(self.backend.state.phase, 'authentication_failed')
        self.assertFalse(self.sessions)

    def test_browser_timeout_drops_credentials_and_requests_manual_action(self):
        callbacks = []
        with patch.object(self.page, 'runJavaScript', side_effect=lambda script, *args: callbacks.append(args)):
            self.browser.start(PAIR)
            self.browser._deadline = 0
            self.browser._poll()
        self.assertEqual(self.browser.state.phase, 'manual_required')
        self.assertIsNone(self.browser._credentials)

    def test_browser_does_not_submit_credentials_changed_by_input_normalization(self):
        self.browser.start((USER, PASSWORD + '\n'))
        self.wait(lambda: not self.browser.state.busy)
        self.assertEqual(self.browser.state.phase, 'manual_required')
        self.assertFalse(self.browser_posts)
        self.assertTrue(self.js("document.querySelector('input[name=password]').value === ''"))

    def test_window_shutdown_during_both_flows_disposes_worker_and_callbacks(self):
        self.mode = 'mfa'
        self.backend_gate = threading.Event()
        self.window._keepalive = Mock()
        self.window.moodle.backend_login.click()
        self.wait(self.backend_entered.is_set)
        self.window.close()
        self.assertTrue(self.window._waiting_for_moodle_close)
        self.window._keepalive.close.assert_called_once()
        self.assertEqual(self.browser.state.phase, 'closed')
        QTimer.singleShot(0, self.backend_gate.set)
        self.wait(lambda: not self.window.isVisible())
        self.assertFalse(self.connection.busy)
        self.assertIsNone(self.browser._credentials)
        self.sessions[0].close.assert_called_once()
        self.window.neptun.browser = None  # Its page was already deleted during close.

    def test_window_shutdown_when_only_browser_is_busy_does_not_reenter_close(self):
        self.backend.login(PAIR)
        self.wait(lambda: not self.backend.busy)
        with patch.object(self.page, 'runJavaScript'):
            self.browser.start(PAIR)
            self.window.close()
        self.wait(lambda: not self.window.isVisible())
        self.assertFalse(self.connection.busy)
        self.window.neptun.browser = None

    def test_application_shutdown_waits_for_credential_worker_without_blocking_qt(self):
        self.source_gate = threading.Event()
        self.connection.connect_moodle()
        self.wait(self.source_entered.is_set)
        QTimer.singleShot(0, self.source_gate.set)
        self.connection.finish_shutdown()
        self.assertFalse(self.connection.busy)
        self.assertIsNone(self.connection._worker)
        self.assertIsNone(self.browser._credentials)
        self.assertFalse(self.sessions)


if __name__ == '__main__':
    unittest.main()
