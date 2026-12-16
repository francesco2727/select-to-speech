"""Text → phonemes for the Sherpa-ONNX voices."""

import pytest

from conftest import FakeEspeak
from select_to_speech.phonemizer import (
    CtypesEspeak,
    EspeakPhonemizer,
    PhonemizerUnavailable,
    split_sentences,
)


class ClauseEspeak(FakeEspeak):
    """espeak-ng returning the clauses a test gives it, as (phonemes, consumed)."""

    def __init__(self, clauses):
        super().__init__()
        self._clauses = clauses

    def clauses(self, text):
        return list(self._clauses)


def _phonemize(clauses, voice="it"):
    return EspeakPhonemizer(ClauseEspeak(clauses)).phonemize("ignored", voice)


def test_sentences_end_where_espeak_ended_them():
    assert _phonemize(
        [("uno", "Uno, "), ("due", "due. "), ("tre", "Tre? "), ("fine", "Fine")]
    ) == ["uno, due.", "tre?", "fine"]


def test_pause_marks_follow_sherpa_onnx_1():
    """A colon pauses like a comma and a dash like a semicolon; an ellipsis and
    brackets make no pause mark, closing quotes do not hide one."""
    assert _phonemize(
        [
            ("a", "a: "),
            ("b", "b — "),
            ("c", "c… "),
            ("d", "(d) "),
            ("e", 'e!" '),
            ("f", "f。"),
        ]
    ) == ["a, b; c d e!", "f."]


def test_greek_semicolon_is_a_question_mark():
    assert _phonemize([("ti", "Τι; ")], voice="el") == ["ti?"]
    assert _phonemize([("ti", "ti; ")], voice="it") == ["ti;"]


def test_phonemes_are_cleaned():
    """Language switch flags and the hyphen of newer espeak-ng data are removed,
    accents are decomposed as the token tables of the models expect."""
    (sentence,) = _phonemize([("(en)bˈaθ(fr)  lə- ç", "x.")])
    assert sentence == "bˈaθ lə ç."


def test_clauses_without_phonemes_are_dropped():
    assert _phonemize([("", "... "), ("a", "a.")]) == ["a."]


def test_unknown_voice_is_reported():
    phonemizer = EspeakPhonemizer(FakeEspeak(voices=("it",)))
    assert phonemizer.phonemize("Ciao.", "it") == ["Ciao."]
    with pytest.raises(PhonemizerUnavailable):
        phonemizer.phonemize("Hello.", "xx")
    # The failed voice is not remembered as selected
    assert phonemizer.phonemize("Ciao.", "it") == ["Ciao."]


def test_voice_is_selected_only_when_it_changes():
    fake = FakeEspeak()
    phonemizer = EspeakPhonemizer(fake)
    for voice in ("it", "it", "en-us", "it"):
        phonemizer.phonemize("a.", voice)
    assert fake.selected == ["it", "en-us", "it"]


def test_split_sentences():
    assert split_sentences('Uno. Due! "Tre?" Costa 3.5 euro su example.com.') == [
        "Uno.",
        "Due!",
        '"Tre?"',
        "Costa 3.5 euro su example.com.",
    ]
    assert split_sentences("你好。再见！") == ["你好。", "再见！"]
    assert split_sentences("  ") == []


def test_split_sentences_breaks_long_sentences_at_clauses():
    sentence = ", ".join(["parole " * 5 + "ancora"] * 8) + "."
    parts = split_sentences(sentence, max_chars=120)
    assert len(parts) > 1
    assert all(len(part) <= 120 for part in parts)
    assert " ".join(parts) == sentence


# ── The real library (shipped by espeakng-loader on Linux and Windows) ────────


@pytest.fixture(scope="module")
def espeak():
    try:
        return EspeakPhonemizer(CtypesEspeak())
    except PhonemizerUnavailable as exc:
        pytest.skip(f"espeak-ng not available: {exc}")


def test_real_espeak_italian(espeak):
    assert espeak.phonemize("Perché la città è bella? Ci vediamo là.", "it") == [
        "perkˌe la tʃitːˈa e bˈɛlla?",
        "tʃɪ vedjˈamo lˈa.",
    ]


def test_real_espeak_keeps_numbers_and_abbreviations_whole(espeak):
    """espeak-ng, not a regular expression, decides where clauses end."""
    sentences = espeak.phonemize("The U.S. visa costs 12.50 dollars. Done.", "en-us")
    assert len(sentences) == 2
    assert "pɔɪnt" in sentences[0]


def test_real_espeak_voices_of_the_kokoro_languages(espeak):
    from select_to_speech.tts_engine import _KOKORO_LANG_CODES

    for voice in [*_KOKORO_LANG_CODES.values(), "en-gb-x-rp"]:
        if voice == "zh":
            continue  # converted by the lexicon of the model
        assert espeak.phonemize("a", voice), voice


def test_real_espeak_unknown_voice(espeak):
    with pytest.raises(PhonemizerUnavailable):
        espeak.phonemize("a", "no-such-voice")
