"""Offline checks for optional TOTP enrollment and secure persistence."""
import json
import os
import unittest
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMessageBox
import pyotp

from companion.login import LoginOverlay
from companion.totp_enrollment import DecodeWorker, TotpEnrollmentDialog
from totp import TotpConfig, TotpImportResult, TotpImportStatus, validate_totp_config
from totp.storage import WindowsTotpCredentialStore


SECRET = 'JBSWY3DPEHPK3PXP'
OLD_SECRET = 'KRSXG5DSNFXGOIDB'
URI = pyotp.TOTP(SECRET).provisioning_uri('student@example.test', issuer_name='Synthetic University')


class MemoryStore:
    def __init__(self, config=None):
        self.config = config
        self.saved = []
        self.deleted = 0

    def load(self):
        return self.config

    def save(self, config):
        self.saved.append(config)
        self.config = config

    def delete(self):
        self.deleted += 1
        self.config = None


class FakeController(QObject):
    login_finished = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.submitted = []
        self.ready = True
        self.busy = False

    def login(self, code):
        self.submitted.append(code)


class FakeCredentialError(Exception):
    def __init__(self, winerror=None):
        super().__init__('private native body')
        self.winerror = winerror


class FakeCredApi:
    CRED_TYPE_GENERIC = 1
    CRED_PERSIST_LOCAL_MACHINE = 2

    def __init__(self):
        self.values = {}

    def CredRead(self, target, kind):
        if target not in self.values:
            raise FakeCredentialError(1168)
        return self.values[target]

    def CredWrite(self, value, flags):
        self.values[value['TargetName']] = value

    def CredDelete(self, target, kind):
        if target not in self.values:
            raise FakeCredentialError(1168)
        del self.values[target]


class TotpEnrollmentChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def config(self, secret=SECRET):
        return TotpConfig(secret, 'Synthetic University', 'student@example.test', 6, 30, 'SHA1')

    def dialog(self, store=None, replacing=False):
        dialog = TotpEnrollmentDialog(store or MemoryStore(), replacing)
        self.addCleanup(dialog.close)
        return dialog

    def test_unconfigured_and_configured_screen_states_keep_manual_login(self):
        controller = FakeController()
        empty = LoginOverlay(controller, totp_store=MemoryStore())
        self.addCleanup(empty.close)
        self.assertEqual(empty.automatic_status.text(), 'Not configured')
        self.assertEqual(empty.setup_totp.text(), 'Set up automatic TOTP')
        self.assertFalse(empty.remove_totp.isVisible())
        configured = LoginOverlay(controller, totp_store=MemoryStore(self.config()))
        self.addCleanup(configured.close)
        self.assertEqual(configured.automatic_status.text(), 'Automatic TOTP configured')
        self.assertEqual(configured.setup_totp.text(), 'Replace secret')
        self.assertTrue(configured.code.isEnabled())
        configured.code.setText('123456')
        configured.submit()
        self.assertEqual(controller.submitted, ['123456'])

    def test_setup_button_opens_flow(self):
        overlay = LoginOverlay(FakeController(), totp_store=MemoryStore())
        self.addCleanup(overlay.close)
        overlay.setup_totp.click()
        self.assertIsNotNone(overlay.enrollment_dialog)
        self.assertTrue(overlay.enrollment_dialog.isVisible())
        self.assertFalse(overlay.enrollment_dialog.replacing)

    def test_successful_decode_shows_only_safe_metadata(self):
        dialog = self.dialog()
        result = TotpImportResult(TotpImportStatus.SUCCESS, validate_totp_config(URI))
        dialog._decode_finished(result)
        rendered = ' '.join(label.text() for label in dialog.metadata_values.values())
        self.assertIn('Synthetic University', rendered)
        self.assertIn('student@example.test', rendered)
        self.assertNotIn(SECRET, rendered)
        self.assertNotIn('otpauth://', rendered)

    def test_confirmation_required_and_cancel_persists_nothing(self):
        store = MemoryStore()
        dialog = self.dialog(store)
        dialog._decode_finished(TotpImportResult(TotpImportStatus.SUCCESS, self.config()))
        self.assertEqual(store.saved, [])
        dialog.reject()
        self.assertEqual(store.saved, [])

    def test_explicit_confirmation_saves_secure_store(self):
        store = MemoryStore()
        dialog = self.dialog(store)
        dialog._decode_finished(TotpImportResult(TotpImportStatus.SUCCESS, self.config()))
        dialog.save_button.setEnabled(True)
        dialog.save()
        self.assertEqual(store.config.secret, SECRET)
        self.assertEqual(len(store.saved), 1)

    def test_replace_cancel_keeps_old_and_success_replaces(self):
        store = MemoryStore(self.config(OLD_SECRET))
        cancelled = self.dialog(store, True)
        cancelled._decode_failed()
        cancelled.reject()
        self.assertEqual(store.config.secret, OLD_SECRET)
        replacement = self.dialog(store, True)
        replacement._decode_finished(TotpImportResult(TotpImportStatus.SUCCESS, self.config()))
        replacement.save_button.setEnabled(True)
        replacement.save()
        self.assertEqual(store.config.secret, SECRET)

    def test_remove_deletes_only_totp_store(self):
        store = MemoryStore(self.config())
        controller = FakeController()
        overlay = LoginOverlay(controller, totp_store=store)
        self.addCleanup(overlay.close)
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            overlay.remove_totp_secret()
        self.assertEqual(store.deleted, 1)
        self.assertIsNone(store.config)
        self.assertEqual(controller.submitted, [])

    def test_failure_offers_retry_and_crop(self):
        dialog = self.dialog()
        dialog._decode_finished(TotpImportResult(TotpImportStatus.NO_QR_DETECTED,
                                                  manual_crop_recommended=True))
        self.assertEqual(dialog.pages.currentIndex(), 1)
        self.assertTrue(dialog.another_button.isEnabled())
        self.assertTrue(dialog.crop_button.isEnabled())
        self.assertNotIn(SECRET, dialog.failure.text())

    def test_manual_crop_worker_calls_part_one_crop_api(self):
        worker = DecodeWorker('synthetic.png', (1, 2, 30, 40))
        expected = TotpImportResult(TotpImportStatus.NO_QR_DETECTED)
        received = []
        worker.completed.connect(received.append)
        with patch('companion.totp_enrollment.decode_totp_from_crop', return_value=expected) as decode:
            worker.run()
        decode.assert_called_once_with('synthetic.png', (1, 2, 30, 40))
        self.assertEqual(received, [expected])

    def test_preview_rolls_over_and_disables_near_boundary(self):
        dialog = self.dialog()
        dialog._config = self.config()
        previews = [type('Preview', (), {'code': '111111', 'seconds_remaining': 4})(),
                    type('Preview', (), {'code': '222222', 'seconds_remaining': 30})()]
        with patch('companion.totp_enrollment.generate_totp_preview', side_effect=previews):
            dialog.refresh_preview()
            self.assertEqual(dialog.preview_code.text(), '111111')
            self.assertFalse(dialog.save_button.isEnabled())
            dialog.refresh_preview()
            self.assertEqual(dialog.preview_code.text(), '222222')
            self.assertTrue(dialog.save_button.isEnabled())

    def test_windows_store_round_trip_and_minimal_record(self):
        api = FakeCredApi()
        store = WindowsTotpCredentialStore()
        with patch.object(store, '_api', return_value=api):
            store.save(self.config())
            raw = api.values[store.target]['CredentialBlob']
            record = json.loads(raw)
            self.assertEqual(set(record), {'version', 'secret', 'digits', 'period', 'algorithm'})
            loaded = store.load()
            self.assertEqual(loaded.secret, SECRET)
            store.delete()
            self.assertIsNone(store.load())

    def test_safe_repr_and_visible_text_do_not_leak_uri(self):
        dialog = self.dialog()
        config = validate_totp_config(URI)
        dialog._decode_finished(TotpImportResult(TotpImportStatus.SUCCESS, config))
        visible = ' '.join(label.text() for label in dialog.findChildren(type(dialog.preview_code)))
        self.assertNotIn(SECRET, visible)
        self.assertNotIn(URI, visible)
        self.assertNotIn(SECRET, repr(config))


if __name__ == '__main__':
    unittest.main()
