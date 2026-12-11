"""Talk to a running daemon from another process (``select-to-speech --stop``).

Standard library only: this module is imported by the command line before the
daemon's own modules, and must not load the speech engines.
"""

import http.client
import json
import socket
import sys
import time
from pathlib import Path
from typing import Callable, Optional

from select_to_speech.config import get_state_dir

IPC_SOCKET_NAME = "ipc.sock"
IPC_INFO_NAME = "ipc.json"
TCP_HOST = "127.0.0.1"
TOKEN_HEADER = "X-STS-Token"

STOP_TIMEOUT = 15.0


def read_ipc_info(info_path: Path) -> Optional[dict]:
    """Return the published TCP connection details, or None if absent or malformed."""
    try:
        with open(info_path, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    if (
        isinstance(info, dict)
        and isinstance(info.get("port"), int)
        and isinstance(info.get("token"), str)
    ):
        return info
    return None


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._socket_path)


def _post_shutdown(connection: http.client.HTTPConnection, headers: dict) -> bool:
    """Ask the daemon behind ``connection`` to stop; False if nothing answered."""
    try:
        connection.request("POST", "/shutdown", headers=headers)
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _wait_until(done: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not done():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def _stop_tcp_daemon(timeout: float) -> bool:
    info = read_ipc_info(get_state_dir() / IPC_INFO_NAME)
    if info is None:
        return True
    connection = http.client.HTTPConnection(
        info.get("host") or TCP_HOST, info["port"], timeout=5.0
    )
    if not _post_shutdown(connection, {TOKEN_HEADER: info["token"]}):
        # A file left by a daemon that was killed: nothing is running
        return True
    pid = info.get("pid")
    if not isinstance(pid, int):
        return True
    # The files of the program stay locked until the process is gone, and whoever
    # asked to stop it (the installer) is about to replace them
    from select_to_speech.windows.process import wait_for_exit

    return wait_for_exit(pid, timeout)


def _stop_uds_daemon(timeout: float) -> bool:
    socket_path = str(get_state_dir() / IPC_SOCKET_NAME)
    if not _post_shutdown(_UnixHTTPConnection(socket_path, timeout=5.0), {}):
        return True

    def gone() -> bool:
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.connect(socket_path)
        except OSError:
            return True
        finally:
            probe.close()
        return False

    return _wait_until(gone, timeout)


def stop_daemon(timeout: float = STOP_TIMEOUT) -> int:
    """Stop the running daemon and wait for it; 0 once none is running, 1 otherwise."""
    if sys.platform == "win32":
        stopped = _stop_tcp_daemon(timeout)
    else:
        stopped = _stop_uds_daemon(timeout)
    if not stopped:
        print("The daemon did not stop in time.", file=sys.stderr)
    return 0 if stopped else 1
