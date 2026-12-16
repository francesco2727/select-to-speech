import asyncio
import json
import socket
import sys
import threading
import pytest
from unittest.mock import patch, MagicMock

import select_to_speech.api.server as server
from select_to_speech.api.server import is_server_running, run_server

unix_sockets_only = pytest.mark.skipif(
    not hasattr(socket, "AF_UNIX"), reason="Unix domain sockets are not available"
)


def test_is_server_running_nonexistent(tmp_path):
    assert not is_server_running(str(tmp_path / "nonexistent.sock"))


@unix_sockets_only
def test_is_server_running_stale_socket(tmp_path):
    sock_path = str(tmp_path / "stale.sock")
    # Create a socket file and immediately close it so nothing listens on it
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(sock_path)
    s.close()

    assert not is_server_running(sock_path)


@unix_sockets_only
def test_is_server_running_active(tmp_path):
    sock_path = str(tmp_path / "active.sock")
    server_sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server_sock.bind(sock_path)
    server_sock.listen(1)

    def handle_client():
        try:
            conn, _ = server_sock.accept()
            req = conn.recv(1024)
            if b"GET /status" in req:
                conn.sendall(
                    b'HTTP/1.1 200 OK\r\nContent-Length: 15\r\n\r\n{"status":"ok"}'
                )
            conn.close()
        except Exception:
            pass

    t = threading.Thread(target=handle_client, daemon=True)
    t.start()

    try:
        assert is_server_running(sock_path) is True
    finally:
        server_sock.close()


def test_run_server_already_running(tmp_path):
    with (
        patch.object(server, "get_state_dir", return_value=tmp_path),
        patch.object(server, "is_server_running", return_value=True),
        patch.object(server, "is_tcp_server_running", return_value=True),
        patch.object(server, "_serve") as serve,
    ):
        res = run_server()
        assert res == 0
        serve.assert_not_called()


def test_run_server_uses_unix_socket_in_state_dir_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    with (
        patch.object(server, "get_state_dir", return_value=tmp_path),
        patch.object(server, "_serve") as serve,
    ):
        assert run_server() == 0

    uvicorn_server = serve.call_args.args[0]
    assert uvicorn_server.config.uds == str(tmp_path / "ipc.sock")
    assert server._tcp_auth is None
    assert not (tmp_path / "ipc.json").exists()


# --- Loopback TCP transport (Windows) -------------------------------------------


def _request(headers: dict[str, str], path: str = "/status") -> int:
    """Send one GET through the ASGI app (no lifespan) and return the status code."""
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 4321),
    }
    asyncio.run(server.app(scope, receive, send))
    return next(m["status"] for m in sent if m["type"] == "http.response.start")


@pytest.fixture
def tcp_auth(monkeypatch):
    auth = server._TcpAuth("s3cret", frozenset({"127.0.0.1:4321", "localhost:4321"}))
    monkeypatch.setattr(server, "_tcp_auth", auth)
    return auth


def test_requests_are_not_checked_over_the_unix_socket(monkeypatch):
    monkeypatch.setattr(server, "_tcp_auth", None)
    assert _request({"Host": "localhost"}) == 200


@pytest.mark.parametrize(
    "headers,expected",
    [
        ({"Host": "127.0.0.1:4321", "X-STS-Token": "s3cret"}, 200),
        ({"Host": "localhost:4321", "x-sts-token": "s3cret"}, 200),
        # No token: any local process or web page
        ({"Host": "127.0.0.1:4321"}, 403),
        ({"Host": "127.0.0.1:4321", "X-STS-Token": "wrong"}, 403),
        ({"Host": "127.0.0.1:4321", "X-STS-Token": ""}, 403),
        # DNS rebinding: right token would not help a page on another name
        ({"Host": "evil.example:4321", "X-STS-Token": "s3cret"}, 403),
        ({"Host": "127.0.0.1:9999", "X-STS-Token": "s3cret"}, 403),
        ({"X-STS-Token": "s3cret"}, 403),
    ],
)
def test_tcp_requests_need_token_and_host(tcp_auth, headers, expected):
    assert _request(headers) == expected


def test_tcp_auth_covers_every_route(tcp_auth):
    assert _request({"Host": "127.0.0.1:4321"}, path="/config") == 403
    assert _request({"Host": "127.0.0.1:4321"}, path="/no-such-route") == 403


def test_read_ipc_info_rejects_missing_or_malformed_files(tmp_path):
    path = tmp_path / "ipc.json"
    assert server.read_ipc_info(path) is None

    for content in (
        "",
        "not json",
        "[]",
        '{"port": "80", "token": "t"}',
        '{"port": 1}',
    ):
        path.write_text(content, encoding="utf-8")
        assert server.read_ipc_info(path) is None

    server._write_ipc_info(path, {"host": "127.0.0.1", "port": 80, "token": "t"})
    assert server.read_ipc_info(path) == {"host": "127.0.0.1", "port": 80, "token": "t"}
    assert list(tmp_path.iterdir()) == [path]  # no temporary file left behind


def _fake_status_server(reply: bytes) -> tuple[socket.socket, list[bytes]]:
    """Loopback server answering one request with ``reply``; returns it and what it got."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    received: list[bytes] = []

    def handle():
        try:
            conn, _ = listener.accept()
            received.append(conn.recv(1024))
            conn.sendall(reply)
            conn.close()
        except OSError:
            pass

    threading.Thread(target=handle, daemon=True).start()
    return listener, received


def test_is_tcp_server_running_sends_the_published_token(tmp_path):
    listener, received = _fake_status_server(
        b'HTTP/1.1 200 OK\r\nContent-Length: 15\r\n\r\n{"status":"ok"}'
    )
    port = listener.getsockname()[1]
    path = tmp_path / "ipc.json"
    server._write_ipc_info(path, {"host": "127.0.0.1", "port": port, "token": "tok"})
    try:
        assert server.is_tcp_server_running(path) is True
    finally:
        listener.close()

    assert b"GET /status " in received[0]
    assert f"Host: 127.0.0.1:{port}\r\n".encode() in received[0]
    assert b"X-STS-Token: tok\r\n" in received[0]


def test_is_tcp_server_running_ignores_a_foreign_program_on_the_port(tmp_path):
    """A stale file whose port was reused by something else is not a running daemon."""
    listener, _ = _fake_status_server(
        b'HTTP/1.1 403 Forbidden\r\nContent-Length: 15\r\n\r\n{"status":"no"}'
    )
    path = tmp_path / "ipc.json"
    server._write_ipc_info(
        path, {"host": "127.0.0.1", "port": listener.getsockname()[1], "token": "tok"}
    )
    try:
        assert server.is_tcp_server_running(path) is False
    finally:
        listener.close()


def test_is_tcp_server_running_without_listener(tmp_path):
    path = tmp_path / "ipc.json"
    assert server.is_tcp_server_running(path) is False

    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    free_port = probe.getsockname()[1]
    probe.close()
    server._write_ipc_info(path, {"host": "127.0.0.1", "port": free_port, "token": "t"})
    assert server.is_tcp_server_running(path) is False


def test_tcp_server_publishes_connection_info_while_serving(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    seen: dict = {}

    def fake_serve(uvicorn_server, sockets=None):
        info = json.loads((tmp_path / "ipc.json").read_text(encoding="utf-8"))
        seen["info"] = info
        seen["auth"] = server._tcp_auth
        seen["bound"] = sockets[0].getsockname()
        seen["config"] = (uvicorn_server.config.host, uvicorn_server.config.port)

    with (
        patch.object(server, "get_state_dir", return_value=tmp_path),
        patch.object(server, "_another_instance_holds_mutex", return_value=False),
        patch.object(server, "_serve", side_effect=fake_serve),
    ):
        assert run_server() == 0

    info = seen["info"]
    assert info["host"] == "127.0.0.1"
    assert seen["bound"] == ("127.0.0.1", info["port"])
    assert seen["config"] == ("127.0.0.1", info["port"])
    assert len(info["token"]) >= 32
    assert seen["auth"].token == info["token"]
    assert f"127.0.0.1:{info['port']}" in seen["auth"].hosts
    # Nothing is left behind once the server has stopped
    assert not (tmp_path / "ipc.json").exists()
    assert server._tcp_auth is None


def test_tcp_server_uses_a_new_token_on_every_start(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    tokens: list[str] = []

    def fake_serve(uvicorn_server, sockets=None):
        tokens.append(server.read_ipc_info(tmp_path / "ipc.json")["token"])

    with (
        patch.object(server, "get_state_dir", return_value=tmp_path),
        patch.object(server, "_another_instance_holds_mutex", return_value=False),
        patch.object(server, "_serve", side_effect=fake_serve),
    ):
        run_server()
        run_server()

    assert len(set(tokens)) == 2


def test_tcp_server_keeps_the_file_of_a_newer_instance(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    newer = {"host": "127.0.0.1", "port": 1, "token": "newer", "pid": 1}

    def fake_serve(uvicorn_server, sockets=None):
        server._write_ipc_info(tmp_path / "ipc.json", newer)

    with (
        patch.object(server, "get_state_dir", return_value=tmp_path),
        patch.object(server, "_another_instance_holds_mutex", return_value=False),
        patch.object(server, "_serve", side_effect=fake_serve),
    ):
        run_server()

    assert server.read_ipc_info(tmp_path / "ipc.json") == newer


def test_tcp_server_does_not_start_when_the_mutex_is_held(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    with (
        patch.object(server, "get_state_dir", return_value=tmp_path),
        patch.object(server, "_another_instance_holds_mutex", return_value=True),
        patch.object(server, "_serve") as serve,
    ):
        assert run_server() == 0

    serve.assert_not_called()
    assert not (tmp_path / "ipc.json").exists()


def test_serve_exposes_the_server_to_shutdown_only_while_running():
    fake_server = MagicMock()
    fake_server.should_exit = False

    def run(sockets=None):
        assert server.shutdown() == {"status": "shutting_down"}

    fake_server.run.side_effect = run
    server._serve(fake_server)

    assert fake_server.should_exit is True
    assert server._server is None


def test_shutdown_without_running_server():
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        server.shutdown()
    assert exc.value.status_code == 503


def test_delete_unloads_the_model_before_removing_its_files():
    """Windows cannot delete model files still mapped by a loaded model."""
    calls: list[str] = []
    fake_app = MagicMock()
    fake_app.tts_engine.release_model.side_effect = lambda *a: calls.append("release")

    def fake_delete(model_id):
        calls.append("delete")
        return True

    with (
        patch.object(server, "sts_app", fake_app),
        patch("select_to_speech.voice_manager.delete_kokoro", side_effect=fake_delete),
    ):
        server.delete_installed_model("kokoro", "kokoro-multi-lang-v1_0")

    assert calls == ["release", "delete"]


@pytest.mark.parametrize(
    "installed,langs,expected",
    [
        (False, set(), {"installed": False, "languages": []}),
        (True, {"ita", "eng"}, {"installed": True, "languages": ["eng", "ita"]}),
    ],
)
def test_ocr_status(installed, langs, expected):
    import select_to_speech.api.server as server

    fake_app = MagicMock()
    fake_app.ocr_engine.is_available.return_value = installed
    fake_app.ocr_engine.get_available_languages.return_value = langs
    with patch.object(server, "sts_app", fake_app):
        assert server.get_ocr_status() == expected


@pytest.fixture
def fresh_downloads(monkeypatch):
    from select_to_speech import voice_manager

    tracker = voice_manager.DownloadTracker()
    monkeypatch.setattr(voice_manager, "downloads", tracker)
    return tracker


def test_download_status_shows_a_download_the_settings_did_not_start(fresh_downloads):
    fresh_downloads.begin("kokoro", "kokoro-multi-lang-v1_0")
    fresh_downloads.progress(10, 100)
    state = server.get_download_status()
    assert state["status"] == "downloading"
    assert state["model_id"] == "kokoro-multi-lang-v1_0"
    assert state["progress"] == 10


def test_download_request_during_another_download_is_not_started(fresh_downloads, monkeypatch):
    monkeypatch.setattr(server, "sts_app", None)
    fresh_downloads.begin("kokoro", "kokoro-multi-lang-v1_0")
    with patch.object(server.threading, "Thread") as thread:
        assert server.start_download("kokoro-multi-lang-v1_0") == {"status": "already_downloading"}
    thread.assert_not_called()


def test_download_thread_always_ends_the_claimed_state(fresh_downloads):
    fresh_downloads.try_begin("kokoro", "nonexistent-model")
    server.run_download_thread("nonexistent-model", force=True)
    assert fresh_downloads.snapshot()["status"] == "failed"


def test_a_model_being_downloaded_cannot_be_deleted(fresh_downloads):
    fresh_downloads.begin("kokoro", "kokoro-multi-lang-v1_0")
    with pytest.raises(server.HTTPException) as err:
        server.delete_installed_model("kokoro", "kokoro-multi-lang-v1_0")
    assert err.value.status_code == 409


def test_status_reports_the_shortcuts_the_desktop_holds():
    fake_app = MagicMock()
    fake_app.keyboard_handler.hotkey_errors = {}
    fake_app.keyboard_handler.desktop_shortcuts = {
        "configurable": True,
        "keys": {"play": ["Alt", "T"]},
    }
    with patch.object(server, "sts_app", fake_app):
        status = server.get_status()
    assert status["desktop_shortcuts"]["keys"]["play"] == ["Alt", "T"]


def test_configure_shortcuts_opens_the_desktop_settings_or_says_why_not():
    from fastapi import HTTPException

    fake_app = MagicMock()
    with patch.object(server, "sts_app", fake_app):
        assert server.configure_shortcuts() == {"status": "opened"}
        fake_app.keyboard_handler.configure_desktop_shortcuts.side_effect = RuntimeError("no")
        with pytest.raises(HTTPException) as err:
            server.configure_shortcuts()
    assert err.value.status_code == 409
