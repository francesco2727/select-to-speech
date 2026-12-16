"""Text → phonemes for the Sherpa-ONNX voices (Kokoro and Piper).

sherpa-onnx 2.x no longer contains espeak-ng: it only runs the acoustic model on
the phonemes it is given (``GenerationConfig.phoneme_codepoints``). This module
produces them, the way sherpa-onnx 1.x did internally:

espeak-ng (shipped by the ``espeakng-loader`` package) converts every language,
English included, and decides where clauses and sentences end.
"""

import ctypes
import logging
import re
import sys
import threading
import unicodedata
from typing import Optional, Protocol

logger = logging.getLogger(__name__)


class PhonemizerUnavailable(RuntimeError):
    """espeak-ng could not be loaded, or does not have the requested voice."""


# ── Splitting ─────────────────────────────────────────────────────────────────

_SENTENCE_END = ".!?…"
_CLAUSE_END = ",;:—"
# A clause ends at punctuation followed by white space (so "3.5", "12,50" and
# "example.com" stay whole) or at the end of the text.
_RE_CLAUSE_BREAK = re.compile(rf"(?<=[{re.escape(_SENTENCE_END + _CLAUSE_END)}])\s+")
# The end of a sentence, with the quotes and brackets closing after it
_RE_SENTENCE_BREAK = re.compile(rf"([{re.escape(_SENTENCE_END)}][\"'”’)\]]*)\s+")
# CJK sentence punctuation is not followed by a space
_RE_CJK_SENTENCE_BREAK = re.compile(r"(?<=[。！？])")
# "(en)" / "(it)": espeak-ng marks where it switched language inside a clause
_RE_LANGUAGE_FLAG = re.compile(r"\([a-z]{2,3}(?:-[a-z0-9-]+)?\)")
_RE_SPACES = re.compile(r"\s+")


def split_sentences(text: str, max_chars: int = 400) -> list[str]:
    """Split text into sentences, so that speech starts (and stops) promptly.

    A sentence longer than ``max_chars`` is split again at its clauses.
    """
    sentences: list[str] = []
    for part in _RE_SENTENCE_BREAK.sub("\\1\n", text.strip()).split("\n"):
        for sentence in _RE_CJK_SENTENCE_BREAK.split(part):
            sentence = sentence.strip()
            if not sentence:
                continue
            if len(sentence) <= max_chars:
                sentences.append(sentence)
                continue
            current = ""
            for clause in _RE_CLAUSE_BREAK.split(sentence):
                if current and len(current) + len(clause) + 1 > max_chars:
                    sentences.append(current)
                    current = clause
                else:
                    current = f"{current} {clause}" if current else clause
            if current:
                sentences.append(current)
    return sentences


# What ends a clause → the pause mark given to the voice (as piper-phonemize did
# inside sherpa-onnx 1.x: a colon pauses like a comma, a dash like a semicolon)
_PAUSE_MARKS = {
    ".": ".", "。": ".", "।": ".", "۔": ".",
    "?": "?", "？": "?", "؟": "?",
    "!": "!", "！": "!",
    ",": ",", "，": ",", "、": ",", "،": ",", ":": ",", "：": ",",
    ";": ";", "；": ";", "؛": ";", "—": ";", "–": ";",
}  # fmt: skip
_CLOSERS = "\"'”’»)]"


def _pause_mark(consumed: str, voice: str) -> str:
    """Pause mark of a clause, from the text espeak-ng consumed for it."""
    consumed = consumed.rstrip().rstrip(_CLOSERS).rstrip()
    if not consumed:
        return ""
    last = consumed[-1]
    if last == ";" and voice.startswith("el"):
        return "?"  # the Greek question mark
    return _PAUSE_MARKS.get(last, "")


def _join_sentences(clauses: list[tuple[str, str]]) -> list[str]:
    """Group ``(phonemes, pause mark)`` clauses into one string per sentence."""
    sentences: list[str] = []
    current: list[str] = []
    for phonemes, mark in clauses:
        if not phonemes:
            continue
        current.append(phonemes + mark)
        if mark and mark in _SENTENCE_END:
            sentences.append(" ".join(current))
            current = []
    if current:
        sentences.append(" ".join(current))
    return sentences


# ── espeak-ng ─────────────────────────────────────────────────────────────────


class EspeakLibrary(Protocol):
    """What the phonemizer needs from espeak-ng (a fake in the tests)."""

    def set_voice(self, voice: str) -> bool: ...

    def clauses(self, text: str) -> list[tuple[str, str]]:
        """``[(phonemes of a clause, the text consumed for it), ...]``."""
        ...


_AUDIO_OUTPUT_RETRIEVAL = 1  # no audio device is opened
_ESPEAK_CHARS_UTF8 = 1
_ESPEAK_PHONEMES_IPA = 0x02


def _c_path(path: str) -> bytes:
    """A path espeak-ng can open: it takes ``char*``, in the ANSI code page on Windows."""
    if sys.platform == "win32":
        if not path.isascii():
            from .windows.process import short_path

            path = short_path(path)
        return path.encode("mbcs", errors="replace")
    return path.encode("utf-8")


class CtypesEspeak:
    """The espeak-ng shared library of the ``espeakng-loader`` package."""

    def __init__(self) -> None:
        try:
            import espeakng_loader

            library_path = espeakng_loader.get_library_path()
            data_path = espeakng_loader.get_data_path()
            self._lib = ctypes.CDLL(library_path)
        except Exception as exc:  # ImportError, OSError, RuntimeError (no data)
            raise PhonemizerUnavailable(f"espeak-ng cannot be loaded: {exc}") from exc

        lib = self._lib
        lib.espeak_Initialize.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        lib.espeak_Initialize.restype = ctypes.c_int
        lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
        lib.espeak_SetVoiceByName.restype = ctypes.c_int
        lib.espeak_TextToPhonemes.argtypes = [
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.c_int,
            ctypes.c_int,
        ]
        lib.espeak_TextToPhonemes.restype = ctypes.c_char_p

        if lib.espeak_Initialize(_AUDIO_OUTPUT_RETRIEVAL, 0, _c_path(data_path), 0) <= 0:
            raise PhonemizerUnavailable(
                f"espeak-ng could not be initialized with the data in {data_path}"
            )

    def set_voice(self, voice: str) -> bool:
        return self._lib.espeak_SetVoiceByName(voice.encode("utf-8")) == 0

    def clauses(self, text: str) -> list[tuple[str, str]]:
        # espeak-ng converts one clause per call and moves the pointer forward,
        # one character into the next clause
        raw = text.encode("utf-8")
        buffer = ctypes.create_string_buffer(raw)
        base = ctypes.addressof(buffer)
        pointer = ctypes.c_void_p(base)
        start = 0
        found = []
        while pointer.value:
            phonemes = self._lib.espeak_TextToPhonemes(
                ctypes.byref(pointer), _ESPEAK_CHARS_UTF8, _ESPEAK_PHONEMES_IPA
            )
            if pointer.value:
                end = pointer.value - base
                consumed = raw[start:end].decode("utf-8", errors="ignore")[:-1]
            else:
                end = len(raw)
                consumed = raw[start:end].decode("utf-8", errors="ignore")
            start = end
            found.append(
                (phonemes.decode("utf-8", errors="ignore") if phonemes else "", consumed)
            )
        return found


class EspeakPhonemizer:
    """Phonemes (IPA) of a text, in the voice of a language.

    espeak-ng keeps its voice in global state: one lock serializes every use.
    """

    def __init__(self, library: Optional[EspeakLibrary] = None) -> None:
        self._library = library
        self._lock = threading.Lock()
        self._voice: Optional[str] = None

    def _clauses(self, text: str, voice: str) -> list[tuple[str, str]]:
        with self._lock:
            if self._library is None:
                self._library = CtypesEspeak()
            if voice != self._voice:
                if not self._library.set_voice(voice):
                    self._voice = None
                    raise PhonemizerUnavailable(f"espeak-ng has no voice '{voice}'")
                self._voice = voice
            return self._library.clauses(text)

    @staticmethod
    def _clean(phonemes: str) -> str:
        # "(en)": espeak-ng marks where it switched language. "-": newer espeak-ng
        # data writes some schwas as "ə-", which the voices were not trained with.
        phonemes = _RE_LANGUAGE_FLAG.sub("", phonemes).replace("-", "")
        # Decomposed, as the tables of the Piper and Kokoro models expect
        phonemes = unicodedata.normalize("NFD", phonemes)
        return _RE_SPACES.sub(" ", phonemes).strip()

    def available(self) -> bool:
        """Whether espeak-ng loads (for ``--check``)."""
        try:
            self._clauses("a", "en-us")
            return True
        except PhonemizerUnavailable:
            return False

    def phonemize(self, text: str, voice: str) -> list[str]:
        """One phoneme string per sentence, with the marks that make pauses."""
        return _join_sentences(
            [
                (self._clean(phonemes), _pause_mark(consumed, voice))
                for phonemes, consumed in self._clauses(text, voice)
            ]
        )


_shared: Optional[EspeakPhonemizer] = None
_shared_lock = threading.Lock()


def shared_phonemizer() -> EspeakPhonemizer:
    """The phonemizer of the process (espeak-ng is initialized once)."""
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = EspeakPhonemizer()
        return _shared
