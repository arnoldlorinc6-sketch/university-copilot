"""Persistent authorization around the existing deterministic registration worker."""
import math
import time
from threading import Event
from PySide6.QtCore import QThread, QTimer, QEventLoop, Signal

from companion.registration_controller import RegistrationController, RegistrationState, _RegistrationWorker
from companion.registration import Result, safe_message
from companion.registration_presets import (RegistrationPreset, RegistrationPresetStore, PresetError,
    ACTIVE, TERMINAL, REGISTRATION_LATE_GRACE_SECONDS)
from companion.windows_registration_task import WindowsRegistrationTaskScheduler
from companion.sleep_inhibitor import SleepInhibitor


class _TaskWorker(QThread):
    def __init__(self, parent, store, scheduler, operation, preset):
        super().__init__(parent)
        self.store, self.scheduler, self.operation, self.preset = store, scheduler, operation, preset
        self.result = None
        self.error = ''

    def run(self):
        try:
            if self.operation == 'install':
                self.store.create(self.preset)
                try:
                    self.scheduler.create(self.preset)
                    self.result = self.store.transition(self.preset.id, {'installing'}, 'armed')
                except Exception:
                    self.store.transition(self.preset.id, {'installing'}, 'failed', summary='Wake task installation failed; no registration authorized.')
                    try:
                        self.scheduler.delete(self.preset.id)
                    except Exception:
                        pass
                    raise
            elif self.operation == 'verify':
                self.scheduler.inspect(self.preset)
                self.result = self.preset
            else:
                self.scheduler.delete(self.preset.id)
                self.result = self.preset
        except Exception:
            self.error = ('Windows wake task could not be created and verified. Check Task Scheduler access; preset is not armed.'
                          if self.operation == 'install' else 'Windows task verification failed; no registration will run.'
                          if self.operation == 'verify' else 'Preset is inactive, but task cleanup failed. Remove its UniversityCopilot task in Windows Task Scheduler.')


class _PresetCancellation:
    """Checks durable cancellation between reads and immediately before each write."""
    def __init__(self, store, preset_id, expected):
        self.event = Event()
        self.store, self.preset_id, self.expected = store, preset_id, expected

    def set(self):
        self.event.set()

    def is_set(self):
        if self.event.is_set():
            return True
        try:
            p = self.store.load(self.preset_id)
            return not p.authorized or p.state != self.expected
        except Exception:
            return True


class PresetRegistrationController(RegistrationController):
    plan_restored = Signal(object)
    attention_required = Signal()
    exit_requested = Signal()
    persistent_presets = True

    def __init__(self, owner, store=None, scheduler=None, clock=time.time, sleep_inhibitor=None):
        self._task_worker = None
        self.preset = None
        self.wake_lead = 10
        self._claim = None
        self._resumed = False
        self._scheduled_launch = False
        self._verified_task = False
        self._login = None
        self._own_keepalive = False
        self.details = ''
        super().__init__(owner, clock)
        self.store = store or RegistrationPresetStore()
        self.scheduler = scheduler or WindowsRegistrationTaskScheduler()
        self.sleep_inhibitor = sleep_inhibitor or SleepInhibitor()
        self._exit_timer = QTimer(self)
        self._exit_timer.setSingleShot(True)
        self._exit_timer.timeout.connect(self.exit_requested)
        self.owner.login_finished.connect(self._authenticated)

    @property
    def active(self):
        return self.preset is not None and self.preset.state in ACTIVE

    @property
    def busy(self):
        return self._task_worker is not None or super().busy

    @property
    def locked(self):
        return self.active or self._task_worker is not None or super().locked

    @property
    def can_cancel(self):
        return self.active and self._task_worker is None and not self._closed

    @property
    def state(self):
        remaining = max(0, math.ceil(self.target - self._clock())) if self.target and self.active else 0
        return RegistrationState(self.phase, self.busy, remaining, self.message)

    @property
    def wake(self):
        return self.target - self.wake_lead * 60 if self.target is not None else None

    @property
    def close_message(self):
        if self.preset and self.preset.state == 'armed':
            if self._clock() >= self.preset.wake:
                return ('Preset authorization is retained, but its wake time has passed. '
                        'The one-shot launch will not repeat. Reopen Copilot before registration time if this is the preparation window.')
            return 'Preset remains scheduled; University Copilot will relaunch around ' + self.preset.wake_local + '.'
        return ''

    def bind_login(self, coordinator):
        self._login = coordinator
        coordinator.ready_changed.connect(self._totp_ready)

    def _totp_ready(self, ready):
        if ready and self._resumed and self.active:
            self.phase = 'totp_required'
            self.message = 'TOTP required. Use the existing synchronized Neptun login prompt.'
            self.changed.emit()
            self.attention_required.emit()

    def _authenticated(self, success, message):
        if self._resumed and self.active:
            self._tick()

    def set_wake_lead(self, minutes):
        if type(minutes) is not int or not 1 <= minutes <= 30:
            raise PresetError('Wake lead must be 1–30 minutes.')
        if minutes != self.wake_lead:
            if self.locked:
                raise PresetError('Cancel the preset before changing its wake lead.')
            self.wake_lead = minutes
            self.invalidate()

    def set_plan(self, plan):
        if tuple(plan) != self.plan and self.locked:
            raise PresetError('Cancel the preset before editing its authorized queue.')
        super().set_plan(plan)

    def set_target(self, timestamp):
        if timestamp != self.target and self.locked:
            raise PresetError('Cancel the preset before changing its registration time.')
        super().set_target(timestamp)

    def invalidate(self, message='Plan or time changed. Preflight and arm again.'):
        if self.active and not self._closed:
            # Login preparation/reset must not revoke a persisted human approval.
            if self._worker:
                self._worker.cancelled.set()
            self.review = None
            if self.preset.state == 'armed':
                self.phase = 'authentication' if self._resumed else 'armed'
                self.message = 'Preset authorization retained. Waiting for normal Neptun authentication.'
            self.changed.emit()
            return
        self._resumed = False
        super().invalidate(message)

    def request_review(self):
        if self.locked:
            raise PresetError('This preset is already authorized. Its fresh preflight runs automatically.')
        super().request_review()

    def arm(self):
        self._eligible()
        if self.locked or self.phase != 'reviewed' or not self.review or not self.review.valid:
            raise PresetError('Preflight and explicitly confirm this exact queue before arming.')
        if tuple(item.intent for item in self.review.items) != self.plan:
            raise PresetError('The reviewed queue changed. Run preflight again.')
        p = RegistrationPreset.create(self.plan, self.target, self.wake_lead, self._clock())
        self._exit_timer.stop()
        self._scheduled_launch = False
        self.phase = 'installing'
        self.message = 'Saving authorization and creating/verifying the Windows wake task…'
        self._start_task('install', p)

    def _start_task(self, operation, preset):
        self._task_worker = _TaskWorker(self, self.store, self.scheduler, operation, preset)
        self._task_worker.finished.connect(self._task_finished)
        self._task_worker.start()
        self.changed.emit()

    def _task_finished(self):
        worker, self._task_worker = self._task_worker, None
        if worker.operation == 'install':
            if worker.error:
                self.phase, self.message = 'failed', worker.error
            else:
                self.preset = worker.result
                self._verified_task = True
                self.phase, self.message = 'armed', self.close_message
                if not self._closed:
                    self._timer.start()
        elif worker.operation == 'verify':
            self._verified_task = not bool(worker.error)
            if worker.error and not self._closed:
                self._terminal('failed', worker.error)
        elif worker.error:
            self.message += ' ' + worker.error
        worker.deleteLater()
        self.changed.emit()
        self.drained.emit()

    def restore(self, preset_id=None):
        """Manual startup displays future presets; only scheduled mode permits grace."""
        try:
            self._scheduled_launch = preset_id is not None
            values = [self.store.load(preset_id)] if preset_id else self.store.all()
            active = [p for p in values if p.state in ACTIVE]
            if len(active) > 1:
                raise PresetError('Multiple active presets found. No automatic execution is allowed.')
            if not values:
                return
            self.preset = active[0] if active else values[-1]
            self.plan, self.target, self.wake_lead = self.preset.plan, self.preset.target, self.preset.wake_lead
            self.plan_restored.emit(self.plan)
            self.phase = self.preset.state
            self.details = self.preset.summary
            self.message = (self.preset.state.title() + ': ' + self.preset.summary.splitlines()[0][:240]
                            if self.preset.summary else self.close_message)
            if not self.active:
                self._schedule_exit()
                self.changed.emit()
                return
            if self.preset.state == 'installing':
                self._terminal('failed', 'Interrupted task installation. Preset was never safely armed.')
                return
            if not self._scheduled_launch and self._clock() >= self.target and self.preset.state != 'executing':
                self._claim = self.store.claim(self.preset.id)
                if self._claim is not None:
                    self._terminal('missed', 'Past target on manual startup. No automatic late execution; build and authorize a new preset.')
                    return
            self.phase = 'starting'
            self.message = 'Starting: checking the persisted authorization and Windows task.'
            self._timer.start()
            self._tick()
        except Exception:
            self.phase = 'failed'
            self.message = 'Preset could not be restored or verified. No registration will run. Check the local preset store.'
            self._timer.stop()
            self._schedule_exit()
            self.changed.emit()

    def _begin_preparation(self):
        if self._claim is None:
            self._claim = self.store.claim(self.preset.id)
        if self._claim is None:
            self.phase = 'owned_elsewhere'
            self.message = 'Another Copilot process owns this preset. This window will not execute it.'
            self.changed.emit()
            return False
        if self.preset.state == 'executing':
            self._terminal('failed', 'An earlier execution attempt was interrupted. Outcome may be uncertain; verify Neptun. No retry will run.')
            return False
        self._resumed = True
        self.sleep_inhibitor.acquire()
        self.phase = 'authentication'
        self.message = 'Authentication: waiting for the existing Neptun login. Moodle is not required.'
        self._totp_ready(bool(self._login and self._login.ready))
        return True

    def _tick(self):
        if self._closed or not self.active:
            return
        try:
            current = self.store.load(self.preset.id)
            if current.fingerprint != self.preset.fingerprint:
                raise PresetError('Authorization changed.')
            self.preset = current
            if not self.active:
                if self._worker:
                    self._worker.cancelled.set()
                self.phase, self.message = current.state, current.summary
                self.details = current.summary
                self.message = current.state.title() + ': ' + (current.summary.splitlines() or [''])[0][:240]
                self._timer.stop()
                self._release()
                self._schedule_exit()
                self.changed.emit()
                return
            if self._task_worker:
                return
            if not self._verified_task:
                if self._claim is None:
                    self._claim = self.store.claim(self.preset.id)
                if self._claim is None:
                    self.phase = 'owned_elsewhere'
                    self.message = 'Another Copilot process owns this preset. This window will not execute it.'
                    self.changed.emit()
                    return
                if self.preset.state == 'executing':
                    self._terminal('failed', 'An earlier execution attempt was interrupted. Verify Neptun; no retry will run.')
                    return
                self._start_task('verify', self.preset)
                return
            now = self._clock()
            if now < self.preset.wake:
                return  # No same-process overnight wake mechanism.
            if not self._resumed and not self._begin_preparation():
                return
            if self.phase == 'executing':
                return
            if now > self.target + REGISTRATION_LATE_GRACE_SECONDS:
                self._terminal('missed', 'Missed: Neptun authentication or fresh preflight was not ready within the 30-second grace period. No late retry will run.')
                return
            if not self.owner.authenticated or self.owner.session_access is None:
                if self.phase != 'totp_required':
                    self.phase = 'authentication'
                    self.message = 'Authentication: waiting for normal Neptun sign-in; no unauthenticated registration will be sent.'
                self.changed.emit()
                return
            keepalive = getattr(self.owner, 'keepalive', None)
            if keepalive and not keepalive.running and keepalive.state.can_start:
                keepalive.start(max(1, min(120, math.ceil((self.target - now) / 60) + 5)))
                self._own_keepalive = True
            if self._worker:
                return
            if self.phase != 'ready':
                self.phase = 'fresh_preflight'
                self.message = 'Fresh preflight: validating the already-authorized selection. No second approval is required.'
                self._launch('review')
                return
            if now < self.target:
                self.changed.emit()
                return
            # Commit the irreversible attempt marker BEFORE starting the worker.
            self.preset = self.store.transition(self.preset.id, {'armed'}, 'executing',
                attempt_started_at=now, late_seconds=max(0, now - self.target))
            self.phase = 'executing'
            self.message = f'Executing once; late by {self.preset.late_seconds:.1f} seconds. STOP_ON_ERROR; no retries.'
            self._launch('execute')
        except Exception:
            self._terminal('failed', 'Preset storage or authorization verification failed. No further registration requests will be started.')

    def _launch(self, operation):
        if not self._resumed:
            return super()._launch(operation)
        self._worker = _RegistrationWorker(self, self.owner.session_access, operation, self.plan, self.review, self._generation)
        self._worker.allow_refreshed_warnings = True
        self._worker.cancelled = _PresetCancellation(self.store, self.preset.id, 'executing' if operation == 'execute' else 'armed')
        self._worker.finished.connect(self._finished)
        self._worker.progress.connect(self._progress)
        self._worker.start()
        self.changed.emit()

    def _finished(self):
        if not self._resumed:
            return super()._finished()
        worker, self._worker = self._worker, None
        if worker is None:
            return
        if worker.operation == 'execute':
            self.results = worker.result or tuple(Result(i, 'unknown', messages=('Execution interrupted; verify Neptun before another attempt.',)) for i in self.plan)
            summary = '\n'.join(f'{r.intent.title}: {r.stage}. '
                + ('Request attempted. ' if r.request_sent else 'No request sent. ')
                + (f'HTTP {r.http_status}. ' if r.http_status is not None else '')
                + ' '.join(safe_message(m) for m in r.messages) for r in self.results)
            summary += f'\nExecution started late by {self.preset.late_seconds:.1f} seconds. No retries or rollback.'
            self._terminal('completed' if all(r.application_ok for r in self.results) else 'failed', summary)
        elif not self._closed and self.active and not worker.cancelled.is_set():
            self.review = worker.result
            if not self.review or not self.review.valid:
                reasons = ['Fresh preflight blocked; no registration sent.']
                if self.review:
                    reasons.extend(self.review.issues)
                    reasons.extend(f'{i.intent.title}: {safe_message(m)}' for i in self.review.items for m in i.issues)
                self._terminal('blocked', '\n'.join(reasons))
            elif self._clock() > self.target + REGISTRATION_LATE_GRACE_SECONDS:
                self._terminal('missed', 'Fresh preflight finished after the 30-second grace period. No registration sent.')
            else:
                self.phase = 'ready'
                warnings = [f'{i.intent.title}: {safe_message(w)}' for i in self.review.items for w in i.warnings]
                self.details = '\n'.join(warnings)
                self.message = 'Ready. Already authorized; waiting for the registration target.' + (f' {len(warnings)} refreshed warnings; see the popup.' if warnings else '')
                self.changed.emit()
        worker.result = None
        worker.deleteLater()
        self.drained.emit()

    def _terminal(self, state, message):
        message = message[:95000]
        if self._worker:
            self._worker.cancelled.set()
        self._timer.stop()
        try:
            current = self.store.load(self.preset.id)
            if current.state in ACTIVE:
                self.preset = self.store.transition(current.id, ACTIVE, state, summary=message)
            else:
                self.preset = current  # Never revive cancellation or an earlier terminal state.
                state, message = current.state, current.summary + ('\n' + message if self.results else '')
                if self.results:
                    self.preset = self.store.transition(current.id, {state}, state, summary=message[:95000])
        except Exception:
            state = 'failed'
            message = 'Preset state could not be saved or verified. No further execution in this process; inspect Task Scheduler and the preset store.'
            # Keep the execution claim until close if durable state is uncertain.
        else:
            self._release()
        self.details = message
        self.phase, self.message = state, state.title() + ': ' + (message.splitlines() or [''])[0][:240]
        self.changed.emit()
        if self.preset and self._task_worker is None:
            self._start_task('cleanup', self.preset)
        self._schedule_exit()

    def _schedule_exit(self):
        if self._scheduled_launch and not self._closed and not self._exit_timer.isActive():
            self.message += '\nThis scheduled window will close in one minute; results remain in the preset history.'
            self._exit_timer.start(60000)

    def disarm(self):
        if self.can_cancel:
            self._terminal('cancelled', 'Cancelled. No further requests will be started; any requests already sent cannot be recalled or rolled back.')

    def _release(self):
        if self._claim:
            self._claim.unlock()
            self._claim = None
        self.sleep_inhibitor.release()
        if self._own_keepalive:
            keepalive = getattr(self.owner, 'keepalive', None)
            if keepalive:
                keepalive.stop('Preset preparation finished.')
            self._own_keepalive = False

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._exit_timer.stop()
        self._timer.stop()
        if self._worker:
            self._worker.cancelled.set()
        # Installing must settle before close, so a successfully armed task survives.
        while self.busy:
            loop = QEventLoop()
            self.drained.connect(loop.quit)
            loop.exec()
            self.drained.disconnect(loop.quit)
        self._release()
        self.phase = 'closed'
        self.changed.emit()
