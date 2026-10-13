"""Offline coordinator tests with virtual time and independent fake refreshes."""
import os
import sys
import threading
import time
import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication
from companion.controller import SessionController
from companion.keepalive import KeepaliveController
from companion.sleep_inhibitor import SleepInhibitor
from companion.session_view import SessionView
from companion.keepalive_diagnostic import DiagnosticReport, context_result
from subject_lookup_check import FixtureSession


class FakeBrowser(QObject):
    finished = Signal(bool)
    availability_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.available = True
        self.busy = False
        self.starts = 0
        self.auto_result = True
        self.last_diagnostic = context_result(True)

    def start(self):
        self.starts += 1
        self.busy = True
        self.last_diagnostic = context_result(True)
        if self.auto_result is not None:
            self.finish(self.auto_result)

    def finish(self, ok):
        self.last_diagnostic.update(refresh_http_status=200, new_token_received=True,
            session_timeout_minutes=30, calendar_activity_http_status=200 if ok else 401,
            browser_token_storage_updated=True, ok=ok, error_category=None if ok else 'http_401')
        self.busy = False
        self.finished.emit(ok)

    def cancel(self):
        self.busy = False

    def close(self):
        self.cancel()


class KeepaliveCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.now = 0
        self.owner = SessionController()
        self.session = FixtureSession()
        fixture_get = self.session.get
        def get(url, **kwargs):
            response = fixture_get(url, **kwargs)
            response.close = lambda: None
            return response
        self.session.get = get
        self.owner._session = self.session
        self.browser = FakeBrowser()
        self.calls = []
        self.refresh_gate = None
        self.refresh_started = threading.Event()
        self.fail = False
        def refresh(session, diagnostic=None):
            self.calls.append((session, threading.get_ident()))
            self.refresh_started.set()
            if self.refresh_gate:
                self.refresh_gate.wait(3)
            if self.fail:
                raise RuntimeError('secret token and raw response')
            diagnostic.update(refresh_http_status=200, new_token_received=True, session_timeout_minutes=30)
            return session
        self.modules = patch.dict(sys.modules, {'neptun_session': SimpleNamespace(refresh_tokens=refresh, BASE_URL='https://fixture.invalid/api')})
        self.modules.start()
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.report = DiagnosticReport(Path(self.temporary.name) / 'keepalive_diagnostic.json')
        self.power_calls = []
        self.power = SleepInhibitor(platform='win32', execution_state=lambda flags: self.power_calls.append(flags) or 1)
        self.controller = KeepaliveController(self.owner, self.browser, clock=lambda: self.now, report=self.report, sleep_inhibitor=self.power)
        self.owner.keepalive = self.controller
        self.controller._timer.stop()

    def tearDown(self):
        if self.refresh_gate:
            self.refresh_gate.set()
        if self.session.block:
            self.session.block.set()
        self.owner.close()
        self.assertFalse(self.power.active)
        self.assertEqual(self.power_calls.count(0x80000001), self.power_calls.count(0x80000000))
        self.modules.stop()

    def wait(self, predicate):
        until = time.monotonic() + 5
        while not predicate() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def test_duration_cadence_independence_and_automatic_stop(self):
        self.controller.start(11)
        self.wait(lambda: self.controller.cycles == 1)
        self.assertIs(self.calls[0][0], self.session)
        self.assertNotEqual(self.calls[0][1], threading.get_ident())
        self.now = 299
        self.controller._tick()
        self.assertEqual(self.browser.starts, 1)
        self.assertEqual(self.controller.state.next_refresh, 1)
        self.now = 300
        self.controller._tick()
        self.wait(lambda: self.controller.cycles == 2)
        self.now = 600
        self.controller._tick()
        self.wait(lambda: self.controller.cycles == 3)
        self.now = 660
        self.controller._tick()
        self.assertFalse(self.controller.running)
        self.assertEqual(self.controller.state.api, 'active')
        self.assertEqual(self.controller.state.browser, 'active')
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.browser.starts, 3)

    def test_one_minute_stop_and_no_start_without_both_sessions(self):
        for invalid in (0, 121, True, '7'):
            self.controller.start(invalid)
        self.assertEqual(self.browser.starts, 0)
        self.assertEqual(self.power_calls, [])
        self.browser.available = False
        self.controller.start(1)
        self.assertFalse(self.controller.running)
        self.assertIn('Embedded Neptun', self.controller.message)
        self.assertEqual(self.power_calls, [])
        self.browser.available = True
        self.controller.start(1)
        self.wait(lambda: self.controller.cycles == 1)
        self.now = 60
        self.controller._tick()
        self.assertFalse(self.controller.running)
        self.assertEqual(self.browser.starts, 1)
        self.assertFalse(self.power.active)

    def test_late_tick_keeps_monotonic_slots_and_does_not_catch_up_in_bursts(self):
        self.controller.start(30)
        self.wait(lambda: self.controller.cycles == 1)
        self.assertTrue(self.power.active)
        self.now = 307
        self.controller._tick()
        self.wait(lambda: self.controller.cycles == 2)
        self.assertEqual(self.controller.state.next_refresh, 293)
        self.now = 1250
        self.controller._tick()
        self.wait(lambda: self.controller.cycles == 3)
        self.controller._tick()
        self.assertEqual(self.controller.attempts, 3)
        self.assertEqual(self.controller.state.next_refresh, 250)

    def test_success_signal_without_verified_calendar_is_not_counted(self):
        self.browser.auto_result = None
        self.controller.start(7)
        self.wait(lambda: self.controller._worker is None)
        self.browser.finished.emit(True)
        self.assertFalse(self.controller.running)
        self.assertEqual(self.controller.cycles, 0)
        self.assertFalse(self.power.active)

    def test_close_stops_timer_and_future_work(self):
        self.controller.start(7)
        self.wait(lambda: self.controller.cycles == 1)
        self.controller.close()
        self.now = 600
        self.controller._tick()
        self.controller.start(7)
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(self.power.active)

    def test_unavailable_sleep_prevention_does_not_block_keepalive(self):
        self.controller.sleep_inhibitor = SleepInhibitor(platform='unsupported')
        self.controller.start(7)
        self.wait(lambda: self.controller.cycles == 1)
        self.assertTrue(self.controller.running)
        self.assertIn('Sleep prevention unavailable', self.controller.state.message)
        self.controller.stop()
        self.now = 600
        self.controller._tick()
        self.assertEqual(len(self.calls), 1)

    def test_stop_during_refresh_discards_late_completion(self):
        self.refresh_gate = threading.Event()
        self.controller.start(7)
        self.wait(self.refresh_started.is_set)
        self.controller.stop()
        self.assertFalse(self.controller.state.can_start)
        self.refresh_gate.set()
        self.wait(lambda: self.controller._worker is None)
        self.assertEqual(self.controller.cycles, 0)
        self.now = 200
        self.controller._tick()
        self.assertEqual(self.browser.starts, 1)
        self.assertTrue(self.controller.state.can_start)

    def test_no_overlapping_cycles_and_timeout(self):
        self.browser.auto_result = None
        self.controller.start(7)
        self.wait(lambda: self.controller._worker is None)
        self.now = 30
        self.controller._tick()
        self.assertEqual(self.browser.starts, 1)
        self.now = 60
        self.controller._tick()
        self.assertFalse(self.controller.running)
        self.assertEqual(self.controller.state.browser, 'failed')
        self.browser.finish(True)
        self.assertEqual(self.controller.cycles, 0)

    def test_api_failure_requires_normal_login_and_never_exposes_error(self):
        self.fail = True
        self.controller.start(7)
        self.wait(lambda: not self.controller.running)
        self.assertEqual(self.controller.state.api, 'failed')
        self.assertNotIn('secret', repr(self.controller.state))
        self.controller.start(7)
        self.assertEqual(len(self.calls), 1)
        self.owner.login_finished.emit(True, '')
        self.fail = False
        self.controller.start(7)
        self.wait(lambda: self.controller.cycles == 1)
        self.assertEqual(self.controller.state.api, 'active')

    def test_browser_failure_and_explicit_logout_stop_run(self):
        self.browser.auto_result = False
        self.controller.start(7)
        self.assertFalse(self.controller.running)
        self.assertEqual(self.controller.state.browser, 'failed')
        self.wait(lambda: self.controller._worker is None)
        self.browser.auto_result = True
        self.owner.login_finished.emit(True, '')
        self.controller.start(7)
        self.wait(lambda: self.controller.cycles == 1)
        self.browser.available = False
        self.browser.availability_changed.emit(False)
        self.assertFalse(self.controller.running)

    def test_catalogue_serializes_refresh_and_reset_closes_after_read(self):
        self.session.block = threading.Event()
        self.owner.catalogue.request('open')
        self.wait(self.session.started.is_set)
        self.controller.start(7)
        self.app.processEvents()
        self.assertEqual(len(self.calls), 0)
        self.owner.reset()
        self.assertFalse(self.session.closed)
        self.session.block.set()
        self.wait(lambda: not self.owner.catalogue.busy and self.controller._worker is None)
        self.assertTrue(self.session.closed)
        self.assertEqual(len(self.calls), 0)
        self.assertFalse(self.controller.running)

    def test_panel_range_controls_and_status(self):
        view = SessionView(self.owner.state, self.controller)
        self.addCleanup(view.close)
        self.assertEqual((view.keep_duration.minimum(), view.keep_duration.maximum(), view.keep_duration.value()), (1, 120, 60))
        self.assertTrue(view.start_keepalive.isEnabled())
        view.keep_duration.setValue(7)
        view.start_keepalive.click()
        self.wait(lambda: self.controller.cycles == 1)
        self.assertTrue(view.stop_keepalive.isEnabled())
        self.assertIn('API agent: active', view.keep_status.text())
        self.assertIn('Embedded Neptun: active', view.keep_status.text())
        self.assertIn('Attempts: 1', view.keep_status.text())
        self.assertIn('API successful: 1', view.keep_status.text())
        view.stop_keepalive.click()
        self.assertFalse(self.controller.running)

    def test_refresh_success_probe_failure_is_not_success_and_is_retained(self):
        self.session.status = 401
        self.controller.start(40)
        self.wait(lambda: not self.controller.running)
        entry = json.loads(self.report.path.read_text())[0]
        self.assertEqual((self.controller.attempts, self.controller.api_successes,
                          self.controller.browser_successes, self.controller.failed_cycles), (1, 0, 1, 1))
        self.assertEqual(entry['api_agent']['refresh_http_status'], 200)
        self.assertTrue(entry['api_agent']['new_token_received'])
        self.assertEqual(entry['api_agent']['calendar_activity_http_status'], 401)
        self.assertEqual(entry['api_agent']['error_category'], 'http_401')
        self.assertFalse(entry['overall_ok'])
        self.assertEqual([call[0] for call in self.session.calls], ['GetNewAllAppointmentInvitations'])
        self.now = 300
        self.controller._tick()
        self.assertEqual(len(json.loads(self.report.path.read_text())), 1)

    def test_forty_minutes_counts_actual_successes_and_fresh_report(self):
        self.controller.start(40)
        self.wait(lambda: self.controller.cycles == 1)
        for attempt in range(2, 9):
            self.now = (attempt - 1) * 300
            self.controller._tick()
            self.wait(lambda: self.controller.cycles == attempt)
        self.now = 2400
        self.controller._tick()
        self.assertFalse(self.controller.running)
        self.assertEqual((self.controller.attempts, self.controller.api_successes,
                          self.controller.browser_successes, self.controller.failed_cycles), (8, 8, 8, 0))
        entries = json.loads(self.report.path.read_text())
        self.assertEqual(len(entries), 8)
        self.assertTrue(all(entry['overall_ok'] for entry in entries))
        self.assertEqual(entries[-1]['elapsed_seconds'], 2100)
        self.controller.start(1)
        self.wait(lambda: self.controller.cycles == 1)
        self.assertEqual(len(json.loads(self.report.path.read_text())), 1)
        self.assertEqual(self.report.entries[0]['elapsed_seconds'], 0)

    def test_attempt_is_persisted_before_either_request_finishes(self):
        self.refresh_gate = threading.Event()
        self.browser.auto_result = None
        self.controller.start(40)
        self.wait(self.refresh_started.is_set)
        self.assertEqual(self.controller.attempts, 1)
        self.assertEqual(self.controller.api_successes + self.controller.browser_successes, 0)
        self.assertEqual(self.report.entries[0]['api_agent']['error_category'], 'pending')
        self.controller.stop()
        entry = json.loads(self.report.path.read_text())[0]
        self.assertFalse(entry['overall_ok'])
        self.assertEqual(entry['api_agent']['error_category'], 'cancelled')
        self.assertEqual(entry['embedded_browser']['error_category'], 'cancelled')
        self.assertEqual(self.controller.failed_cycles, 1)

    def test_stop_after_requests_finish_before_queued_signal_keeps_real_success(self):
        self.controller.start(40)
        self.assertTrue(self.controller._worker.wait(5000))
        self.controller.stop()
        self.assertEqual((self.controller.attempts, self.controller.api_successes,
                          self.controller.browser_successes, self.controller.failed_cycles), (1, 1, 1, 0))
        self.assertEqual(self.controller.cycles, 1)
        self.assertTrue(self.report.entries[0]['overall_ok'])
        self.wait(lambda: self.controller._worker is None)
        self.assertEqual(self.controller.api_successes, 1)


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('No live network')):
        unittest.main()
