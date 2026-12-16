"""Numbers written out in words, for the voice models that read characters.

Kokoro and Piper are given phonemes by espeak-ng, which reads numbers by the
rules of each language. A model that is given the text itself (Supertonic) has
only what it learnt: it reads small numbers and loses parts of years, decimals,
times and units. This module writes them out first, with ``num2words``.

Two steps, around the symbol expansion of ``BaseTTSEngine.preprocess_text``
(which turns ``€`` into "euro", ``25/12/2024`` into "25 12 2024" and takes the
colon out of ``15:30``):

- ``prepare`` before it: dates, times, phone numbers and prices with cents;
- ``spell_numbers`` after it: ordinals, units and every other number.

A language num2words does not know keeps its digits; so does anything that
fails to convert. Nothing here raises.
"""

import logging
import re
import threading
from functools import lru_cache
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Languages that write 1,250.5 (the others write 1.250,5)
_DOT_DECIMAL = frozenset({"en", "ja", "ko", "hi", "zh"})
# Languages whose decimals are read digit by digit ("three point one four")
_DECIMAL_BY_DIGIT = frozenset({"en"})

# The word between the whole and the decimal part, where num2words has none or
# another one than is said (it reads 2.5 as "two, fifty" in these languages)
_DECIMAL_WORDS = {"es": "coma", "tr": "virgül", "vi": "phẩy", "ar": "فاصلة"}
# Scripts written without spaces: a number in words is not set apart
_UNSPACED = frozenset({"ja", "zh", "ko"})

# Longer than this, or starting with a zero, a number is a code or a phone
# number: read digit by digit
_MAX_CARDINAL_DIGITS = 12

_MONTHS: dict[str, tuple[str, ...]] = {
    "it": ("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
           "agosto", "settembre", "ottobre", "novembre", "dicembre"),
    "en": ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"),
    "es": ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
           "agosto", "septiembre", "octubre", "noviembre", "diciembre"),
    "fr": ("janvier", "février", "mars", "avril", "mai", "juin", "juillet",
           "août", "septembre", "octobre", "novembre", "décembre"),
}  # fmt: skip

# "and" between the whole part of a price and its cents, between hours and minutes
_AND = {"it": "e", "es": "con", "fr": "et", "en": "and"}
_TIME_AND = {"it": " e ", "es": " y ", "fr": " heures ", "pt": " e "}

# Units of measure: symbol -> (words for one, words for several)
_UNITS: dict[str, dict[str, tuple[str, str]]] = {
    "it": {
        "km/h": ("un chilometro all'ora", "chilometri all'ora"),
        "km²": ("un chilometro quadrato", "chilometri quadrati"),
        "km": ("un chilometro", "chilometri"),
        "m²": ("un metro quadrato", "metri quadrati"),
        "mq": ("un metro quadrato", "metri quadrati"),
        "m³": ("un metro cubo", "metri cubi"),
        "cm": ("un centimetro", "centimetri"),
        "mm": ("un millimetro", "millimetri"),
        "m": ("un metro", "metri"),
        "kg": ("un chilo", "chili"),
        "mg": ("un milligrammo", "milligrammi"),
        "g": ("un grammo", "grammi"),
        "ml": ("un millilitro", "millilitri"),
        "cl": ("un centilitro", "centilitri"),
        "l": ("un litro", "litri"),
        "kWh": ("un chilowattora", "chilowattora"),
        "kW": ("un chilowatt", "chilowatt"),
        "W": ("un watt", "watt"),
        "V": ("un volt", "volt"),
        "GHz": ("un gigahertz", "gigahertz"),
        "MHz": ("un megahertz", "megahertz"),
        "Hz": ("un hertz", "hertz"),
        "KB": ("un kilobyte", "kilobyte"),
        "kB": ("un kilobyte", "kilobyte"),
        "MB": ("un megabyte", "megabyte"),
        "GB": ("un gigabyte", "gigabyte"),
        "TB": ("un terabyte", "terabyte"),
        "°C": ("un grado", "gradi"),
        "°F": ("un grado Fahrenheit", "gradi Fahrenheit"),
        "°": ("un grado", "gradi"),
        "h": ("un'ora", "ore"),
        "min": ("un minuto", "minuti"),
        "px": ("un pixel", "pixel"),
    },
    "en": {
        "km/h": ("one kilometer per hour", "kilometers per hour"),
        "mph": ("one mile per hour", "miles per hour"),
        "km²": ("one square kilometer", "square kilometers"),
        "km": ("one kilometer", "kilometers"),
        "m²": ("one square meter", "square meters"),
        "m³": ("one cubic meter", "cubic meters"),
        "cm": ("one centimeter", "centimeters"),
        "mm": ("one millimeter", "millimeters"),
        "m": ("one meter", "meters"),
        "kg": ("one kilogram", "kilograms"),
        "mg": ("one milligram", "milligrams"),
        "g": ("one gram", "grams"),
        "lb": ("one pound", "pounds"),
        "oz": ("one ounce", "ounces"),
        "ft": ("one foot", "feet"),
        "ml": ("one milliliter", "milliliters"),
        "l": ("one liter", "liters"),
        "kWh": ("one kilowatt hour", "kilowatt hours"),
        "kW": ("one kilowatt", "kilowatts"),
        "W": ("one watt", "watts"),
        "V": ("one volt", "volts"),
        "GHz": ("one gigahertz", "gigahertz"),
        "MHz": ("one megahertz", "megahertz"),
        "Hz": ("one hertz", "hertz"),
        "KB": ("one kilobyte", "kilobytes"),
        "kB": ("one kilobyte", "kilobytes"),
        "MB": ("one megabyte", "megabytes"),
        "GB": ("one gigabyte", "gigabytes"),
        "TB": ("one terabyte", "terabytes"),
        "°C": ("one degree Celsius", "degrees Celsius"),
        "°F": ("one degree Fahrenheit", "degrees Fahrenheit"),
        "°": ("one degree", "degrees"),
        "h": ("one hour", "hours"),
        "min": ("one minute", "minutes"),
        "px": ("one pixel", "pixels"),
    },
    "es": {
        "km/h": ("un kilómetro por hora", "kilómetros por hora"),
        "km²": ("un kilómetro cuadrado", "kilómetros cuadrados"),
        "km": ("un kilómetro", "kilómetros"),
        "m²": ("un metro cuadrado", "metros cuadrados"),
        "m³": ("un metro cúbico", "metros cúbicos"),
        "cm": ("un centímetro", "centímetros"),
        "mm": ("un milímetro", "milímetros"),
        "m": ("un metro", "metros"),
        "kg": ("un kilo", "kilos"),
        "mg": ("un miligramo", "miligramos"),
        "g": ("un gramo", "gramos"),
        "ml": ("un mililitro", "mililitros"),
        "l": ("un litro", "litros"),
        "kWh": ("un kilovatio hora", "kilovatios hora"),
        "kW": ("un kilovatio", "kilovatios"),
        "W": ("un vatio", "vatios"),
        "V": ("un voltio", "voltios"),
        "GHz": ("un gigahercio", "gigahercios"),
        "MHz": ("un megahercio", "megahercios"),
        "Hz": ("un hercio", "hercios"),
        "KB": ("un kilobyte", "kilobytes"),
        "kB": ("un kilobyte", "kilobytes"),
        "MB": ("un megabyte", "megabytes"),
        "GB": ("un gigabyte", "gigabytes"),
        "TB": ("un terabyte", "terabytes"),
        "°C": ("un grado", "grados"),
        "°F": ("un grado Fahrenheit", "grados Fahrenheit"),
        "°": ("un grado", "grados"),
        "h": ("una hora", "horas"),
        "min": ("un minuto", "minutos"),
        "px": ("un píxel", "píxeles"),
    },
    "fr": {
        "km/h": ("un kilomètre par heure", "kilomètres par heure"),
        "km²": ("un kilomètre carré", "kilomètres carrés"),
        "km": ("un kilomètre", "kilomètres"),
        "m²": ("un mètre carré", "mètres carrés"),
        "m³": ("un mètre cube", "mètres cubes"),
        "cm": ("un centimètre", "centimètres"),
        "mm": ("un millimètre", "millimètres"),
        "m": ("un mètre", "mètres"),
        "kg": ("un kilo", "kilos"),
        "mg": ("un milligramme", "milligrammes"),
        "g": ("un gramme", "grammes"),
        "ml": ("un millilitre", "millilitres"),
        "cl": ("un centilitre", "centilitres"),
        "l": ("un litre", "litres"),
        "kWh": ("un kilowattheure", "kilowattheures"),
        "kW": ("un kilowatt", "kilowatts"),
        "W": ("un watt", "watts"),
        "V": ("un volt", "volts"),
        "GHz": ("un gigahertz", "gigahertz"),
        "MHz": ("un mégahertz", "mégahertz"),
        "Hz": ("un hertz", "hertz"),
        "Ko": ("un kilooctet", "kilooctets"),
        "Mo": ("un mégaoctet", "mégaoctets"),
        "Go": ("un gigaoctet", "gigaoctets"),
        "To": ("un téraoctet", "téraoctets"),
        "MB": ("un mégaoctet", "mégaoctets"),
        "GB": ("un gigaoctet", "gigaoctets"),
        "°C": ("un degré", "degrés"),
        "°F": ("un degré Fahrenheit", "degrés Fahrenheit"),
        "°": ("un degré", "degrés"),
        "h": ("une heure", "heures"),
        "min": ("une minute", "minutes"),
        "px": ("un pixel", "pixels"),
    },
}

# Ordinal marks after a number: language -> (pattern, feminine marks)
_ORDINAL_MARKS: dict[str, tuple[str, frozenset[str]]] = {
    "it": (r"[ºª]", frozenset({"ª"})),
    "es": (r"\.?[ºª]", frozenset({"ª", ".ª"})),
    "pt": (r"\.?[ºª]", frozenset({"ª", ".ª"})),
    "en": (r"(?:st|nd|rd|th)\b", frozenset()),
    "fr": (r"(?:ère|re|er|ème|e)\b", frozenset({"ère", "re"})),
}

_CURRENCY = "$€£¥₹₽₩₺₴"

# A number as it is written where the decimal mark is a dot, and where it is a
# comma (there a dot, an apostrophe or a narrow space group the thousands)
_NUMBER_DOT = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_NUMBER_COMMA = r"\d{1,3}(?:[.'’  ]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?"

_RE_DATE = re.compile(
    r"(?<![\w/.-])(\d{1,2})([/.-])(\d{1,2})\2(\d{4}|\d{2})(?![\w/-]|\.\d)"
)
_RE_ISO_DATE = re.compile(r"(?<![\w/.-])(\d{4})-(\d{2})-(\d{2})(?![\w/-]|\.\d)")
_RE_TIME = re.compile(
    r"(?<![\d:.,])([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?![\d:]|[.,]\d)"
)
_RE_PHONE = re.compile(r"(?<![\w+])\+\d{1,3}(?:[ .-]?\d{2,}){1,6}(?!\d)")
_RE_VERSION = re.compile(r"\d+(?:\.\d+){2,}")
_RE_SPACES = re.compile(r"[ \t]{2,}")


def _language(language: Optional[str]) -> str:
    return (language or "").replace("_", "-").split("-")[0].lower()


@lru_cache(maxsize=None)
def _converter(lang: str) -> Optional[Callable]:
    """``num2words`` for a language, or None when it does not know it."""
    try:
        from num2words import CONVERTER_CLASSES, num2words
    except ImportError:  # the digits are then left to the model
        logger.warning("num2words is not installed: numbers are not written out")
        return None
    if lang not in CONVERTER_CLASSES:
        return None
    return lambda number, to="cardinal": num2words(number, lang=lang, to=to)


def supports(language: Optional[str]) -> bool:
    """Whether numbers are written out in this language."""
    return _converter(_language(language)) is not None


def _cardinal(lang: str, digits: str) -> str:
    """A whole number in words; digit by digit when it is a code (see above)."""
    convert = _converter(lang)
    if (len(digits) > 1 and digits[0] == "0") or len(digits) > _MAX_CARDINAL_DIGITS:
        return " ".join(convert(int(d)) for d in digits)
    number = int(digits)
    words = convert(number)
    if " " in words or number < 200 or lang in _UNSPACED:
        return words
    return " ".join(_in_parts(convert, number))


def _in_parts(convert: Callable, number: int) -> list[str]:
    """A number the language writes as one long word, a part at a time.

    Italian writes 2002 "duemiladue" and 3582 "tremilacinquecentoottantadue":
    a model that reads characters loses the end of such words ("duemila" for
    2002), and says them whole as "duemila due", "tremila cinquecento
    ottantadue".
    """
    parts = []
    for size in (10**9, 10**6, 10**3, 10**2):
        count, number = divmod(number, size)
        if count:
            parts.append(convert(count * size))
    if number:
        parts.append(convert(number))
    return parts


@lru_cache(maxsize=None)
def _decimal_word(lang: str) -> Optional[str]:
    """The word between the whole and the decimal part ("virgola", "point")."""
    if lang in _DECIMAL_WORDS:
        return _DECIMAL_WORDS[lang]
    convert = _converter(lang)
    try:
        whole, part, spoken = convert(2), convert(5), convert(2.5)
    except Exception:
        return None
    if spoken.startswith(whole) and spoken.endswith(part):
        word = spoken[len(whole) : len(spoken) - len(part)].strip()
        return word or None
    return None


def _decimal(lang: str, whole: str, fraction: str) -> str:
    convert = _converter(lang)
    word = _decimal_word(lang)
    if word is None:
        # A language whose decimals are not "whole, word, part" (Russian,
        # Hungarian): as num2words says them
        return convert(float(f"{whole}.{fraction}"))
    if lang in _DECIMAL_BY_DIGIT or len(fraction) > 3:
        part = " ".join(convert(int(d)) for d in fraction)
    else:
        zeros = len(fraction) - len(fraction.lstrip("0"))
        rest = fraction[zeros:]
        pieces = [convert(0)] * zeros + ([convert(int(rest))] if rest else [])
        part = " ".join(pieces)
    return f"{_cardinal(lang, whole)} {word} {part}"


def _parse(lang: str, written: str) -> tuple[str, str]:
    """``(whole digits, decimal digits)`` of a number as the language writes it."""
    if lang in _DOT_DECIMAL:
        whole, _, fraction = written.replace(",", "").partition(".")
        return whole, fraction
    if re.fullmatch(r"\d+\.\d+", written) and not re.fullmatch(
        r"\d{1,3}(?:\.\d{3})+", written
    ):
        # "2.5" in a language that writes "2,5": a decimal all the same
        whole, _, fraction = written.partition(".")
        return whole, fraction
    whole, _, fraction = written.partition(",")
    return re.sub(r"\D", "", whole), fraction


def _number(lang: str, written: str) -> str:
    whole, fraction = _parse(lang, written)
    if fraction:
        return _decimal(lang, whole, fraction)
    return _cardinal(lang, whole)


def _spaced(match: re.Match, words: str) -> str:
    """The words, apart from a letter that touches the number ("A4", "3D")."""
    text, start, end = match.string, match.start(), match.end()
    if _language_unspaced.get():
        return words
    before = " " if start > 0 and text[start - 1].isalnum() else ""
    after = " " if end < len(text) and text[end].isalnum() else ""
    return f"{before}{words}{after}"


class _Flag:
    """Whether the text being converted is in a script without spaces."""

    def __init__(self):
        self._local = threading.local()

    def set(self, value: bool) -> None:
        self._local.value = value

    def get(self) -> bool:
        return getattr(self._local, "value", False)


_language_unspaced = _Flag()


def _safely(convert: Callable[[re.Match], str]) -> Callable[[re.Match], str]:
    """What cannot be converted stays as it was written."""

    def replace(match: re.Match) -> str:
        try:
            return convert(match)
        except Exception as exc:
            logger.debug(f"Number left as written ({match.group(0)!r}): {exc}")
            return match.group(0)

    return replace


# ── Before the symbols: dates and prices ──────────────────────────────────────


def _date_words(lang: str, day: int, month: int, year: str) -> str:
    convert = _converter(lang)
    if lang == "en" and len(year) == 4:
        year_words = convert(int(year), to="year")
    else:
        year_words = _cardinal(lang, year)
    months = _MONTHS.get(lang)
    if months is None:
        return f"{convert(day)} {convert(month)} {year_words}"
    name = months[month - 1]
    if lang == "en":
        return f"{name} {convert(day, to='ordinal')}, {year_words}"
    if lang == "es":
        return f"{convert(day)} de {name} de {year_words}"
    first = {"it": "primo", "fr": "premier"}[lang]
    return f"{first if day == 1 else convert(day)} {name} {year_words}"


def _dates(text: str, lang: str) -> str:
    def numeric(match: re.Match) -> str:
        first, second, year = int(match.group(1)), int(match.group(3)), match.group(4)
        day, month = first, second
        if lang == "en" and first <= 12:  # month first, when it can be one
            day, month = second, first
        if not (1 <= day <= 31 and 1 <= month <= 12):
            return match.group(0)
        return _date_words(lang, day, month, year)

    def iso(match: re.Match) -> str:
        year, month, day = match.group(1), int(match.group(2)), int(match.group(3))
        if not (1 <= day <= 31 and 1 <= month <= 12):
            return match.group(0)
        return _date_words(lang, day, month, year)

    text = _RE_ISO_DATE.sub(_safely(iso), text)
    return _RE_DATE.sub(_safely(numeric), text)


def _prices(text: str, lang: str) -> str:
    """"12,50 €" and "€12,50" become "12 € e 50": said as euros and cents."""
    separator = r"\." if lang in _DOT_DECIMAL else "[.,]"
    amount = rf"(\d+(?:[.,'’]\d{{3}})*){separator}(\d{{2}})(?!\d)"
    joiner = _AND.get(lang)
    if joiner is None:
        return text  # said as a decimal number, then the currency
    middle = f" {joiner} "

    def suffix(match: re.Match) -> str:
        return f"{match.group(1)} {match.group(3)}{middle}{match.group(2)}"

    def prefix(match: re.Match) -> str:
        return f"{match.group(2)} {match.group(1)}{middle}{match.group(3)}"

    text = re.sub(rf"(?<![\d.,]){amount}\s?([{_CURRENCY}])", suffix, text)
    return re.sub(rf"([{_CURRENCY}])\s?{amount}", prefix, text)


def _times(text: str, lang: str) -> str:
    convert = _converter(lang)

    def replace(match: re.Match) -> str:
        hour, minute = int(match.group(1)), int(match.group(2))
        second = match.group(3)
        if second is not None and int(second) and minute == 0:
            # With seconds the minutes are said even when zero, or 9:00:15
            # would be heard as a quarter past nine
            words = f"{convert(hour)} {convert(0)}"
        elif lang == "en":
            if minute == 0:
                words = f"{convert(hour)} o'clock"
            elif minute < 10:
                words = f"{convert(hour)} oh {convert(minute)}"
            else:
                words = f"{convert(hour)} {convert(minute)}"
        elif minute == 0:
            words = convert(hour) + (" heures" if lang == "fr" else "")
        else:
            words = convert(hour) + _TIME_AND.get(lang, " ") + convert(minute)
        if second is not None and int(second):
            words += f" {_AND.get(lang, '')} {convert(int(second))}".replace("  ", " ")
        return _spaced(match, words)

    return _RE_TIME.sub(_safely(replace), text)


def _phones(text: str, lang: str) -> str:
    """"+39 347 1234567": a phone number, read digit by digit."""
    convert = _converter(lang)

    def replace(match: re.Match) -> str:
        groups = re.findall(r"\d+", match.group(0))
        return "+" + ", ".join(" ".join(convert(int(d)) for d in g) for g in groups)

    return _RE_PHONE.sub(_safely(replace), text)


def prepare(text: str, language: Optional[str]) -> str:
    """Dates, times, phone numbers and prices, before the symbols of the text
    are turned into words."""
    lang = _language(language)
    if not text or not any(c.isdigit() for c in text) or _converter(lang) is None:
        return text
    _language_unspaced.set(lang in _UNSPACED)
    text = _times(_dates(text, lang), lang)
    return _prices(_phones(text, lang), lang)


# ── After the symbols: every number left ──────────────────────────────────────


def _ordinals(text: str, lang: str) -> str:
    marks = _ORDINAL_MARKS.get(lang)
    if marks is None:
        return text
    pattern, feminine = marks
    convert = _converter(lang)

    def replace(match: re.Match) -> str:
        words = convert(int(match.group(1)), to="ordinal")
        if match.group(2) in feminine:
            if lang == "fr":
                words = "première" if words == "premier" else words
            elif words.endswith("o"):
                words = words[:-1] + "a"
        elif lang == "es" and words in ("primero", "tercero"):
            words = words[:-1]  # before a noun: "el tercer día"
        return _spaced(match, words)

    return re.sub(rf"(?<![\d.,])(\d{{1,4}})({pattern})", _safely(replace), text)


def _with_units(text: str, lang: str, number: str) -> str:
    units = _UNITS.get(lang)
    if not units:
        return text
    symbols = "|".join(re.escape(u) for u in sorted(units, key=len, reverse=True))

    def replace(match: re.Match) -> str:
        one, several = units[match.group(2)]
        whole, fraction = _parse(lang, match.group(1))
        if not fraction and int(whole) == 1:
            return one
        return f"{_number(lang, match.group(1))} {several}"

    return re.sub(
        rf"(?<![\w.,])({number})\s?({symbols})(?![\w²³/])", _safely(replace), text
    )


def _versions(text: str, lang: str) -> str:
    """"1.2.3" and "192.168.1.1": each number on its own, not one decimal."""

    def replace(match: re.Match) -> str:
        written = match.group(0)
        if lang not in _DOT_DECIMAL and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", written):
            return written  # 1.250.000 is one number
        return _spaced(match, ", ".join(_cardinal(lang, p) for p in written.split(".")))

    return _RE_VERSION.sub(_safely(replace), text)


def spell_numbers(text: str, language: Optional[str]) -> str:
    """The text with its numbers in words, in the language it is read in."""
    lang = _language(language)
    if not text or not any(c.isdigit() for c in text) or _converter(lang) is None:
        return text
    number = _NUMBER_DOT if lang in _DOT_DECIMAL else _NUMBER_COMMA

    _language_unspaced.set(lang in _UNSPACED)
    text = _ordinals(text, lang)
    text = _versions(text, lang)
    text = _with_units(text, lang, number)

    def plain(match: re.Match) -> str:
        written = match.group(0)
        if lang == "en" and re.fullmatch(r"1[1-9]\d\d|20[1-9]\d", written):
            # 1998 on its own is, far more often than not, a year
            words = _converter(lang)(int(written), to="year")
        else:
            words = _number(lang, written)
        return _spaced(match, words)

    text = re.sub(number, _safely(plain), text)
    return _RE_SPACES.sub(" ", text)
