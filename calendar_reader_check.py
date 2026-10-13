"""Explicit offline Calendar contracts, with synthetic GET-only sessions."""
from copy import deepcopy
from dataclasses import FrozenInstanceError, fields
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from companion.calendar_api import (CalendarReader, CalendarError, CalendarRead,
    CalendarProvenance, NeptunTeachingEvent, VISIBILITY, CACHE_ENTRIES)
from companion.controller import SessionController
from companion.session_access import SessionAccess


SECRET = 'SYNTHETIC_PRIVATE_RESPONSE_DO_NOT_EXPOSE'
START, END = date(2030, 9, 2), date(2030, 9, 8)


def training(identifier='training-synthetic', active=True):
    return dict(studentTrainingId=identifier, studentTrainingName='Synthetic training', actualStudentTraining=active)


def event(**changes):
    result = dict(classInstanceId='occurrence-one', studentTrainingId='training-synthetic',
        subjectId='subject-one', courseId='course-one', name='Synthetic anatomy', courseType='Elmélet',
        courseCode='002', courseTutor='', rooms='', startDate='2030-09-02T12:00:00.000',
        endDate='2030-09-02T12:45:00', isOnline=False, onWaitingList=False,
        fromOtherTraining=False, webexMeetingId=None, curriculumId='curriculum-synthetic',
        curriculumTemplateLineId=None, eventTypeId=0)
    result.update(changes)
    return result


class Response:
    def __init__(self, url, body, status=200):
        self.url, self.body, self.status_code = url, body, status
        self.history = []
        self.closed = False

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return deepcopy(self.body)

    @property
    def text(self):
        raise AssertionError('Raw HTTP body must never be inspected')

    def close(self):
        self.closed = True


class Session:
    def __init__(self):
        self.trainings = [training()]
        self.events = [event()]
        self.calls, self.responses = [], []
        self.status = 200
        self.error = self.body_override = self.url_override = None
        self.notification = []
        self.history = []
        self.gate = None
        self.started = threading.Event()
        self.closed = False
        self.headers = {'Authorization': SECRET}
        self.cookies = {'session': SECRET}

    def get(self, url, **kwargs):
        endpoint = url.rsplit('/', 1)[-1]
        if endpoint not in ('GetStudentTrainings', 'GetCalendarEvents'):
            raise AssertionError('Unexpected endpoint')
        self.calls.append((endpoint, deepcopy(kwargs), threading.get_ident()))
        self.started.set()
        if self.gate:
            self.gate.wait(3)
        if self.error:
            raise self.error
        body = self.body_override if self.body_override is not None else {
            'data': self.trainings if endpoint == 'GetStudentTrainings' else self.events,
            'notification': self.notification,
            'rawAuthenticatedHtml': SECRET,
        }
        response = Response(self.url_override or url, body, self.status)
        response.history = self.history
        self.responses.append(response)
        return response

    def close(self):
        self.closed = True


class CalendarReaderCheck(unittest.TestCase):
    def setUp(self):
        self.modules = patch.dict(sys.modules, {'neptun_session': SimpleNamespace(BASE_URL='https://fixture.invalid/api')})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.no_new_session = patch('requests.Session', side_effect=AssertionError('No new session allowed'))
        self.no_new_session.start()
        self.addCleanup(self.no_new_session.stop)
        self.session = Session()
        self.now = 100
        self.access = SessionAccess(self.session)
        self.reader = CalendarReader(self.access, 7, clock=lambda: self.now)

    def read(self, **kwargs):
        return self.reader.read_classes(START, END, **kwargs)

    def assert_code(self, code, action=None):
        with self.assertRaises(CalendarError) as caught:
            (action or self.read)()
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn(SECRET, str(caught.exception))

    def test_dynamic_training_and_immutable_models(self):
        self.session.trainings = [training('a-different-session-training')]
        self.session.events[0]['studentTrainingId'] = 'a-different-session-training'
        trainings = self.reader.list_trainings()
        result = self.read()
        self.assertEqual(trainings[0].source_id, result.events[0].training_source_id)
        self.assertEqual(result.provenance.auth_generation, 7)
        with self.assertRaises(FrozenInstanceError):
            result.events[0].subject_name = 'changed'
        with self.assertRaises(FrozenInstanceError):
            trainings[0].active = False

    def test_single_active_preferred_among_inactive_trainings(self):
        self.session.trainings.append(training('inactive', False))
        self.assertEqual(self.read().provenance.training_ids, ('training-synthetic',))

    def test_ambiguous_training_requires_selection(self):
        for rows in ([], [training(active=False)], [training(), training('second')]):
            with self.subTest(rows=rows):
                self.session.trainings = rows
                self.assert_code('selection', lambda: self.read(refresh=True))

    def test_explicit_multiple_training_ids_validated_sorted_indexed(self):
        self.session.trainings.append(training('second'))
        self.session.events.append(event(classInstanceId='occurrence-two', studentTrainingId='second'))
        result = self.read(training_ids=['training-synthetic', 'second', 'second'])
        self.assertEqual(len(result.events), 2)
        params = self.session.calls[-1][1]['params']
        self.assertEqual(params['studentTrainingIds[0]'], 'second')
        self.assertEqual(params['studentTrainingIds[1]'], 'training-synthetic')

    def test_explicit_selection_may_choose_known_inactive_training_without_switch(self):
        self.session.trainings = [training(active=False)]
        self.assertEqual(len(self.read(training_ids=['training-synthetic']).events), 1)
        self.assertEqual({c[0] for c in self.session.calls}, {'GetStudentTrainings', 'GetCalendarEvents'})

    def test_unknown_empty_and_non_list_selections_rejected(self):
        for selected in ([], ['unknown'], [''], 'training-synthetic', [42]):
            with self.subTest(selected=selected):
                self.assert_code('selection', lambda: self.read(training_ids=selected))

    def test_canonical_request_range_flags_and_response_cleanup(self):
        result = self.read()
        params = self.session.calls[-1][1]['params']
        self.assertEqual(params, dict(VISIBILITY, startDate='2030-09-02T00:00:00.000',
            endDate='2030-09-08T23:59:59.999', **{'studentTrainingIds[0]':'training-synthetic'}))
        self.assertEqual(self.session.calls[-1][1]['timeout'], 15)
        self.assertIs(self.session.calls[-1][1]['allow_redirects'], False)
        self.assertTrue(all(r.closed for r in self.session.responses))
        self.assertEqual(result.status, 'complete')

    def test_bounded_inclusive_dates_and_date_only_interface(self):
        for start, end in ((END, START), (START, START + timedelta(days=35)),
                           (datetime(2030, 9, 2), END), ('2030-09-02', END)):
            self.assert_code('range', lambda: self.reader.read_classes(start, end))
        self.assertEqual(self.session.calls, [])
        self.assertEqual(len(self.reader.read_classes(START, START).events), 1)
        self.assertEqual(len(self.reader.read_classes(START, START + timedelta(days=34)).events), 1)

    def test_valid_empty_replaces_cached_events(self):
        self.read()
        self.session.events = []
        result = self.read(refresh=True)
        self.assertEqual((result.status, result.events, result.diagnostics), ('complete', (), ()))
        self.assertIs(self.read(), result)

    def test_malformed_envelopes_never_empty_success(self):
        for body in ([], {}, {'data': []}, {'notification': []}, {'data': {}, 'notification': []},
                     {'data': [], 'notification': SECRET}, {'data': [], 'notification': [SECRET]},
                     {'data': [], 'notification': [{'type': '3', 'message': SECRET}]}, ValueError(SECRET)):
            with self.subTest(body_type=type(body).__name__):
                self.session.body_override = body
                self.assert_code('format', lambda: self.read(refresh=True))

    def test_notification_business_error_sanitized_even_when_data_null(self):
        self.session.body_override = {'data': None, 'notification': [{'type': 3, 'message': SECRET}]}
        self.assert_code('business')

    def test_null_notification_allowed(self):
        self.session.notification = None
        self.assertEqual(self.read().status, 'complete')

    def test_required_identifiers_are_not_fabricated(self):
        for key in ('classInstanceId', 'subjectId', 'courseId', 'studentTrainingId'):
            for value in ('', ' ', None, 12):
                self.session.events = [event(**{key: value})]
                result = self.read(refresh=True)
                self.assertEqual(result.status, 'partial')
                self.assertEqual(result.events, ())
                self.assertIn('invalid_' + key, [d.code for d in result.diagnostics])

    def test_unexpected_types_excluded_not_classified_by_title(self):
        for value in (1, False, '0', None):
            self.session.events = [event(eventTypeId=value, name='Lecture class')]
            result = self.read(refresh=True)
            self.assertEqual(result.events, ())
            self.assertEqual(result.diagnostics[0].code, 'unexpected_event_type')

    def test_lecture_practical_leading_zeros_and_nullable_metadata(self):
        self.session.events.append(event(classInstanceId='practical', courseType='Gyakorlat', courseCode='15'))
        result = self.read()
        self.assertEqual({e.course_type for e in result.events}, {'Elmélet', 'Gyakorlat'})
        lecture = next(e for e in result.events if e.course_type == 'Elmélet')
        self.assertEqual(lecture.course_code, '002')
        self.assertEqual((lecture.tutor_display, lecture.location_display), ('', ''))
        self.assertIsNone(lecture.curriculum_template_line_id)
        self.assertIsNone(lecture.webex_meeting_id)

    def test_optional_display_errors_retain_event(self):
        self.session.events = [event(name=None, rooms={'raw': SECRET}, courseTutor=[SECRET], courseCode=2)]
        result = self.read()
        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.status, 'partial')
        self.assertEqual(result.events[0].location_display, '')
        self.assertNotIn(SECRET, repr(result))

    def test_optional_flags_preserved_without_invented_semantics(self):
        self.session.events = [event(isOnline=True, onWaitingList=True, fromOtherTraining=True, webexMeetingId='meeting-id')]
        row = self.read().events[0]
        self.assertTrue(row.is_online and row.waiting_list and row.from_other_training)
        self.assertEqual(row.webex_meeting_id, 'meeting-id')
        self.assertFalse(hasattr(row, 'confirmed_registration'))
        self.assertFalse(hasattr(row, 'cancelled'))

    def test_optional_invalid_flags_are_unknown(self):
        self.session.events = [event(isOnline='true', onWaitingList=1, fromOtherTraining=None)]
        row = self.read().events[0]
        self.assertEqual((row.is_online, row.waiting_list, row.from_other_training), (None, None, None))

    def test_exact_source_strings_and_local_naive_parsing(self):
        row = self.read().events[0]
        self.assertEqual(row.source_start, '2030-09-02T12:00:00.000')
        self.assertEqual(row.source_end, '2030-09-02T12:45:00')
        self.assertEqual(row.start_local, datetime(2030, 9, 2, 12))
        self.assertIsNone(row.start_local.tzinfo)
        self.assertIsNone(row.end_local.tzinfo)

    def test_invalid_or_offset_bearing_intervals_not_converted(self):
        for changes in ({'startDate':'2030-09-02T12:00:00Z'}, {'endDate':'2030-09-02T12:45:00+02:00'},
                        {'startDate':'2030-02-30T12:00:00'}, {'startDate': SECRET},
                        {'endDate':'2030-09-02T11:00:00'}, {'endDate':None}):
            self.session.events = [event(**changes)]
            result = self.read(refresh=True)
            self.assertEqual(result.events, ())
            self.assertEqual(result.diagnostics[0].code, 'invalid_interval')
            self.assertNotIn(SECRET, repr(result))

    def test_equal_start_and_end_allowed(self):
        self.session.events = [event(endDate='2030-09-02T12:00:00')]
        self.assertEqual(len(self.read().events), 1)

    def test_no_timezone_fields_or_dependencies(self):
        for model in (NeptunTeachingEvent, CalendarProvenance, CalendarRead):
            self.assertFalse(any('timezone' in f.name for f in fields(model)))
        for filename in ('companion/calendar_api.py', 'companion/calendar_controller.py'):
            source = Path(filename).read_text(encoding='utf-8')
            self.assertNotIn('zoneinfo', source)
            self.assertNotIn('tzdata', source)
            self.assertNotIn('astimezone', source)

    def test_identical_occurrences_collapse_but_different_dates_remain(self):
        self.session.events = [event(), event(), event(classInstanceId='next-occurrence',
            startDate='2030-09-03T12:00:00', endDate='2030-09-03T12:45:00')]
        result = self.read()
        self.assertEqual(len(result.events), 2)
        self.assertEqual(len({e.course_source_id for e in result.events}), 1)
        self.assertEqual(result.status, 'complete')

    def test_identity_scoped_to_training(self):
        self.session.trainings.append(training('second'))
        self.session.events.append(event(studentTrainingId='second', fromOtherTraining=True))
        self.assertEqual(len(self.read(training_ids=['second', 'training-synthetic']).events), 2)

    def test_overlapping_full_day_reads_preserve_occurrence_identity(self):
        self.session.events = [event(classInstanceId='overlap', startDate='2030-09-04T12:00:00',
                                     endDate='2030-09-04T12:45:00')]
        first = self.read().events[0]
        second = self.reader.read_classes(date(2030, 9, 4), date(2030, 9, 10)).events[0]
        self.assertEqual((first.training_source_id, first.source_event_id),
                         (second.training_source_id, second.source_event_id))
        self.assertEqual(first.start_local, second.start_local)

    def test_conflicting_identity_excludes_all_versions(self):
        self.session.events = [event(), event(rooms='Changed room'), event(), event(classInstanceId='unaffected')]
        result = self.read()
        self.assertEqual([e.source_event_id for e in result.events], ['unaffected'])
        self.assertEqual([d.code for d in result.diagnostics], ['conflicting_occurrence'])
        self.session.events.reverse()
        again = self.read(refresh=True)
        self.assertEqual([e.source_event_id for e in again.events], ['unaffected'])

    def test_sort_is_deterministic_and_uses_identity_tiebreak(self):
        self.session.events = [event(classInstanceId='z'), event(classInstanceId='a'),
            event(classInstanceId='early', startDate='2030-09-02T08:00:00', endDate='2030-09-02T09:00:00')]
        first = self.read()
        self.session.events.reverse()
        second = self.read(refresh=True)
        self.assertEqual([e.source_event_id for e in first.events], ['early', 'a', 'z'])
        self.assertEqual([e.source_event_id for e in first.events], [e.source_event_id for e in second.events])

    def test_no_catalogue_dependency_and_week_specific_extra(self):
        extra = event(classInstanceId='one-off', subjectId='not-in-catalogue', courseId='unknown-course',
                      startDate='2030-09-06T08:00:00', endDate='2030-09-06T10:15:00')
        self.session.events.append(extra)
        self.assertEqual(len(self.read().events), 2)
        self.session.events.pop()
        self.assertEqual(len(self.read(refresh=True).events), 1)
        self.assertTrue(all(c[0] in ('GetStudentTrainings', 'GetCalendarEvents') for c in self.session.calls))

    def test_extra_day_overfetch_clipped_and_diagnosed(self):
        self.session.events.append(event(classInstanceId='next-monday', startDate='2030-09-09T08:00:00', endDate='2030-09-09T09:00:00'))
        result = self.read()
        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.diagnostics[0].code, 'outside_requested_range')

    def test_unselected_training_excluded(self):
        self.session.events.append(event(classInstanceId='other', studentTrainingId='not-requested'))
        result = self.read()
        self.assertEqual(len(result.events), 1)
        self.assertEqual(result.diagnostics[0].code, 'unexpected_training')

    def test_malformed_rows_produce_partial_not_empty_success(self):
        self.session.events = [SECRET, None, event()]
        result = self.read()
        self.assertEqual((result.status, len(result.events)), ('partial', 1))
        self.assertEqual([d.row_index for d in result.diagnostics], [0, 1])
        self.assertNotIn(SECRET, repr(result))

    def test_auth_and_http_errors_fixed_and_closed(self):
        for status, code in ((401,'auth_required'), (403,'auth_required'), (500,'http'), (302,'redirect')):
            self.session.status = status
            self.assert_code(code, lambda: self.read(refresh=True))
            self.assertTrue(self.session.responses[-1].closed)

    def test_timeout_and_connection_failures_not_empty_success(self):
        for error, code in ((requests.Timeout(SECRET),'timeout'), (requests.ConnectionError(SECRET),'network'),
                            (RuntimeError(SECRET),'unavailable')):
            self.session.error = error
            self.assert_code(code, lambda: self.read(refresh=True))

    def test_cross_origin_or_redirect_history_rejected(self):
        self.session.url_override = 'https://other.invalid/login?secret=' + SECRET
        self.assert_code('redirect')
        self.session.url_override = None
        self.session.history = [object()]
        self.assert_code('redirect')

    def test_cache_hit_and_explicit_refresh(self):
        first = self.read()
        self.assertIs(first, self.read())
        self.assertEqual(len(self.session.calls), 2)
        self.assertIsNot(first, self.read(refresh=True))
        self.assertEqual(len(self.session.calls), 4)

    def test_cache_ttl_and_training_change(self):
        self.read()
        self.session.trainings = [training('replacement')]
        self.session.events = [event(studentTrainingId='replacement')]
        self.now += 61
        result = self.read()
        self.assertEqual(result.provenance.training_ids, ('replacement',))
        self.assertEqual(len(self.session.calls), 4)

    def test_training_list_refresh_invalidates_event_cache(self):
        self.read()
        self.reader.list_trainings(refresh=True)
        self.session.events = []
        self.assertEqual(self.read().events, ())

    def test_failed_refresh_evicts_previous_success(self):
        self.read()
        self.session.error = requests.Timeout(SECRET)
        self.assert_code('timeout', lambda: self.read(refresh=True))
        self.assert_code('timeout')
        self.session.error = None
        self.session.events = []
        self.assertEqual(self.read().events, ())

    def test_event_failure_after_training_success_evicts_result(self):
        self.read()
        original = self.session.get
        def fail_events(url, **kwargs):
            if url.endswith('/GetCalendarEvents'):
                raise requests.ConnectionError(SECRET)
            return original(url, **kwargs)
        self.session.get = fail_events
        self.assert_code('network', lambda: self.read(refresh=True))
        self.assert_code('network')

    def test_cache_capacity_is_bounded(self):
        self.session.events = []
        for i in range(CACHE_ENTRIES + 1):
            day = START + timedelta(days=i)
            self.reader.read_classes(day, day)
        self.assertEqual(len(self.reader._cache), CACHE_ENTRIES)
        calls = len(self.session.calls)
        self.reader.read_classes(START, START)
        self.assertGreater(len(self.session.calls), calls)

    def test_invalidate_rejects_cached_reads_without_network(self):
        self.read()
        self.reader.invalidate()
        count = len(self.session.calls)
        self.assert_code('cancelled')
        self.assert_code('cancelled', self.reader.list_trainings)
        self.assertEqual(len(self.session.calls), count)

    def test_training_rows_validated_and_conflicts_rejected(self):
        for rows in ([None], [training(active='true')], [training('')], [training(), training(active=False)]):
            self.session.trainings = rows
            self.assert_code('format', lambda: self.reader.list_trainings(refresh=True))

    def test_only_allowlisted_fields_exposed(self):
        self.session.events[0].update(raw=SECRET, accessToken=SECRET, headers=SECRET, cookies=SECRET, html=SECRET)
        result = self.read()
        self.assertNotIn(SECRET, repr(result))
        self.assertFalse(hasattr(result.events[0], 'raw'))
        self.assertFalse(hasattr(result, 'session'))


class CalendarControllerCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.modules = patch.dict(sys.modules, {'neptun_session': SimpleNamespace(BASE_URL='https://fixture.invalid/api')})
        self.modules.start()
        self.owner = SessionController()
        self.session = Session()
        self.owner._session = self.session
        self.controller = self.owner.calendar
        self.results = []
        self.controller.completed.connect(lambda *args: self.results.append(args))

    def tearDown(self):
        if self.session.gate:
            self.session.gate.set()
        self.owner.close()
        self.app.processEvents()
        self.modules.stop()

    def wait(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def start(self, **kwargs):
        return self.controller.read_classes(START, END, **kwargs)

    def test_lazy_owned_integration_and_no_unrelated_controllers(self):
        self.assertIs(self.owner.calendar, self.controller)
        self.assertIs(self.controller.parent(), self.owner)
        for attribute in ('_planner', '_catalogue', '_registration', 'keepalive'):
            self.assertFalse(hasattr(self.owner, attribute))

    def test_worker_reads_off_ui_thread_and_signals_no_session(self):
        self.start()
        self.wait(lambda: not self.controller.busy)
        self.assertTrue(all(thread != threading.get_ident() for _,_,thread in self.session.calls))
        self.assertIsInstance(self.results[0][1], CalendarRead)
        self.assertNotIn(SECRET, repr(self.results))

    def test_ui_remains_responsive_and_busy_request_not_duplicated(self):
        self.session.gate = threading.Event()
        self.start()
        self.wait(self.session.started.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        self.wait(lambda: bool(ticks))
        self.assertFalse(self.start())
        self.session.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(len(self.results), 1)

    def test_reset_during_read_discards_result_and_defers_close(self):
        self.session.gate = threading.Event()
        self.start()
        self.wait(self.session.started.is_set)
        self.owner.reset()
        self.assertFalse(self.session.closed)
        self.session.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertTrue(self.session.closed)
        self.assertEqual(self.results, [])
        self.assertIsNone(self.controller._reader)

    def test_replacement_after_reset_gets_new_training_and_generation(self):
        self.start()
        self.wait(lambda: not self.controller.busy)
        self.owner.reset()
        replacement = Session()
        replacement.trainings = [training('replacement')]
        replacement.events = [event(studentTrainingId='replacement')]
        self.owner._session = replacement
        self.start()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results[-1][1].provenance.training_ids, ('replacement',))
        self.assertEqual(self.results[-1][1].provenance.auth_generation, self.owner._generation)
        self.assertTrue(self.session.closed)

    def test_stale_auth_generation_dropped_even_without_invalidation_signal(self):
        self.session.gate = threading.Event()
        self.start()
        self.wait(self.session.started.is_set)
        self.owner._generation += 1
        self.session.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results, [])

    def test_session_identity_replacement_discards_old_worker(self):
        self.session.gate = threading.Event()
        self.start()
        self.wait(self.session.started.is_set)
        self.owner._session = Session()
        self.session.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results, [])
        self.session.close()

    def test_shared_session_access_serializes_other_operations(self):
        self.session.gate = threading.Event()
        self.start()
        self.wait(self.session.started.is_set)
        acquired = threading.Event()
        thread = threading.Thread(target=lambda: self.owner.session_access.call(lambda s: acquired.set()))
        thread.start()
        self.assertFalse(acquired.wait(.05))
        self.session.gate.set()
        self.wait(lambda: not self.controller.busy and acquired.is_set())
        thread.join()

    def test_training_context_invalidation_drops_inflight_result(self):
        self.session.gate = threading.Event()
        self.start()
        self.wait(self.session.started.is_set)
        self.controller.invalidate()
        self.session.gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results, [])

    def test_logout_during_busy_signal_does_not_publish_stale_result(self):
        self.controller.busy_changed.connect(lambda busy: self.owner.reset() if not busy else None)
        self.start()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.results, [])

    def test_auth_required_when_disconnected_without_creating_session(self):
        self.owner.reset()
        self.assertFalse(self.start())
        self.assertIsNone(self.results[-1][1])
        self.assertIn('Sign in again', self.results[-1][2])
        self.assertEqual(self.session.calls, [])

    def test_failure_signal_sanitized_and_no_successful_empty_result(self):
        self.session.error = requests.ConnectionError(SECRET)
        self.start()
        self.wait(lambda: not self.controller.busy)
        self.assertIsNone(self.results[0][1])
        self.assertTrue(self.results[0][2])
        self.assertNotIn(SECRET, repr(self.results))

    def test_explicit_refresh_bypasses_controller_cache(self):
        self.start()
        self.wait(lambda: not self.controller.busy)
        self.start()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(len(self.session.calls), 2)
        self.start(refresh=True)
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(len(self.session.calls), 4)

    def test_close_waits_and_discards_queued_success(self):
        self.start()
        self.controller.close()
        self.app.processEvents()
        self.assertEqual(self.results, [])
        self.assertFalse(self.controller.busy)
        self.assertFalse(self.start())

    def test_close_from_busy_signal_cannot_start_orphan_worker(self):
        self.controller.busy_changed.connect(lambda busy: self.controller.close() if busy else None)
        self.start()
        self.app.processEvents()
        self.assertFalse(self.controller.busy)
        self.assertEqual(self.results, [])
        self.assertFalse(self.start())


if __name__ == '__main__':
    unittest.main(verbosity=2)
