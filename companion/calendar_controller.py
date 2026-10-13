"""Asynchronous Calendar service owned by the existing Neptun API controller."""
from PySide6.QtCore import QObject, QThread, Signal

from companion.calendar_api import CalendarError, CalendarReader


class _CalendarWorker(QThread):
    def __init__(self, owner, reader, access, operation, args, refresh, revision, auth_generation):
        super().__init__(owner)
        self.reader, self.access = reader, access
        self.operation, self.args, self.refresh = operation, args, refresh
        self.revision, self.auth_generation = revision, auth_generation
        self.result, self.error = None, ""

    def run(self):
        try:
            self.result = getattr(self.reader, self.operation)(*self.args, refresh=self.refresh)
        except CalendarError as error:
            self.error = str(error)
        except Exception:
            self.error = str(CalendarError("unavailable"))


class CalendarController(QObject):
    completed = Signal(str, object, str)
    busy_changed = Signal(bool)
    invalidated = Signal()

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self._reader = self._scope = self._worker = None
        self._revision = 0
        self._closed = False

    @property
    def busy(self):
        return self._worker is not None

    def list_trainings(self, *, refresh=False):
        return self._request("list_trainings", (), refresh)

    def read_classes(self, start_date, end_date, training_ids=None, *, refresh=False):
        if isinstance(training_ids, list):
            training_ids = tuple(training_ids)
        return self._request("read_classes", (start_date, end_date, training_ids), refresh)

    def _request(self, operation, args, refresh):
        if self._closed or self.busy:
            return False
        if not self._owner.authenticated:
            self.completed.emit(operation, None, str(CalendarError("auth_required")))
            return False
        access = self._owner.session_access
        scope = (self._owner._generation, access)
        if scope != self._scope:
            self.invalidate()
            self._reader = CalendarReader(access, self._owner._generation)
            self._scope = scope
        worker = _CalendarWorker(self, self._reader, access, operation, args, refresh,
                                 self._revision, self._owner._generation)
        self._worker = worker
        worker.finished.connect(self._finished)
        worker.start()
        self.busy_changed.emit(True)
        return True

    def _finished(self):
        if self._worker is None:
            return
        worker, self._worker = self._worker, None
        self.busy_changed.emit(False)
        current = (not self._closed and self._owner.authenticated
                   and worker.revision == self._revision
                   and worker.auth_generation == self._owner._generation
                   and worker.access is self._owner.session_access)
        result, error = worker.result, worker.error
        worker.result = worker.reader = worker.access = None
        worker.deleteLater()
        if not current:
            result = None
        else:
            self.completed.emit(worker.operation, result, error)

    def invalidate(self):
        """Also call when a future host explicitly changes its training context."""
        self._revision += 1
        if self._reader is not None:
            self._reader.invalidate()
        self._reader = self._scope = None
        self.invalidated.emit()

    def close(self):
        self._closed = True
        self.invalidate()
        if self._worker is not None:
            self._worker.wait()
            self._worker.finished.disconnect(self._finished)
            self._finished()
