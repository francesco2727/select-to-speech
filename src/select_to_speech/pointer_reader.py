"""Read the paragraph under the mouse pointer.

The platform tells where the pointer is and photographs the screen around it
(``kde_pointer.py`` on KDE Plasma, ``windows/pointer.py`` on Windows); on
Windows the text can also come straight from UI Automation. Everything here works
in the physical pixels of the screen photograph, so it is the same on every
platform and is tested with fakes.
"""

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol, Sequence

from .ocr_engine import OcrWord

logger = logging.getLogger(__name__)

# Region photographed around the pointer, in logical pixels (multiplied by the
# screen scale): wide enough for most columns of text, small enough for a fast
# OCR. A paragraph that reaches its edge is read again from a region this many
# times larger, at most once.
REGION_WIDTH = 1000
REGION_HEIGHT = 400
REGION_GROWTH = 2.5

# A paragraph that ends this close to the edge of the region may go on beyond it
EDGE_MARGIN = 4


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


@dataclass(frozen=True)
class Pointer:
    """Where the pointer is, in the physical pixels of the screen photograph.

    ``bounds`` is the screen (or desktop) that can be photographed around it and
    ``scale`` its scale factor (1.0 at 100%).
    """

    x: int
    y: int
    bounds: Rect
    scale: float = 1.0


@dataclass(frozen=True)
class Paragraph:
    text: str
    box: Rect


@dataclass(frozen=True)
class PointerReading:
    text: str
    source: str  # "accessibility" or "ocr"


class PointerUnavailable(Exception):
    """The pointer position or the screen cannot be read on this desktop."""


class OcrUnavailable(Exception):
    """The text has to be recognised from the pixels, but Tesseract is missing."""


class Screen(Protocol):
    def locate(self) -> Optional[Pointer]: ...

    def grab(self, region: Rect) -> Any:
        """A photograph (Pillow image) of ``region``, in physical pixels."""
        ...


class Accessibility(Protocol):
    def text_at(self, x: int, y: int) -> Optional[str]: ...


# Spoken when the desktop gives no way to know where the pointer is (GNOME, wlroots).
POINTER_UNAVAILABLE_MESSAGES: dict[str, str] = {
    "en": "Reading under the pointer is not available on this desktop.",
    "it": "La lettura sotto il puntatore non è disponibile su questo desktop.",
    "es": "La lectura bajo el puntero no está disponible en este escritorio.",
    "fr": "La lecture sous le pointeur n'est pas disponible sur ce bureau.",
    "pt": "A leitura sob o ponteiro não está disponível nesta área de trabalho.",
}


def pointer_unavailable_message(language: str) -> str:
    return POINTER_UNAVAILABLE_MESSAGES.get(
        language, POINTER_UNAVAILABLE_MESSAGES["en"]
    )


def region_around(pointer: Pointer, growth: float = 1.0) -> Rect:
    """The region to photograph: centred on the pointer, kept inside its screen."""
    bounds = pointer.bounds
    width = min(round(REGION_WIDTH * pointer.scale * growth), bounds.width)
    height = min(round(REGION_HEIGHT * pointer.scale * growth), bounds.height)
    left = min(max(pointer.x - width // 2, bounds.left), bounds.right - width)
    top = min(max(pointer.y - height // 2, bounds.top), bounds.bottom - height)
    return Rect(left, top, width, height)


def _distance(word: OcrWord, x: float, y: float) -> float:
    dx = max(word.left - x, 0, x - word.right)
    dy = max(word.top - y, 0, y - word.bottom)
    return (dx * dx + dy * dy) ** 0.5


def paragraph_at(words: Sequence[OcrWord], x: float, y: float) -> Optional[Paragraph]:
    """The paragraph of the word under (x, y), or of the nearest word if it is
    within about a line's height; None when the point is away from any text."""
    if not words:
        return None
    nearest = min(words, key=lambda w: _distance(w, x, y))
    if _distance(nearest, x, y) > nearest.height * 1.2 + 4:
        return None

    key = (nearest.block, nearest.par)
    members = [w for w in words if (w.block, w.par) == key]
    lines: dict[int, list[str]] = {}
    for word in members:
        lines.setdefault(word.line, []).append(word.text)
    text = "\n".join(" ".join(parts) for _, parts in sorted(lines.items()))

    left = min(w.left for w in members)
    top = min(w.top for w in members)
    box = Rect(
        left,
        top,
        max(w.right for w in members) - left,
        max(w.bottom for w in members) - top,
    )
    return Paragraph(text, box)


def _cut_by_region(box: Rect, region: Rect, bounds: Rect) -> bool:
    """True if the paragraph touches a side of the region that is not the screen's
    own edge: the paragraph may go on outside the photograph."""
    m = EDGE_MARGIN
    return (
        (box.left <= region.left + m and region.left > bounds.left)
        or (box.top <= region.top + m and region.top > bounds.top)
        or (box.right >= region.right - m and region.right < bounds.right)
        or (box.bottom >= region.bottom - m and region.bottom < bounds.bottom)
    )


class PointerReader:
    """Finds the text under the pointer: from accessibility when the platform
    offers it, otherwise by OCR of the screen around the pointer.

    ``ocr(image, scale)`` reads a photograph of a screen with that scale factor and
    returns its words in the photograph's pixels.
    """

    def __init__(
        self,
        screen: Screen,
        ocr: Callable[[Any, float], list[OcrWord]],
        accessibility: Optional[Accessibility] = None,
    ):
        self.screen = screen
        self.ocr = ocr
        self.accessibility = accessibility

    def read(self) -> Optional[PointerReading]:
        """The text under the pointer, or None if there is none.

        Raises PointerUnavailable if the pointer cannot be located.
        """
        started = time.monotonic()
        pointer = self.screen.locate()
        if pointer is None:
            raise PointerUnavailable("the pointer position is not available")
        logger.info(
            f"Pointer at ({pointer.x}, {pointer.y}) on {pointer.bounds}, scale {pointer.scale}"
        )

        if self.accessibility is not None:
            try:
                text = self.accessibility.text_at(pointer.x, pointer.y)
            except Exception as e:
                logger.warning(f"Accessibility lookup failed, using OCR: {e}")
                text = None
            if text and text.strip():
                logger.info(
                    f"Text under the pointer from accessibility ({len(text)} chars, "
                    f"{time.monotonic() - started:.2f}s)"
                )
                return PointerReading(text.strip(), "accessibility")

        region = region_around(pointer)
        paragraph = self._ocr_paragraph(pointer, region)
        if (
            paragraph is not None
            and region != pointer.bounds
            and _cut_by_region(paragraph.box, region, pointer.bounds)
        ):
            logger.info("Paragraph reaches the edge of the region, reading a larger one")
            larger = region_around(pointer, REGION_GROWTH)
            paragraph = self._ocr_paragraph(pointer, larger) or paragraph

        logger.info(
            f"OCR under the pointer: {len(paragraph.text) if paragraph else 0} chars "
            f"in {time.monotonic() - started:.2f}s"
        )
        if paragraph is None or not paragraph.text.strip():
            return None
        return PointerReading(paragraph.text, "ocr")

    def _ocr_paragraph(self, pointer: Pointer, region: Rect) -> Optional[Paragraph]:
        image = self.screen.grab(region)
        words = self.ocr(image, pointer.scale)
        # Back to screen coordinates
        words = [
            OcrWord(
                w.text,
                w.left + region.left,
                w.top + region.top,
                w.width,
                w.height,
                w.block,
                w.par,
                w.line,
                w.conf,
            )
            for w in words
        ]
        return paragraph_at(words, pointer.x, pointer.y)


def upscale_factor(scale: float) -> int:
    """How much to enlarge a photograph before OCR: small text is read better big."""
    return 2 if scale < 2 else 1


def make_tesseract_ocr(
    ocr_engine: Any,
    image_path_factory: Callable[[], Any],
    languages: Callable[[], Optional[str]],
) -> Callable[[Any, float], list[OcrWord]]:
    """An ``ocr`` function for PointerReader backed by Tesseract.

    The photograph is enlarged (see upscale_factor), saved where
    ``image_path_factory`` says and read; the word boxes are brought back to the
    photograph's own pixels.
    """

    def ocr(image: Any, scale: float) -> list[OcrWord]:
        if not ocr_engine.is_ready():
            raise OcrUnavailable("Tesseract or its language packs are not installed")
        factor = upscale_factor(scale)
        if factor != 1:
            from PIL import Image

            image = image.resize(
                (image.size[0] * factor, image.size[1] * factor), Image.LANCZOS
            )
        path = image_path_factory()
        image.save(path, "PNG")
        words = ocr_engine.extract_words(path, languages=languages())
        if factor == 1:
            return words
        return [
            OcrWord(
                w.text,
                w.left // factor,
                w.top // factor,
                max(1, w.width // factor),
                max(1, w.height // factor),
                w.block,
                w.par,
                w.line,
                w.conf,
            )
            for w in words
        ]

    return ocr
