"""One desktop process owns this project's camera/controller connections."""

from __future__ import annotations

import ctypes as ct
import hashlib
import os
from pathlib import Path


class SingleInstance:
    """A Windows named mutex is released automatically even after process failure."""

    def __init__(self, project_root: Path) -> None:
        digest = hashlib.sha256(str(project_root.resolve()).casefold().encode()).hexdigest()[:24]
        self.name = "Local\\IgorZScan_" + digest
        self.handle = None
        self.acquired = False

    def __enter__(self):
        if os.name != "nt":
            self.acquired = True
            return self
        self.kernel = ct.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateMutexW.argtypes = [ct.c_void_p, ct.c_int, ct.c_wchar_p]
        self.kernel.CreateMutexW.restype = ct.c_void_p
        self.kernel.CloseHandle.argtypes = [ct.c_void_p]
        self.kernel.CloseHandle.restype = ct.c_int
        ct.set_last_error(0)
        self.handle = self.kernel.CreateMutexW(None, False, self.name)
        if not self.handle:
            raise ct.WinError(ct.get_last_error())
        self.acquired = ct.get_last_error() != 183  # ERROR_ALREADY_EXISTS
        return self

    @staticmethod
    def activate_existing() -> None:
        """Bring the existing Z-scan window forward without touching any hardware."""
        if os.name != "nt":
            return
        user = ct.WinDLL("user32", use_last_error=True)
        callback_type = ct.WINFUNCTYPE(ct.c_int, ct.c_void_p, ct.c_void_p)
        user.GetWindowTextW.argtypes = [ct.c_void_p, ct.c_wchar_p, ct.c_int]
        user.GetWindowTextW.restype = ct.c_int
        user.ShowWindow.argtypes = [ct.c_void_p, ct.c_int]
        user.SetForegroundWindow.argtypes = [ct.c_void_p]
        user.EnumWindows.argtypes = [callback_type, ct.c_void_p]
        @callback_type
        def visit(window, _):
            title = ct.create_unicode_buffer(256)
            user.GetWindowTextW(window, title, len(title))
            if title.value.startswith("Igor Z-scan v"):
                user.ShowWindow(window, 9)  # SW_RESTORE
                user.SetForegroundWindow(window)
                return 0
            return 1
        user.EnumWindows(visit, None)

    def __exit__(self, *_):
        if self.handle is not None:
            self.kernel.CloseHandle(self.handle)
            self.handle = None
