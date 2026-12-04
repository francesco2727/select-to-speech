"""Reads the selected text on Windows by copying it from the foreground application.

Windows has no primary selection: the only general way to get what is selected in
another program is to make it copy. The clipboard is saved first and put back after.
"""

import logging
import threading
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)


class WindowsSelectionListener:
    """Same surface as the Linux listener: ``get_primary_selection``, ``start``, ``stop``."""

    # How long the application has to put the selection on the clipboard
    COPY_TIMEOUT_S = 0.5
    # A copy is complete once the clipboard has stopped changing for this long
    # (applications empty the clipboard, then add their formats one by one)
    SETTLE_S = 0.03
    POLL_S = 0.01

    def __init__(self, clipboard: Any = None, keyboard: Any = None):
        # Text of the last selection read aloud, maintained by the caller
        self.last_selection = ""
        self.is_running = False
        self._lock = threading.Lock()
        self._clipboard = clipboard
        self._keyboard = keyboard

    def start(self) -> None:
        self._backends()
        self.is_running = True
        logger.info("Selection listener started")

    def stop(self) -> None:
        self.is_running = False
        logger.info("Selection listener stopped")

    def _backends(self) -> tuple[Any, Any]:
        if self._clipboard is None:
            from .clipboard import Clipboard

            self._clipboard = Clipboard()
        if self._keyboard is None:
            from .input import Keyboard

            self._keyboard = Keyboard()
        return self._clipboard, self._keyboard

    def _wait_for_copy(self, clipboard: Any, sequence: int) -> bool:
        """Wait until the clipboard changes and then settles; False if it never changes."""
        deadline = time.monotonic() + self.COPY_TIMEOUT_S
        while clipboard.sequence_number() == sequence:
            if time.monotonic() >= deadline:
                return False
            time.sleep(self.POLL_S)

        current = clipboard.sequence_number()
        stable_since = time.monotonic()
        while time.monotonic() - stable_since < self.SETTLE_S:
            time.sleep(self.POLL_S)
            latest = clipboard.sequence_number()
            if latest != current:
                current, stable_since = latest, time.monotonic()
            if time.monotonic() >= deadline + self.COPY_TIMEOUT_S:
                break
        return True

    def get_primary_selection(self) -> Optional[str]:
        """Return the text selected in the foreground application, or None."""
        with self._lock:
            try:
                clipboard, keyboard = self._backends()
                # Without a saved copy the user's clipboard could not be put back
                saved = clipboard.snapshot()
            except OSError as e:
                logger.warning(f"Cannot read the selection: {e}")
                return None

            sequence = clipboard.sequence_number()
            keyboard.clear_modifiers()
            if not keyboard.send_copy():
                logger.debug("The copy shortcut could not be sent to the active window")
                return None

            if not self._wait_for_copy(clipboard, sequence):
                # Nothing selected, or the application does not copy: the clipboard
                # was not touched, so there is nothing to put back
                logger.debug("The active application did not copy anything")
                return None

            text: Optional[str] = None
            try:
                text = clipboard.read_text()
            except OSError as e:
                logger.debug(f"Could not read the copied text: {e}")
            finally:
                try:
                    clipboard.restore(saved)
                except OSError as e:
                    logger.warning(f"Could not restore the clipboard: {e}")

            return text if text and text.strip() else None
