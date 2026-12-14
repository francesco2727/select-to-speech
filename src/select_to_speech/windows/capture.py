"""Screen region capture on Windows, with the app's own selection overlay.

The whole desktop (every monitor) is photographed first; a borderless window then
covers it showing the photograph dimmed, and the user drags a rectangle over it. The
rectangle is cut out of the photograph already in memory, so what is read is what was
on screen when the shortcut was pressed (open menus and tooltips included), and
neither the clipboard nor any other application is involved.

Esc, the right mouse button or switching to another window cancel the capture.
"""

import logging
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# left, top, right, bottom in pixels of the photograph; right and bottom are excluded
Rect = tuple[int, int, int, int]

WINDOW_CLASS = "SelectToSpeechRegionOverlay"

WM_DESTROY = 0x0002
WM_ACTIVATE = 0x0006
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_DISPLAYCHANGE = 0x007E
WM_KEYDOWN = 0x0100
WM_TIMER = 0x0113
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_HOTKEY = 0x0312

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
SW_SHOW = 5
VK_ESCAPE = 0x1B
MOD_NOREPEAT = 0x4000
IDC_CROSS = 32515
SRCCOPY = 0x00CC0020

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# Coordinates in physical pixels on every monitor, whatever its scale: the
# photograph is in physical pixels too
DPI_PER_MONITOR_AWARE_V2 = -4
DPI_PER_MONITOR_AWARE = -3

# Brightness of the screen outside the selected rectangle
DIM = 0.55
BORDER_PX = 1
BORDER_COLOR = 0x00D77800  # COLORREF (0x00BBGGRR) of the Windows accent blue

_TIMER_ID = 1
_HOTKEY_ID = 1


class Selection:
    """The rectangle being dragged over a ``width`` x ``height`` photograph."""

    # A smaller rectangle is a click or a slip of the hand, not a region to read
    MIN_SIZE = 8

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self._anchor: Optional[tuple[int, int]] = None
        # What is highlighted now
        self.rect: Optional[Rect] = None
        # The chosen region; None while choosing and when cancelled
        self.result: Optional[Rect] = None
        self.done = False

    def _clamp(self, x: int, y: int) -> tuple[int, int]:
        return (
            min(max(x, 0), self.width - 1),
            min(max(y, 0), self.height - 1),
        )

    def _span(self, x: int, y: int) -> Rect:
        assert self._anchor is not None
        ax, ay = self._anchor
        x, y = self._clamp(x, y)
        return (min(ax, x), min(ay, y), max(ax, x) + 1, max(ay, y) + 1)

    def press(self, x: int, y: int) -> None:
        if self.done:
            return
        self._anchor = self._clamp(x, y)
        self.rect = None

    def move(self, x: int, y: int) -> None:
        if self.done or self._anchor is None:
            return
        self.rect = self._span(x, y)

    def release(self, x: int, y: int) -> None:
        if self.done or self._anchor is None:
            return
        left, top, right, bottom = rect = self._span(x, y)
        self._anchor = None
        if right - left < self.MIN_SIZE or bottom - top < self.MIN_SIZE:
            # Stay open: the user can drag again
            self.rect = None
            return
        self.rect = self.result = rect
        self.done = True

    def cancel(self) -> None:
        if self.done:
            return
        self._anchor = None
        self.rect = self.result = None
        self.done = True


def _signed_word(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def _union(a: Optional[Rect], b: Optional[Rect]) -> Optional[Rect]:
    if a is None or b is None:
        return a or b
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


class _Win32:
    """The screen grab and the overlay window (replaced by a fake in tests)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        lresult = ctypes.c_ssize_t
        self._WNDPROC = ctypes.WINFUNCTYPE(
            lresult, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        )

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("lpfnWndProc", self._WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HANDLE),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HANDLE),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
            ]

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wintypes.HDC),
                ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        self._WNDCLASSW = WNDCLASSW
        self._PAINTSTRUCT = PAINTSTRUCT
        self._BITMAPINFOHEADER = BITMAPINFOHEADER

        def declare(function, restype, *argtypes):
            function.restype = restype
            function.argtypes = list(argtypes)

        hwnd, hdc, handle = wintypes.HWND, wintypes.HDC, wintypes.HANDLE
        integer, uint, bool_ = ctypes.c_int, wintypes.UINT, wintypes.BOOL
        rect_p = ctypes.POINTER(wintypes.RECT)
        msg_p = ctypes.POINTER(wintypes.MSG)

        declare(user32.RegisterClassW, wintypes.ATOM, ctypes.POINTER(WNDCLASSW))
        declare(
            user32.UnregisterClassW, bool_, wintypes.LPCWSTR, wintypes.HINSTANCE
        )
        declare(
            user32.CreateWindowExW,
            hwnd,
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            integer,
            integer,
            integer,
            integer,
            hwnd,
            handle,
            wintypes.HINSTANCE,
            ctypes.c_void_p,
        )
        declare(user32.DestroyWindow, bool_, hwnd)
        declare(
            user32.DefWindowProcW,
            lresult,
            hwnd,
            uint,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        declare(user32.ShowWindow, bool_, hwnd, integer)
        declare(user32.SetForegroundWindow, bool_, hwnd)
        declare(user32.SetFocus, hwnd, hwnd)
        declare(user32.GetMessageW, integer, msg_p, hwnd, uint, uint)
        declare(user32.TranslateMessage, bool_, msg_p)
        declare(user32.DispatchMessageW, lresult, msg_p)
        declare(user32.PostQuitMessage, None, integer)
        declare(user32.LoadCursorW, handle, wintypes.HINSTANCE, ctypes.c_void_p)
        declare(user32.SetCapture, hwnd, hwnd)
        declare(user32.ReleaseCapture, bool_)
        declare(user32.InvalidateRect, bool_, hwnd, rect_p, bool_)
        declare(user32.BeginPaint, hdc, hwnd, ctypes.POINTER(PAINTSTRUCT))
        declare(user32.EndPaint, bool_, hwnd, ctypes.POINTER(PAINTSTRUCT))
        declare(user32.FillRect, integer, hdc, rect_p, handle)
        declare(
            user32.SetTimer, ctypes.c_size_t, hwnd, ctypes.c_size_t, uint, ctypes.c_void_p
        )
        declare(user32.KillTimer, bool_, hwnd, ctypes.c_size_t)
        declare(user32.RegisterHotKey, bool_, hwnd, integer, uint, uint)
        declare(user32.UnregisterHotKey, bool_, hwnd, integer)
        declare(user32.GetSystemMetrics, integer, integer)

        declare(gdi32.CreateCompatibleDC, hdc, hdc)
        declare(gdi32.DeleteDC, bool_, hdc)
        declare(
            gdi32.CreateDIBSection,
            handle,
            hdc,
            ctypes.c_void_p,
            uint,
            ctypes.POINTER(ctypes.c_void_p),
            handle,
            wintypes.DWORD,
        )
        declare(gdi32.SelectObject, handle, hdc, handle)
        declare(gdi32.DeleteObject, bool_, handle)
        declare(
            gdi32.BitBlt,
            bool_,
            hdc,
            integer,
            integer,
            integer,
            integer,
            hdc,
            integer,
            integer,
            wintypes.DWORD,
        )
        declare(gdi32.CreateSolidBrush, handle, wintypes.COLORREF)
        declare(gdi32.ExcludeClipRect, integer, hdc, integer, integer, integer, integer)
        declare(gdi32.SaveDC, integer, hdc)
        declare(gdi32.RestoreDC, bool_, hdc, integer)
        declare(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)

        # Windows 10 1607 and later
        self._set_dpi_context = getattr(user32, "SetThreadDpiAwarenessContext", None)
        if self._set_dpi_context is not None:
            declare(self._set_dpi_context, ctypes.c_void_p, ctypes.c_void_p)

        self._user32 = user32
        self._gdi32 = gdi32
        self._instance = kernel32.GetModuleHandleW(None)

        self._selection: Optional[Selection] = None
        self._closing = False
        self._bright_dc = None
        self._dim_dc = None
        self._border_brush = None

    # --- Coordinates ------------------------------------------------------------

    def _enter_physical_pixels(self) -> Any:
        """Make this thread see every monitor in physical pixels; return what to
        hand to ``_leave_physical_pixels``."""
        if self._set_dpi_context is None:
            return None
        for context in (DPI_PER_MONITOR_AWARE_V2, DPI_PER_MONITOR_AWARE):
            previous = self._set_dpi_context(context)
            if previous:
                return previous
        return None

    def _leave_physical_pixels(self, previous: Any) -> None:
        if previous and self._set_dpi_context is not None:
            self._set_dpi_context(previous)

    def _desktop(self) -> Rect:
        """Left, top, width and height of the area covered by all the monitors."""
        metric = self._user32.GetSystemMetrics
        return (
            metric(SM_XVIRTUALSCREEN),
            metric(SM_YVIRTUALSCREEN),
            metric(SM_CXVIRTUALSCREEN),
            metric(SM_CYVIRTUALSCREEN),
        )

    # --- Photograph -------------------------------------------------------------

    def grab(self) -> Any:
        """A photograph of every monitor (a Pillow image)."""
        from PIL import ImageGrab

        image = ImageGrab.grab(all_screens=True, include_layered_windows=True)
        return image.convert("RGB") if image.mode != "RGB" else image

    # --- Overlay ----------------------------------------------------------------

    def select(self, image: Any, selection: Selection, timeout_s: float) -> None:
        """Show ``image`` over the whole desktop and let the user drag a rectangle;
        returns once ``selection`` is done."""
        previous = self._enter_physical_pixels()
        try:
            left, top, width, height = self._desktop()
            if (width, height) != tuple(image.size):
                # Mouse positions would not match the pixels of the photograph
                raise OSError(
                    f"the desktop is {width}x{height} but its photograph is "
                    f"{image.size[0]}x{image.size[1]}"
                )
            self._selection = selection
            self._closing = False
            self._run_window(image, left, top, width, height, timeout_s)
        finally:
            self._selection = None
            self._leave_physical_pixels(previous)

    def _bitmap_dc(self, image: Any) -> tuple[Any, Any, Any]:
        """A memory device context holding ``image``; also its bitmap and the one
        it replaced, to release both."""
        ctypes = self._ctypes
        width, height = image.size
        header = self._BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(header)
        header.biWidth = width
        header.biHeight = -height  # top-down, like the image
        header.biPlanes = 1
        header.biBitCount = 32
        bits = ctypes.c_void_p()
        bitmap = self._gdi32.CreateDIBSection(
            None, ctypes.byref(header), 0, ctypes.byref(bits), None, 0
        )
        if not bitmap or not bits:
            raise ctypes.WinError(ctypes.get_last_error())
        data = image.tobytes("raw", "BGRX")
        ctypes.memmove(bits, data, len(data))
        dc = self._gdi32.CreateCompatibleDC(None)
        return dc, bitmap, self._gdi32.SelectObject(dc, bitmap)

    def _release_bitmap_dc(self, held: Optional[tuple[Any, Any, Any]]) -> None:
        if held is None:
            return
        dc, bitmap, replaced = held
        self._gdi32.SelectObject(dc, replaced)
        self._gdi32.DeleteObject(bitmap)
        self._gdi32.DeleteDC(dc)

    def _run_window(
        self, image: Any, left: int, top: int, width: int, height: int, timeout_s: float
    ) -> None:
        ctypes, user32 = self._ctypes, self._user32
        bright = dim = None
        registered = False
        # Kept alive for as long as the window class exists
        procedure = self._WNDPROC(self._window_procedure)
        try:
            bright = self._bitmap_dc(image)
            dim = self._bitmap_dc(image.point(lambda value: int(value * DIM)))
            self._bright_dc, self._dim_dc = bright[0], dim[0]
            self._border_brush = self._gdi32.CreateSolidBrush(BORDER_COLOR)

            window_class = self._WNDCLASSW()
            window_class.lpfnWndProc = procedure
            window_class.hInstance = self._instance
            window_class.hCursor = user32.LoadCursorW(None, IDC_CROSS)
            window_class.lpszClassName = WINDOW_CLASS
            if not user32.RegisterClassW(ctypes.byref(window_class)):
                raise ctypes.WinError(ctypes.get_last_error())
            registered = True

            window = user32.CreateWindowExW(
                WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
                WINDOW_CLASS,
                "Select to Speech",
                WS_POPUP,
                left,
                top,
                width,
                height,
                None,
                None,
                self._instance,
                None,
            )
            if not window:
                raise ctypes.WinError(ctypes.get_last_error())

            user32.SetTimer(window, _TIMER_ID, int(timeout_s * 1000), None)
            # Esc must cancel even if Windows does not give the keyboard to the window
            user32.RegisterHotKey(window, _HOTKEY_ID, MOD_NOREPEAT, VK_ESCAPE)
            user32.ShowWindow(window, SW_SHOW)
            user32.SetForegroundWindow(window)
            user32.SetFocus(window)

            message = self._wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
        finally:
            if registered:
                user32.UnregisterClassW(WINDOW_CLASS, self._instance)
            if self._border_brush:
                self._gdi32.DeleteObject(self._border_brush)
            self._release_bitmap_dc(bright)
            self._release_bitmap_dc(dim)
            self._bright_dc = self._dim_dc = self._border_brush = None

    def _window_procedure(self, window, message, wparam, lparam):
        selection = self._selection
        try:
            if message == WM_DESTROY:
                self._user32.PostQuitMessage(0)
                return 0
            if selection is None:
                return self._user32.DefWindowProcW(window, message, wparam, lparam)
            if message == WM_PAINT:
                self._paint(window, selection)
                return 0
            if message == WM_ERASEBKGND:
                return 1  # everything is painted in WM_PAINT: no flicker

            shown = selection.rect
            if message in (WM_LBUTTONDOWN, WM_MOUSEMOVE, WM_LBUTTONUP):
                x, y = _signed_word(lparam), _signed_word(lparam >> 16)
                if message == WM_LBUTTONDOWN:
                    self._user32.SetCapture(window)
                    selection.press(x, y)
                elif message == WM_MOUSEMOVE:
                    selection.move(x, y)
                else:
                    self._user32.ReleaseCapture()
                    selection.release(x, y)
            elif (
                message in (WM_RBUTTONDOWN, WM_HOTKEY, WM_TIMER, WM_DISPLAYCHANGE)
                or (message == WM_KEYDOWN and wparam == VK_ESCAPE)
                or (message == WM_ACTIVATE and wparam & 0xFFFF == 0)
            ):
                selection.cancel()
            else:
                return self._user32.DefWindowProcW(window, message, wparam, lparam)

            if selection.done:
                self._close(window)
            elif selection.rect != shown:
                self._invalidate(window, _union(shown, selection.rect))
            return 0
        except Exception:
            # An exception cannot cross the callback: close instead of freezing the
            # screen under a window that no longer answers
            logger.exception("Screen selection overlay failed")
            if selection is not None:
                selection.cancel()
            self._close(window)
            return 0

    def _close(self, window: Any) -> None:
        if self._closing:
            return
        self._closing = True
        self._user32.ReleaseCapture()
        self._user32.KillTimer(window, _TIMER_ID)
        self._user32.UnregisterHotKey(window, _HOTKEY_ID)
        self._user32.DestroyWindow(window)

    def _invalidate(self, window: Any, rect: Optional[Rect]) -> None:
        if rect is None:
            return
        area = self._wintypes.RECT(
            rect[0] - BORDER_PX,
            rect[1] - BORDER_PX,
            rect[2] + BORDER_PX,
            rect[3] + BORDER_PX,
        )
        self._user32.InvalidateRect(window, self._ctypes.byref(area), False)

    def _paint(self, window: Any, selection: Selection) -> None:
        """Dimmed screen, the selected rectangle at full brightness and a border
        around it. No pixel is painted twice, so nothing flickers while dragging."""
        ctypes, gdi32 = self._ctypes, self._gdi32
        paint = self._PAINTSTRUCT()
        dc = self._user32.BeginPaint(window, ctypes.byref(paint))
        try:
            area = paint.rcPaint
            rect = selection.rect
            state = gdi32.SaveDC(dc)
            if rect is not None:
                gdi32.ExcludeClipRect(
                    dc,
                    rect[0] - BORDER_PX,
                    rect[1] - BORDER_PX,
                    rect[2] + BORDER_PX,
                    rect[3] + BORDER_PX,
                )
            gdi32.BitBlt(
                dc,
                area.left,
                area.top,
                area.right - area.left,
                area.bottom - area.top,
                self._dim_dc,
                area.left,
                area.top,
                SRCCOPY,
            )
            gdi32.RestoreDC(dc, state)
            if rect is None:
                return
            left, top, right, bottom = rect
            gdi32.BitBlt(
                dc,
                left,
                top,
                right - left,
                bottom - top,
                self._bright_dc,
                left,
                top,
                SRCCOPY,
            )
            b = BORDER_PX
            for edge in (
                (left - b, top - b, right + b, top),
                (left - b, bottom, right + b, bottom + b),
                (left - b, top, left, bottom),
                (right, top, right + b, bottom),
            ):
                self._user32.FillRect(
                    dc, ctypes.byref(self._wintypes.RECT(*edge)), self._border_brush
                )
        finally:
            self._user32.EndPaint(window, ctypes.byref(paint))


class WindowsScreenCapture:
    """Lets the user drag a rectangle on the screen and saves it as an image."""

    # The user may take a while to choose the region
    TIMEOUT_S = 60.0

    def __init__(self, api: Any = None):
        self._api = api

    def capture_region(self, output_path: Path | str) -> bool:
        """Interactive rectangular selection saved to ``output_path`` as PNG."""
        out_file = Path(output_path)
        try:
            api = self._api if self._api is not None else _Win32()
            image = api.grab()
            selection = Selection(*image.size)
            logger.info("Starting rectangular screen selection")
            api.select(image, selection, self.TIMEOUT_S)
        except Exception as e:
            logger.error(f"Cannot show the screen selection: {e}")
            return False

        if selection.result is None:
            logger.info("Screen capture cancelled")
            return False

        try:
            image.crop(selection.result).save(out_file, "PNG")
        except Exception as e:
            logger.error(f"Could not save the screen capture: {e}")
            return False

        logger.info(f"Screen capture saved to {out_file}")
        return True
