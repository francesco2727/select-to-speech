"""Main application entry point"""

import logging
from logging.handlers import RotatingFileHandler
import os
import signal
import sys
import tempfile
import threading
import queue
import time
from pathlib import Path
from typing import Optional

from lingua import Language, LanguageDetectorBuilder

from .config import load_config, get_log_dir, AppConfig
from .keyboard_handler import KeyboardHandler
from .selection_listener import create_selection_listener
from .tts_engine import get_tts_engine
from .audio_player import AudioPlayer
from .ocr_engine import OcrEngine, ocr_missing_message
from .pointer_reader import (
    OcrUnavailable,
    PointerReader,
    PointerUnavailable,
    make_tesseract_ocr,
    pointer_unavailable_message,
)
from .screen_capture import ScreenCapture, capture_unavailable_message
from .sound_feedback import SoundFeedback


# ISO 639-1 code → lingua Language enum, for every language Kokoro, Piper or Supertonic can speak
# that lingua can detect. Piper's Kurdish, Luxembourgish, Malayalam and Nepali are
# not in lingua: they work as the default language only. Packaged builds embed only
# these models (packaging/build-lingua.sh, kept in sync by tests/test_packaging.py).
_LINGUA_LANGUAGES: dict[str, Language] = {
    "ar": Language.ARABIC,
    "bg": Language.BULGARIAN,
    "ca": Language.CATALAN,
    "cs": Language.CZECH,
    "cy": Language.WELSH,
    "da": Language.DANISH,
    "de": Language.GERMAN,
    "el": Language.GREEK,
    "en": Language.ENGLISH,
    "es": Language.SPANISH,
    "et": Language.ESTONIAN,
    "eu": Language.BASQUE,
    "fa": Language.PERSIAN,
    "fi": Language.FINNISH,
    "fr": Language.FRENCH,
    "hi": Language.HINDI,
    "hr": Language.CROATIAN,
    "hu": Language.HUNGARIAN,
    "id": Language.INDONESIAN,
    "is": Language.ICELANDIC,
    "it": Language.ITALIAN,
    "ja": Language.JAPANESE,
    "ka": Language.GEORGIAN,
    "kk": Language.KAZAKH,
    "ko": Language.KOREAN,
    "lt": Language.LITHUANIAN,
    "lv": Language.LATVIAN,
    "nl": Language.DUTCH,
    "no": Language.BOKMAL,  # Piper's Norwegian voices are Bokmål ("nb" in lingua)
    "pl": Language.POLISH,
    "pt": Language.PORTUGUESE,
    "ro": Language.ROMANIAN,
    "ru": Language.RUSSIAN,
    "sk": Language.SLOVAK,
    "sl": Language.SLOVENE,
    "sq": Language.ALBANIAN,
    "sr": Language.SERBIAN,
    "sv": Language.SWEDISH,
    "sw": Language.SWAHILI,
    "tr": Language.TURKISH,
    "uk": Language.UKRAINIAN,
    "ur": Language.URDU,
    "vi": Language.VIETNAMESE,
    "zh": Language.CHINESE,
}
# lingua Language → our language code (inverse of the map above, e.g. BOKMAL → "no")
_LINGUA_TO_CODE: dict[Language, str] = {
    lang: code for code, lang in _LINGUA_LANGUAGES.items()
}

logger = logging.getLogger(__name__)


class SelectToSpeechApp:
    """Main application class"""

    def __init__(self, config: Optional[AppConfig] = None):
        """
        Initialize the application.

        Args:
            config: Application configuration (loaded from file if not provided)
        """
        self.config = config or load_config()
        self._setup_logging()

        logger.info("Initializing Select-to-Speech application")

        # Initialize components
        self._notifier = None
        self.tts_engine = get_tts_engine(self.config.voice)
        self.tts_engine.download_notice = self._notify_download
        self.tts_engine.audio_config = self.config.audio
        self.audio_player = AudioPlayer(self.config.audio.device_id)
        self.audio_player.ducker.enabled = self.config.audio.ducking
        self.ocr_engine = OcrEngine()
        from .punctuation_engine import NeuralPunctuationEngine

        threads = getattr(self.config.voice, "num_threads", 0) or 2
        provider = getattr(self.config.voice, "provider", "cpu") or "cpu"
        self.punctuation_engine = NeuralPunctuationEngine(
            num_threads=threads, provider=provider
        )
        self._lingua_detector = self._build_lingua_detector()
        self.selection_listener = create_selection_listener()
        self.keyboard_handler = self._make_keyboard_handler()

        self.should_exit = False
        self._process_thread: Optional[threading.Thread] = None
        self._ocr_thread: Optional[threading.Thread] = None
        self._pointer_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._shortcut_lock = threading.Lock()
        self._reading_lock = threading.Lock()
        self._readings = 0
        self._last_shortcut_time: float = 0.0
        self._last_stop_time: float = 0.0

        # Pre-warm TTS engine in background daemon thread
        threading.Thread(
            target=self.tts_engine.warmup, daemon=True, name="TTS-Warmup"
        ).start()

        # Signal handlers are installed only by run() (standalone loop). When embedded in
        # the FastAPI server, uvicorn owns SIGTERM/SIGINT: overriding them here would make
        # the daemon ignore SIGTERM (it would only set should_exit, which nobody reads).

    def _setup_logging(self) -> None:
        """Setup logging configuration"""
        level = logging.DEBUG if self.config.debug else logging.INFO

        # Setup file logging with rotation (5MB max per file, 2 backups)
        log_file = get_log_dir() / "app.log"

        handlers: list[logging.Handler] = [
            RotatingFileHandler(
                log_file,
                maxBytes=5 * 1024 * 1024,
                backupCount=2,
                encoding="utf-8",
            )
        ]

        # Add stdout logging for terminal sessions or debugging
        handlers.append(logging.StreamHandler(sys.stdout))

        logging.basicConfig(
            level=level,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
            handlers=handlers,
            force=True,
        )

    def _make_keyboard_handler(self) -> KeyboardHandler:
        """Build the hotkey listener for the current keyboard configuration."""
        keys = self.config.keyboard
        return KeyboardHandler(
            on_play=self._on_shortcut_pressed,
            on_pause=self._on_pause_pressed,
            on_stop=self._on_stop_pressed,
            on_ocr=self._on_ocr_pressed,
            on_pointer=self._on_pointer_pressed,
            modifier=keys.modifier_key,
            trigger_key=keys.trigger_key,
            pause_key=keys.pause_key,
            stop_key=keys.stop_key,
            ocr_key=keys.ocr_key,
            pointer_key=keys.pointer_key,
            modifiers={
                action: keys.modifier_for(field)
                for action, field in (
                    ("play", "trigger_key"),
                    ("pause", "pause_key"),
                    ("stop", "stop_key"),
                    ("ocr", "ocr_key"),
                    ("pointer", "pointer_key"),
                )
            },
        )

    def _signal_handler(self, signum, frame) -> None:
        """Handle system signals for graceful shutdown"""
        logger.info(f"Received signal {signum}, shutting down...")
        self.should_exit = True

    def reload_config(self, config: AppConfig) -> None:
        """Reload configuration and update running handlers/components"""
        logger.info("Reloading configuration...")
        old_engine = getattr(self.config.voice, "engine", "kokoro")
        old_keyboard = self.config.keyboard
        self.config = config

        # 1. Update TTS engine config (a new engine when the engine changes)
        if config.voice.engine != old_engine:
            logger.info(f"Switching TTS engine: {old_engine} -> {config.voice.engine}")
            self.tts_engine.stop()
            self.tts_engine = get_tts_engine(config.voice)
            self.tts_engine.download_notice = self._notify_download
            threading.Thread(
                target=self.tts_engine.warmup, daemon=True, name="TTS-Warmup"
            ).start()
        else:
            self.tts_engine.update_config(config.voice)
        self.tts_engine.audio_config = config.audio
        threads = getattr(config.voice, "num_threads", 0) or 2
        provider = getattr(config.voice, "provider", "cpu") or "cpu"
        self.punctuation_engine.update_config(num_threads=threads, provider=provider)

        # 2. Update Audio player device_id (recreate if changed) and ducking
        if self.audio_player.device_id != config.audio.device_id:
            logger.info(f"Updating audio device ID to {config.audio.device_id}")
            self.audio_player.stop()
            self.audio_player = AudioPlayer(config.audio.device_id)
        self.audio_player.ducker.enabled = config.audio.ducking

        # 3. Restart the keyboard listener only when a shortcut actually changed: the GUI
        #    saves on every tweak, and each restart briefly leaves the hotkeys unbound.
        if config.keyboard != old_keyboard:
            logger.info("Recreating keyboard handler with new shortcuts...")
            old_handler = self.keyboard_handler
            old_keys = {a: hk for hk, a in old_handler._actions.items()}
            handler = self._make_keyboard_handler()
            if handler.take_over(old_handler):
                self._warn_desktop_keys(handler, old_keys)
            else:
                old_handler.stop()
                handler.start()
            self.keyboard_handler = handler
            with self._reading_lock:
                # A reading in progress keeps its pause and stop shortcuts
                self.keyboard_handler.set_playback_active(self._readings > 0)

        # 4. Rebuild the lingua detector only when the set of languages changed
        if self._detector_languages() != self._lingua_languages:
            self._lingua_detector = self._build_lingua_detector()

        logger.info("Configuration successfully reloaded")

    def _language_voices(self) -> dict[str, str]:
        """Language -> voice the active engine would speak it with.

        The configured voices, plus those an engine finds on the system by itself
        (the voices installed in Windows need no configuration).
        """
        voices = dict(self.config.voice.active_language_models())
        found = getattr(self.tts_engine, "installed_language_voices", None)
        if callable(found):
            installed = found()
            if isinstance(installed, dict):
                # What is installed decides: a configured voice that was removed
                # from the system must not keep its language
                voices = dict(installed)
        return voices

    def _detector_languages(self) -> list[Language]:
        """Languages lingua must tell apart: those with a configured voice, plus the default."""
        languages = [
            _LINGUA_LANGUAGES[code]
            for code, model in self._language_voices().items()
            if model and code in _LINGUA_LANGUAGES
        ]
        default_lang = _LINGUA_LANGUAGES.get(
            getattr(self.config.voice, "language", "en")
        )
        if default_lang is not None and default_lang not in languages:
            languages.append(default_lang)
        if len(languages) < 2:
            # Ensure at least English + Italian so detection has something to compare
            for fallback_code in ("en", "it"):
                fallback = _LINGUA_LANGUAGES[fallback_code]
                if fallback not in languages:
                    languages.append(fallback)
        return languages

    def _build_lingua_detector(self):
        """Build a lingua detector only for languages with a configured voice model."""
        self._lingua_languages = self._detector_languages()
        return LanguageDetectorBuilder.from_languages(*self._lingua_languages).build()

    def _detect_language(self, text: str) -> Optional[str]:
        """Detect language of the text using confidence scoring against default language."""
        stripped = text.strip()
        if len(stripped) < 20:
            return None
        try:
            confidences = self._lingua_detector.compute_language_confidence_values(
                stripped
            )
            if not confidences:
                return None

            top = confidences[0]
            top_code = _LINGUA_TO_CODE.get(
                top.language, top.language.iso_code_639_1.name.lower()
            )
            default_code = getattr(self.config.voice, "language", "en")

            # If top language matches the user's default language, accept it directly
            if top_code == default_code:
                logger.debug(
                    f"Detected language '{top_code}' matches default language (confidence: {top.value:.2f})"
                )
                return top_code

            # Find confidence for default language
            default_conf = 0.0
            for c in confidences:
                if _LINGUA_TO_CODE.get(c.language) == default_code:
                    default_conf = c.value
                    break

            # Only switch away from default language if detection is confident and distinct
            if top.value >= 0.70 and (top.value - default_conf) >= 0.25:
                logger.debug(
                    f"Detected language '{top_code}' (confidence: {top.value:.2f} vs default {default_conf:.2f})"
                )
                return top_code
            logger.debug(
                f"Language detection inconclusive (top: {top_code} {top.value:.2f}, default: {default_code} {default_conf:.2f}). "
                f"Falling back to default language '{default_code}'."
            )
            return default_code
        except Exception as e:
            logger.warning(f"Language detection failed: {e}")
        return None

    def _on_text_selected(
        self, text: str, play_feedback: bool = True, language: Optional[str] = None
    ) -> None:
        """
        Callback when user triggers playback (hotkey press or force-replay).

        Args:
            text: Selected text to read
            play_feedback: Whether to play start feedback tone
            language: Read in this language instead of detecting it
        """
        logger.debug(f"Text selected: {text[:50]}...")

        # Stop any existing processing
        self._stop_event.set()
        self.audio_player.stop()

        if (
            self._process_thread
            and self._process_thread.is_alive()
            and self._process_thread is not threading.current_thread()
        ):
            self._process_thread.join(timeout=0.2)

        self._stop_event = threading.Event()
        if play_feedback and getattr(self.config.audio, "sound_feedback", True):
            SoundFeedback.play_start()
        self._process_thread = threading.Thread(
            target=self._read_text,
            args=(text, self._stop_event),
            kwargs={"language": language},
            daemon=True,
        )
        self._process_thread.start()

    def _read_text(
        self, text: str, stop_event: threading.Event, language: Optional[str] = None
    ) -> bool:
        """Read ``text`` aloud, holding the pause and stop shortcuts meanwhile."""
        self._set_reading(True)
        try:
            return self.process_text(text, stop_event, language=language)
        finally:
            self._set_reading(False)

    def _set_reading(self, started: bool) -> None:
        """Count the readings in progress and tell the keyboard handler about it.

        A new reading starts before the one it replaces has finished, so a plain
        flag would be cleared by the old one while the new one is speaking.
        """
        with self._reading_lock:
            self._readings += 1 if started else -1
            self._readings = max(self._readings, 0)
            self.keyboard_handler.set_playback_active(self._readings > 0)

    def _on_shortcut_pressed(self) -> None:
        """Callback when keyboard shortcut is pressed"""
        now = time.monotonic()
        if now - self._last_shortcut_time < 0.35:
            logger.debug("Ignoring duplicate shortcut trigger (debounced)")
            return
        self._last_shortcut_time = now

        logger.info("Shortcut pressed, delegating to background thread...")
        threading.Thread(target=self._process_shortcut, daemon=True).start()

    def _process_shortcut(self) -> None:
        """Process the shortcut press in a background thread"""
        with self._shortcut_lock:
            is_playing = self.audio_player.is_playing or (
                self._process_thread and self._process_thread.is_alive()
            )

            current_selection = self.selection_listener.get_primary_selection()
            current_text = current_selection.strip() if current_selection else ""

            # If currently playing and the selection hasn't changed, do nothing
            if is_playing and current_text == self.selection_listener.last_selection:
                logger.info(
                    "Playing and selection unchanged. Ignoring trigger (use stop shortcut to stop)."
                )
                return

            # Stop current playback if needed
            if is_playing:
                logger.info("Stopping current playback for new selection...")
                self._stop_event.set()
                self.audio_player.stop()
                if self._process_thread and self._process_thread.is_alive():
                    self._process_thread.join(timeout=0.5)

            if current_text:
                # Reuse the already-fetched text — no second subprocess call needed
                self.selection_listener.last_selection = current_text
                self._on_text_selected(current_text, play_feedback=True)
            elif not is_playing:
                logger.debug("No text currently selected in clipboard/primary")

    def _on_pause_pressed(self) -> None:
        """Callback when pause shortcut is pressed"""
        if self.audio_player.is_playing:
            if self.audio_player.is_paused:
                logger.info("Resuming playback...")
                self.audio_player.resume()
            else:
                logger.info("Pausing playback...")
                self.audio_player.pause()

    def _on_stop_pressed(self) -> None:
        """Callback when stop shortcut is pressed"""
        now = time.monotonic()
        if now - self._last_stop_time < 0.25:
            return
        self._last_stop_time = now

        if self.audio_player.is_playing or (
            self._process_thread and self._process_thread.is_alive()
        ):
            logger.info("Explicit stop requested...")
            self._stop_event.set()
            self.audio_player.stop()
            # Clear last_selection so subsequent text selections aren't treated as identical
            # if user re-selects or clears selection.
            self.selection_listener.last_selection = ""

    def _on_ocr_pressed(self) -> None:
        """Callback when OCR screen capture shortcut is pressed"""
        if self._ocr_thread and self._ocr_thread.is_alive():
            logger.info(
                "OCR screen capture already in progress, ignoring extra shortcut press."
            )
            return

        logger.info("OCR screen capture shortcut triggered...")
        if not self.ocr_engine.is_ready():
            default_lang = self.config.voice.language
            logger.warning(
                "OCR requested but Tesseract or its language packs are not installed; "
                f"announcing it in the default language '{default_lang}'."
            )
            self._on_text_selected(
                ocr_missing_message(default_lang),
                play_feedback=False,
                language=default_lang,
            )
            return

        if not ScreenCapture.is_available():
            logger.warning("OCR requested but the screen cannot be captured on this desktop")
            self._speak_notice(capture_unavailable_message(self.config.voice.language))
            return

        if getattr(self.config.audio, "sound_feedback", True):
            SoundFeedback.play_ocr_start()

        def _capture_and_read():
            try:
                runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
                out_path = Path(runtime_dir) / "select_to_speech_ocr.png"
                success = ScreenCapture.capture_region(out_path)
                if success:
                    text = self.ocr_engine.extract_text(
                        out_path,
                        languages=getattr(self.config, "ocr", None)
                        and self.config.ocr.language,
                    )
                    if text and text.strip():
                        logger.info(
                            f"OCR extracted text ({len(text)} chars), starting playback..."
                        )
                        if getattr(self.config.audio, "sound_feedback", True):
                            SoundFeedback.play_ocr_success()
                        self._on_text_selected(text, play_feedback=False)
                    else:
                        logger.warning("No text extracted from screen capture")
                        if getattr(self.config.audio, "sound_feedback", True):
                            SoundFeedback.play_error()
                else:
                    if getattr(self.config.audio, "sound_feedback", True):
                        SoundFeedback.play_error()
            except Exception as e:
                logger.error(f"Error during OCR capture/read: {e}", exc_info=True)
                if getattr(self.config.audio, "sound_feedback", True):
                    SoundFeedback.play_error()

        self._ocr_thread = threading.Thread(target=_capture_and_read, daemon=True)
        self._ocr_thread.start()

    @staticmethod
    def _runtime_file(name: str) -> Path:
        """A scratch file for screen photographs, private to the user where possible."""
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
        return Path(runtime_dir) / name

    def _make_pointer_reader(self) -> Optional[PointerReader]:
        """The reader for this desktop, or None where the pointer cannot be located."""
        ocr = make_tesseract_ocr(
            self.ocr_engine,
            lambda: self._runtime_file("select_to_speech_pointer.png"),
            lambda: self.config.ocr.language,
        )
        if sys.platform == "win32":
            from .windows.pointer import WindowsAccessibility, WindowsScreen

            return PointerReader(WindowsScreen(), ocr, WindowsAccessibility())

        from .kde_pointer import KdeScreen, is_kde_wayland

        if not is_kde_wayland():
            return None
        return PointerReader(KdeScreen(), ocr)

    def _notify_download(self, name: str, failed: bool) -> None:
        """A reading waits for its voice to download: say so with a notification.

        Linux only. The text follows the language of the settings window.
        """
        if sys.platform == "win32":
            return
        from .config import system_language
        from .desktop_notify import DesktopNotifier, download_texts

        if self._notifier is None:
            self._notifier = DesktopNotifier()
        language = self.config.gui_language
        if language == "auto":
            language = system_language()
        summary, body = download_texts(language, name, failed)
        # The failed reading plays the error tone itself
        self._notifier.notify(summary, body)

    def _warn_desktop_keys(self, handler: KeyboardHandler, old_keys: dict) -> None:
        """A key changed in the settings that the desktop keeps: say where to change it.

        The desktop holding the shortcuts through the portal (GNOME, KDE) takes the
        app's keys only the first time, so the change does nothing.
        """
        from .config import is_gnome_desktop
        from .portal_shortcuts import REASON_DESKTOP_KEY, desktop_key_message

        errors = handler.hotkey_errors
        changed = [
            hotkey
            for hotkey, action in handler._actions.items()
            if old_keys.get(action) != hotkey and errors.get(action) == REASON_DESKTOP_KEY
        ]
        if not changed:
            return
        logger.info(f"Shortcuts changed in the settings but held by the desktop: {changed}")
        self._speak_notice(
            desktop_key_message(self.config.voice.language, is_gnome_desktop())
        )

    def _speak_notice(self, text: str) -> None:
        language = self.config.voice.language
        self._on_text_selected(text, play_feedback=False, language=language)

    def _on_pointer_pressed(self) -> None:
        """Callback when the read-under-the-pointer shortcut is pressed"""
        if self._pointer_thread and self._pointer_thread.is_alive():
            logger.info("Reading under the pointer already in progress, ignoring the shortcut.")
            return

        logger.info("Read-under-the-pointer shortcut triggered...")
        feedback = getattr(self.config.audio, "sound_feedback", True)
        if feedback:
            SoundFeedback.play_ocr_start()

        def _read_under_pointer():
            try:
                reader = self._make_pointer_reader()
                if reader is None:
                    raise PointerUnavailable("no way to locate the pointer on this desktop")
                reading = reader.read()
            except PointerUnavailable as e:
                logger.warning(f"Cannot read under the pointer: {e}")
                self._speak_notice(pointer_unavailable_message(self.config.voice.language))
                return
            except OcrUnavailable as e:
                logger.warning(f"Cannot read under the pointer: {e}")
                self._speak_notice(ocr_missing_message(self.config.voice.language))
                return
            except Exception as e:
                logger.error(f"Error reading under the pointer: {e}", exc_info=True)
                if feedback:
                    SoundFeedback.play_error()
                return

            if reading is None:
                logger.info("No text under the pointer")
                if feedback:
                    SoundFeedback.play_error()
                return
            logger.info(
                f"Text under the pointer ({len(reading.text)} chars, {reading.source}), reading..."
            )
            self._on_text_selected(reading.text, play_feedback=False)

        self._pointer_thread = threading.Thread(
            target=_read_under_pointer, daemon=True, name="Pointer-Reader"
        )
        self._pointer_thread.start()

    def _run_synthesis(
        self,
        segments: list,
        language: str,
        audio_queue: queue.Queue,
        stop_event: threading.Event,
        error_holder: list,
    ) -> None:
        """
        Thread target: synthesize all segments into audio_queue, then put None (EOF).

        Args:
            segments: List of (segment_text, voice_lang, phoneme_lang) tuples
            language: Dominant language code (used for fallback retry)
            audio_queue: Queue to put audio chunks into
            stop_event: Event signalling synthesis should stop
            error_holder: Single-element list; error_holder[0] is set on exception
        """

        def _enqueue(chunk_data: bytes) -> bool:
            while not stop_event.is_set():
                try:
                    audio_queue.put(chunk_data, timeout=0.1)
                    return True
                except queue.Full:
                    continue
            return False

        any_audio = False
        try:
            for seg_text, seg_lang, seg_phoneme_lang in segments:
                if stop_event.is_set():
                    break
                produced = False
                for chunk_data in self.tts_engine.synthesize_stream(
                    seg_text,
                    language=seg_lang,
                    speed=self.config.audio.speed,
                    volume=self.config.audio.volume,
                    phoneme_lang=seg_phoneme_lang,
                    stop_event=stop_event,
                ):
                    produced = True
                    any_audio = True
                    if not _enqueue(chunk_data):
                        return
                # If synthesis failed, retry without the phoneme override
                if not produced and seg_phoneme_lang is not None:
                    logger.warning(
                        f"Synthesis failed with phoneme_lang='{seg_phoneme_lang}', retrying without override"
                    )
                    for chunk_data in self.tts_engine.synthesize_stream(
                        seg_text,
                        language=language,
                        speed=self.config.audio.speed,
                        volume=self.config.audio.volume,
                        stop_event=stop_event,
                    ):
                        any_audio = True
                        if not _enqueue(chunk_data):
                            return
            # An engine that cannot speak (no voice configured, model missing,
            # download failed) logs why and yields nothing: report it as a
            # failure instead of a reading that silently produced no sound.
            if segments and not any_audio and not stop_event.is_set():
                error_holder[0] = RuntimeError(
                    f"the '{self.config.voice.engine}' engine produced no audio "
                    f"for language '{language}'"
                )
        except Exception as e:
            logger.error(f"Stream generation error: {e}", exc_info=True)
            error_holder[0] = e
        finally:
            audio_queue.put(None)  # EOF — always emitted

    def _prepare_synthesis(
        self, text: str, stop_event: threading.Event, language: Optional[str] = None
    ):
        """
        Detect language and segment text. Returns (language, segments) or None if stopped.
        A given ``language`` skips detection.
        """
        detected = language or self._detect_language(text)
        if detected and self._language_voices().get(detected):
            language = detected
            logger.info(f"Detected language: {language}")
        else:
            if detected:
                logger.warning(
                    f"No voice configured for detected language '{detected}', using default."
                )
            language = self.config.voice.language
            logger.debug(f"Using default language: {language}")

        if stop_event.is_set():
            return None

        # 1. Apply heuristic text normalization (unwrap lines, de-hyphenate, list pauses)
        if getattr(self.config, "text_normalization", True):
            from .text_normalizer import normalize_text_for_tts

            text = normalize_text_for_tts(text)

        # 2. Apply neural punctuation restoration if enabled (CT-Transformer for EN/ZH)
        if getattr(self.config, "neural_punctuation", False) and hasattr(
            self, "punctuation_engine"
        ):
            text = self.punctuation_engine.add_punctuation(text, language=language)

        # 3. Preprocess text to expand math symbols, emojis, and domain/filename dots
        text = self.tts_engine.preprocess_text(text, language)

        segments = [(text, language, None)]
        return language, segments

    def process_text(
        self, text: str, stop_event: threading.Event, language: Optional[str] = None
    ) -> bool:
        """
        Process text through TTS and play audio.

        Args:
            text: Text to process
            stop_event: Event to signal interruption
            language: Read in this language instead of detecting it

        Returns:
            True if successful, False otherwise
        """
        logger.info(f"Processing text: {len(text)} characters")

        if stop_event.is_set():
            return False

        result = self._prepare_synthesis(text, stop_event, language=language)
        if result is None:
            return False
        language, segments = result

        audio_queue = queue.Queue(maxsize=10)
        error_holder: list = [None]

        threading.Thread(
            target=self._run_synthesis,
            args=(segments, language, audio_queue, stop_event, error_holder),
            daemon=True,
        ).start()

        success = self.audio_player.play_stream(
            audio_queue,
            pitch=self.config.audio.pitch,
            bass=self.config.audio.bass,
            treble=self.config.audio.treble,
        )

        if error_holder[0] is not None:
            logger.error(f"TTS generation failed: {error_holder[0]}")
            if (
                getattr(self.config.audio, "sound_feedback", True)
                and not stop_event.is_set()
            ):
                SoundFeedback.play_error()
            return False

        if stop_event.is_set():
            logger.info("Playback stopped by user")
            return False

        if not success:
            logger.error("Stream playback failed")
            if (
                getattr(self.config.audio, "sound_feedback", True)
                and not stop_event.is_set()
            ):
                SoundFeedback.play_error()
            return False

        logger.info("Successfully read text")
        return True

    def run(self) -> None:
        """Run the application"""
        try:
            logger.info("Starting Select-to-Speech application")
            signal.signal(signal.SIGINT, self._signal_handler)
            signal.signal(signal.SIGTERM, self._signal_handler)

            # Start listeners
            self.selection_listener.start()
            self.keyboard_handler.start()

            logger.info("Application running. Press Alt+Esc to read selected text")
            logger.info("Press Ctrl+C to exit")

            # Keep the application running
            # (signal.pause() does not exist on Windows; a timed wait also lets
            # the main thread run the signal handlers there.)
            while not self.should_exit:
                time.sleep(0.2)

        except KeyboardInterrupt:
            logger.info("Interrupted by user")
        except Exception as e:
            logger.error(f"Application error: {e}", exc_info=True)
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        """Shutdown the application gracefully"""
        logger.info("Shutting down...")

        try:
            self.keyboard_handler.stop()
            self.selection_listener.stop()
            self.audio_player.stop()
            self.tts_engine.stop()
            self.audio_player.ducker.restore_now()
        except Exception as e:
            logger.error(f"Error during shutdown: {e}")

        logger.info("Application stopped")


def main() -> int:
    """Start the backend daemon (CLI subcommands are dispatched in entrypoint.py)."""
    from select_to_speech.api.server import run_server

    try:
        res = run_server()
        return res if isinstance(res, int) else 0
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
