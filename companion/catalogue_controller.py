"""Serialize catalogue reads on the existing API session, outside the UI thread."""
from PySide6.QtCore import QObject, QThread, Signal
from companion.subject_api import SubjectApi, CatalogueError


class _ReadWorker(QThread):
    def __init__(self, parent, driver, access, operation, args, generation):
        super().__init__(parent)
        self.driver, self.access = driver, access
        self.operation, self.args, self.generation = operation, args, generation
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = self.access.call(lambda session: getattr(self.driver, self.operation)(session, *self.args))
        except CatalogueError as error:
            self.error = str(error)
        except Exception:
            self.error = "Catalogue could not be loaded. Try again."


class CatalogueController(QObject):
    completed = Signal(str, object, str)
    busy_changed = Signal(bool)
    invalidated = Signal()

    def __init__(self, owner):
        super().__init__(owner)
        self._owner = owner
        self._driver = SubjectApi()
        self._worker = None
        self._generation = 0

    @property
    def busy(self):
        return self._worker is not None

    def request(self, operation, *args):
        if self.busy or operation not in ("open", "curricula", "search", "courses"):
            return
        if not self._owner.authenticated:
            self.completed.emit(operation, None, "Sign in through Copilot to load live subjects.")
            return
        self._worker = _ReadWorker(self, self._driver, self._owner.session_access, operation, args, self._generation)
        self._worker.finished.connect(self._finished)
        self.busy_changed.emit(True)
        self._worker.start()

    def _finished(self):
        if self._worker is None:
            return
        worker, self._worker = self._worker, None
        worker.access = None
        current = worker.generation == self._generation
        worker.deleteLater()
        self.busy_changed.emit(False)
        if current:
            self.completed.emit(worker.operation, worker.result, worker.error)

    def invalidate(self, session):
        """Discard old-session results; SessionAccess owns deferred disposal."""
        self._generation += 1
        self._driver = SubjectApi()
        self.invalidated.emit()

    def close(self):
        if self._worker is not None:
            self._worker.wait()
            # The finished signal may still be queued; run cleanup exactly once.
            self._worker.finished.disconnect(self._finished)
            self._finished()
