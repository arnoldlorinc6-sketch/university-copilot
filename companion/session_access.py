"""Serialized, retireable access to one private requests session."""
from threading import Event, Lock


class SessionAccess:
    def __init__(self, session):
        self.session = session
        self._lock = Lock()
        self._retired = Event()
        self._closed = False

    def call(self, operation, cancelled=None):
        with self._lock:
            try:
                if self._retired.is_set() or (cancelled is not None and cancelled.is_set()):
                    raise RuntimeError("Session operation cancelled.")
                return operation(self.session)
            finally:
                if self._retired.is_set():
                    self._close()

    def _close(self):
        if not self._closed:
            self._closed = True
            try:
                self.session.close()
            except Exception:
                pass

    def retire(self):
        self._retired.set()
        if self._lock.acquire(blocking=False):
            try:
                self._close()
            finally:
                self._lock.release()
