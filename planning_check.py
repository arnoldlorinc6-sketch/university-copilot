"""Explicit offline tests. Synthetic GET-only fixtures; no dotenv or live calls."""
import asyncio
import json
import os
import sys
import threading
import time
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch, Mock

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication
from companion.controller import SessionController
from companion.register_view import RegisterView
from companion.plan_view import PlanView
from companion.session_access import SessionAccess
from planner.context import ContextStore, resolve_context, context_from_text
from planner.models import Context, SubjectFact, CourseFact, Preferences, EvaluationRequest
from planner.engine import normalize_meetings, eligible, evaluate
from planner.service import PlanningSession
from planner.runtime import build_tools


def course(code='15/1', kind='Gyakorlat', day=2, start='09:00', end='10:00', ref='a', signed=False):
    meetings, unknown = normalize_meetings([dict(dayOfWeek=day, startTime=start, endTime=end)])
    return CourseFact(reference=f'{ref}/{kind}/{code}', subject_reference=ref, code=code, kind=kind,
                      times=(f'{day} {start}–{end}',), meetings=meetings, time_unknown=unknown, signed=signed)


def subject(ref='a', registered=False):
    return SubjectFact(reference=ref, title='Subject ' + ref, code=ref.upper(), category='Mintatantervi',
                       semester='1', mandatory=True, registered=registered)


class Fixture:
    def __init__(self):
        self.calls = []
        self.closed = False
        self.gate = None
        self.started = threading.Event()
        self.subjects = [dict(id='private-a', title='Subject A', code='A', termId='private-term',
                             curriculumTemplateId=None, curriculumTemplateLineId=None, isRegistered=False, type='Kötelező')]
        self.courses = [dict(subjectId='private-a', code=code, type=kind, isSigned=False,
            maxLimit=20, registeredStudentsCount=10, tutorName='Fixture teacher', classInstanceInfos=[dict(
                dayOfWeek=day, startTime='09:00', endTime='10:00')])
            for code, kind, day in [('002', 'Elmélet', 1), ('15/1', 'Gyakorlat', 2), ('15/2', 'Gyakorlat', 3)]]

    def get(self, url, **kwargs):
        endpoint = url.rsplit('/', 1)[-1]
        self.calls.append((endpoint, kwargs.get('params'), threading.get_ident()))
        self.started.set()
        if self.gate:
            self.gate.wait(5)
        data = {'Terms': [dict(value=70634, text='2026/27/1'), dict(value=70635, text='2026/27/2')],
                'SchedulableSubjects': self.subjects, 'GetSubjectsCourses': self.courses,
                'Curriculum': [dict(value=123, text='Curriculum A')]}[endpoint]
        return SimpleNamespace(status_code=200, json=lambda: {'data': deepcopy(data)})

    def close(self):
        self.closed = True


class PlanningCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from companion.ai import AIAvailability
        provider_state = patch('companion.ai.availability._detect_registry',
                               return_value=AIAvailability.for_testing(chatgpt=True).registry)
        provider_state.start()
        self.addCleanup(provider_state.stop)
        model_setting = patch('planner.runtime.configured_plan_model', return_value='gpt-5.5')
        model_setting.start()
        self.addCleanup(model_setting.stop)
        execution = patch('companion.ai.execution.ExecutionSession')
        execution_factory = execution.start()
        from agents.models.interface import Model
        execution_factory.return_value.plan_model.return_value = Mock(spec=Model)
        self.addCleanup(execution.stop)
        compatibility = patch.dict(os.environ, {
            'UNIVERSITY_COPILOT_BUILD_MODE': 'development',
            'UNIVERSITY_COPILOT_ALLOW_DIRECT_REASONING': '1',
            'UNIVERSITY_COPILOT_PLAN_PROVIDER': 'legacy_api'})
        compatibility.start()
        self.addCleanup(compatibility.stop)
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fixture = Fixture()
        previous = sys.modules.get('neptun_session')
        sys.modules['neptun_session'] = SimpleNamespace(BASE_URL='https://fixture.invalid/api')
        def restore_module():
            if previous is None:
                sys.modules.pop('neptun_session', None)
            else:
                sys.modules['neptun_session'] = previous
        self.addCleanup(restore_module)
        self.session = PlanningSession(SessionAccess(self.fixture), threading.Event(),
                                       ContextStore(Path(self.tmp.name) / 'context.json'))
        self.context = Context(term='2026/27/1', term_id=70634, semester=1, group=15)

    def ready(self):
        self.session.confirm_context('2026/27/1', 1, 15)
        return next(iter(self.session.reader.subjects))

    def result(self, subjects=None, courses=None, fixed=(), preferences=None, limit=5000):
        return evaluate(self.context, subjects or [subject()], courses or {'a': (course(),)}, fixed,
            EvaluationRequest(subject_references=['a'], preferences=preferences or Preferences()),
            coverage='Test scope', limit=limit)

    def wait(self, predicate):
        deadline = time.monotonic() + 7
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def test_gate_missing_ambiguous_invalid_and_term_specific_groups(self):
        for message in ['first semester', '2026/27/1', '2026/27/1 semester 1',
                        '2026/27/1 semester 1 group 0', '2026/27/1 semester 1 group 25',
                        '2026/27/1 semester 1 group -1', '2026/27/1 semester 1 group 1.5',
                        '2026/27/1 or 2026/27/2 semester 1 group 15']:
            self.session.draft = {}
            self.assertTrue(self.session.prepare_message(message), message)
        self.assertFalse(any(c[0] == 'SchedulableSubjects' for c in self.fixture.calls))
        self.assertFalse(self.session.prepare_message('2026/27/1 semester 1 group 15'))
        self.assertEqual(self.session.context.group, 15)
        self.assertTrue(self.session.prepare_message('group 15 or group 16'))
        self.session.draft = {}
        self.assertFalse(self.session.prepare_message('2026/27/1 semester 1'))  # previously confirmed for this term
        self.assertTrue(self.session.prepare_message('2026/27/2 semester 1'))
        self.assertIsNone(self.session.context)

    def test_duplicate_live_term_label_rejected(self):
        terms = [dict(label='2026/27/1', term_id=1), dict(label='2026/27/1', term_id=2)]
        with self.assertRaises(ValueError):
            resolve_context('2026/27/1', 1, 15, terms)

    def test_mandatory_query_and_no_eager_courses_or_private_ids(self):
        self.ready()
        self.assertEqual([c[0] for c in self.fixture.calls], ['Terms', 'SchedulableSubjects'])
        params = self.fixture.calls[-1][1]
        self.assertEqual((params['request.subjectType'], params['request.termId'], params['request.suggestedTermNumber']), (1, 70634, 1))
        self.assertNotIn('request.curriculumTemplateId', params)
        output = self.session.get_mandatory_subjects(70634, 1)
        self.assertNotIn('private-', json.dumps(output))
        with self.assertRaises(ValueError):
            self.session.get_mandatory_subjects(70635, 1)

    def test_numeric_lecture_and_practice_group_rules(self):
        for code in ('1', '01', '001'):
            self.assertTrue(eligible(course(code, 'Elmélet'), 12))
            self.assertFalse(eligible(course(code, 'Elmélet'), 15))
        for code in ('15/1', '15/2', '015/10'):
            self.assertTrue(eligible(course(code), 15))
        for code in ('14/15', '150/1', 'x15/1', '1/15'):
            self.assertFalse(eligible(course(code), 15))
        self.assertFalse(eligible(course('2/1', 'Elmélet'), 15))

    def test_no_eligible_course_and_multiple_practices(self):
        result = self.result(courses={'a': (course('14/1'),)})
        self.assertFalse(result.candidates[0].complete)
        self.assertFalse(result.candidates[0].courses)
        self.assertIn('group 15', ' '.join(result.explanations))
        result = self.result(courses={'a': (course('15/1'), course('15/2', day=3))})
        self.assertEqual(len(result.candidates), 2)

    def test_unknown_partial_invalid_times_and_overlap(self):
        invalid = course(start='10:00', end='09:00')
        result = self.result(courses={'a': (invalid,)})
        self.assertFalse(result.candidates[0].verified)
        self.assertTrue(result.candidates[0].unknowns)
        meetings, unknown = normalize_meetings([dict(dayOfWeek=2, startTime='09:00', endTime='10:00'), {}])
        self.assertEqual(len(meetings), 1)
        self.assertTrue(unknown)
        result = self.result(subjects=[subject(), subject('b')],
                             courses={'a': (course(),), 'b': (course(ref='b'),)})
        self.assertFalse(result.candidates[0].verified)
        self.assertFalse(result.candidates[0].courses)
        result = self.result(subjects=[subject(), subject('b')], courses={
            'a': (course(),), 'b': (course(ref='b', start='10:00', end='11:00'),)})
        self.assertEqual(len(result.candidates), 1)

    def test_registered_fixed_excluded_and_conflicts_checked(self):
        fixed = course(ref='b', signed=True)
        result = self.result(subjects=[subject(), subject('b', True)],
                             courses={'a': (course(),), 'b': (fixed,)}, fixed=(fixed,))
        self.assertFalse(result.candidates[0].verified)
        self.assertEqual(result.candidates[0].fixed, (fixed,))
        result = self.result(subjects=[subject(), subject('b', True)],
            courses={'a': (course(day=3),), 'b': (fixed,)}, fixed=(fixed,))
        self.assertEqual([c.subject_reference for c in result.candidates[0].courses], ['a'])
        self.assertEqual(result.candidates[0].fixed, (fixed,))

    def test_unknown_other_types_require_explicit_handling_but_do_not_block_layout(self):
        result = self.result(courses={'a': (course('X', 'Other type'),)})
        self.assertFalse(result.candidates[0].complete)
        self.assertIn('explicit user choice', ' '.join(result.explanations))
        self.assertNotIn('group 15', ' '.join(result.explanations))

    def test_fixed_unknown_time_reported_even_when_group_rule_fails(self):
        fixed = course(ref='b', start='unavailable', signed=True)
        result = self.result(courses={'a': (course('14/1'),)}, fixed=(fixed,))
        self.assertFalse(result.candidates[0].verified)
        self.assertEqual(result.candidates[0].fixed, (fixed,))
        self.assertIn('no eligible course for group 15', ' '.join(result.explanations))
        self.assertIn('Felvéve', ' '.join(result.explanations))
        self.assertIn('time unavailable', ' '.join(result.explanations))

    def test_truncation_and_transparent_preference_scoring(self):
        courses = {'a': (course(start='08:00', end='09:00'), course('15/2', start='10:00', end='11:00'))}
        result = self.result(courses=courses, preferences=Preferences(earliest_start=540))
        self.assertEqual(result.candidates[0].courses[0].code, '15/2')
        self.assertEqual(result.candidates[1].early_minutes, 60)
        bounded = self.result(courses=courses, limit=1)
        self.assertTrue(bounded.truncated)
        self.assertEqual(bounded.visited, 1)

    def test_ambiguous_subject_name_requires_exact_user_code(self):
        self.ready()
        self.fixture.subjects.append(dict(self.fixture.subjects[0], id='private-b', code='B'))
        self.session.user_messages = ['Find Subject A']
        result = self.session.search_subjects(70634, 1, 'Subject A', 1)
        self.assertEqual(result['state'], 'ambiguous_choose_subject_code')
        self.assertEqual(len(result['subjects']), 2)
        with self.assertRaises(ValueError):
            self.session.get_subject_courses(result['subjects'][0]['reference'])
        self.session.user_messages.append('Choose A')
        self.assertTrue(self.session.get_subject_courses(result['subjects'][0]['reference'])['courses'])

    def test_save_only_after_ui_approval_and_no_neptun_write(self):
        ref = self.ready()
        self.session.evaluate_schedule({'subject_references': [ref]})
        view = RegisterView()
        self.addCleanup(view.close)
        with self.assertRaises(ValueError):
            self.session.queue_payload()
        self.session.approve('option-1')
        count = len(self.fixture.calls)
        payload = self.session.queue_payload()
        self.assertNotIn('private-', json.dumps(payload))
        self.assertNotIn('reference', json.dumps(payload))
        view.add_planned_subjects(payload)
        self.assertEqual(len(self.fixture.calls), count)
        self.assertEqual(view.plan.count(), 1)
        entry = view.plan.item(0).data(Qt.ItemDataRole.UserRole)
        self.assertEqual(len(entry.courses), 2)
        self.assertEqual(entry.planning_metadata['group'], 15)
        self.assertTrue(entry.planning_metadata['created_at'])
        with self.assertRaises(ValueError):
            view.add_planned_subjects(payload)
        self.session.revoke()
        with self.assertRaises(ValueError):
            self.session.queue_payload()

    def test_sdk_tools_schema_validation_and_no_write_tool(self):
        from agents import RunConfig
        from agents.tool_context import ToolContext
        ref = self.ready()
        tools = build_tools(self.session)
        self.assertEqual({t.name for t in tools}, {'list_terms', 'get_mandatory_subjects', 'search_subjects',
            'get_subject_courses', 'get_registered_timetable_context', 'evaluate_schedule'})
        tool = next(t for t in tools if t.name == 'evaluate_schedule')
        arguments = json.dumps({'request': {'subject_references': [ref],
            'preferences': {'minimize_gaps': False, 'earliest_start': 0}, 'max_options': 3}})
        context = ToolContext(context=None, tool_name=tool.name, tool_call_id='fixture-call',
            tool_arguments=arguments, run_config=RunConfig(tracing_disabled=True, trace_include_sensitive_data=False))
        output = asyncio.run(tool.on_invoke_tool(context, arguments))
        self.assertTrue(self.session.evaluation.candidates)
        self.assertIsNone(self.session.approved)
        self.assertNotIn('private-', str(output))

    def test_agents_runner_history_and_cancellation_without_network(self):
        from planner.runtime import run_chat
        self.ready()
        calls = []
        async def fake_run(agent, inputs, **kwargs):
            self.assertTrue(kwargs['run_config'].tracing_disabled)
            self.assertFalse(agent.model_settings.store)
            calls.append(inputs)
            return SimpleNamespace(final_output='Verified explanation',
                to_input_list=lambda: [*inputs, {'role': 'assistant', 'content': 'Verified explanation'}])
        with patch('planner.runtime.configuration', return_value=('gpt-5.5', 'synthetic-key')), patch('agents.Runner.run', new=fake_run):
            asyncio.run(run_chat(self.session, 'First', threading.Event()))
            asyncio.run(run_chat(self.session, 'Second', threading.Event()))
        self.assertEqual(len(calls[0]), 1)
        self.assertEqual(len(calls[1]), 3)
        async def slow(*args, **kwargs):
            await asyncio.sleep(10)
        async def check_cancel():
            cancelled = threading.Event()
            task = asyncio.create_task(run_chat(self.session, 'Cancel me', cancelled))
            await asyncio.sleep(.15)
            cancelled.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
        history = list(self.session.history)
        with patch('planner.runtime.configuration', return_value=('gpt-5.5', 'synthetic-key')), patch('agents.Runner.run', new=slow):
            asyncio.run(check_cancel())
        self.assertEqual(self.session.history, history)

    def test_worker_responsive_cancellable_and_session_reset_discards_results(self):
        owner = SessionController()
        owner._session = self.fixture
        self.addCleanup(owner.close)
        planner = owner.planner
        self.fixture.gate = threading.Event()
        self.addCleanup(self.fixture.gate.set)
        planner.request('terms')
        self.wait(self.fixture.started.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        self.wait(lambda: bool(ticks))
        self.assertNotEqual(self.fixture.calls[0][2], threading.get_ident())
        owner.reset()
        self.assertIsNone(planner.session)
        self.fixture.gate.set()
        self.wait(lambda: not planner.busy)
        self.assertIsNone(planner.session)
        self.assertTrue(self.fixture.closed)

    def test_ui_approval_is_required_and_draft_changes_revoke_it(self):
        ref = self.ready()
        self.session.evaluate_schedule({'subject_references': [ref]})
        owner = SessionController()
        owner._session = self.fixture
        self.addCleanup(owner.close)
        controller = owner.planner
        controller.session = self.session
        register, view = RegisterView(), PlanView()
        self.addCleanup(register.close)
        self.addCleanup(view.close)
        view.bind(controller, register.add_planned_subjects)
        self.assertTrue(view.approve.isEnabled())
        self.assertFalse(view.save.isEnabled())
        view.approve.click()
        self.assertTrue(view.save.isEnabled())
        view.group.setText('16')
        view.group.textEdited.emit('16')
        self.assertFalse(view.save.isEnabled())
        view.group.setText('15')
        view.refresh()
        view.approve.click()
        view.save.click()
        self.assertEqual(register.plan.count(), 1)
        self.assertFalse(view.save.isEnabled())

    def test_registered_state_change_blocks_queue_even_after_approval(self):
        ref = self.ready()
        self.session.evaluate_schedule({'subject_references': [ref]})
        self.session.approve('option-1')
        self.session.reader.subjects[ref] = self.session.reader.subjects[ref].model_copy(update={'registered': True})
        with self.assertRaises(ValueError):
            self.session.queue_payload()

    def test_initial_context_questions_preserve_the_original_request(self):
        self.session.history = [{'role': 'user', 'content': 'Plan mandatory subjects'},
                                {'role': 'assistant', 'content': 'Which term?'}]
        self.assertFalse(self.session.prepare_message('2026/27/1 semester 1 group 15'))
        self.assertEqual(self.session.history[0]['content'], 'Plan mandatory subjects')
        self.session.confirm_context('2026/27/2', 1, 15)
        self.assertEqual(self.session.history, [])

    def test_context_questions_accept_direct_answers_and_reject_unrelated_numbers(self):
        self.assertIn('academic term', self.session.prepare_message('Plan my mandatory subjects without early mornings'))
        self.assertIn('recommended semester', self.session.prepare_message('2026/27/1'))
        for invalid in ('0', '13', '31', '1.5', '-1', 'avoid classes before 9', '1 or 2'):
            self.assertIn('recommended semester', self.session.prepare_message(invalid))
            self.assertIsNone(self.session.context)
        self.assertIn('student group', self.session.prepare_message('1'))
        self.assertEqual(self.session.draft['semester'], 1)
        for invalid in ('0', '25', '15.5'):
            self.assertIn('student group', self.session.prepare_message(invalid))
        self.assertEqual(self.session.prepare_message('15'), '')
        self.assertEqual(self.session.context, self.context)
        self.assertIsNone(self.session.pending_context)
        self.assertEqual(self.fixture.calls[-1][1]['request.suggestedTermNumber'], 1)
        self.assertEqual(self.session.prepare_message('after 10 please'), '')
        self.assertEqual(self.session.context, self.context)
        self.assertIn('recommended semester', self.session.prepare_message('2026/27/2'))
        self.assertIn('student group', self.session.prepare_message('the first'))

    def test_semester_accepts_ordinals_and_explicit_corrections(self):
        for message in ('semester 1', 'semester is 1', '1st semester', 'first semester', 'első félév'):
            self.assertEqual(context_from_text(message, {})['semester'], 1)
        self.session.prepare_message('2026/27/1')
        self.assertIn('recommended semester', self.session.prepare_message('group 15'))
        self.assertEqual(self.session.prepare_message('1st'), '')
        self.assertEqual(self.session.context, self.context)
        # A new term invalidates its semester/group; a preference digit is never a context answer.
        self.assertEqual(context_from_text('9', {'semester': 1})['semester'], 1)

    def test_subject_names_replace_codes_and_references_only_in_display(self):
        from planner.presentation import subject_names
        fact = subject('subject-1').model_copy(update={'code': 'AOKTEST_1M', 'title': 'Diagnostic subject'})
        selected = course(ref='subject-1')
        facts = {fact.reference: fact}
        message = r'**AOKTEST\_1M**; AOKTEST_1M; subject-1; subject-1/Gyakorlat/15/1; AOKTEST_1M_EXTRA'
        rendered = subject_names(message, facts, (selected,))
        self.assertEqual(rendered, '**Diagnostic subject**; Diagnostic subject; Diagnostic subject; '
            'Diagnostic subject Gyakorlat 15/1; AOKTEST_1M_EXTRA')
        self.assertEqual(fact.code, 'AOKTEST_1M')
        self.assertEqual(selected.code, '15/1')
        self.assertEqual(subject_names('Unknown AOKMISSING', facts), 'Unknown AOKMISSING')
        missing = fact.model_copy(update={'title': ''})
        self.assertEqual(subject_names('subject-1', {fact.reference: missing}), 'AOKTEST_1M')

    def test_agent_and_calendar_explanations_use_subject_titles(self):
        from planner.runtime import run_chat
        from companion.week_calendar import WeekCalendar
        self.fixture.subjects[0]['code'] = 'AOKTEST_1M'
        ref = self.ready()
        self.session.evaluate_schedule({'subject_references': [ref]})
        original = self.session.evaluation
        async def reply(*args, **kwargs):
            return SimpleNamespace(final_output='AOKTEST_1M: no eligible Practice course.', to_input_list=lambda: [])
        with patch('planner.runtime.configuration', return_value=('gpt-5.5', 'synthetic-key')), patch('agents.Runner.run', new=reply):
            answer = asyncio.run(run_chat(self.session, 'Explain the failure', threading.Event()))
        self.assertEqual(answer, 'Subject A: no eligible Practice course.')
        self.assertIs(self.session.evaluation, original)
        view = WeekCalendar()
        self.addCleanup(view.close)
        view.set_evaluation(original, self.session.reader.subjects)
        self.assertTrue(all(e['title'] == 'Subject A' for e in view.canvas.entries))
        failed = original.model_copy(update={'candidates': (), 'explanations': ('AOKTEST_1M: no eligible course.',)})
        view.set_evaluation(failed, self.session.reader.subjects)
        self.assertFalse(hasattr(view, 'notes'))
        self.assertIn('No feasible schedule', view.summary.text())

    def test_calendar_alternatives_switch_meetings_and_revoke_approval(self):
        self.fixture.courses.append(dict(self.fixture.courses[-1], code='15/3',
            classInstanceInfos=[dict(dayOfWeek=5, startTime='13:15', endTime='14:45')]))
        ref = self.ready()
        result = self.session.evaluate_schedule({'subject_references': [ref]})
        self.assertEqual([c['label'] for c in result['candidates']], ['A', 'B', 'C'])
        owner = SessionController()
        owner._session = self.fixture
        self.addCleanup(owner.close)
        controller = owner.planner
        controller.session = self.session
        register, view = RegisterView(), PlanView()
        self.addCleanup(register.close)
        self.addCleanup(view.close)
        view.bind(controller, register.add_planned_subjects)
        self.assertFalse(hasattr(view, 'facts'))
        self.assertEqual(view.calendar.current_reference, 'option-1')
        self.assertTrue(all(b.isEnabled() for b in view.calendar.buttons))
        view.approve.click()
        self.assertTrue(view.save.isEnabled())
        view.calendar.buttons[1].click()
        self.assertIsNone(self.session.approved)
        self.assertFalse(view.save.isEnabled())
        self.assertEqual(view.calendar.current_reference, 'option-2')
        self.assertEqual([e['meeting'].day for e in view.calendar.canvas.entries], [1, 3])
        view.calendar.buttons[2].click()
        self.assertEqual([e['meeting'].day for e in view.calendar.canvas.entries], [1, 5])
        self.assertEqual(view.calendar.canvas.entries[-1]['time'], '13:15–14:45')
        view.approve.click()
        view.save.click()
        selected = register.plan.item(0).data(Qt.ItemDataRole.UserRole)
        self.assertIn('15/3', [c.course_code for c in selected.courses])
        view.reset()
        self.assertFalse(view.calendar.canvas.entries)
        self.assertFalse(any(b.isEnabled() for b in view.calendar.buttons))

    def test_calendar_fixed_multiday_unknown_and_no_feasible_option(self):
        from companion.week_calendar import WeekCalendar
        view = WeekCalendar()
        self.addCleanup(view.close)
        fixed = course(ref='b', day=7, start='06:15', end='07:30', signed=True)
        multi = course(day=3)
        multi = multi.model_copy(update={'meetings': (*multi.meetings,
            course(day=1, start='20:15', end='21:00').meetings[0]), 'time_unknown': True})
        result = self.result(courses={'a': (multi,)}, fixed=(fixed,))
        view.set_evaluation(result, {'a': subject(), 'b': subject('b', True)})
        self.assertEqual([e['meeting'].day for e in view.canvas.entries], [1, 3, 7])
        self.assertTrue(view.canvas.entries[-1]['fixed'])
        self.assertEqual((view.canvas.start, view.canvas.end), (360, 1260))
        self.assertIn('Incomplete', view.summary.text())
        self.assertTrue(result.candidates[0].unknowns)
        self.assertFalse(hasattr(view, 'unscheduled'))
        self.assertEqual([b.isEnabled() for b in view.buttons], [True, False, False])
        self.assertLess(view.canvas.meeting_rect(multi.meetings[1]).x(), view.canvas.meeting_rect(multi.meetings[0]).x())
        impossible = self.result(courses={'a': (course('14/1'),)})
        view.set_evaluation(impossible, {'a': subject()})
        self.assertFalse(view.canvas.entries)
        self.assertIn('Incomplete layout', view.summary.text())
        self.assertIn('no eligible course', ' '.join(impossible.candidates[0].unresolved))
        self.assertTrue(view.buttons[0].isEnabled())

    def test_only_actual_compulsory_subject_type_is_mandatory(self):
        for code, kind in [('B', 'Kritérium feltétel'), ('C', ''), ('D', 'Szabadon választható')]:
            self.fixture.subjects.append(dict(self.fixture.subjects[0], id='private-'+code, code=code,
                                               title='Subject '+code, type=kind))
        self.ready()
        result = self.session.get_mandatory_subjects(70634, 1)
        self.assertEqual([s['code'] for s in result['subjects']], ['A'])
        self.assertEqual(result['subjects'][0]['requirement_type'], 'Kötelező')
        self.assertEqual([n['requirement_type'] for n in result['notices']],
                         ['Kritérium feltétel', 'unavailable', 'Szabadon választható'])
        # Even a model passing all catalogue refs cannot turn criteria into new selections.
        self.session.evaluate_schedule({'subject_references': list(self.session.reader.subjects)})
        self.assertEqual(sum(c[0] == 'GetSubjectsCourses' for c in self.fixture.calls), 1)
        self.assertIn('Kritérium feltétel', ' '.join(self.session.evaluation.explanations))

    def test_single_lecture_accepts_zero_and_two_lectures_use_stream(self):
        single = self.result(courses={'a': (course('00', 'Elmélet'),)})
        self.assertEqual(single.candidates[0].courses[0].code, '00')
        self.assertTrue(single.candidates[0].verified)
        two = self.result(courses={'a': (course('001', 'Elmélet'), course('002', 'Elmélet', day=3))})
        self.assertEqual(two.candidates[0].courses[0].code, '002')
        three = self.result(courses={'a': tuple(course(str(i), 'Elmélet') for i in range(3))})
        self.assertFalse(three.candidates[0].complete)
        self.assertIn('clarification', ' '.join(three.candidates[0].unresolved))

    def test_exam_is_optional_and_has_no_group_rule(self):
        available = (course('002', 'Elmélet', day=1), course(), course('X', 'Vizsgakurzus'))
        result = self.result(courses={'a': available})
        self.assertTrue(result.candidates[0].complete)
        self.assertTrue(result.candidates[0].verified)
        self.assertEqual({c.kind for c in result.candidates[0].courses}, {'Elmélet', 'Gyakorlat'})
        exam = course('X', 'Vizsgakurzus', day=6)
        explicit = evaluate(self.context,[subject()],{'a':(*available[:2],exam)},(),
            EvaluationRequest(subject_references=['a']),coverage='Test',other_choices={('A','Vizsgakurzus'):'X'})
        self.assertIn(exam, explicit.candidates[0].courses)

    def test_missing_practice_keeps_lecture_and_fixed_classes_but_blocks_save(self):
        self.fixture.courses = [dict(self.fixture.courses[0]), dict(self.fixture.courses[1], code='14/1')]
        ref = self.ready()
        self.session.evaluate_schedule({'subject_references':[ref]})
        candidate = self.session.evaluation.candidates[0]
        self.assertEqual([c.kind for c in candidate.courses], ['Elmélet'])
        self.assertFalse(candidate.complete)
        self.assertFalse(candidate.verified)
        with self.assertRaises(ValueError):
            self.session.approve(candidate.reference)
        self.session.approved = candidate
        with self.assertRaises(ValueError):
            self.session.queue_payload()

    def test_empty_courses_preserve_registered_layout_and_notice(self):
        fixed = course(ref='b', signed=True)
        result = self.result(courses={'a': ()}, fixed=(fixed,))
        self.assertEqual(result.candidates[0].fixed, (fixed,))
        self.assertFalse(result.candidates[0].complete)
        self.assertIn('course list is empty', ' '.join(result.candidates[0].unresolved))

    def test_registered_only_context_including_criterion_can_be_displayed(self):
        self.fixture.subjects[0].update(type='Kritérium feltétel',isRegistered=True)
        self.fixture.courses[0]['isSigned'] = True
        self.ready()
        self.assertEqual(self.session.mandatory, [])
        self.session.evaluate_schedule({'subject_references':[]})
        candidate = self.session.evaluation.candidates[0]
        self.assertEqual(len(candidate.fixed), 1)
        self.assertEqual(candidate.courses, ())
        with self.assertRaises(ValueError):
            self.session.approve(candidate.reference)

    def test_duplicate_missing_group_is_suppressed_for_registered_counterpart(self):
        a = subject().model_copy(update={'title':'Same subject','code':'TEST001'})
        b = subject('b',True).model_copy(update={'title':'Same subject','code':'TEST002'})
        fixed = course(ref='b',signed=True)
        result = self.result(subjects=[a,b],courses={'a':(course('exemption'),),'b':(fixed,)},fixed=(fixed,))
        candidate = result.candidates[0]
        self.assertFalse(candidate.courses)
        self.assertEqual(candidate.fixed,(fixed,))
        self.assertFalse(candidate.unresolved)
        self.assertNotIn('no eligible', ' '.join(result.explanations))

    def test_duplicate_usable_counterpart_and_unrelated_same_title(self):
        a = subject().model_copy(update={'title':'Same subject','code':'TEST001'})
        b = subject('b').model_copy(update={'title':'Same subject','code':'TEST002'})
        data = {'a':(course('exemption'),),'b':(course(ref='b'),)}
        result = self.result(subjects=[a,b],courses=data)
        self.assertTrue(result.candidates[0].complete)
        self.assertEqual([c.subject_reference for c in result.candidates[0].courses], ['b'])
        unrelated = b.model_copy(update={'code':'OTHER002'})
        result = self.result(subjects=[a,unrelated],courses=data)
        self.assertFalse(result.candidates[0].complete)
        self.assertIn('no eligible', ' '.join(result.explanations))
        ambiguous = self.result(subjects=[a,b],courses={'a':(course(),),'b':(course(ref='b',day=3),)})
        self.assertFalse(ambiguous.candidates[0].courses)
        self.assertIn('multiple suitable', ' '.join(ambiguous.candidates[0].unresolved))

    def test_unknown_times_remain_unscheduled_and_disable_ui_approval(self):
        self.fixture.courses[1]['classInstanceInfos'] = []
        self.fixture.courses = self.fixture.courses[:2]
        ref = self.ready()
        self.session.evaluate_schedule({'subject_references':[ref]})
        owner = SessionController()
        owner._session = self.fixture
        self.addCleanup(owner.close)
        owner.planner.session = self.session
        view = PlanView()
        self.addCleanup(view.close)
        view.bind(owner.planner, lambda payload: self.fail('No partial save'))
        self.assertEqual(len(view.calendar.canvas.entries),1)
        self.assertFalse(hasattr(view.calendar, 'unscheduled'))
        self.assertTrue(self.session.evaluation.candidates[0].unknowns)
        self.assertFalse(view.approve.isEnabled())
        self.assertFalse(view.save.isEnabled())

    def test_queue_rechecks_required_types_after_approval(self):
        self.fixture.courses = self.fixture.courses[:1]
        ref = self.ready()
        self.session.evaluate_schedule({'subject_references':[ref]})
        self.session.approve('option-1')
        self.session.reader.courses[ref] += (course(ref=ref),)
        with self.assertRaises(ValueError):
            self.session.queue_payload()

    def test_markdown_replies_and_literal_user_messages(self):
        from PySide6.QtGui import QFont, QTextTable
        from PySide6.QtCore import QUrl
        view = PlanView()
        self.addCleanup(view.close)
        view.append('Companion', '## Plan A\n\n**Monday** is best.\n\n- First class\n- Second class\n\n'
                    '| Day | Start |\n| --- | --- |\n| Monday | 09:00 |')
        text = view.chat.toPlainText()
        self.assertIn('Plan A', text)
        self.assertNotIn('## Plan A', text)
        self.assertNotIn('**Monday**', text)
        self.assertTrue(any(isinstance(frame, QTextTable) for frame in view.chat.document().rootFrame().childFrames()))
        cursor = view.chat.document().find('Monday')
        self.assertGreaterEqual(cursor.charFormat().fontWeight(), QFont.Weight.Bold)
        view.append('You', '<b>literal</b> **my preference**')
        self.assertIn('<b>literal</b> **my preference**', view.chat.toPlainText())
        view.append('Companion', '- End with a list')
        view.append('You', 'A separate user reply')
        separate = view.chat.document().find('A separate user reply')
        self.assertIsNone(separate.currentList())
        self.assertEqual(separate.blockFormat().headingLevel(), 0)
        self.assertIsNone(view.chat.loadResource(2, QUrl('file:///private.png')))
        self.assertFalse(view.chat.openLinks())
        self.assertFalse(hasattr(view, 'other'))
        self.assertFalse(hasattr(view, 'apply_other'))
        self.assertFalse(hasattr(view.calendar, 'unscheduled'))
        self.assertFalse(hasattr(view.calendar, 'notes'))

    def test_chat_course_choices_via_sdk_evaluation_select_persist_and_skip(self):
        from agents import RunConfig
        from agents.tool_context import ToolContext
        self.fixture.courses.append(dict(self.fixture.courses[1], type='Vizsgakurzus', code='FM',
            classInstanceInfos=[dict(dayOfWeek=6,startTime='09:00',endTime='10:00')]))
        ref = self.ready()
        self.session.prepare_message('Select exam course FM for Subject A')
        tool = next(t for t in build_tools(self.session) if t.name=='evaluate_schedule')
        args = json.dumps({'request': {'subject_references':[ref], 'course_choices':[
            {'subject_reference':ref,'course_type':'Vizsgakurzus','course_code':'FM'}]}})
        ctx = ToolContext(context=None,tool_name=tool.name,tool_call_id='fixture-choice',tool_arguments=args,
            run_config=RunConfig(tracing_disabled=True,trace_include_sensitive_data=False))
        output = asyncio.run(tool.on_invoke_tool(ctx,args))
        self.assertIn('FM', str(output))
        self.assertEqual(self.session.other_choices[('A','Vizsgakurzus')],'FM')
        self.assertIn('FM',[c.code for c in self.session.evaluation.candidates[0].courses])
        self.assertIsNone(self.session.approved)
        self.session.prepare_message('Compare the plans again')
        self.session.evaluate_schedule({'subject_references':[ref]})
        self.assertIn('FM',[c.code for c in self.session.evaluation.candidates[0].courses])
        self.session.approve('option-1')
        self.session.prepare_message('Skip the exam course for Subject A')
        self.session.evaluate_schedule({'subject_references':[ref],'course_choices':[
            {'subject_reference':ref,'course_type':'Vizsgakurzus','course_code':'SKIP'}]})
        self.assertNotIn('FM',[c.code for c in self.session.evaluation.candidates[0].courses])
        self.assertIsNone(self.session.approved)

    def test_chat_choices_reject_invalid_overrides_and_do_not_partially_apply(self):
        self.fixture.courses.append(dict(self.fixture.courses[1], type='Vizsgakurzus',code='FM'))
        ref = self.ready()
        valid = {'subject_reference':ref,'course_type':'Vizsgakurzus','course_code':'FM'}
        for invalid in (
            dict(valid,course_type='Elmélet',course_code='002'),
            dict(valid,course_type=' Gyakorlat ',course_code='15/1'),
            dict(valid,course_code='invented'), dict(valid,subject_reference='missing')):
            with self.assertRaises(ValueError):
                self.session.evaluate_schedule({'subject_references':[ref],'course_choices':[valid,invalid]})
            self.assertEqual(self.session.other_choices,{})
        with self.assertRaises(ValueError):
            self.session.evaluate_schedule({'subject_references':[],'course_choices':[valid]})
        self.session.reader.subjects[ref]=self.session.reader.subjects[ref].model_copy(update={'registered':True})
        with self.assertRaises(ValueError):
            self.session.evaluate_schedule({'subject_references':[ref],'course_choices':[valid]})


if __name__ == '__main__':
    import socket
    original_connect = socket.socket.connect
    def local_only(sock, address):
        # Windows asyncio's private wakeup socket pair needs loopback access.
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return original_connect(sock, address)
        raise AssertionError('No live network in planner checks')
    with patch('socket.socket.connect', new=local_only):
        unittest.main()
