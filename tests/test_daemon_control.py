"""`select-to-speech --stop`: asking a running daemon to exit, from another process."""

import json
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock

import pytest

from select_to_speech import daemon_control
from select_to_speech.config import get_state_dir
from select_to_speech.windows import process


class _Daemon(BaseHTTPRequestHandler):
    """Stands in for the daemon: records the request and answers /shutdown."""

    requests: list[tuple[str, str, dict]] = []

    def do_POST(self):
        _Daemon.requests.append((self.command, self.path, dict(self.headers)))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def requests():
    _Daemon.requests = []
    return _Daemon.requests


@pytest.fixture
def tcp_daemon(monkeypatch, requests):
    """A listening fake daemon, published in ipc.json as on Windows."""
    monkeypatch.setattr(sys, "platform", "win32")
    server = HTTPServer(("127.0.0.1", 0), _Daemon)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    info = {
        "host": "127.0.0.1",
        "port": server.server_address[1],
        "token": "secret",
        "pid": 4242,
    }
    (get_state_dir() / "ipc.json").write_text(json.dumps(info), encoding="utf-8")
    yield info
    server.shutdown()
    server.server_close()


def test_stop_on_windows_sends_the_token_and_waits_for_the_process(
    tcp_daemon, requests, monkeypatch
):
    waits = []
    monkeypatch.setattr(
        process, "wait_for_exit", lambda pid, timeout: waits.append(pid) or True
    )

    assert daemon_control.stop_daemon() == 0

    method, path, headers = requests[0]
    assert (method, path) == ("POST", "/shutdown")
    assert headers["X-STS-Token"] == "secret"
    assert headers["Host"] == f"127.0.0.1:{tcp_daemon['port']}"
    assert waits == [4242]


def test_stop_on_windows_fails_when_the_process_does_not_exit(
    tcp_daemon, monkeypatch, capsys
):
    monkeypatch.setattr(process, "wait_for_exit", lambda pid, timeout: False)

    assert daemon_control.stop_daemon() == 1
    assert "did not stop" in capsys.readouterr().err


def test_stop_on_windows_without_a_daemon(monkeypatch, requests):
    monkeypatch.setattr(sys, "platform", "win32")

    assert daemon_control.stop_daemon() == 0
    assert requests == []


def test_stop_on_windows_with_a_file_left_by_a_killed_daemon(tcp_daemon, monkeypatch):
    """Nothing listens on the published port: there is no process to wait for."""
    stale = dict(tcp_daemon, port=1)
    (get_state_dir() / "ipc.json").write_text(json.dumps(stale), encoding="utf-8")
    wait = MagicMock()
    monkeypatch.setattr(process, "wait_for_exit", wait)

    assert daemon_control.stop_daemon() == 0
    wait.assert_not_called()


@pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets are the Linux transport")
def test_stop_on_linux_goes_through_the_unix_socket(monkeypatch, requests):
    monkeypatch.setattr(sys, "platform", "linux")
    socket_path = get_state_dir() / "ipc.sock"

    class UnixHTTPServer(socketserver.UnixStreamServer):
        def get_request(self):
            request, _ = super().get_request()
            return request, ("localhost", 0)

    server = UnixHTTPServer(str(socket_path), _Daemon)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def stop_like_the_daemon(*args):
        # The real daemon stops listening once it has answered
        threading.Thread(
            target=lambda: (server.shutdown(), server.server_close(), socket_path.unlink())
        ).start()

    monkeypatch.setattr(_Daemon, "finish", stop_like_the_daemon, raising=False)
    try:
        assert daemon_control.stop_daemon(timeout=5.0) == 0
    finally:
        thread.join(timeout=5.0)
    assert requests[0][:2] == ("POST", "/shutdown")


@pytest.mark.skipif(sys.platform == "win32", reason="Unix sockets are the Linux transport")
def test_stop_on_linux_without_a_daemon(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")

    assert daemon_control.stop_daemon() == 0


def _kernel32(handle, wait_result=process.WAIT_OBJECT_0):
    kernel32 = MagicMock()
    kernel32.OpenProcess.return_value = handle
    kernel32.WaitForSingleObject.return_value = wait_result
    return kernel32


def test_wait_for_exit_waits_on_the_process_and_closes_the_handle():
    kernel32 = _kernel32(handle=77)

    assert process.wait_for_exit(4242, 1.5, kernel32) is True

    kernel32.OpenProcess.assert_called_once_with(process.SYNCHRONIZE, 0, 4242)
    kernel32.WaitForSingleObject.assert_called_once_with(77, 1500)
    kernel32.CloseHandle.assert_called_once_with(77)


def test_wait_for_exit_reports_a_process_still_running():
    kernel32 = _kernel32(handle=77, wait_result=0x102)  # WAIT_TIMEOUT

    assert process.wait_for_exit(4242, 0.1, kernel32) is False
    kernel32.CloseHandle.assert_called_once_with(77)


def test_wait_for_exit_when_the_process_is_already_gone():
    kernel32 = _kernel32(handle=None)

    assert process.wait_for_exit(4242, 1.0, kernel32) is True
    kernel32.WaitForSingleObject.assert_not_called()
