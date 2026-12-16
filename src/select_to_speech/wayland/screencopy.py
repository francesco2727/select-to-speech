"""Photographs of the monitors on wlroots compositors (Sway, Hyprland, ...).

The compositor copies a monitor into a buffer of ours (``wlr-screencopy``), which
is what ``grim`` does.
"""

import logging
import mmap
import os
import time
from typing import Any, Optional

from .client import Proxy, WaylandError
from .overlay import Output, Session

logger = logging.getLogger(__name__)

MANAGER = "zwlr_screencopy_manager_v1"
TIMEOUT_S = 5.0
FLAG_Y_INVERT = 1

# wl_shm format -> Pillow raw mode (alpha is dropped)
_RAW_MODES = {
    0: "BGRX",  # ARGB8888
    1: "BGRX",  # XRGB8888
    0x34324258: "RGBX",  # XBGR8888
    0x34324241: "RGBX",  # ABGR8888
}


def image_from_buffer(
    data: bytes, shm_format: int, width: int, height: int, stride: int, y_invert: bool, transform: int
) -> Any:
    """A Pillow image from what the compositor copied, turned upright.
    None for a format that is not handled."""
    raw_mode = _RAW_MODES.get(shm_format)
    if raw_mode is None or width <= 0 or height <= 0 or len(data) < stride * height:
        return None
    from PIL import Image

    image = Image.frombytes("RGB", (width, height), data, "raw", raw_mode, stride, 1)
    if y_invert:
        image = image.transpose(Image.FLIP_TOP_BOTTOM)
    # The copy is the monitor as it is scanned out: undo the monitor's rotation
    if transform >= 4:
        image = image.transpose(Image.FLIP_LEFT_RIGHT)
    turn = {1: Image.ROTATE_90, 2: Image.ROTATE_180, 3: Image.ROTATE_270}.get(transform % 4)
    return image.transpose(turn) if turn is not None else image


class _Copy:
    """One monitor being copied."""

    def __init__(self, shm: Proxy, frame: Proxy, version: int):
        self._shm = shm
        self._frame = frame
        self._version = version
        self._layout: Optional[tuple[int, int, int, int]] = None
        self._fd = -1
        self._buffer: Optional[Proxy] = None
        self.y_invert = False
        self.failed = False
        self.ready = False
        frame.listener = self._on_event

    def _on_event(self, event: str, *args: Any) -> None:
        if event == "buffer":
            # The first format offered that we can read
            if self._layout is None and args[0] in _RAW_MODES:
                self._layout = args
            if self._version < 3:
                self._copy()
        elif event == "buffer_done":
            self._copy()
        elif event == "flags":
            self.y_invert = bool(args[0] & FLAG_Y_INVERT)
        elif event == "ready":
            self.ready = True
        elif event == "failed":
            self.failed = True

    def _copy(self) -> None:
        if self._buffer is not None:
            return
        if self._layout is None:
            self.failed = True
            return
        shm_format, width, height, stride = self._layout
        size = stride * height
        self._fd = os.memfd_create("select-to-speech-copy", os.MFD_CLOEXEC)
        os.ftruncate(self._fd, size)
        pool = self._shm.request("create_pool", self._fd, size)
        assert pool is not None
        self._buffer = pool.request("create_buffer", 0, width, height, stride, shm_format)
        pool.request("destroy")
        self._frame.request("copy", self._buffer)

    def image(self, transform: int) -> Any:
        if not self.ready or self._layout is None:
            return None
        shm_format, width, height, stride = self._layout
        with mmap.mmap(self._fd, stride * height, prot=mmap.PROT_READ) as memory:
            data = memory[:]
        return image_from_buffer(data, shm_format, width, height, stride, self.y_invert, transform)

    def close(self) -> None:
        try:
            self._frame.request("destroy")
            if self._buffer is not None:
                self._buffer.request("destroy")
        except WaylandError:
            pass
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1


def photograph_outputs(session: Session) -> dict[str, Any]:
    """A photograph of every monitor, by its name. A monitor that cannot be
    copied is left out."""
    manager, version = session.globals.bind(MANAGER, 3)
    shm, _ = session.globals.bind("wl_shm", 1)
    copies: list[tuple[Output, _Copy]] = []
    for output in session.outputs:
        frame = manager.request("capture_output", 0, output.proxy)
        assert frame is not None
        copies.append((output, _Copy(shm, frame, version)))

    photographs: dict[str, Any] = {}
    try:
        deadline = time.monotonic() + TIMEOUT_S
        while any(not (copy.ready or copy.failed) for _, copy in copies):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning("The compositor did not copy every monitor in time")
                break
            session.connection.dispatch(remaining)
        for output, copy in copies:
            image = copy.image(output.transform)
            if image is None:
                logger.warning(f"Monitor {output.name} could not be photographed")
            else:
                photographs[output.name] = image
    finally:
        for _, copy in copies:
            copy.close()
    return photographs
