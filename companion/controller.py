"""Private, two-phase API session ownership with asynchronous reset/cleanup."""
from dataclasses import dataclass
import re

from PySide6.QtCore import QObject, QThread, Signal


@dataclass(frozen=True)
class ConnectionState:
    connected: bool = False
    training_name: str = ""
    warning: str = ""


def _dispose(resource):
    if resource is not None:
        try:
            resource.close()
        except Exception:
            pass


class _ApiWorker(QThread):
    verifying = Signal()
    def __init__(self, owner, operation, generation, pending=None, code=None):
        super().__init__(owner)
        self.operation = operation
        self.generation = generation
        self._pending = pending
        self._code = code
        self.resource = None
        self.challenge = False
        self.state = ConnectionState()

    def _take_code(self):
        code, self._code = self._code, None
        return code

    def run(self):
        try:
            from neptun_session import prepare_authentication, complete_authentication, AuthenticationChallenge
            try:
                if self.operation == "prepare":
                    self.resource = prepare_authentication()
                else:
                    self.resource = complete_authentication(self._pending, self._take_code())
                    self._pending = None
            except AuthenticationChallenge:
                self.challenge = True
            except Exception:
                pass
            if self.operation == "submit" and self.resource is not None:
                self.verifying.emit()
                try:
                    from neptun_api import get_student_trainings
                    trainings = get_student_trainings(self.resource)
                    name = next((item["name"] for item in trainings if item.get("is_active")
                                 and isinstance(item.get("name"), str) and item["name"].strip()), "")
                    self.state = ConnectionState(True, name, "" if name else "No active training name was returned by Neptun.")
                except Exception:
                    _dispose(self.resource)
                    self.resource = None
                    self.state = ConnectionState(False, warning="API-agent training verification failed.")
        except Exception:
            pass
        finally:
            self._code = None
            _dispose(self._pending)
            self._pending = None


class SessionController(QObject):
    prepared = Signal(bool, str)
    login_finished = Signal(bool, str)
    idle = Signal()
    challenge_detected = Signal()
    verifying = Signal()
    session_invalidated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._session = None
        self._pending = None
        self._worker = None
        self._generation = 0
        self._state = ConnectionState()
        self.challenge = False
        self._access = None

    @property
    def session_access(self):
        if self._session is None:
            return None
        if self._access is None or self._access.session is not self._session:
            from companion.session_access import SessionAccess
            self._access = SessionAccess(self._session)
        return self._access

    def attach_keepalive(self, browser):
        from companion.keepalive import KeepaliveController
        self.keepalive = KeepaliveController(self, browser)
        return self.keepalive

    @property
    def authenticated(self):
        return self._session is not None

    @property
    def planner(self):
        if not hasattr(self, '_planner'):
            from planner.controller import PlanningController
            self._planner = PlanningController(self)
        return self._planner

    @property
    def calendar(self):
        if not hasattr(self, '_calendar'):
            from companion.calendar_controller import CalendarController
            self._calendar = CalendarController(self)
        return self._calendar

    @property
    def catalogue(self):
        if not hasattr(self, "_catalogue"):
            from companion.catalogue_controller import CatalogueController
            self._catalogue = CatalogueController(self)
        return self._catalogue

    @property
    def registration(self):
        if not hasattr(self, '_registration'):
            from companion.registration_controller import RegistrationController
            self._registration = RegistrationController(self)
        return self._registration

    def enable_registration_presets(self):
        """Host-only setup; Planner tools have no preset authorization interface."""
        if hasattr(self, '_registration'):
            raise RuntimeError('Configure registration before binding the host UI.')
        from companion.preset_controller import PresetRegistrationController
        self._registration = PresetRegistrationController(self)
        return self._registration

    @property
    def ready(self):
        return self._pending is not None and not self.busy

    @property
    def state(self):
        return self._state

    @property
    def busy(self):
        return self._worker is not None

    def prepare(self):
        if self.busy:
            return
        self.reset()
        self._launch("prepare")

    def login(self, code):
        if not self.ready:
            return
        if not isinstance(code, str) or re.fullmatch(r"[0-9]{6}", code) is None:
            self.login_finished.emit(False, "Enter exactly six digits (0-9).")
            return
        pending, self._pending = self._pending, None
        self._launch("submit", pending, code)

    def _launch(self, operation, pending=None, code=None):
        worker = _ApiWorker(self, operation, self._generation, pending, code)
        self._worker = worker
        worker.finished.connect(self._finished)
        worker.verifying.connect(self._verifying)
        worker.start()

    def _verifying(self):
        worker = self.sender()
        if worker.generation == self._generation:
            self.verifying.emit()

    def _finished(self):
        worker = self._worker
        self._worker = None
        resource, worker.resource = worker.resource, None
        worker.deleteLater()
        if worker.generation != self._generation:
            _dispose(resource)
            if worker.challenge:
                self.challenge = True
                self.challenge_detected.emit()
            self.idle.emit()
            return
        self.challenge = worker.challenge
        success = resource is not None
        message = "Manual CAPTCHA completion is required; automation stopped." if self.challenge else "API sign-in could not be completed."
        if worker.state.warning and not success:
            message = worker.state.warning
        if worker.operation == "prepare":
            self._pending = resource
            self.prepared.emit(success, "" if success else message)
        else:
            self._session = resource
            self._state = worker.state
            self.login_finished.emit(success, "" if success else message)
        self.idle.emit()

    def reset(self):
        # Do not close a session from another thread while it is in a request.
        # In-flight results are discarded by generation when their worker exits.
        self._generation += 1
        if hasattr(self, '_calendar'):
            self._calendar.invalidate()
        if hasattr(self, '_registration'):
            self._registration.invalidate('API session changed. Registration disarmed; review again after normal login.')
        if hasattr(self, '_planner'):
            self._planner.invalidate()
        if hasattr(self, "keepalive"):
            self.keepalive.session_reset()
        _dispose(self._pending)
        if hasattr(self, "_catalogue"):
            self._catalogue.invalidate(self._session)
        if self._access is not None and self._access.session is self._session:
            self._access.retire()
        else:
            _dispose(self._session)
        self._access = None
        self._pending = self._session = None
        self._state = ConnectionState()
        self.challenge = False
        self.session_invalidated.emit()

    def close(self):
        if hasattr(self, '_registration'):
            self._registration.close()
        self.reset()
        if hasattr(self, '_planner'):
            self._planner.close()
        if hasattr(self, "keepalive"):
            self.keepalive.close()
        if hasattr(self, "_catalogue"):
            self._catalogue.close()
        if hasattr(self, '_calendar'):
            self._calendar.close()
        if self._worker is not None:
            self._worker.wait()
            _dispose(self._worker.resource)
            self._worker.resource = None
