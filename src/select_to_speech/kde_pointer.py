"""Pointer position and screen photograph on KDE Plasma (Wayland).

Wayland gives no program the position of the pointer. KWin does know it, and runs
JavaScript loaded over D-Bus: a tiny script reads ``workspace.cursorPos`` and the
screen under it, and calls back a method of ours on the session bus. The screen
is photographed with Spectacle, without any interaction.
"""

import logging
import os
import secrets
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from .config import get_state_dir
from .pointer_reader import Pointer, Rect

logger = logging.getLogger(__name__)

KWIN_SERVICE = "org.kde.KWin"
SCRIPTING_PATH = "/Scripting"
SCRIPTING_INTERFACE = "org.kde.kwin.Scripting"
SCRIPT_INTERFACE = "org.kde.kwin.Script"
PLUGIN_NAME = "select-to-speech-pointer"

REPORT_PATH = "/org/selecttospeech/Pointer"
REPORT_INTERFACE = "org.selecttospeech.Pointer"
REPORT_MEMBER = "Report"

REPORT_TIMEOUT_S = 1.5


def kwin_script(service: str, token: str) -> str:
    """JavaScript run by KWin: report the pointer and the screen it is on."""
    return f"""(function () {{
    var p = workspace.cursorPos;
    var screens = workspace.screens;
    var s = null;
    for (var i = 0; i < screens.length; i++) {{
        var g = screens[i].geometry;
        if (p.x >= g.x && p.x < g.x + g.width && p.y >= g.y && p.y < g.y + g.height) {{
            s = screens[i];
            break;
        }}
    }}
    if (s === null) {{
        s = workspace.activeScreen;
    }}
    var r = s.geometry;
    callDBus("{service}", "{REPORT_PATH}", "{REPORT_INTERFACE}", "{REPORT_MEMBER}",
             "{token}", p.x, p.y, r.x, r.y, r.width, r.height, s.devicePixelRatio, s.name);
}})();
"""


@dataclass(frozen=True)
class KWinPointer:
    """The pointer and its screen in KWin's logical coordinates."""

    x: float
    y: float
    screen: Rect
    device_pixel_ratio: float
    screen_name: str


def parse_report(body: tuple, token: str) -> Optional[KWinPointer]:
    """The pointer from the arguments of a Report call, or None if they are not ours."""
    if len(body) < 9 or body[0] != token:
        return None
    try:
        x, y = float(body[1]), float(body[2])
        sx, sy, sw, sh = (round(float(v)) for v in body[3:7])
        dpr = float(body[7]) or 1.0
    except (TypeError, ValueError):
        return None
    return KWinPointer(x, y, Rect(sx, sy, sw, sh), dpr, str(body[8]))


def is_kde_wayland() -> bool:
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    return "KDE" in desktop and bool(os.environ.get("WAYLAND_DISPLAY"))


class _JeepneyBus:
    """The session bus, through jeepney (replaced by a fake in tests).

    Two connections: one calls KWin, the other receives the script's call, so that
    neither has to sort out the other's messages.
    """

    def __init__(self):
        from jeepney.io.blocking import open_dbus_connection

        self._calls = open_dbus_connection(bus="SESSION")
        self._reports = open_dbus_connection(bus="SESSION")

    @property
    def unique_name(self) -> str:
        return self._reports.unique_name

    def name_has_owner(self, name: str) -> bool:
        from jeepney.bus_messages import message_bus

        reply = self._calls.send_and_get_reply(message_bus.NameHasOwner(name), timeout=2)
        return bool(reply.body and reply.body[0])

    def call_kwin(self, path: str, interface: str, member: str, signature: str = "", args: tuple = ()) -> tuple:
        from jeepney import DBusAddress, MessageType, new_method_call

        address = DBusAddress(path, bus_name=KWIN_SERVICE, interface=interface)
        reply = self._calls.send_and_get_reply(
            new_method_call(address, member, signature or None, args), timeout=3
        )
        if reply.header.message_type == MessageType.error:
            raise OSError(f"KWin {member} failed: {reply.body}")
        return reply.body

    def wait_report(self, timeout: float) -> Optional[tuple]:
        """Arguments of the next Report call, answered; None after ``timeout``."""
        from jeepney import HeaderFields, MessageType, new_method_return

        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                msg = self._reports.receive(timeout=remaining)
            except TimeoutError:
                return None
            fields = msg.header.fields
            if (
                msg.header.message_type == MessageType.method_call
                and fields.get(HeaderFields.member) == REPORT_MEMBER
                and fields.get(HeaderFields.interface) == REPORT_INTERFACE
            ):
                self._reports.send(new_method_return(msg))
                return tuple(msg.body)

    def close(self) -> None:
        for conn in (self._calls, self._reports):
            try:
                conn.close()
            except Exception:
                pass


class KWinPointerLocator:
    """Asks KWin where the pointer is."""

    def __init__(self, bus_factory: Optional[Callable[[], Any]] = None, script_dir: Optional[Path] = None):
        self._bus_factory = bus_factory or _JeepneyBus
        self._script_dir = script_dir

    def available(self) -> bool:
        if not is_kde_wayland():
            return False
        bus = None
        try:
            bus = self._bus_factory()
            return bus.name_has_owner(KWIN_SERVICE)
        except Exception as e:
            logger.debug(f"KWin is not reachable over D-Bus: {e}")
            return False
        finally:
            if bus is not None:
                bus.close()

    def locate(self) -> Optional[KWinPointer]:
        token = secrets.token_hex(8)
        script = (self._script_dir or get_state_dir()) / "kwin-pointer.js"
        bus = None
        try:
            bus = self._bus_factory()
            script.write_text(kwin_script(bus.unique_name, token), encoding="utf-8")
            # A script left loaded by a crash would make loadScript fail
            bus.call_kwin(SCRIPTING_PATH, SCRIPTING_INTERFACE, "unloadScript", "s", (PLUGIN_NAME,))
            (script_id,) = bus.call_kwin(
                SCRIPTING_PATH, SCRIPTING_INTERFACE, "loadScript", "ss", (str(script), PLUGIN_NAME)
            )
            try:
                try:
                    bus.call_kwin(f"/Scripting/Script{script_id}", SCRIPT_INTERFACE, "run")
                except OSError:
                    bus.call_kwin(f"/{script_id}", SCRIPT_INTERFACE, "run")  # Plasma 5
                while True:
                    body = bus.wait_report(REPORT_TIMEOUT_S)
                    if body is None:
                        logger.warning("KWin did not report the pointer position")
                        return None
                    pointer = parse_report(body, token)
                    if pointer is not None:
                        return pointer
            finally:
                bus.call_kwin(SCRIPTING_PATH, SCRIPTING_INTERFACE, "unloadScript", "s", (PLUGIN_NAME,))
        except Exception as e:
            logger.error(f"Cannot ask KWin for the pointer position: {e}")
            return None
        finally:
            if bus is not None:
                bus.close()
            try:
                script.unlink()
            except OSError:
                pass


def spectacle_current_monitor(output_path: Path) -> bool:
    """Photograph the monitor under the pointer with Spectacle, without any interaction."""
    if shutil.which("spectacle") is None:
        logger.error("Spectacle is not installed")
        return False
    try:
        output_path.unlink(missing_ok=True)
        res = subprocess.run(
            ["spectacle", "-b", "-n", "-m", "-o", str(output_path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception as e:
        logger.error(f"Spectacle failed: {e}")
        return False
    if res.returncode != 0:
        logger.warning(f"Spectacle returned {res.returncode}: {res.stderr}")
    return output_path.exists() and output_path.stat().st_size > 0


class KdeScreen:
    """Pointer and photograph of its monitor on KDE Plasma, for PointerReader.

    The monitor is photographed when the pointer is located, so the two match.
    Coordinates are the physical pixels of that photograph: KWin's logical
    position is multiplied by the ratio between the photograph and the screen's
    logical size, which is its scale factor.
    """

    def __init__(
        self,
        image_path: Path,
        locator: Optional[KWinPointerLocator] = None,
        photograph: Callable[[Path], bool] = spectacle_current_monitor,
        open_image: Optional[Callable[[Path], Any]] = None,
    ):
        self._image_path = image_path
        self._locator = locator or KWinPointerLocator()
        self._photograph = photograph
        self._open_image = open_image or _open_image
        self._image: Any = None

    def locate(self) -> Optional[Pointer]:
        self._image = None
        info = self._locator.locate()
        if info is None:
            return None
        if not self._photograph(self._image_path):
            logger.error("Could not photograph the screen")
            return None
        image = self._open_image(self._image_path)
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


def _open_image(path: Path) -> Any:
    from PIL import Image

    with Image.open(path) as image:
        return image.convert("RGB")
