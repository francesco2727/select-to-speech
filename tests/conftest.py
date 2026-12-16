"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def _isolated_user_dirs(tmp_path_factory, monkeypatch):
    """Keep tests out of the user's real configuration, data and log directories.

    The app derives them from the home directory (``HOME`` on Linux, ``USERPROFILE``
    on Windows) and, on Windows, from ``LOCALAPPDATA``.

    The folders where Windows programs are installed point to an empty directory
    too, so that a test never finds a program of the machine it runs on (Tesseract
    is looked up there when it is not on ``PATH``).
    """
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    programs = tmp_path_factory.mktemp("programs")
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "ProgramData"):
        monkeypatch.setenv(var, str(programs))


@pytest.fixture(autouse=True)
def _no_wayland_session(monkeypatch):
    """Keep tests away from the compositor of the machine they run on: without
    ``WAYLAND_DISPLAY`` nothing connects to it or shows a selection overlay. A test
    that needs a session sets the variable itself."""
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)


@pytest.fixture(autouse=True)
def _neutral_desktop_session(monkeypatch):
    """Defaults that follow the session (voice and OCR language, the reading
    shortcut on GNOME) must not depend on the machine running the tests: no
    desktop, no locale. A test that needs one sets the variables itself."""
    for var in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "LC_ALL", "LC_MESSAGES", "LANG"):
        monkeypatch.delenv(var, raising=False)
