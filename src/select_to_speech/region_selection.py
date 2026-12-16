"""The rectangle dragged over a photograph of the screen, on every platform."""

from typing import Optional

# left, top, right, bottom in pixels of the photograph; right and bottom are excluded
Rect = tuple[int, int, int, int]


class Selection:
    """The rectangle being dragged over a ``width`` x ``height`` photograph."""

    # A smaller rectangle is a click or a slip of the hand, not a region to read
    MIN_SIZE = 8

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self._anchor: Optional[tuple[int, int]] = None
        # What is highlighted now
        self.rect: Optional[Rect] = None
        # The chosen region; None while choosing and when cancelled
        self.result: Optional[Rect] = None
        self.done = False

    def _clamp(self, x: int, y: int) -> tuple[int, int]:
        return (
            min(max(x, 0), self.width - 1),
            min(max(y, 0), self.height - 1),
        )

    def _span(self, x: int, y: int) -> Rect:
        assert self._anchor is not None
        ax, ay = self._anchor
        x, y = self._clamp(x, y)
        return (min(ax, x), min(ay, y), max(ax, x) + 1, max(ay, y) + 1)

    def press(self, x: int, y: int) -> None:
        if self.done:
            return
        self._anchor = self._clamp(x, y)
        self.rect = None

    def move(self, x: int, y: int) -> None:
        if self.done or self._anchor is None:
            return
        self.rect = self._span(x, y)

    def release(self, x: int, y: int) -> None:
        if self.done or self._anchor is None:
            return
        left, top, right, bottom = rect = self._span(x, y)
        self._anchor = None
        if right - left < self.MIN_SIZE or bottom - top < self.MIN_SIZE:
            # Stay open: the user can drag again
            self.rect = None
            return
        self.rect = self.result = rect
        self.done = True

    def cancel(self) -> None:
        if self.done:
            return
        self._anchor = None
        self.rect = self.result = None
        self.done = True
