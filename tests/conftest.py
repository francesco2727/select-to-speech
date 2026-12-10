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
