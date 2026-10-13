"""Power API is always injected: never change real Windows power state here."""
import unittest
from unittest.mock import Mock
from companion.sleep_inhibitor import SleepInhibitor


class SleepInhibitorCheck(unittest.TestCase):
    def test_scoped_idempotent_system_only_request(self):
        call = Mock(return_value=1)
        power = SleepInhibitor(platform='win32', execution_state=call)
        power.acquire()
        power.acquire()
        self.assertTrue(power.active)
        call.assert_called_once_with(0x80000001)
        power.release()
        power.release()
        self.assertFalse(power.active)
        self.assertEqual([args.args[0] for args in call.call_args_list], [0x80000001, 0x80000000])

    def test_unsupported_and_api_failure_are_nonfatal(self):
        for platform, call in [('linux', Mock()), ('win32', Mock(return_value=0)),
                               ('win32', Mock(side_effect=OSError('private detail')))]:
            power = SleepInhibitor(platform=platform, execution_state=call)
            power.acquire()
            self.assertFalse(power.active)
            self.assertIn('unavailable', power.status)
            self.assertNotIn('private', power.status)
            power.release()
            if platform == 'linux':
                call.assert_not_called()

    def test_release_failure_is_reported_and_can_be_retried_on_close(self):
        call = Mock(side_effect=[1, 0, 1])
        power = SleepInhibitor(platform='win32', execution_state=call)
        power.acquire()
        power.release()
        self.assertTrue(power.active)
        self.assertIn('release failed', power.status)
        power.release()
        self.assertFalse(power.active)


if __name__ == '__main__':
    unittest.main()
