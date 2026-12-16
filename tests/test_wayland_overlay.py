"""The selection overlay on Wayland, against a fake compositor."""

import sys

import pytest
from PIL import Image

from select_to_speech.wayland import overlay as overlay_module
from select_to_speech.wayland.client import Connection, WaylandError
from select_to_speech.wayland.overlay import (
    BTN_LEFT,
    BTN_RIGHT,
    KEY_ESC,
    RegionOverlay,
    Session,
    logical_rect,
)
from wayland_fakes import DEFAULT_GLOBALS, FakeCompositor

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Wayland is a Linux matter")


def photograph(size=(384, 216)):
    return Image.new("RGB", size, (200, 100, 50))


class Desk:
    """A fake compositor, a session on it and the overlay under test.

    The logical screen is 192x108 and the photograph twice that: scale 2.
    """

    def __init__(self, output_names=("DP-1",), globals_=None):
        self.compositor = FakeCompositor(globals_, output_names)
        self.compositor.configure_size = (192, 108)
        self.session = Session(Connection(self.compositor))
        self.overlay = RegionOverlay(self.session)

    def surface(self, index=0):
        """The main surface shown on the ``index``-th monitor."""
        return self.compositor.sent("zwlr_layer_shell_v1", "get_layer_surface")[index][2][1]

    def pointer(self, name, *args):
        self.compositor.event(self.compositor.ids("wl_pointer")[0], name, *args)

    def keyboard(self, name, *args):
        self.compositor.event(self.compositor.ids("wl_keyboard")[0], name, *args)

    def then(self, step):
        self.compositor.script.append(step)

    def drag(self, start, end, surface=0):
        self.then(lambda: self.pointer("enter", 1, self.surface(surface), *start))
        self.then(lambda: self.pointer("button", 2, 0, BTN_LEFT, 1))
        self.then(lambda: self.pointer("motion", 0, *end))
        self.then(lambda: self.pointer("button", 3, 0, BTN_LEFT, 0))

    def select(self, names=("DP-1",), timeout=5.0):
        return self.overlay.select({name: photograph() for name in names}, timeout)


def test_session_knows_the_monitors_by_name():
    desk = Desk(output_names=("DP-1", "HDMI-A-1"))
    assert [o.name for o in desk.session.outputs] == ["DP-1", "HDMI-A-1"]
    assert desk.session.overlay_supported()


def test_overlay_is_not_supported_without_layer_shell_or_viewporter():
    for missing in ("zwlr_layer_shell_v1", "wp_viewporter"):
        globals_ = [g for g in DEFAULT_GLOBALS if g[0] != missing]
        assert not Desk(globals_=globals_).session.overlay_supported()


def test_drag_returns_the_rectangle_in_the_pixels_of_the_photograph():
    desk = Desk()
    desk.drag((10.0, 5.0), (30.5, 20.0))
    # Logical points times the scale 2; right and bottom are excluded
    assert desk.select() == ("DP-1", (20, 10, 62, 41))


def test_surface_covers_the_monitor_above_everything_and_takes_the_keyboard():
    desk = Desk()
    desk.then(lambda: desk.keyboard("key", 1, 0, KEY_ESC, 1))
    desk.select()
    sent = desk.compositor.sent
    layer = sent("zwlr_layer_shell_v1", "get_layer_surface")[0][2]
    assert layer[3] == 3 and layer[4] == "select-to-speech-region"  # the overlay layer
    assert [a for _, name, a in sent("zwlr_layer_surface_v1") if name == "set_anchor"] == [(15,)]
    assert [a for _, name, a in sent("zwlr_layer_surface_v1") if name == "set_exclusive_zone"] == [(-1,)]
    assert (1,) in [a for _, name, a in sent("zwlr_layer_surface_v1") if name == "set_keyboard_interactivity"]
    assert (7,) in [a for _, name, a in sent("zwlr_layer_surface_v1") if name == "ack_configure"]
    # The photograph, in physical pixels, is shown at the monitor's logical size
    assert (192, 108) in [a for _, name, a in sent("wp_viewport") if name == "set_destination"]
    buffers = [a[1:] for _, _, a in sent("wl_shm_pool", "create_buffer")]
    assert buffers.count((0, 384, 216, 384 * 4, 1)) == 2  # dimmed and bright


def test_highlight_follows_the_drag_without_new_buffers():
    desk = Desk()
    desk.then(lambda: desk.pointer("enter", 1, desk.surface(), 10.0, 5.0))
    desk.then(lambda: desk.pointer("button", 2, 0, BTN_LEFT, 1))
    desk.then(lambda: desk.pointer("motion", 0, 30.0, 20.0))
    buffers_before = []
    desk.then(lambda: buffers_before.append(len(desk.compositor.sent("wl_shm_pool", "create_buffer"))))
    desk.then(lambda: desk.pointer("motion", 0, 50.0, 40.0))
    desk.then(lambda: desk.pointer("button", 3, 0, BTN_LEFT, 0))
    assert desk.select() == ("DP-1", (20, 10, 101, 81))

    sent = desk.compositor.sent
    assert len(sent("wl_shm_pool", "create_buffer")) == buffers_before[0]
    # The bright rectangle: placed at the selection, cropped from the same spot
    assert (10, 5) in [a for _, _, a in sent("wl_subsurface", "set_position")]
    sources = [a for _, _, a in sent("wp_viewport", "set_source")]
    assert sources[-1] == (20.0, 10.0, 82.0, 72.0)
    # Sub-surfaces take no input: the pointer stays on the photograph
    assert len(sent("wl_surface", "set_input_region")) == 5


def test_pointer_becomes_a_crosshair_where_the_compositor_allows():
    desk = Desk()
    desk.then(lambda: desk.pointer("enter", 9, desk.surface(), 1.0, 1.0))
    desk.then(lambda: desk.keyboard("key", 1, 0, KEY_ESC, 1))
    desk.select()
    assert desk.compositor.sent("wp_cursor_shape_device_v1", "set_shape")[0][2] == (9, 8)

    without = Desk(globals_=[g for g in DEFAULT_GLOBALS if g[0] != "wp_cursor_shape_manager_v1"])
    without.drag((10.0, 5.0), (30.0, 20.0))
    assert without.select() is not None


@pytest.mark.parametrize(
    "cancel",
    [
        lambda desk: desk.keyboard("key", 1, 0, KEY_ESC, 1),
        lambda desk: desk.pointer("button", 2, 0, BTN_RIGHT, 1),
        lambda desk: desk.compositor.event(desk.compositor.ids("zwlr_layer_surface_v1")[0], "closed"),
    ],
    ids=["esc", "right button", "closed by the compositor"],
)
def test_cancelling_returns_nothing(cancel):
    desk = Desk()
    desk.then(lambda: desk.pointer("enter", 1, desk.surface(), 10.0, 5.0))
    desk.then(lambda: desk.pointer("button", 2, 0, BTN_LEFT, 1))
    desk.then(lambda: desk.pointer("motion", 0, 60.0, 50.0))
    desk.then(lambda: cancel(desk))
    assert desk.select() is None
    # The overlay is taken down
    assert desk.compositor.sent("zwlr_layer_surface_v1", "destroy")


def test_other_keys_do_not_cancel():
    desk = Desk()
    desk.then(lambda: desk.keyboard("key", 1, 0, 30, 1))
    desk.drag((10.0, 5.0), (30.0, 20.0))
    assert desk.select() is not None


def test_a_click_keeps_the_overlay_open():
    desk = Desk()
    desk.drag((10.0, 5.0), (11.0, 6.0))  # too small to be a region
    desk.drag((10.0, 5.0), (30.0, 20.0))
    assert desk.select() == ("DP-1", (20, 10, 61, 41))


def test_nobody_choosing_ends_at_the_timeout():
    assert Desk().select(timeout=0.05) is None


def test_region_is_reported_on_the_monitor_where_it_was_dragged():
    desk = Desk(output_names=("DP-1", "HDMI-A-1"))
    desk.drag((10.0, 5.0), (30.0, 20.0), surface=1)
    assert desk.select(names=("DP-1", "HDMI-A-1")) == ("HDMI-A-1", (20, 10, 61, 41))
    assert len(desk.compositor.sent("zwlr_layer_shell_v1", "get_layer_surface")) == 2


def test_monitor_without_a_photograph_gets_no_overlay():
    desk = Desk(output_names=("DP-1", "HDMI-A-1"))
    desk.drag((10.0, 5.0), (30.0, 20.0))
    assert desk.select(names=("DP-1",)) is not None
    assert len(desk.compositor.sent("zwlr_layer_shell_v1", "get_layer_surface")) == 1
    with pytest.raises(WaylandError):
        Desk().select(names=())


def test_keymap_descriptor_is_closed(monkeypatch):
    closed = []
    monkeypatch.setattr(overlay_module.os, "close", closed.append)
    desk = Desk()
    desk.overlay._on_keyboard("keymap", 1, 77, 100)
    assert closed == [77]


def test_logical_rectangle_covers_every_pixel_it_touches():
    assert logical_rect((20, 10, 62, 41), 2.0, 192, 108) == (10, 5, 21, 16)
    # Fractional scale: 1.25 physical pixels per logical one
    assert logical_rect((10, 10, 21, 21), 1.25, 100, 100) == (8, 8, 9, 9)
    # Never past the surface
    assert logical_rect((0, 0, 400, 300), 2.0, 192, 108) == (0, 0, 192, 108)
