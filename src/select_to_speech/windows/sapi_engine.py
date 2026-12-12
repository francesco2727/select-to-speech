"""Speech with the voices installed in Windows (SAPI 5).

No model to download: the voices come with Windows and its language packs. The
audio is rendered to memory and handed to the same playback pipeline as the neural
engines, so pause, stop, pitch, volume, device choice and ducking work the same.
"""

import concurrent.futures
import locale
import logging
import math
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Iterator, Optional, Tuple

import numpy as np

from ..config import VoiceConfig
from ..tts_engine import BaseTTSEngine

logger = logging.getLogger(__name__)

# Both registries are read: the classic "Desktop" voices and the newer OneCore ones
# (Settings > Time & language > Speech). A system can have a language in only one.
VOICE_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("desktop", r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices"),
    ("onecore", r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices"),
)

_SAFT_22KHZ_16BIT_MONO = 22
_SVSF_IS_NOT_XML = 16  # read "<" and ">" literally instead of parsing SSML
_VOICE_CACHE_S = 10.0

# Text is synthesized in pieces of about this size, cut at sentence ends, so that a
# stop takes effect quickly and a long text does not sit in memory as one buffer
_PIECE_CHARS = 300
_SENTENCE_END = re.compile(r"(?<=[.!?;:])\s+")


@dataclass(frozen=True)
class WindowsVoice:
    id: str  # registry token name, unique across both categories
    name: str
    language: str  # ISO 639-1 code ("it"), or "" when unknown
    locale: str  # "it_IT"
    source: str  # "desktop" or "onecore"


def language_from_lcid(attribute: str) -> tuple[str, str]:
    """Turn SAPI's ``Language`` attribute (hex LCIDs, ``"410"`` or ``"409;9"``) into
    ``(language code, locale)``, e.g. ``("it", "it_IT")``."""
    for part in (attribute or "").split(";"):
        try:
            name = locale.windows_locale.get(int(part.strip(), 16))
        except ValueError:
            continue
        if name:
            return name.split("_")[0].lower(), name
    return "", ""


def rate_from_speed(speed: float) -> int:
    """Map the speed multiplier to SAPI's rate, where -10..10 spans about 1/3x..3x."""
    if speed <= 0:
        return 0
    return max(-10, min(10, round(10 * math.log(speed) / math.log(3))))


def split_text(text: str, piece_chars: int = _PIECE_CHARS) -> list[str]:
    """Split text at sentence ends into pieces of roughly ``piece_chars``."""
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(text.strip()):
        if not sentence:
            continue
        if current and len(current) + 1 + len(sentence) > piece_chars:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}" if current else sentence
    if current:
        pieces.append(current)
    return pieces


def _init_com() -> None:
    import comtypes

    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        pass  # already initialized on this thread in another mode


def _create(progid: str) -> Any:
    """Create a SAPI object that is driven through late binding (``IDispatch``).

    Without ``dynamic=True`` comtypes wraps the object with a module generated
    from SAPI's type library, and accepts that module only if the library file
    has the date it had when the module was written. In the installed program
    the modules would come from the build machine: on any other computer they
    are rejected, cannot be written again, and no voice is found.
    """
    import comtypes.client

    return comtypes.client.CreateObject(progid, dynamic=True)


class SapiBackend:
    """SAPI access confined to one thread: COM objects belong to their thread."""

    def __init__(self):
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="SAPI", initializer=_init_com
        )
        self._voice: Any = None
        self._tokens: dict[str, Any] = {}

    def _enumerate(self) -> list[WindowsVoice]:
        voices: list[WindowsVoice] = []
        tokens: dict[str, Any] = {}
        for source, category_id in VOICE_CATEGORIES:
            try:
                category = _create("SAPI.SpObjectTokenCategory")
                category.SetId(category_id, False)
                found = category.EnumerateTokens()
                count = found.Count
            except Exception as e:
                logger.warning(f"Cannot list the {source} voices of Windows: {e}")
                continue
            for index in range(count):
                try:
                    token = found.Item(index)
                    voice_id = str(token.Id).rsplit("\\", 1)[-1]
                    language, voice_locale = language_from_lcid(
                        token.GetAttribute("Language")
                    )
                    name = token.GetAttribute("Name") or token.GetDescription()
                except Exception as e:
                    logger.debug(f"Skipping an unreadable {source} voice: {e}")
                    continue
                if voice_id in tokens:
                    continue
                tokens[voice_id] = token
                voices.append(
                    WindowsVoice(voice_id, str(name), language, voice_locale, source)
                )
        self._tokens = tokens
        return voices

    def _synthesize(self, voice_id: str, text: str, rate: int) -> Tuple[bytes, int]:
        token = self._tokens.get(voice_id)
        if token is None:
            self._enumerate()
            token = self._tokens.get(voice_id)
        if token is None:
            raise LookupError(f"Windows voice '{voice_id}' is not installed")

        if self._voice is None:
            self._voice = _create("SAPI.SpVoice")
        stream = _create("SAPI.SpMemoryStream")
        audio_format = _create("SAPI.SpAudioFormat")
        audio_format.Type = _SAFT_22KHZ_16BIT_MONO
        stream.Format = audio_format

        voice = self._voice
        voice.Voice = token
        voice.AudioOutputStream = stream
        voice.Rate = rate
        voice.Speak(text, _SVSF_IS_NOT_XML)
        sample_rate = int(stream.Format.GetWaveFormatEx().SamplesPerSec)
        return bytes(stream.GetData()), sample_rate

    def list_voices(self) -> list[WindowsVoice]:
        return self._executor.submit(self._enumerate).result()

    def synthesize(self, voice_id: str, text: str, rate: int) -> Tuple[bytes, int]:
        """Render ``text`` to 16-bit mono PCM; returns ``(pcm bytes, sample rate)``."""
        return self._executor.submit(self._synthesize, voice_id, text, rate).result()


_backend: Optional[SapiBackend] = None
_backend_lock = threading.Lock()


def default_backend() -> SapiBackend:
    """The process-wide backend, shared by the engine and the API."""
    global _backend
    with _backend_lock:
        if _backend is None:
            _backend = SapiBackend()
        return _backend


_voices_cache: tuple[float, list[WindowsVoice]] = (0.0, [])


def installed_voices(backend: Any = None, refresh: bool = False) -> list[WindowsVoice]:
    """Voices installed in Windows; an empty list if SAPI cannot be reached.

    The default backend's list is cached briefly: it is asked for on every reading,
    and voices are installed rarely.
    """
    global _voices_cache
    if backend is not None:
        return list(backend.list_voices())
    cached_at, voices = _voices_cache
    if not refresh and voices and time.monotonic() - cached_at < _VOICE_CACHE_S:
        return list(voices)
    try:
        voices = list(default_backend().list_voices())
    except Exception as e:
        logger.error(f"Cannot list the Windows voices: {e}")
        return []
    _voices_cache = (time.monotonic(), voices)
    return list(voices)


def voices_by_language(backend: Any = None) -> dict[str, list[WindowsVoice]]:
    """Installed voices grouped by language code, languages sorted."""
    grouped: dict[str, list[WindowsVoice]] = {}
    for voice in installed_voices(backend):
        if voice.language:
            grouped.setdefault(voice.language, []).append(voice)
    return dict(sorted(grouped.items()))


class WindowsVoiceEngine(BaseTTSEngine):
    """Text-to-speech with the voices installed in Windows."""

    def __init__(self, voice_config: VoiceConfig, backend: Any = None):
        super().__init__(voice_config)
        self._backend = backend

    def _synth_backend(self) -> Any:
        return self._backend if self._backend is not None else default_backend()

    def installed_language_voices(self) -> dict[str, str]:
        """Language -> voice id for every language that has an installed voice.

        The configured voice wins when it is still installed; otherwise the first
        voice of the language is used, so the engine speaks without any setup.
        """
        configured = getattr(self.voice_config, "windows_language_models", {}) or {}
        result: dict[str, str] = {}
        for language, voices in voices_by_language(self._backend).items():
            ids = [v.id for v in voices]
            wanted = configured.get(language)
            result[language] = wanted if wanted in ids else ids[0]
        return result

    def get_model_for_language(self, language: str) -> str:
        """Voice id for a language: its own voice, else the default language's, else any."""
        voices = self.installed_language_voices()
        key = (language or "").split("-")[0].split("_")[0].lower()
        if key in voices:
            return voices[key]
        default_lang = getattr(self.voice_config, "language", None)
        fallback = voices.get(default_lang) or next(iter(voices.values()), "")
        if fallback:
            logger.warning(
                f"No Windows voice installed for language '{language}', using '{fallback}'"
            )
        return fallback

    def release_model(
        self, engine: str, model_id: str, precision: Optional[str] = None
    ) -> None:
        """Nothing to unload: Windows voices are not model files of ours."""

    def warmup(self) -> bool:
        """Start SAPI ahead of the first reading (its first use takes a moment)."""
        try:
            return bool(self.installed_language_voices())
        except Exception as e:
            logger.warning(f"Windows voices warmup failed (non-fatal): {e}")
            return False

    def synthesize_stream(
        self,
        text: str,
        language: Optional[str] = None,
        speed: float = 1.0,
        volume: float = 1.0,
        phoneme_lang: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> Iterator[Tuple[np.ndarray, int]]:
        if not text or not text.strip():
            return

        voice_id = self.get_model_for_language(language or self.voice_config.language)
        if not voice_id:
            logger.error(
                "No voice is installed in Windows: add one in "
                "Settings > Time & language > Speech"
            )
            return

        clean_text = self._sanitize_text(
            text, language=language, already_preprocessed=True
        )
        rate = rate_from_speed(speed)
        backend = self._synth_backend()
        for piece in split_text(clean_text):
            if stop_event is not None and stop_event.is_set():
                return
            pcm, sample_rate = backend.synthesize(voice_id, piece, rate)
            if stop_event is not None and stop_event.is_set():
                return
            samples = (
                np.frombuffer(pcm[: len(pcm) - len(pcm) % 2], dtype=np.int16).astype(
                    np.float32
                )
                / 32768.0
            )
            if len(samples) == 0:
                continue
            if volume != 1.0:
                samples = np.clip(samples * volume, -1.0, 1.0)
            yield samples, sample_rate

    def stop(self) -> None:
        logger.info("Windows voice engine stopped")
