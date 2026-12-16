"""Pointer position from KWin and the photograph of what is under it, with fakes (runs anywhere)."""

import json
from unittest.mock import MagicMock

import pytest

from select_to_speech.kde_pointer import (
    KdeScreen,
    KWinPointer,
    KWinPointerLocator,
    KWinWindow,
    kwin_script,
    parse_report,
)
from select_to_speech.pointer_reader import Pointer, Rect


class FakeBus:
    """KWin and the session bus: runs the script by reporting ``report``."""

    def __init__(self, report=None, run_error=None, reports=None, kwin=True):
        self.unique_name = ":1.42"
        self.calls = []
        self.reports = list(reports) if reports is not None else []
        self.report = report
        self.run_error = run_error
        self.kwin = kwin
        self.closed = False
        self.script_text = None

    def name_has_owner(self, name):
        return self.kwin and name == "org.kde.KWin"

    def call_kwin(self, path, interface, member, signature="", args=()):
        self.calls.append((path, member, args))
        if member == "loadScript":
            with open(args[0], encoding="utf-8") as f:
                self.script_text = f.read()
            return (7,)
        if member == "run" and self.run_error and path == "/Scripting/Script7":
            raise self.run_error
        if member == "run" and self.report is not None:
            token = self.script_text.split("callDBus(")[1].split('"')[9]
            self.reports.append(self.report(token))
        return (True,)

    def wait_report(self, timeout):
        return self.reports.pop(0) if self.reports else None

    def close(self):
        self.closed = True


def report(token, window=None, **changes):
    body = {
        "x": 800.5,
        "y": 450.0,
        "screen": {"x": 0, "y": 0, "width": 1536, "height": 864, "scale": 1.25, "name": "eDP-1"},
        "window": window,
    }
    body.update(changes)
    return (token, json.dumps(body))


def good_report(token):
    return report(token)


def locator_with(bus, tmp_path):
    return KWinPointerLocator(bus_factory=lambda: bus, script_dir=tmp_path)


def test_script_calls_back_our_service_with_the_token():
    script = kwin_script(":1.42", "abc123")
    assert 'callDBus(":1.42", "/org/selecttospeech/Pointer"' in script
    assert '"abc123", JSON.stringify(report)' in script
    assert "workspace.cursorPos" in script
    assert "workspace.windowAt(p, 1)" in script


def test_report_is_parsed_and_checked():
    pointer = parse_report(good_report("t0k"), "t0k")
    assert pointer == KWinPointer(800.5, 450.0, Rect(0, 0, 1536, 864), 1.25, "eDP-1")
    assert parse_report(good_report("other"), "t0k") is None
    assert parse_report(("t0k",), "t0k") is None
    assert parse_report(("t0k", "not json"), "t0k") is None
    assert parse_report(("t0k", "[1, 2]"), "t0k") is None
    assert parse_report(report("t0k", x="a"), "t0k") is None
    assert parse_report(report("t0k", screen=None), "t0k") is None


def test_report_carries_the_window_under_the_pointer():
    window = {"id": "{abc}", "x": 100, "y": 50.5, "width": 640, "height": 480}
    assert parse_report(report("t", window), "t").window == KWinWindow(
        "{abc}", 100.0, 50.5, 640.0, 480.0
    )
    # A window that cannot be photographed or measured is no window
    for broken in ({**window, "id": ""}, {**window, "width": 0}, {"id": "{abc}"}, "x"):
        pointer = parse_report(report("t", broken), "t")
        assert pointer is not None and pointer.window is None


def test_locate_loads_runs_and_unloads_the_script(tmp_path):
    bus = FakeBus(report=good_report)
    pointer = locator_with(bus, tmp_path).locate()
    assert pointer.x == 800.5 and pointer.device_pixel_ratio == 1.25
    members = [c[1] for c in bus.calls]
    assert members == ["unloadScript", "loadScript", "run", "unloadScript"]
    assert bus.calls[2][0] == "/Scripting/Script7"
    assert bus.closed
    assert not (tmp_path / "kwin-pointer.js").exists()


def test_locate_falls_back_to_the_plasma_5_script_path(tmp_path):
    bus = FakeBus(report=good_report, run_error=OSError("no such object"))
    assert locator_with(bus, tmp_path).locate() is not None
    runs = [c[0] for c in bus.calls if c[1] == "run"]
    assert runs == ["/Scripting/Script7", "/7"]


def test_reports_with_another_token_are_ignored(tmp_path):
    bus = FakeBus(reports=[good_report("spoofed")])
    assert locator_with(bus, tmp_path).locate() is None
    assert bus.calls[-1][1] == "unloadScript"


def test_locate_returns_none_when_kwin_is_silent_or_unreachable(tmp_path):
    assert locator_with(FakeBus(), tmp_path).locate() is None

    def broken():
        raise OSError("no session bus")

    assert KWinPointerLocator(bus_factory=broken, script_dir=tmp_path).locate() is None


def test_available_only_on_kde_wayland_with_kwin(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert locator_with(FakeBus(), tmp_path).available()
    assert not locator_with(FakeBus(kwin=False), tmp_path).available()
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    assert not locator_with(FakeBus(), tmp_path).available()


# --- The photograph -------------------------------------------------------------------


class FakeImage:
    def __init__(self, size):
        self.size = size
        self.crops = []

    def crop(self, box):
        self.crops.append(box)
        return ("crop", box)


class FakeScreenshots:
    """KWin's photographs: ``windows`` by id, ``screens`` by name."""

    def __init__(self, windows=None, screens=None):
        self.windows = windows or {}
        self.screen_images = screens or {}
        self.asked = []

    def window(self, window_id):
        self.asked.append(("window", window_id))
        return self.windows.get(window_id)

    def screen(self, name):
        self.asked.append(("screen", name))
        return self.screen_images.get(name)


def kde_screen(info, screenshots):
    locator = MagicMock()
    locator.locate.return_value = info
    return KdeScreen(locator=locator, screenshots=screenshots)


def test_logical_position_is_scaled_to_the_photograph():
    info = KWinPointer(800.0, 450.0, Rect(0, 0, 1536, 864), 1.25, "eDP-1")
    image = FakeImage((1920, 1080))
    screen = kde_screen(info, FakeScreenshots(screens={"eDP-1": image}))
    assert screen.locate() == Pointer(1000, 562, Rect(0, 0, 1920, 1080), 1.25)
    assert screen.grab(Rect(10, 20, 100, 50)) == ("crop", (10, 20, 110, 70))


def test_second_monitor_position_is_relative_to_its_photograph():
    info = KWinPointer(2000.0, 100.0, Rect(1536, 0, 1920, 1080), 1.0, "HDMI-1")
    shots = FakeScreenshots(screens={"HDMI-1": FakeImage((1920, 1080))})
    assert kde_screen(info, shots).locate() == Pointer(464, 100, Rect(0, 0, 1920, 1080), 1.0)
    assert shots.asked == [("screen", "HDMI-1")]


def test_scale_is_measured_on_the_photograph():
    # KWin says 1.25 but the photograph is twice the logical size: trust the pixels
    info = KWinPointer(100.0, 100.0, Rect(0, 0, 1000, 500), 1.25, "eDP-1")
    shots = FakeScreenshots(screens={"eDP-1": FakeImage((2000, 1000))})
    assert kde_screen(info, shots).locate().scale == 2.0


def test_no_photograph_no_pointer():
    info = KWinPointer(1.0, 1.0, Rect(0, 0, 10, 10), 1.0, "x")
    screen = kde_screen(info, FakeScreenshots())
    assert screen.locate() is None
    with pytest.raises(RuntimeError):
        screen.grab(Rect(0, 0, 1, 1))


# --- The window under the pointer (whole even under the Zoom effect) --------------------


WINDOW = KWinWindow("{abc}", 200.0, 100.0, 800.0, 600.0)


def test_window_under_the_pointer_is_photographed_instead_of_the_screen():
    info = KWinPointer(600.0, 150.0, Rect(0, 0, 1920, 1080), 2.0, "DP-2", WINDOW)
    window_image = FakeImage((1600, 1200))
    shots = FakeScreenshots(windows={"{abc}": window_image})
    screen = kde_screen(info, shots)
    # Position relative to the window, in the pixels of its photograph
    assert screen.locate() == Pointer(800, 100, Rect(0, 0, 1600, 1200), 2.0)
    assert shots.asked == [("window", "{abc}")]
    assert screen.grab(Rect(0, 0, 10, 10)) == ("crop", (0, 0, 10, 10))
    assert window_image.crops == [(0, 0, 10, 10)]


def test_screen_is_photographed_when_kwin_gives_no_window_photograph():
    info = KWinPointer(800.0, 450.0, Rect(0, 0, 1536, 864), 1.25, "eDP-1", WINDOW)
    image = FakeImage((1920, 1080))
    screen = kde_screen(info, FakeScreenshots(screens={"eDP-1": image}))
    assert screen.locate() == Pointer(1000, 562, Rect(0, 0, 1920, 1080), 1.25)
    screen.grab(Rect(0, 0, 1, 1))
    assert image.crops == [(0, 0, 1, 1)]


def test_screen_is_photographed_when_the_pointer_is_outside_the_window_photograph():
    # The window moved between the report and the photograph
    info = KWinPointer(100.0, 100.0, Rect(0, 0, 1000, 500), 1.0, "x", WINDOW)
    shots = FakeScreenshots(windows={"{abc}": FakeImage((800, 600))}, screens={"x": FakeImage((1000, 500))})
    assert kde_screen(info, shots).locate() == Pointer(100, 100, Rect(0, 0, 1000, 500), 1.0)
