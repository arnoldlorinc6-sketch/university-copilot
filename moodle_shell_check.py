"""Synthetic shell checks: local HTTP only, no Moodle/Neptun authentication."""
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ.setdefault('QTWEBENGINE_CHROMIUM_FLAGS', '--disable-gpu')
from PySide6.QtCore import QCoreApplication, QEvent, QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineUrlRequestInterceptor
from companion.window import MainWindow
from companion.browser_view import QWebEngineView, LOGIN_URL
from companion.moodle_view import MoodleBrowser, MOODLE_URL


class LoopbackOnly(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        url = info.requestUrl()
        if url.scheme() in ('http', 'https') and url.host() != '127.0.0.1':
            info.block(True)


class MoodleShellCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *unused):
                pass

            def do_GET(self):
                outer.requests.append((self.path, self.headers.get('Cookie', '')))
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Set-Cookie', 'serverProfile=' + self.path.strip('/') + '; Path=/; HttpOnly')
                self.end_headers()
                self.wfile.write(b'<!doctype html><html><body><input id="note"><div style="height:4000px">Synthetic page</div></body></html>')

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'
        with patch.object(QWebEngineView, 'load') as load, \
             patch('requests.Session', side_effect=AssertionError('No Requests session in shell')), \
             patch('dotenv.load_dotenv', side_effect=AssertionError('No credential loading in shell')):
            self.window = MainWindow()
            self.assertEqual([c.args[0].toString() for c in load.call_args_list], [LOGIN_URL, MOODLE_URL])
        self.window.show()
        self.interceptors = []
        for surface in (self.window.neptun, self.window.moodle):
            interceptor = LoopbackOnly(surface._profile)
            surface._profile.setUrlRequestInterceptor(interceptor)
            self.interceptors.append(interceptor)
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        for _ in range(3):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        self.server.shutdown()
        self.server.server_close()

    def wait(self, predicate):
        end = time.monotonic() + 8
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), 'Synthetic browser check timed out')

    def js(self, page, script):
        result = []
        page.runJavaScript(script, result.append)
        self.wait(lambda: bool(result))
        return result[0]

    def load_fixture(self, surface, name):
        results = []
        surface.browser.loadFinished.connect(results.append)
        surface.browser.load(QUrl(self.origin + '/' + name))
        self.wait(lambda: bool(results))
        surface.browser.loadFinished.disconnect(results.append)
        self.assertTrue(results[-1])

    def test_startup_gate_and_all_six_navigation_directions(self):
        w = self.window
        self.assertEqual(w.pages.count(), 3)
        self.assertIs(w.pages.currentWidget(), w.neptun)
        self.assertFalse(w.surface_buttons['Copilot'].isEnabled())
        w.surface_buttons['Moodle'].click()
        self.assertIs(w.pages.currentWidget(), w.moodle)
        w.surface_buttons['Copilot'].click()
        self.assertIs(w.pages.currentWidget(), w.moodle)
        w.set_login_complete(True)
        surfaces = {'Neptun': w.neptun, 'Moodle': w.moodle, 'Copilot': w.workspace}
        with patch.object(QWebEngineView, 'load') as load, \
             patch.object(QWebEngineView, 'reload') as reload, \
             patch.object(QWebEngineView, 'setPage') as set_page, \
             patch.object(w.neptun, 'fresh_page') as reset:
            for source in surfaces:
                for destination, widget in surfaces.items():
                    if source != destination:
                        w.surface_buttons[source].click()
                        w.surface_buttons[destination].click()
                        self.assertIs(w.pages.currentWidget(), widget)
                        self.assertTrue(w.surface_buttons[destination].isChecked())
            w.surface_buttons['Neptun'].click()
            w.surface_buttons['Copilot'].click()
            self.assertIs(w.pages.currentWidget(), w.workspace)
            w.return_button.click()
            self.assertIs(w.pages.currentWidget(), w.neptun)
            for operation in (load, reload, set_page, reset):
                operation.assert_not_called()
        w.set_login_complete(False)
        self.assertFalse(hasattr(w.neptun, 'copilot'))
        self.assertFalse(w.surface_buttons['Copilot'].isEnabled())
        self.assertTrue(w.surface_buttons['Moodle'].isEnabled())
        for module in ('moodle_acquisition.auth', 'moodle_acquisition.client', 'neptun_session'):
            self.assertNotIn(module, sys.modules)

    def test_browser_instances_dom_history_and_workspace_survive_switching(self):
        w = self.window
        w.set_login_complete(True)
        snapshots = []
        loads = []
        for name, surface in (('Neptun', w.neptun), ('Moodle', w.moodle)):
            w.surface_buttons[name].click()
            self.load_fixture(surface, name.lower())
            page, profile = surface.browser.page(), surface._profile
            page.loadStarted.connect(lambda: loads.append(True))
            self.assertTrue(self.js(page, "(() => { window.sentinel = 71; document.querySelector('#note').value = 'draft'; history.pushState({}, '', '#retained'); window.scrollTo(0, 1000); return true; })()"))
            snapshots.append((surface, surface.browser, page, profile, page.url(), page.history().count()))
        tabs = [w.tabs.widget(i) for i in range(3)]
        w.tabs.setCurrentIndex(1)
        tabs[1].instruction.setText('Unsent planning draft')
        for _ in range(3):
            for name in ('Copilot', 'Neptun', 'Moodle'):
                w.surface_buttons[name].click()
                self.app.processEvents()
        for surface, view, page, profile, url, count in snapshots:
            self.assertIs(surface.browser, view)
            self.assertIs(view.page(), page)
            self.assertIs(page.profile(), profile)
            self.assertEqual(page.url(), url)
            self.assertEqual(page.history().count(), count)
            self.assertTrue(self.js(page, "window.sentinel === 71 && document.querySelector('#note').value === 'draft' && window.scrollY === 1000"))
        self.assertFalse(loads)
        self.assertEqual([w.tabs.widget(i) for i in range(3)], tabs)
        self.assertEqual(w.tabs.currentIndex(), 1)
        self.assertEqual(tabs[1].instruction.text(), 'Unsent planning draft')

    def test_same_origin_cookie_and_storage_isolation_and_neptun_reset(self):
        w = self.window
        n, m = w.neptun, w.moodle
        self.assertIsNot(n._profile, m._profile)
        for profile in (n._profile, m._profile):
            self.assertTrue(profile.isOffTheRecord())
            self.assertIsNot(profile, QWebEngineProfile.defaultProfile())
        self.load_fixture(n, 'neptun')
        self.assertTrue(self.js(n.browser.page(), "(() => { localStorage.setItem('marker','neptun'); sessionStorage.setItem('marker','neptun'); document.cookie='marker=neptun; Path=/'; return true; })()"))
        self.load_fixture(m, 'moodle')
        self.assertEqual(next(cookie for path, cookie in self.requests if path == '/moodle'), '')
        self.assertTrue(self.js(m.browser.page(), "localStorage.getItem('marker') === null && sessionStorage.getItem('marker') === null && document.cookie === ''"))
        self.assertTrue(self.js(m.browser.page(), "(() => { localStorage.setItem('marker','moodle'); sessionStorage.setItem('marker','moodle'); document.cookie='marker=moodle; Path=/'; return true; })()"))
        for surface, expected in ((n, 'neptun'), (m, 'moodle')):
            self.assertTrue(self.js(surface.browser.page(), f"localStorage.getItem('marker') === '{expected}' && sessionStorage.getItem('marker') === '{expected}' && document.cookie === 'marker={expected}'"))
        page, profile = m.browser.page(), m._profile
        n.fresh_page()  # Existing explicit Neptun login-reset operation stays local.
        self.assertIs(m.browser.page(), page)
        self.assertIs(m._profile, profile)
        self.assertTrue(self.js(page, "localStorage.getItem('marker') === 'moodle' && sessionStorage.getItem('marker') === 'moodle' && document.cookie === 'marker=moodle'"))

    def test_shutdown_destroys_both_pages_before_their_profiles(self):
        events = []
        for name, surface in (('neptun', self.window.neptun), ('moodle', self.window.moodle)):
            surface.browser.page().destroyed.connect(lambda unused=None, name=name: events.append(name + '_page'))
            surface._profile.destroyed.connect(lambda unused=None, name=name: events.append(name + '_profile'))
        self.window.close()
        for _ in range(3):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
        for name in ('neptun', 'moodle'):
            self.assertLess(events.index(name + '_page'), events.index(name + '_profile'))
        # Avoid calling the existing Neptun shutdown twice after deferred deletion.
        self.window.neptun.browser = None

    def test_moodle_failure_and_missing_webengine_leave_shell_navigable(self):
        w = self.window
        page, profile = w.moodle.browser.page(), w.moodle._profile
        w.moodle._loaded(False)
        w.surface_buttons['Moodle'].click()
        self.assertFalse(w.moodle.retry.isHidden())
        with patch.object(QWebEngineView, 'load') as load:
            w.moodle.retry.click()
            self.assertEqual(load.call_args.args[0].toString(), MOODLE_URL)
        self.assertIs(w.moodle.browser.page(), page)
        self.assertIs(w.moodle._profile, profile)
        w.surface_buttons['Neptun'].click()
        self.assertIs(w.pages.currentWidget(), w.neptun)
        with patch('companion.moodle_view.QWebEngineView', None):
            fallback = MoodleBrowser()
            self.assertIsNone(fallback.browser)
            self.assertIn('WebEngine is unavailable', fallback.status.text())
            fallback.shutdown()
            fallback.close()

    def test_supplied_package_provenance_and_scoped_host_patches(self):
        root = Path(__file__).resolve().parent / 'moodle_acquisition'
        manifest = json.loads((root / 'UPSTREAM_SHA256.json').read_text())
        patches = json.loads((root / 'HOST_PATCH_SHA256.json').read_text())
        additions = json.loads((root / 'HOST_ADDITIONS_SHA256.json').read_text())
        self.assertEqual(set(patches), {'auth.py', 'client.py', 'download.py', 'kaltura.py'})
        self.assertEqual(set(additions), {'assignments.py', 'assignment_transport.py'})
        self.assertFalse(set(manifest) & set(additions))
        self.assertEqual(set(manifest) | set(additions), {p.name for p in root.glob('*.py')})
        for name, expected in manifest.items():
            self.assertEqual(hashlib.sha256((root / name).read_bytes()).hexdigest(), patches.get(name, expected))
        for name, expected in additions.items():
            self.assertEqual(hashlib.sha256((root / name).read_bytes()).hexdigest(), expected)


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('No external network')):
        unittest.main()
