"""The app's own selection overlay on Wayland (KDE Plasma, wlroots compositors).

Every monitor is covered by a layer-shell surface showing its photograph dimmed;
the user drags a rectangle over it. The rectangle is a sub-surface showing the
same photograph at full brightness, cropped by the compositor (``wp_viewport``):
while dragging only its position and crop change, no pixel is copied.

Esc, the right mouse button or the compositor closing the surface cancel.
"""

import logging
import mmap
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from ..region_selection import Rect, Selection
from .client import Connection, Globals, Proxy, WaylandError

logger = logging.getLogger(__name__)

# Brightness of the screen outside the selected rectangle
DIM = 0.55
BORDER_PX = 1
BORDER_COLOR = (0, 120, 215)  # the same blue as on Windows

NAMESPACE = "select-to-speech-region"

LAYER_OVERLAY = 3
ANCHOR_ALL = 1 | 2 | 4 | 8
KEYBOARD_EXCLUSIVE = 1
SHM_XRGB8888 = 1
CURSOR_CROSSHAIR = 8

BTN_LEFT = 0x110
BTN_RIGHT = 0x111
KEY_ESC = 1
PRESSED = 1
SEAT_POINTER = 1
SEAT_KEYBOARD = 2

# What the overlay cannot do without
REQUIRED = (
    "wl_compositor",
    "wl_subcompositor",
    "wl_shm",
    "wl_seat",
    "wl_output",
    "wp_viewporter",
    "zwlr_layer_shell_v1",
)


@dataclass
class Output:
    """A monitor: the compositor's object for it and the name it goes by."""

    proxy: Proxy
    name: str = ""
    transform: int = 0


class Session:
    """A connection to the compositor with what the capture needs bound."""

    def __init__(self, connection: Optional[Connection] = None):
        self.connection = connection if connection is not None else Connection()
        try:
            self.globals = Globals(self.connection)
            self.outputs: list[Output] = []
            if self.overlay_supported():
                self._bind_outputs()
        except Exception:
            self.close()
            raise

    def overlay_supported(self) -> bool:
        return all(self.globals.has(name) for name in REQUIRED)

    def _bind_outputs(self) -> None:
        for index in range(self.globals.count("wl_output")):
            proxy, _ = self.globals.bind("wl_output", 4, index)
            output = Output(proxy, name=f"output-{index}")
            proxy.listener = _output_listener(output)
            self.outputs.append(output)
        self.connection.roundtrip()

    def close(self) -> None:
        self.connection.close()


def _output_listener(output: Output):
    def on_event(event: str, *args: Any) -> None:
        if event == "name" and args[0]:
            output.name = args[0]
        elif event == "geometry":
            output.transform = args[7]

    return on_event


def shm_buffer(session_shm: Proxy, pixels: bytes, width: int, height: int) -> Proxy:
    """A buffer of the compositor holding ``pixels`` (4 bytes each: blue, green,
    red, unused)."""
    size = width * height * 4
    fd = os.memfd_create("select-to-speech", os.MFD_CLOEXEC)
    try:
        os.ftruncate(fd, size)
        with mmap.mmap(fd, size) as memory:
            memory[:] = pixels[:size]
        pool = session_shm.request("create_pool", fd, size)
        assert pool is not None
        buffer = pool.request("create_buffer", 0, width, height, width * 4, SHM_XRGB8888)
        pool.request("destroy")
        assert buffer is not None
        return buffer
    finally:
        os.close(fd)


def logical_rect(rect: Rect, scale: float, width: int, height: int) -> tuple[int, int, int, int]:
    """A rectangle of the photograph as left, top, width, height in the surface's
    whole logical pixels, grown to cover every pixel it touches."""
    left, top, right, bottom = rect
    x0, y0 = int(left / scale), int(top / scale)
    x1 = min(width, -int(-right / scale // 1))
    y1 = min(height, -int(-bottom / scale // 1))
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0)


@dataclass
class _Piece:
    """A sub-surface of the overlay: the bright rectangle or a side of its border."""

    surface: Proxy
    subsurface: Proxy
    viewport: Proxy
    buffer: Proxy
    shown: bool = False


@dataclass
class _Screen:
    """The overlay on one monitor."""

    output: Output
    image: Any
    selection: Selection
    surface: Proxy
    layer_surface: Proxy
    viewport: Proxy
    dim: Proxy
    highlight: _Piece
    border: list[_Piece] = field(default_factory=list)
    # Logical size given by the compositor; 0 until it configures the surface
    width: int = 0
    height: int = 0

    @property
    def scale(self) -> float:
        return self.image.size[0] / self.width if self.width else 1.0


class RegionOverlay:
    """Shows the photographs and lets the user drag a rectangle on one of them."""

    def __init__(self, session: Session):
        self._session = session
        self._connection = session.connection
        self._screens: list[_Screen] = []
        self._by_surface: dict[int, _Screen] = {}
        self._focus: Optional[_Screen] = None
        self._dragging: Optional[_Screen] = None
        self._position = (0.0, 0.0)
        self._result: Optional[tuple[str, Rect]] = None
        self._done = False
        self._cursor_device: Optional[Proxy] = None

    # --- Setting up -------------------------------------------------------------

    def _bind(self) -> None:
        g = self._session.globals
        self._compositor, _ = g.bind("wl_compositor", 4)
        self._subcompositor, _ = g.bind("wl_subcompositor", 1)
        self._shm, _ = g.bind("wl_shm", 1)
        self._viewporter, _ = g.bind("wp_viewporter", 1)
        self._layer_shell, _ = g.bind("zwlr_layer_shell_v1", 1)
        self._seat, _ = g.bind("wl_seat", 5)
        self._seat.listener = self._on_seat
        self._pointer: Optional[Proxy] = None
        self._keyboard: Optional[Proxy] = None
        self._cursor_shapes: Optional[Proxy] = None
        if g.has("wp_cursor_shape_manager_v1"):
            self._cursor_shapes, _ = g.bind("wp_cursor_shape_manager_v1", 1)
        # Sub-surfaces take no input: the pointer stays on the photograph under them
        self._no_input = self._compositor.request("create_region")

    def _on_seat(self, event: str, *args: Any) -> None:
        if event != "capabilities":
            return
        if args[0] & SEAT_POINTER and self._pointer is None:
            self._pointer = self._seat.request("get_pointer")
            assert self._pointer is not None
            self._pointer.listener = self._on_pointer
            if self._cursor_shapes is not None:
                self._cursor_device = self._cursor_shapes.request("get_pointer", self._pointer)
        if args[0] & SEAT_KEYBOARD and self._keyboard is None:
            self._keyboard = self._seat.request("get_keyboard")
            assert self._keyboard is not None
            self._keyboard.listener = self._on_keyboard

    def _piece(self, parent: Proxy, buffer: Proxy) -> _Piece:
        surface = self._compositor.request("create_surface")
        assert surface is not None
        subsurface = self._subcompositor.request("get_subsurface", surface, parent)
        viewport = self._viewporter.request("get_viewport", surface)
        assert subsurface is not None and viewport is not None
        surface.request("set_input_region", self._no_input)
        return _Piece(surface, subsurface, viewport, buffer)

    def _add_screen(self, output: Output, image: Any, border_buffer: Proxy) -> None:
        from PIL import ImageEnhance

        image = image.convert("RGB")
        width, height = image.size
        bright = shm_buffer(self._shm, image.tobytes("raw", "BGRX"), width, height)
        dimmed = ImageEnhance.Brightness(image).enhance(DIM)
        dim = shm_buffer(self._shm, dimmed.tobytes("raw", "BGRX"), width, height)

        surface = self._compositor.request("create_surface")
        assert surface is not None
        layer_surface = self._layer_shell.request(
            "get_layer_surface", surface, output.proxy, LAYER_OVERLAY, NAMESPACE
        )
        viewport = self._viewporter.request("get_viewport", surface)
        assert layer_surface is not None and viewport is not None
        screen = _Screen(
            output=output,
            image=image,
            selection=Selection(width, height),
            surface=surface,
            layer_surface=layer_surface,
            viewport=viewport,
            dim=dim,
            highlight=self._piece(surface, bright),
        )
        screen.border = [self._piece(surface, border_buffer) for _ in range(4)]
        layer_surface.listener = lambda event, *args: self._on_layer_surface(screen, event, *args)
        layer_surface.request("set_anchor", ANCHOR_ALL)
        # -1: cover the panels too, instead of being moved away from them
        layer_surface.request("set_exclusive_zone", -1)
        layer_surface.request("set_keyboard_interactivity", KEYBOARD_EXCLUSIVE)
        surface.request("commit")
        self._screens.append(screen)
        self._by_surface[surface.id] = screen

    # --- Events -----------------------------------------------------------------

    def _on_layer_surface(self, screen: _Screen, event: str, *args: Any) -> None:
        if event == "closed":
            logger.info("The compositor closed the selection overlay")
            self._finish(None)
            return
        if event != "configure":
            return
        serial, width, height = args
        screen.layer_surface.request("ack_configure", serial)
        if width == 0 or height == 0:
            return
        screen.width, screen.height = width, height
        screen.viewport.request("set_destination", width, height)
        screen.surface.request("attach", screen.dim, 0, 0)
        screen.surface.request("damage_buffer", 0, 0, *screen.image.size)
        self._draw(screen)

    def _on_pointer(self, event: str, *args: Any) -> None:
        if event == "enter":
            serial, surface_id, x, y = args
            self._focus = self._by_surface.get(surface_id)
            self._position = (x, y)
            if self._cursor_device is not None:
                self._cursor_device.request("set_shape", serial, CURSOR_CROSSHAIR)
        elif event == "leave":
            self._focus = None
        elif event == "motion":
            self._position = (args[1], args[2])
            screen = self._dragging
            if screen is not None and screen is self._focus:
                screen.selection.move(*self._photograph_point(screen))
                self._draw(screen)
        elif event == "button":
            _, _, button, state = args
            self._on_button(button, state == PRESSED)

    def _on_button(self, button: int, pressed: bool) -> None:
        if button == BTN_RIGHT and pressed:
            self._finish(None)
            return
        if button != BTN_LEFT:
            return
        if pressed:
            screen = self._focus
            if screen is None or not screen.width:
                return
            self._dragging = screen
            screen.selection.press(*self._photograph_point(screen))
            self._draw(screen)
            return
        screen = self._dragging
        self._dragging = None
        if screen is None:
            return
        screen.selection.release(*self._photograph_point(screen))
        if screen.selection.result is not None:
            self._finish((screen.output.name, screen.selection.result))
        else:
            self._draw(screen)

    def _on_keyboard(self, event: str, *args: Any) -> None:
        if event == "keymap":
            # Only Esc is read, by its key code: the layout is not needed
            if args[1] >= 0:
                os.close(args[1])
        elif event == "key" and args[2] == KEY_ESC and args[3] == PRESSED:
            self._finish(None)

    def _photograph_point(self, screen: _Screen) -> tuple[int, int]:
        """The pointer in the pixels of the monitor's photograph."""
        x, y = self._position
        return int(x * screen.scale), int(y * screen.scale)

    def _finish(self, result: Optional[tuple[str, Rect]]) -> None:
        if not self._done:
            self._result = result
            self._done = True

    # --- Drawing ----------------------------------------------------------------

    def _place(self, piece: _Piece, box: Optional[tuple[int, int, int, int]], source: Optional[tuple] = None) -> None:
        """Show ``piece`` at ``box`` (left, top, width, height in logical pixels),
        or hide it."""
        if box is None:
            if piece.shown:
                piece.surface.request("attach", None, 0, 0)
                piece.surface.request("commit")
                piece.shown = False
            return
        left, top, width, height = box
        piece.subsurface.request("set_position", left, top)
        if source is not None:
            piece.viewport.request("set_source", *source)
        piece.viewport.request("set_destination", width, height)
        if not piece.shown:
            piece.surface.request("attach", piece.buffer, 0, 0)
            piece.shown = True
        piece.surface.request("damage", 0, 0, width, height)
        piece.surface.request("commit")

    def _draw(self, screen: _Screen) -> None:
        rect = screen.selection.rect
        if rect is None or not screen.width:
            self._place(screen.highlight, None)
            for side in screen.border:
                self._place(side, None)
        else:
            scale = screen.scale
            left, top, width, height = logical_rect(rect, scale, screen.width, screen.height)
            source = (left * scale, top * scale, width * scale, height * scale)
            self._place(screen.highlight, (left, top, width, height), source)
            b = BORDER_PX
            sides = [
                (left, top, width, b),
                (left, top + height - b, width, b),
                (left, top, b, height),
                (left + width - b, top, b, height),
            ]
            for piece, box in zip(screen.border, sides):
                self._place(piece, box)
        # Sub-surfaces change together with their parent
        screen.surface.request("commit")

    # --- The selection ----------------------------------------------------------

    def select(self, photographs: dict[str, Any], timeout_s: float) -> Optional[tuple[str, Rect]]:
        """Show each monitor's photograph (by the monitor's name) and wait for the
        user. Returns the monitor's name and the rectangle in its photograph's
        pixels, or None if cancelled."""
        self._bind()
        r, g, b = BORDER_COLOR
        border_buffer = shm_buffer(self._shm, bytes([b, g, r, 255]), 1, 1)
        for output in self._session.outputs:
            image = photographs.get(output.name)
            if image is not None:
                self._add_screen(output, image, border_buffer)
        if not self._screens:
            raise WaylandError("no monitor has a photograph to show")
        try:
            deadline = time.monotonic() + timeout_s
            while not self._done:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.info("Screen selection timed out")
                    break
                self._connection.dispatch(min(remaining, 1.0))
            return self._result
        finally:
            self._close()

    def _close(self) -> None:
        try:
            for screen in self._screens:
                screen.layer_surface.request("destroy")
                screen.surface.request("destroy")
            self._connection.roundtrip(1.0)
        except Exception as e:
            logger.debug(f"Closing the selection overlay: {e}")
