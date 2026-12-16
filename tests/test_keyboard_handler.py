import sys
from unittest.mock import MagicMock, patch

import pytest

from select_to_speech import keyboard_handler as keyboard_handler_module
from select_to_speech.keyboard_handler import KeyboardHandler


def test_keyboard_handler_initialization():
    on_play = MagicMock()
    on_pause = MagicMock()
    on_stop = MagicMock()

    handler = KeyboardHandler(
        on_play=on_play,
        on_pause=on_pause,
        on_stop=on_stop,
        modifier="alt",
        trigger_key="esc",
        pause_key="w",
        stop_key="s",
    )

    assert handler.hotkeys["<alt>+<esc>"] == on_play
    assert handler.hotkeys["<alt>+w"] == on_pause
    assert handler.hotkeys["<alt>+s"] == on_stop


def test_keyboard_handler_format_hotkey():
    assert KeyboardHandler.format_hotkey("alt", "esc") == "<alt>+<esc>"
    assert KeyboardHandler.format_hotkey("ctrl+alt", "a") == "<ctrl>+<alt>+a"
    assert KeyboardHandler.format_hotkey("shift", "f1") == "<shift>+<f1>"
    assert KeyboardHandler.format_hotkey("", "space") == "<space>"


@pytest.mark.skipif(
    keyboard_handler_module.keyboard is None or sys.platform == "win32",
    reason="pynput backend (Linux only)",
)
@patch("select_to_speech.keyboard_handler.keyboard.GlobalHotKeys", create=True)
def test_keyboard_handler_start_stop(mock_hotkeys_class):
    mock_listener = MagicMock()
    mock_hotkeys_class.return_value = mock_listener

    on_play = MagicMock()
    handler = KeyboardHandler(on_play=on_play, modifier="alt", trigger_key="esc")

    # Test start
    handler.start()
    mock_hotkeys_class.assert_called_once_with(handler.hotkeys)
    mock_listener.start.assert_called_once()
    assert handler.listener == mock_listener

    # Test stop
    handler.stop()
    mock_listener.stop.assert_called_once()
    assert handler.listener is None


def _gnome_wayland(monkeypatch):
    monkeypatch.setattr(keyboard_handler_module.sys, "platform", "linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")


def _handler():
    return KeyboardHandler(
        on_play=MagicMock(),
        on_pause=MagicMock(),
        on_stop=MagicMock(),
        on_ocr=MagicMock(),
        modifier="alt",
        trigger_key="q",
    )


def test_gnome_on_wayland_uses_the_portal_instead_of_pynput(monkeypatch):
    _gnome_wayland(monkeypatch)
    handler = _handler()
    with (
        patch("select_to_speech.portal_shortcuts.PortalShortcutListener") as portal,
        patch.object(keyboard_handler_module, "keyboard") as pynput_keyboard,
    ):
        portal.return_value.errors = {}
        handler.start()
    actions = portal.call_args.args[1]
    assert sorted(actions.values()) == ["pause", "play", "stop"]  # no OCR on GNOME
    pynput_keyboard.GlobalHotKeys.assert_not_called()
    assert handler.listener is portal.return_value


def test_gnome_without_portal_falls_back_to_pynput_and_says_why(monkeypatch):
    from select_to_speech.portal_shortcuts import PortalUnavailable

    _gnome_wayland(monkeypatch)
    handler = _handler()
    with (
        patch("select_to_speech.portal_shortcuts.PortalShortcutListener") as portal,
        patch.object(keyboard_handler_module, "keyboard") as pynput_keyboard,
    ):
        portal.return_value.start.side_effect = PortalUnavailable("GNOME 46", "needs_portal")
        handler.start()
    pynput_keyboard.GlobalHotKeys.assert_called_once()
    assert handler.hotkey_errors == {
        "play": "needs_portal",
        "pause": "needs_portal",
        "stop": "needs_portal",
    }


def test_kde_on_wayland_holds_every_shortcut_through_the_portal(monkeypatch):
    monkeypatch.setattr(keyboard_handler_module.sys, "platform", "linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    handler = _handler()
    with (
        patch("select_to_speech.portal_shortcuts.PortalShortcutListener") as portal,
        patch.object(keyboard_handler_module, "keyboard") as pynput_keyboard,
    ):
        portal.return_value.errors = {}
        handler.start()
    actions = portal.call_args.args[1]
    assert sorted(actions.values()) == ["ocr", "pause", "play", "stop"]
    pynput_keyboard.GlobalHotKeys.assert_not_called()


def test_kde_without_portal_falls_back_to_pynput_silently(monkeypatch):
    from select_to_speech.portal_shortcuts import PortalUnavailable

    monkeypatch.setattr(keyboard_handler_module.sys, "platform", "linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    handler = _handler()
    with (
        patch("select_to_speech.portal_shortcuts.PortalShortcutListener") as portal,
        patch.object(keyboard_handler_module, "keyboard") as pynput_keyboard,
    ):
        portal.return_value.start.side_effect = PortalUnavailable("Plasma 5.24")
        handler.start()
    pynput_keyboard.GlobalHotKeys.assert_called_once()
    # pynput hears every application on KDE: nothing to warn about
    assert handler.hotkey_errors == {}


@pytest.mark.parametrize(
    "desktop, session", [("KDE", "x11"), ("GNOME", "x11"), ("sway", "wayland")]
)
def test_other_sessions_keep_pynput(monkeypatch, desktop, session):
    monkeypatch.setattr(keyboard_handler_module.sys, "platform", "linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", session)
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", desktop)
    handler = _handler()
    with (
        patch("select_to_speech.portal_shortcuts.PortalShortcutListener") as portal,
        patch.object(keyboard_handler_module, "keyboard") as pynput_keyboard,
    ):
        handler.start()
    portal.assert_not_called()
    pynput_keyboard.GlobalHotKeys.assert_called_once()
    assert handler.hotkey_errors == {}


def test_a_new_handler_takes_over_the_portal_session(monkeypatch):
    """Reloading the settings must not close the session: KDE would store no keys."""
    from select_to_speech.portal_shortcuts import PortalShortcutListener

    monkeypatch.setattr(keyboard_handler_module.sys, "platform", "linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    old = _handler()
    listener = MagicMock(spec=PortalShortcutListener)
    listener.action_names = frozenset({"play", "pause", "stop", "ocr"})
    old.listener = listener
    new = KeyboardHandler(
        on_play=MagicMock(), on_pause=MagicMock(), on_stop=MagicMock(),
        on_ocr=MagicMock(), modifier="alt", trigger_key="t",
    )
    assert new.take_over(old)
    assert new.listener is listener and old.listener is None
    listener.stop.assert_not_called()
    hotkeys, actions = listener.retarget.call_args.args
    assert actions["<alt>+t"] == "play"


def test_pynput_listener_is_not_taken_over(monkeypatch):
    monkeypatch.setattr(keyboard_handler_module.sys, "platform", "linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    old = _handler()
    old.listener = MagicMock(spec=["stop", "join"])
    assert not _handler().take_over(old)


def test_each_action_can_have_its_own_modifier():
    handler = KeyboardHandler(
        on_play=MagicMock(), on_pause=MagicMock(), on_stop=MagicMock(),
        on_ocr=MagicMock(), on_pointer=MagicMock(),
        modifier="alt", trigger_key="t", ocr_key="r",
        modifiers={"ocr": "ctrl+alt", "pointer": "super"},
    )
    actions = {action: hotkey for hotkey, action in handler._actions.items()}
    assert actions["play"] == "<alt>+t"
    assert actions["ocr"] == "<ctrl>+<alt>+r"
    assert actions["pointer"] == "<cmd>+e"
    assert actions["stop"] == "<alt>+s"


def test_desktop_shortcuts_only_with_the_portal():
    handler = _handler()
    handler.listener = MagicMock(spec=["stop", "join"])
    assert handler.desktop_shortcuts is None
    from select_to_speech.portal_shortcuts import PortalShortcutListener

    listener = MagicMock(spec=PortalShortcutListener)
    listener.configurable = True
    listener.desktop_keys.return_value = {"play": ["Alt", "Q"]}
    handler.listener = listener
    assert handler.desktop_shortcuts == {"configurable": True, "keys": {"play": ["Alt", "Q"]}}
    handler.configure_desktop_shortcuts()
    listener.configure.assert_called_once()
