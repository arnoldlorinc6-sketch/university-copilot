"""Synthetic deployment-shaped assignment fixtures. No credentials or live pages."""
import copy
import json
import unittest
from datetime import timedelta
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfoNotFoundError

from moodle_acquisition.auth import BASE
from moodle_acquisition.client import MoodleClient
from moodle_acquisition.assignment_transport import AssignmentTransport, ReadFailure, assignment_id
from moodle_acquisition.assignments import AssignmentReader, activity_blocks


SECRET = 'SYNTHETIC_SECRET_SENTINEL'
AUTH = '<a href="/moodle/login/logout.php">Logout</a>'
CONFIG = '<script>M.cfg = {"sesskey":"' + SECRET + '","courseContextId":600};</script>'


def module(cmid=10, **updates):
    result = dict(id=str(cmid), module='assign', modname='Feladat', name='Any title', visible=True,
                  uservisible=True, sectionid='900', url=BASE + f'mod/assign/view.php?id={cmid}')
    result.update(updates)
    return result


def event(cmid=10, stamp=1791151140, **updates):
    result = dict(id=1000, instance=99999, modulename='assign', eventtype='due', timestart=stamp,
                  timesort=1, timeduration=0, course={'id': 42}, url=BASE + f'mod/assign/view.php?id={cmid}')
    result.update(updates)
    return result


def card(cmid=10, dates='Due: Sunday, 4 October 2026, 11:59 PM'):
    return f'<li class="activity modtype_assign" id="module-{cmid}"><div data-region="activity-dates">{dates}</div></li>'


def detail(cmid=10, dates=''):
    return (f'<body id="page-mod-assign-view" class="cmid-{cmid}">{AUTH}'
            f'<main role="main"><div data-region="activity-dates">{dates}</div></main></body>')


class Response:
    def __init__(self, text='', data=None, status=200, location=None):
        self.text, self.data, self.status_code = text, data, status
        self.headers = {'Location': location} if location else {}

    def raise_for_status(self):
        pass

    def json(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket.connect', side_effect=AssertionError('Offline only')).start()
        patch('dotenv.load_dotenv', side_effect=AssertionError('No configuration reads')).start()
        self.state = {'course': {'id': '42'}, 'section': [{'id': '900', 'number': 3}], 'cm': [module()]}
        self.format = 'topics'
        self.content = ''
        self.details = {}
        self.upcoming, self.action = [], []
        self.fragment = ''
        self.encoded = True
        self.override = {}
        self.http_override = {}
        self.calls = []
        self.session = Mock()
        self.session.request.side_effect = self.request
        self.client = MoodleClient(self.session)

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        self.assertFalse(kwargs['allow_redirects'])
        self.assertEqual(kwargs['timeout'], 60)
        if url in self.http_override:
            value = self.http_override[url]
            if isinstance(value, Exception):
                raise value
            return value
        if method == 'GET':
            if url == BASE + 'my/':
                return Response(AUTH + '<a href="/moodle/course/view.php?id=42">Test course</a>')
            if url == BASE + 'course/view.php?id=42':
                return Response(f'<body class="format-{self.format}">{AUTH}{CONFIG}{self.content}</body>')
            if '/mod/assign/view.php?id=' in url:
                cmid = int(url.rsplit('=', 1)[1])
                return Response(self.details.get(cmid, detail(cmid)))
            self.fail('Unexpected GET target')
        self.assertEqual(url, BASE + 'lib/ajax/service.php')
        call = kwargs['json'][0]
        name = call['methodname']
        if name in self.override:
            return Response(data=self.override[name])
        if name == 'core_courseformat_get_state':
            data = json.dumps(self.state) if self.encoded else copy.deepcopy(self.state)
        elif name == 'core_calendar_get_calendar_upcoming_view':
            data = {'events': self.upcoming}
        elif name == 'core_calendar_get_action_events_by_course':
            data = {'events': self.action}
        elif name == 'core_get_fragment':
            self.assertEqual(call['args']['contextid'], 600)
            self.assertEqual(call['args']['args'], [{'name': 'sectionid', 'value': 900}])
            data = {'html': self.fragment, 'javascript': SECRET}
        else:
            self.fail('Unexpected method')
        return Response(data=[{'error': False, 'data': data}])

    def read(self):
        return AssignmentReader(self.client).read((42,))

    def item(self):
        result = self.read()
        self.assertEqual(len(result.assignments), 1, result.diagnostics)
        return result.assignments[0]

    def detail_calls(self):
        return [c for c in self.calls if c[0] == 'GET' and '/mod/assign/' in c[1]]

    def test_encoded_and_direct_object_state(self):
        for encoded in (True, False):
            with self.subTest(encoded=encoded):
                self.encoded = encoded
                item = self.item()
                self.assertEqual((item.course_id, item.cmid, item.module_type), (42, 10, 'assign'))
                self.assertEqual(item.title, 'Any title')

    def test_course_names_exact_partial_accents_case_and_commas(self):
        self.http_override[BASE + 'my/'] = Response(AUTH +
            '<a href="/moodle/course/view.php?id=42">Orvosi kémia, I. (2026/27)</a>')
        for query in ('Orvosi kémia, I. (2026/27)', '  ORVOSI   KEMIA ', 'kémia'):
            with self.subTest(query=query):
                result = AssignmentReader(self.client).read(course_names=(query,))
                self.assertEqual(result.status, 'complete')
                self.assertEqual(result.course_ids, (42,))
                self.assertEqual(len(result.assignments), 1)

    def test_exact_course_name_precedes_partial_matches(self):
        self.http_override[BASE + 'my/'] = Response(AUTH +
            '<a href="/moodle/course/view.php?id=42">Orvosi kémia</a>'
            '<a href="/moodle/course/view.php?id=43">Orvosi kémia II.</a>')
        result = AssignmentReader(self.client).read(course_names=('Orvosi kemia',))
        self.assertEqual(result.course_ids, (42,))

    def test_ambiguous_names_and_unknown_names_do_not_fetch_assignments(self):
        self.http_override[BASE + 'my/'] = Response(AUTH +
            '<a href="/moodle/course/view.php?id=42">Orvosi kémia I.</a>'
            '<a href="/moodle/course/view.php?id=43">Orvosi kémia II.</a>')
        result = AssignmentReader(self.client).read(course_names=('kemia', 'unknown'))
        self.assertEqual(result.status, 'selection_required')
        self.assertEqual([c.course_id for c in result.course_matches[0].choices], [42, 43])
        self.assertEqual(result.course_matches[1].choices, ())
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(result.assignments, ())

    def test_duplicate_names_require_explicit_choice(self):
        self.http_override[BASE + 'my/'] = Response(AUTH +
            '<a href="/moodle/course/view.php?id=42">Course</a>'
            '<a href="/moodle/course/view.php?id=43">Course</a>')
        result = AssignmentReader(self.client).read(course_names=('Course',))
        self.assertEqual(result.status, 'selection_required')
        self.assertEqual(len(result.course_matches[0].choices), 2)

    def test_multiple_names_for_same_course_are_deduplicated(self):
        result = AssignmentReader(self.client).read(course_names=('Test course', 'course'))
        self.assertEqual(result.course_ids, (42,))
        self.assertEqual(len(result.assignments), 1)

    def test_invalid_name_selection_makes_no_requests(self):
        for names in ((), ('',), (' ',), (42,), ('x' * 301,), ('course',) * 6):
            self.assertEqual(AssignmentReader(self.client).read(course_names=names).status, 'partial')
        self.assertEqual(self.calls, [])

    def test_malformed_envelopes_and_state(self):
        for bad in ({}, [], [None], [{'error': 'false', 'data': self.state}],
                    [{'error': False, 'data': '{'}], [{'error': False, 'data': []}],
                    [{'error': False, 'data': {'course': {'id': 42}, 'cm': [], 'section': {}}}]):
            with self.subTest(shape=type(bad).__name__):
                self.override['core_courseformat_get_state'] = bad
                result = self.read()
                self.assertEqual(result.status, 'partial')
                self.assertEqual(result.assignments, ())

    def test_classifier_ignores_localized_name_and_title(self):
        self.state['cm'] = [module(10, name='No task keywords', modname='Feladat'),
                            module(11, modname='Something else')]
        for n, kind in enumerate(('quiz', 'forum', 'workshop', 'attendance', 'resource', 'subsection'), 20):
            self.state['cm'].append(module(n, module=kind, modname='Assignment', name='Assignment Due'))
        self.assertEqual([a.cmid for a in self.read().assignments], [10, 11])

    def test_duplicate_cmid_and_subsection_child(self):
        self.state['cm'] = [module(20, module='subsection'), module(), module()]
        self.state['section'][0]['parentsectionid'] = '800'
        self.assertEqual(len(self.read().assignments), 1)

    def test_conflicting_duplicate_is_not_guessed(self):
        self.state['cm'].append(module(name='Different'))
        self.assertIn('ambiguous_module', self.read().diagnostics)

    def test_course_mismatch(self):
        self.state['course']['id'] = 99
        self.assertIn('course_mismatch', self.read().diagnostics)

    def test_undiscovered_course_never_requested(self):
        result = AssignmentReader(self.client).read((999,))
        self.assertEqual(result.status, 'partial')
        self.assertEqual(len(self.calls), 1)

    def test_url_validation(self):
        for url in ('https://evil.example/mod/assign/view.php?id=10', BASE + 'mod/quiz/view.php?id=10',
                    BASE + 'mod/assign/view.php?id=11', BASE + 'mod/assign/view.php?id=10&sesskey=' + SECRET,
                    BASE + 'mod/assign/view.php?id=10&id=11', BASE.replace('https:', 'http:') + 'mod/assign/view.php?id=10'):
            with self.subTest(url_kind='invalid'):
                self.state['cm'][0]['url'] = url
                self.assertEqual(self.read().status, 'partial')
        self.state['cm'][0]['url'] = '/moodle/mod/assign/view.php?id=10'
        self.assertEqual(self.item().url, BASE + 'mod/assign/view.php?id=10')

    def test_invalid_ids(self):
        for value in (True, 0, -1, '10&x=y', '1.0', None):
            self.assertEqual(AssignmentReader(self.client).read((value,)).status, 'partial')

    def test_restricted_identity_retained_no_detail(self):
        self.state['cm'][0].update(visible=True, uservisible=False)
        item = self.item()
        self.assertTrue(item.visible)
        self.assertFalse(item.user_visible)
        self.assertIn('detail_read_skipped', item.diagnostics)
        self.assertEqual(self.detail_calls(), [])

    def test_completion_values_and_absence(self):
        for value in (0, 1, None):
            with self.subTest(completion=value):
                self.state['cm'][0]['completionstate'] = value
                self.assertEqual(self.item().completion_state, value)

    def test_upcoming_and_action_independently_supply_due(self):
        for source in ('upcoming', 'action'):
            with self.subTest(source=source):
                self.upcoming = [event()] if source == 'upcoming' else []
                self.action = [event()] if source == 'action' else []
                item = self.item()
                self.assertEqual(item.due_at.isoformat(), '2026-10-04T23:59:00+02:00')
                self.assertEqual(item.field_provenance[0].source_type, 'calendar_' + source)

    def test_equal_due_candidates_deduplicated_with_both_sources(self):
        self.upcoming = [event(), event()]
        self.action = [event()]
        item = self.item()
        self.assertEqual(len(item.field_provenance), 2)  # one per source, one shared instant
        self.assertEqual(len({p.instant for p in item.field_provenance}), 1)

    def test_feed_omissions_keep_completed_and_undated_inventory(self):
        self.state['cm'] = [module(10, completionstate=1), module(11)]
        self.action = [event(11)]
        items = self.read().assignments
        self.assertEqual(len(items), 2)
        self.assertIsNone(items[0].due_at)
        self.assertIn('calendar_action_due_omitted', items[0].diagnostics)

    def test_non_due_events_and_auxiliary_times_ignored(self):
        for overrides in ({'eventtype': 'expectcompletionon'}, {'modulename': 'attendance'},
                          {'modulename': 'quiz'}, {'modulename': 'forum'}, {'modulename': 'workshop'},
                          {'timestart': None, 'timesort': 1791151140, 'overdue': True},
                          {'timestart': None, 'timeusermidnight': 1791151140}, {'timeduration': 60}):
            with self.subTest(overrides=overrides):
                self.upcoming = [event(**overrides)]
                self.assertIsNone(self.item().due_at)

    def test_event_join_uses_url_and_course_not_instance(self):
        self.upcoming = [event(instance=777)]
        self.assertIsNotNone(self.item().due_at)
        for overrides in ({'course': {'id': 99}}, {'course': None}, {'url': BASE + 'mod/assign/view.php?id=99'},
                          {'url': 'https://evil.example/?id=10'},
                          {'action': {'url': BASE + 'mod/assign/view.php?id=11'}}):
            self.upcoming = [event(**overrides)]
            self.assertIsNone(self.item().due_at)

    def test_calendar_conflict_remains_explicit(self):
        self.upcoming = [event()]
        self.action = [event(stamp=1793573940)]
        self.details[10] = detail(10, 'Due: Sunday, 4 October 2026, 11:59 PM')
        item = self.item()
        self.assertIsNone(item.due_at)
        self.assertIn('calendar_conflict', item.diagnostics)
        self.assertEqual(len(self.detail_calls()), 1)

    def test_english_opened_opens_and_due_use_budapest(self):
        for label in ('Opened', 'Opens'):
            self.content = card(dates=f'{label}: Wednesday, 2 September 2026, 12:00 AM Due: Sunday, 4 October 2026, 11:59 PM')
            item = self.item()
            self.assertEqual(item.opens_at.isoformat(), '2026-09-02T00:00:00+02:00')
            self.assertEqual(item.due_at.isoformat(), '2026-10-04T23:59:00+02:00')
            self.assertEqual([p.local_value for p in item.field_provenance], ['2026-09-02T00:00:00', '2026-10-04T23:59:00'])
            self.assertTrue(all(p.language == 'en' for p in item.field_provenance))
            self.assertNotIn('html_timezone_unresolved', item.diagnostics)
            self.assertTrue(all(p.timezone_basis == 'user_specified_Europe/Budapest' for p in item.field_provenance))
            self.assertEqual(self.detail_calls(), [])

    def test_hungarian_opening_and_due(self):
        self.content = card(dates='Nyitva: 2026. szeptember 14., hétfő, 00:00 Esedékes: 2026. október 10., szombat, 00:00')
        item = self.item()
        self.assertEqual([p.local_value for p in item.field_provenance], ['2026-09-14T00:00:00', '2026-10-10T00:00:00'])
        self.assertTrue(all(p.language == 'hu' for p in item.field_provenance))
        self.assertEqual(item.opens_at.isoformat(), '2026-09-14T00:00:00+02:00')
        self.assertEqual(item.due_at.isoformat(), '2026-10-10T00:00:00+02:00')

    def test_html_dates_cross_summer_winter_boundary(self):
        self.content = card(dates='Opens: Monday, 5 October 2026, 12:00 AM Due: Sunday, 1 November 2026, 11:59 PM')
        item = self.item()
        self.assertEqual(item.opens_at.isoformat(), '2026-10-05T00:00:00+02:00')
        self.assertEqual(item.due_at.isoformat(), '2026-11-01T23:59:00+01:00')

    def test_rejected_calendar_does_not_hide_html_dates(self):
        self.upcoming = [event(action={'url': BASE + 'mod/assign/view.php?id=10&action=editsubmission'})]
        self.content = card(dates='Opened: Wednesday, 2 September 2026, 12:00 AM Due: Sunday, 4 October 2026, 11:59 PM')
        result = self.read()
        self.assertIn('calendar_candidate_rejected', result.diagnostics)
        item = result.assignments[0]
        self.assertEqual(item.opens_at.isoformat(), '2026-09-02T00:00:00+02:00')
        self.assertEqual(item.due_at.isoformat(), '2026-10-04T23:59:00+02:00')
        self.assertNotIn('due_unresolved', item.diagnostics)

    def test_missing_opening_and_no_block_stay_null(self):
        self.content = card()
        item = self.item()
        self.assertIsNone(item.opens_at)
        self.assertFalse(any(p.field == 'opens_at' for p in item.field_provenance))
        self.content = '<p>Due: Sunday, 4 October 2026, 11:59 PM</p>'
        item = self.item()
        self.assertEqual(item.field_provenance, ())
        self.assertIn('no_dates_exposed', item.diagnostics)

    def test_no_wrapper_sibling_or_nested_module_inheritance(self):
        block = '<div data-region="activity-dates">Due: Sunday, 4 October 2026, 11:59 PM</div>'
        self.content = '<li class="activity modtype_subsection" id="module-20">' + block + card(11) + '</li>'
        self.content += '<li class="activity modtype_assign" id="module-10">' + card(12) + '</li>'
        self.assertEqual(self.item().field_provenance, ())

    def test_tiles_inventory_and_real_section_id(self):
        self.format = 'tiles'
        self.fragment = card(dates='Opens: Monday, 5 October 2026, 12:00 AM Due: Sunday, 1 November 2026, 11:59 PM')
        item = self.item()
        self.assertEqual(item.cmid, 10)
        self.assertEqual(item.field_provenance[0].source_type, 'tiles_fragment_activity_dates')
        self.assertTrue(any(c[0] == 'POST' and c[2]['json'][0]['methodname'] == 'core_get_fragment' for c in self.calls))

    def test_dateless_tiles_remains_null(self):
        self.format = 'tiles'
        self.fragment = '<li class="activity modtype_assign" data-cmid="10"></li>'
        self.assertIsNone(self.item().due_at)

    def test_detail_fallback_and_page_identity(self):
        self.details[10] = detail(10, 'Due: Sunday, 4 October 2026, 11:59 PM')
        item = self.item()
        self.assertEqual(item.field_provenance[0].source_type, 'assignment_detail_activity_dates')
        self.details[10] = detail(11, 'Due: Sunday, 4 October 2026, 11:59 PM')
        self.assertEqual(self.item().field_provenance, ())

    def test_dst_and_calendar_not_blocked_by_html_timezone(self):
        self.content = card()
        for stamp, expected_offset in ((1791151140, 2), (1793573940, 1)):
            self.upcoming = [event(stamp=stamp)]
            item = self.item()
            self.assertEqual(item.due_at.utcoffset(), timedelta(hours=expected_offset))
            self.assertIsNone(item.opens_at)

    def test_missing_timezone_database_preserves_inventory_as_partial(self):
        self.upcoming = [event()]
        with patch('moodle_acquisition.assignments.ZoneInfo', side_effect=ZoneInfoNotFoundError()):
            result = self.read()
        self.assertEqual(len(result.assignments), 1)
        self.assertIsNone(result.assignments[0].due_at)
        self.assertIn('timezone_data_unavailable', result.diagnostics)
        self.assertEqual(result.status, 'partial')

    def test_tiles_fills_missing_opening_before_detail(self):
        self.format = 'tiles'
        self.content = card()
        self.fragment = card(dates='Opened: Wednesday, 2 September 2026, 12:00 AM')
        item = self.item()
        self.assertTrue(any(p.source_type == 'tiles_fragment_activity_dates' and p.field == 'opens_at'
                            for p in item.field_provenance))
        self.assertEqual(self.detail_calls(), [])

    def test_expiry_after_inventory_preserves_partial_assignments(self):
        self.override['core_calendar_get_calendar_upcoming_view'] = [
            {'error': True, 'exception': {'errorcode': 'invalidsesskey', 'message': SECRET}}]
        result = self.read()
        self.assertEqual(result.status, 'authentication_required')
        self.assertEqual(len(result.assignments), 1)
        self.assertEqual(self.detail_calls(), [])
        self.assertNotIn(SECRET, repr(result))

    def test_cross_origin_redirect_never_followed(self):
        self.http_override[BASE + 'course/view.php?id=42'] = Response(status=302, location='https://evil.example/' + SECRET)
        result = self.read()
        self.assertIn('redirect_rejected', result.diagnostics)
        self.assertTrue(all(c[1].startswith(BASE) for c in self.calls))
        self.assertNotIn(SECRET, repr(result))

    def test_expired_html_and_exception_sanitized(self):
        for value in (Response('<input name="password" value="' + SECRET + '">'), RuntimeError(SECRET)):
            self.http_override[BASE + 'my/'] = value
            with self.assertNoLogs(level='DEBUG'):
                result = self.read()
            self.assertNotEqual(result.status, 'complete')
            self.assertNotIn(SECRET, repr(result))

    def test_unsupported_calendar_shape_retains_inventory(self):
        self.override['core_calendar_get_calendar_upcoming_view'] = [{'error': False, 'data': {'events': SECRET}}]
        result = self.read()
        self.assertEqual(result.status, 'partial')
        self.assertEqual(len(result.assignments), 1)
        self.assertNotIn(SECRET, repr(result))

    def test_cancel_and_request_budget(self):
        reader = AssignmentReader(self.client, lambda: True)
        self.assertEqual(reader.read((42,)).status, 'cancelled')
        self.assertEqual(self.calls, [])
        reader = AssignmentReader(self.client)
        reader.transport.remaining = 3
        result = reader.read((42,))
        self.assertIn('read_limit', result.diagnostics)
        self.assertEqual(len(result.assignments), 1)

    def test_transport_denies_write_methods_and_paths(self):
        transport = AssignmentTransport(self.client)
        with self.assertRaises(ReadFailure):
            transport.ajax('core_calendar_delete_calendar_events', {}, CONFIG)
        with self.assertRaises(ReadFailure):
            transport.fetch('POST', BASE + 'mod/assign/view.php?id=10')
        with self.assertRaises(ReadFailure):
            transport.fetch('GET', BASE + 'login/logout.php')
        self.assertEqual(self.calls, [])

    def test_immutable_sanitized_result(self):
        self.state['cm'][0]['name'] = '<b>Safe</b><input value="' + SECRET + '"><script>' + SECRET + '</script>'
        self.action = [event(description=SECRET, editurl='https://evil.example/' + SECRET)]
        result = self.read()
        self.assertNotIn(SECRET, repr(result))
        self.assertNotIn('<b>', repr(result))
        with self.assertRaises(AttributeError):
            result.assignments[0].title = 'changed'


if __name__ == '__main__':
    unittest.main()
