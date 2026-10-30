"""Offline full-pipeline checks for automatic TOTP at the existing auth boundary."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import logging
import os
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

import pyotp
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel

from companion.login import LoginOverlay
from totp import TotpConfig
from totp.auto_login import TotpCodeDecision, TotpCodeProvider


SECRET = 'JBSWY3DPEHPK3PXP'


class MemoryStore:
    def __init__(self, config=None, failure=None):
        self.config = config
        self.failure = failure
        self.deleted = 0

    def load(self):
        if self.failure:
            raise self.failure
        return self.config

    def save(self, config):
        self.config = config

    def delete(self):
        self.deleted += 1
        self.config = None


class AuthBoundary(QObject):
    login_finished = Signal(bool, str)
    ready_changed = Signal(bool)
    stage_changed = Signal(str)
    statuses_changed = Signal(str, str)

    def __init__(self, ready=False):
        super().__init__()
        self.ready = ready
        self.busy = False
        self.phase = 'ready' if ready else 'preparing'
        self.stage = 'Ready for TOTP' if ready else 'Preparing'
        self.neptun_status = self.api_status = 'awaiting TOTP' if ready else 'preparing'
        self.can_retry = False
        self.codes = []
        self.retries = 0

    def login(self, code):
        self.codes.append(code)
        self.ready = False
        self.busy = True
        self.phase = 'signing'
        self.ready_changed.emit(False)

    def finish(self, success, message=''):
        self.busy = False
        self.phase = 'connected' if success else 'failed'
        self.can_retry = not success
        self.login_finished.emit(success, message)

    def retry(self):
        self.retries += 1
        self.ready = False
        self.busy = True
        self.phase = 'preparing'
        self.ready_changed.emit(False)

    def become_ready(self):
        self.ready = True
        self.busy = False
        self.phase = 'ready'
        self.stage = 'Ready for TOTP'
        self.ready_changed.emit(True)


class SequenceProvider:
    def __init__(self, *decisions):
        self.decisions = list(decisions)
        self.calls = 0

    def resolve(self):
        self.calls += 1
        return self.decisions.pop(0)


class TotpAutoLoginChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def config(self):
        return TotpConfig(SECRET, digits=6, period=30, algorithm='SHA1')

    def overlay(self, boundary, store, provider=None):
        widget = LoginOverlay(boundary, totp_store=store, totp_provider=provider)
        self.addCleanup(widget.close)
        return widget

    def test_no_stored_totp_preserves_manual_boundary(self):
        boundary = AuthBoundary(True)
        overlay = self.overlay(boundary, MemoryStore())
        self.assertTrue(overlay.code.isVisible())
        overlay.code.setText('123456')
        overlay.submit()
        self.assertEqual(boundary.codes, ['123456'])

    def test_stored_totp_generates_one_code_at_existing_boundary(self):
        moment = 1_700_000_000
        boundary = AuthBoundary(True)
        self.overlay(boundary, MemoryStore(self.config()),
                     TotpCodeProvider(MemoryStore(self.config()), clock=lambda: moment))
        self.assertEqual(boundary.codes, [pyotp.TOTP(SECRET).at(moment)])

    def test_near_expiry_wait_is_nonblocking_then_submits_fresh_code(self):
        clock = [1_700_000_005.0]  # exactly five seconds remain
        store = MemoryStore(self.config())
        provider = TotpCodeProvider(store, clock=lambda: clock[0])
        boundary = AuthBoundary(True)
        scheduled = []
        with patch.object(__import__('companion.login', fromlist=['QTimer']).QTimer, 'singleShot',
                          side_effect=lambda delay, callback: scheduled.append((delay, callback))):
            self.overlay(boundary, store, provider)
        self.assertEqual(boundary.codes, [])
        self.assertEqual(len(scheduled), 1)
        self.assertGreaterEqual(scheduled[0][0], 100)
        clock[0] = 1_700_000_010.0
        scheduled[0][1]()
        self.assertEqual(boundary.codes, [pyotp.TOTP(SECRET).at(clock[0])])

    def test_automatic_success_continues_normal_completion(self):
        boundary = AuthBoundary(True)
        overlay = self.overlay(boundary, MemoryStore(self.config()),
                               SequenceProvider(TotpCodeDecision('ready', '654321')))
        boundary.finish(True)
        self.assertTrue(overlay.isHidden())
        self.assertEqual(boundary.codes, ['654321'])

    def test_rejection_is_one_attempt_preserves_store_and_falls_back_manual(self):
        store = MemoryStore(self.config())
        boundary = AuthBoundary(True)
        provider = SequenceProvider(TotpCodeDecision('ready', '654321'))
        overlay = self.overlay(boundary, store, provider)
        boundary.finish(False, 'raw server detail')
        self.assertEqual(boundary.codes, ['654321'])
        self.assertEqual(provider.calls, 1)
        self.assertEqual(store.config.secret, SECRET)
        self.assertEqual(store.deleted, 0)
        self.assertIn('Enter the code manually', overlay.error.text())
        boundary.retry()
        boundary.become_ready()
        self.assertEqual(provider.calls, 1)
        self.assertTrue(overlay.code.isVisible())
        overlay.code.setText('123456')
        overlay.submit()
        self.assertEqual(boundary.codes, ['654321', '123456'])

    def test_manual_override_skips_automatic_for_attempt(self):
        boundary = AuthBoundary(False)
        provider = SequenceProvider(TotpCodeDecision('ready', '654321'))
        overlay = self.overlay(boundary, MemoryStore(self.config()), provider)
        overlay.manual_override.click()
        boundary.become_ready()
        self.assertEqual(provider.calls, 0)
        self.assertEqual(boundary.codes, [])
        self.assertTrue(overlay.code.isVisible())
        overlay.code.setText('123456')
        overlay.submit()
        boundary.finish(True)
        boundary.become_ready()
        self.assertEqual(provider.calls, 1)
        self.assertEqual(boundary.codes, ['123456', '654321'])

    def test_load_failure_and_malformed_config_fall_back_safely(self):
        for store in (MemoryStore(failure=RuntimeError('contains ' + SECRET)),
                      MemoryStore(TotpConfig('NOT-BASE32', digits=6, period=30, algorithm='SHA1'))):
            with self.subTest(store=type(store.failure).__name__ if store.failure else 'malformed'):
                boundary = AuthBoundary(True)
                overlay = self.overlay(boundary, store)
                self.assertEqual(boundary.codes, [])
                self.assertTrue(overlay.code.isVisible())
                visible = ' '.join(label.text() for label in overlay.findChildren(QLabel))
                self.assertNotIn(SECRET, visible)

    def test_server_failure_has_no_retry_loop_or_credential_deletion(self):
        store = MemoryStore(self.config())
        boundary = AuthBoundary(True)
        provider = SequenceProvider(TotpCodeDecision('ready', '654321'))
        overlay = self.overlay(boundary, store, provider)
        boundary.finish(False, 'network unavailable')
        self.app.processEvents()
        self.assertEqual(boundary.retries, 0)
        self.assertEqual(boundary.codes, ['654321'])
        self.assertEqual(store.deleted, 0)
        self.assertNotIn('network unavailable', overlay.error.text())

    def test_dry_run_output_and_logs_do_not_contain_credentials(self):
        boundary = AuthBoundary(True)
        store = MemoryStore(self.config())
        generated = pyotp.TOTP(SECRET).at(1_700_000_000)
        output = StringIO()
        handler = logging.StreamHandler(output)
        logging.getLogger().addHandler(handler)
        try:
            with redirect_stdout(output), redirect_stderr(output):
                self.overlay(boundary, store,
                             TotpCodeProvider(store, clock=lambda: 1_700_000_000))
        finally:
            logging.getLogger().removeHandler(handler)
        text = output.getvalue()
        self.assertNotIn(SECRET, text)
        self.assertNotIn(generated, text)
        self.assertNotIn('otpauth://', text)


if __name__ == '__main__':
    unittest.main()
