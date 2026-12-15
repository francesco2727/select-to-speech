"""Pointer, monitor and UI Automation text on Windows, with fakes (runs anywhere)."""

import sys

import pytest

from select_to_speech.pointer_reader import Pointer, Rect
from select_to_speech.windows.pointer import (
    MAX_PARAGRAPH_CHARS,
    TEXT_UNIT_LINE,
    UIA_BUTTON,
    UIA_HYPERLINK,
    WindowsAccessibility,
    WindowsScreen,
)

UIA_PANE = 50033
UIA_IMAGE = 50006
UIA_DOCUMENT = 50030


class FakeWin32:
    def __init__(self, cursor=(2500, 300), monitor=(Rect(1920, 0, 2560, 1440), 1.5)):
        self._cursor = cursor
        self._monitor = monitor
        self.physical = False
        self.grabs = []

    def use_physical_pixels(self):
        self.physical = True

    def cursor(self):
        return self._cursor

    def monitor(self, x, y):
        return self._monitor

    def grab(self, region):
        self.grabs.append(region)
        return "image"


def test_pointer_on_its_monitor_in_physical_pixels():
    api = FakeWin32()
    screen = WindowsScreen(api)
    assert screen.locate() == Pointer(2500, 300, Rect(1920, 0, 2560, 1440), 1.5)
    assert api.physical
    assert screen.grab(Rect(1, 2, 3, 4)) == "image"


@pytest.mark.parametrize("api", [FakeWin32(cursor=None), FakeWin32(monitor=None)])
def test_no_pointer_without_cursor_or_monitor(api):
    assert WindowsScreen(api).locate() is None


class Element:
    def __init__(self, control_type, name="", paragraph=None, parent=None, line=None):
        self.control_type = control_type
        self.name = name
        self.paragraph = paragraph  # None: no text pattern
        self.line = line
        self.parent = parent


class FakeUia:
    def __init__(self, element):
        self.element = element
        self.points = []

    def element_at(self, x, y):
        return self.element

    def parent(self, element):
        return element.parent

    def control_type(self, element):
        return element.control_type

    def name(self, element):
        return element.name

    def text_at(self, element, x, y, unit):
        self.points.append((x, y, unit))
        if unit == TEXT_UNIT_LINE:
            return element.line
        return element.paragraph


def text_at(element):
    return WindowsAccessibility(FakeUia(element)).text_at(10, 20)


def test_paragraph_of_a_document():
    document = Element(UIA_DOCUMENT, paragraph="  Un paragrafo intero.\r\n")
    assert text_at(document) == "Un paragrafo intero."


def test_paragraph_of_the_document_around_a_text_run():
    # In a web page the deepest element is a piece of text inside a link
    document = Element(UIA_DOCUMENT, paragraph="Leggi il link qui sotto.")
    link = Element(UIA_HYPERLINK, name="link", parent=document)
    assert text_at(link) == "Leggi il link qui sotto."


def test_terminal_buffer_is_read_one_line_at_a_time():
    buffer = "$ ls\r\n" * (MAX_PARAGRAPH_CHARS // 4)
    terminal = Element(UIA_DOCUMENT, paragraph=buffer, line="$ ls -la   \r\n")
    assert text_at(terminal) == "$ ls -la"


def test_name_of_a_control_without_text_pattern():
    window = Element(UIA_PANE)
    assert text_at(Element(UIA_BUTTON, name="Salva", parent=window)) == "Salva"


@pytest.mark.parametrize(
    "element",
    [
        Element(UIA_IMAGE, name="logo.png"),  # an image: read its pixels
        Element(UIA_PANE, name="Finestra"),  # a container's name is not what is shown
        Element(UIA_BUTTON, name="   "),
        Element(UIA_DOCUMENT, paragraph=""),  # a document with nothing at this point
        None,
    ],
)
def test_nothing_for_ocr_to_read_instead(element):
    assert text_at(element) is None


def test_empty_text_pattern_does_not_fall_back_to_ancestors():
    document = Element(UIA_DOCUMENT, paragraph="Altro testo")
    edit = Element(UIA_DOCUMENT, paragraph="", parent=document)
    assert text_at(edit) is None


@pytest.mark.skipif(sys.platform != "win32", reason="needs UI Automation")
def test_hand_declared_interfaces_match_the_type_library():
    """The methods declared by hand must sit where UIAutomationClient puts them."""
    import comtypes.client

    from select_to_speech.windows.pointer import _declare_uia

    def names(interface):
        # Placeholders for properties are named get_X; the library names them X
        return [m.name.removeprefix("_").removeprefix("get_") for m in interface._methods_]

    generated = comtypes.client.GetModule("UIAutomationCore.dll")
    for name, ours in _declare_uia().items():
        theirs = getattr(generated, name)
        assert names(ours) == names(theirs)[: len(ours._methods_)], name
        assert ours._iid_ == theirs._iid_, name
