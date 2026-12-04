"""Screen capture and Tesseract discovery on Windows, with fakes (runs anywhere)."""

import subprocess
import sys
from unittest.mock import MagicMock, patch

from select_to_speech import ocr_engine
from select_to_speech.ocr_engine import OcrEngine, find_tesseract
from select_to_speech.screen_capture import ScreenCapture
from select_to_speech.windows.capture import WindowsScreenCapture

APP, OVERLAY = 100, 200


class FakeClipboard:
    def __init__(self, fail_snapshot=False):
        self.sequence = 7
        self.restored = None
        self.fail_snapshot = fail_snapshot

    def snapshot(self):
        if self.fail_snapshot:
            raise OSError("busy")
        return ["user data"]

    def sequence_number(self):
        return self.sequence

    def restore(self, items):
        self.restored = items


class FakeImage:
    def save(self, path, fmt):
        assert fmt == "PNG"
        path.write_bytes(b"png")


class FakeApi:
    """Plays a script: what is in front at each poll, and when the snip arrives."""

    def __init__(self, clipboard, windows, snip_at=None, image=True, launch_error=None):
        self.clipboard = clipboard
        self.windows = list(windows)
        self.snip_at = snip_at
        self.image = FakeImage() if image else None
        self.launch_error = launch_error
        self.launched = 0
        self.polls = 0

    def launch(self):
        if self.launch_error:
            raise self.launch_error
        self.launched += 1

    def foreground_window(self):
        window = self.windows[min(self.polls, len(self.windows) - 1)]
        self.polls += 1
        if self.snip_at is not None and self.polls > self.snip_at:
            self.clipboard.sequence += 1
            self.snip_at = None
        return window

    def grab_image(self):
        return self.image


def _capture(clipboard, api):
    capture = WindowsScreenCapture(clipboard=clipboard, api=api)
    capture.POLL_S = 0.001
    capture.SETTLE_S = 0.005
    capture.CANCEL_GRACE_S = 0.03
    capture.OVERLAY_TIMEOUT_S = 0.05
    capture.TIMEOUT_S = 0.5
    return capture


def test_dragged_region_is_saved_and_the_clipboard_put_back(tmp_path):
    clipboard = FakeClipboard()
    api = FakeApi(clipboard, [APP, APP, OVERLAY, OVERLAY, OVERLAY, APP], snip_at=7)
    out = tmp_path / "shot.png"

    assert _capture(clipboard, api).capture_region(out) is True
    assert api.launched == 1
    assert out.read_bytes() == b"png"
    assert clipboard.restored == ["user data"]


def test_escape_cancels_without_touching_the_clipboard(tmp_path):
    clipboard = FakeClipboard()
    api = FakeApi(clipboard, [APP, OVERLAY, OVERLAY, APP])
    out = tmp_path / "shot.png"

    assert _capture(clipboard, api).capture_region(out) is False
    assert not out.exists()
    assert clipboard.restored is None


def test_overlay_that_never_opens_fails_quickly(tmp_path):
    clipboard = FakeClipboard()
    api = FakeApi(clipboard, [APP])
    capture = _capture(clipboard, api)
    capture.TIMEOUT_S = 60

    assert capture.capture_region(tmp_path / "shot.png") is False


def test_user_who_never_chooses_times_out(tmp_path):
    clipboard = FakeClipboard()
    api = FakeApi(clipboard, [APP, OVERLAY])

    assert _capture(clipboard, api).capture_region(tmp_path / "shot.png") is False
    assert clipboard.restored is None


def test_clipboard_without_image_fails_and_is_restored(tmp_path):
    clipboard = FakeClipboard()
    api = FakeApi(clipboard, [APP, OVERLAY, APP], snip_at=3, image=False)
    out = tmp_path / "shot.png"

    assert _capture(clipboard, api).capture_region(out) is False
    assert not out.exists()
    assert clipboard.restored == ["user data"]


def test_capture_is_not_started_when_the_clipboard_cannot_be_saved(tmp_path):
    clipboard = FakeClipboard(fail_snapshot=True)
    api = FakeApi(clipboard, [APP])

    assert _capture(clipboard, api).capture_region(tmp_path / "shot.png") is False
    assert api.launched == 0


def test_overlay_that_cannot_be_launched(tmp_path):
    clipboard = FakeClipboard()
    api = FakeApi(clipboard, [APP], launch_error=OSError("no handler"))

    assert _capture(clipboard, api).capture_region(tmp_path / "shot.png") is False


def test_screen_capture_uses_the_windows_overlay_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    out = tmp_path / "shot.png"

    def fake_capture(self, path):
        path.write_bytes(b"png")
        return True

    with (
        patch.object(WindowsScreenCapture, "capture_region", fake_capture),
        patch("select_to_speech.screen_capture.subprocess.run") as run,
    ):
        assert ScreenCapture.capture_region(out) is True
    run.assert_not_called()


# --- Tesseract discovery -------------------------------------------------------------


def _install(tmp_path, monkeypatch, relative):
    """A fake Windows with Tesseract installed at ``relative`` under Program Files."""
    monkeypatch.setattr(sys, "platform", "win32")
    for var in ("ProgramW6432", "ProgramFiles(x86)", "ProgramData"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf"))
    exe = tmp_path / relative
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    return exe


def test_tesseract_on_path_is_used_by_name(monkeypatch):
    for platform in ("linux", "win32"):
        monkeypatch.setattr(sys, "platform", platform)
        with patch.object(ocr_engine.shutil, "which", return_value="/x/tesseract"):
            assert find_tesseract() == "tesseract"


def test_tesseract_installed_off_path_is_found_on_windows(tmp_path, monkeypatch):
    """The usual Windows installer does not add Tesseract to PATH."""
    exe = _install(tmp_path, monkeypatch, "pf/Tesseract-OCR/tesseract.exe")
    with patch.object(ocr_engine.shutil, "which", return_value=None):
        assert find_tesseract() == str(exe)
        assert OcrEngine().is_available()


def test_per_user_tesseract_install_is_found(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, "pf/unused/x.exe")
    local = tmp_path / "AppData" / "Local"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    exe = local / "Programs" / "Tesseract-OCR" / "tesseract.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    with patch.object(ocr_engine.shutil, "which", return_value=None):
        assert find_tesseract() == str(exe)


def test_install_folders_are_not_searched_on_linux(tmp_path, monkeypatch):
    _install(tmp_path, monkeypatch, "pf/Tesseract-OCR/tesseract.exe")
    monkeypatch.setattr(sys, "platform", "linux")
    with patch.object(ocr_engine.shutil, "which", return_value=None):
        assert find_tesseract() is None


def test_tesseract_runs_from_where_it_was_found_reading_utf8(tmp_path, monkeypatch):
    exe = _install(tmp_path, monkeypatch, "pf/Tesseract-OCR/tesseract.exe")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    image = tmp_path / "shot.png"
    image.write_bytes(b"png")
    listing = MagicMock(returncode=0, stdout="List of available languages (1):\nita\n")
    text = MagicMock(returncode=0, stdout="perché così\n", stderr="")

    with (
        patch.object(ocr_engine.shutil, "which", return_value=None),
        patch.object(ocr_engine.subprocess, "run", side_effect=[listing, text]) as run,
    ):
        assert OcrEngine().extract_text(image, languages="ita") == "perché così"

    command = run.call_args_list[1].args[0]
    assert command == [str(exe), str(image), "stdout", "-l", "ita"]
    options = run.call_args_list[1].kwargs
    assert options["encoding"] == "utf-8"
    # No console window may flash: the daemon runs without one
    assert options["creationflags"] == 0x08000000


def test_linux_command_line_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    image = tmp_path / "shot.png"
    image.write_bytes(b"png")
    listing = MagicMock(returncode=0, stdout="eng\n")
    text = MagicMock(returncode=0, stdout="hello\n", stderr="")
    with (
        patch.object(ocr_engine.shutil, "which", return_value="/usr/bin/tesseract"),
        patch.object(ocr_engine.subprocess, "run", side_effect=[listing, text]) as run,
    ):
        assert OcrEngine().extract_text(image) == "hello"
    assert run.call_args_list[0].args[0] == ["tesseract", "--list-langs"]
    assert run.call_args_list[1].args[0] == [
        "tesseract",
        str(image),
        "stdout",
        "-l",
        "eng",
    ]
    assert "creationflags" not in run.call_args_list[1].kwargs
