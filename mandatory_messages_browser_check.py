"""Offline WebEngine/API integration with synthetic token and loopback server only."""
import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')

from PySide6.QtCore import QObject, QUrl, Signal, QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QWidget, QVBoxLayout, QMessageBox
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from companion import mandatory_messages_browser as bridge
from companion import mandatory_messages_ui as ui_module


class BrowserChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == '/hallgato/api/Messages/Mandatories':
                    cls.auth.append(self.headers.get('Authorization') == 'Bearer synthetic-fixture-token')
                    self.send_response(cls.status)
                    self.send_header('Content-Type', 'application/json')
                    self.end_headers()
                    self.wfile.write(json.dumps({'data': list(cls.rows)}).encode())
                else:
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/html')
                    self.end_headers()
                    # No blocker wording, matching labels, or acknowledgement markup.
                    self.wfile.write(b'<html><body><p>Fixture</p></body></html>')

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                cls.posts.append((self.path, payload))
                cls.auth.append(self.headers.get('Authorization') == 'Bearer synthetic-fixture-token')
                if cls.partial and self.path.endswith('/m2/Posts/Processed'):
                    self.send_response(500)
                else:
                    cls.rows = [r for r in cls.rows if r['postId'] not in payload['postIds']]
                    self.send_response(204)
                self.end_headers()
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        cls.origin = f'http://127.0.0.1:{cls.server.server_port}'
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def wait(self, predicate):
        deadline = time.monotonic() + 8
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), 'Browser fixture timed out')

    def js(self, script):
        result = []
        self.view.browser.page().runJavaScript(script, result.append)
        self.wait(lambda: bool(result))
        return result[0]

    def setUp(self):
        type(self).rows = []
        type(self).posts = []
        type(self).auth = []
        type(self).partial = False
        type(self).status = 200
        self.view = QWidget()
        layout = QVBoxLayout(self.view)
        self.view.browser = QWebEngineView(self.view)
        self.profile = QWebEngineProfile()
        page = QWebEnginePage(self.profile, self.view.browser)
        page.destroyed.connect(self.profile.deleteLater)
        self.view.browser.setPage(page)
        layout.addWidget(self.view.browser)
        loaded = []
        self.view.browser.loadFinished.connect(loaded.append)
        self.view.browser.load(QUrl(self.origin + '/hallgato/fixture'))
        self.wait(lambda: bool(loaded))
        self.assertTrue(loaded[-1])
        guard = 'location.origin === ' + json.dumps(self.origin)
        self.guard_patch = patch.object(bridge, 'GUARD', guard)
        self.ready_patch = patch.object(ui_module, 'SESSION_READY',
            "(() => { if (!(" + guard + ")) return false; return !!sessionStorage.getItem('access_token'); })()")
        self.guard_patch.start()
        self.ready_patch.start()
        class Api(QObject):
            session_invalidated = Signal()
            login_finished = Signal(bool, str)
            authenticated = False
        self.ui = ui_module.MandatoryMessagesUI(self.view, Api())
        self.ui.timer.stop()

    def tearDown(self):
        self.ui.close()
        self.guard_patch.stop()
        self.ready_patch.stop()
        self.view.browser.stop()
        self.view.browser.page().deleteLater()
        self.view.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def load_items(self, count):
        type(self).rows = [dict(messageId=f'm{i}', postId=f'p{i}', subject='Fixture')
                           for i in range(1, count + 1)]
        self.js("sessionStorage.setItem('access_token', 'synthetic-fixture-token'); true")
        self.ui.observe()
        self.wait(lambda: self.ui.worker is None and self.ui.state in
                  (ui_module.MandatoryState.NORMAL, ui_module.MandatoryState.BLOCKED))

    def test_nonempty_without_dom_and_without_http_auth(self):
        self.load_items(2)
        self.assertFalse(self.ui.button.isHidden())
        self.assertEqual(len(self.ui.items), 2)
        self.assertTrue(all(self.auth))
        self.assertFalse(self.posts)

    def test_one(self):
        self.load_items(1)
        self.assertFalse(self.ui.button.isHidden())

    def test_empty(self):
        self.load_items(0)
        self.assertTrue(self.ui.button.isHidden())

    def test_session_arrives_after_initial_check(self):
        self.ui.observe()
        self.wait(lambda: not self.ui.pending)
        self.assertEqual(self.ui.state, ui_module.MandatoryState.UNKNOWN)
        self.assertFalse(self.auth)
        self.load_items(1)
        self.assertFalse(self.ui.button.isHidden())

    def confirm_skip(self):
        with patch.object(QMessageBox, 'exec', lambda dialog: 0), patch.object(
                QMessageBox, 'clickedButton', lambda dialog: next(
                    b for b in dialog.buttons() if b.text() == 'Skip all')), patch.object(
                QMessageBox, 'warning', lambda *args: None):
            self.ui.confirm()
            self.wait(lambda: self.ui.worker is None)

    def test_confirmed_processing_and_final_empty(self):
        self.load_items(2)
        reload_mock = Mock()
        with patch.object(self.view.browser, 'reload', reload_mock):
            self.confirm_skip()
        self.assertTrue(self.ui.button.isHidden())
        reload_mock.assert_called_once()
        self.assertEqual(self.posts, [('/hallgato/api/Messages/m1/Posts/Processed', {'postIds': ['p1']}),
                                     ('/hallgato/api/Messages/m2/Posts/Processed', {'postIds': ['p2']})])
        self.assertTrue(all(self.auth))

    def test_partial(self):
        type(self).partial = True
        self.load_items(2)
        self.confirm_skip()
        self.assertFalse(self.ui.button.isHidden())
        self.assertEqual(len(self.ui.items), 1)


if __name__ == '__main__':
    unittest.main()
