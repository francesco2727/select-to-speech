"""Keyboard shortcut handler: pynput GlobalHotKeys on Linux, RegisterHotKey on Windows"""

import logging
import os
import sys
from typing import Any, Callable, Optional

try:
    from pynput import keyboard
except Exception:  # Headless environments without X11/Wayland (e.g. CI runners)
    keyboard = None


logger = logging.getLogger(__name__)


class KeyboardHandler:
    """Handles keyboard shortcuts using GlobalHotKeys"""

    def __init__(
        self,
        on_play: Callable[[], None],
        on_pause: Callable[[], None] = None,
        on_stop: Callable[[], None] = None,
        on_ocr: Callable[[], None] = None,
        on_pointer: Callable[[], None] = None,
        modifier: str = "alt",
        trigger_key: str = "esc",
        pause_key: str = "w",
        stop_key: str = "s",
        ocr_key: str = "r",
        pointer_key: str = "e",
        modifiers: Optional[dict[str, str]] = None,
        extra_hotkeys: Optional[dict[str, Callable[[], None]]] = None,
    ):
        """
        Initialize keyboard handler.

        Args:
            on_play: Callback function when play shortcut is triggered
            on_pause: Callback function when pause shortcut is triggered
            on_stop: Callback function when stop shortcut is triggered
            on_ocr: Callback function when OCR screen capture shortcut is triggered
            on_pointer: Callback function when the read-under-the-pointer shortcut is triggered
            modifier: Modifier key ('alt', 'ctrl', 'shift')
            trigger_key: Trigger key name for play (e.g., 'esc', 'f1')
            pause_key: Trigger key name for pause/resume
            stop_key: Trigger key name for explicit stop
            ocr_key: Trigger key name for OCR screen capture
            pointer_key: Trigger key name for reading the text under the pointer
            modifiers: Action ("play", "pause", ...) -> its own modifier(s),
                overriding ``modifier`` for that action
            extra_hotkeys: Additional pre-formatted hotkey->callback mappings
        """
        self.listener: Any = None
        # Shortcuts the X11 listener cannot really hold (GNOME on Wayland without
        # the shortcut portal): hotkey -> reason
        self._fallback_errors: dict[str, str] = {}
        # hotkey -> name of the action it triggers ("play", "pause", "stop", "ocr", "pointer")
        self._actions: dict[str, str] = {}

        own = modifiers or {}

        def mod(action: str) -> str:
            return own.get(action, modifier)

        play_hotkey = self.format_hotkey(mod("play"), trigger_key)
        self.hotkeys = {
            play_hotkey: on_play,
        }
        self._actions[play_hotkey] = "play"

        if on_pause:
            pause_hotkey = self.format_hotkey(mod("pause"), pause_key)
            self.hotkeys[pause_hotkey] = on_pause
            self._actions[pause_hotkey] = "pause"

        if on_stop:
            stop_hotkey = self.format_hotkey(mod("stop"), stop_key)
            self.hotkeys[stop_hotkey] = on_stop
            self._actions[stop_hotkey] = "stop"

        if on_ocr:
            ocr_hotkey = self.format_hotkey(mod("ocr"), ocr_key)
            self.hotkeys[ocr_hotkey] = on_ocr
            self._actions[ocr_hotkey] = "ocr"

        if on_pointer:
            pointer_hotkey = self.format_hotkey(mod("pointer"), pointer_key)
            self.hotkeys[pointer_hotkey] = on_pointer
            self._actions[pointer_hotkey] = "pointer"

        if extra_hotkeys:
            self.hotkeys.update(extra_hotkeys)

    # Actions whose shortcut only makes sense while speech is being read
    PLAYBACK_ACTIONS = ("pause", "stop")

    def _playback_hotkeys(self) -> list[str]:
        return [
            hotkey
            for hotkey, action in self._actions.items()
            if action in self.PLAYBACK_ACTIONS
        ]

    def set_playback_active(self, active: bool) -> None:
        """Tell the handler whether speech is being read.

        On Windows a registered shortcut is taken away from every application, so
        pause and stop are held only during a reading: the rest of the time Alt+S,
        Alt+W and the like keep working in the application in front. Elsewhere the
        shortcuts are only listened to, and nothing changes.
        """
        set_active = getattr(self.listener, "set_active", None)
        if callable(set_active):
            set_active(self._playback_hotkeys(), active)

    @property
    def hotkey_errors(self) -> dict[str, str]:
        """Shortcuts that could not be registered: action -> ``in_use``/``unsupported``/``error``.

        On Windows a shortcut held by the system or by another program cannot be
        taken. On GNOME and KDE under Wayland the shortcuts go through the
        GlobalShortcuts portal: the user may refuse them, and older versions
        (GNOME before 48, Plasma before 5.27) have no portal.
        """
        errors = getattr(self.listener, "errors", None)
        if not isinstance(errors, dict):
            errors = {}
        return {
            self._actions.get(hotkey, hotkey): reason
            for hotkey, reason in {**self._fallback_errors, **errors}.items()
        }

    @property
    def desktop_shortcuts(self) -> Optional[dict[str, Any]]:
        """The shortcuts the desktop holds through the portal, or None if it holds none.

        ``{"configurable": bool, "keys": {"play": ["Alt", "T"], ...}}``: on GNOME
        and KDE Wayland the keys are changed in the desktop's settings, not here.
        """
        desktop_keys = getattr(self.listener, "desktop_keys", None)
        if not callable(desktop_keys):
            return None
        return {
            "configurable": bool(getattr(self.listener, "configurable", False)),
            "keys": desktop_keys(),
        }

    def configure_desktop_shortcuts(self) -> None:
        """Open the desktop's settings of the app's shortcuts (portal only)."""
        configure = getattr(self.listener, "configure", None)
        if not callable(configure):
            from .portal_shortcuts import PortalUnavailable

            raise PortalUnavailable("the shortcuts are not held by the desktop")
        configure()

    @staticmethod
    def format_hotkey(modifier: str, key: str) -> str:
        """Converts config strings into pynput GlobalHotKey format.

        *modifier* may contain one or two modifiers joined by ``"+"``,
        e.g. ``"alt"`` or ``"alt+ctrl"``.
        """
        parts: list[str] = []
        if modifier:
            for m in modifier.split("+"):
                m = m.strip().lower()
                m = {"super": "cmd", "meta": "cmd", "control": "ctrl"}.get(m, m)
                if m:
                    parts.append(f"<{m}>")

        key = key.lower()
        key_str = f"<{key}>" if len(key) > 1 else key
        parts.append(key_str)

        return "+".join(parts)

    def start(self) -> None:
        """Start listening for keyboard shortcuts"""
        if self.listener is not None:
            logger.warning("Keyboard listener already running")
            return

        if sys.platform == "win32":
            from .windows.hotkeys import WindowsHotkeyListener

            self.listener = WindowsHotkeyListener(
                self.hotkeys, inactive=self._playback_hotkeys()
            )
            self.listener.start()
            logger.info(
                f"Keyboard listener started with hotkeys: {list(self.hotkeys.keys())}"
            )
            return

        self._fallback_errors = {}
        portal_actions = _portal_actions()
        if portal_actions and self._start_portal(portal_actions):
            return

        if keyboard is None:
            logger.error(
                "Cannot start keyboard listener: pynput keyboard backend is not available (no display server found)"
            )
            return

        self.listener = keyboard.GlobalHotKeys(self.hotkeys)
        self.listener.start()
        logger.info(
            f"Keyboard listener started with hotkeys: {list(self.hotkeys.keys())}"
        )

    def take_over(self, old: "KeyboardHandler") -> bool:
        """Keep the portal session of the handler this one replaces; False if it has none.

        The desktop keeps the keys it holds whatever the settings say, and closing
        the session while its permission dialog is open makes KDE store every
        shortcut without a key: only the keys and callbacks change.
        """
        listener = old.listener
        retarget = getattr(listener, "retarget", None)
        portal_actions = _portal_actions()
        if retarget is None or not portal_actions:
            return False
        actions = {
            hotkey: action
            for hotkey, action in self._actions.items()
            if action in portal_actions
        }
        if frozenset(actions.values()) != listener.action_names:
            return False
        retarget({hotkey: self.hotkeys[hotkey] for hotkey in actions}, actions)
        self.listener, old.listener = listener, None
        self._fallback_errors = {}
        logger.info("Keyboard shortcuts kept through the portal session")
        return True

    def _start_portal(self, portal_actions: tuple[str, ...]) -> bool:
        """Hold the shortcuts through the GlobalShortcuts portal; False without it."""
        from .portal_shortcuts import (
            REASON_NEEDS_PORTAL,
            PortalShortcutListener,
            PortalUnavailable,
        )

        actions = {
            hotkey: action
            for hotkey, action in self._actions.items()
            if action in portal_actions
        }
        listener = PortalShortcutListener(
            {hotkey: self.hotkeys[hotkey] for hotkey in actions}, actions
        )
        try:
            listener.start()
        except PortalUnavailable as exc:
            if exc.reason == REASON_NEEDS_PORTAL:
                logger.warning(
                    "The desktop has no GlobalShortcuts portal (GNOME 48 or Plasma "
                    f"5.27 needed): shortcuts work only in X11 applications ({exc})"
                )
            else:
                logger.error(f"The desktop refused the shortcuts: {exc}")
            from .config import is_gnome_desktop

            # On KDE the X11 listener hears every application, so falling back to
            # it loses nothing worth a warning; on GNOME it hears only X11 ones.
            if is_gnome_desktop():
                self._fallback_errors = {hotkey: exc.reason for hotkey in actions}
            return False
        self.listener = listener
        logger.info(
            f"Keyboard shortcuts requested through the portal: {list(actions.values())}"
        )
        return True

    def stop(self) -> None:
        """Stop listening for keyboard shortcuts"""
        if self.listener is None:
            logger.warning("Keyboard listener not running")
            return

        try:
            self.listener.stop()
            # On Linux X11/XWayland, pynput's _stop_platform calls record_disable_context
            # but doesn't flush the display_stop connection, leaving the listener thread blocked.
            if (
                hasattr(self.listener, "_display_stop")
                and self.listener._display_stop
                and hasattr(self.listener, "_context")
            ):
                try:
                    self.listener._display_stop.record_disable_context(
                        self.listener._context
                    )
                    self.listener._display_stop.flush()
                except Exception:
                    pass
            self.listener.join(timeout=0.5)
        except Exception as e:
            logger.debug(f"Error stopping keyboard listener: {e}")
        finally:
            self.listener = None
            logger.info("Keyboard listener stopped")


def _portal_actions() -> tuple[str, ...]:
    """Actions to hold through the GlobalShortcuts portal; () to keep pynput.

    Wayland sessions of GNOME and KDE Plasma: there pynput hears only XWayland
    applications, and never keeps the keys from the application in front. On
    GNOME, screen reading and reading under the pointer cannot work (no way to
    photograph the screen), so their keys are left to the applications.
    """
    from .config import is_gnome_desktop

    if sys.platform == "win32" or os.environ.get("XDG_SESSION_TYPE") != "wayland":
        return ()
    if is_gnome_desktop():
        return ("play", "pause", "stop")
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").lower().split(":")
    if "kde" in desktops:
        return ("play", "pause", "stop", "ocr", "pointer")
    return ()
