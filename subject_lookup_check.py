"""Explicit offline contract and UI checks. Synthetic sessions accept GET only."""
import os
import sys
import time
import threading
import unittest
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QLabel
from PySide6.QtCore import Qt, QPoint
from companion.subject_api import SubjectApi, CatalogueError, course_times, Subject, Course
from companion.controller import SessionController
from companion.register_view import RegisterView
from companion.style import STYLE


class FixtureSession:
    def __init__(self):
        self.calls = []
        self.closed = False
        self.responses = {
            "SystemParameters": {"isAllCourseTypeRequired": True, "isCourseRegistrationForSubjectRequired": True},
            "Terms": [{"value": 501, "text": "2030/31/1"}],
            "SubjectTypes": [{"value": 1, "text": "Mintatantervi"}, {"value": 2, "text": "Egyéb szabadon választható"}],
            "Curriculum": [{"value": 901, "text": "Curriculum A"}, {"value": 902, "text": "Curriculum B"}],
            "SubjectGroup": [{"id": None, "displayText": "No group"}],
            "SchedulableSubjects": [
                {"id": "private-subject-a", "title": "Subject", "code": "SUB-A", "termId": "private-term",
                 "curriculumTemplateId": "private-template", "curriculumTemplateLineId": None},
                {"id": "private-subject-b", "title": "Subject", "code": "SUB-B", "termId": "private-term"}],
            "GetSubjectsCourses": [
                {"id": "private-course", "subjectId": "private-subject-a", "code": "01", "type": "Elmélet",
                 "maxLimit": 10, "registeredStudentsCount": 12, "isFull": True, "classInstanceInfos": []},
                {"code": "02", "type": "Gyakorlat", "classInstanceInfos": [{"dayOfWeekText": "Hétfő", "dayOfWeek": 1, "startTime": "09:00", "endTime": "10:00"}]}],
        }
        self.status = 200
        self.notifications = []
        self.block = None
        self.started = threading.Event()

    def get(self, url, **kwargs):
        self.calls.append((url.rsplit("/", 1)[-1], kwargs, threading.get_ident()))
        self.started.set()
        if self.block:
            self.block.wait(3)
        return SimpleNamespace(status_code=self.status, json=lambda: {
            "data": deepcopy(self.responses[url.rsplit("/", 1)[-1]]), "notification": self.notifications})

    def close(self):
        self.closed = True


class SubjectLookupCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        self.modules = patch.dict(sys.modules, {"neptun_session": SimpleNamespace(BASE_URL="https://fixture.invalid/api")})
        self.modules.start()
        self.session = FixtureSession()
        self.driver = SubjectApi()

    def tearDown(self):
        self.modules.stop()

    def wait(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate())

    def search(self):
        self.driver.open(self.session)
        return self.driver.search(self.session, "2030/31/1", "Mintatantervi", "", "Subject", "1")

    def test_get_contract_ids_cache_and_duplicates(self):
        subjects = self.search()
        self.driver.open(self.session)
        self.assertEqual(len(subjects), 2)
        self.assertEqual(subjects[0].title, subjects[1].title)
        params = next(k[1]["params"] for k in self.session.calls if k[0] == "SchedulableSubjects")
        self.assertEqual(params, {"request.hasCompletedSubjects": "false", "request.subjectType": 1,
            "request.termId": 501, "request.hasRegisteredSubjects": "true", "request.hasScheduledSubjects": "false",
            "sortAndPage.firstRow": 0, "sortAndPage.lastRow": 50, "sortAndPage.title": "asc",
            "request.title": "Subject", "request.suggestedTermNumber": 1})
        courses = self.driver.courses(self.session, 0)
        self.assertEqual(self.session.calls[-1][1]["params"], {"subjectId": "private-subject-a", "termId": "private-term", "curriculumTemplateId": "private-template"})
        self.assertEqual(courses[0].free, 0)
        self.assertEqual(courses[0].times, ("Time not available",))
        self.assertIn("Full", courses[0].warnings)
        self.assertNotIn("private-", repr((subjects, courses)))
        self.assertEqual([c[0] for c in self.session.calls].count("SystemParameters"), 1)
        self.assertNotIn("SubjectGroup", [c[0] for c in self.session.calls])

    def test_registered_flags_use_only_validated_boolean_fields(self):
        self.session.responses["SchedulableSubjects"][0]["isRegistered"] = True
        signed = self.session.responses["GetSubjectsCourses"][0]
        signed.update(isSigned=True, scheduledSubjectId=None, scheduledCourseId=None)
        subjects = self.search()
        self.assertTrue(subjects[0].is_registered)
        self.assertFalse(subjects[1].is_registered)
        courses = self.driver.courses(self.session, 0)
        self.assertTrue(courses[0].is_signed)
        self.assertFalse(courses[1].is_signed)
        signed.update(isSigned=False, scheduledCourseId="private-scheduled", isOnWaitingList=True)
        self.assertFalse(self.driver.courses(self.session, 0)[0].is_signed)
        signed["isSigned"] = "true"
        self.assertFalse(self.driver.courses(self.session, 0)[0].is_signed)

    def test_registered_subject_and_course_badges_and_add_handler_guard(self):
        self.session.responses["SchedulableSubjects"][0]["isRegistered"] = True
        self.session.responses["GetSubjectsCourses"][0]["isSigned"] = True
        subject = self.search()[0]
        courses = self.driver.courses(self.session, 0)
        view = RegisterView()
        self.addCleanup(view.close)
        self.render_courses(view, subject, courses)
        subject_card = view._cards[0].parentWidget()
        badges = subject_card.findChildren(QLabel, "registeredBadge")
        self.assertEqual(len(badges), 2)
        self.assertTrue(all(badge.text() == "Felvéve" for badge in badges))
        self.assertEqual(sum(badge.parentWidget() is subject_card for badge in badges), 1)
        self.assertTrue(view._cards[0].isEnabled())
        calls = len(self.session.calls)
        for check, choice in view._checks:
            self.assertFalse(check.isEnabled())
            self.assertIn("A tárgy már fel van véve.", [w.text() for w in check.parentWidget().findChildren(QLabel)])
            self.assertEqual(bool(check.parentWidget().findChildren(QLabel, "registeredBadge")), choice.course_type == "Elmélet")
            check.click()
            view.select_course(choice, True)
            # Reject another caller even if its local object predates the flag.
            view.select_course(replace(choice, is_subject_registered=False), True)
        self.assertEqual(view.plan.count(), 0)
        self.assertEqual(len(self.session.calls), calls)

    def test_newly_registered_subject_retains_existing_plan_entry_as_blocked(self):
        view = RegisterView()
        self.addCleanup(view.close)
        subject = Subject("Subject", "SUB-A", "Mintatantervi", "")
        courses = (self.course("1", "Elmélet"), self.course("2", "Gyakorlat"))
        self.render_courses(view, subject, courses)
        stale_choices = [choice for check, choice in view._checks]
        for check, choice in view._checks:
            check.click()
        before = view.plan.item(0).data(Qt.ItemDataRole.UserRole)
        self.render_courses(view, replace(subject, is_registered=True), ())
        self.assertEqual(view.plan.count(), 1)
        after = view.plan.item(0).data(Qt.ItemDataRole.UserRole)
        self.assertEqual(before.courses, after.courses)
        self.assertTrue(after.blocked_reason)
        self.assertIn("No longer eligible for execution", view.plan.item(0).text())
        for choice in stale_choices:
            view.select_course(choice, True)
        self.assertEqual(view.plan.item(0).data(Qt.ItemDataRole.UserRole), after)
        self.render_courses(view, subject, courses)
        self.assertFalse(view.plan.item(0).data(Qt.ItemDataRole.UserRole).blocked_reason)
        self.assertFalse(view._cards[0].parentWidget().findChildren(QLabel, "registeredBadge"))
        self.assertTrue(all(check.isEnabled() for check, _ in view._checks))

    def test_signed_course_does_not_block_an_unregistered_subject(self):
        view = RegisterView()
        self.addCleanup(view.close)
        subject = Subject("Subject", "SUB-A", "Mintatantervi", "")
        self.render_courses(view, subject, (replace(self.course("1", "Elmélet"), is_signed=True),))
        check, choice = view._checks[0]
        self.assertTrue(check.isEnabled())
        self.assertEqual(len(check.parentWidget().findChildren(QLabel, "registeredBadge")), 1)
        check.click()
        self.assertEqual(view.plan.count(), 1)
        self.render_courses(view, subject, (self.course("1", "Elmélet"),))
        self.assertFalse(view._cards[0].parentWidget().findChildren(QLabel, "registeredBadge"))

    def test_curriculum_requires_choice_and_uses_numeric_search_id(self):
        self.driver.open(self.session)
        required, options = self.driver.curricula(self.session, "2030/31/1", "Egyéb szabadon választható")
        self.assertTrue(required)
        self.assertEqual(len(options), 2)
        with self.assertRaises(CatalogueError):
            self.driver.search(self.session, "2030/31/1", "Egyéb szabadon választható", "", "", "")
        self.driver.search(self.session, "2030/31/1", "Egyéb szabadon választható", "Curriculum B", "", "")
        params = self.session.calls[-1][1]["params"]
        self.assertEqual(params["request.curriculumTemplateId"], 902)
        self.assertNotIn("request.title", params)
        self.assertNotIn("request.suggestedTermNumber", params)

    def test_safe_errors_and_course_consistency(self):
        self.search()
        self.session.responses["GetSubjectsCourses"][0]["subjectId"] = "wrong-private-id"
        with self.assertRaises(CatalogueError) as caught:
            self.driver.courses(self.session, 0)
        self.assertNotIn("private", str(caught.exception))
        self.session.notifications = [{"type": 3, "description": "secret raw response"}]
        with self.assertRaises(CatalogueError) as caught:
            self.driver.courses(self.session, 0)
        self.assertNotIn("secret", str(caught.exception))
        self.session.status = 401
        with self.assertRaisesRegex(CatalogueError, "Sign in again"):
            self.driver.courses(self.session, 0)

    def test_empty_results_and_single_curriculum(self):
        owner = SessionController()
        owner._session = self.session
        self.session.responses["Curriculum"] = [{"text": "Only curriculum", "value": 999}]
        self.session.responses["SchedulableSubjects"] = []
        view = RegisterView()
        view.bind(owner.catalogue)
        view.show()
        try:
            self.wait(lambda: view._loaded)
            view.term.setCurrentIndex(0)
            view.kind.setCurrentIndex(1)
            self.wait(lambda: view._context_ready)
            self.assertEqual(view.curriculum.currentText(), "Only curriculum")
            self.assertTrue(view.search_button.isEnabled())
            view.search()
            self.wait(lambda: not view._busy)
            self.assertEqual(len(view._cards), 0)
            self.assertIn("No subjects", view.status.text())
        finally:
            owner.close()
            view.close()

    def test_conservative_times_preserve_all_intervals(self):
        self.assertEqual(course_times([{"dayOfWeekText": "Kedd", "dayOfWeek": 1, "startTime": "08:00", "endTime": "10:15", "repetition": True},
            {"dayOfWeek": 2, "startTime": "13:00", "endTime": "15:15"},
            {"dayOfWeekText": "", "dayOfWeek": 1, "startTime": "10:00", "endTime": "11:00"}, None, {}]),
            ("Hétfő 10:00–11:00", "Kedd 08:00–10:15", "Kedd 13:00–15:15"))
        self.assertEqual(course_times([{"startTime": "25:00", "endTime": "26:00"}]), ("Time not available",))

    def test_weekday_fallback_and_invalid_or_empty_timetables(self):
        for number, name in enumerate(("Hétfő", "Kedd", "Szerda", "Csütörtök", "Péntek", "Szombat", "Vasárnap"), 1):
            self.assertEqual(course_times([{"dayOfWeek": number, "startTime": "8:00", "endTime": "10:15:00"}]),
                             (f"{name} 08:00–10:15",))
        for infos in (None, [], {}, [None, {}], [{"dayOfWeek": 0, "startTime": "08:00", "endTime": "09:00"}],
                      [{"dayOfWeek": True, "startTime": "08:00", "endTime": "09:00"}],
                      [{"dayOfWeek": 8, "startTime": "08:00", "endTime": "09:00"}],
                      [{"dayOfWeekText": "Kedd", "startTime": "08:00"}],
                      [{"dayOfWeekText": "Kedd", "startTime": "25:00", "endTime": "26:00"}]):
            self.assertEqual(course_times(infos), ("Time not available",))
        interval = {"dayOfWeekText": "Kedd", "startTime": "08:00", "endTime": "10:15"}
        self.assertEqual(course_times([interval, {}, interval]), ("Kedd 08:00–10:15", "Kedd 08:00–10:15"))

    def test_course_times_sort_weekdays_then_times(self):
        infos = [{"dayOfWeek": day, "startTime": "08:00", "endTime": "09:00"}
                 for day in (7, 5, 3, 1, 6, 4, 2)]
        self.assertEqual(course_times(infos), tuple(f"{day} 08:00–09:00" for day in
            ("Hétfő", "Kedd", "Szerda", "Csütörtök", "Péntek", "Szombat", "Vasárnap")))
        infos = [
            {"dayOfWeekText": "Kedd", "dayOfWeek": 1, "startTime": "13:00", "endTime": "15:15"},
            {"dayOfWeekText": "Hétfő", "startTime": "14:00", "endTime": "15:00"},
            {"dayOfWeekText": "Kedd", "startTime": "8:00", "endTime": "10:15"},
            {"dayOfWeekText": "Kedd", "startTime": "08:00", "endTime": "09:00"}]
        self.assertEqual(course_times(infos), ("Hétfő 14:00–15:00", "Kedd 08:00–09:00",
                                              "Kedd 08:00–10:15", "Kedd 13:00–15:15"))

    def test_validated_times_reach_course_cards(self):
        subjects = self.search()
        self.session.responses["GetSubjectsCourses"] = [
            {"code": "14/1", "type": "Gyakorlat", "classInstanceInfos": [
                {"dayOfWeekText": "Kedd", "dayOfWeek": 2, "startTime": "08:00", "endTime": "10:15", "repetition": True}]},
            {"code": "16/1", "type": "Gyakorlat", "classInstanceInfos": [
                {"dayOfWeek": 2, "startTime": "13:00", "endTime": "15:15"}]},
            {"code": "00", "type": "Elmélet", "classInstanceInfos": []}]
        view = RegisterView()
        self.addCleanup(view.close)
        self.render_courses(view, subjects[0], self.driver.courses(self.session, 0))
        displayed = [widget.text() for widget in view.findChildren(QLabel)]
        for expected in ("Kedd 08:00–10:15", "Kedd 13:00–15:15", "Time not available"):
            self.assertIn(expected, displayed)

    def test_ui_background_reads_and_local_plan(self):
        owner = SessionController()
        owner._session = self.session
        view = RegisterView()
        view.bind(owner.catalogue)
        view.show()
        try:
            self.wait(lambda: view._loaded)
            self.assertEqual(view.term.currentIndex(), -1)
            view.term.setCurrentIndex(0)
            view.kind.setCurrentIndex(1)
            self.wait(lambda: view._context_ready)
            self.assertEqual(view.curriculum.currentIndex(), -1)
            self.assertFalse(view.search_button.isEnabled())
            view.curriculum.setCurrentIndex(0)
            view.search()
            self.wait(lambda: len(view._cards) == 2)
            view._cards[0].click()
            self.wait(lambda: len(view._checks) == 2)
            count = len(self.session.calls)
            view._checks[0][0].click()
            self.assertEqual(view.plan.count(), 0)
            self.assertTrue(view._checks[0][0].isChecked())
            view._checks[1][0].click()
            self.assertEqual(view.plan.count(), 1)
            self.assertIn("Elmélet 01", view.plan.item(0).text())
            self.assertIn("Gyakorlat 02", view.plan.item(0).text())
            self.assertNotIn("private-", repr(view.plan.item(0).data(Qt.ItemDataRole.UserRole)))
            view._checks[1][0].click()
            self.assertEqual(view.plan.count(), 0)
            self.assertTrue(view._checks[0][0].isChecked())
            view._checks[1][0].click()
            self.assertEqual(view.plan.count(), 1)
            view.remove_course()
            self.assertEqual(view.plan.count(), 0)
            self.assertFalse(view._checks[0][0].isChecked())
            self.assertFalse(view._checks[1][0].isChecked())
            self.assertEqual(len(self.session.calls), count)
            self.assertTrue(all(c[2] != threading.get_ident() for c in self.session.calls))
            if os.environ.get("CATALOGUE_SCREENSHOT"):
                view.resize(1180, 780)
                self.app.processEvents()
                view.grab().save(os.environ["CATALOGUE_SCREENSHOT"])
        finally:
            owner.close()
            view.close()

    def test_session_reset_discards_stale_result_and_defers_close(self):
        owner = SessionController()
        owner._session = self.session
        self.session.block = threading.Event()
        controller = owner.catalogue
        results = []
        controller.completed.connect(lambda *args: results.append(args))
        controller.request("open")
        self.wait(self.session.started.is_set)
        owner.reset()
        self.assertFalse(self.session.closed)
        self.session.block.set()
        self.wait(lambda: not controller.busy)
        self.assertTrue(self.session.closed)
        self.assertEqual(results, [])
        new_session = FixtureSession()
        owner._session = new_session
        controller.request("open")
        self.wait(lambda: not controller.busy)
        self.assertEqual([c[0] for c in new_session.calls].count("SystemParameters"), 1)
        owner.close()

    def render_courses(self, view, subject, courses):
        view.controller = SimpleNamespace(request=lambda *args: None)
        view._search_context = ("2030/31/1", "Mintatantervi", "")
        view._clear_results()
        view.completed("search", (subject,), "")
        view._cards[0].click()
        view.completed("courses", courses, "")

    @staticmethod
    def course(code, kind):
        return Course(code, kind, ("Time not available",), "", "", None, None, None, ())

    def test_lecture_first_natural_codes_and_required_teaching_types(self):
        view = RegisterView()
        self.addCleanup(view.close)
        subject = Subject("Subject", "SUB-A", "Mintatantervi", "")
        courses = [self.course(code, "Gyakorlat") for code in ("14/10", "10", "2", "14/2", "003")]
        courses += [self.course("1", "Szeminárium"), self.course("00", "Elmélet")]
        self.render_courses(view, subject, courses)
        choices = [choice for check, choice in view._checks]
        self.assertEqual(choices[0].course_type, "Elmélet")
        self.assertEqual([c.course_code for c in choices if c.course_type == "Gyakorlat"],
                         ["2", "003", "10", "14/2", "14/10"])
        view._checks[0][0].click()
        self.assertEqual(view.plan.count(), 0)
        view._checks[1][0].click()
        self.assertEqual(view.plan.count(), 1)
        view._checks[-1][0].click()
        self.assertEqual(view.plan.count(), 1)
        self.assertEqual(len(view.plan.item(0).data(Qt.ItemDataRole.UserRole).courses), 3)
        view._checks[2][0].click()
        self.assertEqual(view.plan.count(), 1)
        self.assertEqual(len(view.plan.item(0).data(Qt.ItemDataRole.UserRole).courses), 4)

    def test_partial_selection_survives_search_and_subjects_move_as_units(self):
        view = RegisterView()
        self.addCleanup(view.close)
        first = Subject("First", "SUB-A", "Mintatantervi", "")
        second = Subject("Second", "SUB-B", "Mintatantervi", "")
        pair = (self.course("1", "Elmélet"), self.course("2", "Gyakorlat"))
        self.render_courses(view, first, pair)
        view._checks[0][0].click()
        self.render_courses(view, first, pair)
        self.assertTrue(view._checks[0][0].isChecked())
        self.assertEqual(view.plan.count(), 0)
        view._checks[1][0].click()
        self.render_courses(view, second, (self.course("3", "Elmélet"),))
        view._checks[0][0].click()
        self.assertEqual(view.plan.count(), 2)
        view.move_course(-1)
        self.assertIn("SUB-B", view.plan.item(0).text())
        self.assertEqual(len(view.plan.item(1).data(Qt.ItemDataRole.UserRole).courses), 2)
        view.move_course(1)
        self.assertIn("SUB-A", view.plan.item(0).text())
        self.render_courses(view, first, pair)
        self.assertTrue(all(check.isChecked() for check, _ in view._checks))
        view.plan.setCurrentRow(0)
        view.remove_course()
        self.assertEqual(view.plan.count(), 1)
        self.assertFalse(any(check.isChecked() for check, _ in view._checks))

    def test_exam_course_optional_with_both_or_single_teaching_type(self):
        for kinds in (("Elmélet", "Gyakorlat"), ("Elmélet",), ("Gyakorlat",)):
            with self.subTest(kinds=kinds):
                view = RegisterView()
                self.addCleanup(view.close)
                subject = Subject("Subject", "SUB-A", "Mintatantervi", "")
                courses = tuple(self.course(str(i), kind) for i, kind in enumerate((*kinds, "Vizsgakurzus")))
                self.render_courses(view, subject, courses)
                exam = next(check for check, c in view._checks if c.course_type == "Vizsgakurzus")
                exam.click()
                self.assertEqual(view.plan.count(), 0)
                exam.click()
                for check, c in view._checks:
                    if c.course_type in kinds:
                        check.click()
                self.assertEqual(view.plan.count(), 1)
                self.assertFalse(exam.isChecked())
                exam.click()
                self.assertEqual(view.plan.count(), 1)
                exam.click()
                self.assertEqual(view.plan.count(), 1)

    def test_accordion_preserves_clicked_subject_position_and_cached_courses(self):
        view = RegisterView()
        self.addCleanup(view.close)
        view.resize(1180, 900)
        view.show()
        view.controller = SimpleNamespace(request=lambda *args: None)
        view._search_context = ("2030/31/1", "Mintatantervi", "")
        subjects = tuple(Subject(f"Subject {i}", f"SUB-{i}", "Mintatantervi", "") for i in range(25))
        view.completed("search", subjects, "")
        self.app.processEvents()
        first, second = view._cards[5], view._cards[7]
        bar = view.results.verticalScrollBar()
        def position(button):
            return button.mapTo(view.results.viewport(), QPoint()).y()
        def settle():
            for _ in range(5):
                self.app.processEvents()
        def scroll_to(button):
            bar.setValue(bar.value() + position(button) - 80)
            settle()
        scroll_to(first)
        offset = position(first)
        first.setFocus(Qt.FocusReason.MouseFocusReason)
        first.click()
        view.busy_changed(True)
        settle()
        view.busy_changed(False)
        view.completed("courses", (self.course("1", "Elmélet"), self.course("2", "Gyakorlat")), "")
        settle()
        self.assertLessEqual(abs(position(first) - offset), 2)
        view._checks[0][0].click()
        scroll_to(second)
        offset = position(second)
        second.setFocus(Qt.FocusReason.MouseFocusReason)
        second.click()
        view.busy_changed(True)
        settle()
        self.assertTrue(view._course_panels[first].isHidden())
        self.assertFalse(first.isChecked())
        view.busy_changed(False)
        view.completed("courses", (self.course("3", "Elmélet"),), "")
        settle()
        self.assertLessEqual(abs(position(second) - offset), 2)
        self.assertGreater(bar.value(), 0)
        scroll_to(first)
        offset = position(first)
        first.click()
        settle()
        self.assertTrue(view._course_panels[second].isHidden())
        self.assertFalse(view._course_panels[first].isHidden())
        self.assertTrue(view._checks[0][0].isChecked())
        self.assertLessEqual(abs(position(first) - offset), 2)


if __name__ == "__main__":
    with patch("socket.socket.connect", side_effect=AssertionError("No live network in these checks")):
        unittest.main()
