"""Offline browser-login tests with synthetic DOM and credentials, no live requests."""
import os
import sys
import time
import unittest
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

from PySide6.QtCore import QUrl, QEvent, QCoreApplication, QObject, Signal
from PySide6.QtWidgets import QApplication
from companion.browser_view import NeptunBrowser, LOGIN_URL, QWebEngineView
from companion.browser_login import BrowserLoginService
from companion.login_coordinator import LoginCoordinator
from companion import browser_scripts


FIXTURE = """<!DOCTYPE html><html><body>
<app-login style="display:block"><input id="userName"><input type="password" id="password-form-password">
<button id="login-button" type="button">Login</button></app-login>
<script>
window.counts = [0, 0];
if (MODE === 'missing') document.querySelector('#password-form-password').remove();
document.querySelector('button').onclick = () => {
  window.counts[0]++;
  if (MODE === 'captcha') {
    document.body.insertAdjacentHTML('beforeend', '<neptun-captcha-dialog-content style="display:block">Manual challenge</neptun-captcha-dialog-content>');
    return;
  }
  document.body.insertAdjacentHTML('beforeend', '<neptun-two-factor-dialog-content style="display:contents"><input id="two-factor-qr-code-input-form-input"><button id="login-button" type="button" disabled>Login</button></neptun-two-factor-dialog-content>');
  document.querySelector('neptun-two-factor-dialog-content input').oninput = e => {
    document.querySelector('neptun-two-factor-dialog-content button').disabled = e.target.value.length !== 6;
  };
  document.querySelector('neptun-two-factor-dialog-content button').onclick = () => {
    window.counts[1]++;
    if (MODE === 'transition' || MODE === 'late') {
      document.querySelector('neptun-two-factor-dialog-content').remove();
      if (MODE === 'late') document.body.insertAdjacentHTML('beforeend', '<mat-error style="display:block">Test error</mat-error>');
      setTimeout(() => { document.body.innerHTML = '<header><button>Kijelentkezés</button></header>'; }, 900);
      return;
    }
    if (MODE === 'expired') {
      document.body.insertAdjacentHTML('beforeend', '<mat-error style="display:block">Test error</mat-error>');
      return;
    }
    if (MODE !== 'same_route') history.pushState({}, '', '/hallgato/dashboard');
    document.body.innerHTML = MODE === 'changed' ? '<p>Unknown page</p>' :
      '<neptun-header style="display:block"><neptun-user-menu-button style="display:block">Account</neptun-user-menu-button></neptun-header>';
  };
};
</script></body></html>"""


class BrowserLoginCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        class FixtureHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = FIXTURE.replace("MODE", repr(cls.mode)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler)
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def wait(self, predicate):
        deadline = time.monotonic() + 6
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(predicate(), "Browser check timed out")

    def evaluate(self, page, script):
        values = []
        page.runJavaScript(script, values.append)
        self.wait(lambda: bool(values))
        return values[0]

    def run_flow(self, mode, input_enabled=True, coordinated=None):
        with patch.object(QWebEngineView, "load"):
            view = NeptunBrowser()
        view.show()
        view.browser.setEnabled(input_enabled)
        service = BrowserLoginService(view.browser.page(), reset_page=view.fresh_page)
        coordinator = None
        if coordinated is not None:
            from synced_login_check import FakeApi
            from companion.login import LoginOverlay
            api = FakeApi()
            coordinator = LoginCoordinator(api, service)
            popup = LoginOverlay(coordinator, view)
            view.attach_login_overlay(popup)
        outcomes = []
        service.finished.connect(lambda ok, message: outcomes.append((ok, message)))
        loaded = []
        view.browser.loadFinished.connect(loaded.append)
        type(self).mode = mode
        # Only this loopback fixture is trusted in these tests. Production remains
        # pinned to the exact HTTPS Neptun origin.
        helpers = browser_scripts._HELPERS if mode == "untrusted" else browser_scripts._HELPERS.replace("https://neptunweb.semmelweis.hu", self.origin)
        probe_patch = patch("companion.browser_login.PROBE", "(() => {" + helpers + "return state();})()")
        helper_patch = patch("companion.browser_scripts._HELPERS", helpers)
        probe_patch.start()
        helper_patch.start()
        credentials_patch = patch.dict(sys.modules, {"neptun_session": SimpleNamespace(_load_credentials=lambda: ("synthetic", "synthetic"))})
        credentials_patch.start()
        url_patch = patch("companion.browser_login.LOGIN_URL", self.origin + "/hallgato/login")
        url_patch.start()
        view.browser.load(QUrl(self.origin + "/hallgato/login"))
        try:
            self.wait(lambda: bool(loaded))
            if coordinator is None:
                service.prepare()
            else:
                coordinator.prepare()
                self.assertTrue(popup.code.isHidden())
                if coordinated == "api_first":
                    api.prepared_ok()
                    self.assertTrue(popup.code.isHidden())
            if mode in ("missing", "untrusted", "captcha"):
                if mode != "captcha":
                    service._deadline = time.monotonic() + 0.5
                self.wait(lambda: bool(outcomes))
            else:
                self.wait(lambda: service.ready or bool(outcomes))
                self.assertTrue(service.ready, (outcomes, loaded))
                self.assertEqual(self.evaluate(view.browser.page(), "JSON.stringify(window.counts)"), "[1,0]")
                with patch.dict(sys.modules, {"neptun_session": SimpleNamespace(_load_credentials=lambda: ("synthetic", "synthetic"))}):
                    if coordinator is None:
                        service.start("000000")
                    else:
                        if coordinated == "browser_first":
                            self.assertTrue(popup.code.isHidden())
                            api.prepared_ok()
                        self.assertTrue(coordinator.ready)
                        self.assertTrue(popup.code.isVisible())
                        self.assertFalse(view.browser.isEnabled())
                        popup.code.setText("000000")
                        popup.submit()
                        popup.submit()
                        self.assertEqual(api.codes, ["000000"])
                        self.assertEqual(popup.code.text(), "")
                        api.finish(True)
                    if mode == "changed":
                        self.wait(lambda: service._phase == "waiting_authenticated")
                        service._deadline = time.monotonic() + 0.5
                    self.wait(lambda: bool(outcomes))
                    if coordinator is not None:
                        self.assertEqual(coordinator.phase, "connected")
                        self.assertTrue(popup.isHidden())
                    if mode == "late":
                        self.assertFalse(outcomes[0][0])
                        self.wait(lambda: len(outcomes) >= 2)
            counts = self.evaluate(view.browser.page(), "JSON.stringify(window.counts)")
            expected = "[0,0]" if mode in ("missing", "untrusted") else "[1,0]" if mode == "captcha" else "[1,1]"
            self.assertEqual(counts, expected)
            self.assertIsNone(service._code)
            self.assertFalse(service._timer.isActive())
            if mode == "expired":
                previous_profile = service.page.profile()
                service.reset()
                self.assertIsNot(service.page.profile(), previous_profile)
                self.assertTrue(service.page.profile().isOffTheRecord())
                service.prepare()
                self.wait(lambda: service.ready)
                self.assertEqual(self.evaluate(service.page, "JSON.stringify(window.counts)"), "[1,0]")
                self.assertIsNone(service._code)
            return outcomes[-1]
        finally:
            probe_patch.stop()
            helper_patch.stop()
            service.close()
            if coordinator is not None:
                coordinator.close()
            url_patch.stop()
            credentials_patch.stop()
            view.shutdown()
            view.close()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_ordinary_stages_and_authenticated_marker(self):
        self.assertEqual(self.run_flow("success"), (True, ""))

    def test_automation_continues_with_native_user_input_disabled(self):
        self.assertEqual(self.run_flow("success", input_enabled=False), (True, ""))

    def test_copilot_popup_waits_for_browser_then_submits_to_both(self):
        self.assertEqual(self.run_flow("success", coordinated="api_first"), (True, ""))

    def test_copilot_popup_waits_for_api_then_submits_to_both(self):
        self.assertEqual(self.run_flow("success", coordinated="browser_first"), (True, ""))

    def test_captcha_stops_before_two_factor(self):
        ok, message = self.run_flow("captcha")
        self.assertFalse(ok)
        self.assertIn("manual completion", message)

    def test_expired_code_stops_without_retry(self):
        self.assertFalse(self.run_flow("expired")[0])

    def test_navigation_alone_is_not_success(self):
        self.assertFalse(self.run_flow("changed")[0])

    def test_changed_fields_are_not_filled(self):
        self.assertFalse(self.run_flow("missing")[0])

    def test_other_origins_are_not_filled(self):
        self.assertFalse(self.run_flow("untrusted")[0])

    def test_authenticated_header_on_login_route(self):
        self.assertTrue(self.run_flow("same_route")[0])

    def test_transient_login_form_then_logout_signal(self):
        self.assertTrue(self.run_flow("transition")[0])

    def test_passive_observation_corrects_late_authentication(self):
        self.assertTrue(self.run_flow("late")[0])



if __name__ == "__main__":
    with patch("socket.socket.connect", side_effect=AssertionError("No network in offline checks")):
        unittest.main()
