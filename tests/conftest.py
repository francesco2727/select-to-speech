"""Shared test setup."""

import pytest


@pytest.fixture(autouse=True)
def _isolated_user_dirs(tmp_path_factory, monkeypatch):
    """Keep tests out of the user's real configuration, data and log directories.

    The app derives them from the home directory (``HOME`` on Linux, ``USERPROFILE``
    on Windows) and, on Windows, from ``LOCALAPPDATA``.
    """
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
