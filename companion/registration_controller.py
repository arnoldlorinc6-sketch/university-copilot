"""Explicit human review/arming and one-shot wall-clock scheduling for Register."""
from dataclasses import dataclass
import math
import time
from threading import Event
from PySide6.QtCore import QObject, QThread, QTimer, QEventLoop, Signal

from companion.registration import preflight, execute, Result


@dataclass(frozen=True)
class RegistrationState:
    phase: str
    busy: bool
    remaining: int
    message: str


class _RegistrationWorker(QThread):
    progress = Signal(object)  # Safe immutable Result tuples only.

    def __init__(self, parent, access, operation, plan, review, generation):
        super().__init__(parent)
        self.access, self.operation, self.plan, self.review = access, operation, plan, review
        self.generation = generation
        self.cancelled = Event()
        self.allow_refreshed_warnings = False
        self.result = None

    def run(self):
        try:
            if self.operation == 'review':
                self.result = preflight(self.access, self.plan, self.cancelled)
            else:
                self.result = execute(self.access, self.review, self.cancelled, self.progress.emit,
                                      allow_refreshed_warnings=self.allow_refreshed_warnings)
        except Exception:
            # Never emit raw exceptions, payloads or session material.
            self.result = None
        finally:
            self.access = None
            self.review = None


class RegistrationController(QObject):
    changed = Signal()
    drained = Signal()

    def __init__(self, owner, clock=time.time):
        super().__init__(owner)
        self.owner, self._clock = owner, clock
        self.plan = ()
        self.target = None
        self.review = None
        self.results = ()
        self.phase = 'draft'
        self.message = 'Choose a future trigger time, then preflight and review the queue.'
        self._worker = None
        self._generation = 0
        self._closed = False
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._tick)

    @property
    def busy(self):
        return self._worker is not None

    @property
    def locked(self):
        return self.phase == 'armed' or (self.busy and self._worker.operation == 'execute')

    @property
    def state(self):
        remaining = max(0, math.ceil(self.target - self._clock())) if self.phase == 'armed' else 0
        return RegistrationState(self.phase, self.busy, remaining, self.message)

    def invalidate(self, message='Plan, time or API session changed. Preflight and arm again.'):
        self._generation += 1
        self._timer.stop()
        if self._worker:
            self._worker.cancelled.set()
        self.review = None
        self.phase = 'closed' if self._closed else 'draft'
        self.message = message
        self.changed.emit()

    def set_plan(self, plan):
        plan = tuple(plan)
        if self.plan == plan:
            return
        if self.busy and self._worker.operation == 'execute':
            raise ValueError('Registration is executing; the approved queue cannot be changed.')
        self.plan = plan
        self.invalidate()

    def set_target(self, timestamp):
        if self.busy and self._worker.operation == 'execute':
            raise ValueError('Registration is executing; the trigger time cannot be changed.')
        if type(timestamp) not in (int, float) or not math.isfinite(timestamp):
            raise ValueError('Choose a valid local registration datetime.')
        if self.target != timestamp:
            self.target = timestamp
            self.invalidate()

    def _eligible(self):
        if self._closed or self.busy:
            raise ValueError('Wait for the current registration operation to finish.')
        if not self.plan:
            raise ValueError('Add at least one complete subject to the registration queue.')
        if self.target is None or self.target <= self._clock():
            raise ValueError('Choose a registration datetime in the future.')
        if not self.owner.authenticated or self.owner.session_access is None:
            raise ValueError('Neptun API session unavailable. Sign in normally before review or arming.')

    def request_review(self):
        self._eligible()
        if self.phase == 'armed':
            raise ValueError('Disarm before reviewing again.')
        self.invalidate('Resolving the complete queue; no SubjectSignin requests are sent during preflight.')
        self.results = ()
        self.phase = 'preflight'
        self._launch('review')

    def arm(self):
        self._eligible()
        if self.phase != 'reviewed' or self.review is None or not self.review.valid:
            raise ValueError('A successful review of this exact queue and datetime is required before arming.')
        self.phase = 'armed'
        self.message = 'Armed. Final validation begins at the displayed local trigger time.'
        self._timer.start()
        self.changed.emit()

    def disarm(self):
        if self.phase == 'armed':
            self.invalidate('Disarmed. No scheduled registration will be sent; review again to arm.')

    def _tick(self):
        if self._closed or self.phase != 'armed':
            return
        if not self.owner.authenticated or self.owner.session_access is None:
            self.invalidate('API session unavailable. Schedule disarmed; sign in and review again.')
            return
        if self._clock() >= self.target:
            self._timer.stop()
            self.phase = 'executing'  # Consume the arm before starting any worker.
            self.message = 'Final validation and ordered registration in progress. No automatic retries.'
            self._launch('execute')
        else:
            self.changed.emit()

    def _launch(self, operation):
        self._worker = _RegistrationWorker(self, self.owner.session_access, operation,
                                           self.plan, self.review, self._generation)
        self._worker.finished.connect(self._finished)
        self._worker.progress.connect(self._progress)
        self._worker.start()
        self.changed.emit()

    def _progress(self, results):
        worker = self.sender()
        if worker is self._worker:
            self.results = results
            self.changed.emit()

    def _finished(self):
        worker, self._worker = self._worker, None
        if worker is None:
            return
        if worker.operation == 'execute':
            if worker.result is not None:
                self.results = worker.result
            else:
                self.results = tuple(Result(i, 'unknown', messages=(
                    'Execution ended unexpectedly; verify Neptun before attempting again.',)) for i in self.plan)
        if worker.generation == self._generation and not self._closed:
            if worker.operation == 'review':
                self.review = worker.result
                self.phase = 'reviewed' if self.review and self.review.valid else 'blocked'
                self.message = ('Review the queue, time and warnings below, then explicitly arm.' if self.phase == 'reviewed'
                                else 'Preflight blocked. Resolve the reported issues and review again.')
            else:
                self.phase = 'completed' if self.results and all(r.application_ok for r in self.results) else 'stopped'
                self.message = 'Registration finished.' if self.phase == 'completed' else 'STOP_ON_ERROR: execution stopped. Earlier successes remain registered; no rollback or retry was attempted.'
                self.review = None
        worker.result = None
        worker.deleteLater()
        self.changed.emit()
        self.drained.emit()

    def close(self):
        self._closed = True
        self.invalidate('Registration scheduler closed. No further writes will be started.')
        if self.busy:
            # Network requests already sent cannot be recalled. Keep Qt responsive
            # while the bounded current request drains; cancel all remaining work.
            loop = QEventLoop()
            self.drained.connect(loop.quit)
            loop.exec()
            self.drained.disconnect(loop.quit)
