"""Questions asked to KWin with a script (KDE Plasma on Wayland).

Wayland tells no program where the pointer is or which windows are open. KWin
knows, and runs JavaScript loaded over D-Bus: a short script collects what is
asked and calls back a method of ours on the session bus with the answer, one
JSON string (``callDBus`` drops the arguments after the ninth).
"""

import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any, Callable, Optional, TypeVar

from .config import get_state_dir

logger = logging.getLogger(__name__)

KWIN_SERVICE = "org.kde.KWin"
SCRIPTING_PATH = "/Scripting"
SCRIPTING_INTERFACE = "org.kde.kwin.Scripting"
SCRIPT_INTERFACE = "org.kde.kwin.Script"

REPORT_PATH = "/org/selecttospeech/Pointer"
REPORT_INTERFACE = "org.selecttospeech.Pointer"
REPORT_MEMBER = "Report"

REPORT_TIMEOUT_S = 1.5

T = TypeVar("T")


def is_kde_wayland() -> bool:
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    return "KDE" in desktop and bool(os.environ.get("WAYLAND_DISPLAY"))


def report_script(service: str, token: str, body: str) -> str:
    """A script for KWin: ``body`` fills in the variable ``report``, which is sent
    back to ``service`` with ``token``. Braces in ``body`` are plain JavaScript."""
    return (
        "(function () {\n"
        "    var report = {};\n"
        f"{body}\n"
        f'    callDBus("{service}", "{REPORT_PATH}", "{REPORT_INTERFACE}", "{REPORT_MEMBER}",\n'
        f'             "{token}", JSON.stringify(report));\n'
        "})();\n"
    )


def parse_json_report(body: tuple, token: str) -> Optional[dict]:
    """The answer of a script from the arguments of a Report call, or None if
    they are not ours."""
    if len(body) < 2 or body[0] != token:
        return None
    try:
        report = json.loads(body[1])
    except (TypeError, ValueError):
        return None
    return report if isinstance(report, dict) else None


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


class KWinScripts:
    """Loads a script into KWin, runs it once and waits for its answer."""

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

    def run(
        self,
        plugin: str,
        make_script: Callable[[str, str], str],
        parse: Callable[[tuple, str], Optional[T]],
    ) -> Optional[T]:
        """Run ``make_script(service, token)`` in KWin as ``plugin`` and return what
        ``parse(arguments, token)`` makes of its answer; None if there is none."""
        token = secrets.token_hex(8)
        script = (self._script_dir or get_state_dir()) / f"kwin-{plugin.rsplit('-', 1)[-1]}.js"
        bus = None
        try:
            bus = self._bus_factory()
            script.write_text(make_script(bus.unique_name, token), encoding="utf-8")
            # A script left loaded by a crash would make loadScript fail
            bus.call_kwin(SCRIPTING_PATH, SCRIPTING_INTERFACE, "unloadScript", "s", (plugin,))
            (script_id,) = bus.call_kwin(
                SCRIPTING_PATH, SCRIPTING_INTERFACE, "loadScript", "ss", (str(script), plugin)
            )
            try:
                try:
                    bus.call_kwin(f"/Scripting/Script{script_id}", SCRIPT_INTERFACE, "run")
                except OSError:
                    bus.call_kwin(f"/{script_id}", SCRIPT_INTERFACE, "run")  # Plasma 5
                while True:
                    body = bus.wait_report(REPORT_TIMEOUT_S)
                    if body is None:
                        logger.warning(f"KWin did not answer the script {plugin}")
                        return None
                    answer = parse(body, token)
                    if answer is not None:
                        return answer
            finally:
                bus.call_kwin(SCRIPTING_PATH, SCRIPTING_INTERFACE, "unloadScript", "s", (plugin,))
        except Exception as e:
            logger.error(f"Cannot run the script {plugin} in KWin: {e}")
            return None
        finally:
            if bus is not None:
                bus.close()
            try:
                script.unlink()
            except OSError:
                pass

    def ask(self, plugin: str, body: str) -> Optional[dict]:
        """Run a script whose ``body`` fills in ``report`` and return that report."""
        return self.run(
            plugin,
            lambda service, token: report_script(service, token, body),
            parse_json_report,
        )
