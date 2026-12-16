"""Screen region capture on Linux, with the app's own selection overlay.

Every monitor is photographed first; the overlay then shows the photographs
dimmed and the user drags a rectangle over one. The rectangle is cut out of the
photograph already in memory, so what is read is what was on screen when the
shortcut was pressed (open menus and tooltips included), and no other program
is involved.

The photographs come from KWin on KDE Plasma and from ``wlr-screencopy`` on
wlroots compositors (Sway, Hyprland); the overlay is the same on both. Other
desktops offer neither: there the capture is not available.
"""

import logging
from pathlib import Path
from typing import Any, Callable, Optional

from .kwin_script import KWinScripts, is_kde_wayland

logger = logging.getLogger(__name__)

KWIN = "kwin"
SCREENCOPY = "screencopy"


def backend(session: Any, kwin_available: Optional[Callable[[], bool]] = None) -> Optional[str]:
    """Who photographs the screen for this session, None if nobody can or the
    overlay cannot be shown."""
    if not session.overlay_supported():
        return None
    if kwin_available is None:
        kwin_available = lambda: is_kde_wayland() and KWinScripts().available()  # noqa: E731
    if kwin_available():
        return KWIN
    from .wayland.screencopy import MANAGER

    if session.globals.has(MANAGER):
        return SCREENCOPY
    return None


def photograph(session: Any, which: str) -> dict[str, Any]:
    """A photograph of every monitor, by the monitor's name."""
    if which == KWIN:
        from .kwin_screenshot import KWinScreenshots

        return KWinScreenshots().screens([output.name for output in session.outputs])
    from .wayland.screencopy import photograph_outputs

    return photograph_outputs(session)


def _open_session() -> Any:
    from .wayland.overlay import Session

    return Session()


def _select(session: Any, photographs: dict[str, Any], timeout_s: float) -> Any:
    from .wayland.overlay import RegionOverlay

    return RegionOverlay(session).select(photographs, timeout_s)


def is_available() -> bool:
    """True if a region of the screen can be captured on this desktop."""
    try:
        session = _open_session()
    except Exception as e:
        logger.debug(f"No Wayland session for the screen capture: {e}")
        return False
    try:
        return backend(session) is not None
    finally:
        session.close()


class LinuxScreenCapture:
    """Lets the user drag a rectangle on the screen and saves it as an image.

    The session, the photographer and the overlay are constructor arguments, so
    that the tests run with fakes.
    """

    # The user may take a while to choose the region
    TIMEOUT_S = 60.0

    def __init__(
        self,
        open_session: Callable[[], Any] = _open_session,
        choose_backend: Callable[[Any], Optional[str]] = backend,
        take_photographs: Callable[[Any, str], dict[str, Any]] = photograph,
        select: Callable[[Any, dict[str, Any], float], Any] = _select,
    ):
        self._open_session = open_session
        self._choose_backend = choose_backend
        self._photograph = take_photographs
        self._select = select

    def capture_region(self, output_path: Path | str) -> bool:
        """Interactive rectangular selection saved to ``output_path`` as PNG."""
        out_file = Path(output_path)
        session = None
        try:
            session = self._open_session()
            which = self._choose_backend(session)
            if which is None:
                logger.error("Screen capture is not available on this desktop")
                return False
            photographs = self._photograph(session, which)
            if not photographs:
                logger.error(f"The screen could not be photographed ({which})")
                return False
            logger.info(f"Starting rectangular screen selection ({which})")
            chosen = self._select(session, photographs, self.TIMEOUT_S)
        except Exception as e:
            logger.error(f"Cannot show the screen selection: {e}")
            return False
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass

        if chosen is None:
            logger.info("Screen capture cancelled")
            return False

        name, rect = chosen
        try:
            photographs[name].crop(rect).save(out_file, "PNG")
        except Exception as e:
            logger.error(f"Could not save the screen capture: {e}")
            return False

        logger.info(f"Screen capture saved to {out_file}")
        return True
