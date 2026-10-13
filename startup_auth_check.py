"""Offline startup wiring and shared credential-source checks; no live login."""
import os
import unittest
from unittest.mock import patch

from companion.moodle_connect import configured_credentials
import neptun_app


class StartupAuthCheck(unittest.TestCase):
    def test_moodle_uses_neptun_source_even_when_old_moodle_settings_differ(self):
        with patch('dotenv.load_dotenv'), patch('truststore.inject_into_ssl'), patch.dict(os.environ, {
            'NEPTUN_USERNAME': 'synthetic-university-user',
            'NEPTUN_PASSWORD': 'synthetic-university-password',
            'MOODLE_USERNAME': 'synthetic-obsolete-user',
            'MOODLE_PASSWORD': 'synthetic-obsolete-password',
        }), patch('moodle_acquisition.auth.load_credentials', side_effect=AssertionError('Wrong credential source')):
            self.assertTrue(configured_credentials() == ('synthetic-university-user', 'synthetic-university-password'))

    def test_neptun_credentials_suffice_without_moodle_settings(self):
        with patch('dotenv.load_dotenv'), patch('truststore.inject_into_ssl'), patch.dict(os.environ, {
            'NEPTUN_USERNAME': 'synthetic-user', 'NEPTUN_PASSWORD': 'synthetic-password',
        }, clear=True):
            self.assertTrue(configured_credentials() == ('synthetic-user', 'synthetic-password'))

    def test_missing_neptun_settings_do_not_fall_back_to_another_account(self):
        with patch('dotenv.load_dotenv'), patch('truststore.inject_into_ssl'), patch.dict(os.environ, {
            'MOODLE_USERNAME': 'synthetic-old-user', 'MOODLE_PASSWORD': 'synthetic-old-password',
        }, clear=True):
            with self.assertRaises(RuntimeError):
                configured_credentials()

    def test_main_schedules_both_login_coordinators_without_a_click(self):
        # Exercise production wiring without creating browsers or reading config.
        names = ('QApplication', 'MainWindow', 'SessionController', 'BrowserLoginService',
                 'LoginCoordinator', 'BrowserKeepalive', 'MoodleSessionController',
                 'MoodleBrowserLoginCoordinator', 'MoodleConnectCoordinator')
        patches = [patch.object(neptun_app, name) for name in names]
        mocks = {name: p.start() for name, p in zip(names, patches)}
        try:
            mocks['QApplication'].return_value.exec.return_value = 0
            with patch.object(neptun_app.QTimer, 'singleShot') as scheduled:
                self.assertEqual(neptun_app.main([]), 0)
            neptun = mocks['LoginCoordinator'].return_value
            moodle = mocks['MoodleConnectCoordinator'].return_value
            neptun.prepare.assert_not_called()
            moodle.connect_moodle.assert_not_called()
            self.assertEqual(scheduled.call_args.args[0], 0)
            scheduled.call_args.args[1]()
            neptun.prepare.assert_called_once_with()
            moodle.connect_moodle.assert_called_once_with()
            mocks['MainWindow'].return_value.show.assert_called_once_with()
        finally:
            for p in reversed(patches):
                p.stop()

    def test_scheduled_mode_restores_preset_then_reuses_normal_authentication(self):
        names = ('QApplication', 'MainWindow', 'SessionController', 'BrowserLoginService',
                 'LoginCoordinator', 'BrowserKeepalive', 'MoodleSessionController',
                 'MoodleBrowserLoginCoordinator', 'MoodleConnectCoordinator')
        patches = [patch.object(neptun_app, name) for name in names]
        mocks = {name: p.start() for name, p in zip(names, patches)}
        try:
            with patch.object(neptun_app.QTimer, 'singleShot') as scheduled:
                neptun_app.main(['--resume-registration-preset', 'a' * 32])
            scheduled.call_args.args[1]()
            preset = mocks['SessionController'].return_value.enable_registration_presets.return_value
            preset.restore.assert_called_once_with('a' * 32)
            preset.bind_login.assert_called_once_with(mocks['LoginCoordinator'].return_value)
            mocks['LoginCoordinator'].return_value.prepare.assert_called_once_with()
            mocks['MoodleConnectCoordinator'].return_value.connect_moodle.assert_called_once_with()
        finally:
            for p in reversed(patches):
                p.stop()


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('No external network')):
        unittest.main()
