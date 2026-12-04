"""Win32 clipboard access: read text, and save and restore everything else.

Reading the selection sends a copy to the foreground application, which overwrites
what the user had on the clipboard. The previous content is therefore saved before
and put back afterwards, in every format that is plain memory (text, HTML, RTF,
file lists, device-independent bitmaps), not only as text.
"""

import contextlib
import logging
import time
from typing import Iterator

logger = logging.getLogger(__name__)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# Formats whose handle is not a global memory block (GDI objects, owner-drawn data):
# they cannot be copied byte by byte. Windows derives the bitmap and metafile ones
# again from the DIB and other memory formats that are restored.
_HANDLE_FORMATS = frozenset({2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E})
_PRIVATE_FORMATS = range(0x0200, 0x0400)  # CF_PRIVATEFIRST..CF_GDIOBJLAST

# Beyond this the previous content is restored only in part, rather than holding
# hundreds of megabytes (a large spreadsheet range renders dozens of formats)
MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024

# Tells clipboard history and cloud sync to ignore a change: restored content is
# already in the history from when the user copied it
_EXCLUDE_FROM_HISTORY = "ExcludeClipboardContentFromMonitorProcessing"

Snapshot = list[tuple[int, bytes]]


class ClipboardError(OSError):
    """The clipboard could not be opened (another program is holding it)."""


def is_memory_format(fmt: int) -> bool:
    """Whether a clipboard format's data is a global memory block."""
    return fmt not in _HANDLE_FORMATS and fmt not in _PRIVATE_FORMATS


def decode_unicode_text(raw: bytes) -> str:
    """Decode ``CF_UNICODETEXT`` data, which ends at the first NUL."""
    text = raw[: len(raw) - len(raw) % 2].decode("utf-16-le", errors="replace")
    end = text.find("\x00")
    return text if end < 0 else text[:end]


class Clipboard:
    """Clipboard operations; each call opens and closes the clipboard itself."""

    OPEN_RETRIES = 10
    OPEN_RETRY_DELAY_S = 0.01

    def __init__(self):
        import ctypes

        self._ctypes = ctypes
        handle = ctypes.c_void_p
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.CreateWindowExW.argtypes = [
            ctypes.c_uint32,
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            handle,
            handle,
            handle,
            handle,
        ]
        user32.CreateWindowExW.restype = handle
        user32.DestroyWindow.argtypes = [handle]
        user32.DestroyWindow.restype = ctypes.c_int
        user32.OpenClipboard.argtypes = [handle]
        user32.OpenClipboard.restype = ctypes.c_int
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = ctypes.c_int
        user32.EmptyClipboard.argtypes = []
        user32.EmptyClipboard.restype = ctypes.c_int
        user32.GetClipboardSequenceNumber.argtypes = []
        user32.GetClipboardSequenceNumber.restype = ctypes.c_uint32
        user32.EnumClipboardFormats.argtypes = [ctypes.c_uint]
        user32.EnumClipboardFormats.restype = ctypes.c_uint
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = handle
        user32.SetClipboardData.argtypes = [ctypes.c_uint, handle]
        user32.SetClipboardData.restype = handle
        user32.RegisterClipboardFormatW.argtypes = [ctypes.c_wchar_p]
        user32.RegisterClipboardFormatW.restype = ctypes.c_uint

        kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = handle
        kernel32.GlobalLock.argtypes = [handle]
        kernel32.GlobalLock.restype = handle
        kernel32.GlobalUnlock.argtypes = [handle]
        kernel32.GlobalUnlock.restype = ctypes.c_int
        kernel32.GlobalSize.argtypes = [handle]
        kernel32.GlobalSize.restype = ctypes.c_size_t
        kernel32.GlobalFree.argtypes = [handle]
        kernel32.GlobalFree.restype = handle

        self._user32 = user32
        self._kernel32 = kernel32

    @contextlib.contextmanager
    def _open(self) -> Iterator[None]:
        """Hold the clipboard open for the calling thread.

        The clipboard is opened for a window of our own: with no owner window,
        ``EmptyClipboard`` leaves the clipboard ownerless and setting data can fail.
        """
        user32 = self._user32
        hwnd = user32.CreateWindowExW(
            0, "STATIC", None, 0, 0, 0, 0, 0, None, None, None, None
        )
        try:
            for attempt in range(self.OPEN_RETRIES):
                if user32.OpenClipboard(hwnd):
                    break
                if attempt + 1 < self.OPEN_RETRIES:
                    time.sleep(self.OPEN_RETRY_DELAY_S)
            else:
                raise ClipboardError("the clipboard is held by another program")
            try:
                yield
            finally:
                user32.CloseClipboard()
        finally:
            if hwnd:
                user32.DestroyWindow(hwnd)

    def sequence_number(self) -> int:
        """Counter that Windows increments on every clipboard change."""
        return int(self._user32.GetClipboardSequenceNumber())

    def _read_handle(self, handle) -> bytes | None:
        """Copy a global memory block out of the open clipboard."""
        kernel32 = self._kernel32
        size = kernel32.GlobalSize(handle)
        if not size:
            return None
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return None
        try:
            return self._ctypes.string_at(pointer, size)
        finally:
            kernel32.GlobalUnlock(handle)

    def _write_format(self, fmt: int, data: bytes) -> bool:
        """Put ``data`` on the open clipboard; the system owns the memory on success."""
        ctypes = self._ctypes
        kernel32 = self._kernel32
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, max(len(data), 1))
        if not handle:
            return False
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not self._user32.SetClipboardData(fmt, handle):
            kernel32.GlobalFree(handle)
            return False
        return True

    def read_text(self) -> str | None:
        """Return the clipboard text, or None when it holds no text."""
        with self._open():
            handle = self._user32.GetClipboardData(CF_UNICODETEXT)
            raw = self._read_handle(handle) if handle else None
        return decode_unicode_text(raw) if raw is not None else None

    def snapshot(self) -> Snapshot:
        """Copy the clipboard content in every memory-backed format."""
        items: Snapshot = []
        total = 0
        with self._open():
            fmt = 0
            while True:
                fmt = self._user32.EnumClipboardFormats(fmt)
                if not fmt:
                    break
                if not is_memory_format(fmt):
                    continue
                handle = self._user32.GetClipboardData(fmt)
                data = self._read_handle(handle) if handle else None
                if data is None:
                    continue
                total += len(data)
                if total > MAX_SNAPSHOT_BYTES:
                    logger.warning(
                        "Clipboard content is too large to save in full; "
                        "it will be restored only in part"
                    )
                    break
                items.append((fmt, data))
        return items

    def restore(self, items: Snapshot) -> None:
        """Replace the clipboard content with a previous ``snapshot()``."""
        with self._open():
            self._user32.EmptyClipboard()
            for fmt, data in items:
                if not self._write_format(fmt, data):
                    logger.debug(f"Could not restore clipboard format {fmt}")
            if items:
                marker = self._user32.RegisterClipboardFormatW(_EXCLUDE_FROM_HISTORY)
                if marker:
                    self._write_format(marker, b"\x00\x00\x00\x00")
