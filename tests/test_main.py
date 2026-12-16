import pytest
from unittest.mock import MagicMock, patch
import threading

from select_to_speech.main import SelectToSpeechApp
from select_to_speech.config import AppConfig, VoiceConfig, AudioConfig, KeyboardConfig


@pytest.fixture
def mock_app():
    # The spoken notices are checked in Italian: the default language follows the session
    config = AppConfig(
        voice=VoiceConfig(engine="kokoro", language="it"),
        audio=AudioConfig(),
        keyboard=KeyboardConfig(),
    )

    with (
        patch("select_to_speech.main.create_selection_listener"),
        patch("select_to_speech.main.KeyboardHandler"),
        patch("select_to_speech.main.get_tts_engine"),
        patch("select_to_speech.main.AudioPlayer"),
    ):
        app = SelectToSpeechApp(config)
        return app


def test_app_initialization(mock_app):
    assert mock_app.tts_engine is not None
    assert mock_app.audio_player is not None
    assert mock_app.selection_listener is not None
    assert mock_app.keyboard_handler is not None


def test_on_text_selected(mock_app):
    mock_app._process_thread = MagicMock()
    mock_app._process_thread.is_alive.return_value = False

    with (
        patch("threading.Thread") as mock_thread,
        patch("select_to_speech.main.SoundFeedback"),
    ):
        mock_app._on_text_selected("Read this text")

        mock_app.audio_player.stop.assert_called_once()
        mock_thread.assert_called_once()
        mock_thread.return_value.start.assert_called_once()

        # Stop event should be cleared before processing
        assert not mock_app._stop_event.is_set()


def test_process_text(mock_app):
    stop_event = threading.Event()

    mock_app.tts_engine.synthesize_stream.return_value = iter([(b"audio", 22050)])
    mock_app.audio_player.play_stream.return_value = True

    with patch.object(mock_app, "_detect_language", return_value="en"):
        # Process text runs background threads, since we mock play_stream and synthesize_stream, it should work
        result = mock_app.process_text("Hello there", stop_event)

        assert result is True
        # Verify the language fallback and playback
        mock_app.audio_player.play_stream.assert_called_once()


def _drain(audio_queue, pitch=1.0):
    """Stand-in for AudioPlayer.play_stream: wait for the end of the synthesis."""
    while audio_queue.get(timeout=5) is not None:
        pass
    return True


def test_process_text_fails_when_engine_produces_no_audio(mock_app, caplog):
    # An engine without a usable voice logs the reason and yields nothing.
    mock_app.tts_engine.synthesize_stream.return_value = iter([])
    mock_app.audio_player.play_stream.side_effect = _drain

    with (
        patch.object(mock_app, "_detect_language", return_value="en"),
        patch("select_to_speech.main.SoundFeedback") as feedback,
        caplog.at_level("INFO", logger="select_to_speech.main"),
    ):
        result = mock_app.process_text("Hello there", threading.Event())

    assert result is False
    feedback.play_error.assert_called_once()
    assert "produced no audio" in caplog.text
    assert "Successfully read text" not in caplog.text


def test_process_text_stopped_before_audio_is_not_an_error(mock_app):
    stop_event = threading.Event()

    def _stopped(*args, **kwargs):
        stop_event.set()
        return iter([])

    mock_app.tts_engine.synthesize_stream.side_effect = _stopped
    mock_app.audio_player.play_stream.side_effect = _drain

    with (
        patch.object(mock_app, "_detect_language", return_value="en"),
        patch("select_to_speech.main.SoundFeedback") as feedback,
    ):
        result = mock_app.process_text("Hello there", stop_event)

    assert result is False
    feedback.play_error.assert_not_called()


def test_reload_config(mock_app):
    new_config = AppConfig(
        voice=VoiceConfig(engine="kokoro", model="kokoro-v1.0-fp16"),
        audio=AudioConfig(device_id=2, ducking=False),
        keyboard=KeyboardConfig(modifier_key="control", trigger_key="F1"),
    )

    with (
        patch("select_to_speech.main.KeyboardHandler"),
        patch("select_to_speech.main.AudioPlayer"),
    ):
        mock_app.reload_config(new_config)

        mock_app.tts_engine.update_config.assert_called_once_with(new_config.voice)
        assert mock_app.config == new_config


def test_reload_config_ducking_without_device_change(mock_app):
    mock_app.audio_player.device_id = None
    mock_app.audio_player.ducker.enabled = True

    new_config = AppConfig(
        voice=VoiceConfig(model="kokoro-v1.0"),
        audio=AudioConfig(device_id=None, ducking=False),
        keyboard=KeyboardConfig(),
    )

    with patch("select_to_speech.main.KeyboardHandler"):
        mock_app.reload_config(new_config)
        assert mock_app.audio_player.ducker.enabled is False


def test_on_stop_pressed(mock_app):
    mock_app.audio_player.is_playing = True
    mock_app.selection_listener.last_selection = "Previous text"

    mock_app._on_stop_pressed()

    assert mock_app._stop_event.is_set()
    mock_app.audio_player.stop.assert_called_once()
    assert mock_app.selection_listener.last_selection == ""


def test_process_shortcut_with_new_selection(mock_app):
    mock_app.audio_player.is_playing = False
    mock_app.selection_listener.get_primary_selection.return_value = "New text to read"

    with patch.object(mock_app, "_on_text_selected") as mock_selected:
        mock_app._process_shortcut()

        assert mock_app.selection_listener.last_selection == "New text to read"
        mock_selected.assert_called_once_with("New text to read", play_feedback=True)


def test_process_shortcut_debounced(mock_app):
    with patch("threading.Thread") as mock_thread:
        mock_app._on_shortcut_pressed()
        mock_thread.assert_called_once()

        # Immediate repeated call should be debounced
        mock_app._on_shortcut_pressed()
        mock_thread.assert_called_once()


def test_detect_language_confidence_and_default_fallback(mock_app):
    mock_app.config.voice.language = "it"
    mock_app._lingua_detector = mock_app._build_lingua_detector()

    # Short text (< 20 chars) should return None to respect default language
    assert mock_app._detect_language("ciao come va") is None

    # Italian text with borrowed English words shouldn't switch away from default "it"
    italian_with_loanwords = (
        "cono che devi proprio farti fuori se vuoi fare il rock in qualche modo"
    )
    detected = mock_app._detect_language(italian_with_loanwords)
    assert detected == "it"

    # Definite English sentence should detect "en"
    english_text = (
        "This is a full English sentence explaining software design principles."
    )
    detected_en = mock_app._detect_language(english_text)
    assert detected_en == "en"


def test_init_does_not_override_signal_handlers():
    """Regression: embedded in uvicorn, the app must leave SIGTERM to the server.

    SelectToSpeechApp used to install its own SIGTERM handler in __init__, which only set
    a flag read by the standalone run() loop, so the daemon ignored SIGTERM.
    """
    import signal

    def sentinel(signum, frame):
        pass

    previous = signal.signal(signal.SIGTERM, sentinel)
    try:
        config = AppConfig(
            voice=VoiceConfig(engine="kokoro"),
            audio=AudioConfig(),
            keyboard=KeyboardConfig(),
        )
        with (
            patch("select_to_speech.main.create_selection_listener"),
            patch("select_to_speech.main.KeyboardHandler"),
            patch("select_to_speech.main.get_tts_engine"),
            patch("select_to_speech.main.AudioPlayer"),
        ):
            SelectToSpeechApp(config)
        assert signal.getsignal(signal.SIGTERM) is sentinel
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_ocr_without_tesseract_speaks_reminder_in_default_language(mock_app):
    from select_to_speech.ocr_engine import OCR_MISSING_MESSAGES

    mock_app.config.voice.language = "it"
    with (
        patch.object(mock_app.ocr_engine, "is_ready", return_value=False),
        patch.object(mock_app, "_on_text_selected") as on_text,
        patch("select_to_speech.main.ScreenCapture") as capture,
        patch("select_to_speech.main.SoundFeedback"),
    ):
        mock_app._on_ocr_pressed()

    capture.capture_region.assert_not_called()
    on_text.assert_called_once_with(
        OCR_MISSING_MESSAGES["it"], play_feedback=False, language="it"
    )


def test_forced_language_skips_detection(mock_app):
    with patch.object(mock_app, "_detect_language") as detect:
        language, _ = mock_app._prepare_synthesis(
            "Ciao", threading.Event(), language="it"
        )
    detect.assert_not_called()
    assert language == "it"


def test_ocr_missing_message_falls_back_to_english():
    from select_to_speech.ocr_engine import ocr_missing_message, OCR_MISSING_MESSAGES

    assert ocr_missing_message("xx") == OCR_MISSING_MESSAGES["en"]


def test_pause_and_stop_shortcuts_follow_the_readings_in_progress(mock_app):
    """A new reading starts before the replaced one ends: the shortcuts must stay."""
    active = mock_app.keyboard_handler.set_playback_active

    mock_app._set_reading(True)
    mock_app._set_reading(True)  # second reading replaces the first
    mock_app._set_reading(False)  # the first one winds down
    assert active.call_args_list[-1].args == (True,)
    mock_app._set_reading(False)
    assert active.call_args_list[-1].args == (False,)


def test_reading_releases_the_shortcuts_even_when_it_fails(mock_app):
    with patch.object(mock_app, "process_text", side_effect=RuntimeError("boom")):
        with pytest.raises(RuntimeError):
            mock_app._read_text("text", threading.Event())
    assert mock_app.keyboard_handler.set_playback_active.call_args_list[-1].args == (
        False,
    )


# --- Reading under the pointer ---------------------------------------------------------


def _run_pointer(mock_app, reader=None, error=None):
    """Press the shortcut and wait for the reading thread."""
    from select_to_speech.pointer_reader import PointerReading

    if reader is None and error is None:
        reader = MagicMock()
        reader.read.return_value = PointerReading("Testo sotto il mouse", "ocr")
    with (
        patch.object(mock_app, "_make_pointer_reader") as make,
        patch.object(mock_app, "_on_text_selected") as on_text,
        patch("select_to_speech.main.SoundFeedback") as feedback,
    ):
        if error is not None:
            make.return_value.read.side_effect = error
        else:
            make.return_value = reader
        mock_app._on_pointer_pressed()
        mock_app._pointer_thread.join(timeout=5)
    return on_text, feedback


def test_pointer_text_is_read(mock_app):
    on_text, feedback = _run_pointer(mock_app)
    on_text.assert_called_once_with("Testo sotto il mouse", play_feedback=False)
    feedback.play_ocr_start.assert_called_once()


def test_nothing_under_the_pointer_plays_the_error_tone(mock_app):
    reader = MagicMock()
    reader.read.return_value = None
    on_text, feedback = _run_pointer(mock_app, reader=reader)
    on_text.assert_not_called()
    feedback.play_error.assert_called_once()


def test_pointer_unavailable_is_said_in_the_default_language(mock_app):
    from select_to_speech.pointer_reader import PointerUnavailable, pointer_unavailable_message

    mock_app.config.voice.language = "it"
    on_text, _ = _run_pointer(mock_app, error=PointerUnavailable("no KWin"))
    on_text.assert_called_once_with(
        pointer_unavailable_message("it"), play_feedback=False, language="it"
    )


def test_pointer_without_tesseract_speaks_the_ocr_reminder(mock_app):
    from select_to_speech.ocr_engine import OCR_MISSING_MESSAGES
    from select_to_speech.pointer_reader import OcrUnavailable

    mock_app.config.voice.language = "it"
    on_text, _ = _run_pointer(mock_app, error=OcrUnavailable("no tesseract"))
    on_text.assert_called_once_with(
        OCR_MISSING_MESSAGES["it"], play_feedback=False, language="it"
    )


def test_no_pointer_reader_off_kde(mock_app, monkeypatch):
    monkeypatch.setattr("select_to_speech.main.sys.platform", "linux")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "GNOME")
    assert mock_app._make_pointer_reader() is None


def test_pointer_reader_on_kde(mock_app, monkeypatch):
    from select_to_speech.kde_pointer import KdeScreen

    monkeypatch.setattr("select_to_speech.main.sys.platform", "linux")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    reader = mock_app._make_pointer_reader()
    assert isinstance(reader.screen, KdeScreen)
    assert reader.accessibility is None


def test_pointer_reader_on_windows_uses_accessibility(mock_app, monkeypatch):
    from select_to_speech.windows.pointer import WindowsAccessibility, WindowsScreen

    monkeypatch.setattr("select_to_speech.main.sys.platform", "win32")
    reader = mock_app._make_pointer_reader()
    assert isinstance(reader.screen, WindowsScreen)
    assert isinstance(reader.accessibility, WindowsAccessibility)


def test_pointer_shortcut_is_registered():
    config = AppConfig(voice=VoiceConfig(engine="kokoro"))
    with (
        patch("select_to_speech.main.create_selection_listener"),
        patch("select_to_speech.main.KeyboardHandler") as handler,
        patch("select_to_speech.main.get_tts_engine"),
        patch("select_to_speech.main.AudioPlayer"),
    ):
        app = SelectToSpeechApp(config)
    kwargs = handler.call_args.kwargs
    assert kwargs["on_pointer"] == app._on_pointer_pressed
    assert kwargs["pointer_key"] == "e"


def test_download_notice_uses_the_settings_language(mock_app, monkeypatch):
    import select_to_speech.main as main_module

    monkeypatch.setattr(main_module.sys, "platform", "linux")
    mock_app.config.gui_language = "it"
    with patch("select_to_speech.desktop_notify.DesktopNotifier") as notifier:
        mock_app._notify_download("Kokoro v1.0", failed=False)
    notifier.return_value.notify.assert_called_once()
    assert notifier.return_value.notify.call_args.args[0] == "Scarico la voce"


def test_download_notice_is_not_shown_on_windows(mock_app, monkeypatch):
    import select_to_speech.main as main_module

    monkeypatch.setattr(main_module.sys, "platform", "win32")
    with patch("select_to_speech.desktop_notify.DesktopNotifier") as notifier:
        mock_app._notify_download("Kokoro v1.0", failed=False)
    notifier.assert_not_called()


def _portal_app(monkeypatch, desktop_keys):
    """An app on KDE Wayland whose desktop holds the shortcuts with ``desktop_keys``."""
    from select_to_speech import keyboard_handler as kh
    from select_to_speech.portal_shortcuts import PortalShortcutListener, same_trigger

    monkeypatch.setattr(kh.sys, "platform", "linux")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    config = AppConfig(
        voice=VoiceConfig(engine="kokoro", language="it"),
        keyboard=KeyboardConfig(trigger_key="t"),
    )
    listener = MagicMock(spec=PortalShortcutListener)
    listener.action_names = frozenset({"play", "pause", "stop", "ocr", "pointer"})
    listener.errors = {}

    def retarget(hotkeys, actions):
        listener.errors = {
            hk: "desktop_key"
            for hk, action in actions.items()
            if not same_trigger(desktop_keys[action], hk)
        }

    listener.retarget.side_effect = retarget
    with (
        patch("select_to_speech.main.create_selection_listener"),
        patch("select_to_speech.main.get_tts_engine"),
        patch("select_to_speech.main.AudioPlayer"),
        patch("select_to_speech.portal_shortcuts.PortalShortcutListener", return_value=listener),
    ):
        app = SelectToSpeechApp(config)
        app.keyboard_handler.start()
    return app, listener


DESKTOP_KEYS = {"play": "Alt+T", "pause": "Alt+W", "stop": "Alt+S", "ocr": "Alt+R", "pointer": "Alt+E"}


def test_changing_a_key_the_desktop_holds_says_where_to_change_it(monkeypatch):
    app, listener = _portal_app(monkeypatch, DESKTOP_KEYS)
    new = app.config.model_copy(deep=True)
    new.keyboard.trigger_key = "u"
    with patch.object(app, "_on_text_selected") as speak:
        app.reload_config(new)
    listener.stop.assert_not_called()  # same portal session
    text = speak.call_args.args[0]
    assert "Impostazioni di sistema" in text and "Scorciatoie" in text


def test_other_settings_or_matching_keys_say_nothing(monkeypatch):
    app, _listener = _portal_app(monkeypatch, {**DESKTOP_KEYS, "play": "Alt+U"})
    new = app.config.model_copy(deep=True)
    new.keyboard.trigger_key = "u"  # now the same key the desktop holds
    with patch.object(app, "_on_text_selected") as speak:
        app.reload_config(new)
        newer = new.model_copy(deep=True)
        newer.audio.ducking = not newer.audio.ducking
        app.reload_config(newer)
    speak.assert_not_called()


def test_changing_the_modifier_the_desktop_holds_says_where_to_change_it(monkeypatch):
    app, _listener = _portal_app(monkeypatch, DESKTOP_KEYS)
    new = app.config.model_copy(deep=True)
    new.keyboard.modifier_key = "ctrl"
    with patch.object(app, "_on_text_selected") as speak:
        app.reload_config(new)
    speak.assert_called_once()  # one message for every shortcut that changed
    assert "Impostazioni di sistema" in speak.call_args.args[0]
