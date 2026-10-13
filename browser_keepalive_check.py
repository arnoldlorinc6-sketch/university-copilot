"""Real WebEngine against loopback only; tokens/cookies are synthetic fixtures."""
import os
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
from PySide6.QtCore import QUrl, QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from companion.browser_view import NeptunBrowser, QWebEngineView
from companion import browser_keepalive as module


class BrowserKeepaliveCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.requests = []
        self.probes = []
        self.reject = False
        self.probe_status = 200
        self.slow = False
        self.release = threading.Event()
        outer = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == '/hallgato/api/Calendar/GetNewAllAppointmentInvitations':
                    outer.probes.append((self.path, self.headers.get('Authorization'), self.headers.get('Cookie')))
                    self.send_response(outer.probe_status)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(b'{"privateResponse": "must never leave page"}')
                    return
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Set-Cookie', 'browserSession=synthetic; Path=/; HttpOnly')
                self.end_headers()
                self.wfile.write(b"<html><body><neptun-header style='display:block'><neptun-user-menu-button style='display:block'>Account</neptun-user-menu-button></neptun-header><script>sessionStorage.setItem('access_token','browser-old'); sessionStorage.setItem('access_token_expiration_date','existing-format');</script></body></html>")

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
                outer.requests.append((self.path, self.headers.get('Authorization'), self.headers.get('Cookie'), body))
                if outer.slow:
                    outer.release.wait(5)
                self.send_response(401 if outer.reject else 200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Set-Cookie', 'browserSession=renewed; Path=/; HttpOnly')
                self.end_headers()
                try:
                    self.wfile.write(json.dumps({'accessToken': 'browser-new-' + str(len(outer.requests)), 'sessionTimeoutInMinutes': 30}).encode())
                except (BrokenPipeError, ConnectionResetError):
                    pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        self.route = self.origin + '/hallgato/dashboard'
        self.patches = [
            patch.object(module, 'GUARD', module.GUARD.replace('https://neptunweb.semmelweis.hu', self.origin)),
            patch.object(module, 'AUTH_PROBE', module.AUTH_PROBE.replace('https://neptunweb.semmelweis.hu', self.origin)),
            patch.object(module.BrowserKeepalive, '_trusted', staticmethod(lambda page: page is not None and page.url().toString().startswith(self.origin + '/hallgato/')))]
        for p in self.patches:
            p.start()
        with patch.object(QWebEngineView, 'load'):
            self.view = NeptunBrowser()
        self.view.show()
        self.page = self.view.browser.page()
        self.bridge = module.BrowserKeepalive(lambda: self.page)
        self.results = []
        self.bridge.finished.connect(self.results.append)
        self.view.browser.load(QUrl(self.route))
        self.wait(lambda: self.bridge.available)

    def tearDown(self):
        self.release.set()
        self.bridge.close()
        self.view.shutdown()
        self.view.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for p in reversed(self.patches):
            p.stop()
        self.server.shutdown()
        self.server.server_close()

    def wait(self, predicate):
        until = time.monotonic() + 7
        while not predicate() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), 'Fixture check timed out')

    def boolean(self, script):
        values = []
        self.page.runJavaScript(script, values.append)
        self.wait(lambda: bool(values))
        return values[0]

    def test_two_cycles_replace_page_token_and_cookie_without_navigation(self):
        self.bridge.start()
        self.wait(lambda: len(self.results) == 1)
        self.assertEqual(self.results, [True])
        self.bridge.start()
        self.wait(lambda: len(self.results) == 2)
        self.assertEqual(self.results, [True, True])
        self.assertEqual(self.requests[0], ('/hallgato/api/Account/GetNewTokens', 'Bearer browser-old', 'browserSession=synthetic', b'{}'))
        self.assertEqual(self.requests[1][1], 'Bearer browser-new-1')
        self.assertEqual(self.requests[1][2], 'browserSession=renewed')
        self.assertTrue(self.boolean("sessionStorage.getItem('access_token') === 'browser-new-2'"))
        self.assertTrue(self.boolean("sessionStorage.getItem('access_token_expiration_date') === 'existing-format'"))
        self.assertEqual(self.page.url().toString(), self.route)
        self.assertEqual(len(self.probes), 2)
        self.assertEqual(self.probes[0][1:], ('Bearer browser-new-1', 'browserSession=renewed'))
        self.assertEqual(self.probes[1][1:], ('Bearer browser-new-2', 'browserSession=renewed'))
        self.assertEqual(self.bridge.last_diagnostic, dict(refresh_http_status=200,
            new_token_received=True, session_timeout_minutes=30, calendar_activity_http_status=200,
            browser_token_storage_updated=True, ok=True, error_category=None))

    def test_failure_reports_only_false(self):
        self.reject = True
        self.bridge.start()
        self.wait(lambda: bool(self.results))
        self.assertEqual(self.results, [False])
        self.assertEqual(self.bridge.last_diagnostic['error_category'], 'http_401')
        self.assertEqual(self.bridge.last_diagnostic['refresh_http_status'], 401)
        self.assertFalse(self.probes)
        self.assertTrue(self.boolean("sessionStorage.getItem('access_token') === 'browser-old'"))
        self.assertEqual(self.page.url().toString(), self.route)

    def test_cancel_aborts_and_does_not_commit_late_token(self):
        self.slow = True
        self.bridge.start()
        self.wait(lambda: bool(self.requests))
        self.bridge.cancel()
        self.release.set()
        until = time.monotonic() + .4
        while time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.005)
        self.assertFalse(self.results)
        self.assertTrue(self.boolean("sessionStorage.getItem('access_token') === 'browser-old'"))

    def test_logout_and_untrusted_page_cannot_refresh(self):
        self.assertTrue(self.boolean("(() => { sessionStorage.removeItem('access_token'); return true; })()"))
        self.wait(lambda: not self.bridge.available)
        self.bridge.start()
        self.assertEqual(self.results, [False])
        self.assertFalse(self.requests)
        self.view.browser.setUrl(QUrl('about:blank'))
        self.wait(lambda: self.page.url().toString() == 'about:blank')
        self.bridge.start()
        self.assertFalse(self.requests)

    def test_refresh_success_then_probe_unauthorized_fails_safely(self):
        self.probe_status = 401
        self.bridge.start()
        self.wait(lambda: bool(self.results))
        self.assertEqual(self.results, [False])
        self.assertEqual(self.bridge.last_diagnostic, dict(refresh_http_status=200,
            new_token_received=True, session_timeout_minutes=30, calendar_activity_http_status=401,
            browser_token_storage_updated=True, ok=False, error_category='http_401'))
        self.assertEqual(self.probes[0][1:], ('Bearer browser-new-1', 'browserSession=renewed'))
        self.assertEqual(self.page.url().toString(), self.route)

    def test_browser_failure_categories_and_no_calendar_after_bad_refresh(self):
        cases = [
            ("Promise.reject(new TypeError('private network detail'))", 'network_error'),
            ("Promise.resolve(new Response('private invalid json', {status:200}))", 'invalid_response'),
            ("Promise.resolve(new Response('null', {status:200}))", 'invalid_response'),
            ("Promise.resolve(new Response('{}', {status:200}))", 'missing_token'),
            ("Promise.resolve(new Response('{}', {status:403}))", 'http_403'),
            ("Promise.resolve(new Response('{}', {status:503}))", 'http_5xx'),
        ]
        for response, expected in cases:
            with self.subTest(expected=expected):
                self.boolean("(() => { window.fetch = () => " + response + "; return true; })()")
                before = len(self.results)
                self.bridge.start()
                self.wait(lambda: len(self.results) > before)
                self.assertFalse(self.results[-1])
                self.assertEqual(self.bridge.last_diagnostic['error_category'], expected)
                self.assertNotIn('private', json.dumps(self.bridge.last_diagnostic))
                self.assertFalse(self.probes)

    def test_calendar_failures_are_separate_from_refresh(self):
        self.boolean("window.originalFetch = window.fetch; true")
        for response, expected in [
            ("Promise.resolve(new Response('{}', {status:403}))", 'http_403'),
            ("Promise.resolve(new Response('{}', {status:503}))", 'http_5xx'),
            ("Promise.resolve(new Response('private bad json', {status:200}))", 'invalid_response'),
            ("Promise.reject(new TypeError('private'))", 'network_error'),
        ]:
            with self.subTest(expected=expected):
                self.boolean("(() => { window.fetch = (url, options) => url.includes('/Calendar/') ? " +
                             response + ": window.originalFetch(url, options); return true; })()")
                before = len(self.results)
                self.bridge.start()
                self.wait(lambda: len(self.results) > before)
                result = self.bridge.last_diagnostic
                self.assertFalse(self.results[-1])
                self.assertEqual(result['refresh_http_status'], 200)
                self.assertTrue(result['browser_token_storage_updated'])
                self.assertEqual(result['error_category'], expected)
                self.assertNotIn('private', json.dumps(result))

    def test_storage_failure_and_deadline(self):
        self.boolean("(() => { Storage.prototype.setItem = () => { throw new Error('private'); }; return true; })()")
        self.bridge.start()
        self.wait(lambda: bool(self.results))
        self.assertEqual(self.bridge.last_diagnostic['error_category'], 'storage_update_failed')
        self.assertFalse(self.probes)
        self.slow = True
        self.bridge.start()
        self.wait(lambda: len(self.requests) == 2)
        self.bridge._deadline = 0
        self.bridge._tick()
        self.assertEqual(self.bridge.last_diagnostic['error_category'], 'timeout')
        self.assertFalse(self.bridge.busy)

    def test_only_allowlisted_metadata_crosses_qt(self):
        self.boolean("window.__copilotRefreshJob = {id: 99, result: 'failed', measurement: {accessToken: 'private', refresh_http_status: 'private', error_category: 'private'}}; true")
        result = self.boolean(module.result_script(99))
        self.assertNotIn('private', result)
        self.assertNotIn('accessToken', result)


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('No external network')):
        unittest.main()
