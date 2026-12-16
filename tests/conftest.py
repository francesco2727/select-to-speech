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


class FakeEspeak:
    """espeak-ng for tests: the "phonemes" of a text are the text itself, one
    clause per sentence. Records the voices it was asked for."""

    def __init__(self, voices=None):
        self.voices = voices  # None: every voice exists
        self.selected = []

    def set_voice(self, voice):
        if self.voices is not None and voice not in self.voices:
            return False
        self.selected.append(voice)
        return True

    def clauses(self, text):
        import re

        return [
            (part.rstrip(".!?,;: "), part)
            for part in re.split(r"(?<=[.!?,;:])\s+", text)
            if part.strip()
        ]


@pytest.fixture(autouse=True)
def fake_espeak(monkeypatch):
    """The engines phonemize with a fake espeak-ng: a test of the Sherpa engines
    must not depend on the espeak-ng data of the machine. A test of the real
    library builds its own ``EspeakPhonemizer``."""
    from select_to_speech import phonemizer

    from select_to_speech import system_check

    fake = FakeEspeak()
    monkeypatch.setattr(phonemizer, "_shared", phonemizer.EspeakPhonemizer(fake))
    # --check loads the real library, which a test pretending to be on another
    # platform cannot do
    monkeypatch.setattr(system_check, "_check_espeak", lambda: True)
    return fake
