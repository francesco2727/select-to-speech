import contextlib
import json
import logging
import os
import secrets
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import uvicorn

from select_to_speech.main import SelectToSpeechApp
from select_to_speech.daemon_control import (
    IPC_INFO_NAME,
    IPC_SOCKET_NAME,
    TCP_HOST,
    TOKEN_HEADER,
    read_ipc_info,
)
from select_to_speech.config import (
    load_config,
    save_config,
    get_state_dir,
    AppConfig,
)

logger = logging.getLogger(__name__)

# Global app instance
sts_app: SelectToSpeechApp = None

# Running uvicorn server, so that POST /shutdown can stop it
_server: Optional[uvicorn.Server] = None

# --- Loopback TCP transport (Windows) ------------------------------------------
# Linux serves HTTP over a Unix domain socket, which only the user can open.
# Windows has no usable equivalent in asyncio or in Dart, so the daemon listens on
# 127.0.0.1 instead. A TCP port can be reached by any local process and by web
# pages in a browser, so every request must carry a random per-run token and the
# exact Host header; both are published to the GUI in a per-user file.
# The names of the files and of the header are in daemon_control.py, shared with
# `select-to-speech --stop`, which must not import this module (it loads the engines).


class _TcpAuth(NamedTuple):
    token: str
    hosts: frozenset[str]


# None while serving over the Unix socket: requests are then not checked
_tcp_auth: Optional[_TcpAuth] = None


class _TcpAuthMiddleware:
    """Reject requests without the per-run token or with a foreign Host header."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        auth = _tcp_auth
        if auth is None or scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        host = headers.get(b"host", b"").decode("latin-1").lower()
        token = headers.get(TOKEN_HEADER.lower().encode(), b"")
        if host in auth.hosts and secrets.compare_digest(token, auth.token.encode()):
            await self.app(scope, receive, send)
            return

        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = b'{"detail":"Forbidden"}'
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    global sts_app
    logger.info("Starting Select-to-Speech Core...")
    sts_app = SelectToSpeechApp()
    # Start listeners (they run in background threads within SelectToSpeechApp)
    sts_app.selection_listener.start()
    sts_app.keyboard_handler.start()

    yield

    logger.info("Shutting down Select-to-Speech Core...")
    if sts_app:
        sts_app.shutdown()


app = FastAPI(lifespan=lifespan)
app.add_middleware(_TcpAuthMiddleware)


class SpeakRequest(BaseModel):
    text: str


@app.get("/status")
def get_status():
    return {
        "status": "ok",
        "playing": sts_app.audio_player.is_playing if sts_app else False,
        # Shortcuts the system refused (Windows): {"play": "in_use", ...}
        "hotkey_errors": sts_app.keyboard_handler.hotkey_errors if sts_app else {},
        # Shortcuts held by the desktop (GNOME/KDE Wayland portal), changed there:
        # {"configurable": bool, "keys": {"play": ["Alt", "T"], ...}}, or null
        "desktop_shortcuts": (
            sts_app.keyboard_handler.desktop_shortcuts if sts_app else None
        ),
    }


@app.post("/configure_shortcuts")
def configure_shortcuts():
    """Open the desktop's own settings of the app's shortcuts (GNOME/KDE portal)."""
    if sts_app is None:
        raise HTTPException(status_code=503, detail="Application not running")
    try:
        sts_app.keyboard_handler.configure_desktop_shortcuts()
    except Exception as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"status": "opened"}


@app.post("/shutdown")
def shutdown():
    """Stop the daemon cleanly (listeners, playback and ducked volumes are released).

    The GUI uses it on Windows, where killing the process gives no chance to clean up.
    """
    if _server is None:
        raise HTTPException(status_code=503, detail="Server not running")
    logger.info("Shutdown requested through the API")
    _server.should_exit = True
    return {"status": "shutting_down"}


@app.post("/speak")
def speak(req: SpeakRequest):
    if not sts_app:
        raise HTTPException(status_code=500, detail="App not initialized")
    sts_app._on_text_selected(req.text)
    return {"status": "started"}


@app.post("/stop")
def stop():
    if sts_app:
        sts_app._on_stop_pressed()
    return {"status": "stopped"}


@app.post("/pause")
def pause():
    if sts_app:
        sts_app._on_pause_pressed()
    return {"status": "paused_or_resumed"}


@app.post("/ocr_capture")
def ocr_capture():
    if sts_app:
        sts_app._on_ocr_pressed()
    return {"status": "ocr_started"}


@app.get("/config")
def get_config():
    if sts_app:
        return sts_app.config.model_dump()
    return load_config().model_dump()


@app.post("/config")
def update_config(new_config: dict):
    config = AppConfig(**new_config)
    save_config(config)
    if sts_app:
        sts_app.reload_config(config)
    return {"status": "updated"}


@app.get("/audio_devices")
def get_audio_devices_endpoint():
    from select_to_speech.system_check import get_audio_devices

    try:
        return get_audio_devices()
    except Exception as e:
        logger.error(f"Error getting audio devices: {e}")
        return []


@app.get("/hardware")
def get_hardware_endpoint():
    from select_to_speech.system_check import get_hardware_info

    try:
        return get_hardware_info()
    except Exception as e:
        logger.error(f"Error getting hardware info: {e}")
        return {"cpu_model": "Unknown CPU", "total_threads": 1, "optimal_threads": 1}


# The state of voice downloads lives in voice_manager.downloads: a reading that
# finds its voice missing downloads it too, and the settings must see that.


# Engines whose models the app downloads (the Windows voices come with the system)
DOWNLOADABLE_ENGINES = ("kokoro", "piper", "supertonic")


def _piper_precision(precision: str | None) -> str:
    from select_to_speech.voice_manager import DEFAULT_PIPER_PRECISION, PIPER_PRECISIONS

    if precision in PIPER_PRECISIONS:
        return precision
    if sts_app:
        return sts_app.config.voice.piper_precision
    return DEFAULT_PIPER_PRECISION


def run_download_thread(
    model_id: str, force: bool, engine: str = "kokoro", precision: str | None = None
):
    from select_to_speech.voice_manager import (
        download_kokoro,
        download_piper,
        download_supertonic,
        downloads,
    )

    success, error = False, None
    try:
        if engine == "piper":
            success = download_piper(model_id, precision or "int8", force=force)
        elif engine == "supertonic":
            success = download_supertonic(model_id, force=force)
        else:
            success = download_kokoro(model_id=model_id, force=force)
    except Exception as e:
        error = str(e)
    # Also when nothing had to be downloaded, or the model id was refused before
    # any download began: the state claimed by start_download must end
    downloads.finish(success, error)


@app.post("/download_model")
def start_download(
    model_id: str = "kokoro-multi-lang-v1_0",
    force: bool = True,
    engine: str = "kokoro",
    precision: str | None = None,
):
    if engine not in DOWNLOADABLE_ENGINES:
        raise HTTPException(status_code=400, detail=f"Unknown engine '{engine}'")

    from select_to_speech.voice_manager import (
        SUPERTONIC_MODEL_ID,
        downloads,
        parse_voice_ref,
        resolve_piper_precision,
    )

    if downloads.snapshot()["status"] == "downloading":
        return {"status": "already_downloading"}

    if engine == "piper":
        model_id, _ = parse_voice_ref(model_id)
        precision = resolve_piper_precision(model_id, _piper_precision(precision))
    else:
        precision = None
        if engine == "supertonic":
            # One model: the caller need not know its id
            model_id = SUPERTONIC_MODEL_ID

    # A forced download replaces the files on disk: unload them first, since Windows
    # cannot delete model files that are still mapped by a loaded model
    if force and sts_app:
        sts_app.tts_engine.release_model(engine, model_id, precision)

    # Claimed before the thread starts so an immediate /download_status poll sees it
    if not downloads.try_begin(engine, model_id, precision):
        return {"status": "already_downloading"}
    threading.Thread(
        target=run_download_thread,
        args=(model_id, force, engine, precision),
        daemon=True,
    ).start()
    return {"status": "started"}


@app.get("/download_status")
def get_download_status():
    """The voice download running or last finished, also when a reading started it."""
    from select_to_speech.voice_manager import downloads

    return downloads.snapshot()


@app.get("/engines")
def get_engines():
    from select_to_speech.voice_manager import DEFAULT_PIPER_PRECISION, PIPER_PRECISIONS

    engines = [
        {"id": "kokoro", "name": "Kokoro"},
        {
            "id": "piper",
            "name": "Piper",
            "precisions": list(PIPER_PRECISIONS),
            "default_precision": DEFAULT_PIPER_PRECISION,
        },
        {"id": "supertonic", "name": "Supertonic"},
    ]
    if sys.platform == "win32":
        # Voices installed in Windows: nothing to download, so no model management
        engines.insert(0, {"id": "windows", "name": "Windows", "downloadable": False})
    return engines


@app.get("/voices")
def get_voices(engine: str = "kokoro", precision: str | None = None):
    """Voices per language for an engine; languages without voices are omitted.

    Shape: ``{lang: [{"id", "name", "quality", "precision", "size_bytes", "installed", "speakers"}]}``.
    Kokoro and Supertonic voices are speakers of one model, so their size/installed
    fields are null.
    """
    if engine == "supertonic":
        from select_to_speech.voice_manager import (
            SUPERTONIC_LANGUAGES,
            SUPERTONIC_VOICES,
        )

        voices = [
            {
                "id": v,
                "name": v,
                "quality": None,
                "precision": None,
                "size_bytes": None,
                "installed": None,
                "speakers": [],
            }
            for v in SUPERTONIC_VOICES
        ]
        # Every voice speaks every language
        return {lang: voices for lang in SUPERTONIC_LANGUAGES}

    if engine == "windows":
        if sys.platform != "win32":
            return {}
        from select_to_speech.windows.sapi_engine import voices_by_language

        return {
            lang: [
                {
                    "id": v.id,
                    "name": v.name,
                    "quality": None,
                    "precision": None,
                    "size_bytes": None,
                    "installed": True,
                    "speakers": [],
                }
                for v in voices
            ]
            for lang, voices in voices_by_language().items()
        }

    if engine == "piper":
        from select_to_speech.voice_manager import get_piper_languages, get_piper_voices

        precision = _piper_precision(precision)
        return {
            lang: get_piper_voices(lang, precision) for lang in get_piper_languages()
        }

    from select_to_speech.tts_engine import kokoro_languages, get_kokoro_voices

    return {
        lang: [
            {
                "id": v,
                "name": v,
                "quality": None,
                "precision": None,
                "size_bytes": None,
                "installed": None,
                "speakers": [],
            }
            for v in get_kokoro_voices(lang)
        ]
        for lang in kokoro_languages()
    }


@app.get("/ocr_languages")
def get_ocr_languages():
    if sts_app:
        return sorted(sts_app.ocr_engine.get_available_languages())
    return []


@app.get("/ocr_status")
def get_ocr_status():
    """Whether Tesseract is installed, and which language packs it has."""
    if sts_app:
        engine = sts_app.ocr_engine
        installed = engine.is_available()
        langs = sorted(engine.get_available_languages()) if installed else []
        return {"installed": installed, "languages": langs}
    return {"installed": False, "languages": []}


@app.get("/model_installed")
def get_model_installed(
    model_id: str = "kokoro-multi-lang-v1_0",
    engine: str = "kokoro",
    precision: str | None = None,
):
    from select_to_speech.voice_manager import (
        is_kokoro_installed,
        is_piper_installed,
        is_supertonic_installed,
        parse_voice_ref,
    )

    if engine == "supertonic":
        return {"installed": is_supertonic_installed()}
    if engine == "windows":
        if sys.platform != "win32":
            return {"installed": False}
        from select_to_speech.windows.sapi_engine import installed_voices

        return {"installed": bool(installed_voices())}
    if engine == "piper":
        key, _ = parse_voice_ref(model_id)
        return {"installed": is_piper_installed(key, _piper_precision(precision))}
    return {"installed": is_kokoro_installed(model_id)}


@app.get("/available_models")
def get_available_models():
    from select_to_speech.voice_manager import KOKORO_MODELS, is_kokoro_installed
    from select_to_speech.tts_engine import kokoro_languages

    supported_langs = kokoro_languages()
    return [
        {
            "id": mid,
            "name": info["name"],
            "size_mb": info["size_mb"],
            "installed": is_kokoro_installed(mid),
            "supported_languages": supported_langs,
        }
        for mid, info in KOKORO_MODELS.items()
    ]


@app.get("/installed_models")
def get_installed_models():
    """Downloaded Kokoro and Supertonic models and Piper voices, with disk usage and
    whether they are in use."""
    from select_to_speech.voice_manager import (
        SUPERTONIC_MODEL_ID,
        list_installed_models,
        parse_voice_ref,
    )

    in_use: set[tuple[str, str, str | None]] = set()
    if sts_app:
        voice = sts_app.config.voice
        in_use.add(("kokoro", voice.model, None))
        if voice.engine == "supertonic":
            in_use.add(("supertonic", SUPERTONIC_MODEL_ID, None))
        for ref in voice.piper_language_models.values():
            if ref:
                in_use.add(("piper", parse_voice_ref(ref)[0], voice.piper_precision))
    models = list_installed_models()
    for m in models:
        m["in_use"] = (m["engine"], m["id"], m["precision"]) in in_use
    return models


@app.delete("/installed_models")
def delete_installed_model(engine: str, model_id: str, precision: str | None = None):
    from select_to_speech.voice_manager import (
        delete_kokoro,
        delete_piper,
        delete_supertonic,
        downloads,
    )

    if downloads.is_downloading(engine, model_id):
        raise HTTPException(status_code=409, detail="This model is being downloaded")
    if engine not in DOWNLOADABLE_ENGINES:
        raise HTTPException(status_code=400, detail=f"Unknown engine '{engine}'")
    if engine == "piper":
        precision = _piper_precision(precision)
    # Unload first: Windows refuses to delete model files that are still mapped
    if sts_app:
        sts_app.tts_engine.release_model(engine, model_id, precision)
    if engine == "piper":
        deleted = delete_piper(model_id, precision)
    elif engine == "supertonic":
        deleted = delete_supertonic(model_id)
    else:
        deleted = delete_kokoro(model_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Model not installed")
    return {"status": "deleted"}


# Punctuation download state variables
punct_download_status = "idle"
punct_download_progress = 0
punct_download_error = None


def run_punct_download_thread():
    global punct_download_status, punct_download_progress, punct_download_error
    punct_download_status = "downloading"
    punct_download_progress = 0
    punct_download_error = None

    from select_to_speech.punctuation_engine import download_punct_model

    def progress_cb(downloaded: int, total: int):
        global punct_download_progress
        punct_download_progress = int((downloaded / total) * 100) if total > 0 else 0

    try:
        success = download_punct_model(force=True, progress_cb=progress_cb)
        if success:
            punct_download_status = "success"
            punct_download_progress = 100
        else:
            punct_download_status = "failed"
            punct_download_error = "Failed to download punctuation model."
    except Exception as e:
        punct_download_status = "failed"
        punct_download_error = str(e)


@app.get("/punctuation_status")
def get_punctuation_status():
    from select_to_speech.punctuation_engine import (
        is_punct_model_installed,
        PUNCT_MODEL_INFO,
    )

    return {
        "installed": is_punct_model_installed(),
        "model_name": PUNCT_MODEL_INFO["name"],
        "supported_languages": PUNCT_MODEL_INFO["supported_languages"],
        "download_status": punct_download_status,
        "download_progress": punct_download_progress,
        "download_error": punct_download_error,
    }


@app.post("/download_punctuation")
def start_punctuation_download():
    if punct_download_status == "downloading":
        return {"status": "already_downloading"}

    threading.Thread(target=run_punct_download_thread, daemon=True).start()
    return {"status": "started"}


def is_server_running(socket_path: str) -> bool:
    """Check if a backend server instance is already running and responding."""
    if not os.path.exists(socket_path):
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(1.0)
        sock.connect(socket_path)
        sock.sendall(
            b"GET /status HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
        )
        response = sock.recv(1024)
        return bool(b"200 OK" in response or b"status" in response)
    except OSError:
        return False
    finally:
        sock.close()


def _write_ipc_info(info_path: Path, info: dict) -> None:
    """Publish the connection details atomically, so the GUI never reads a partial file."""
    tmp_path = info_path.with_name(info_path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(info, f)
    # Windows refuses to replace a file that another process has open (the GUI
    # reading it, an antivirus scanning it): that lasts moments, so try again
    for attempt in range(20):
        try:
            os.replace(tmp_path, info_path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def is_tcp_server_running(info_path: Path) -> bool:
    """Check if the instance that published ``info_path`` is still answering."""
    info = read_ipc_info(info_path)
    if info is None:
        return False
    host = info.get("host") or TCP_HOST
    port = info["port"]
    try:
        sock = socket.create_connection((host, port), timeout=1.0)
    except OSError:
        return False
    try:
        sock.settimeout(1.0)
        sock.sendall(
            (
                f"GET /status HTTP/1.1\r\nHost: {host}:{port}\r\n"
                f"{TOKEN_HEADER}: {info['token']}\r\nConnection: close\r\n\r\n"
            ).encode("latin-1")
        )
        # Another program may have taken the port since: only our 200 counts
        return sock.recv(1024).startswith(b"HTTP/1.1 200")
    except (OSError, UnicodeError):
        return False
    finally:
        sock.close()


# Kept referenced for the life of the process: closing the handle releases the mutex
_instance_mutex = None


def _another_instance_holds_mutex() -> bool:
    """Take the per-session daemon mutex on Windows; True if another daemon has it.

    The status probe alone leaves a window in which two daemons started together
    both see nobody answering and both register the hotkeys.
    """
    global _instance_mutex
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_wchar_p,
        ]
        handle = kernel32.CreateMutexW(None, False, "Local\\select-to-speech-daemon")
        if not handle:
            return False
        _instance_mutex = handle
        return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    except (AttributeError, OSError) as e:
        logger.debug(f"Could not create the single-instance mutex: {e}")
        return False


def _serve(server: uvicorn.Server, sockets: Optional[list[socket.socket]] = None):
    """Run the server until it is asked to exit (signal or POST /shutdown)."""
    global _server

    original_sigterm = signal.getsignal(signal.SIGTERM)

    def _handle_sigterm(signum, frame):
        logger.info("Received SIGTERM, initiating graceful shutdown...")
        server.should_exit = True
        if callable(original_sigterm) and original_sigterm not in (
            signal.SIG_DFL,
            signal.SIG_IGN,
        ):
            original_sigterm(signum, frame)

    signal.signal(signal.SIGTERM, _handle_sigterm)

    _server = server
    try:
        server.run(sockets=sockets)
    finally:
        _server = None


def _run_uds_server() -> int:
    socket_path = str(get_state_dir() / IPC_SOCKET_NAME)

    if is_server_running(socket_path):
        logger.info(
            "Select-to-Speech backend server is already running. Exiting cleanly."
        )
        return 0

    with contextlib.suppress(OSError):
        os.remove(socket_path)

    logger.info(f"Starting API server on UDS: {socket_path}")
    _serve(uvicorn.Server(uvicorn.Config(app, uds=socket_path)))
    return 0


def _run_tcp_server() -> int:
    global _tcp_auth

    info_path = get_state_dir() / IPC_INFO_NAME
    if is_tcp_server_running(info_path) or _another_instance_holds_mutex():
        logger.info(
            "Select-to-Speech backend server is already running. Exiting cleanly."
        )
        return 0

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # Windows otherwise lets another process bind the same port over ours
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
        sock.bind((TCP_HOST, 0))
        # Listen before publishing the port: early GUI requests wait in the backlog
        sock.listen()
        port = sock.getsockname()[1]

        token = secrets.token_urlsafe(32)
        _tcp_auth = _TcpAuth(
            token, frozenset({f"{TCP_HOST}:{port}", f"localhost:{port}"})
        )
        _write_ipc_info(
            info_path,
            {"host": TCP_HOST, "port": port, "token": token, "pid": os.getpid()},
        )

        logger.info(f"Starting API server on {TCP_HOST}:{port}")
        try:
            _serve(
                uvicorn.Server(uvicorn.Config(app, host=TCP_HOST, port=port)),
                sockets=[sock],
            )
        finally:
            # Leave the file alone if a newer instance has already replaced it
            info = read_ipc_info(info_path)
            if info is not None and info.get("token") == token:
                with contextlib.suppress(OSError):
                    os.remove(info_path)
    finally:
        _tcp_auth = None
        sock.close()
    return 0


def run_server() -> int:
    if sys.platform == "win32":
        return _run_tcp_server()
    return _run_uds_server()
