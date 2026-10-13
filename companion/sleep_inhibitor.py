"""Scoped GUI-thread idle-sleep request; never requests an active display."""
import sys


class SleepInhibitor:
    CONTINUOUS = 0x80000000
    SYSTEM_REQUIRED = 0x00000001

    def __init__(self, platform=sys.platform, execution_state=None):
        self.platform = platform
        self._execution_state = execution_state
        self.active = False
        self.status = ''

    def _call(self, flags):
        if self._execution_state is None:
            import ctypes
            function = ctypes.WinDLL('kernel32', use_last_error=True).SetThreadExecutionState
            function.argtypes = [ctypes.c_uint32]
            function.restype = ctypes.c_uint32
            self._execution_state = function
        return self._execution_state(flags)

    def acquire(self):
        if self.active:
            return
        self.status = 'Sleep prevention unavailable; system sleep may pause keepalive.'
        if self.platform != 'win32':
            return
        try:
            self.active = bool(self._call(self.CONTINUOUS | self.SYSTEM_REQUIRED))
        except Exception:
            self.active = False
        if self.active:
            self.status = 'Idle sleep prevented; display may turn off.'

    def release(self):
        if not self.active:
            return
        try:
            released = bool(self._call(self.CONTINUOUS))
        except Exception:
            released = False
        if released:
            self.active = False
            self.status = 'Sleep prevention released.'
        else:
            self.status = 'Sleep prevention release failed; close the application to release it.'
