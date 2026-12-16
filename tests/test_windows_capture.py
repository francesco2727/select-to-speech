"""Screen capture and Tesseract discovery on Windows, with fakes (runs anywhere)."""

import subprocess
import sys
from unittest.mock import MagicMock, patch

from select_to_speech import ocr_engine
from select_to_speech.ocr_engine import OcrEngine, find_tesseract
from select_to_speech.linux_capture import LinuxScreenCapture
from select_to_speech.screen_capture import ScreenCapture
from select_to_speech.windows.capture import Selection, WindowsScreenCapture


class FakeImage:
    """Stands for the photograph of a 1920x1080 desktop."""

    size = (1920, 1080)

    def __init__(self, cropped=None, fail_save=False):
        self.cropped = cropped
        self.fail_save = fail_save
        self.crops = []

    def crop(self, rect):
        self.crops.append(rect)
        return FakeImage(cropped=rect, fail_save=self.fail_save)

    def save(self, path, fmt):
        assert fmt == "PNG"
        if self.fail_save:
            raise OSError("disk full")
        path.write_bytes(repr(self.cropped).encode())


class FakeApi:
    """Plays the user's gestures on the selection, as the overlay window would."""

    def __init__(self, gestures=(), image=None, grab_error=None, select_error=None):
        self.gestures = list(gestures)
        self.image = image or FakeImage()
        self.grab_error = grab_error
        self.select_error = select_error
        self.timeout_s = None

    def grab(self):
        if self.grab_error:
            raise self.grab_error
        return self.image

    def select(self, image, selection, timeout_s):
        assert image is self.image
        self.timeout_s = timeout_s
        if self.select_error:
            raise self.select_error
        for name, *position in self.gestures:
            getattr(selection, name)(*position)


# --- The rectangle being dragged -----------------------------------------------------


def test_drag_selects_the_rectangle_between_press_and_release():
    selection = Selection(1920, 1080)
    selection.press(100, 200)
    selection.move(150, 230)
    assert selection.rect == (100, 200, 151, 231)
    assert not selection.done

    selection.release(300, 400)
    assert selection.done
    assert selection.result == (100, 200, 301, 401)


def test_drag_works_in_every_direction():
    for start, end in (
        ((300, 400), (100, 200)),
        ((300, 200), (100, 400)),
        ((100, 400), (300, 200)),
    ):
        selection = Selection(1920, 1080)
        selection.press(*start)
        selection.release(*end)
        assert selection.result == (100, 200, 301, 401)


def test_drag_past_the_edges_stops_at_the_desktop():
    """With the mouse captured, positions outside the window are negative or too big."""
    selection = Selection(1920, 1080)
    selection.press(1900, 1000)
    selection.release(5000, -50)
    assert selection.result == (1900, 0, 1920, 1001)


def test_click_without_drag_keeps_the_overlay_open():
    selection = Selection(1920, 1080)
    selection.press(100, 100)
    selection.release(103, 190)
    assert not selection.done
    assert selection.rect is None

    # The next drag is a new selection, not the continuation of the click
    selection.move(500, 500)
    assert selection.rect is None
    selection.press(10, 10)
    selection.release(60, 60)
    assert selection.result == (10, 10, 61, 61)


def test_mouse_moving_before_the_press_selects_nothing():
    selection = Selection(1920, 1080)
    selection.move(50, 50)
    selection.release(60, 60)
    assert selection.rect is None
    assert not selection.done


def test_cancel_during_a_drag_ends_without_a_region():
    selection = Selection(1920, 1080)
    selection.press(100, 100)
    selection.move(400, 400)
    selection.cancel()
    assert selection.done
    assert selection.result is None
    assert selection.rect is None


def test_nothing_changes_a_finished_selection():
    """The window still receives messages while it closes."""
    selection = Selection(1920, 1080)
    selection.press(100, 100)
    selection.release(400, 400)
    selection.cancel()
    selection.press(0, 0)
    selection.move(900, 900)
    selection.release(900, 900)
    assert selection.result == (100, 100, 401, 401)


# --- Capture ------------------------------------------------------------------------


def test_dragged_region_is_cut_out_of_the_photograph_and_saved(tmp_path):
    api = FakeApi([("press", 10, 20), ("move", 50, 60), ("release", 210, 120)])
    out = tmp_path / "shot.png"

    assert WindowsScreenCapture(api=api).capture_region(out) is True
    assert api.image.crops == [(10, 20, 211, 121)]
    assert out.read_bytes() == b"(10, 20, 211, 121)"
    assert api.timeout_s == WindowsScreenCapture.TIMEOUT_S


def test_cancelled_selection_saves_nothing(tmp_path):
    api = FakeApi([("press", 10, 20), ("move", 50, 60), ("cancel",)])
    out = tmp_path / "shot.png"

    assert WindowsScreenCapture(api=api).capture_region(out) is False
    assert not out.exists()
    assert api.image.crops == []


def test_screen_that_cannot_be_photographed(tmp_path):
    api = FakeApi(grab_error=OSError("screen grab failed"))

    assert WindowsScreenCapture(api=api).capture_region(tmp_path / "shot.png") is False


def test_overlay_that_cannot_be_shown(tmp_path):
    api = FakeApi(select_error=OSError("no window"))
    out = tmp_path / "shot.png"

    assert WindowsScreenCapture(api=api).capture_region(out) is False
    assert not out.exists()


def test_region_that_cannot_be_saved(tmp_path):
    api = FakeApi(
        [("press", 10, 20), ("release", 210, 120)], image=FakeImage(fail_save=True)
    )

    assert WindowsScreenCapture(api=api).capture_region(tmp_path / "shot.png") is False


def test_screen_capture_uses_the_windows_overlay_on_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    out = tmp_path / "shot.png"

    def fake_capture(self, path):
        path.write_bytes(b"png")
        return True

    with (
        patch.object(WindowsScreenCapture, "capture_region", fake_capture),
        patch.object(LinuxScreenCapture, "capture_region") as linux,
    ):
        assert ScreenCapture.capture_region(out) is True
        assert ScreenCapture.is_available() is True
    linux.assert_not_called()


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
