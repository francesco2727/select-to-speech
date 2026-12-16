"""Screen region capture with the app's own selection overlay, on every platform"""

import logging
import sys
from pathlib import Path


logger = logging.getLogger(__name__)

# Spoken when the desktop offers no way to photograph the screen or to show the
# selection over it (GNOME, X11).
CAPTURE_UNAVAILABLE_MESSAGES: dict[str, str] = {
    "en": "Screen reading is not available on this desktop.",
    "it": "La lettura dello schermo non è disponibile su questo desktop.",
    "es": "La lectura de la pantalla no está disponible en este escritorio.",
    "fr": "La lecture de l'écran n'est pas disponible sur ce bureau.",
    "pt": "A leitura do ecrã não está disponível nesta área de trabalho.",
}


def capture_unavailable_message(language: str) -> str:
    return CAPTURE_UNAVAILABLE_MESSAGES.get(language, CAPTURE_UNAVAILABLE_MESSAGES["en"])


class ScreenCapture:
    """Captures a region of the screen chosen by the user.

    No other program is involved: ``linux_capture.py`` on Linux (KDE Plasma and
    wlroots compositors), ``windows/capture.py`` on Windows.
    """

    @staticmethod
    def is_available() -> bool:
        """True if a region can be captured on this desktop."""
        if sys.platform == "win32":
            return True
        from .linux_capture import is_available

        return is_available()

    @classmethod
    def capture_region(cls, output_path: Path | str) -> bool:
        """
        Interactive rectangular screen selection saved to output_path.

        Args:
            output_path: Destination path for the PNG screenshot

        Returns:
            True if capture succeeded and file was written, False otherwise
        """
        out_file = Path(output_path)
        if out_file.exists():
            try:
                out_file.unlink()
            except OSError:
                pass

        out_file.parent.mkdir(parents=True, exist_ok=True)

        if sys.platform == "win32":
            from .windows.capture import WindowsScreenCapture

            capture = WindowsScreenCapture()
        else:
            from .linux_capture import LinuxScreenCapture

            capture = LinuxScreenCapture()

        return (
            capture.capture_region(out_file)
            and out_file.exists()
            and out_file.stat().st_size > 0
        )
