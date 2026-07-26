"""Windows single-instance guard via named mutex + wake event.

Second launch signals the primary process (show settings) and exits.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

log = logging.getLogger("ght")

# Unique per product; bump suffix if lock protocol changes
_MUTEX_NAME = "Local\\GameHoverTranslate_SingleInstance_v1"
_EVENT_NAME = "Local\\GameHoverTranslate_Wake_v1"

ERROR_ALREADY_EXISTS = 183
WAIT_OBJECT_0 = 0
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000


class SingleInstance:
    """Hold a process-wide mutex; secondary instances only wake the first."""

    def __init__(self) -> None:
        self._mutex: int | None = None
        self._event: int | None = None
        self.is_primary = False

    def try_become_primary(self) -> bool:
        """
        Return True if this process is the primary instance.
        False if another copy already holds the mutex.
        """
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateMutexW.argtypes = [
                wintypes.LPVOID,
                wintypes.BOOL,
                wintypes.LPCWSTR,
            ]
            kernel32.CreateMutexW.restype = wintypes.HANDLE

            handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
            if not handle:
                # Fail open — better two instances than none
                log.warning("CreateMutex failed; single-instance disabled")
                self.is_primary = True
                return True

            already = ctypes.GetLastError() == ERROR_ALREADY_EXISTS
            self._mutex = int(handle)
            if already:
                log.info("Another instance is already running")
                self.is_primary = False
                return False

            # Auto-reset event for "second launch → show window"
            kernel32.CreateEventW.argtypes = [
                wintypes.LPVOID,
                wintypes.BOOL,
                wintypes.BOOL,
                wintypes.LPCWSTR,
            ]
            kernel32.CreateEventW.restype = wintypes.HANDLE
            ev = kernel32.CreateEventW(None, False, False, _EVENT_NAME)
            if ev:
                self._event = int(ev)
            else:
                log.warning("CreateEvent failed; wake-on-relaunch disabled")

            self.is_primary = True
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("single-instance setup failed: %s", exc)
            self.is_primary = True
            return True

    def notify_primary(self) -> bool:
        """Signal the running primary to show its UI. Call from secondary only."""
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.OpenEventW.argtypes = [
                wintypes.DWORD,
                wintypes.BOOL,
                wintypes.LPCWSTR,
            ]
            kernel32.OpenEventW.restype = wintypes.HANDLE
            h = kernel32.OpenEventW(
                EVENT_MODIFY_STATE | SYNCHRONIZE, False, _EVENT_NAME
            )
            if not h:
                log.warning("Could not open wake event (primary may be old build)")
                return False
            kernel32.SetEvent(h)
            kernel32.CloseHandle(h)
            log.info("Wake signal sent to primary instance")
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("notify_primary failed: %s", exc)
            return False

    def poll_wake(self) -> bool:
        """Non-blocking: True once if a secondary launch requested focus."""
        if not self._event:
            return False
        try:
            kernel32 = ctypes.windll.kernel32
            r = kernel32.WaitForSingleObject(self._event, 0)
            return r == WAIT_OBJECT_0
        except Exception:  # noqa: BLE001
            return False

    def release(self) -> None:
        try:
            kernel32 = ctypes.windll.kernel32
            if self._event:
                kernel32.CloseHandle(self._event)
                self._event = None
            if self._mutex:
                # Closing the last handle releases the named mutex for others
                kernel32.CloseHandle(self._mutex)
                self._mutex = None
        except Exception:  # noqa: BLE001
            pass
        self.is_primary = False
