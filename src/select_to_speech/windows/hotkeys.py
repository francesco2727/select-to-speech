"""Global hotkeys on Windows through ``RegisterHotKey``.

Unlike a keyboard hook that only listens, a registered hotkey is swallowed by the
system: the foreground application never sees the combination, so it cannot react to
it (menu accelerators, typed characters) while the selection is being read.
"""

import logging
import threading
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
WM_USER = 0x0400
PM_NOREMOVE = 0x0000

ERROR_HOTKEY_ALREADY_REGISTERED = 1409

# Reasons a hotkey could not be registered, as reported to the GUI
REASON_IN_USE = "in_use"
REASON_UNSUPPORTED = "unsupported"
REASON_ERROR = "error"

_MODIFIERS: dict[str, int] = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "cmd": MOD_WIN,
    "super": MOD_WIN,
    "win": MOD_WIN,
}

_NAMED_KEYS: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "pause": 0x13,
    "caps_lock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "page_up": 0x21,
    "page_down": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "print_screen": 0x2C,
    "insert": 0x2D,
    "delete": 0x2E,
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
}


def _split_hotkey(hotkey: str) -> list[str]:
    """Split ``<ctrl>+<alt>+a`` into its tokens, keeping a literal ``+`` key."""
    plus_key = hotkey == "+" or hotkey.endswith("++")
    if plus_key:
        hotkey = hotkey[:-1].rstrip("+")
    tokens = [t for t in hotkey.split("+") if t] if hotkey else []
    if plus_key:
        tokens.append("+")
    return tokens


def parse_hotkey(
    hotkey: str, vk_for_char: Optional[Callable[[str], Optional[int]]] = None
) -> tuple[int, int]:
    """Translate a pynput-style hotkey into ``(modifier flags, virtual-key code)``.

    ``vk_for_char`` resolves punctuation and other layout-dependent characters.
    Raises ``ValueError`` when the hotkey cannot be registered as written.
    """
    modifiers = 0
    vk: Optional[int] = None
    for token in _split_hotkey(hotkey.strip()):
        name = token[1:-1] if len(token) > 2 and token[0] == "<" else token
        name = name.lower()
        if name in _MODIFIERS:
            modifiers |= _MODIFIERS[name]
            continue
        if vk is not None:
            raise ValueError(f"more than one key in hotkey '{hotkey}'")
        if name in _NAMED_KEYS:
            vk = _NAMED_KEYS[name]
        elif len(name) == 1 and name.isascii() and name.isalnum():
            vk = ord(name.upper())
        elif len(name) == 1 and vk_for_char is not None:
            vk = vk_for_char(name)
        if vk is None:
            raise ValueError(f"unknown key '{token}' in hotkey '{hotkey}'")
    if vk is None:
        raise ValueError(f"no key in hotkey '{hotkey}'")
    return modifiers, vk


class _Win32:
    """The few user32/kernel32 calls the listener needs (one instance per thread)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._msg = wintypes.MSG()
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        user32.RegisterHotKey.argtypes = [
            wintypes.HWND,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
        message_args = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        user32.GetMessageW.argtypes = message_args
        user32.GetMessageW.restype = ctypes.c_int  # -1 on error
        user32.PeekMessageW.argtypes = [*message_args, wintypes.UINT]
        user32.PeekMessageW.restype = wintypes.BOOL
        user32.PostThreadMessageW.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        user32.PostThreadMessageW.restype = wintypes.BOOL
        user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
        user32.VkKeyScanW.restype = ctypes.c_short
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD

        self._user32 = user32
        self._kernel32 = kernel32

    def thread_id(self) -> int:
        return int(self._kernel32.GetCurrentThreadId())

    def ensure_queue(self) -> None:
        """Create this thread's message queue, so that a quit message can be posted."""
        ctypes = self._ctypes
        self._user32.PeekMessageW(
            ctypes.byref(self._msg), None, WM_USER, WM_USER, PM_NOREMOVE
        )

    def register(self, hotkey_id: int, modifiers: int, vk: int) -> int:
        """Register a hotkey for this thread; return 0 or the Win32 error code."""
        if self._user32.RegisterHotKey(None, hotkey_id, modifiers, vk):
            return 0
        return self._ctypes.get_last_error() or -1

    def unregister(self, hotkey_id: int) -> None:
        self._user32.UnregisterHotKey(None, hotkey_id)

    def wait_hotkey(self) -> Optional[int]:
        """Block until a hotkey fires (its id) or the thread is asked to quit (None)."""
        ctypes = self._ctypes
        while True:
            result = self._user32.GetMessageW(ctypes.byref(self._msg), None, 0, 0)
            if result <= 0:
                return None
            if self._msg.message == WM_HOTKEY:
                return int(self._msg.wParam)

    def post_quit(self, thread_id: int) -> None:
        self._user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)

    def vk_for_char(self, char: str) -> Optional[int]:
        """Virtual key producing ``char`` on the current layout without modifiers."""
        result = self._user32.VkKeyScanW(char)
        if result == -1 or (result >> 8) & 0xFF:
            return None
        return result & 0xFF


class WindowsHotkeyListener:
    """Runs callbacks for global hotkeys; same surface as pynput's ``GlobalHotKeys``.

    Hotkeys belong to the thread that registered them, so registration, the message
    loop and unregistration all happen on one dedicated thread.
    """

    def __init__(self, hotkeys: dict[str, Callable[[], None]], api: Any = None):
        self._hotkeys = dict(hotkeys)
        self._api = api
        # hotkey string -> reason it could not be registered
        self.errors: dict[str, str] = {}
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._ready = threading.Event()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="Hotkeys", daemon=True)
        self._thread.start()
        # Registration results are known once start() returns
        self._ready.wait(timeout=2.0)

    def _run(self) -> None:
        registered: dict[int, Callable[[], None]] = {}
        api = self._api
        try:
            if api is None:
                api = self._api = _Win32()
            api.ensure_queue()
            self._thread_id = api.thread_id()
            for hotkey_id, (hotkey, callback) in enumerate(
                self._hotkeys.items(), start=1
            ):
                try:
                    modifiers, vk = parse_hotkey(hotkey, api.vk_for_char)
                except ValueError as e:
                    logger.error(f"Cannot register hotkey: {e}")
                    self.errors[hotkey] = REASON_UNSUPPORTED
                    continue
                error = api.register(hotkey_id, modifiers | MOD_NOREPEAT, vk)
                if error == 0:
                    registered[hotkey_id] = callback
                elif error == ERROR_HOTKEY_ALREADY_REGISTERED:
                    logger.error(
                        f"Hotkey {hotkey} is already used by Windows or another program"
                    )
                    self.errors[hotkey] = REASON_IN_USE
                else:
                    logger.error(f"Cannot register hotkey {hotkey}: error {error}")
                    self.errors[hotkey] = REASON_ERROR
        except Exception as e:
            logger.error(f"Hotkey listener failed to start: {e}", exc_info=True)
            for hotkey in self._hotkeys:
                self.errors.setdefault(hotkey, REASON_ERROR)
        finally:
            self._ready.set()

        if api is None:
            return
        try:
            while registered:
                hotkey_id = api.wait_hotkey()
                if hotkey_id is None:
                    break
                callback = registered.get(hotkey_id)
                if callback is None:
                    continue
                try:
                    callback()
                except Exception:
                    logger.exception("Hotkey callback failed")
        finally:
            for hotkey_id in registered:
                api.unregister(hotkey_id)

    def stop(self) -> None:
        thread = self._thread
        if thread is None or not thread.is_alive():
            return
        if self._api is not None and self._thread_id is not None:
            self._api.post_quit(self._thread_id)

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)
