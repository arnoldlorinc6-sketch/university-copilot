"""Explicit synthetic Academic tests. No live login, credential files or writes."""
from copy import deepcopy
from dataclasses import asdict, replace, FrozenInstanceError
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from academic.bindings import BindingStore, BindingError, suggestions
from academic.models import subject, MoodleCandidate
from academic.service import AcademicService, classes_for, tasks_for
from academic import sources
from companion.academic_view import AcademicView
from companion.controller import SessionController
from companion.moodle_controller import MoodleSessionController, MoodleAuthState
from companion.calendar_api import CalendarReader
from calendar_reader_check import Session, Response, event, START, END
from moodle_acquisition.assignments import AssignmentReadResult, MoodleAssignment
from moodle_acquisition.auth import BASE

SECRET = 'SYNTHETIC_SECRET_NEVER_DISPLAY'


def assignment(course=42, cmid=71, **changes):
    item = MoodleAssignment(course, 'Anatomy I', cmid, 'assign', 'Weekly assignment',
        BASE + f'mod/assign/view.php?id={cmid}', True, True, 0,
        datetime.fromisoformat('2030-09-01T09:00:00+02:00'), datetime.fromisoformat('2030-09-08T23:59:00+02:00'))
    return replace(item, **changes)


class NeptunFixture(Session):
    def __init__(self):
        super().__init__()
        self.events = [event(name='Anatomy I'), event(classInstanceId='two', courseId='no-catalogue-course',
            startDate='2030-09-04T12:00:00', endDate='2030-09-04T12:45:00')]
        self.subject_rows = [dict(subjectId='subject-one', subjectName='Anatomy I', subjectCode='ANA1', courseId='course-one', courseCode='002', courseType='Elmélet'),
                             dict(subjectId='subject-two', subjectName='Chemistry II', subjectCode='CHE2', courseId='course-two', courseCode='15', timeTableInformation='')]
        self.fail_classes = False
        self.inventory_status = 200

    def get(self, url, **kwargs):
        endpoint = url.rsplit('/', 1)[-1]
        if endpoint in ('GetStudentTrainings', 'GetCalendarEvents'):
            if self.fail_classes:
                raise RuntimeError(SECRET)
            return super().get(url, **kwargs)
        self.calls.append((endpoint, deepcopy(kwargs), threading.get_ident()))
        if self.gate:
            self.started.set()
            self.gate.wait(3)
        if endpoint == 'GetTerms':
            data = [{'text':'2030/31/1', 'value':'term-current'}, {'text':'2029/30/1', 'value':'term-previous'}]
        elif endpoint == 'GetRegisteredCourses':
            data = self.subject_rows
        else:
            raise AssertionError('Unexpected source endpoint')
        return Response(url, {'data':deepcopy(data), 'notification':[]}, self.inventory_status if endpoint == 'GetRegisteredCourses' else 200)


class MoodleFixture:
    def __init__(self):
        self.base = BASE
        self.courses = [SimpleNamespace(id=42, name='Anatomy I'), SimpleNamespace(id=43, name='Chemistry II')]
        self.calls = []
        self.gate = None
        self.started = threading.Event()
        self.fail = False
        self.closed = False

    def list_courses(self):
        self.calls.append(threading.get_ident())
        self.started.set()
        if self.gate:
            self.gate.wait(3)
        if self.fail:
            raise RuntimeError(SECRET)
        return self.courses

    def close(self):
        self.closed = True


class BindingCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'bindings.json'
        self.store = BindingStore(self.path)
        self.subject = subject('subject-a', 'Anatomy I', '2030/31/1')
        self.course = MoodleCandidate(42, 'Anatomy I')

    def test_create_restart_update_remove(self):
        first = self.store.set(self.subject, self.course)
        loaded = BindingStore(self.path)
        self.assertEqual(loaded.get('2030/31/1', 'subject-a'), first)
        updated = loaded.set(self.subject, MoodleCandidate(43, 'Anatomy I English'))
        self.assertEqual((updated.binding_id, updated.created_at), (first.binding_id, first.created_at))
        self.assertEqual(updated.moodle_course_id, 43)
        loaded.remove('2030/31/1', 'subject-a')
        self.assertIsNone(BindingStore(self.path).get('2030/31/1', 'subject-a'))

    def test_term_separation_stable_neptun_anchor(self):
        a = self.store.set(self.subject, self.course)
        other = replace(self.subject, term_label='2031/32/1')
        self.store.set(other, MoodleCandidate(43, 'Next year'))
        self.assertEqual(self.store.get(self.subject.term_label, 'subject-a'), a)
        self.assertEqual(other.academic_subject_id, self.subject.academic_subject_id)

    def test_atomic_failure_preserves_disk_and_memory(self):
        old = self.store.set(self.subject, self.course)
        before = self.path.read_bytes()
        with patch('academic.bindings.os.replace', side_effect=OSError(SECRET)):
            with self.assertRaises(BindingError) as caught:
                self.store.set(self.subject, MoodleCandidate(43, 'Other'))
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.get(self.subject.term_label, 'subject-a'), old)
        self.assertEqual(list(self.path.parent.glob('*.tmp')), [])

    def test_failed_temporary_cleanup_keeps_sanitized_save_error(self):
        with patch('academic.bindings.os.replace', side_effect=OSError(SECRET)), \
             patch('academic.bindings.os.unlink', side_effect=OSError(SECRET)):
            with self.assertRaises(BindingError) as caught:
                self.store.set(self.subject, self.course)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertIsNone(self.store.get(self.subject.term_label, self.subject.neptun_subject_id))

    def test_whitelist_persistence_and_no_auth_material(self):
        self.store.set(self.subject, self.course)
        body = json.loads(self.path.read_text())
        self.assertEqual(set(body), {'version', 'bindings'})
        self.assertEqual(body['bindings'][0]['provenance'], 'user_confirmed')
        for bad in ('<html>secret</html>', 'sesskey=secret', 'SAMLResponse', 'Bearer secret', 'cookie secret'):
            with self.assertRaises(BindingError):
                self.store.set(self.subject, MoodleCandidate(43, bad))
        self.assertNotIn('session', self.path.read_text())

    def test_corrupt_or_extra_secret_fields_fail_without_overwrite(self):
        self.path.write_text('{"version":1,"bindings":[],"token":"' + SECRET + '"}')
        before = self.path.read_bytes()
        with self.assertRaises(BindingError) as caught:
            BindingStore(self.path)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertEqual(self.path.read_bytes(), before)

    def test_unique_normalized_suggestion_requires_confirmation(self):
        choices = (MoodleCandidate(42, '  ANATOMY   I. '),)
        self.assertEqual(suggestions('Anatomy I', choices), choices)
        self.assertFalse(self.path.exists())

    def test_meaningful_qualifiers_preserved(self):
        for name in ('Anatomy II', 'Anatomy I English', 'Anatomy I 2030/31', 'Anatomy I Practice'):
            self.assertEqual(suggestions('Anatomy I', (MoodleCandidate(42, name),)), ())

    def test_ambiguous_exact_matches_are_alternatives_not_bindings(self):
        courses = (MoodleCandidate(42, 'Anatomy I'), MoodleCandidate(43, 'Anatomy I.'))
        self.assertEqual(len(suggestions('Anatomy I', courses)), 2)
        self.assertFalse(self.path.exists())

    def test_no_match_remains_manual(self):
        self.assertEqual(suggestions('Chemistry', (self.course,)), ())


class AcademicCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'bindings.json'
        self.modules = patch.dict(sys.modules, {'neptun_session':SimpleNamespace(BASE_URL='https://fixture.invalid/api')})
        self.modules.start()
        self.net = patch('requests.Session', side_effect=AssertionError('No session creation'))
        self.net.start()
        self.neptun, self.moodle = SessionController(), MoodleSessionController()
        self.ns, self.ms = NeptunFixture(), MoodleFixture()
        self.neptun._session = self.ns
        self.moodle._client = self.ms
        self.moodle._state = MoodleAuthState('connected')
        self.task_calls = []
        self.task_gate = None
        self.task_started = threading.Event()
        self.task_result = AssignmentReadResult((assignment(),), course_ids=(42,))
        def read(reader, course_ids, **kwargs):
            self.task_calls.append((course_ids, threading.get_ident()))
            self.task_started.set()
            if self.task_gate:
                self.task_gate.wait(3)
            return self.task_result
        self.assignment_patch = patch('moodle_acquisition.assignments.AssignmentReader.read', read)
        self.assignment_patch.start()
        self.service = AcademicService(self.neptun, self.moodle, store=BindingStore(self.path))
        self.service.week = START

    def tearDown(self):
        for gate in (self.ns.gate, self.ms.gate, self.task_gate):
            if gate:
                gate.set()
        self.service.close()
        self.neptun.close()
        self.moodle.finish_shutdown()
        self.app.processEvents()
        self.assignment_patch.stop()
        self.net.stop()
        self.modules.stop()
        self.tmp.cleanup()

    def wait(self, predicate):
        deadline = time.monotonic() + 6
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def loaded(self):
        self.service.activate()
        self.wait(lambda: self.service.subject_status.status in ('complete','partial') and self.service.course_status.status == 'complete'
                  and self.service.classes.status in ('complete','partial'))

    def bind(self, course=42):
        self.loaded()
        self.service.set_binding(course)
        self.wait(lambda: self.service.tasks.status != 'loading')

    def view(self):
        view = AcademicView()
        view.bind(self.service)
        self.addCleanup(view.close)
        return view

    def test_subject_normalization_anchor_and_dedup(self):
        self.ns.subject_rows.append(dict(self.ns.subject_rows[0]))
        self.loaded()
        self.assertEqual(len(self.service.subjects), 2)
        self.assertEqual(self.service.selected.academic_subject_id, 'neptun:subject-one')
        self.assertEqual(self.service.selected.term_label, '2030/31/1')
        with self.assertRaises(FrozenInstanceError):
            self.service.selected.display_name = 'changed'

    def test_registered_inventory_needs_no_catalogue_registration_flag(self):
        self.ns.subject_rows.append(dict(subjectId='another', subjectName='Another registered subject', courseId='another-course'))
        self.loaded()
        self.assertEqual(len(self.service.subjects), 3)
        self.assertEqual(self.service.subject_status.status, 'complete')
        self.assertFalse({'SchedulableSubjects','Curriculum','GetSubjectsCourses'} & {c[0] for c in self.ns.calls})

    def test_conflicting_subjects_not_guessed(self):
        self.ns.subject_rows.append(dict(self.ns.subject_rows[0], subjectName='Conflicting title', courseId='other-course'))
        self.loaded()
        self.assertEqual(len(self.service.subjects), 2)
        conflicted = next(s for s in self.service.subjects if s.neptun_subject_id == 'subject-one')
        self.assertIn('conflicting_subject_metadata', conflicted.diagnostics)
        self.assertEqual(self.service.subject_status.status, 'partial')

    def test_term_switch_separates_bindings(self):
        self.ms.courses.append(SimpleNamespace(id=44,name='Anatomy I'))  # Explicit ambiguity keeps this a manual-binding case.
        self.bind()
        self.service.choose_term('2029/30/1')
        self.wait(lambda: self.service.subject_status.status == 'complete' and self.service.term == '2029/30/1')
        self.assertIsNone(self.service.get_binding())
        self.assertIsNotNone(BindingStore(self.path).get('2030/31/1', 'subject-one'))

    def test_course_discovery_is_sanitized_immutable_and_off_thread(self):
        self.loaded()
        self.assertTrue(all(t != threading.get_ident() for t in self.ms.calls))
        self.assertEqual(self.service.courses[0], MoodleCandidate(42,'Anatomy I'))
        self.assertFalse(hasattr(self.service.courses[0], 'session'))

    def test_real_moodle_client_list_contract_reaches_candidates(self):
        from moodle_acquisition.client import MoodleClient
        client = MoodleClient(SimpleNamespace(close=lambda: None))
        self.moodle._client = client
        html = '<a href="course/view.php?id=42">Anatomy I</a><a href="course/view.php?id=43">Chemistry II</a>'
        with patch.object(client, 'html', return_value=html):
            self.assertIsInstance(client.list_courses(), list)
            self.loaded()
        self.assertEqual(self.service.courses, (MoodleCandidate(42,'Anatomy I'), MoodleCandidate(43,'Chemistry II')))
        self.assertIsInstance(self.ms.courses, list)

    def test_all_registered_subjects_render_without_catalogue_page_limit(self):
        self.ns.subject_rows.extend(dict(subjectId=f'new-{i}',subjectName=f'Subject {i:03}',courseId=f'course-{i}') for i in range(70))
        view = self.view()
        self.loaded()
        self.assertEqual(len(self.service.subjects),72)
        self.assertEqual(view.subjects.count(),72)
        calls = [c for c in self.ns.calls if c[0] == 'GetRegisteredCourses']
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0][1]['params'],{'request.termId':'term-current','sortAndPage.subjectName':'asc'})

    def test_course_grouping_calendar_join_without_timetable_synthesis(self):
        self.ns.subject_rows.append(dict(self.ns.subject_rows[0],courseId='practice',courseCode='15',courseType='Gyakorlat',timeTableInformation='Every Friday 09:00-12:00'))
        self.loaded()
        selected = self.service.selected
        self.assertEqual(len(self.service.subjects),2)
        self.assertEqual(len(selected.registered_courses),2)
        self.assertIn(self.service.classes.items[0].course_source_id,{c.course_id for c in selected.registered_courses})
        self.assertEqual(len(self.service.classes.items),2)
        self.assertNotIn('practice',{c.course_source_id for c in self.service.classes.items})

    def test_empty_registered_inventory_is_success_and_keeps_moodle_candidates(self):
        self.ns.subject_rows = []
        self.service.activate()
        self.wait(lambda: self.service.subject_status.status == 'complete' and self.service.course_status.status == 'complete')
        self.assertEqual(self.service.subjects,())
        self.assertIn('No registered subjects',self.service.subject_status.message)
        self.assertEqual(len(self.service.courses),2)

    def test_inventory_failure_preserves_loaded_independent_tasks(self):
        self.bind()
        before = self.service.tasks
        self.ns.inventory_status = 401
        self.service.refresh_subjects()
        self.wait(lambda: self.service.subject_status.status == 'error')
        self.assertIn('sign-in',self.service.subject_status.message)
        self.assertEqual(self.service.tasks,before)
        self.assertEqual(len(self.service.subjects),2)

    def test_old_matching_binding_survives_inventory_source_change(self):
        self.ms.courses[1].name='Chemistry II manual choice'
        old = self.service._store.set(subject('subject-one','Old catalogue name','2030/31/1'),MoodleCandidate(42,'Anatomy I'))
        before = self.path.read_bytes()
        self.loaded()
        self.wait(lambda: self.service.tasks.status == 'complete')
        self.assertEqual(self.service.get_binding(),old)
        self.assertEqual(self.path.read_bytes(),before)
        self.assertEqual(self.service.unavailable_bindings,())

    def test_stale_equivalent_binding_migrates_to_live_subject_id(self):
        self.ms.courses[1].name='Chemistry II manual choice'
        old = self.service._store.set(subject('old-id','Anatomy I','2030/31/1'),MoodleCandidate(42,'Anatomy I'))
        self.loaded()
        migrated=BindingStore(self.path).get('2030/31/1','subject-one')
        self.assertIsNone(BindingStore(self.path).get('2030/31/1','old-id'))
        self.assertEqual((migrated.binding_id,migrated.moodle_course_id,migrated.provenance),
                         (old.binding_id,42,'user_confirmed'))
        self.assertEqual(self.service.get_binding(),migrated)
        self.assertEqual(self.service.unavailable_bindings,())

    def test_partial_inventory_does_not_claim_binding_definitely_unavailable(self):
        self.service._store.set(subject('old-id','Old subject','2030/31/1'),MoodleCandidate(42,'Anatomy I'))
        self.ns.subject_rows.append({'subjectId':'old-id'})
        self.loaded()
        self.assertEqual(self.service.unavailable_bindings[0].binding_status,'unverified')
        self.assertEqual(self.service.subject_status.status,'partial')

    def test_course_failure_does_not_prevent_classes(self):
        self.ms.fail = True
        self.service.activate()
        self.wait(lambda: self.service.classes.status == 'complete' and self.service.course_status.status == 'error')
        self.assertEqual(len(self.service.classes.items), 2)
        self.assertNotIn(SECRET, self.service.course_status.message)

    def test_empty_terms_finishes_with_retry_state(self):
        with patch('academic.sources.list_terms', return_value=()):
            self.service.activate()
            self.wait(lambda: self.service.subject_status.status != 'loading')
        self.assertEqual(self.service.subject_status.status, 'error')
        self.assertIn('no available terms', self.service.subject_status.message)

    def test_rejected_course_read_does_not_strand_loading_or_clear_tasks(self):
        self.bind()
        before = self.service.tasks
        with patch.object(self.moodle, 'read_courses', return_value=False):
            self.service.refresh_courses()
        self.assertEqual(self.service.course_status.status, 'error')
        self.assertEqual(self.service.tasks, before)

    def test_queued_worker_callback_after_close_is_ignored(self):
        errors = []
        self.service.refresh_subjects()
        worker = self.service._workers['terms']
        self.assertTrue(worker.wait(3000))
        with patch.object(sys, 'excepthook', side_effect=lambda *args: errors.append(args)):
            self.service.close()
            self.app.processEvents()
        self.assertEqual(errors, [])
        self.assertEqual(self.service.subjects, ())

    def test_stale_binding_retained_and_never_remapped(self):
        self.bind()
        saved = self.service.get_binding()
        self.ms.courses = [SimpleNamespace(id=43, name='Anatomy I')]
        calls = len(self.task_calls)
        self.service.refresh_courses()
        self.wait(lambda: self.service.binding_status() == 'unavailable')
        self.assertEqual(self.service.get_binding(), saved)
        self.assertEqual(self.service.tasks.status, 'unavailable')
        self.assertEqual(len(self.task_calls), calls)

    def test_suggestions_do_not_create_file(self):
        self.ms.courses=[SimpleNamespace(id=42,name='Anatomy I'),SimpleNamespace(id=43,name='Anatomy I (alternate)')]
        self.loaded()
        self.assertEqual(self.service.suggest_bindings(), (MoodleCandidate(42,'Anatomy I'),MoodleCandidate(43,'Anatomy I (alternate)')))
        self.assertFalse(self.path.exists())

    def test_manual_binding_change_remove_and_restart(self):
        self.bind()
        self.assertEqual(BindingStore(self.path).get('2030/31/1','subject-one').moodle_course_id, 42)
        self.service.set_binding(43)
        self.wait(lambda: self.service.tasks.status != 'loading')
        self.assertEqual(self.service.get_binding().moodle_course_id, 43)
        self.service.remove_binding()
        self.assertEqual(self.service.tasks.status, 'unbound')
        self.assertIsNone(BindingStore(self.path).get('2030/31/1','subject-one'))

    def test_class_join_uses_subject_id_and_calendar_only(self):
        self.loaded()
        self.assertEqual(len(self.service.classes.items), 2)
        self.assertIn('no-catalogue-course', [c.course_source_id for c in self.service.classes.items])
        self.service.select_subject('subject-two')
        self.wait(lambda: self.service.classes.status == 'complete')
        self.assertEqual(self.service.classes.items, ())
        self.assertEqual(self.service.classes.message, 'No classes in this date window.')
        self.assertNotIn('GetSubjectsCourses', [c[0] for c in self.ns.calls])

    def test_distinct_occurrences_and_order_preserved(self):
        self.ns.events.reverse()
        self.loaded()
        rows = self.service.classes.items
        self.assertEqual([r.source_event_id for r in rows], ['occurrence-one','two'])

    def test_unbound_never_fetches_tasks_but_shows_classes(self):
        self.ms.courses[0].name='Anatomy I manual choice'
        self.loaded()
        self.assertEqual(self.service.tasks.status, 'unbound')
        self.assertEqual(self.task_calls, [])
        self.assertEqual(len(self.service.classes.items), 2)

    def test_bound_tasks_correct_course_and_dates_preserved(self):
        self.bind()
        self.assertEqual(self.task_calls[-1][0], (42,))
        task = self.service.tasks.items[0]
        original = self.task_result.assignments[0]
        self.assertEqual((task.opens_at,task.due_at), (original.opens_at,original.due_at))
        self.assertEqual(task.academic_subject_id, 'neptun:subject-one')
        self.assertNotEqual(self.task_calls[-1][1], threading.get_ident())

    def test_partial_empty_is_not_no_tasks(self):
        self.task_result = AssignmentReadResult(status='partial', diagnostics=('read_failed',))
        self.bind()
        self.assertEqual(self.service.tasks.status, 'partial')
        self.assertIn('incomplete', self.service.tasks.message)
        self.assertNotIn('No assignments', self.service.tasks.message)

    def test_complete_empty_is_explicit(self):
        self.task_result = AssignmentReadResult()
        self.bind()
        self.assertEqual(self.service.tasks.status, 'complete')
        self.assertEqual(self.service.tasks.message, 'No assignments returned by Moodle.')

    def test_conflicting_tasks_and_wrong_course_do_not_leak(self):
        self.task_result = AssignmentReadResult((assignment(), assignment(title='Other title'), assignment(course=43,cmid=72)))
        self.bind()
        self.assertEqual(self.service.tasks.status, 'partial')
        self.assertEqual(self.service.tasks.items, ())

    def test_unsafe_task_link_rejected(self):
        self.task_result = AssignmentReadResult((assignment(url='https://other.invalid/?sesskey=secret'),))
        self.bind()
        self.assertEqual(self.service.tasks.items, ())
        self.assertEqual(self.service.tasks.status,'partial')

    def test_neptun_failure_does_not_hide_tasks(self):
        self.bind()
        before = self.service.tasks
        self.ns.fail_classes = True
        self.service.read_classes(refresh=True)
        self.wait(lambda: self.service.classes.status == 'error')
        self.assertEqual(self.service.tasks, before)
        self.assertNotIn(SECRET, self.service.classes.message)

    def test_moodle_failure_does_not_hide_classes(self):
        self.bind()
        before = self.service.classes
        self.task_result = AssignmentReadResult(status='partial', diagnostics=('read_failed',))
        self.service.read_tasks()
        self.wait(lambda: self.service.tasks.status == 'partial')
        self.assertEqual(self.service.classes, before)

    def test_neptun_logout_keeps_independent_tasks(self):
        self.bind()
        before = self.service.tasks
        self.neptun.reset()
        self.assertEqual(self.service.classes.status, 'error')
        self.assertEqual(self.service.classes.items, ())
        self.assertEqual(self.service.tasks, before)

    def test_moodle_logout_invalidates_tasks_not_classes(self):
        self.bind()
        before = self.service.classes
        self.moodle.reset()
        self.assertEqual(self.service.tasks.status, 'error')
        self.assertEqual(self.service.tasks.items, ())
        self.assertEqual(self.service.classes, before)

    def test_late_class_selection_result_discarded(self):
        self.loaded()
        self.ns.gate = threading.Event()
        self.ns.started.clear()
        self.service.read_classes(refresh=True)
        self.wait(self.ns.started.is_set)
        self.service.select_subject('subject-two')
        self.ns.gate.set()
        self.wait(lambda: self.service.classes.status == 'complete')
        self.assertEqual(self.service.classes.items, ())

    def test_neptun_logout_discards_blocked_read(self):
        self.loaded()
        self.ns.gate = threading.Event()
        self.ns.started.clear()
        self.service.read_classes(refresh=True)
        self.wait(self.ns.started.is_set)
        self.neptun.reset()
        self.ns.gate.set()
        self.wait(lambda: not self.service._workers)
        self.assertEqual(self.service.classes.items, ())
        self.assertEqual(self.service.classes.status, 'error')

    def test_late_task_after_binding_remove_discarded(self):
        self.loaded()
        self.task_gate = threading.Event()
        self.service.set_binding(42)
        self.wait(self.task_started.is_set)
        self.service.remove_binding()
        self.task_gate.set()
        self.wait(lambda: not self.moodle.busy and self.service._moodle_pending is None)
        self.assertEqual(self.service.tasks.status, 'unbound')
        self.assertEqual(self.service.tasks.items, ())

    def test_moodle_logout_discards_blocked_tasks(self):
        self.loaded()
        self.task_gate = threading.Event()
        self.service.set_binding(42)
        self.wait(self.task_started.is_set)
        self.moodle.reset()
        self.task_gate.set()
        self.wait(lambda: not self.moodle.busy)
        self.assertEqual(self.service.tasks.status, 'error')
        self.assertEqual(self.service.tasks.items, ())

    def test_inspector_read_is_not_consumed_by_academic(self):
        self.ms.courses[0].name='Anatomy I manual choice'
        self.loaded()
        self.moodle.read_assignments((42,))
        self.wait(lambda: not self.moodle.busy)
        self.assertEqual(self.service.tasks.status, 'unbound')

    def test_academic_read_does_not_emit_inspector_result(self):
        results = []
        self.moodle.assignments_ready.connect(results.append)
        self.bind()
        self.assertEqual(results, [])

    def test_external_cancellation_does_not_strand_academic(self):
        self.loaded()
        self.task_gate = threading.Event()
        self.service.set_binding(42)
        self.wait(self.task_started.is_set)
        self.moodle.cancel_assignment_read()
        self.task_gate.set()
        self.wait(lambda: self.service.tasks.status == 'error')
        self.assertIsNone(self.service._moodle_pending)

    def test_ui_selected_subject_classes_and_empty_window(self):
        view = self.view()
        self.loaded()
        self.assertEqual(view.classes.rowCount(), 2)
        self.assertEqual(view.heading.text(), 'Anatomy I')
        view.subjects.setCurrentRow(1)
        self.wait(lambda: self.service.classes.status == 'complete')
        self.assertEqual(view.heading.text(), 'Chemistry II')
        self.assertEqual(view.classes.rowCount(), 0)
        self.assertIn('date window', view.class_status.text())

    def test_ui_class_task_space_toggles_and_type_colors(self):
        self.ns.events[0]['courseType'] = 'Előadás'
        self.ns.events[1]['courseType'] = 'Gyakorlat'
        view = self.view()
        self.loaded()
        self.assertGreaterEqual(view.classes.minimumHeight(), 220)
        self.assertGreaterEqual(view.tasks.minimumHeight(), 220)
        lecture = view.classes.item(0, 0).background().color()
        seminar = view.classes.item(1, 0).background().color()
        self.assertGreater(lecture.green(), lecture.blue())
        self.assertGreater(seminar.blue(), seminar.green())
        self.assertLess(lecture.alpha(), 255)
        self.assertLess(seminar.alpha(), 255)
        view.class_toggle.click()
        self.assertTrue(view.classes.isHidden())
        self.assertTrue(view.class_status.isHidden())
        self.assertEqual(view.class_toggle.text(), 'ˇ')
        view.class_toggle.click()
        self.assertFalse(view.classes.isHidden())
        self.assertEqual(view.class_toggle.text(), '^')
        view.task_toggle.click()
        self.assertTrue(view.tasks.isHidden())
        self.assertTrue(view.task_status.isHidden())
        self.assertEqual(view.task_toggle.text(), 'ˇ')

    def test_ui_binding_confirmation_and_remove(self):
        self.ms.courses=[SimpleNamespace(id=42,name='Anatomy I'),SimpleNamespace(id=43,name='Anatomy I (alternate)')]
        view = self.view()
        self.loaded()
        self.assertFalse(self.path.exists())
        self.assertIn('Suggested', view.candidates.itemText(1))
        view.candidates.setCurrentIndex(1)
        view.confirm.click()
        self.wait(lambda: self.service.tasks.status == 'complete')
        self.assertEqual(view.tasks.rowCount(), 1)
        view.remove.click()
        self.assertEqual(view.tasks.rowCount(), 0)
        self.assertIn('Connect', view.task_status.text())

    def test_ui_responsive_and_section_loading_independent(self):
        self.loaded()
        view = self.view()
        self.task_gate = threading.Event()
        self.service.set_binding(42)
        self.wait(self.task_started.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        self.wait(lambda: bool(ticks))
        self.assertEqual(view.classes.rowCount(), 2)
        self.assertIn('Loading', view.task_status.text())
        self.task_gate.set()
        self.wait(lambda: self.service.tasks.status == 'complete')

    def test_persisted_binding_restored_by_new_service(self):
        self.bind()
        self.service.close()
        replacement = AcademicService(self.neptun,self.moodle,store=BindingStore(self.path))
        replacement.week = START
        replacement.activate()
        self.wait(lambda: replacement.tasks.status == 'complete')
        self.assertEqual(replacement.get_binding().moodle_course_id, 42)
        replacement.close()

    def test_no_raw_source_objects_in_view_state_or_store(self):
        self.bind()
        for value in (self.service.subjects, self.service.courses, self.service.classes, self.service.tasks):
            self.assertNotIn(SECRET, repr(value))
            self.assertNotIn('Session object', repr(value))
        body = self.path.read_text()
        for word in ('Authorization','sesskey','cookie','SAMLResponse','raw','<html>'):
            self.assertNotIn(word, body)

    def test_only_expected_read_endpoints_and_no_class_instance_lookup(self):
        self.bind()
        self.assertTrue({c[0] for c in self.ns.calls} <= {'GetTerms','GetRegisteredCourses','GetStudentTrainings','GetCalendarEvents'})
        self.assertFalse(hasattr(self.ns, 'post'))

    def test_fourth_tab_and_three_surfaces(self):
        from companion.window import MainWindow
        from companion.browser_view import QWebEngineView
        with patch.object(QWebEngineView,'load'):
            window = MainWindow()
        self.assertEqual([window.tabs.tabText(i) for i in range(4)], ['Keepalive','Plan','Register','Academic'])
        self.assertEqual(window.pages.count(),3)
        self.assertIs(window.tabs.widget(3), window.academic)
        window.update_connection(self.neptun.state)
        self.assertEqual(window.tabs.tabText(0),'Keepalive')
        window.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
