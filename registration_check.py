"""Explicit offline scheduled-registration checks. Never calls live Neptun."""
import json
import os
import sys
import threading
import time
import unittest
from copy import deepcopy
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QTimer, Qt, QDateTime
from PySide6.QtWidgets import QApplication, QDialog, QTextEdit
from companion.registration import (CourseIntent, SubjectIntent, queue_intent, preflight, execute,
                                     safe_message, CatalogueError)
from companion.registration_controller import RegistrationController
from companion.controller import SessionController
from companion.register_view import RegisterView, PlanChoice, SubjectPlan
from companion.session_access import SessionAccess

SECRET = 'SYNTHETIC_PRIVATE_SESSION_VALUE'


class Response:
    def __init__(self, status=200, body=None):
        self.status_code, self.body = status, body
        self.closed = False

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return deepcopy(self.body)

    def close(self):
        self.closed = True


class Session:
    def __init__(self):
        self.headers = {'Authorization': 'Bearer ' + SECRET}
        self.cookies = {'session': SECRET}
        self.closed = False
        self.calls, self.writes = [], []
        self.status, self.body = 200, {'notification': [], 'data': True}
        self.failure = None
        self.refresh_failure = False
        self.refreshes = 0
        self.on_write = None
        self.read_gate = self.write_gate = None
        self.started = threading.Event()
        self.version = 'one'
        self.subjects = [dict(id='subject-' + code, termId='resolved-term', title='Subject ' + code,
                              code=code, curriculumTemplateId=None, curriculumTemplateLineId=None,
                              isRegistered=False) for code in ('A', 'B', 'C')]
        self.courses = {row['code']: [dict(id='course-' + row['code'], subjectId=row['id'], code='15',
                          type='Gyakorlat', isSigned=False, isFull=False, maxLimit=20,
                          registeredStudentsCount=10, willBeOnWaitingList=False, isNotStarted=False,
                          classInstanceInfos=[dict(dayOfWeek=i + 1, startTime='09:00', endTime='10:00')])]
                        for i, row in enumerate(self.subjects)}
        self.curricula = [{'text': 'Curriculum A', 'value': 900}]

    def get(self, url, **kwargs):
        endpoint = url.rsplit('/', 1)[-1]
        self.calls.append((endpoint, threading.get_ident()))
        self.started.set()
        if self.read_gate:
            self.read_gate.wait(5)
        params = kwargs.get('params') or {}
        if endpoint == 'Terms':
            data = [{'text': '2030/31/1', 'value': 501}]
        elif endpoint == 'SubjectTypes':
            data = [{'text': 'Mintatantervi', 'value': 1}, {'text': 'Egyéb szabadon választható', 'value': 2}]
        elif endpoint == 'Curriculum':
            data = self.curricula
        elif endpoint == 'SchedulableSubjects':
            data = [dict(row, id=self.version + row['id']) for row in self.subjects
                    if params['request.title'] in (row['code'], row['title'])]
        elif endpoint == 'GetSubjectsCourses':
            key = next(row['code'] for row in self.subjects if self.version + row['id'] == params['subjectId'])
            data = [dict(row, id=self.version + row['id'], subjectId=self.version + row['subjectId'])
                    for row in self.courses[key]]
        else:
            raise AssertionError('Unexpected read endpoint')
        return Response(body={'data': deepcopy(data)})

    def post(self, url, **kwargs):
        assert url.endswith('/SubjectApplication/SubjectSignin')
        assert kwargs['allow_redirects'] is False and kwargs['timeout'] == 15
        self.writes.append(deepcopy(kwargs['json']))
        self.calls.append(('SubjectSignin', threading.get_ident()))
        self.started.set()
        if self.write_gate:
            self.write_gate.wait(5)
        if self.on_write:
            self.on_write()
        if self.failure:
            raise self.failure
        return Response(self.status, self.body)

    def close(self):
        self.closed = True


def intent(code='A', **kwargs):
    return SubjectIntent('2030/31/1', kwargs.get('category', 'Mintatantervi'), kwargs.get('curriculum', ''),
                         'Subject ' + code, code, kwargs.get('courses', (CourseIntent('Gyakorlat', '15'),)))


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.qt_errors = []
        hook = patch('sys.excepthook', side_effect=lambda kind, value, trace: self.qt_errors.append(kind.__name__))
        hook.start()
        self.addCleanup(hook.stop)
        self.addCleanup(self.assertEqual, self.qt_errors, [])
        self.session = Session()
        def refresh(session):
            self.assertIs(session, self.session)
            session.refreshes += 1
            if session.refresh_failure:
                raise RuntimeError(SECRET)
        self.modules = patch.dict(sys.modules, {'neptun_session': SimpleNamespace(
            BASE_URL='https://fixture.invalid/api', refresh_tokens=refresh)})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.cancel = threading.Event()
        self.access = SessionAccess(self.session)

    def review(self, plan=None):
        return preflight(self.access, tuple(plan or [intent()]), self.cancel)

    def wait(self, predicate):
        end = time.monotonic() + 6
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), 'Offline worker timeout')


class RegistrationProtocolCheck(Base):
    def test_human_queue_fresh_ids_and_nullable_payload(self):
        choice = PlanChoice('2030/31/1', 'Mintatantervi', '', 'Subject A', 'A', 'Gyakorlat', '15', ())
        entry = SubjectPlan((choice,), planning_metadata={'subjectId': 'stale-do-not-use'})
        plan = queue_intent([entry])
        review = self.review(plan)
        self.assertTrue(review.valid)
        self.assertFalse(self.session.writes)
        self.session.version = 'fresh'
        results = execute(self.access, review, self.cancel)
        self.assertTrue(results[0].application_ok)
        self.assertEqual(self.session.writes, [{'subjectId': 'freshsubject-A', 'courseIds': ['freshcourse-A'],
            'termId': 'resolved-term', 'curriculumTemplateId': None, 'curriculumTemplateLineId': None}])
        self.assertEqual(self.session.refreshes, 3)
        self.assertNotIn('subjectId', repr(results))

    def test_exact_course_code_and_type_with_duplicate_code(self):
        self.session.courses['A'].append(dict(self.session.courses['A'][0], id='other-course', type='Vizsgakurzus'))
        self.assertTrue(self.review().valid)
        bad = self.review([intent(courses=(CourseIntent('Elmélet', '15'),))])
        self.assertFalse(bad.valid)
        wrong_code = self.review([intent(courses=(CourseIntent('Gyakorlat', '015'),))])
        self.assertFalse(wrong_code.valid)

    def test_changed_disappeared_course_blocks_without_substitution(self):
        review = self.review()
        self.session.courses['A'][0]['code'] = '16'
        self.assertFalse(execute(self.access, review, self.cancel)[0].request_sent)
        self.assertFalse(self.session.writes)

    def test_ambiguous_subject_blocks(self):
        self.session.subjects.append(dict(self.session.subjects[0]))
        self.assertFalse(self.review().valid)

    def test_registered_subject_never_written(self):
        review = self.review()
        self.session.subjects[0]['isRegistered'] = True
        self.assertFalse(execute(self.access, review, self.cancel)[0].request_sent)
        self.assertFalse(self.session.writes)

    def test_signed_course_never_written(self):
        review = self.review()
        self.session.courses['A'][0]['isSigned'] = True
        self.assertFalse(execute(self.access, review, self.cancel)[0].request_sent)
        self.assertFalse(self.session.writes)

    def test_missing_registration_status_blocks(self):
        self.session.courses['A'][0].pop('isSigned')
        self.assertFalse(self.review().valid)

    def test_full_capacity_is_reviewed_warning_not_silent_override(self):
        self.session.courses['A'][0]['registeredStudentsCount'] = 20
        review = self.review()
        self.assertTrue(review.valid)
        self.assertIn('currently full', ' '.join(review.items[0].warnings))
        self.assertTrue(execute(self.access, review, self.cancel)[0].application_ok)

    def test_new_full_warning_after_review_blocks(self):
        review = self.review()
        self.session.courses['A'][0]['isFull'] = True
        self.assertFalse(execute(self.access, review, self.cancel)[0].request_sent)

    def test_wait_list_requirement_and_not_open_warnings_reach_business_response(self):
        self.session.courses['A'][0].update(willBeOnWaitingList=True, waitingStudentsCount=3,
            isNotStarted=True, signinRequirementText='Registration period is closed.')
        review = self.review()
        self.assertTrue(review.valid)
        self.assertEqual(len(review.items[0].warnings), 4)
        self.session.status = 500
        self.session.body = {'notification': [{'type': 3, 'description': 'No active registration period.'}]}
        result = execute(self.access, review, self.cancel)[0]
        self.assertTrue(result.request_sent)
        self.assertEqual(result.stage, 'business_rejected')
        self.assertEqual(result.http_status, 500)
        self.assertIn('No active registration period.', result.messages)
        self.assertEqual(len(self.session.writes), 1)

    def test_http200_business_error_is_not_success(self):
        self.session.body = {'notification': [{'type': 3, 'description': 'Requirement not satisfied.'}]}
        self.assertFalse(execute(self.access, self.review(), self.cancel)[0].application_ok)

    def test_technical_exception_is_uncertain_and_never_retried(self):
        self.session.failure = TimeoutError(SECRET)
        result = execute(self.access, self.review([intent('A'), intent('B')]), self.cancel)
        self.assertEqual(result[0].stage, 'unknown')
        self.assertTrue(result[0].request_sent)
        self.assertEqual(result[1].stage, 'not_attempted')
        self.assertEqual(len(self.session.writes), 1)
        self.assertNotIn(SECRET, repr(result))

    def test_stop_on_error_preserves_earlier_success_and_queue_order(self):
        self.session.on_write = lambda: setattr(self.session, 'status', 500) if len(self.session.writes) == 2 else None
        result = execute(self.access, self.review([intent('A'), intent('B'), intent('C')]), self.cancel)
        self.assertEqual([r.stage for r in result], ['succeeded', 'failed', 'not_attempted'])
        self.assertEqual([p['subjectId'] for p in self.session.writes], ['onesubject-A', 'onesubject-B'])

    def test_each_subject_resolves_again_after_previous_write(self):
        review = self.review([intent('A'), intent('B'), intent('C')])
        self.session.on_write = lambda: self.session.courses['B'][0].update(code='16')
        result = execute(self.access, review, self.cancel)
        self.assertEqual([r.stage for r in result], ['succeeded', 'blocked', 'not_attempted'])
        self.assertEqual(len(self.session.writes), 1)

    def test_conflict_within_plan_blocks_all_writes(self):
        self.session.courses['B'][0]['classInstanceInfos'] = deepcopy(self.session.courses['A'][0]['classInstanceInfos'])
        review = self.review([intent('A'), intent('B')])
        self.assertFalse(review.valid)
        self.assertIn('Timetable conflict', review.issues[0])
        execute(self.access, review, self.cancel)
        self.assertFalse(self.session.writes)

    def test_unknown_times_warn_without_inventing_conflicts(self):
        self.session.courses['A'][0]['classInstanceInfos'] = [{'startTime': 'unparseable'}]
        review = self.review([intent('A'), intent('B')])
        self.assertTrue(review.valid)
        self.assertIn('time unavailable', ' '.join(review.items[0].warnings))

    def test_schedule_change_after_review_blocks(self):
        review = self.review()
        self.session.courses['A'][0]['classInstanceInfos'][0]['startTime'] = '09:30'
        self.assertFalse(execute(self.access, review, self.cancel)[0].request_sent)

    def test_course_subject_relationship_mismatch_blocks(self):
        self.session.courses['A'][0]['subjectId'] = 'wrong'
        self.assertFalse(self.review().valid)

    def test_course_term_relationship_mismatch_blocks(self):
        self.session.courses['A'][0]['termId'] = 'another-term'
        self.assertFalse(self.review().valid)

    def test_curriculum_resolves_fresh_and_ambiguous_blocks(self):
        plan = [intent(category='Egyéb szabadon választható')]
        self.assertTrue(self.review(plan).valid)
        self.session.curricula.append({'text': 'Curriculum B', 'value': 901})
        self.assertFalse(self.review(plan).valid)
        self.assertTrue(self.review([intent(category='Egyéb szabadon választható', curriculum='Curriculum A')]).valid)

    def test_all_required_course_types_and_duplicate_selections(self):
        self.session.courses['A'].append(dict(self.session.courses['A'][0], id='lecture', type='Elmélet', code='01',
            classInstanceInfos=[dict(dayOfWeek=5, startTime='09:00', endTime='10:00')]))
        self.assertFalse(self.review().valid)
        self.assertTrue(self.review([intent(courses=(CourseIntent('Gyakorlat', '15'), CourseIntent('Elmélet', '01')))]).valid)
        self.assertFalse(self.review([intent(courses=(CourseIntent('Gyakorlat', '15'), CourseIntent('Gyakorlat', '15')))]).valid)

    def test_duplicates_and_truncated_search_block(self):
        self.assertFalse(self.review([intent(), intent()]).valid)
        self.session.subjects *= 50
        self.assertFalse(self.review().valid)

    def test_session_refresh_failure_never_attempts_login_or_write(self):
        self.session.refresh_failure = True
        review = self.review()
        self.assertFalse(review.valid)
        self.assertFalse(self.session.calls)
        self.assertFalse(self.session.writes)

    def test_notifications_errors_and_status_are_sanitized(self):
        self.session.status = 500
        self.session.body = {'notification': [{'type': 3, 'description': '<b>No active registration period.</b>'},
            {'description': 'Authorization: Bearer ' + SECRET}, {'description': SECRET},
            {'description': 'SAMLResponse secret'}], 'raw': {'cookies': SECRET}}
        with self.assertNoLogs():
            results = execute(self.access, self.review(), self.cancel)
        encoded = json.dumps([asdict(r) for r in results])
        self.assertNotIn(SECRET, encoded)
        self.assertNotIn('SAMLResponse', encoded)
        self.assertNotIn('<b>', encoded)
        self.assertIn('No active registration period.', encoded)

    def test_unrecognized_response_never_claims_success(self):
        self.session.body = ValueError(SECRET)
        self.assertEqual(execute(self.access, self.review(), self.cancel)[0].stage, 'unknown')

    def test_cancel_after_inflight_post_stops_later_writes(self):
        self.session.on_write = self.cancel.set
        result = execute(self.access, self.review([intent('A'), intent('B')]), self.cancel)
        self.assertTrue(result[0].application_ok)
        self.assertFalse(result[1].request_sent)
        self.assertEqual(len(self.session.writes), 1)

    def test_requests_adapter_with_retries_is_blocked(self):
        self.session.get_adapter = lambda url: SimpleNamespace(max_retries=SimpleNamespace(total=2))
        result = execute(self.access, self.review(), self.cancel)[0]
        self.assertFalse(result.request_sent)
        self.assertFalse(self.session.writes)

    def test_request_preparation_failure_reports_no_write(self):
        self.session.get_adapter = Mock(side_effect=RuntimeError(SECRET))
        result = execute(self.access, self.review(), self.cancel)[0]
        self.assertFalse(result.request_sent)
        self.assertEqual(result.stage, 'blocked')
        self.assertFalse(self.session.writes)
        self.assertNotIn(SECRET, repr(result))


class RegistrationSchedulingCheck(Base):
    def setUp(self):
        super().setUp()
        self.now = 1000.0
        self.owner = SessionController()
        self.owner._session = self.session
        self.controller = RegistrationController(self.owner, clock=lambda: self.now)
        self.owner._registration = self.controller
        self.controller.set_plan((intent(),))
        self.controller.set_target(1005)

    def tearDown(self):
        for gate in (self.session.read_gate, self.session.write_gate):
            if gate:
                gate.set()
        self.owner.close()

    def reviewed(self):
        self.controller.request_review()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.controller.phase, 'reviewed')

    def test_future_datetime_validation(self):
        for target in (999, 1000):
            self.controller.set_target(target)
            with self.assertRaises(ValueError):
                self.controller.request_review()
        self.assertFalse(self.session.writes)

    def test_arm_countdown_one_shot_and_no_automatic_arm(self):
        self.reviewed()
        self.assertFalse(self.session.writes)
        self.controller.arm()
        self.assertEqual(self.controller.state.remaining, 5)
        with self.assertRaises(ValueError):
            self.controller.arm()
        self.now = 1005
        for _ in range(5):
            self.controller._tick()
        self.wait(lambda: not self.controller.busy)
        self.controller._tick()
        self.assertEqual(len(self.session.writes), 1)
        self.assertEqual(self.controller.phase, 'completed')

    def test_disarm_before_target_prevents_all_writes(self):
        self.reviewed()
        self.controller.arm()
        self.controller.disarm()
        self.now = 1006
        self.controller._tick()
        self.assertFalse(self.session.writes)
        with self.assertRaises(ValueError):
            self.controller.arm()

    def test_plan_change_disarms_and_invalidates_review(self):
        self.reviewed()
        self.controller.arm()
        self.controller.set_plan((intent('B'),))
        self.assertEqual(self.controller.phase, 'draft')
        self.assertIsNone(self.controller.review)
        self.now = 1006
        self.controller._tick()
        self.assertFalse(self.session.writes)

    def test_datetime_change_disarms_and_requires_review(self):
        self.reviewed()
        self.controller.arm()
        self.controller.set_target(1010)
        with self.assertRaises(ValueError):
            self.controller.arm()
        self.now = 1011
        self.controller._tick()
        self.assertFalse(self.session.writes)

    def test_session_lost_at_trigger_is_safe(self):
        self.reviewed()
        self.controller.arm()
        self.owner.reset()
        self.now = 1006
        self.controller._tick()
        self.assertFalse(self.session.writes)
        self.assertEqual(self.controller.phase, 'draft')

    def test_expired_session_at_trigger_fails_without_unattended_login(self):
        self.reviewed()
        self.controller.arm()
        self.session.refresh_failure = True
        self.now = 1005
        self.controller._tick()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.controller.phase, 'stopped')
        self.assertFalse(self.session.writes)

    def test_stale_preflight_callback_is_discarded_and_ui_responsive(self):
        self.session.read_gate = threading.Event()
        self.controller.request_review()
        self.wait(self.session.started.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        self.wait(lambda: bool(ticks))
        self.controller.set_plan((intent('B'),))
        self.session.read_gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertIsNone(self.controller.review)
        self.assertEqual(self.controller.phase, 'draft')
        self.assertTrue(all(thread != threading.get_ident() for _, thread in self.session.calls))

    def test_close_armed_schedule_prevents_write(self):
        self.reviewed()
        self.controller.arm()
        self.controller.close()
        self.now = 1006
        self.controller._tick()
        self.assertFalse(self.session.writes)

    def test_close_inflight_keeps_ui_alive_and_stops_remaining_subjects(self):
        self.controller.set_plan((intent('A'), intent('B')))
        self.reviewed()
        self.session.started.clear()
        self.session.write_gate = threading.Event()
        self.controller.arm()
        self.now = 1005
        self.controller._tick()
        self.wait(lambda: len(self.session.writes) == 1)
        with self.assertRaises(ValueError):
            self.controller.set_plan((intent('C'),))
        QTimer.singleShot(0, self.session.write_gate.set)
        self.controller.close()
        self.assertFalse(self.controller.busy)
        self.assertEqual(len(self.session.writes), 1)
        self.assertTrue(self.controller.results[0].application_ok)

    def test_ui_review_confirmation_and_armed_queue_lock(self):
        view = RegisterView()
        self.addCleanup(view.close)
        view.bind_registration(self.controller)
        choice = PlanChoice('2030/31/1', 'Mintatantervi', '', 'Subject A', 'A', 'Gyakorlat', '15', ())
        view._required_types[choice.subject_key] = frozenset({'Gyakorlat'})
        view.select_course(choice, True)
        self.assertEqual(self.controller.plan, (intent(),))
        self.assertIn('ss', view.registration_panel.datetime.displayFormat())
        self.reviewed()
        with patch.object(QDialog, 'exec', return_value=QDialog.DialogCode.Rejected):
            view.registration_panel._arm()
        self.assertEqual(self.controller.phase, 'reviewed')
        with patch.object(QDialog, 'exec', return_value=QDialog.DialogCode.Accepted):
            view.registration_panel._arm()
        self.assertEqual(self.controller.phase, 'armed')
        self.assertFalse(view.remove_button.isEnabled())
        self.assertFalse(view.registration_panel.datetime.isEnabled())
        view.remove_course()
        self.assertEqual(view.plan.count(), 1)
        with self.assertRaises(ValueError):
            view.add_planned_subjects({})
        view.registration_panel._cancel()
        self.assertEqual(self.controller.phase, 'draft')
        self.assertIn('Subject A', view.registration_panel.review_text())

    def check_result_popup(self, success):
        from companion.registration_panel import RegistrationPanel
        panel = RegistrationPanel()
        self.addCleanup(panel.close)
        panel.bind(self.controller)
        self.assertFalse(panel.findChildren(QTextEdit))
        self.reviewed()
        self.assertEqual(panel._notice.windowTitle(), 'Registration preflight review')
        self.assertFalse(self.session.writes)
        panel._notice.reject()
        self.assertIsNone(panel._notice)
        self.session.status = 200 if success else 500
        self.session.body = ({'notification': [], 'data': True} if success else
                             {'notification': [{'type': 3, 'description': 'Registration period closed'}]})
        self.controller.arm()
        self.now = self.controller.target
        self.controller._tick()
        self.wait(lambda: not self.controller.busy)
        notice = panel._notice
        self.assertIsNotNone(notice)
        self.assertEqual(notice.windowTitle(), 'Registration succeeded' if success else 'Registration stopped')
        self.assertTrue(notice.isVisible())
        self.assertFalse(notice.isModal())
        report = notice.findChild(QTextEdit).toPlainText()
        self.assertIn('Subject A', report)
        self.assertNotIn(SECRET, report)
        if not success:
            self.assertIn('Registration period closed', report)
        panel.render()
        self.assertIs(panel._notice, notice)
        notice.reject()
        panel.render()
        self.assertIsNone(panel._notice)

    def test_success_popup_once_without_inline_report(self):
        self.check_result_popup(True)

    def test_failure_popup_once_without_inline_report(self):
        self.check_result_popup(False)

    def test_preflight_failure_popup_and_shutdown_cleanup(self):
        from companion.registration_panel import RegistrationPanel
        panel = RegistrationPanel()
        self.addCleanup(panel.close)
        panel.bind(self.controller)
        self.session.courses['A'] = []
        self.controller.request_review()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(panel._notice.windowTitle(), 'Registration preflight blocked')
        self.assertIn('BLOCK:', panel._notice.findChild(QTextEdit).toPlainText())
        self.assertFalse(self.session.writes)
        self.controller.close()
        self.assertIsNone(panel._notice)

    def test_no_moodle_or_browser_access_in_executor(self):
        self.owner.moodle = Mock()
        self.owner.browser = Mock()
        self.reviewed()
        self.controller.arm()
        self.now = 1005
        self.controller._tick()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.owner.moodle.mock_calls, [])
        self.assertEqual(self.owner.browser.mock_calls, [])

    def test_inconsistent_visible_queue_cannot_rearm_old_intent(self):
        view = RegisterView()
        self.addCleanup(view.close)
        view.bind_registration(self.controller)
        choice = PlanChoice('2030/31/1', 'Mintatantervi', '', 'Subject A', 'A', 'Gyakorlat', '15', ())
        view._required_types[choice.subject_key] = frozenset({'Gyakorlat'})
        view.select_course(choice, True)
        self.reviewed()
        self.controller.arm()
        view.plan.item(0).setData(Qt.ItemDataRole.UserRole, SubjectPlan((choice, replace(choice, subject_code='B'))))
        self.assertEqual(self.controller.plan, ())
        self.assertIsNone(self.controller.review)
        with self.assertRaises(ValueError):
            self.controller.request_review()
        self.assertFalse(self.session.writes)

    def test_window_close_during_write_drains_and_stops_remaining_queue(self):
        from companion.window import MainWindow
        from companion.browser_view import QWebEngineView
        with patch.object(QWebEngineView, 'load'):
            window = MainWindow()
        view = window.tabs.widget(2)
        view.bind_registration(self.controller)
        for code in ('A', 'B'):
            choice = PlanChoice('2030/31/1', 'Mintatantervi', '', 'Subject ' + code, code, 'Gyakorlat', '15', ())
            view._required_types[choice.subject_key] = frozenset({'Gyakorlat'})
            view.select_course(choice, True)
        self.controller.set_target(1005)
        self.reviewed()
        self.session.write_gate = threading.Event()
        self.controller.arm()
        self.now = 1005
        self.controller._tick()
        self.wait(lambda: len(self.session.writes) == 1)
        QTimer.singleShot(0, self.session.write_gate.set)
        window.close()
        self.assertFalse(self.controller.busy)
        self.assertEqual(self.controller.phase, 'closed')
        self.assertEqual(len(self.session.writes), 1)


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('No live network')):
        unittest.main()
