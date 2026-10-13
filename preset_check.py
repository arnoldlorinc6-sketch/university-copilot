"""Offline preset checks. --native checks COM definitions/DPAPI, never registers a task."""
import base64
from dataclasses import asdict, replace
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
from PySide6.QtCore import QObject, Signal, QTimer
from PySide6.QtWidgets import QDialog
from registration_check import Base, intent, SECRET
from companion.controller import SessionController
from companion.registration import execute
from companion.registration_presets import (RegistrationPreset, RegistrationPresetStore,
    WindowsDataProtector, PresetError, canonical, decode_preset, REGISTRATION_LATE_GRACE_SECONDS)
from companion.preset_controller import PresetRegistrationController, _PresetCancellation
from companion.windows_registration_task import WindowsRegistrationTaskScheduler
from companion.registration_panel import RegistrationPanel


class FixtureProtector:
    def seal(self, data):
        return hmac.digest(b'offline-fixture-key', data, 'sha256') + data

    def unseal(self, data):
        if not hmac.compare_digest(data[:32], self.seal(data[32:])[:32]):
            raise ValueError()
        return data[32:]


class Scheduler:
    def __init__(self):
        self.tasks = {}
        self.created, self.deleted = [], []
        self.fail = False
        self.delete_fail = False

    def create(self, p):
        if self.fail:
            raise RuntimeError(SECRET)
        self.tasks[p.id] = p
        self.created.append(p.id)

    def inspect(self, p):
        if p.id not in self.tasks:
            raise RuntimeError(SECRET)

    def delete(self, preset_id):
        if self.delete_fail:
            raise RuntimeError(SECRET)
        self.tasks.pop(preset_id, None)
        self.deleted.append(preset_id)


class Login(QObject):
    ready_changed = Signal(bool)
    ready = False


class PresetCheck(Base):
    def setUp(self):
        super().setUp()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = RegistrationPresetStore(self.directory.name, FixtureProtector())
        self.scheduler = Scheduler()
        self.now = 1900000000.0
        self.controllers = []
        self.controller = self.new_controller()
        self.controller.set_plan((intent(),))
        self.controller.set_target(self.now + 900)

    def new_controller(self):
        owner = SessionController()
        owner._session = self.session
        c = PresetRegistrationController(owner, self.store, self.scheduler, clock=lambda: self.now,
                                         sleep_inhibitor=Mock())
        owner._registration = c
        self.controllers.append(c)
        return c

    def tearDown(self):
        for c in self.controllers:
            c.close()

    def reviewed(self):
        self.controller.request_review()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.controller.phase, 'reviewed')

    def arm(self):
        self.reviewed()
        self.controller.arm()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.controller.phase, 'armed')
        return self.controller.preset

    def resume(self, p, authenticated=True, scheduled=True):
        self.controller.close()
        c = self.new_controller()
        if not authenticated:
            c.owner._session = None
        c.restore(p.id if scheduled else None)
        self.wait(lambda: not c.busy)
        c._tick()
        self.wait(lambda: not c.busy)
        return c

    def finish(self, c):
        c._tick()
        self.wait(lambda: not c.busy)

    def test_preflight_never_arms_without_explicit_confirmation(self):
        self.reviewed()
        self.assertEqual(self.store.all(), [])
        self.assertFalse(self.scheduler.tasks)
        with self.assertRaises(ValueError):
            self.controller.set_target(self.now - 1)
            self.controller.arm()

    def test_arm_persists_immutable_authorization(self):
        p = self.arm()
        self.assertEqual(self.store.load(p.id), p)
        self.assertTrue(p.authorized)
        self.assertEqual(p.plan, (intent(),))
        with self.assertRaises(PresetError):
            self.controller.set_plan((intent('B'),))
        with self.assertRaises(PresetError):
            self.controller.set_target(self.now + 2000)
        with self.assertRaises(PresetError):
            self.store.transition(p.id, {'armed'}, 'armed', target=p.target + 60)

    def test_fingerprint_binds_plan_order_courses_and_times(self):
        p = self.arm()
        for changed in (replace(p, plan=(intent('B'),)), replace(p, target=p.target + 1),
                        replace(p, wake_lead=5), replace(p, authorized=False)):
            with self.assertRaises(PresetError):
                decode_preset(asdict(changed))

    def test_no_authentication_or_server_ids_in_persistence(self):
        p = self.arm()
        content = self.store._path(p.id).read_text()
        for forbidden in (SECRET, 'username', 'password', 'TOTP', 'cookies', 'Authorization',
                          'SAMLResponse', 'AuthState', 'RelayState', 'sesskey', 'subjectId', 'courseIds'):
            self.assertNotIn(forbidden, content)

    def test_atomic_failure_preserves_previous_record(self):
        p = self.arm()
        with patch('companion.registration_presets.os.replace', side_effect=OSError(SECRET)):
            with self.assertRaises(OSError):
                self.store.transition(p.id, {'armed'}, 'cancelled')
        self.assertEqual(self.store.load(p.id), p)
        self.assertEqual(list(self.store.root.glob('*.tmp')), [])

    def test_default_and_configurable_wake(self):
        self.assertEqual(self.controller.wake_lead, 10)
        self.assertEqual(self.controller.wake, self.controller.target - 600)
        self.controller.set_wake_lead(3)
        self.assertEqual(self.controller.wake, self.controller.target - 180)
        for invalid in (0, 31, True, 1.5):
            with self.assertRaises(PresetError):
                self.controller.set_wake_lead(invalid)
        self.assertEqual(self.arm().wake_lead, 3)

    def test_past_wake_cannot_arm(self):
        self.controller.set_target(self.now + 30)
        self.reviewed()
        with self.assertRaises(PresetError):
            self.controller.arm()

    def test_task_creation_failure_does_not_arm(self):
        self.scheduler.fail = True
        self.reviewed()
        self.controller.arm()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.controller.phase, 'failed')
        self.assertFalse(self.store.all()[0].authorized)
        self.assertNotIn(SECRET, self.controller.message)

    def test_close_keeps_preset_and_windows_task(self):
        p = self.arm()
        self.assertIn('Preset remains scheduled', self.controller.close_message)
        self.controller.close()
        self.assertEqual(self.store.load(p.id).state, 'armed')
        self.assertIn(p.id, self.scheduler.tasks)

    def test_cancel_removes_task_and_revokes_authorization(self):
        p = self.arm()
        self.controller.disarm()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.store.load(p.id).state, 'cancelled')
        self.assertFalse(self.store.load(p.id).authorized)
        self.assertNotIn(p.id, self.scheduler.tasks)
        self.now = p.target
        self.controller._tick()
        self.assertFalse(self.session.writes)

    def test_reopen_restore_queue_without_rearming(self):
        p = self.arm()
        c = self.resume(p, scheduled=False)
        self.assertEqual(c.plan, p.plan)
        self.assertEqual(c.preset.id, p.id)
        self.assertTrue(c.locked)
        self.assertEqual(len(self.scheduler.created), 1)
        self.assertFalse(self.session.writes)

    def test_malformed_fingerprint_or_seal_fails_closed(self):
        p = self.arm()
        path = self.store._path(p.id)
        original = path.read_bytes()
        for field, value in (('state', 'completed'), ('fingerprint', '0'*64), ('target', p.target + 600)):
            data = json.loads(original)
            data['preset'][field] = value
            path.write_text(json.dumps(data))
            with self.assertRaises(PresetError):
                self.store.load(p.id)
        path.write_text('{broken')
        with self.assertRaises(PresetError):
            self.store.load(p.id)
        path.write_bytes(original)

    def test_invalid_identifier_cannot_escape_store(self):
        for invalid in ('../secret', 'a'*32 + '/../../file', 'not-an-id'):
            with self.assertRaises(PresetError):
                self.store.load(invalid)

    def test_duplicate_resume_only_one_execution(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        duplicate = self.new_controller()
        duplicate.restore(p.id)
        duplicate._tick()
        self.assertEqual(duplicate.phase, 'owned_elsewhere')
        self.assertEqual(c.phase, 'ready')
        self.now = p.target
        for _ in range(3):
            c._tick()
            duplicate._tick()
        self.wait(lambda: not c.busy)
        duplicate._tick()
        self.assertEqual(len(self.session.writes), 1)

    def test_cross_process_claim_lock(self):
        p = self.arm()
        lock = self.store.claim(p.id)
        code = ('from companion.registration_presets import RegistrationPresetStore; '
                'from preset_check import FixtureProtector; import sys; '
                's=RegistrationPresetStore(sys.argv[1], FixtureProtector()); '
                'claim=s.claim(sys.argv[2]); sys.exit(1 if claim else 0)')
        try:
            result = subprocess.run([sys.executable, '-c', code, str(self.store.root), p.id], capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0)
        finally:
            lock.unlock()

    def test_totp_uses_existing_prompt_and_no_bypass(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p, authenticated=False)
        login = Login()
        c.bind_login(login)
        notices = []
        c.attention_required.connect(lambda: notices.append(True))
        login.ready = True
        login.ready_changed.emit(True)
        self.assertEqual(c.phase, 'totp_required')
        self.assertEqual(notices, [True])
        self.now = p.target
        c._tick()
        self.assertFalse(self.session.writes)
        self.now = p.target + 31
        self.finish(c)
        self.assertEqual(c.phase, 'missed')
        self.assertFalse(self.session.writes)

    def test_authenticated_api_preflights_without_moodle_or_confirmation(self):
        p = self.arm()
        self.now = p.wake
        with patch.object(QDialog, 'exec', side_effect=AssertionError('Second approval forbidden')):
            c = self.resume(p, authenticated=False)
            c.owner.moodle = Mock(authenticated=False)
            c.owner._session = self.session
            c.owner.login_finished.emit(True, '')
            self.wait(lambda: not c.busy)
        self.assertEqual(c.phase, 'ready')
        self.assertEqual(c.owner.moodle.mock_calls, [])

    def test_fresh_warnings_are_not_second_approval_gate(self):
        p = self.arm()
        self.session.courses['A'][0]['isFull'] = True
        self.now = p.wake
        c = self.resume(p)
        self.assertEqual(c.phase, 'ready')
        self.assertIn('full', c.details)
        self.session.courses['A'][0]['willBeOnWaitingList'] = True
        self.now = p.target
        self.finish(c)
        self.assertEqual(c.phase, 'completed')
        self.assertEqual(len(self.session.writes), 1)

    def test_fresh_blocker_aborts_without_approval(self):
        p = self.arm()
        self.session.courses['A'] = []
        self.now = p.wake
        c = self.resume(p)
        self.wait(lambda: not c.busy)
        self.assertEqual(c.phase, 'blocked')
        self.assertFalse(self.session.writes)
        self.assertNotIn(p.id, self.scheduler.tasks)

    def test_late_preparation_before_target_proceeds_and_waits(self):
        p = self.arm()
        self.now = p.wake + 120
        c = self.resume(p)
        self.assertEqual(c.phase, 'ready')
        self.assertGreater(c.state.remaining, 0)
        self.assertFalse(self.session.writes)

    def test_ready_inside_grace_executes_once_records_lateness(self):
        p = self.arm()
        self.now = p.target + REGISTRATION_LATE_GRACE_SECONDS
        c = self.resume(p)
        self.finish(c)
        c._tick()
        self.assertEqual(len(self.session.writes), 1)
        saved = self.store.load(p.id)
        self.assertEqual(saved.late_seconds, 30)
        self.assertEqual(saved.state, 'completed')
        self.assertIn('late by 30', saved.summary)

    def test_ready_after_grace_does_not_execute(self):
        p = self.arm()
        self.now = p.target + 31
        c = self.resume(p)
        self.assertEqual(c.phase, 'missed')
        self.assertFalse(self.session.writes)

    def test_manual_past_target_never_uses_grace(self):
        p = self.arm()
        self.now = p.target + 1
        c = self.resume(p, scheduled=False)
        self.assertEqual(c.phase, 'missed')
        self.assertFalse(self.session.writes)

    def test_existing_executor_called_once_and_cleanup(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        self.now = p.target
        with patch('companion.registration_controller.execute', wraps=execute) as executor:
            for _ in range(5):
                c._tick()
            self.wait(lambda: not c.busy)
            c._tick()
        self.assertEqual(executor.call_count, 1)
        self.assertEqual(self.store.load(p.id).state, 'completed')
        self.assertNotIn(p.id, self.scheduler.tasks)

    def test_attempt_marker_survives_crash_and_prevents_retry(self):
        p = self.arm()
        self.store.transition(p.id, {'armed'}, 'executing', attempt_started_at=p.target)
        self.now = p.target
        c = self.resume(p)
        self.assertEqual(c.phase, 'failed')
        self.assertFalse(self.session.writes)
        self.assertIn('earlier execution', c.message)

    def test_close_during_preparation_does_not_revoke_preset(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p, authenticated=False)
        c.close()
        self.assertEqual(self.store.load(p.id).state, 'armed')
        again = self.new_controller()
        again.restore(p.id)
        self.wait(lambda: not again.busy)
        self.finish(again)
        self.assertEqual(again.phase, 'ready')

    def test_external_cancel_is_seen_by_worker_before_next_request(self):
        p = self.arm()
        cancellation = _PresetCancellation(self.store, p.id, 'armed')
        self.assertFalse(cancellation.is_set())
        self.store.transition(p.id, {'armed'}, 'cancelled')
        self.assertTrue(cancellation.is_set())
        c = self.resume(p)
        self.assertEqual(c.phase, 'cancelled')
        self.assertFalse(self.session.writes)

    def test_stop_on_error_keeps_first_success_and_stops_later_subjects(self):
        self.controller.set_plan((intent('A'), intent('B'), intent('C')))
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        def on_write():
            if len(self.session.writes) == 2:
                self.session.status = 500
                self.session.body = {'notification': [{'type': 3, 'description': 'No active registration period.'}]}
        self.session.on_write = on_write
        self.now = p.target
        self.finish(c)
        self.assertEqual(len(self.session.writes), 2)
        self.assertTrue(c.results[0].application_ok)
        self.assertEqual(c.results[2].stage, 'not_attempted')
        self.assertEqual(c.phase, 'failed')

    def test_sanitized_task_cleanup_failure_does_not_restore_authorization(self):
        p = self.arm()
        self.scheduler.delete_fail = True
        self.controller.disarm()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.store.load(p.id).state, 'cancelled')
        self.assertIn('cleanup failed', self.controller.message)
        self.assertNotIn(SECRET, self.controller.message)

    def test_ui_once_only_confirmation_and_restored_immutable_queue(self):
        from companion.register_view import RegisterView, SubjectPlan, PlanChoice
        view = RegisterView()
        self.addCleanup(view.close)
        view.bind_registration(self.controller)
        choice = PlanChoice('2030/31/1', 'Mintatantervi', '', 'Subject A', 'A', 'Gyakorlat', '15', ())
        view._required_types[choice.subject_key] = frozenset({'Gyakorlat'})
        view.select_course(choice, True)
        self.controller.set_target(self.now + 900)
        self.reviewed()
        panel = view.registration_panel
        self.assertIsNone(panel._notice)
        self.assertIn('Windows wake / relaunch:', panel.review_text())
        with patch.object(QDialog, 'exec', return_value=QDialog.DialogCode.Accepted) as approval:
            panel._arm()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(approval.call_count, 1)
        p = self.controller.preset
        c = self.resume(p)
        restored = RegisterView()
        self.addCleanup(restored.close)
        restored.bind_registration(c)
        restored.restore_preset_queue(p.plan)
        self.assertEqual(restored.plan.count(), 1)
        restored.remove_course()
        self.assertEqual(restored.plan.count(), 1)
        self.assertFalse(restored.registration_panel.datetime.isEnabled())
        self.assertFalse(restored.registration_panel.wake_lead.isEnabled())
        self.assertTrue(restored.registration_panel.cancel.isEnabled())

    def test_no_preset_normal_startup_is_noop(self):
        self.controller.restore()
        self.assertIsNone(self.controller.preset)
        self.assertEqual(self.controller.phase, 'draft')
        self.assertFalse(self.scheduler.created)

    def test_new_preset_can_be_armed_after_completion(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        self.now = p.target
        self.finish(c)
        c.set_target(self.now + 900)
        c.request_review()
        self.wait(lambda: not c.busy)
        self.assertEqual(c.phase, 'reviewed')
        c.arm()
        self.wait(lambda: not c.busy)
        self.assertEqual(c.phase, 'armed')
        self.assertNotEqual(c.preset.id, p.id)
        self.assertFalse(c._exit_timer.isActive())

    def test_manual_duplicate_after_target_cannot_cancel_live_owner(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        self.now = p.target + 1
        duplicate = self.new_controller()
        duplicate.restore()
        self.assertEqual(duplicate.phase, 'owned_elsewhere')
        self.assertEqual(self.store.load(p.id).state, 'armed')
        self.finish(c)
        self.assertEqual(len(self.session.writes), 1)

    def test_other_window_cancel_prevents_active_owner_execution(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        other = self.new_controller()
        other.restore()
        other.disarm()
        self.wait(lambda: not other.busy)
        self.now = p.target
        c._tick()
        self.assertEqual(c.phase, 'cancelled')
        self.assertFalse(self.session.writes)

    def test_stale_preflight_cannot_revive_cancelled_preset(self):
        import threading
        p = self.arm()
        self.controller.close()
        self.now = p.wake
        c = self.new_controller()
        self.session.read_gate = threading.Event()
        c.restore(p.id)
        self.wait(lambda: not c.busy)
        self.session.started.clear()
        c._tick()
        self.wait(self.session.started.is_set)
        c.disarm()
        self.session.read_gate.set()
        self.wait(lambda: not c.busy)
        self.assertEqual(c.phase, 'cancelled')
        self.assertFalse(self.session.writes)

    def test_preflight_ready_after_grace_marks_missed(self):
        import threading
        p = self.arm()
        self.controller.close()
        self.now = p.target - 1
        c = self.new_controller()
        self.session.read_gate = threading.Event()
        c.restore(p.id)
        self.wait(lambda: not c.busy)
        self.session.started.clear()
        c._tick()
        self.wait(self.session.started.is_set)
        self.now = p.target + 31
        self.session.read_gate.set()
        self.wait(lambda: not c.busy)
        self.assertEqual(c.phase, 'missed')
        self.assertFalse(self.session.writes)

    def test_same_process_waits_until_wake_then_prepares(self):
        p = self.arm()
        self.controller._tick()
        self.assertEqual(self.controller.phase, 'armed')
        self.assertFalse(self.controller._resumed)
        self.now = p.wake
        self.finish(self.controller)
        self.assertEqual(self.controller.phase, 'ready')

    def test_shutdown_during_install_leaves_verified_task_scheduled(self):
        self.reviewed()
        self.controller.arm()
        self.controller.close()
        p = self.store.all()[0]
        self.assertEqual(p.state, 'armed')
        self.assertIn(p.id, self.scheduler.tasks)

    def test_missing_task_prevents_resume_execution(self):
        p = self.arm()
        self.scheduler.tasks.clear()
        self.now = p.wake
        c = self.resume(p)
        self.wait(lambda: not c.busy)
        self.assertEqual(c.phase, 'failed')
        self.assertFalse(self.session.writes)

    def test_resumed_shutdown_during_write_keeps_attempt_consumed(self):
        import threading
        self.controller.set_plan((intent('A'), intent('B')))
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        self.session.write_gate = threading.Event()
        self.now = p.target
        c._tick()
        self.wait(lambda: bool(self.session.writes))
        QTimer.singleShot(0, self.session.write_gate.set)
        c.close()
        self.assertEqual(len(self.session.writes), 1)
        self.assertIsNotNone(self.store.load(p.id).attempt_started_at)
        again = self.new_controller()
        again.restore(p.id)
        again._tick()
        self.assertEqual(len(self.session.writes), 1)

    def test_executor_refreshes_ids_after_resume(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        self.session.version = 'new-live-'
        self.now = p.target
        self.finish(c)
        self.assertEqual(self.session.writes[0]['subjectId'], 'new-live-subject-A')
        self.assertEqual(self.session.writes[0]['courseIds'], ['new-live-course-A'])

    def test_store_consume_compare_and_swap_rejects_second_attempt(self):
        p = self.arm()
        self.store.transition(p.id, {'armed'}, 'executing', attempt_started_at=p.target)
        with self.assertRaises(PresetError):
            self.store.transition(p.id, {'armed'}, 'executing', attempt_started_at=p.target)

    def test_history_does_not_persist_raw_errors(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        self.session.failure = RuntimeError(SECRET)
        self.now = p.target
        self.finish(c)
        self.assertNotIn(SECRET, self.store._path(p.id).read_text())
        self.assertNotIn(SECRET, c.message + c.details)

    def test_host_close_notice_preserves_task_and_cancel_access_before_login(self):
        from companion.window import MainWindow
        from companion.browser_view import QWebEngineView
        from PySide6.QtWidgets import QMessageBox
        p = self.arm()
        with patch.object(QWebEngineView, 'load'):
            window = MainWindow()
        window.tabs.widget(2).bind_registration(self.controller)
        window.attach_presets(self.controller)
        self.controller.changed.emit()
        window.set_login_complete(False)
        self.assertTrue(window.surface_buttons['Copilot'].isEnabled())
        with patch.object(QMessageBox, 'information') as notice:
            window.close()
        notice.assert_called_once()
        self.assertIn('Preset remains scheduled', notice.call_args.args[2])
        self.assertEqual(self.store.load(p.id).state, 'armed')
        self.assertIn(p.id, self.scheduler.tasks)

    def test_task_install_is_off_ui_thread_and_keeps_events_running(self):
        import threading
        gate, started = threading.Event(), threading.Event()
        original = self.scheduler.create
        def install(p):
            self.assertNotEqual(threading.get_ident(), ui_thread)
            started.set()
            gate.wait(5)
            original(p)
        ui_thread = threading.get_ident()
        self.scheduler.create = install
        self.reviewed()
        self.controller.arm()
        self.wait(started.is_set)
        ticks = []
        QTimer.singleShot(0, lambda: ticks.append(True))
        self.wait(lambda: bool(ticks))
        gate.set()
        self.wait(lambda: not self.controller.busy)
        self.assertEqual(self.controller.phase, 'armed')

    def test_completed_history_restores_without_reexecution(self):
        p = self.arm()
        self.now = p.wake
        c = self.resume(p)
        self.now = p.target
        self.finish(c)
        c.close()
        again = self.new_controller()
        again.restore()
        again._tick()
        self.assertEqual(again.phase, 'completed')
        self.assertIn('Subject A', again.details)
        self.assertEqual(len(self.session.writes), 1)


class TaskSpecificationCheck(unittest.TestCase):
    def setUp(self):
        self.p = RegistrationPreset.create((intent(),), time.time() + 1000)
        self.scheduler = WindowsRegistrationTaskScheduler()

    def test_safe_action_only_paths_and_opaque_identifier(self):
        spec = self.scheduler.spec(self.p)
        self.assertTrue(Path(spec['executable']).is_absolute())
        self.assertTrue(Path(spec['directory']).is_absolute())
        self.assertIn('--resume-registration-preset ' + self.p.id, spec['arguments'])
        for forbidden in (SECRET, 'Subject A', 'Gyakorlat', 'password', 'SAMLResponse', '2030/31/1'):
            self.assertNotIn(forbidden, json.dumps(spec))
        from datetime import datetime
        self.assertAlmostEqual(datetime.fromisoformat(spec['wake']).timestamp(), self.p.wake, places=5)

    def test_native_script_has_required_task_semantics(self):
        from companion.windows_registration_task import SCRIPT
        for setting in ('$settings.WakeToRun = $true', '$settings.StartWhenAvailable = $true',
                        '$settings.MultipleInstances = 2', '$definition.Principal.LogonType = 3',
                        '$definition.Triggers.Create(1)', '$trigger.StartBoundary = $request.wake',
                        "$settings.ExecutionTimeLimit = 'PT2H'"):
            self.assertIn(setting, SCRIPT)
        self.assertNotIn('RestartOnFailure', SCRIPT)

    def test_unverified_native_task_is_deleted_and_fails_closed(self):
        runner = Mock(return_value={'ok': True, 'xml': '<Task/>'})
        scheduler = WindowsRegistrationTaskScheduler(runner=runner)
        with self.assertRaises(PresetError):
            scheduler.create(self.p)
        self.assertEqual([c.args[0]['operation'] for c in runner.call_args_list], ['create', 'delete'])

    def test_resume_cli_uses_only_preset_identifier(self):
        from neptun_app import launch_options
        options = launch_options(['--resume-registration-preset', self.p.id])
        self.assertEqual(options.resume_registration_preset, self.p.id)
        self.assertIsNone(launch_options([]).resume_registration_preset)


def native_check():
    p = RegistrationPreset.create((intent(),), time.time() + 1000)
    scheduler = WindowsRegistrationTaskScheduler()
    xml = scheduler.preview(p)
    # Negative verification against the actual native representation.
    with_wake_disabled = xml.replace('<WakeToRun>true</WakeToRun>', '<WakeToRun>false</WakeToRun>')
    try:
        scheduler.verify(with_wake_disabled, scheduler.spec(p))
    except PresetError:
        pass
    else:
        raise AssertionError('Wake-disabled task was accepted')
    with tempfile.TemporaryDirectory() as directory:
        store = RegistrationPresetStore(directory)
        store.create(p)
        assert store.load(p.id) == p
        data = json.loads(store._path(p.id).read_text())
        data['preset']['target'] += 1
        store._path(p.id).write_text(json.dumps(data))
        try:
            store.load(p.id)
        except PresetError:
            pass
        else:
            raise AssertionError('Tampered DPAPI-protected preset accepted')
    print('Native COM task definition, wake verification and DPAPI round-trip passed. No task registered; no wake or registration performed.')


if __name__ == '__main__':
    if sys.argv[1:] == ['--native']:
        native_check()
    else:
        with patch('socket.socket.connect', side_effect=AssertionError('No live network')):
            unittest.main()
