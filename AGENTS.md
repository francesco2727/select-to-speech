# AI Agent Guidelines for Select-to-Speech

Welcome! If you are an AI agent working on this project, please read this guide to orient yourself and follow the established conventions.

## Project Overview

**Select-to-Speech** is a text-to-speech application that reads selected text aloud using a keyboard shortcut. It is Wayland-native on Linux, and runs on Windows 10/11 as well, where it ships as a per-user installer. It supports automatic language detection and speaks offline with the Kokoro or Piper ONNX engines, or on Windows with the voices installed in the system.

### Architecture
The project is split into two main components:
1. **Backend / Daemon (Python)**:
   - Located in the `src/select_to_speech/` directory (tests in `tests/`).
   - Built with Python 3.12+ and managed via `uv` (`uv run pytest`).
   - Uses FastAPI for IPC with the GUI: over a Unix Domain Socket on Linux, over loopback TCP with a per-run token on Windows.
   - Responsible for hotkey listening, clipboard/OCR capture, language detection, TTS synthesis (Sherpa-ONNX Kokoro/Piper, Windows voices), and audio playback.
   - Everything Windows-specific lives in the `src/select_to_speech/windows/` subpackage.
   - Built with Nuitka (`--standalone`) and shipped as native packages on Linux (`packaging/`) and as an Inno Setup installer on Windows (`packaging/windows/`).

2. **Frontend / GUI (Flutter)**:
   - Located in the `src/ui/` directory.
   - Written in Dart/Flutter (Material 3).
   - Acts as the settings interface and system tray application.

### Dependency Management
- Python dependencies are managed with `uv` (`pyproject.toml` and `uv.lock`). Never modify `.venv` manually.
- Flutter dependencies are managed with `src/ui/pubspec.yaml`.

## Mandatory Global Rules

1. **Changelog Updates**:
   Whenever you add a new feature, make significant modifications, or fix a bug, you **MUST** update `CHANGELOG.md` in the root of the project under `[Unreleased]` (or the current draft version section), categorized under `### Added`, `### Changed`, `### Fixed`, etc.

2. **Documentation**:
   Keep `README.md` and inline documentation updated if you change system requirements, setup scripts (`install.sh`, `install-local.sh`), or default configurations.

3. **Linux and Windows**:
   The Windows port must not change how the app behaves on Linux.
   - Put Windows code in `src/select_to_speech/windows/` and reach it through a branch on `sys.platform == "win32"` (`Platform.isWindows` in Dart), importing it lazily. Linux-only and Windows-only dependencies carry a platform marker in `pyproject.toml`.
   - Never build `~/.config`, `~/.local/...` or `/tmp` paths by hand: use `get_config_dir()`, `get_data_dir()`, `get_state_dir()` and `get_log_dir()` from `config.py` (XDG layout on Linux, `%LOCALAPPDATA%\select-to-speech\{config,data,state}` on Windows).
   - Windows modules take their Win32/COM layer as a constructor argument, so that their tests (`tests/test_windows_*.py`) run on Linux with fakes. `uv run pytest` must pass on both platforms: a test that depends on the platform pins it with `monkeypatch` or is skipped with `skipif`, and states the engine or shortcuts it needs instead of relying on a default.
   - Tests never touch the user's real configuration, data or logs (`tests/conftest.py` redirects them).
   - Behaviour that depends on Windows itself (shortcuts, clipboard, audio sessions, voices) is only proven by trying it on a real Windows machine: say so when you could not.
