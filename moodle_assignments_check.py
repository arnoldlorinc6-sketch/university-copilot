"""Offline controller/lifecycle and inspection UI checks; no live authentication."""
import os
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication
from companion.controller import SessionController
from companion.moodle_controller import MoodleAuthState, MoodleSessionController
from companion.moodle_assignments_view import MoodleAssignmentsDialog
from moodle_acquisition.assignments import AssignmentReadResult, AssignmentReader
from moodle_acquisition.client import MoodleClient
from moodle_acquisition.auth import BASE
from moodle_acquisition_tests.test_assignments import Response, AUTH, CONFIG, module, event, card, SECRET


class AssignmentControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.controller = MoodleSessionController()
        self.session = Mock()
        self.session.request.side_effect = self.http
        self.controller._client = MoodleClient(self.session)
        self.controller._state = MoodleAuthState('connected')
        self.results, self.statuses, self.threads = [], [], []
        self.controller.assignments_ready.connect(self.results.append)
        self.controller.assignments_status.connect(self.statuses.append)
        self.entered, self.gate = threading.Event(), threading.Event()
        self.block = self.fail = self.expired = False
        self.discovery = '<a href="/moodle/course/view.php?id=42">Course</a>'
        self.neptun = SessionController()
        self.neptun._session = self.neptun_session = Mock()
        self.neptun.keepalive = Mock()
        self.patches = [patch('socket.socket.connect', side_effect=AssertionError('Offline only')),
                        patch('dotenv.load_dotenv', side_effect=AssertionError('No credential-file reads'))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        self.gate.set()
        self.controller.finish_shutdown()
        self.neptun.close()
        for p in reversed(self.patches):
            p.stop()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def http(self, method, url, **kwargs):
        self.threads.append(threading.get_ident())
        if self.block and not self.entered.is_set():
            self.entered.set()
            if not self.gate.wait(5):
                raise RuntimeError('Fixture timeout')
        if self.fail:
            raise RuntimeError(SECRET + ' cookies AuthState <html>')
        if self.expired:
            return Response('<input name="password">')
        if method == 'GET':
            if url.endswith('my/'):
                return Response(AUTH + self.discovery)
            return Response(AUTH + CONFIG)
        name = kwargs['json'][0]['methodname']
        data = ({'course': {'id': 42}, 'section': [{'id': 900}], 'cm': [module(uservisible=False)]}
                if name == 'core_courseformat_get_state' else {'events': [event()]})
        return Response(data=[{'error': False, 'data': data}])

    def wait(self, predicate):
        end = time.monotonic() + 6
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.003)
        self.assertTrue(predicate())

    def read(self):
        self.assertTrue(self.controller.read_assignments((42,)))
        self.wait(lambda: not self.controller.busy)

    def test_success_runs_off_ui_thread_and_emits_sanitized_immutable_result(self):
        self.read()
        self.assertEqual(len(self.results), 1)
        self.assertEqual(self.results[0].assignments[0].cmid, 10)
        self.assertTrue(all(t != threading.get_ident() for t in self.threads))
        self.assertTrue(self.controller.authenticated)
        self.assertNotIn(SECRET, repr(self.results) + repr(self.statuses))
        self.session.close.assert_not_called()

    def test_failed_read_keeps_neptun_and_moodle_session_independent(self):
        self.fail = True
        with self.assertNoLogs(level='DEBUG'):
            self.read()
        self.assertEqual(self.results[0].status, 'partial')
        self.assertTrue(self.controller.authenticated)
        self.assertIs(self.neptun._session, self.neptun_session)
        self.neptun_session.close.assert_not_called()
        self.assertNotIn(SECRET, repr(self.results) + repr(self.statuses))

    def test_expiry_closes_only_moodle_and_emits_auth_required(self):
        self.expired = True
        self.read()
        self.assertEqual(self.results[0].status, 'authentication_required')
        self.assertFalse(self.controller.authenticated)
        self.session.close.assert_called_once()
        self.assertTrue(self.neptun.authenticated)
        self.neptun_session.close.assert_not_called()

    def test_reset_waits_for_inflight_request_before_disposal_and_discards_generation(self):
        self.block = True
        self.controller.read_assignments_by_name(('Course',))
        self.wait(self.entered.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        self.controller.reset()
        self.controller.login()  # Cannot overlap with draining reader.
        self.assertFalse(self.controller.read_assignments((42,)))
        self.wait(lambda: bool(ticks))
        self.session.close.assert_not_called()
        self.assertFalse(self.controller.authenticated)
        self.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.session.close.assert_called_once()
        self.assertEqual(self.results, [])

    def test_reset_after_completed_worker_before_queued_signal_discards_result(self):
        self.controller.read_assignments((42,))
        self.assertTrue(self.controller._read_worker.wait(5000))
        self.controller.reset()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results, [])
        self.session.close.assert_called_once()

    def test_repeated_read_login_overlap_rejected(self):
        self.block = True
        self.controller.read_assignments((42,))
        self.wait(self.entered.is_set)
        first = self.controller._read_worker
        self.assertFalse(self.controller.read_assignments((42,)))
        with patch('moodle_acquisition.client.MoodleClient.connect') as connect:
            self.controller.login()
            connect.assert_not_called()
        self.assertIs(first, self.controller._read_worker)
        self.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.read()
        self.assertEqual(len(self.results), 2)

    def test_cancel_keeps_session_and_drops_result(self):
        self.block = True
        self.controller.read_assignments((42,))
        self.wait(self.entered.is_set)
        self.controller.cancel_assignment_read()
        self.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results, [])
        self.assertEqual(self.statuses[-1], 'cancelled')
        self.assertTrue(self.controller.authenticated)
        self.session.close.assert_not_called()

    def test_shutdown_drains_without_blocking_qt_timers(self):
        self.block = True
        self.controller.read_assignments((42,))
        self.wait(self.entered.is_set)
        QTimer.singleShot(0, self.gate.set)
        self.controller.finish_shutdown()
        self.assertFalse(self.controller.busy)
        self.assertEqual(self.results, [])
        self.session.close.assert_called_once()

    def test_invalid_selection_or_disconnected_has_no_network(self):
        for selected in ([], list(range(6)), [True], ['42&secret=' + SECRET]):
            self.assertFalse(self.controller.read_assignments(selected))
        self.controller.reset()
        self.assertFalse(self.controller.read_assignments((42,)))
        self.session.request.assert_not_called()
        self.assertNotIn(SECRET, repr(self.statuses))

    def test_dialog_is_explicit_read_only_and_clears_on_reset(self):
        dialog = MoodleAssignmentsDialog(self.controller)
        self.addCleanup(dialog.close)
        self.session.request.assert_not_called()
        dialog.selection.setText('course')
        dialog.read_button.click()
        self.wait(lambda: not self.controller.busy)
        output = dialog.output.toPlainText()
        self.assertIn('cmid=10', output)
        self.assertIn('2026-10-04T23:59:00+02:00', output)
        self.assertNotIn(SECRET, output)
        self.assertTrue(dialog.output.isReadOnly())
        self.controller.reset()
        self.assertEqual(dialog.output.toPlainText(), '')
        self.assertFalse(dialog.read_button.isEnabled())

    def test_dialog_displays_opening_and_due_from_html_without_calendar(self):
        original = self.session.request.side_effect

        def fixture(method, url, **kwargs):
            response = original(method, url, **kwargs)
            if url == BASE + 'course/view.php?id=42':
                response.text += card(dates='Opens: Monday, 5 October 2026, 12:00 AM Due: Sunday, 1 November 2026, 11:59 PM')
            if method == 'POST' and 'calendar' in kwargs['json'][0]['methodname']:
                response.data = [{'error': False, 'data': {'events': []}}]
            return response

        self.session.request.side_effect = fixture
        dialog = MoodleAssignmentsDialog(self.controller)
        self.addCleanup(dialog.close)
        dialog.selection.setText('Course')
        dialog.read_button.click()
        self.wait(lambda: not self.controller.busy)
        output = dialog.output.toPlainText()
        self.assertIn('Opens: 2026-10-05T00:00:00+02:00', output)
        self.assertIn('Due: 2026-11-01T23:59:00+01:00', output)
        self.assertNotIn('unresolved / not exposed', output)
        self.assertNotIn('timezone=unverified', output)

    def test_dialog_ambiguity_requires_named_choice_then_reads_id(self):
        self.discovery += '<a href="/moodle/course/view.php?id=43">Course II</a>'
        dialog = MoodleAssignmentsDialog(self.controller)
        self.addCleanup(dialog.close)
        dialog.selection.setText('cours')
        dialog.read_button.click()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(len(self.results), 1)
        self.assertEqual(self.results[0].status, 'selection_required')
        self.assertEqual(self.session.request.call_count, 1)
        self.assertFalse(dialog.use_matches.isEnabled())
        box = dialog.match_boxes[0]
        box.setCurrentIndex(box.findData(42))
        self.assertTrue(dialog.use_matches.isEnabled())
        dialog.use_matches.click()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results[-1].course_ids, (42,))
        self.assertIn('cmid=10', dialog.output.toPlainText())

    def test_dialog_names_with_commas_and_semicolon_separation(self):
        self.discovery = '<a href="/moodle/course/view.php?id=42">Medicine, I</a>'
        dialog = MoodleAssignmentsDialog(self.controller)
        self.addCleanup(dialog.close)
        dialog.selection.setText('Medicine, I; medicine')
        dialog.read_button.click()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results[-1].course_ids, (42,))
        self.assertEqual(len(self.results[-1].assignments), 1)

    def test_dialog_unknown_name_and_reset_clear_choices(self):
        dialog = MoodleAssignmentsDialog(self.controller)
        self.addCleanup(dialog.close)
        dialog.selection.setText('Missing course')
        dialog.read_button.click()
        self.wait(lambda: not self.controller.busy)
        self.assertIn('No matching course', dialog.match_boxes[0].currentText())
        self.assertFalse(dialog.use_matches.isEnabled())
        self.controller.reset()
        self.assertEqual(dialog.match_boxes, [])
        self.assertTrue(dialog.matches.isHidden())

    def test_invalid_names_are_rejected_before_worker_starts(self):
        for names in ((), ('',), ('x',) * 6, (None,)):
            self.assertFalse(self.controller.read_assignments_by_name(names))
        self.session.request.assert_not_called()
        self.assertEqual(self.statuses[-1], 'invalid_course_names')

    def test_host_inspection_action_preserves_three_surface_navigation(self):
        from companion.window import MainWindow
        from companion.browser_view import QWebEngineView
        with patch.object(QWebEngineView, 'load'):
            window = MainWindow()
        self.addCleanup(window.close)
        window.attach_moodle(self.controller)
        surfaces = tuple(window.pages.widget(i) for i in range(window.pages.count()))
        self.assertEqual(len(surfaces), 3)
        self.assertIs(window.pages.currentWidget(), window.neptun)
        window.assignment_action.trigger()
        self.assertIsNotNone(window._assignment_dialog)
        self.assertIs(window._assignment_dialog.controller, self.controller)
        self.session.request.assert_not_called()
        self.assertEqual(surfaces, tuple(window.pages.widget(i) for i in range(3)))
        window._assignment_dialog.close()


if __name__ == '__main__':
    unittest.main()
