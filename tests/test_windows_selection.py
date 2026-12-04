"""Reading the selection on Windows, with fake clipboard and keyboard backends."""

import ctypes
import sys

import pytest

from select_to_speech import selection_listener as selection_listener_module
from select_to_speech.config import KeyboardConfig
from select_to_speech.windows import clipboard as clipboard_module
from select_to_speech.windows import input as input_module
from select_to_speech.windows.selection import WindowsSelectionListener

CF_UNICODETEXT = 13
CF_DIB = 8
PREVIOUS = [(CF_DIB, b"image-bytes"), (49161, b"<html>")]


class FakeClipboard:
    def __init__(self, content=None):
        self.content = list(PREVIOUS if content is None else content)
        self.sequence = 100
        self.log: list[str] = []
        self.fail_snapshot = False

    def sequence_number(self) -> int:
        return self.sequence

    def set(self, content) -> None:
        """What an application does on copy: replace the content."""
        self.content = list(content)
        self.sequence += 1

    def snapshot(self):
        self.log.append("snapshot")
        if self.fail_snapshot:
            raise clipboard_module.ClipboardError("busy")
        return list(self.content)

    def read_text(self):
        self.log.append("read_text")
        for fmt, data in self.content:
            if fmt == CF_UNICODETEXT:
                return data.decode("utf-16-le")
        return None

    def restore(self, items) -> None:
        self.log.append("restore")
        self.set(items)


class FakeKeyboard:
    def __init__(self, clipboard: FakeClipboard, copies=None, blocked: bool = False):
        self.clipboard = clipboard
        self.copies = copies  # clipboard content the "application" produces
        self.blocked = blocked
        self.log: list[str] = []

    def clear_modifiers(self, timeout: float = 0.6) -> None:
        self.log.append("clear_modifiers")

    def send_copy(self) -> bool:
        self.log.append("send_copy")
        if self.blocked:
            return False
        if self.copies is not None:
            self.clipboard.set(self.copies)
        return True


def _text(value: str):
    return [(CF_UNICODETEXT, value.encode("utf-16-le"))]


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(WindowsSelectionListener, "COPY_TIMEOUT_S", 0.05)
    monkeypatch.setattr(WindowsSelectionListener, "SETTLE_S", 0.01)
    monkeypatch.setattr(WindowsSelectionListener, "POLL_S", 0.002)


def _listener(copies=None, content=None, blocked=False):
    clipboard = FakeClipboard(content)
    keyboard = FakeKeyboard(clipboard, copies, blocked)
    return WindowsSelectionListener(clipboard, keyboard), clipboard, keyboard


def test_returns_the_copied_text_and_restores_every_format(fast):
    listener, clipboard, keyboard = _listener(copies=_text("ciao mondo"))

    assert listener.get_primary_selection() == "ciao mondo"

    # Not just the text: the image and HTML the user had copied are back
    assert clipboard.content == PREVIOUS
    assert keyboard.log == ["clear_modifiers", "send_copy"]
    assert clipboard.log == ["snapshot", "read_text", "restore"]


def test_modifiers_are_cleared_before_the_copy_is_sent(fast):
    listener, _, keyboard = _listener(copies=_text("x"))
    listener.get_primary_selection()
    assert keyboard.log.index("clear_modifiers") < keyboard.log.index("send_copy")


def test_text_equal_to_the_previous_clipboard_is_still_returned(fast):
    """The user copied a sentence, then asks to read the same sentence."""
    same = _text("stessa frase")
    listener, clipboard, _ = _listener(copies=same, content=same)

    assert listener.get_primary_selection() == "stessa frase"
    assert clipboard.content == same


def test_nothing_selected_leaves_the_clipboard_untouched(fast):
    listener, clipboard, _ = _listener(copies=None)

    assert listener.get_primary_selection() is None
    assert clipboard.content == PREVIOUS
    assert clipboard.sequence == 100
    assert "restore" not in clipboard.log


def test_non_text_copy_returns_none_and_restores(fast):
    listener, clipboard, _ = _listener(copies=[(CF_DIB, b"new image")])

    assert listener.get_primary_selection() is None
    assert clipboard.content == PREVIOUS


def test_whitespace_only_copy_returns_none_and_restores(fast):
    listener, clipboard, _ = _listener(copies=_text("  \r\n "))

    assert listener.get_primary_selection() is None
    assert clipboard.content == PREVIOUS


def test_empty_clipboard_is_restored_as_empty(fast):
    listener, clipboard, _ = _listener(copies=_text("ciao"), content=[])

    assert listener.get_primary_selection() == "ciao"
    assert clipboard.content == []


def test_no_copy_is_sent_when_the_clipboard_cannot_be_saved(fast):
    """Sending a copy without a saved clipboard would lose what the user had."""
    listener, clipboard, keyboard = _listener(copies=_text("ciao"))
    clipboard.fail_snapshot = True

    assert listener.get_primary_selection() is None
    assert keyboard.log == []
    assert clipboard.content == PREVIOUS


def test_blocked_input_returns_none(fast):
    listener, clipboard, _ = _listener(copies=_text("ciao"), blocked=True)

    assert listener.get_primary_selection() is None
    assert clipboard.content == PREVIOUS
    assert "restore" not in clipboard.log


def test_clipboard_is_restored_even_if_reading_the_text_fails(fast):
    listener, clipboard, _ = _listener(copies=_text("ciao"))

    def broken():
        raise clipboard_module.ClipboardError("busy")

    clipboard.read_text = broken

    assert listener.get_primary_selection() is None
    assert clipboard.content == PREVIOUS


def test_waits_for_an_application_that_fills_the_clipboard_in_steps(fast, monkeypatch):
    """Applications empty the clipboard, then add formats: read only once it settles."""
    listener, clipboard, keyboard = _listener()
    monkeypatch.setattr(WindowsSelectionListener, "SETTLE_S", 0.05)
    calls = {"n": 0}
    real_sequence = clipboard.sequence_number

    def stepping_sequence():
        calls["n"] += 1
        if calls["n"] == 3:
            clipboard.set([])  # EmptyClipboard
        elif calls["n"] == 5:
            clipboard.set(_text("testo completo"))
        return real_sequence()

    clipboard.sequence_number = stepping_sequence
    keyboard.copies = None

    assert listener.get_primary_selection() == "testo completo"


def test_factory_returns_the_windows_listener(monkeypatch):
    monkeypatch.setattr(selection_listener_module.sys, "platform", "win32")
    listener = selection_listener_module.create_selection_listener()
    assert isinstance(listener, WindowsSelectionListener)
    assert listener.last_selection == ""


# --- pure helpers of the Win32 layers ---------------------------------------------


def test_input_structure_has_the_64_bit_win32_layout():
    """SendInput rejects events whose size is not exactly sizeof(INPUT)."""
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        pytest.skip("layout checked for 64-bit only")
    assert ctypes.sizeof(input_module.INPUT) == 40
    assert input_module.INPUT.u.offset == 8
    assert input_module._KEYBDINPUT.dwFlags.offset == 4


@pytest.mark.parametrize("use_insert,key,extended", [(False, 0x43, 0), (True, 0x2D, 1)])
def test_copy_events_press_and_release_in_order(use_insert, key, extended):
    events = input_module.copy_events(use_insert)

    assert [(e.type, e.ki.wVk) for e in events] == [
        (1, 0x11),
        (1, key),
        (1, key),
        (1, 0x11),
    ]
    up = input_module.KEYEVENTF_KEYUP
    assert [e.ki.dwFlags & up for e in events] == [0, 0, up, up]
    assert [e.ki.dwFlags & 1 for e in events] == [0, extended, extended, 0]


class _ScriptedKeyboard(input_module.Keyboard):
    """The real modifier logic over scripted key state (no Win32 calls)."""

    def __init__(self, held, window_class="Notepad", release_after=1):
        self.held = list(held)
        self.window_class = window_class
        self.release_after = release_after  # polls until the user lets go
        self.sent: list[tuple[int, bool]] = []
        self._polls = 0

    def held_modifiers(self):
        self._polls += 1
        return list(self.held) if self._polls <= self.release_after else []

    def foreground_window_class(self):
        return self.window_class

    def send(self, events):
        self.sent.extend(
            (e.ki.wVk, bool(e.ki.dwFlags & input_module.KEYEVENTF_KEYUP))
            for e in events
        )
        return True


MASK = [(input_module.VK_MASK, False), (input_module.VK_MASK, True)]
ALT, CTRL, WIN = input_module.VK_MENU, input_module.VK_CONTROL, input_module.VK_LWIN


def test_alt_alone_is_masked_so_the_menu_bar_does_not_open():
    keyboard = _ScriptedKeyboard(held=[ALT])
    keyboard.clear_modifiers(timeout=0.2)
    assert keyboard.sent == MASK


def test_win_alone_is_masked_so_the_start_menu_does_not_open():
    keyboard = _ScriptedKeyboard(held=[WIN])
    keyboard.clear_modifiers(timeout=0.2)
    assert keyboard.sent == MASK


def test_no_key_is_sent_for_ctrl_alt_the_default_modifier():
    """Released together with Ctrl, Alt opens no menu: nothing must be injected."""
    keyboard = _ScriptedKeyboard(held=[CTRL, ALT])
    keyboard.clear_modifiers(timeout=0.2)
    assert keyboard.sent == []


@pytest.mark.parametrize("window_class", sorted(input_module.CONSOLE_WINDOW_CLASSES))
def test_no_key_is_sent_to_a_console(window_class):
    """Regression: any key press in a terminal clears the selection to be copied."""
    keyboard = _ScriptedKeyboard(held=[ALT], window_class=window_class)
    keyboard.clear_modifiers(timeout=0.2)
    assert keyboard.sent == []


def test_nothing_is_done_when_no_modifier_is_held():
    keyboard = _ScriptedKeyboard(held=[])
    keyboard.clear_modifiers(timeout=0.2)
    assert keyboard.sent == []


def test_modifiers_still_held_after_the_timeout_are_released():
    keyboard = _ScriptedKeyboard(held=[CTRL, ALT], release_after=10**6)
    keyboard.clear_modifiers(timeout=0.05)
    assert keyboard.sent == [(CTRL, True), (ALT, True)]


def test_consoles_are_recognised_by_window_class():
    assert "ConsoleWindowClass" in input_module.CONSOLE_WINDOW_CLASSES
    assert "CASCADIA_HOSTING_WINDOW_CLASS" in input_module.CONSOLE_WINDOW_CLASSES
    assert "Notepad" not in input_module.CONSOLE_WINDOW_CLASSES


@pytest.mark.parametrize(
    "fmt,expected",
    [
        (1, True),  # CF_TEXT
        (8, True),  # CF_DIB
        (13, True),  # CF_UNICODETEXT
        (15, True),  # CF_HDROP
        (49161, True),  # registered format (HTML Format, ...)
        (2, False),  # CF_BITMAP: a GDI handle
        (3, False),  # CF_METAFILEPICT
        (14, False),  # CF_ENHMETAFILE
        (0x0200, False),  # CF_PRIVATEFIRST
        (0x03FF, False),  # CF_GDIOBJLAST
    ],
)
def test_only_memory_formats_are_saved(fmt, expected):
    assert clipboard_module.is_memory_format(fmt) is expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("ciao\x00".encode("utf-16-le"), "ciao"),
        ("città 日本\x00garbage".encode("utf-16-le"), "città 日本"),
        ("no terminator".encode("utf-16-le"), "no terminator"),
        ("odd".encode("utf-16-le") + b"\x41", "odd"),
        (b"", ""),
    ],
)
def test_decode_unicode_text(raw, expected):
    assert clipboard_module.decode_unicode_text(raw) == expected


# --- defaults ------------------------------------------------------------------------


def test_keyboard_defaults_are_unchanged_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    keys = KeyboardConfig()
    assert (keys.modifier_key, keys.trigger_key) == ("alt", "esc")
    assert (keys.pause_key, keys.stop_key, keys.ocr_key) == ("w", "s", "r")


def test_keyboard_defaults_avoid_reserved_shortcuts_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    keys = KeyboardConfig()
    assert (keys.modifier_key, keys.trigger_key) == ("ctrl+alt", "a")
    assert (keys.pause_key, keys.stop_key, keys.ocr_key) == ("w", "s", "r")
    # A saved configuration is never rewritten
    assert KeyboardConfig(modifier_key="alt", trigger_key="esc").trigger_key == "esc"
