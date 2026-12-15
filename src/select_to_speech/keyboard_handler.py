"""Keyboard shortcut handler: pynput GlobalHotKeys on Linux, RegisterHotKey on Windows"""

import logging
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
            extra_hotkeys: Additional pre-formatted hotkey->callback mappings
        """
        self.listener: Any = None
        # hotkey -> name of the action it triggers ("play", "pause", "stop", "ocr", "pointer")
        self._actions: dict[str, str] = {}

        play_hotkey = self.format_hotkey(modifier, trigger_key)
        self.hotkeys = {
            play_hotkey: on_play,
        }
        self._actions[play_hotkey] = "play"

        if on_pause:
            pause_hotkey = self.format_hotkey(modifier, pause_key)
            self.hotkeys[pause_hotkey] = on_pause
            self._actions[pause_hotkey] = "pause"

        if on_stop:
            stop_hotkey = self.format_hotkey(modifier, stop_key)
            self.hotkeys[stop_hotkey] = on_stop
            self._actions[stop_hotkey] = "stop"

        if on_ocr:
            ocr_hotkey = self.format_hotkey(modifier, ocr_key)
            self.hotkeys[ocr_hotkey] = on_ocr
            self._actions[ocr_hotkey] = "ocr"

        if on_pointer:
            pointer_hotkey = self.format_hotkey(modifier, pointer_key)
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

        Only Windows reports them: there a shortcut held by the system or by another
        program cannot be taken.
        """
        errors = getattr(self.listener, "errors", None)
        if not isinstance(errors, dict):
            return {}
        return {
            self._actions.get(hotkey, hotkey): reason
            for hotkey, reason in errors.items()
        }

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
                if m == "super":
                    m = "cmd"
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
