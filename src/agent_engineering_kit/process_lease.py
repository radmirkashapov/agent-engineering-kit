"""Исключительное владение процессом с атомарной передачей дочернему процессу."""

from __future__ import annotations

import errno
import os
import stat
import subprocess
from pathlib import Path


def _kernel():
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


class ProcessLease:
    def __init__(self, handle: int):
        self.handle = handle
        self.closed = False

    @classmethod
    def acquire(cls, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            class Attributes(ctypes.Structure):
                _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]
            attributes = Attributes(ctypes.sizeof(Attributes), None, True)
            handle = _kernel().CreateFileW(str(path), 0xC0000000, 0, ctypes.byref(attributes), 4, 0x80, None)
            if handle == ctypes.c_void_p(-1).value:
                code = ctypes.get_last_error()
                if code in {32, 33}:
                    return None
                raise OSError(code, "Не удалось получить владение фоновым обновлением")
            return cls(handle)
        import fcntl
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            os.close(descriptor)
            if error.errno in {errno.EACCES, errno.EAGAIN}:
                return None
            raise
        return cls(descriptor)

    @classmethod
    def inherited(cls, handle: int):
        if os.name == "nt":
            os.set_handle_inheritable(handle, False)
        else:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                raise ValueError("Неверный дескриптор обновления")
            os.set_inheritable(handle, False)
        return cls(handle)

    def spawn_options(self):
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {"handle_list": [self.handle]}
            return {"startupinfo": startup, "close_fds": True}
        return {"pass_fds": (self.handle,)}

    def close(self):
        if not self.closed:
            # Не LOCK_UN: POSIX parent/child используют одно open file description.
            # Владение снимается только после закрытия последнего унаследованного handle.
            if os.name == "nt":
                _kernel().CloseHandle(self.handle)
            else:
                os.close(self.handle)
            self.closed = True
