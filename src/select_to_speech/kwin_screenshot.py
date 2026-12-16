"""Photographs of windows and screens taken by KWin (KDE Plasma on Wayland).

KWin writes the pixels to a pipe we hand it (``org.kde.KWin.ScreenShot2``), so no
other program and no file are involved.

A photograph of a screen shows it as it appears, magnified while the Zoom effect
is on; a photograph of a window is always whole and at its own size. So while
Zoom is on a screen is put together from the photographs of its windows, in
their stacking order: that is the screen as it is, which is what has to be read
and what the selection overlay has to show (Zoom magnifies the overlay itself).
"""

import logging
import os
import select
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Sequence

from .kwin_script import KWIN_SERVICE, KWinScripts

logger = logging.getLogger(__name__)

SCREENSHOT_PATH = "/org/kde/KWin/ScreenShot2"
SCREENSHOT_INTERFACE = "org.kde.KWin.ScreenShot2"
SCREENSHOT_TIMEOUT_S = 5.0

EFFECTS_PATH = "/Effects"
EFFECTS_INTERFACE = "org.kde.kwin.Effects"
ZOOM_EFFECT = "zoom"

WORKSPACE_PLUGIN = "select-to-speech-workspace"

# QImage::Format of the pixels KWin writes -> Pillow raw modes: without alpha,
# and with it (None where the format has none)
_QIMAGE_RAW_MODES: dict[int, tuple[str, Optional[str]]] = {
    4: ("BGRX", None),  # RGB32
    5: ("BGRX", "BGRA"),  # ARGB32
    6: ("BGRX", "BGRa"),  # ARGB32_Premultiplied
    16: ("RGBX", None),  # RGBX8888
    17: ("RGBX", "RGBA"),  # RGBA8888
    18: ("RGBX", "RGBa"),  # RGBA8888_Premultiplied
}

# Screens and windows as KWin sees them, windows from the lowest to the topmost.
# Only what is shown now: not minimized, on the current desktop and activity.
WORKSPACE_SCRIPT = """
    report.screens = [];
    report.windows = [];
    var screens = workspace.screens;
    for (var i = 0; i < screens.length; i++) {
        var g = screens[i].geometry;
        report.screens.push({name: screens[i].name, x: g.x, y: g.y, width: g.width,
                             height: g.height, scale: screens[i].devicePixelRatio});
    }
    var desktop = workspace.currentDesktop;
    var activity = workspace.currentActivity;
    var stack = workspace.stackingOrder;
    for (var j = 0; j < stack.length; j++) {
        try {
            var w = stack[j];
            if (w.minimized || w.deleted) {
                continue;
            }
            if (!w.onAllDesktops && desktop) {
                var here = false;
                for (var k = 0; k < w.desktops.length; k++) {
                    if (w.desktops[k].id === desktop.id) {
                        here = true;
                    }
                }
                if (!here) {
                    continue;
                }
            }
            if (activity && w.activities && w.activities.length > 0
                    && w.activities.indexOf(activity) < 0) {
                continue;
            }
            var f = w.frameGeometry;
            report.windows.push({id: String(w.internalId), x: f.x, y: f.y,
                                 width: f.width, height: f.height});
        } catch (e) {
        }
    }
"""


@dataclass(frozen=True)
class Frame:
    """Where a screen or a window is, in KWin's logical coordinates."""

    name: str  # the screen's name, or the window's id
    left: float
    top: float
    width: float
    height: float
    scale: float = 1.0

    def intersects(self, other: "Frame") -> bool:
        return (
            self.left < other.left + other.width
            and other.left < self.left + self.width
            and self.top < other.top + other.height
            and other.top < self.top + self.height
        )


def _frames(items: Any, key: str) -> list[Frame]:
    frames = []
    for item in items if isinstance(items, list) else []:
        try:
            frame = Frame(
                str(item[key]),
                float(item["x"]),
                float(item["y"]),
                float(item["width"]),
                float(item["height"]),
                float(item.get("scale") or 1.0),
            )
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
        if frame.name and frame.width > 0 and frame.height > 0:
            frames.append(frame)
    return frames


def image_from_pixels(
    data: bytes, width: int, height: int, stride: int, qimage_format: int, alpha: bool = False
) -> Any:
    """A Pillow image from the raw pixels of a QImage: RGB, or RGBA with ``alpha``.
    None for an unknown format or too few pixels."""
    modes = _QIMAGE_RAW_MODES.get(qimage_format)
    if modes is None or width <= 0 or height <= 0 or len(data) < stride * height:
        return None
    from PIL import Image

    opaque, translucent = modes
    if alpha and translucent is not None:
        return Image.frombytes("RGBA", (width, height), data, "raw", translucent, stride, 1)
    image = Image.frombytes("RGB", (width, height), data, "raw", opaque, stride, 1)
    return image.convert("RGBA") if alpha else image


def _read_pipe(fd: int, size: int, timeout: float) -> bytes:
    chunks = []
    received = 0
    deadline = time.monotonic() + timeout
    while received < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError("KWin did not send the whole photograph")
        chunk = os.read(fd, min(1 << 20, size - received))
        if not chunk:
            break
        chunks.append(chunk)
        received += len(chunk)
    return b"".join(chunks)


def kwin_capture(member: str, target: str, options: dict[str, bool], alpha: bool = False) -> Any:
    """Call ``CaptureWindow`` or ``CaptureScreen`` on ``target`` (a window id or a
    screen name) and return the photograph, in physical pixels. None if KWin
    refuses (it answers only to programs it trusts for screenshots) or the
    target is gone."""
    from jeepney import DBusAddress, MessageType, new_method_call
    from jeepney.io.blocking import open_dbus_connection

    conn = None
    read_fd, write_fd = os.pipe()
    try:
        conn = open_dbus_connection(bus="SESSION", enable_fds=True)
        address = DBusAddress(SCREENSHOT_PATH, bus_name=KWIN_SERVICE, interface=SCREENSHOT_INTERFACE)
        variants = {key: ("b", value) for key, value in options.items()}
        reply = conn.send_and_get_reply(
            new_method_call(address, member, "sa{sv}h", (target, variants, write_fd)),
            timeout=SCREENSHOT_TIMEOUT_S,
        )
        os.close(write_fd)
        write_fd = -1
        if reply.header.message_type == MessageType.error:
            logger.info(f"KWin {member}({target}) refused: {reply.body}")
            return None
        meta = {key: value[1] for key, value in reply.body[0].items()}
        width, height = int(meta["width"]), int(meta["height"])
        stride = int(meta.get("stride", width * 4))
        data = _read_pipe(read_fd, stride * height, SCREENSHOT_TIMEOUT_S)
        image = image_from_pixels(data, width, height, stride, int(meta.get("format", 0)), alpha)
        if image is None:
            logger.warning(f"Unusable photograph from KWin: {meta}, {len(data)} bytes")
        return image
    except Exception as e:
        logger.warning(f"KWin {member}({target}) failed: {e}")
        return None
    finally:
        for fd in (read_fd, write_fd):
            if fd >= 0:
                os.close(fd)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def kwin_active_effects() -> list[str]:
    """The effects KWin is applying now; empty if it cannot be asked."""
    from jeepney import DBusAddress, MessageType, Properties
    from jeepney.io.blocking import open_dbus_connection

    conn = None
    try:
        conn = open_dbus_connection(bus="SESSION")
        address = DBusAddress(EFFECTS_PATH, bus_name=KWIN_SERVICE, interface=EFFECTS_INTERFACE)
        reply = conn.send_and_get_reply(Properties(address).get("activeEffects"), timeout=2)
        if reply.header.message_type == MessageType.error:
            return []
        return [str(name) for name in reply.body[0][1]]
    except Exception as e:
        logger.debug(f"Cannot ask KWin for its active effects: {e}")
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _on_screen(window: Frame, screen: Frame) -> tuple[float, float, float, float]:
    """The part of ``window`` that is on ``screen``: left, top, right, bottom."""
    return (
        max(window.left, screen.left),
        max(window.top, screen.top),
        min(window.left + window.width, screen.left + screen.width),
        min(window.top + window.height, screen.top + screen.height),
    )


def _hidden(box: tuple, covers: Sequence[tuple]) -> bool:
    return any(c[0] <= box[0] and c[1] <= box[1] and c[2] >= box[2] and c[3] >= box[3] for c in covers)


def compose_screen(screen: Frame, windows: Sequence[Frame], photograph_window: Callable[[str], Any]) -> Any:
    """The screen put together from its windows (lowest first), in physical pixels.
    None if no window could be photographed.

    A window wholly behind an opaque one is not photographed: with a maximized
    window in front, the ones behind it would only cost time.
    """
    from PIL import Image

    # From the top: what is seen, and what each opaque window hides
    visible: list[tuple[Frame, Any]] = []
    covers: list[tuple] = []
    for window in reversed(windows):
        if not window.intersects(screen):
            continue
        box = _on_screen(window, screen)
        if _hidden(box, covers):
            continue
        image = photograph_window(window.name)
        if image is None:
            continue
        visible.append((window, image))
        if image.mode != "RGBA" or image.getchannel("A").getextrema()[0] == 255:
            covers.append(box)
    if not visible:
        return None

    width, height = round(screen.width * screen.scale), round(screen.height * screen.scale)
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    for window, image in reversed(visible):
        # A window photographed on a screen with another scale
        size = (round(window.width * screen.scale), round(window.height * screen.scale))
        image = image.convert("RGBA")
        if image.size != size:
            image = image.resize(size, Image.BILINEAR)
        left = round((window.left - screen.left) * screen.scale)
        top = round((window.top - screen.top) * screen.scale)
        # alpha_composite takes no negative position: cut what is off the screen
        box = (max(-left, 0), max(-top, 0), min(size[0], width - left), min(size[1], height - top))
        if box[0] >= box[2] or box[1] >= box[3]:
            continue
        canvas.alpha_composite(image.crop(box), (max(left, 0), max(top, 0)))
    return canvas.convert("RGB")


class KWinScreenshots:
    """Photographs taken by KWin. The D-Bus calls are constructor arguments, so
    that the tests run with fakes."""

    def __init__(
        self,
        capture: Callable[..., Any] = kwin_capture,
        scripts: Optional[KWinScripts] = None,
        active_effects: Callable[[], list[str]] = kwin_active_effects,
    ):
        self._capture = capture
        self._scripts = scripts or KWinScripts()
        self._active_effects = active_effects

    def window(self, window_id: str, alpha: bool = False) -> Any:
        """A window, frame included and shadow excluded; None if it cannot be had."""
        options = {
            "native-resolution": True,
            "include-decoration": True,
            "include-shadow": False,
            "include-cursor": False,
        }
        return self._capture("CaptureWindow", window_id, options, alpha)

    def zoom_active(self) -> bool:
        return ZOOM_EFFECT in self._active_effects()

    def screens(self, names: Sequence[str]) -> dict[str, Any]:
        """A photograph of each screen in ``names`` as it is, without the magnifier.
        A screen that cannot be photographed is left out."""
        photographs: dict[str, Any] = {}
        composed = self._composed(names) if self.zoom_active() else {}
        for name in names:
            image = composed.get(name)
            if image is None:
                options = {"native-resolution": True, "include-cursor": False}
                image = self._capture("CaptureScreen", name, options, False)
            if image is not None:
                photographs[name] = image
        return photographs

    def screen(self, name: str) -> Any:
        return self.screens([name]).get(name)

    def _composed(self, names: Sequence[str]) -> dict[str, Any]:
        report = self._scripts.ask(WORKSPACE_PLUGIN, WORKSPACE_SCRIPT)
        if report is None:
            return {}
        screens = {s.name: s for s in _frames(report.get("screens"), "name")}
        windows = _frames(report.get("windows"), "id")
        started = time.monotonic()
        cache: dict[str, Any] = {}

        def photograph(window_id: str) -> Any:
            if window_id not in cache:
                cache[window_id] = self.window(window_id, alpha=True)
            return cache[window_id]

        composed = {}
        for name in names:
            if name in screens:
                image = compose_screen(screens[name], windows, photograph)
                if image is not None:
                    composed[name] = image
        logger.info(
            f"Zoom is on: {len(composed)} screen(s) put together from {len(cache)} windows "
            f"in {time.monotonic() - started:.2f}s"
        )
        return composed
