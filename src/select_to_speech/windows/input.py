"""Synthetic keyboard input and key state on Windows (``SendInput``)."""

import ctypes
import time

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_INSERT = 0x2D
VK_C = 0x43
VK_LWIN = 0x5B
VK_RWIN = 0x5C
# Unassigned virtual key: pressing it does nothing in any application
VK_MASK = 0xE8

MODIFIER_KEYS = (VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN)
# Released alone, these open a menu (the window's menu bar, the Start menu)
MENU_KEYS = (VK_MENU, VK_LWIN, VK_RWIN)

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

# Classic console host and Windows Terminal
CONSOLE_WINDOW_CLASSES = frozenset(
    {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS"}
)

# Fixed-width types: ctypes.wintypes sizes differ outside Windows, and the layout
# below must be the 64-bit INPUT structure exactly (40 bytes)
_ULONG_PTR = ctypes.c_size_t


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32),
        ("dy", ctypes.c_int32),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    # The mouse member is the largest: it gives the union its real size
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_uint32), ("u", _INPUTUNION)]


def key_event(vk: int, up: bool = False, extended: bool = False) -> INPUT:
    """Build one key press or release."""
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if extended else 0)
    event = INPUT()
    event.type = INPUT_KEYBOARD
    event.ki = _KEYBDINPUT(vk, 0, flags, 0, 0)
    return event


def copy_events(use_insert: bool) -> list[INPUT]:
    """Key events of the copy shortcut: Ctrl+C, or Ctrl+Insert."""
    key, extended = (VK_INSERT, True) if use_insert else (VK_C, False)
    return [
        key_event(VK_CONTROL),
        key_event(key, extended=extended),
        key_event(key, up=True, extended=extended),
        key_event(VK_CONTROL, up=True),
    ]


class Keyboard:
    """Key state queries and synthetic key events."""

    def __init__(self):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SendInput.argtypes = [
            ctypes.c_uint,
            ctypes.POINTER(INPUT),
            ctypes.c_int,
        ]
        user32.SendInput.restype = ctypes.c_uint
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetClassNameW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_int,
        ]
        user32.GetClassNameW.restype = ctypes.c_int
        self._user32 = user32

    def send(self, events: list[INPUT]) -> bool:
        """Inject key events; False if Windows blocked them (elevated window)."""
        if not events:
            return True
        array = (INPUT * len(events))(*events)
        sent = self._user32.SendInput(len(events), array, ctypes.sizeof(INPUT))
        return sent == len(events)

    def is_down(self, vk: int) -> bool:
        return bool(self._user32.GetAsyncKeyState(vk) & 0x8000)

    def held_modifiers(self) -> list[int]:
        return [vk for vk in MODIFIER_KEYS if self.is_down(vk)]

    def foreground_window_class(self) -> str:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return ""
        buffer = ctypes.create_unicode_buffer(256)
        self._user32.GetClassNameW(hwnd, buffer, len(buffer))
        return buffer.value

    def _needs_menu_mask(self, held: list[int]) -> bool:
        """Whether releasing the held modifiers would open a menu.

        The hotkey's own key never reaches the application, which sees Alt or Win
        pressed and released alone and opens its menu bar or the Start menu. A key
        that does nothing, sent in between, prevents that. It is not sent when:

        - Ctrl is held too: a menu key released together with Ctrl opens nothing;
        - a console is in front: it has no menu to open, and any key press there
          clears the selection that is about to be copied.
        """
        if VK_CONTROL in held or not any(vk in MENU_KEYS for vk in held):
            return False
        return self.foreground_window_class() not in CONSOLE_WINDOW_CLASSES

    def clear_modifiers(self, timeout: float = 0.6) -> None:
        """Make sure no modifier is down before a shortcut is injected.

        The user is still holding the hotkey's modifiers when it fires, and they would
        combine with the injected keys. Their physical release is awaited; modifiers
        still down after ``timeout`` are released synthetically.
        """
        held = self.held_modifiers()
        if not held:
            return
        if self._needs_menu_mask(held):
            self.send([key_event(VK_MASK), key_event(VK_MASK, up=True)])

        deadline = time.monotonic() + timeout
        while held and time.monotonic() < deadline:
            time.sleep(0.01)
            held = self.held_modifiers()
        if held:
            self.send([key_event(vk, up=True) for vk in held])

    def send_copy(self) -> bool:
        """Send the copy shortcut to the foreground application.

        Consoles get Ctrl+Insert: there Ctrl+C with nothing selected interrupts the
        running program instead of copying.
        """
        use_insert = self.foreground_window_class() in CONSOLE_WINDOW_CLASSES
        return self.send(copy_events(use_insert))
