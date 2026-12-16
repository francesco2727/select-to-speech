"""Photographs taken by KWin, with fakes for its D-Bus calls (runs anywhere)."""

from PIL import Image

from select_to_speech.kwin_screenshot import (
    WORKSPACE_PLUGIN,
    Frame,
    KWinScreenshots,
    compose_screen,
    image_from_pixels,
)
from select_to_speech.kwin_script import parse_json_report, report_script

RED, GREEN, BLUE = (255, 0, 0), (0, 255, 0), (0, 0, 255)


def solid(size, colour, alpha=255):
    return Image.new("RGBA", size, (*colour, alpha))


class FakeScripts:
    def __init__(self, report):
        self.report = report
        self.asked = []

    def ask(self, plugin, body):
        self.asked.append(plugin)
        return self.report


class FakeCapture:
    """KWin's CaptureWindow and CaptureScreen: images by window id or screen name."""

    def __init__(self, images):
        self.images = images
        self.calls = []

    def __call__(self, member, target, options, alpha=False):
        self.calls.append((member, target, options, alpha))
        return self.images.get(target)


WORKSPACE = {
    "screens": [{"name": "DP-2", "x": 0, "y": 0, "width": 100, "height": 50, "scale": 2}],
    "windows": [
        {"id": "desktop", "x": 0, "y": 0, "width": 100, "height": 50},
        {"id": "app", "x": 10, "y": 5, "width": 20, "height": 10},
    ],
}


def screenshots(images, effects, report=WORKSPACE):
    capture = FakeCapture(images)
    scripts = FakeScripts(report)
    return KWinScreenshots(capture, scripts, lambda: effects), capture, scripts


# --- Pixels --------------------------------------------------------------------------


def test_pixels_from_kwin_become_an_rgb_image():
    # 2x1 pixels, 4 bytes of padding per row: red then blue
    rgba = bytes([255, 0, 0, 255, 0, 0, 255, 255, 9, 9, 9, 9])
    image = image_from_pixels(rgba, 2, 1, 12, 18)
    assert image.mode == "RGB" and image.size == (2, 1)
    assert [image.getpixel((0, 0)), image.getpixel((1, 0))] == [RED, BLUE]
    bgra = bytes([0, 0, 255, 255, 255, 0, 0, 255])
    image = image_from_pixels(bgra, 2, 1, 8, 6)
    assert [image.getpixel((0, 0)), image.getpixel((1, 0))] == [RED, BLUE]
    assert image_from_pixels(rgba, 2, 1, 12, 99) is None  # unknown format
    assert image_from_pixels(rgba[:6], 2, 1, 8, 18) is None  # truncated


def test_transparency_is_kept_when_asked():
    # Premultiplied: half-transparent red is stored as (128, 0, 0, 128)
    image = image_from_pixels(bytes([128, 0, 0, 128]), 1, 1, 4, 18, alpha=True)
    assert image.mode == "RGBA"
    assert image.getpixel((0, 0)) == (255, 0, 0, 128)
    # A format without transparency comes out opaque
    assert image_from_pixels(bytes([0, 0, 255, 0]), 1, 1, 4, 4, alpha=True).getpixel((0, 0)) == (*RED, 255)


# --- A screen put together from its windows -------------------------------------------

SCREEN = Frame("DP-2", 0, 0, 100, 50, 2.0)


def test_windows_are_laid_one_over_the_other_in_physical_pixels():
    images = {"desktop": solid((200, 100), BLUE), "app": solid((40, 20), RED)}
    windows = [Frame("desktop", 0, 0, 100, 50), Frame("app", 10, 5, 20, 10)]
    image = compose_screen(SCREEN, windows, images.get)
    assert image.mode == "RGB" and image.size == (200, 100)
    assert image.getpixel((20, 10)) == RED and image.getpixel((59, 29)) == RED
    assert image.getpixel((19, 10)) == BLUE and image.getpixel((60, 30)) == BLUE


def test_transparent_parts_of_a_window_show_what_is_under_it():
    images = {"desktop": solid((200, 100), BLUE), "panel": solid((200, 20), RED, alpha=0)}
    windows = [Frame("desktop", 0, 0, 100, 50), Frame("panel", 0, 40, 100, 10)]
    assert compose_screen(SCREEN, windows, images.get).getpixel((100, 90)) == BLUE


def test_window_partly_off_the_screen_is_cut():
    images = {"app": solid((40, 20), RED)}
    image = compose_screen(SCREEN, [Frame("app", -10, -5, 20, 10)], images.get)
    assert image.getpixel((0, 0)) == RED and image.getpixel((19, 9)) == RED
    assert image.getpixel((20, 10)) == (0, 0, 0)


def test_windows_of_other_screens_are_not_photographed():
    asked = []

    def photograph(window_id):
        asked.append(window_id)
        return solid((200, 100), GREEN)

    windows = [Frame("here", 0, 0, 100, 50), Frame("elsewhere", 100, 0, 100, 50)]
    compose_screen(SCREEN, windows, photograph)
    assert asked == ["here"]


def test_screen_on_another_position_and_window_from_another_scale():
    second = Frame("HDMI-1", 100, 0, 50, 50, 1.0)
    # Photographed at scale 2 on the first screen, shown here at scale 1
    images = {"app": solid((40, 20), RED)}
    image = compose_screen(second, [Frame("app", 110, 5, 20, 10)], images.get)
    assert image.size == (50, 50)
    assert image.getpixel((10, 5)) == RED and image.getpixel((29, 14)) == RED
    assert image.getpixel((30, 15)) == (0, 0, 0)


def test_windows_behind_an_opaque_one_are_not_photographed():
    asked = []
    images = {
        "desktop": solid((200, 100), BLUE),
        "behind": solid((200, 80), GREEN),
        "maximized": solid((200, 80), RED),
        "panel": solid((200, 20), GREEN, alpha=100),
    }

    def photograph(window_id):
        asked.append(window_id)
        return images[window_id]

    windows = [
        Frame("desktop", 0, 0, 100, 50),
        Frame("behind", 0, 0, 100, 40),
        Frame("maximized", 0, 0, 100, 40),
        Frame("panel", 0, 40, 100, 10),
    ]
    image = compose_screen(SCREEN, windows, photograph)
    # The desktop shows under the translucent panel; "behind" is wholly covered
    assert asked == ["panel", "maximized", "desktop"]
    assert image.getpixel((100, 40)) == RED
    assert image.getpixel((100, 90)) not in (BLUE, GREEN)


def test_nothing_to_show_is_no_photograph():
    assert compose_screen(SCREEN, [Frame("gone", 0, 0, 10, 10)], lambda window_id: None) is None


# --- Which photograph ----------------------------------------------------------------


def test_screen_is_photographed_as_it_appears_without_zoom():
    whole = Image.new("RGB", (200, 100), GREEN)
    shots, capture, scripts = screenshots({"DP-2": whole}, effects=["blur"])
    assert shots.screens(["DP-2"]) == {"DP-2": whole}
    assert [(c[0], c[1]) for c in capture.calls] == [("CaptureScreen", "DP-2")]
    assert scripts.asked == []


def test_screen_is_put_together_from_its_windows_while_zoom_is_on():
    images = {"desktop": solid((200, 100), BLUE), "app": solid((40, 20), RED)}
    shots, capture, scripts = screenshots(images, effects=["zoom", "blur"])
    image = shots.screen("DP-2")
    assert image.size == (200, 100) and image.getpixel((20, 10)) == RED
    assert scripts.asked == [WORKSPACE_PLUGIN]
    # Windows only, with their transparency; never the magnified screen
    assert [(c[0], c[1], c[3]) for c in capture.calls] == [
        ("CaptureWindow", "app", True),
        ("CaptureWindow", "desktop", True),
    ]


def test_zoomed_screen_falls_back_to_how_it_appears_when_kwin_lists_no_windows():
    whole = Image.new("RGB", (200, 100), GREEN)
    shots, capture, _ = screenshots({"DP-2": whole}, effects=["zoom"], report=None)
    assert shots.screen("DP-2") is whole


def test_screen_that_kwin_refuses_is_left_out():
    shots, _, _ = screenshots({}, effects=[])
    assert shots.screens(["DP-2"]) == {}
    assert shots.screen("DP-2") is None


def test_window_is_photographed_with_its_frame_and_without_shadow():
    shots, capture, _ = screenshots({"{abc}": "image"}, effects=[])
    assert shots.window("{abc}") == "image"
    member, target, options, alpha = capture.calls[0]
    assert (member, target, alpha) == ("CaptureWindow", "{abc}", False)
    assert options["include-decoration"] and not options["include-shadow"]
    assert options["native-resolution"]


def test_malformed_screens_and_windows_are_ignored():
    report = {
        "screens": [{"name": "DP-2", "x": 0, "y": 0, "width": 100, "height": 50, "scale": 2}, {"name": "x"}],
        "windows": [{"id": "desktop", "x": 0, "y": 0, "width": 100, "height": 50}, {"id": "", "x": 0}, "junk"],
    }
    shots, capture, _ = screenshots({"desktop": solid((200, 100), BLUE)}, ["zoom"], report)
    assert shots.screen("DP-2").getpixel((0, 0)) == BLUE
    assert [c[1] for c in capture.calls] == ["desktop"]


# --- Scripts -------------------------------------------------------------------------


def test_script_sends_its_report_as_one_json_string():
    script = report_script(":1.42", "abc123", "    report.answer = 42;")
    assert "report.answer = 42;" in script
    assert 'callDBus(":1.42", "/org/selecttospeech/Pointer"' in script
    assert '"abc123", JSON.stringify(report)' in script


def test_report_is_accepted_only_with_our_token():
    assert parse_json_report(("t", '{"a": 1}'), "t") == {"a": 1}
    assert parse_json_report(("other", '{"a": 1}'), "t") is None
    assert parse_json_report(("t", "not json"), "t") is None
    assert parse_json_report(("t", "[1]"), "t") is None
    assert parse_json_report(("t",), "t") is None
