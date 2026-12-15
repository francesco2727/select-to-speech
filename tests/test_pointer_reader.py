"""Reading the paragraph under the pointer: geometry and OCR, with fakes (runs anywhere)."""

from unittest.mock import MagicMock

import pytest

from select_to_speech.ocr_engine import OcrWord, parse_tsv
from select_to_speech.pointer_reader import (
    OcrUnavailable,
    Pointer,
    PointerReader,
    PointerUnavailable,
    Rect,
    make_tesseract_ocr,
    paragraph_at,
    pointer_unavailable_message,
    region_around,
)

TSV_HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"


def word(text, left, top, block=1, par=1, line=1, width=None, height=20):
    return OcrWord(text, left, top, width or 10 * len(text), height, block, par, line, 95.0)


# Two paragraphs: the first on two lines, the second below it
WORDS = [
    word("Primo", 100, 100),
    word("paragrafo", 160, 100),
    word("continua", 100, 125, line=2),
    word("qui.", 190, 125, line=2),
    word("Secondo", 100, 200, par=2, line=3),
    word("blocco.", 180, 200, par=2, line=3),
]


# --- Tesseract TSV --------------------------------------------------------------------


def test_parse_tsv_keeps_only_words_with_text():
    tsv = "\n".join(
        [
            TSV_HEADER,
            "1\t1\t0\t0\t0\t0\t0\t0\t800\t600\t-1\t",
            "4\t1\t1\t1\t1\t0\t10\t10\t200\t20\t-1\t",
            "5\t1\t1\t1\t1\t1\t10\t10\t50\t20\t96.5\tCiao",
            "5\t1\t1\t1\t1\t2\t70\t10\t50\t20\t95\t  ",
            "5\t1\t2\t1\t3\t1\t10\t50\t60\t20\t91\tmondo",
            "5\tbroken",
        ]
    )
    assert parse_tsv(tsv) == [
        OcrWord("Ciao", 10, 10, 50, 20, 1, 1, 1, 96.5),
        OcrWord("mondo", 10, 50, 60, 20, 2, 1, 3, 91.0),
    ]


# --- The paragraph under a point ------------------------------------------------------


def test_point_on_a_word_gives_its_whole_paragraph():
    paragraph = paragraph_at(WORDS, 195, 130)  # on "qui."
    assert paragraph.text == "Primo paragrafo\ncontinua qui."
    assert paragraph.box == Rect(100, 100, 150, 45)


def test_point_between_words_picks_the_nearest():
    assert paragraph_at(WORDS, 155, 110).text.startswith("Primo")  # gap in the line
    assert paragraph_at(WORDS, 150, 222).text == "Secondo blocco."  # just below


def test_point_away_from_text_gives_nothing():
    assert paragraph_at(WORDS, 600, 400) is None
    assert paragraph_at([], 10, 10) is None


# --- The region photographed ----------------------------------------------------------


SCREEN = Rect(0, 0, 1920, 1080)


def test_region_is_centred_on_the_pointer_and_scaled():
    assert region_around(Pointer(960, 540, SCREEN, 1.0)) == Rect(460, 340, 1000, 400)
    big = Rect(0, 0, 3840, 2160)
    assert region_around(Pointer(1920, 1080, big, 1.5)) == Rect(1170, 780, 1500, 600)
    assert region_around(Pointer(960, 540, SCREEN, 1.0), 2.5) == Rect(0, 40, 1920, 1000)


def test_region_stays_inside_the_screen():
    assert region_around(Pointer(5, 1075, SCREEN, 1.0)) == Rect(0, 680, 1000, 400)
    second = Rect(1920, 0, 800, 300)  # a monitor right of the first, smaller than the region
    assert region_around(Pointer(1930, 10, second, 1.0)) == Rect(1920, 0, 800, 300)


# --- The reader -----------------------------------------------------------------------


class FakeScreen:
    def __init__(self, pointer):
        self.pointer = pointer
        self.regions = []

    def locate(self):
        return self.pointer

    def grab(self, region):
        self.regions.append(region)
        return ("image", region)


def ocr_returning(*results):
    """OCR that returns the given word lists, in the photograph's own pixels."""
    calls = list(results)
    ocr = MagicMock(side_effect=lambda image, scale: calls.pop(0))
    return ocr


def test_ocr_words_are_brought_back_to_screen_coordinates():
    screen = FakeScreen(Pointer(960, 540, SCREEN, 1.0))
    region = Rect(460, 340, 1000, 400)
    # 'Ciao mondo' at the centre of the region, i.e. under the pointer
    ocr = ocr_returning([word("Ciao", 490, 190), word("mondo", 540, 190)])
    reading = PointerReader(screen, ocr).read()
    assert reading.text == "Ciao mondo"
    assert reading.source == "ocr"
    assert screen.regions == [region]
    ocr.assert_called_once_with(("image", region), 1.0)


def test_paragraph_cut_by_the_region_is_read_again_on_a_larger_one():
    screen = FakeScreen(Pointer(960, 540, SCREEN, 1.0))
    # The paragraph starts at the left edge of the region: it may go on beyond it
    cut = [word("metà", 0, 190, width=500), word("frase", 500, 190)]
    larger = Rect(0, 40, 1920, 1000)
    # In the larger region the pointer (960, 540) is at (960, 500)
    whole = [word("Una", 200, 490), word("frase", 250, 490, width=760)]
    reading = PointerReader(screen, ocr_returning(cut, whole)).read()
    assert reading.text == "Una frase"
    assert screen.regions == [Rect(460, 340, 1000, 400), larger]


def test_paragraph_at_the_screen_edge_is_not_read_again():
    screen = FakeScreen(Pointer(5, 540, SCREEN, 1.0))
    ocr = ocr_returning([word("Bordo", 0, 190)])
    assert PointerReader(screen, ocr).read().text == "Bordo"
    assert len(screen.regions) == 1


def test_no_text_under_the_pointer():
    screen = FakeScreen(Pointer(960, 540, SCREEN, 1.0))
    assert PointerReader(screen, ocr_returning([])).read() is None


def test_pointer_not_located_raises():
    with pytest.raises(PointerUnavailable):
        PointerReader(FakeScreen(None), ocr_returning()).read()


def test_accessibility_text_comes_first():
    screen = FakeScreen(Pointer(960, 540, SCREEN, 1.0))
    accessibility = MagicMock()
    accessibility.text_at.return_value = "  Testo esatto  "
    ocr = ocr_returning()
    reading = PointerReader(screen, ocr, accessibility).read()
    assert reading.text == "Testo esatto"
    assert reading.source == "accessibility"
    accessibility.text_at.assert_called_once_with(960, 540)
    ocr.assert_not_called()
    assert screen.regions == []


@pytest.mark.parametrize("found", [None, "   ", RuntimeError("COM error")])
def test_ocr_when_accessibility_has_nothing(found):
    screen = FakeScreen(Pointer(960, 540, SCREEN, 1.0))
    accessibility = MagicMock()
    if isinstance(found, Exception):
        accessibility.text_at.side_effect = found
    else:
        accessibility.text_at.return_value = found
    ocr = ocr_returning([word("Pixel", 490, 190)])
    assert PointerReader(screen, ocr, accessibility).read().source == "ocr"


def test_unavailable_message_falls_back_to_english():
    assert pointer_unavailable_message("xx") == pointer_unavailable_message("en")
    assert "puntatore" in pointer_unavailable_message("it")


# --- Tesseract adapter ----------------------------------------------------------------


class FakeImage:
    def __init__(self, size):
        self.size = size
        self.saved = None

    def resize(self, size, _filter):
        return FakeImage(size)

    def save(self, path, fmt):
        self.saved = (path, fmt)


def test_tesseract_ocr_enlarges_small_screens_and_scales_boxes_back(tmp_path):
    pytest.importorskip("PIL")
    engine = MagicMock()
    engine.is_ready.return_value = True
    engine.extract_words.return_value = [word("Ciao", 200, 100, width=80, height=40)]
    path = tmp_path / "p.png"
    ocr = make_tesseract_ocr(engine, lambda: path, lambda: "ita")

    words = ocr(FakeImage((700, 350)), 1.0)
    assert words == [word("Ciao", 100, 50, width=40, height=20)]
    engine.extract_words.assert_called_once_with(path, languages="ita")

    engine.extract_words.reset_mock()
    engine.extract_words.return_value = [word("Ciao", 200, 100)]
    assert ocr(FakeImage((700, 350)), 2.0) == [word("Ciao", 200, 100)]


def test_tesseract_ocr_without_tesseract_raises(tmp_path):
    engine = MagicMock()
    engine.is_ready.return_value = False
    ocr = make_tesseract_ocr(engine, lambda: tmp_path / "p.png", lambda: None)
    with pytest.raises(OcrUnavailable):
        ocr(FakeImage((10, 10)), 1.0)
