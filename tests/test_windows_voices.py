"""The Windows voices engine, with a fake SAPI backend (runs on any platform)."""

import sys
import threading
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from select_to_speech import config as config_module
from select_to_speech import tts_engine as tts_engine_module
from select_to_speech.config import AppConfig, VoiceConfig, _migrate_config_dict
from select_to_speech.tts_engine import KokoroEngine, tts_engine_class
from select_to_speech.windows import sapi_engine
from select_to_speech.windows.sapi_engine import (
    WindowsVoice,
    WindowsVoiceEngine,
    language_from_lcid,
    rate_from_speed,
    split_text,
)

ELSA_DESKTOP = WindowsVoice(
    "TTS_MS_IT-IT_ELSA_11.0", "Microsoft Elsa Desktop", "it", "it_IT", "desktop"
)
ZIRA = WindowsVoice(
    "TTS_MS_EN-US_ZIRA_11.0", "Microsoft Zira Desktop", "en", "en_US", "desktop"
)
COSIMO = WindowsVoice(
    "MSTTS_V110_itIT_CosimoM", "Microsoft Cosimo", "it", "it_IT", "onecore"
)
VOICES = [ELSA_DESKTOP, ZIRA, COSIMO]


class FakeBackend:
    def __init__(self, voices=VOICES):
        self.voices = list(voices)
        self.calls: list[tuple[str, str, int]] = []

    def list_voices(self):
        return list(self.voices)

    def synthesize(self, voice_id, text, rate):
        self.calls.append((voice_id, text, rate))
        # 100 samples at half scale, as 16-bit little-endian PCM
        return (np.full(100, 16384, dtype="<i2")).tobytes(), 22050


def _engine(voices=VOICES, **config):
    backend = FakeBackend(voices)
    config.setdefault("engine", "windows")
    config.setdefault("language", "it")
    return WindowsVoiceEngine(VoiceConfig(**config), backend=backend), backend


@pytest.mark.parametrize(
    "attribute,expected",
    [
        ("410", ("it", "it_IT")),
        ("409", ("en", "en_US")),
        ("409;9", ("en", "en_US")),
        ("40C", ("fr", "fr_FR")),
        ("zzz;410", ("it", "it_IT")),
        ("", ("", "")),
        ("FFFF", ("", "")),
    ],
)
def test_language_from_lcid(attribute, expected):
    assert language_from_lcid(attribute) == expected


def test_rate_follows_speed_and_stays_in_sapi_range():
    assert rate_from_speed(1.0) == 0
    assert rate_from_speed(2.0) > 0 > rate_from_speed(0.5)
    assert rate_from_speed(2.0) == -rate_from_speed(0.5)
    assert rate_from_speed(100) == 10 and rate_from_speed(0.001) == -10
    assert rate_from_speed(0) == 0
    assert all(
        rate_from_speed(a) <= rate_from_speed(b)
        for a, b in zip((0.5, 0.75, 1.0, 1.5), (0.75, 1.0, 1.5, 2.0))
    )


def test_split_text_cuts_at_sentence_ends_and_loses_nothing():
    text = "Prima frase. Seconda frase! Terza? " + "Quarta frase lunga. " * 30
    pieces = split_text(text, piece_chars=80)

    assert len(pieces) > 3
    assert " ".join(pieces) == " ".join(text.split())
    assert all(piece[-1] in ".!?" for piece in pieces)
    assert all(len(piece) <= 80 for piece in pieces)


def test_split_text_keeps_an_overlong_sentence_whole():
    long_sentence = "parola " * 100
    assert split_text(long_sentence, piece_chars=50) == [long_sentence.strip()]
    assert split_text("   ") == []


def test_every_installed_language_has_a_voice_without_configuration():
    engine, _ = _engine()
    assert engine.installed_language_voices() == {
        "en": ZIRA.id,
        "it": ELSA_DESKTOP.id,
    }


def test_configured_voice_wins_when_installed():
    engine, _ = _engine(windows_language_models={"it": COSIMO.id})
    assert engine.installed_language_voices()["it"] == COSIMO.id


def test_configured_voice_that_was_uninstalled_falls_back():
    engine, _ = _engine(windows_language_models={"it": "REMOVED_VOICE"})
    assert engine.installed_language_voices()["it"] == ELSA_DESKTOP.id


def test_language_without_voice_uses_the_default_language_voice():
    engine, backend = _engine(language="it")
    list(engine.synthesize_stream("Bonjour tout le monde.", language="fr"))
    assert backend.calls[0][0] == ELSA_DESKTOP.id


def test_synthesis_yields_float_samples_at_the_voice_sample_rate():
    engine, backend = _engine()
    chunks = list(engine.synthesize_stream("Ciao mondo.", language="it", speed=1.0))

    assert backend.calls == [(ELSA_DESKTOP.id, "Ciao mondo.", 0)]
    samples, sample_rate = chunks[0]
    assert sample_rate == 22050
    assert samples.dtype == np.float32
    assert samples == pytest.approx(np.full(100, 0.5, dtype=np.float32))


def test_speed_and_volume_are_applied():
    engine, backend = _engine()
    chunks = list(
        engine.synthesize_stream("Ciao.", language="en", speed=2.0, volume=4.0)
    )

    assert backend.calls[0][0] == ZIRA.id
    assert backend.calls[0][2] == rate_from_speed(2.0)
    # Amplified, with the peaks rounded just below full scale instead of cut
    assert 0.99 < chunks[0][0].max() <= 1.0


def test_stop_takes_effect_between_pieces():
    engine, backend = _engine()
    stop = threading.Event()
    text = "Una frase abbastanza lunga da riempire un pezzo. " * 40

    produced = 0
    for _ in engine.synthesize_stream(text, language="it", stop_event=stop):
        produced += 1
        stop.set()

    assert produced == 1
    assert len(backend.calls) == 1 < len(split_text(text))


def test_no_installed_voice_yields_nothing():
    engine, backend = _engine(voices=[])
    assert list(engine.synthesize_stream("Ciao.", language="it")) == []
    assert backend.calls == []
    assert engine.warmup() is False


def test_empty_text_yields_nothing():
    engine, backend = _engine()
    assert list(engine.synthesize_stream("   ", language="it")) == []
    assert backend.calls == []


def test_markup_characters_are_not_sent_as_markup():
    """The text is sanitized like for the other engines before it reaches SAPI."""
    engine, backend = _engine()
    list(engine.synthesize_stream("a <b> & c.", language="it"))
    assert "<" not in backend.calls[0][1]


def test_release_model_is_accepted():
    """The API releases models on every engine before deleting files."""
    engine, _ = _engine()
    engine.release_model("kokoro", "kokoro-multi-lang-v1_0", None)


# --- configuration and factory -------------------------------------------------------


def test_engine_default_per_platform(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert VoiceConfig().engine == "windows"
    assert AppConfig().voice.engine == "windows"
    monkeypatch.setattr(sys, "platform", "linux")
    assert VoiceConfig().engine == "kokoro"


def test_active_language_models_for_windows_engine():
    cfg = VoiceConfig(engine="windows", windows_language_models={"it": COSIMO.id})
    assert cfg.active_language_models() == {"it": COSIMO.id}


def test_windows_engine_from_a_copied_config_becomes_kokoro_on_linux(monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "linux")
    migrated = _migrate_config_dict({"voice": {"engine": "windows"}})
    assert migrated["voice"]["engine"] == "kokoro"


def test_windows_engine_is_kept_on_windows(monkeypatch):
    monkeypatch.setattr(config_module.sys, "platform", "win32")
    migrated = _migrate_config_dict({"voice": {"engine": "windows"}})
    assert migrated["voice"]["engine"] == "windows"
    assert _migrate_config_dict({"voice": {"engine": "bogus"}})["voice"]["engine"] == (
        "kokoro"
    )


def test_factory_picks_the_windows_engine_only_on_windows(monkeypatch):
    cfg = VoiceConfig(engine="windows")
    monkeypatch.setattr(tts_engine_module.sys, "platform", "win32")
    assert tts_engine_class(cfg) is WindowsVoiceEngine
    monkeypatch.setattr(tts_engine_module.sys, "platform", "linux")
    assert tts_engine_class(cfg) is KokoroEngine


# --- app and API ---------------------------------------------------------------------


def _app_with_engine(engine):
    from select_to_speech.main import SelectToSpeechApp

    config = AppConfig(voice=engine.voice_config)
    with (
        patch("select_to_speech.main.create_selection_listener"),
        patch("select_to_speech.main.KeyboardHandler"),
        patch("select_to_speech.main.get_tts_engine", return_value=engine),
        patch("select_to_speech.main.AudioPlayer"),
        patch.object(SelectToSpeechApp, "_setup_logging"),
    ):
        return SelectToSpeechApp(config)


def test_detector_covers_the_languages_with_an_installed_voice():
    from lingua import Language

    engine, _ = _engine()
    app = _app_with_engine(engine)

    assert set(app._detector_languages()) == {Language.ITALIAN, Language.ENGLISH}
    assert app._language_voices() == {"en": ZIRA.id, "it": ELSA_DESKTOP.id}


def test_detected_language_with_an_installed_voice_is_spoken_in_it():
    engine, _ = _engine(language="it")
    app = _app_with_engine(engine)

    language, _segments = app._prepare_synthesis(
        "This is a full English sentence about software design principles.",
        threading.Event(),
    )
    assert language == "en"


def test_language_voices_of_other_engines_come_from_the_configuration():
    from select_to_speech.main import SelectToSpeechApp

    app = MagicMock()
    app.config = AppConfig(voice=VoiceConfig(engine="kokoro"))
    del app.tts_engine.installed_language_voices

    voices = SelectToSpeechApp._language_voices(app)
    assert voices == app.config.voice.active_language_models()


def test_api_lists_windows_engine_and_voices_only_on_windows(monkeypatch):
    import select_to_speech.api.server as server

    monkeypatch.setattr(sys, "platform", "linux")
    assert [e["id"] for e in server.get_engines()] == ["kokoro", "piper", "supertonic"]
    assert server.get_voices(engine="windows") == {}
    assert server.get_model_installed(engine="windows") == {"installed": False}

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sapi_engine, "installed_voices", lambda backend=None: VOICES)
    engines = server.get_engines()
    assert engines[0] == {"id": "windows", "name": "Windows", "downloadable": False}
    assert [e["id"] for e in engines[1:]] == ["kokoro", "piper", "supertonic"]

    voices = server.get_voices(engine="windows")
    assert list(voices) == ["en", "it"]
    assert [v["id"] for v in voices["it"]] == [ELSA_DESKTOP.id, COSIMO.id]
    assert voices["it"][0] == {
        "id": ELSA_DESKTOP.id,
        "name": "Microsoft Elsa Desktop",
        "quality": None,
        "precision": None,
        "size_bytes": None,
        "installed": True,
        "speakers": [],
    }
    assert server.get_model_installed(engine="windows") == {"installed": True}


def test_windows_voices_cannot_be_downloaded():
    import select_to_speech.api.server as server
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        server.start_download(model_id="x", engine="windows")
    assert exc.value.status_code == 400


def test_sapi_objects_are_created_with_late_binding(monkeypatch):
    """No wrapper module generated from SAPI's type library is involved.

    A generated wrapper is tied to the date of the library file on the machine
    that wrote it: the installed program, compiled elsewhere, found no voices.
    """
    import sys
    import types

    calls = []
    client = types.ModuleType("comtypes.client")
    client.CreateObject = lambda progid, **kwargs: calls.append((progid, kwargs))
    package = types.ModuleType("comtypes")
    package.client = client
    monkeypatch.setitem(sys.modules, "comtypes", package)
    monkeypatch.setitem(sys.modules, "comtypes.client", client)

    from select_to_speech.windows import sapi_engine

    sapi_engine._create("SAPI.SpVoice")
    assert calls == [("SAPI.SpVoice", {"dynamic": True})]
