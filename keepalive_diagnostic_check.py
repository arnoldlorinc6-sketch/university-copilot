"""Offline checks of real refresh instrumentation and report privacy boundaries."""
import importlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication
from requests.exceptions import ConnectionError, Timeout
from companion.keepalive import _RefreshWorker
from companion.keepalive_diagnostic import DiagnosticReport, context_result, sanitize
from companion.session_access import SessionAccess


class DiagnosticCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])
        with patch('dotenv.load_dotenv'), patch('truststore.inject_into_ssl'):
            cls.module = importlib.import_module('neptun_session')

    def measure(self, refresh_status=200, probe_status=200, token='synthetic-new', failure=None):
        session = Mock()
        session.headers = {'Authorization': 'Bearer synthetic-old'}
        session.post.return_value = Mock(status_code=refresh_status, text='sensitive raw body')
        session.post.return_value.json.return_value = dict(accessToken=token, sessionTimeoutInMinutes=30)
        probe = Mock(status_code=probe_status)
        def get(url, **kwargs):
            self.assertEqual(url, self.module.BASE_URL + '/Calendar/GetNewAllAppointmentInvitations')
            self.assertEqual(session.headers['Authorization'], 'Bearer synthetic-new')
            self.assertEqual(kwargs, dict(timeout=15, allow_redirects=False, stream=True))
            if failure:
                raise failure
            return probe
        session.get.side_effect = get
        worker = _RefreshWorker(None, SessionAccess(session), 1)
        worker.run()
        session.post.assert_called_once_with(self.module.BASE_URL + '/Account/GetNewTokens', json={}, timeout=15, allow_redirects=False)
        probe.json.assert_not_called()
        return worker, session, probe

    def test_refreshed_authorization_used_for_status_only_probe(self):
        worker, session, probe = self.measure()
        self.assertTrue(worker.ok)
        self.assertEqual(worker.diagnostic, dict(refresh_http_status=200, new_token_received=True,
            session_timeout_minutes=30, calendar_activity_http_status=200, ok=True, error_category=None))
        probe.close.assert_called_once()

    def test_status_categories_and_probe_not_sent_after_refresh_failure(self):
        for status, category in ((401, 'http_401'), (403, 'http_403'), (503, 'http_5xx')):
            with self.subTest(status=status):
                worker, session, _ = self.measure(refresh_status=status)
                self.assertFalse(worker.ok)
                self.assertEqual(worker.diagnostic['error_category'], category)
                session.get.assert_not_called()
                self.assertNotIn('sensitive', repr(worker.diagnostic))
                worker, _, _ = self.measure(probe_status=status)
                self.assertFalse(worker.ok)
                self.assertTrue(worker.diagnostic['new_token_received'])
                self.assertEqual(worker.diagnostic['error_category'], category)

    def test_missing_token_and_network_errors(self):
        worker, session, _ = self.measure(token=None)
        self.assertFalse(worker.ok)
        self.assertEqual(worker.diagnostic['error_category'], 'missing_token')
        session.get.assert_not_called()
        for failure, category in ((ConnectionError('secret'), 'network_error'), (Timeout('secret'), 'timeout')):
            worker, _, _ = self.measure(failure=failure)
            self.assertFalse(worker.ok)
            self.assertEqual(worker.diagnostic['error_category'], category)
            self.assertNotIn('secret', repr(worker.diagnostic))

    def test_only_allowlisted_scalars_can_be_persisted(self):
        hostile = dict(refresh_http_status='secret', new_token_received='secret',
            session_timeout_minutes='secret', calendar_activity_http_status=True, ok=True,
            error_category='secret', accessToken='secret', cookies='secret', response={'secret': 'secret'})
        with TemporaryDirectory() as directory:
            report = DiagnosticReport(Path(directory) / 'debug' / 'keepalive_diagnostic.json')
            report.reset()
            report.record(1, 0, hostile, hostile)
            content = report.path.read_text()
            self.assertNotIn('secret', content)
            self.assertNotIn('accessToken', content)
            entry = json.loads(content)[0]
            self.assertEqual(set(entry), {'elapsed_seconds', 'api_agent', 'embedded_browser', 'overall_ok'})
            self.assertEqual(set(entry['api_agent']), set(context_result()))
            self.assertEqual(set(entry['embedded_browser']), set(context_result(True)))
            self.assertFalse(entry['overall_ok'])
            report.record(1, 2, hostile, hostile)
            self.assertEqual(len(json.loads(report.path.read_text())), 1)
            report.reset()
            self.assertEqual(json.loads(report.path.read_text()), [])
        self.assertIsNone(sanitize({'session_timeout_minutes': float('nan')})['session_timeout_minutes'])

    def test_invalid_refresh_response_never_updates_session_or_calls_calendar(self):
        for payload in (None, [], 'private'):
            session = Mock(headers={'Authorization': 'Bearer synthetic-old'})
            session.post.return_value.status_code = 200
            session.post.return_value.json.return_value = payload
            worker = _RefreshWorker(None, SessionAccess(session), 1)
            worker.run()
            self.assertFalse(worker.ok)
            self.assertEqual(worker.diagnostic['error_category'], 'invalid_response')
            self.assertEqual(session.headers['Authorization'], 'Bearer synthetic-old')
            session.get.assert_not_called()
            self.assertNotIn('private', repr(worker.diagnostic))


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('No live network')):
        unittest.main()
