"""Run only the imported synthetic suites; block live socket/credential access."""
import unittest
from unittest.mock import patch


if __name__ == '__main__':
    with patch('socket.socket.connect', side_effect=AssertionError('No live network in imported tests')), \
         patch('dotenv.load_dotenv', side_effect=AssertionError('No credential-file reads in imported tests')):
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            'moodle_acquisition_tests.test_engine',
            'moodle_acquisition_tests.test_resolution',
            'moodle_acquisition_tests.test_kaltura',
            'moodle_acquisition_tests.test_bundle',
            'moodle_acquisition_tests.test_assignments',
        ])
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        raise SystemExit(not result.wasSuccessful())
