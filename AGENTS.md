# AI Agent Guidelines for Select-to-Speech

Welcome! If you are an AI agent working on this project, please read this guide to orient yourself and follow the established conventions.

## Project Overview

**Select-to-Speech** is a text-to-speech application that reads selected text aloud using a keyboard shortcut; it also reads a region of the screen through OCR and the paragraph under the mouse pointer. It is Wayland-native on Linux, and runs on Windows 10/11 as well, where it ships as a per-user installer. It supports automatic language detection and speaks offline with the Kokoro, Piper or Supertonic ONNX engines, or on Windows with the voices installed in the system.

### Architecture
The project is split into two main components:
1. **Backend / Daemon (Python)**:
   - Located in the `src/select_to_speech/` directory (tests in `tests/`).
   - Built with Python 3.12+ and managed via `uv` (`uv run pytest`).
   - Uses FastAPI for IPC with the GUI: over a Unix Domain Socket on Linux, over loopback TCP with a per-run token on Windows.
   - Responsible for global shortcuts (XDG GlobalShortcuts portal on GNOME/KDE Wayland, pynput elsewhere on Linux, `RegisterHotKey` on Windows), selected-text capture, screen capture with the app's own overlay and OCR (Tesseract), reading under the pointer, language detection, TTS synthesis (Sherpa-ONNX Kokoro/Piper/Supertonic, Windows voices; the phonemes for Kokoro and Piper come from espeak-ng in `phonemizer.py`, sherpa-onnx 2.x has none), and audio playback.
   - Everything Windows-specific lives in the `src/select_to_speech/windows/` subpackage; the hand-written Wayland client and overlay live in `src/select_to_speech/wayland/`, the KDE Plasma (KWin) integration in `kwin_*.py` / `kde_pointer.py`. D-Bus is spoken with `jeepney` (no `dbus-python`).
   - No external screenshot program (Spectacle, grim, slurp, Snipping Tool) is started: do not reintroduce one.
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
   - Behaviour that depends on Windows itself (shortcuts, clipboard, audio sessions, voices, UI Automation) is only proven by trying it on a real Windows machine: say so when you could not.

4. **Linux desktops**:
   Several features depend on the desktop, detected at run time: the shortcut portal (GNOME 48+, Plasma 5.27+ on Wayland), screen capture (KWin on Plasma, `wlr-screencopy` on wlroots compositors), reading under the pointer (KDE Plasma 6 on Wayland only). Where a feature cannot work, the app says so aloud (`_speak_notice` in `main.py`) and in `--check`; it never fails silently or falls back to an external tool. Desktop-dependent code takes its D-Bus/Wayland layer as an argument so tests run with fakes (`tests/wayland_fakes.py`). Like Windows, behaviour on a real desktop (portal dialogs, overlay, KWin scripts) is only proven by trying it there: say which desktops you could not try.
