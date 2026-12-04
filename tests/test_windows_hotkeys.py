"""Windows hotkey backend, driven through a fake Win32 layer (runs on any platform)."""

import queue
import sys
import threading
from unittest.mock import MagicMock

import pytest

from select_to_speech.keyboard_handler import KeyboardHandler
from select_to_speech.windows import hotkeys
from select_to_speech.windows.hotkeys import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    WindowsHotkeyListener,
    parse_hotkey,
)


class FakeWin32:
    """Stands in for user32: records registrations and feeds hotkey ids to the loop."""

    def __init__(self, taken: dict[tuple[int, int], int] | None = None):
        self.taken = taken or {}
        self.registered: dict[int, tuple[int, int]] = {}
        self.unregistered: list[int] = []
        self.events: queue.Queue = queue.Queue()
        self.register_thread: int | None = None
        self.unregister_threads: set[int] = set()

    def thread_id(self) -> int:
        return threading.get_ident()

    def ensure_queue(self) -> None:
        pass

    def vk_for_char(self, char: str):
        return {",": 0xBC}.get(char)

    def register(self, hotkey_id: int, modifiers: int, vk: int) -> int:
        self.register_thread = threading.get_ident()
        error = self.taken.get((modifiers & ~MOD_NOREPEAT, vk), 0)
        if error == 0:
            self.registered[hotkey_id] = (modifiers, vk)
        return error

    def unregister(self, hotkey_id: int) -> None:
        self.unregister_threads.add(threading.get_ident())
        self.unregistered.append(hotkey_id)

    def wait_hotkey(self):
        return self.events.get(timeout=5)

    def post_quit(self, thread_id: int) -> None:
        self.events.put(None)

    def press(self, modifiers: int, vk: int) -> None:
        for hotkey_id, combo in self.registered.items():
            if combo == (modifiers | MOD_NOREPEAT, vk):
                self.events.put(hotkey_id)
                return
        raise AssertionError("hotkey not registered")


@pytest.mark.parametrize(
    "hotkey,expected",
    [
        ("<ctrl>+<alt>+a", (MOD_CONTROL | MOD_ALT, ord("A"))),
        ("<alt>+<esc>", (MOD_ALT, 0x1B)),
        ("<shift>+<f1>", (MOD_SHIFT, 0x70)),
        ("<cmd>+<f24>", (MOD_WIN, 0x87)),
        ("<ctrl>+5", (MOD_CONTROL, ord("5"))),
        ("<alt>+<space>", (MOD_ALT, 0x20)),
        ("<CTRL>+<Alt>+R", (MOD_CONTROL | MOD_ALT, ord("R"))),
        ("<space>", (0, 0x20)),
    ],
)
def test_parse_hotkey(hotkey, expected):
    assert parse_hotkey(hotkey) == expected


def test_parse_hotkey_matches_the_handler_format():
    """Whatever KeyboardHandler builds from the config must be registrable."""
    for modifier in ("alt", "ctrl", "shift", "super", "ctrl+alt", "alt+shift"):
        for key in ("a", "esc", "f5", "space", "9"):
            modifiers, vk = parse_hotkey(KeyboardHandler.format_hotkey(modifier, key))
            assert modifiers and vk


def test_parse_hotkey_resolves_punctuation_through_the_layout():
    lookup = {",": 0xBC, "+": 0xBB}.get
    assert parse_hotkey("<ctrl>+,", lookup) == (MOD_CONTROL, 0xBC)
    assert parse_hotkey("<ctrl>++", lookup) == (MOD_CONTROL, 0xBB)
    assert parse_hotkey("+", lookup) == (0, 0xBB)


@pytest.mark.parametrize(
    "hotkey", ["", "<ctrl>", "<ctrl>+<alt>", "<ctrl>+a+b", "<ctrl>+<nokey>", "<alt>+,"]
)
def test_parse_hotkey_rejects_what_cannot_be_registered(hotkey):
    with pytest.raises(ValueError):
        parse_hotkey(hotkey)


def test_listener_registers_with_norepeat_and_runs_callbacks():
    api = FakeWin32()
    play, stop = MagicMock(), MagicMock()
    listener = WindowsHotkeyListener(
        {"<ctrl>+<alt>+a": play, "<ctrl>+<alt>+s": stop}, api=api
    )
    listener.start()
    try:
        assert listener.errors == {}
        assert sorted(api.registered.values()) == [
            (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("A")),
            (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("S")),
        ]
        api.press(MOD_CONTROL | MOD_ALT, ord("S"))
        api.press(MOD_CONTROL | MOD_ALT, ord("A"))
        api.press(MOD_CONTROL | MOD_ALT, ord("A"))
    finally:
        listener.stop()
        listener.join(timeout=5)

    assert stop.call_count == 1
    assert play.call_count == 2
    assert sorted(api.unregistered) == sorted(api.registered)
    # Hotkeys belong to a thread: both ends must run on the listener's own thread
    assert api.unregister_threads == {api.register_thread}
    assert api.register_thread != threading.get_ident()


def test_listener_reports_hotkeys_it_could_not_register():
    api = FakeWin32(
        taken={
            (MOD_ALT, 0x1B): hotkeys.ERROR_HOTKEY_ALREADY_REGISTERED,
            (MOD_ALT, ord("W")): 5,
        }
    )
    ok = MagicMock()
    listener = WindowsHotkeyListener(
        {
            "<alt>+<esc>": MagicMock(),
            "<alt>+w": MagicMock(),
            "<alt>+é": MagicMock(),
            "<alt>+s": ok,
        },
        api=api,
    )
    listener.start()
    try:
        # Known as soon as start() returns, so the API can report them at once
        assert listener.errors == {
            "<alt>+<esc>": "in_use",
            "<alt>+w": "error",
            "<alt>+é": "unsupported",
        }
        api.press(MOD_ALT, ord("S"))
    finally:
        listener.stop()
        listener.join(timeout=5)
    ok.assert_called_once()


def test_a_failing_callback_does_not_stop_the_listener():
    api = FakeWin32()
    bad = MagicMock(side_effect=RuntimeError("boom"))
    good = MagicMock()
    listener = WindowsHotkeyListener({"<alt>+a": bad, "<alt>+b": good}, api=api)
    listener.start()
    try:
        api.press(MOD_ALT, ord("A"))
        api.press(MOD_ALT, ord("B"))
    finally:
        listener.stop()
        listener.join(timeout=5)
    good.assert_called_once()


def test_listener_without_any_usable_hotkey_ends_at_once():
    api = FakeWin32(taken={(MOD_ALT, ord("A")): 1409})
    listener = WindowsHotkeyListener({"<alt>+a": MagicMock()}, api=api)
    listener.start()
    listener.join(timeout=5)
    assert not listener._thread.is_alive()
    listener.stop()  # must not raise on a finished thread


def test_keyboard_handler_uses_registered_hotkeys_on_windows(monkeypatch):
    api = FakeWin32(taken={(MOD_CONTROL | MOD_ALT, ord("R")): 1409})
    created: list[WindowsHotkeyListener] = []

    def make(hotkey_map):
        created.append(WindowsHotkeyListener(hotkey_map, api=api))
        return created[-1]

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(hotkeys, "WindowsHotkeyListener", make)
    play = MagicMock()
    handler = KeyboardHandler(
        on_play=play,
        on_pause=MagicMock(),
        on_stop=MagicMock(),
        on_ocr=MagicMock(),
        modifier="ctrl+alt",
        trigger_key="a",
    )
    assert handler.hotkey_errors == {}

    handler.start()
    try:
        assert handler.hotkey_errors == {"ocr": "in_use"}
        api.press(MOD_CONTROL | MOD_ALT, ord("A"))
    finally:
        handler.stop()
        created[0].join(timeout=5)

    play.assert_called_once()
    assert handler.listener is None
    assert handler.hotkey_errors == {}
    assert len(api.unregistered) == 3
