"""Synthetic RegisteredCourses contract tests: no credentials or live network."""
from copy import deepcopy
from dataclasses import FrozenInstanceError
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import requests

from academic.sources import inventory
from companion.registered_courses_api import RegisteredCoursesReader, RegisteredCoursesError
from companion.session_access import SessionAccess
from calendar_reader_check import Response


SECRET = 'SYNTHETIC_PRIVATE_VALUE'


def row(**changes):
    value = dict(subjectId='subject-one', subjectName='Anatomy I', subjectCode='ANA1',
        courseId='course-one', courseCode='002', courseType='Elmélet', courseTypeIdentifier=1,
        classesPerTimeUnit=None, timeTableInformation='', courseTutor='Tutor', faculty='Faculty',
        requiresApproval=False, notStart=False, isWaiting=False, teachingMethod='In person',
        indexlineId='line-one', isRanked=False)
    value.update(changes)
    return value


class Fixture:
    def __init__(self):
        self.body = {'data':[row()], 'notification':[]}
        self.status = 200
        self.error = self.url = None
        self.calls = []
        self.response = None

    def get(self, url, **kwargs):
        self.calls.append((url, deepcopy(kwargs)))
        if self.error:
            raise self.error
        self.response = Response(self.url or url, self.body, self.status)
        return self.response


class RegisteredCoursesCheck(unittest.TestCase):
    def setUp(self):
        self.modules = patch.dict(sys.modules, {'neptun_session':SimpleNamespace(BASE_URL='https://fixture.invalid/api')})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.net = patch('requests.Session', side_effect=AssertionError('Do not create a session'))
        self.net.start()
        self.addCleanup(self.net.stop)
        self.session = Fixture()
        self.reader = RegisteredCoursesReader(SessionAccess(self.session))

    def read(self):
        return self.reader.read_registered_courses(10)

    def error(self, code):
        with self.assertRaises(RegisteredCoursesError) as caught:
            self.read()
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn(SECRET, str(caught.exception))
        return caught.exception

    def test_success_exact_get_contract_and_response_cleanup(self):
        result = self.read()
        self.assertEqual(result.status, 'complete')
        self.assertEqual(self.session.calls, [('https://fixture.invalid/api/RegisteredCourses/GetRegisteredCourses',
            {'params':{'request.termId':10,'sortAndPage.subjectName':'asc'},'timeout':15,'allow_redirects':False})])
        self.assertTrue(self.session.response.closed)
        self.assertFalse(hasattr(result, 'session'))
        with self.assertRaises(FrozenInstanceError):
            result.courses[0].course_code = '2'

    def test_empty_array_is_complete(self):
        self.session.body['data'] = []
        self.assertEqual(self.read().status, 'complete')
        self.assertEqual(self.read().courses, ())

    def test_bad_envelope_and_json_are_errors(self):
        for body in ([], {}, {'data':[]}, ValueError(SECRET)):
            with self.subTest(body_type=type(body).__name__):
                self.session.body = body
                self.error('format')
                self.assertTrue(self.session.response.closed)

    def test_non_array_data_is_not_empty_success(self):
        for value in (None, {}, SECRET, 42):
            with self.subTest(value_type=type(value).__name__):
                self.session.body['data'] = value
                self.error('format')

    def test_required_subject_id(self):
        for value in (None, '', 5, '<html>secret</html>'):
            self.session.body['data'] = [row(subjectId=value)]
            result = self.read()
            self.assertEqual(result.courses, ())
            self.assertIn('invalid_required_field',result.diagnostics)
            self.assertEqual(result.status,'partial')

    def test_required_course_id(self):
        self.session.body['data'] = [row(courseId=None)]
        self.assertEqual(self.read().status, 'partial')
        self.assertEqual(self.read().courses, ())

    def test_name_code_mapping_and_leading_zero(self):
        item = self.read().courses[0]
        self.assertEqual((item.subject_name,item.subject_code,item.course_code),('Anatomy I','ANA1','002'))

    def test_nullable_numeric_classes_per_time_unit(self):
        for value in (None, 0, 2, 1.5):
            self.session.body['data'] = [row(classesPerTimeUnit=value)]
            self.assertEqual(self.read().courses[0].classes_per_time_unit,value)
        self.session.body['data'] = [row(classesPerTimeUnit={'raw':SECRET})]
        self.assertEqual(self.read().status,'partial')
        self.assertIsNone(self.read().courses[0].classes_per_time_unit)

    def test_identical_rows_deduplicate(self):
        self.session.body['data'] = [row(),row()]
        self.assertEqual(len(self.read().courses),1)
        self.assertEqual(self.read().status,'complete')

    def test_lecture_practical_group_by_subject_id(self):
        self.session.body['data'] = [row(),row(courseId='practice',courseCode='15',courseType='Gyakorlat')]
        result = inventory(self.read(),'2030/31/1')
        self.assertEqual(len(result.subjects),1)
        self.assertEqual(len(result.subjects[0].registered_courses),2)
        self.assertEqual(result.subjects[0].neptun_subject_code,'ANA1')

    def test_conflicting_subject_names_diagnosed_without_arbitrary_name(self):
        self.session.body['data'] = [row(),row(courseId='other',subjectName='Another name')]
        result = inventory(self.read(),'2030/31/1')
        self.assertEqual(len(result.subjects),1)
        self.assertIn('conflicting_subject_metadata',result.diagnostics)
        self.assertNotIn(result.subjects[0].display_name,('Anatomy I','Another name'))

    def test_conflicting_subject_codes_diagnosed(self):
        self.session.body['data'] = [row(),row(courseId='other',subjectCode='OTHER')]
        result = inventory(self.read(),'2030/31/1')
        self.assertEqual(result.subjects[0].neptun_subject_code,'')
        self.assertEqual(result.status,'partial')

    def test_empty_timetable_single_course_still_subject(self):
        result = inventory(self.read(),'2030/31/1')
        self.assertEqual(len(result.subjects),1)
        self.assertEqual(result.subjects[0].registered_courses[0].timetable_information,'')

    def test_401_and_403_sanitized(self):
        for status in (401,403):
            self.session.status = status
            self.session.body = SECRET
            self.error('auth_required')

    def test_timeout_not_empty_success(self):
        self.session.error = requests.Timeout(SECRET)
        self.error('timeout')

    def test_network_failure_not_empty_success(self):
        self.session.error = requests.ConnectionError(SECRET)
        self.error('network')

    def test_business_notification_does_not_expose_message(self):
        self.session.body['notification'] = [{'type':3,'message':SECRET}]
        self.session.body['data'] = None
        self.error('business')

    def test_bad_notification_is_format_error(self):
        self.session.body['notification'] = SECRET
        self.error('format')

    def test_redirect_and_http_failure(self):
        self.session.status = 302
        self.error('redirect')
        self.session.status = 500
        self.error('http')

    def test_unexpected_response_origin_rejected(self):
        self.session.url = 'https://other.invalid/api'
        self.error('redirect')

    def test_discovered_term_passed_unchanged(self):
        self.reader.read_registered_courses('synthetic-term-identifier')
        self.assertEqual(self.session.calls[-1][1]['params']['request.termId'],'synthetic-term-identifier')

    def test_invalid_term_never_sends_request(self):
        for value in (None,False,0,-1,'',{},'<html>'):
            with self.assertRaises(RegisteredCoursesError):
                self.reader.read_registered_courses(value)
        self.assertEqual(self.session.calls,[])

    def test_registered_terms_not_catalogue_term_ids(self):
        self.session.body['data'] = [{'text':'2030/31/1','value':'term-guid-from-session'}]
        terms = self.reader.read_terms()
        self.assertEqual(terms,(('2030/31/1','term-guid-from-session'),))
        self.assertTrue(self.session.calls[-1][0].endswith('/RegisteredCourses/GetTerms'))
        self.session.body['data'] = [row()]
        self.reader.read_registered_courses(terms[0][1])
        self.assertEqual(self.session.calls[-1][1]['params']['request.termId'],'term-guid-from-session')

    def test_bad_term_rows_fail_safely(self):
        for rows in ([None], [{'text':'2030/31/1','value':False}],
                     [{'text':'2030/31/1','value':'a'},{'text':'2030/31/1','value':'b'}]):
            self.session.body['data'] = rows
            with self.assertRaises(RegisteredCoursesError) as caught:
                self.reader.read_terms()
            self.assertEqual(caught.exception.code,'format')

    def test_empty_registered_terms_success(self):
        self.session.body['data'] = []
        self.assertEqual(self.reader.read_terms(),())

    def test_cancelled_never_sends_request(self):
        cancelled = Event()
        cancelled.set()
        with self.assertRaises(RegisteredCoursesError):
            self.reader.read_registered_courses(10,cancelled)
        self.assertEqual(self.session.calls,[])

    def test_optional_auth_material_and_raw_fields_not_exposed(self):
        self.session.body['data'] = [row(courseTutor='Bearer '+SECRET,rawPayload=SECRET, sesskey=SECRET)]
        result = self.read()
        self.assertNotIn(SECRET,repr(result))
        self.assertEqual(len(result.courses),1)
        self.assertEqual(result.status,'partial')

    def test_conflicting_course_variants_not_silently_chosen(self):
        self.session.body['data'] = [row(),row(courseCode='003')]
        result = self.read()
        self.assertIn('conflicting_course_metadata',result.diagnostics)
        self.assertEqual(len(result.courses),2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
