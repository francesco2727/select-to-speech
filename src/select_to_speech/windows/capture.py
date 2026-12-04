"""Screen region capture on Windows, through the system's snipping overlay.

``ms-screenclip:`` opens the overlay of the Snipping Tool; the region the user drags
ends up on the clipboard as an image. The clipboard is saved before and put back
after, like when the selection is read. Pressing Esc closes the overlay and leaves
the clipboard alone, which is how a cancelled capture is told apart.
"""

import logging
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

SNIP_URI = "ms-screenclip:"


class _Win32:
    """The system calls the capture needs (replaced by a fake in tests)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.GetForegroundWindow.restype = wintypes.HWND

    def foreground_window(self) -> Optional[int]:
        return self._user32.GetForegroundWindow()

    def launch(self) -> None:
        import os

        os.startfile(SNIP_URI)  # type: ignore[attr-defined]

    def grab_image(self) -> Any:
        """The image on the clipboard (a Pillow image), or None."""
        from PIL import Image, ImageGrab

        grabbed = ImageGrab.grabclipboard()
        return grabbed if isinstance(grabbed, Image.Image) else None


class WindowsScreenCapture:
    """Lets the user drag a rectangle on the screen and saves it as an image."""

    # The user may take a while to choose the region
    TIMEOUT_S = 60.0
    # How long the overlay has to show up after it is requested
    OVERLAY_TIMEOUT_S = 5.0
    # The image reaches the clipboard a moment after the overlay closes; no change
    # for this long after it closed means the user pressed Esc
    CANCEL_GRACE_S = 1.5
    # The clipboard is filled format by format: read it once it stops changing
    SETTLE_S = 0.1
    POLL_S = 0.03

    def __init__(self, clipboard: Any = None, api: Any = None):
        self._clipboard = clipboard
        self._api = api

    def _backends(self) -> tuple[Any, Any]:
        if self._clipboard is None:
            from .clipboard import Clipboard

            self._clipboard = Clipboard()
        if self._api is None:
            self._api = _Win32()
        return self._clipboard, self._api

    def _wait_for_snip(self, clipboard: Any, api: Any, sequence: int) -> bool:
        """Wait for the clipboard to receive the snip; False if cancelled or timed out."""
        start = time.monotonic()
        before = api.foreground_window()
        overlay = None
        closed_at: Optional[float] = None

        while clipboard.sequence_number() == sequence:
            now = time.monotonic()
            if now - start >= self.TIMEOUT_S:
                logger.warning("Screen capture timed out")
                return False

            foreground = api.foreground_window()
            if overlay is None:
                if foreground != before:
                    overlay = foreground
                elif now - start >= self.OVERLAY_TIMEOUT_S:
                    logger.error("The Windows snipping overlay did not open")
                    return False
            elif foreground != overlay:
                if closed_at is None:
                    closed_at = now
                elif now - closed_at >= self.CANCEL_GRACE_S:
                    logger.info("Screen capture cancelled")
                    return False
            else:
                closed_at = None
            time.sleep(self.POLL_S)

        current = clipboard.sequence_number()
        stable_since = time.monotonic()
        while time.monotonic() - stable_since < self.SETTLE_S:
            time.sleep(self.POLL_S)
            latest = clipboard.sequence_number()
            if latest != current:
                current, stable_since = latest, time.monotonic()
        return True

    def capture_region(self, output_path: Path | str) -> bool:
        """Interactive rectangular selection saved to ``output_path`` as PNG."""
        out_file = Path(output_path)
        try:
            clipboard, api = self._backends()
            # Without a saved copy the user's clipboard could not be put back
            saved = clipboard.snapshot()
        except OSError as e:
            logger.warning(f"Cannot start the screen capture: {e}")
            return False

        sequence = clipboard.sequence_number()
        try:
            api.launch()
        except OSError as e:
            logger.error(f"Cannot open the Windows snipping overlay: {e}")
            return False

        logger.info("Starting rectangular screen selection with the Windows overlay")
        if not self._wait_for_snip(clipboard, api, sequence):
            # The clipboard was not touched: nothing to put back
            return False

        try:
            image = api.grab_image()
            if image is None:
                logger.warning("The screen capture left no image on the clipboard")
                return False
            image.save(out_file, "PNG")
        except Exception as e:
            logger.error(f"Could not save the screen capture: {e}")
            return False
        finally:
            try:
                clipboard.restore(saved)
            except OSError as e:
                logger.warning(f"Could not restore the clipboard: {e}")

        logger.info(f"Screen capture saved to {out_file}")
        return True
