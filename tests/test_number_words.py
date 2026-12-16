"""Numbers written out in words for the models that read characters (Supertonic)."""

import pytest

from select_to_speech import number_words
from select_to_speech.config import VoiceConfig


def _read(text: str, language: str = "it") -> str:
    """The text as the Supertonic engine hands it to its model."""
    from select_to_speech.tts_engine import SupertonicEngine

    engine = SupertonicEngine(VoiceConfig(engine="supertonic"))
    return engine.preprocess_text(text, language).strip()


@pytest.mark.parametrize(
    "written, spoken",
    [
        ("Ho 3 gatti e 21 cani.", "Ho tre gatti e ventuno cani."),
        ("Nel 1998 è nato.", "Nel mille novecento novantotto è nato."),
        ("Sono 1.250.000 abitanti.", "Sono un milione e duecentocinquantamila abitanti."),
        ("Pesa 2,5 kg.", "Pesa due virgola cinque chili."),
        ("Pesa 2.5 kg.", "Pesa due virgola cinque chili."),
        ("Pesa 1 kg.", "Pesa un chilo."),
        ("Va a 120 km/h.", "Va a centoventi chilometri all'ora."),
        ("Sono 0,05 g.", "Sono zero virgola zero cinque grammi."),
        ("Vale 3,14159.", "Vale tre virgola uno quattro uno cinque nove."),
        ("Sono le 15:30.", "Sono le quindici e trenta."),
        ("Alle 9:00 e alle 8:05.", "Alle nove e alle otto e cinque."),
        ("Il 3º piano, la 2ª volta.", "Il terzo piano, la seconda volta."),
        ("Il 25/12/2024.", "Il venticinque dicembre duemila ventiquattro."),
        ("Il 1/5/2024.", "Il primo maggio duemila ventiquattro."),
        ("Il 2024-12-25.", "Il venticinque dicembre duemila ventiquattro."),
        ("Costa 12,50 €.", "Costa dodici euro e cinquanta."),
        ("Costa € 1.299,99.", "Costa mille duecento novantanove euro e novantanove."),
        ("Costa 1234 euro.", "Costa mille duecento trentaquattro euro."),
        ("Nel 2002 e nel 1992.", "Nel duemila due e nel mille novecento novantadue."),
        ("Sono 102 e 222.", "Sono centodue e duecento ventidue."),
        ("Il 25% degli utenti.", "Il venticinque percento degli utenti."),
        ("Fa -5 °C.", "Fa meno cinque gradi."),
        ("Versione 1.2.3.", "Versione uno, due, tre."),
        ("Un foglio A4 e un MP3.", "Un foglio A quattro e un MP tre."),
        ("CAP 00184.", "CAP zero zero uno otto quattro."),
        ("Chiama il +39 347 1234567.", "Chiama il più tre nove, tre quattro sette, uno due tre quattro cinque sei sette."),
    ],
)
def test_italian_numbers_are_written_out(written, spoken):
    assert " ".join(_read(written).split()) == spoken


@pytest.mark.parametrize(
    "language, written, spoken",
    [
        ("en", "In 1998 it weighed 2.5 kg.", "In nineteen ninety-eight it weighed two point five kilograms."),
        ("en", "It cost 1,250 dollars at 3:05.", "It cost one thousand, two hundred and fifty dollars at three oh five."),
        ("en", "The 3rd on 12/25/2024.", "The third on December twenty-fifth, twenty twenty-four."),
        ("fr", "Le 1er à 15:30, 2,5 kg.", "Le premier à quinze heures trente, deux virgule cinq kilos."),
        ("es", "El 3º día a las 15:30, 2,5 kg.", "El tercer día a las quince y treinta, dos coma cinco kilos."),
        ("de", "Im Jahr 1998.", "Im Jahr eintausend neunhundert achtundneunzig."),
        ("ja", "1998年", "千九百九十八年"),
        ("tr", "2,5", "iki virgül beş"),
    ],
)
def test_numbers_in_other_languages(language, written, spoken):
    assert " ".join(_read(written, language).split()) == spoken


def test_language_without_number_words_keeps_its_digits():
    """num2words has no Greek: the digits are left to the model, as before."""
    assert not number_words.supports("el")
    assert _read("Το 1998 και 2,5.", "el") == "Το 1998 και 2,5."


def test_what_cannot_be_converted_stays_as_written(monkeypatch):
    def broken(number, to="cardinal"):
        raise ValueError("no")

    monkeypatch.setattr(number_words, "_converter", lambda lang: broken)
    monkeypatch.setattr(number_words, "_decimal_word", lambda lang: None)
    assert number_words.spell_numbers("Ho 3 gatti alle 15:30.", "it") == "Ho 3 gatti alle 15:30."
    assert number_words.prepare("Il 25/12/2024 alle 15:30.", "it") == "Il 25/12/2024 alle 15:30."


def test_only_supertonic_writes_numbers_out():
    """Kokoro and Piper give the digits to espeak-ng, which reads them."""
    from select_to_speech.tts_engine import KokoroEngine

    engine = KokoroEngine(VoiceConfig())
    assert engine.preprocess_text("Ho 3 gatti.", "it") == "Ho 3 gatti."
