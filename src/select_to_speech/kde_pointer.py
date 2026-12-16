"""Pointer position and photograph of what is under it on KDE Plasma (Wayland).

Wayland gives no program the position of the pointer. KWin does know it: a short
script (``kwin_script.py``) reads ``workspace.cursorPos``, the screen and the
window under it.

KWin then photographs that window (``kwin_screenshot.py``): a window comes out
whole and at its own size even while the Zoom effect magnifies the screen. Where
there is no window under the pointer, its screen is photographed.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .kwin_script import (  # noqa: F401  (is_kde_wayland is part of this module's interface)
    KWinScripts,
    is_kde_wayland,
    parse_json_report,
    report_script,
)
from .pointer_reader import Pointer, Rect

logger = logging.getLogger(__name__)

PLUGIN_NAME = "select-to-speech-pointer"

POINTER_SCRIPT = """
    var p = workspace.cursorPos;
    var screens = workspace.screens;
    var s = null;
    for (var i = 0; i < screens.length; i++) {
        var g = screens[i].geometry;
        if (p.x >= g.x && p.x < g.x + g.width && p.y >= g.y && p.y < g.y + g.height) {
            s = screens[i];
            break;
        }
    }
    if (s === null) {
        s = workspace.activeScreen;
    }
    var r = s.geometry;
    report = {
        x: p.x, y: p.y,
        screen: {x: r.x, y: r.y, width: r.width, height: r.height,
                 scale: s.devicePixelRatio, name: s.name},
        window: null
    };
    try {
        var found = workspace.windowAt(p, 1);
        if (found && found.length > 0) {
            var f = found[0].frameGeometry;
            report.window = {id: String(found[0].internalId),
                             x: f.x, y: f.y, width: f.width, height: f.height};
        }
    } catch (e) {
    }
"""


def kwin_script(service: str, token: str) -> str:
    """JavaScript run by KWin: report the pointer, its screen and the window under it."""
    return report_script(service, token, POINTER_SCRIPT)


@dataclass(frozen=True)
class KWinWindow:
    """A window: KWin's id for it and its frame in logical coordinates."""

    id: str
    left: float
    top: float
    width: float
    height: float


@dataclass(frozen=True)
class KWinPointer:
    """The pointer, its screen and the window under it, in KWin's logical coordinates."""

    x: float
    y: float
    screen: Rect
    device_pixel_ratio: float
    screen_name: str
    window: Optional[KWinWindow] = None


def parse_report(body: tuple, token: str) -> Optional[KWinPointer]:
    """The pointer from the arguments of a Report call, or None if they are not ours."""
    report = parse_json_report(body, token)
    if report is None:
        return None
    try:
        x, y = float(report["x"]), float(report["y"])
        screen = report["screen"]
        sx, sy, sw, sh = (round(float(screen[k])) for k in ("x", "y", "width", "height"))
        dpr = float(screen.get("scale") or 1.0)
        name = str(screen.get("name", ""))
    except (TypeError, ValueError, KeyError, AttributeError):
        return None
    return KWinPointer(x, y, Rect(sx, sy, sw, sh), dpr, name, _parse_window(report.get("window")))


def _parse_window(window: Any) -> Optional[KWinWindow]:
    """The window of a report, None when there is none under the pointer."""
    try:
        window_id = str(window["id"])
        left, top, width, height = (float(window[k]) for k in ("x", "y", "width", "height"))
    except (TypeError, ValueError, KeyError):
        return None
    if not window_id or width <= 0 or height <= 0:
        return None
    return KWinWindow(window_id, left, top, width, height)




class KWinPointerLocator:
    """Asks KWin where the pointer is."""

    def __init__(self, bus_factory: Optional[Callable[[], Any]] = None, script_dir: Optional[Path] = None):
        self._scripts = KWinScripts(bus_factory, script_dir)

    def available(self) -> bool:
        return self._scripts.available()

    def locate(self) -> Optional[KWinPointer]:
        return self._scripts.run(PLUGIN_NAME, kwin_script, parse_report)


class KdeScreen:
    """Pointer and photograph of what is under it on KDE Plasma, for PointerReader.

    The photograph is taken when the pointer is located, so the two match. It is
    the window under the pointer, which KWin gives whole even when the Zoom effect
    shows only a part of it; without a window, the pointer's screen.
    Coordinates are the physical pixels of that photograph: KWin's logical
    position, relative to the window or the screen, is multiplied by the ratio
    between the photograph and the logical size, which is the scale factor.

    ``screenshots`` offers ``window(id)`` and ``screen(name)`` (KWinScreenshots).
    """

    def __init__(self, locator: Optional[KWinPointerLocator] = None, screenshots: Any = None):
        self._locator = locator or KWinPointerLocator()
        self._screenshots = screenshots
        self._image: Any = None

    def _photographer(self) -> Any:
        if self._screenshots is None:
            from .kwin_screenshot import KWinScreenshots

            self._screenshots = KWinScreenshots()
        return self._screenshots

    def _locate_in_window(self, info: KWinPointer) -> Optional[Pointer]:
        window = info.window
        if window is None:
            return None
        image = self._photographer().window(window.id)
        if image is None:
            return None
        width, height = image.size
        scale = width / window.width
        bounds = Rect(0, 0, width, height)
        x = round((info.x - window.left) * scale)
        y = round((info.y - window.top) * scale)
        if not bounds.contains(x, y):
            logger.info(f"Pointer ({x}, {y}) outside the {width}x{height} window photograph")
            return None
        logger.info(f"Photographed the window under the pointer: {width}x{height}, scale {scale:.3f}")
        self._image = image
        return Pointer(x=x, y=y, bounds=bounds, scale=scale)

    def locate(self) -> Optional[Pointer]:
        self._image = None
        info = self._locator.locate()
        if info is None:
            return None
        pointer = self._locate_in_window(info)
        if pointer is not None:
            return pointer
        image = self._photographer().screen(info.screen_name)
        if image is None:
            logger.error("Could not photograph the screen")
            return None
        width, height = image.size
        scale = width / info.screen.width if info.screen.width else info.device_pixel_ratio
        if abs(scale - info.device_pixel_ratio) > 0.01:
            logger.info(
                f"Photograph is {width}x{height} for a {info.screen.width}x{info.screen.height} "
                f"screen: scale {scale:.3f} (KWin says {info.device_pixel_ratio})"
            )
        self._image = image
        return Pointer(
            x=round((info.x - info.screen.left) * scale),
            y=round((info.y - info.screen.top) * scale),
            bounds=Rect(0, 0, width, height),
            scale=scale,
        )

    def grab(self, region: Rect) -> Any:
        if self._image is None:
            raise RuntimeError("locate() must succeed before grab()")
        return self._image.crop((region.left, region.top, region.right, region.bottom))
