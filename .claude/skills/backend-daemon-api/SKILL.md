---
name: backend-daemon-api
description: Load this skill when modifying the FastAPI IPC daemon (api/server.py), application configuration schema (config.py), core orchestration (SelectToSpeechApp in main.py), desktop integration (selection_listener.py, keyboard_handler.py, screen_capture.py, ocr_engine.py), or system diagnostics (system_check.py).
---

# Backend Daemon, FastAPI IPC, Configuration, and Desktop Integration

Scope: FastAPI server over a Unix Domain Socket on Linux and loopback TCP on Windows (`src/select_to_speech/api/server.py`), Pydantic configuration (`src/select_to_speech/config.py`), core lifecycle (`SelectToSpeechApp` in `src/select_to_speech/main.py`), selection & hotkeys (`selection_listener.py`, `keyboard_handler.py`, `windows/`), OCR capture (`screen_capture.py`, `ocr_engine.py`), and diagnostics (`system_check.py`).

## 1. FastAPI Daemon & IPC (`api/server.py`)

- **Socket Path (Linux)**: `~/.local/state/select-to-speech/ipc.sock`. Windows uses TCP instead, see section 4.
- **Signals**: the daemon must not ignore `SIGTERM`; it has to shut down cleanly when terminated (covered by `tests/test_main.py`).
- **Single-Instance Guard**: `run_server()` probes `is_server_running(socket_path)` (`GET /status`) before binding; if an instance is already responsive, it exits cleanly (`return 0`), otherwise it unlinks any stale socket file.
- **Core Endpoints**:
  - `GET /status`: health & playback state (`{"status": "ok", "playing": bool, "hotkey_errors": {action: reason}}`).
  - `POST /speak`, `POST /stop`, `POST /pause`, `POST /ocr_capture`: playback and OCR actions.
  - `GET /config`, `POST /config`: read/write `AppConfig` and trigger live hot-reload via `sts_app.reload_config(config)`.
  - `POST /shutdown`: clean exit (sets `server.should_exit`).
  - `GET /engines` (lists `windows` first, on Windows only), `GET /audio_devices`, `GET /hardware`, `GET /voices`, `GET /ocr_languages`, `GET /available_models`, `GET /model_installed`.
  - `POST /download_model`, `GET /download_status`, `POST /download_punctuation`, `GET /punctuation_status`: background model download state machines.
- **UI Contract**: Whenever you change or add an endpoint or payload field in `api/server.py`, check if `src/ui/lib/main.dart` consumes it (load the `flutter-material3` skill if modifying `src/ui/`).

## 2. Adding or Modifying Configuration Options (`config.py`)

Configuration is persisted at `get_config_dir()/config.yaml` (`~/.config/select-to-speech/` on Linux) and validated via Pydantic (`AppConfig`, `VoiceConfig`, `AudioConfig`, `KeyboardConfig`, `OcrConfig`).

When introducing or renaming a setting, follow this checklist:
1. **Schema**: Add the field with sensible defaults and validation constraints (`Field(...)`) in `src/select_to_speech/config.py`. A default that differs per platform uses `default_factory=_platform_default(linux, windows)` (as `voice.engine` does: `kokoro` / `windows`); tests must then name the value they need instead of relying on the default.
2. **Migration**: If renaming or replacing legacy values, update `_migrate_config_dict()` in `config.py` so existing user `config.yaml` files load cleanly. A value valid on one platform only must be mapped there too (`engine: windows` becomes `kokoro` off Windows).
3. **Hot-Reload**: Ensure `SelectToSpeechApp.reload_config()` in `src/select_to_speech/main.py` applies the updated setting to live components (`tts_engine`, `audio_player`, `ducker`, `punctuation_engine`, `keyboard_handler`) without requiring a daemon restart.
4. **Tests**: Add or update tests in `tests/test_config.py` and `tests/test_server.py`, then run `uv run pytest`.

## 3. Desktop Integration & System Diagnostics

- **Selection & Clipboard (`selection_listener.py`)**:
  - Uses `wl-paste` on Wayland (with X11/primary selection fallbacks) to monitor text selection without stealing focus.
- **Global Shortcuts (`keyboard_handler.py`)**:
  - Combines a modifier (`alt`, `ctrl`, `shift`) with action keys (`trigger_key`, `pause_key`, `stop_key`, `ocr_key`). Debounced in `main.py` via `_shortcut_lock`. Default shortcuts are the same on every platform (Alt+Esc/R/W/S).
- **Screen Capture & OCR (`screen_capture.py`, `ocr_engine.py`)**:
  - Captures screen regions with the app's own overlay, never with an external screenshot program: `linux_capture.py` on Linux (photographs from KWin via `kwin_screenshot.py` on KDE Plasma, from `wlr-screencopy` via `wayland/screencopy.py` on wlroots; overlay in `wayland/overlay.py` over the hand-written Wayland client `wayland/client.py`), `windows/capture.py` on Windows. Text is extracted with Tesseract (`ocr.language`, e.g., `ita+eng`).
- **System Check (`system_check.py`)**:
  - Provides `main_check()`, `main_audio_devices()`, `get_audio_devices()`, and `get_hardware_info()`. If you add a new external binary requirement (e.g., a Wayland tool or library), register it in `system_check.py` and update `README.md`.

## 4. Windows

The daemon runs on Windows 10/11. Linux behaviour must not change: `selection_listener.create_selection_listener()`, `KeyboardHandler.start()`, `tts_engine_class()`, `AudioDucker` and `run_server()` are the only places that pick a platform, with `sys.platform == "win32"`.

- **Paths**: never build `~/.config`, `~/.local/...` or `/tmp` paths by hand; use `get_config_dir()`, `get_data_dir()`, `get_state_dir()`, `get_log_dir()` from `config.py` (XDG layout on Linux, `%LOCALAPPDATA%\select-to-speech\{config,data,state}` on Windows, log in `state\app.log`).
- **Transport**: `run_server()` binds `127.0.0.1` on a free port, creates a random token and publishes `{host, port, token, pid}` in `state\ipc.json`, removed on exit. `_TcpAuthMiddleware` rejects (403) any request without the `X-STS-Token` header or with a foreign `Host`; it is inert over the Unix socket. Never serve the API on TCP without it, and never log the token. A named mutex guards the single instance.
- **Shutdown**: `POST /shutdown` is the clean exit on Windows, where a killed process cannot clean up (ducked volumes would stay low).
- **`windows/` modules**: `hotkeys.py` (`RegisterHotKey` on a dedicated message-loop thread), `clipboard.py` (save/restore of every memory format), `input.py` (`SendInput`), `selection.py` (`WindowsSelectionListener`), `ducking.py`, `sapi_engine.py` (see the `tts-audio-pipeline` skill for the last two). Plain `ctypes`/`comtypes`, imported lazily. Each takes its Win32/COM layer as a constructor argument so tests run on Linux with fakes (`tests/test_windows_*.py`).
- **Shortcuts**: a registered hotkey is taken away from every application and belongs to the thread that registered it.
  - Refused ones end up in `KeyboardHandler.hotkey_errors` and `GET /status`.
  - Pause and stop are registered only during a reading, so that Alt+W/Alt+S reach the application in front the rest of the time: `SelectToSpeechApp._set_reading()` calls `KeyboardHandler.set_playback_active()`. Anything that starts speech must go through `_on_text_selected`/`_read_text`, or those shortcuts will not work.
  - Alt+Esc works because the app holds it; unregistered, Windows uses it to send the window to the back.
- **Selected text**: there is no primary selection. `WindowsSelectionListener` saves the clipboard, waits for the shortcut's modifiers to be released, sends the copy shortcut, reads the text and restores the clipboard.
  - Consoles (`CONSOLE_WINDOW_CLASSES`) get Ctrl+Insert: Ctrl+C with nothing selected would interrupt the running program.
  - Do not inject any other key before the copy: a key press clears the selection in Windows Terminal. The do-nothing key that keeps Alt from opening a menu is sent only when Alt/Win is held without Ctrl and no console is in front (`Keyboard._needs_menu_mask`).
  - Known limit: terminal programs that capture the mouse (vim, tmux, Claude Code) draw their own selection, so the terminal has nothing to copy; Shift+drag selects through the terminal.
- **OCR**: `ScreenCapture.capture_region()` delegates to `windows/capture.py`, which photographs every monitor (Pillow), shows the photograph dimmed in its own topmost window and cuts out the rectangle the user drags; no clipboard, no Snipping Tool. `Selection` holds the drag logic (pure, tested on Linux); `_Win32` is the window, whose thread is switched to per-monitor DPI awareness so that mouse positions are physical pixels like the photograph. Esc (also held as a hotkey while the overlay is open), the right button, losing the foreground, a display change and a 60 s timeout cancel. The window and its message loop live on the OCR thread that calls `capture_region()`. Always run Tesseract through `ocr_engine.run_tesseract()` / `find_tesseract()`: on Windows it is usually not on `PATH`, its output must be decoded as UTF-8, and it must not open a console window.
- **Not there yet**: the Flutter runner, Nuitka build and installer.
