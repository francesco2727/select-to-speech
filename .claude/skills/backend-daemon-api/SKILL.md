---
name: backend-daemon-api
description: Load this skill when modifying the FastAPI IPC daemon (api/server.py), application configuration schema (config.py), core orchestration (SelectToSpeechApp in main.py), desktop integration (selection_listener.py, keyboard_handler.py, screen_capture.py, ocr_engine.py), or system diagnostics (system_check.py).
---

# Backend Daemon, FastAPI IPC, Configuration, and Desktop Integration

Scope: FastAPI server over Unix Domain Socket (`src/select_to_speech/api/server.py`), Pydantic configuration (`src/select_to_speech/config.py`), core lifecycle (`SelectToSpeechApp` in `src/select_to_speech/main.py`), Wayland/X11 selection & hotkeys (`selection_listener.py`, `keyboard_handler.py`), OCR capture (`screen_capture.py`, `ocr_engine.py`), and diagnostics (`system_check.py`).

## 1. FastAPI Daemon & Unix Domain Socket IPC (`api/server.py`)

- **Socket Path**: `~/.local/state/select-to-speech/ipc.sock`.
- **Windows Transport**: no Unix socket there. `run_server()` binds `127.0.0.1` on a free port, creates a random token and publishes `{host, port, token, pid}` in `%LOCALAPPDATA%\select-to-speech\state\ipc.json`. `_TcpAuthMiddleware` rejects (403) any request without the `X-STS-Token` header or with a foreign `Host`; it is inert over the Unix socket. Never serve the API on TCP without it, and never log the token.
- **Paths**: never build `~/.config`, `~/.local/...` or `/tmp` paths by hand; use `get_config_dir()`, `get_data_dir()`, `get_state_dir()`, `get_log_dir()` from `config.py` (XDG layout on Linux, `%LOCALAPPDATA%\select-to-speech\{config,data,state}` on Windows). Platform branches use `sys.platform == "win32"`.
- **Shutdown**: `POST /shutdown` sets `server.should_exit`; it is the clean exit on Windows, where a killed process cannot clean up.
- **Signals**: the daemon must not ignore `SIGTERM`; it has to shut down cleanly when terminated (covered by `tests/test_main.py`).
- **Single-Instance Guard**: `run_server()` probes `is_server_running(socket_path)` (`GET /status`) before binding; if an instance is already responsive, it exits cleanly (`return 0`), otherwise it unlinks any stale socket file.
- **Core Endpoints**:
  - `GET /status`: health & playback state (`{"status": "ok", "playing": bool}`).
  - `POST /speak`, `POST /stop`, `POST /pause`, `POST /ocr_capture`: playback and OCR actions.
  - `GET /config`, `POST /config`: read/write `AppConfig` and trigger live hot-reload via `sts_app.reload_config(config)`.
  - `GET /audio_devices`, `GET /hardware`, `GET /voices`, `GET /ocr_languages`, `GET /available_models`, `GET /model_installed`.
  - `POST /download_model`, `GET /download_status`, `POST /download_punctuation`, `GET /punctuation_status`: background model download state machines.
- **UI Contract**: Whenever you change or add an endpoint or payload field in `api/server.py`, check if `src/ui/lib/main.dart` consumes it (load the `flutter-material3` skill if modifying `src/ui/`).

## 2. Adding or Modifying Configuration Options (`config.py`)

Configuration is persisted at `~/.config/select-to-speech/config.yaml` and validated via Pydantic (`AppConfig`, `VoiceConfig`, `AudioConfig`, `KeyboardConfig`, `OcrConfig`).

When introducing or renaming a setting, follow this checklist:
1. **Schema**: Add the field with sensible defaults and validation constraints (`Field(...)`) in `src/select_to_speech/config.py`.
2. **Migration**: If renaming or replacing legacy values, update `_migrate_config_dict()` in `config.py` so existing user `config.yaml` files load cleanly.
3. **Hot-Reload**: Ensure `SelectToSpeechApp.reload_config()` in `src/select_to_speech/main.py` applies the updated setting to live components (`tts_engine`, `audio_player`, `ducker`, `punctuation_engine`, `keyboard_handler`) without requiring a daemon restart.
4. **Tests**: Add or update tests in `tests/test_config.py` and `tests/test_server.py`, then run `uv run pytest`.

## 3. Desktop Integration & System Diagnostics

- **Selection & Clipboard (`selection_listener.py`)**:
  - Uses `wl-paste` on Wayland (with X11/primary selection fallbacks) to monitor text selection without stealing focus.
- **Global Shortcuts (`keyboard_handler.py`)**:
  - Combines a modifier (`alt`, `ctrl`, `shift`) with action keys (`trigger_key`, `pause_key`, `stop_key`, `ocr_key`). Debounced in `main.py` via `_shortcut_lock`. On Windows a registered shortcut is taken away from every application, so pause and stop are registered only during a reading: `SelectToSpeechApp._set_reading()` calls `KeyboardHandler.set_playback_active()`; anything that starts speech must go through `_on_text_selected`/`_read_text` or those shortcuts will not work.
- **Screen Capture & OCR (`screen_capture.py`, `ocr_engine.py`)**:
  - Captures screen regions via desktop portals / Wayland screenshot utilities and extracts text using Tesseract (`ocr.language`, e.g., `ita+eng`).
- **Windows Backends (`windows/`)**: `hotkeys.py` (`RegisterHotKey` on a dedicated message-loop thread; refused shortcuts end up in `KeyboardHandler.hotkey_errors` and `GET /status`), `clipboard.py` (ctypes clipboard with save/restore of every memory format), `input.py` (`SendInput`), `selection.py` (`WindowsSelectionListener`: copy shortcut + clipboard read + restore). They are plain `ctypes`, imported lazily and only on `win32`; each takes its Win32 layer as a constructor argument so tests run on Linux with fakes (`tests/test_windows_*.py`). Keep `selection_listener.create_selection_listener()` and `KeyboardHandler.start()` as the only places that pick a platform.
- **System Check (`system_check.py`)**:
  - Provides `main_check()`, `main_audio_devices()`, `get_audio_devices()`, and `get_hardware_info()`. If you add a new external binary requirement (e.g., a Wayland tool or library), register it in `system_check.py` and update `README.md`.
