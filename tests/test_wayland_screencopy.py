"""Photographs of the monitors on wlroots compositors, against a fake compositor."""

import os
import sys

import pytest

from select_to_speech.wayland.client import Connection
from select_to_speech.wayland.overlay import Session
from select_to_speech.wayland.screencopy import image_from_buffer, photograph_outputs
from wayland_fakes import DEFAULT_GLOBALS, FakeCompositor

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Wayland is a Linux matter")

RED, GREEN, BLUE, WHITE = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)
XRGB8888 = 1
XBGR8888 = 0x34324258

# 2x2 in XRGB8888 (bytes: blue, green, red, unused): red green / blue white
PIXELS = bytes([0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 0, 255, 255, 255, 0])


def corners(image):
    w, h = image.size
    return [image.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]


def test_buffer_is_read_in_the_byte_order_of_its_format():
    assert corners(image_from_buffer(PIXELS, XRGB8888, 2, 2, 8, False, 0)) == [RED, GREEN, BLUE, WHITE]
    assert corners(image_from_buffer(PIXELS, XBGR8888, 2, 2, 8, False, 0)) == [BLUE, GREEN, RED, WHITE]


def test_row_padding_is_skipped():
    padded = PIXELS[:8] + b"\x09" * 4 + PIXELS[8:] + b"\x09" * 4
    assert corners(image_from_buffer(padded, XRGB8888, 2, 2, 12, False, 0)) == [RED, GREEN, BLUE, WHITE]


def test_upside_down_and_rotated_copies_are_turned_upright():
    assert corners(image_from_buffer(PIXELS, XRGB8888, 2, 2, 8, True, 0)) == [BLUE, WHITE, RED, GREEN]
    assert corners(image_from_buffer(PIXELS, XRGB8888, 2, 2, 8, False, 2)) == [WHITE, BLUE, GREEN, RED]
    assert image_from_buffer(PIXELS[:8], XRGB8888, 2, 1, 8, False, 1).size == (1, 2)


def test_unknown_format_or_short_buffer_is_no_image():
    assert image_from_buffer(PIXELS, 0x30335258, 2, 2, 8, False, 0) is None  # 10 bits per colour
    assert image_from_buffer(PIXELS[:8], XRGB8888, 2, 2, 8, False, 0) is None


class Wlroots(FakeCompositor):
    """A compositor that copies its monitors into the client's buffers."""

    def __init__(self, output_names=("DP-1",), version=3, fail=(), formats=(XRGB8888,), flags=0):
        super().__init__(DEFAULT_GLOBALS + [("zwlr_screencopy_manager_v1", version)], output_names)
        self.version = version
        self.fail = set(fail)
        self.formats = formats
        self.flags = flags
        self._frames = {}
        self._pools = {}

    def _answer(self, interface, object_id, request, args, created):
        super()._answer(interface, object_id, request, args, created)
        if (interface, request) == ("zwlr_screencopy_manager_v1", "capture_output"):
            self._frames[created] = len(self._frames)
            for shm_format in self.formats:
                self.event(created, "buffer", shm_format, 2, 2, 8)
            if self.version >= 3:
                self.event(created, "buffer_done")
        elif (interface, request) == ("wl_shm", "create_pool"):
            self._pools[created] = self.fds[-1]
        elif (interface, request) == ("wl_shm_pool", "create_buffer"):
            self._last_pool_fd = self._pools[object_id]
        elif (interface, request) == ("zwlr_screencopy_frame_v1", "copy"):
            if self._frames[object_id] in self.fail:
                self.event(object_id, "failed")
                return
            os.pwrite(self._last_pool_fd, PIXELS, 0)
            self.event(object_id, "flags", self.flags)
            self.event(object_id, "ready", 0, 0, 0)


def photographs(compositor):
    session = Session(Connection(compositor))
    return photograph_outputs(session)


@pytest.mark.parametrize("version", [1, 3])
def test_every_monitor_is_copied_and_named(version):
    compositor = Wlroots(("DP-1", "HDMI-A-1"), version=version)
    photos = photographs(compositor)
    assert sorted(photos) == ["DP-1", "HDMI-A-1"]
    assert corners(photos["DP-1"]) == [RED, GREEN, BLUE, WHITE]
    # Without the pointer drawn over the screen
    assert all(a[1] == 0 for _, _, a in compositor.sent("zwlr_screencopy_manager_v1", "capture_output"))
    # Nothing is left in the compositor
    assert len(compositor.sent("zwlr_screencopy_frame_v1", "destroy")) == 2
    assert len(compositor.sent("wl_buffer", "destroy")) == 2


def test_monitor_that_cannot_be_copied_is_left_out():
    assert sorted(photographs(Wlroots(("DP-1", "HDMI-A-1"), fail={0}))) == ["HDMI-A-1"]


def test_first_readable_format_is_chosen():
    compositor = Wlroots(formats=(0x30335258, XRGB8888))
    assert corners(photographs(compositor)["DP-1"]) == [RED, GREEN, BLUE, WHITE]
    assert compositor.sent("wl_shm_pool", "create_buffer")[0][2][5] == XRGB8888


def test_no_readable_format_is_no_photograph():
    assert photographs(Wlroots(formats=(0x30335258,))) == {}


def test_upside_down_copy_is_flipped():
    assert corners(photographs(Wlroots(flags=1))["DP-1"]) == [BLUE, WHITE, RED, GREEN]
