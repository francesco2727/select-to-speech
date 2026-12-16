"""Other processes on Windows."""

import ctypes
from typing import Any, Optional

SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0


def _kernel32() -> Any:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel32


def wait_for_exit(pid: int, timeout: float, kernel32: Optional[Any] = None) -> bool:
    """Wait for the process ``pid`` to end; True once it has (or was already gone)."""
    kernel32 = kernel32 or _kernel32()
    handle = kernel32.OpenProcess(SYNCHRONIZE, 0, pid)
    if not handle:
        # No such process any more
        return True
    try:
        result = kernel32.WaitForSingleObject(handle, int(timeout * 1000))
        return result == WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


def short_path(path: str, kernel32: Optional[Any] = None) -> str:
    """The 8.3 form of a path, for C libraries that only take ANSI paths.

    Returns the path unchanged when the volume has no short names.
    """
    if kernel32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetShortPathNameW.restype = ctypes.c_uint32
        kernel32.GetShortPathNameW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
        ]
    size = kernel32.GetShortPathNameW(path, None, 0)
    if not size:
        return path
    buffer = ctypes.create_unicode_buffer(size)
    if not kernel32.GetShortPathNameW(path, buffer, size):
        return path
    return buffer.value
