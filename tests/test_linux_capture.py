"""Screen region capture on Linux, with fakes for the session, the photographs and the overlay."""

import sys
from unittest.mock import patch

from select_to_speech import linux_capture
from select_to_speech.linux_capture import KWIN, SCREENCOPY, LinuxScreenCapture, backend
from select_to_speech.screen_capture import ScreenCapture, capture_unavailable_message


class FakeImage:
    def __init__(self, fail_save=False):
        self.crops = []
        self.fail_save = fail_save

    def crop(self, box):
        self.crops.append(box)
        return self

    def save(self, path, fmt):
        if self.fail_save:
            raise OSError("disk full")
        path.write_bytes(repr(self.crops[-1]).encode())


class FakeGlobals:
    def __init__(self, names):
        self.names = names

    def has(self, name):
        return name in self.names


class FakeSession:
    def __init__(self, overlay=True, globals_=()):
        self.overlay = overlay
        self.globals = FakeGlobals(globals_)
        self.closed = False

    def overlay_supported(self):
        return self.overlay

    def close(self):
        self.closed = True


def capture(session, photographs, chosen, which=KWIN):
    def select(session_, photographs_, timeout_s):
        assert timeout_s == LinuxScreenCapture.TIMEOUT_S
        if isinstance(chosen, Exception):
            raise chosen
        return chosen

    return LinuxScreenCapture(
        open_session=lambda: session,
        choose_backend=lambda session_: which,
        take_photographs=lambda session_, which_: photographs,
        select=select,
    )


def test_dragged_region_is_cut_out_of_its_monitors_photograph_and_saved(tmp_path):
    first, second = FakeImage(), FakeImage()
    session = FakeSession()
    out = tmp_path / "shot.png"
    chosen = ("HDMI-A-1", (10, 20, 211, 121))

    assert capture(session, {"DP-1": first, "HDMI-A-1": second}, chosen).capture_region(out) is True
    assert second.crops == [(10, 20, 211, 121)] and first.crops == []
    assert out.read_bytes() == b"(10, 20, 211, 121)"
    assert session.closed


def test_cancelled_selection_saves_nothing(tmp_path):
    session = FakeSession()
    out = tmp_path / "shot.png"
    assert capture(session, {"DP-1": FakeImage()}, None).capture_region(out) is False
    assert not out.exists() and session.closed


def test_screen_that_cannot_be_photographed(tmp_path):
    session = FakeSession()
    assert capture(session, {}, ("DP-1", (0, 0, 9, 9))).capture_region(tmp_path / "s.png") is False
    assert session.closed


def test_desktop_without_a_way_to_capture(tmp_path):
    session = FakeSession()
    image = FakeImage()
    made = capture(session, {"DP-1": image}, ("DP-1", (0, 0, 9, 9)), which=None)
    assert made.capture_region(tmp_path / "s.png") is False
    assert image.crops == [] and session.closed


def test_overlay_that_cannot_be_shown(tmp_path):
    session = FakeSession()
    made = capture(session, {"DP-1": FakeImage()}, OSError("compositor gone"))
    assert made.capture_region(tmp_path / "s.png") is False
    assert session.closed


def test_no_wayland_session(tmp_path):
    def no_session():
        raise OSError("not a Wayland session")

    assert LinuxScreenCapture(open_session=no_session).capture_region(tmp_path / "s.png") is False


def test_region_that_cannot_be_saved(tmp_path):
    made = capture(FakeSession(), {"DP-1": FakeImage(fail_save=True)}, ("DP-1", (0, 0, 9, 9)))
    assert made.capture_region(tmp_path / "s.png") is False


# --- Who photographs ------------------------------------------------------------------

SCREENCOPY_GLOBAL = "zwlr_screencopy_manager_v1"


def test_kwin_photographs_on_plasma_and_screencopy_on_wlroots():
    assert backend(FakeSession(), kwin_available=lambda: True) == KWIN
    wlroots = FakeSession(globals_=[SCREENCOPY_GLOBAL])
    assert backend(wlroots, kwin_available=lambda: False) == SCREENCOPY


def test_no_backend_without_the_overlay_or_a_photographer():
    # GNOME: neither KWin nor screencopy
    assert backend(FakeSession(), kwin_available=lambda: False) is None
    # No layer-shell: the selection cannot be shown, whoever photographs
    assert backend(FakeSession(overlay=False, globals_=[SCREENCOPY_GLOBAL]), lambda: True) is None


def test_not_available_outside_a_wayland_session():
    # conftest removes WAYLAND_DISPLAY: nothing is connected to
    assert linux_capture.is_available() is False


def test_available_when_the_session_has_a_backend(monkeypatch):
    session = FakeSession(globals_=[SCREENCOPY_GLOBAL])
    monkeypatch.setattr(linux_capture, "_open_session", lambda: session)
    monkeypatch.setattr(linux_capture, "is_kde_wayland", lambda: False)
    assert linux_capture.is_available() is True
    assert session.closed


# --- The entry point -----------------------------------------------------------------


def test_screen_capture_uses_the_linux_overlay_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    out = tmp_path / "shot.png"
    out.write_bytes(b"old")

    def fake_capture(self, path):
        assert not path.exists()  # the previous capture is removed first
        path.write_bytes(b"png")
        return True

    with patch.object(LinuxScreenCapture, "capture_region", fake_capture):
        assert ScreenCapture.capture_region(out) is True
    with patch.object(LinuxScreenCapture, "capture_region", lambda self, path: False):
        assert ScreenCapture.capture_region(out) is False


def test_no_external_capture_tool_is_ever_started(monkeypatch):
    import select_to_speech.kde_pointer as kde_pointer
    import select_to_speech.screen_capture as screen_capture

    for module in (screen_capture, linux_capture, kde_pointer):
        assert not hasattr(module, "subprocess")


def test_unavailable_notice_is_translated():
    assert "non è disponibile" in capture_unavailable_message("it")
    assert capture_unavailable_message("xx") == capture_unavailable_message("en")
