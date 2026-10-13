"""Private Moodle backend ownership; no dependency on either browser or Neptun."""
from dataclasses import dataclass, replace
from threading import Event

from PySide6.QtCore import QObject, QThread, Signal, QEventLoop


MESSAGES = {
    'disconnected': 'Moodle backend is disconnected.',
    'signing_in': 'Signing in to the Moodle backend…',
    'verifying': 'Verifying Moodle course access…',
    'connected': 'Moodle backend connected; course access verified.',
    'authentication_failed': 'Moodle backend sign-in failed. Check Moodle credentials or try again later. Browser login remains independent.',
    'verification_failed': 'Moodle sign-in returned, but course access could not be verified. The backend session was closed.',
    'closed': 'Moodle backend closed.',
}


@dataclass(frozen=True)
class MoodleAuthState:
    phase: str = 'disconnected'
    busy: bool = False

    @property
    def connected(self):
        return self.phase == 'connected'

    @property
    def message(self):
        return MESSAGES.get(self.phase, MESSAGES['disconnected'])


def _dispose(client):
    if client is not None:
        try:
            client.close()
        except Exception:
            pass  # Never emit raw authentication, response or cleanup errors.


class _MoodleLoginWorker(QThread):
    verifying = Signal()

    def __init__(self, owner, generation, credentials=None):
        super().__init__(owner)
        self.generation = generation
        self.cancelled = Event()
        self.client = None  # Private ownership transfer, never a signal payload.
        self.outcome = 'authentication_failed'
        self._credentials = credentials

    def run(self):
        candidate = None
        credentials, self._credentials = self._credentials, None
        try:
            if self.cancelled.is_set():
                return
            from moodle_acquisition.client import MoodleClient
            # connect() calls the supplied auth.login(), which creates its OWN Session.
            candidate = MoodleClient.connect() if credentials is None else MoodleClient.connect(credentials=credentials)
            credentials = None
            if self.cancelled.is_set():
                return
            self.outcome = 'verification_failed'
            self.verifying.emit()
            candidate.list_courses()  # Existing authenticated, read-only discovery.
            if not self.cancelled.is_set():
                self.client, candidate = candidate, None
                self.outcome = 'connected'
        except Exception:
            pass
        finally:
            credentials = self._credentials = None
            _dispose(candidate)


class MoodleSessionController(QObject):
    changed = Signal(object)  # Only immutable MoodleAuthState, never client/session.
    closed = Signal()
    assignments_ready = Signal(object)  # Immutable sanitized AssignmentReadResult only.
    assignments_status = Signal(str)  # Fixed status codes, never exception text.
    read_completed = Signal(object, str, object)  # Request ticket, operation, sanitized result.
    materials_progress = Signal(object, str, float)  # Ticket, allowlisted stage, numeric amount.

    def __init__(self, parent=None):
        super().__init__(parent)
        self._client = self._worker = None
        self._read_worker = None
        self._generation = 0
        self._closed = False
        self._state = MoodleAuthState()
        self._material_sources = {}
        self._material_target = None

    @property
    def state(self):
        return self._state

    @property
    def busy(self):
        return self._worker is not None or self._read_worker is not None

    @property
    def authenticated(self):
        return self._client is not None and self.state.connected

    def _publish(self, phase):
        self._state = MoodleAuthState(phase, self.busy)
        self.changed.emit(self._state)

    def login(self, credentials=None):
        # No overlapping logins or automatic retry. Reset can cancel a pending one.
        if self._closed or self.busy:
            return
        self.reset()
        self._worker = _MoodleLoginWorker(self, self._generation, credentials)
        self._worker.verifying.connect(self._verifying)
        self._worker.finished.connect(self._finished)
        self._publish('signing_in')
        self._worker.start()

    def credentials_unavailable(self):
        if not self._closed and not self.busy and not self.authenticated:
            self._publish('authentication_failed')

    def _verifying(self):
        worker = self.sender()
        if not self._closed and worker is self._worker and worker.generation == self._generation:
            self._publish('verifying')

    def _finished(self):
        worker, self._worker = self._worker, None
        if worker is None:
            return
        candidate, worker.client = worker.client, None
        if not self._closed and worker.generation == self._generation:
            self._client = candidate
            self._publish(worker.outcome)
        else:
            _dispose(candidate)
            self._publish('closed' if self._closed else 'disconnected')
        worker.deleteLater()
        if self._closed:
            self.closed.emit()

    def reset(self):
        self._generation += 1
        self._material_sources = {}
        self._material_target = None
        if self._worker is not None:
            self._worker.cancelled.set()
        if self._read_worker is not None:
            self._read_worker.cancelled.set()
            # The in-flight reader retains ownership until its current request returns.
            # Do not close a Requests session concurrently with a network operation.
        else:
            _dispose(self._client)
        self._client = None
        self._publish('closed' if self._closed else 'disconnected')

    def read_assignments_by_name(self, course_names):
        return self.read_assignments((), course_names=course_names)

    def read_assignments(self, course_ids, *, course_names=None, request_id=None):
        if self._closed or not self.authenticated:
            self.assignments_status.emit('authentication_required')
            return False
        if self.busy:
            self.assignments_status.emit('busy')
            return False
        from moodle_acquisition.assignment_transport import numeric_id, ReadFailure
        try:
            if course_names is not None:
                from moodle_acquisition.assignments import validate_course_names
                course_names = validate_course_names(course_names)
                selected = ()
            else:
                if not isinstance(course_ids, (tuple, list)) or not 1 <= len(course_ids) <= 5:
                    raise ReadFailure('invalid_selection')
                selected = tuple(dict.fromkeys(numeric_id(x) for x in course_ids))
        except ReadFailure:
            self.assignments_status.emit('invalid_course_names' if course_names is not None else 'invalid_selection')
            return False
        self._read_worker = _MoodleAssignmentWorker(self, self._generation, self._client, selected, course_names)
        self._read_worker.request_id = request_id
        self._read_worker.finished.connect(self._read_finished)
        self._publish(self.state.phase)
        if request_id is None:
            self.assignments_status.emit('reading')
        self._read_worker.start()
        return True

    def read_courses(self, request_id):
        """Serialized with assignments/login; exposes only sanitized course choices."""
        if self._closed or not self.authenticated or self.busy:
            return False
        self._read_worker = _MoodleCourseWorker(self, self._generation, self._client, request_id)
        self._read_worker.finished.connect(self._read_finished)
        self._publish(self.state.phase)
        self._read_worker.start()
        return True

    def cancel_assignment_read(self):
        if self._read_worker is not None:
            self._read_worker.cancelled.set()

    def read_materials(self, target, request_id, *, selected=None, root=None, replace_existing=False):
        """All source objects remain private to this owner and its serialized worker."""
        if self._closed or not self.authenticated or self.busy:
            return False
        if selected is not None and target != self._material_target:
            return False
        from materials.worker import MaterialsWorker
        self._read_worker = MaterialsWorker(self, self._generation, self._client, request_id, target,
                                            selected, self._material_sources, root, replace_existing)
        self._read_worker.progress.connect(self._material_progress)
        self._read_worker.finished.connect(self._read_finished)
        self._publish(self.state.phase)
        self._read_worker.start()
        return True

    def _material_progress(self, stage, value):
        worker = self.sender()
        if worker is self._read_worker and worker.generation == self._generation and not worker.cancelled.is_set():
            self.materials_progress.emit(worker.request_id, stage, value)

    def cancel_materials(self, request_id):
        if self._read_worker is not None and self._read_worker.request_id == request_id:
            self._read_worker.cancelled.set()

    def _read_finished(self):
        worker, self._read_worker = self._read_worker, None
        if worker is None:
            return
        current = not self._closed and worker.generation == self._generation
        if current and worker.operation == 'materials_search' and not worker.cancelled.is_set():
            self._material_sources = worker.sources
            self._material_target = worker.target
        if not current:
            _dispose(worker.client)
        elif worker.result.status == 'authentication_required':
            _dispose(self._client)
            self._client = None
        worker.client = None
        self._publish('closed' if self._closed else 'connected' if self._client is not None else 'disconnected')
        if current and worker.generation == self._generation:
            if worker.cancelled.is_set():
                if worker.request_id is None:
                    self.assignments_status.emit('cancelled')
                else:
                    self.read_completed.emit(worker.request_id, worker.operation, replace(worker.result, status='cancelled'))
            else:
                if worker.request_id is None:
                    self.assignments_ready.emit(worker.result)
                    self.assignments_status.emit(worker.result.status)
                else:
                    self.read_completed.emit(worker.request_id, worker.operation, worker.result)
        worker.result = None
        worker.deleteLater()
        if self._closed:
            self.closed.emit()

    def close(self):
        self._closed = True
        self.reset()
        if not self.busy:
            self.closed.emit()

    def finish_shutdown(self):
        """Drain cancellation on explicit app quit while still processing Qt events."""
        self.close()
        if self.busy:
            loop = QEventLoop()
            self.closed.connect(loop.quit)
            loop.exec()
            self.closed.disconnect(loop.quit)


class _MoodleAssignmentWorker(QThread):
    def __init__(self, owner, generation, client, course_ids, course_names=None):
        super().__init__(owner)
        self.generation, self.client, self.course_ids = generation, client, course_ids
        self.course_names = course_names
        self.cancelled = Event()
        self.result = None
        self.request_id = None
        self.operation = 'assignments'

    def run(self):
        from moodle_acquisition.assignments import AssignmentReader, AssignmentReadResult
        try:
            self.result = AssignmentReader(self.client, self.cancelled.is_set).read(self.course_ids, course_names=self.course_names)
        except Exception:
            self.result = AssignmentReadResult(status='partial', diagnostics=('read_failed',))


@dataclass(frozen=True)
class MoodleCourseRead:
    courses: tuple = ()
    status: str = 'complete'


class _MoodleCourseWorker(QThread):
    def __init__(self, owner, generation, client, request_id):
        super().__init__(owner)
        self.generation, self.client, self.request_id = generation, client, request_id
        self.cancelled = Event()
        self.operation = 'courses'
        self.result = MoodleCourseRead(status='failed')

    def run(self):
        from moodle_acquisition.assignments import CourseChoice, display_text
        from moodle_acquisition.assignment_transport import numeric_id
        try:
            if self.cancelled.is_set():
                return
            courses = self.client.list_courses()
            if not isinstance(courses, list):
                raise ValueError()
            found = {}
            for course in courses:
                identifier, name = numeric_id(course.id), display_text(course.name)
                if not name or name == '[redacted label]':
                    raise ValueError()
                choice = CourseChoice(identifier, name)
                if identifier in found and found[identifier] != choice:
                    raise ValueError()
                found[identifier] = choice
            self.result = MoodleCourseRead(tuple(sorted(found.values(), key=lambda c: (c.name, c.course_id))))
        except Exception:
            self.result = MoodleCourseRead(status='failed')
