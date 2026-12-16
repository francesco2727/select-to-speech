"""Supertonic: model management, engine, config, detection and API."""

import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from select_to_speech import voice_manager as vm
from select_to_speech.config import (
    AppConfig,
    VoiceConfig,
    _migrate_config_dict,
    get_data_dir,
)


def _install_fake_supertonic() -> Path:
    """Create the files of the extracted Supertonic archive."""
    model_dir = get_data_dir() / "voices" / vm.SUPERTONIC_MODELS[vm.SUPERTONIC_MODEL_ID]["dir_name"]
    model_dir.mkdir(parents=True)
    for name in vm.SUPERTONIC_FILES:
        (model_dir / name).write_bytes(b"\0" * 10)
    return model_dir


def _config(**kwargs) -> VoiceConfig:
    base = dict(
        engine="supertonic",
        language="it",
        supertonic_language_models={"it": "F2", "en": "M1"},
        num_threads=1,
    )
    base.update(kwargs)
    return VoiceConfig(**base)


def _engine_with_fake_tts(config=None):
    """An engine whose model is a fake recording what it is asked to speak."""
    from select_to_speech.tts_engine import SupertonicEngine

    engine = SupertonicEngine(config or _config())
    calls = []

    def fake_generate(text, gen_config, callback=None):
        calls.append((text, list(gen_config.phoneme_codepoints)))
        if callback:
            callback(np.ones(10, dtype=np.float32), 1.0)

    tts = MagicMock(sample_rate=44100)
    tts.generate.side_effect = fake_generate
    engine.tts = tts
    return engine, calls


# ── Model management ──────────────────────────────────────────────────────────


def test_supertonic_installed_needs_every_file():
    assert not vm.is_supertonic_installed()
    model_dir = _install_fake_supertonic()
    assert vm.is_supertonic_installed()
    (model_dir / "voice.bin").unlink()
    assert not vm.is_supertonic_installed()
    assert not vm.is_supertonic_installed("no-such-model")


def test_supertonic_download_is_tracked_and_not_repeated():
    def fake_extract(archive, dir_name, progress_cb=None):
        assert archive == "sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2"
        _install_fake_supertonic()
        return True

    with patch.object(vm, "_download_and_extract", side_effect=fake_extract) as dl:
        assert vm.download_supertonic()
        assert vm.download_supertonic()  # already there
        assert dl.call_count == 1
    snapshot = vm.downloads.snapshot()
    assert (snapshot["engine"], snapshot["status"]) == ("supertonic", "success")

    assert not vm.download_supertonic("no-such-model")


def test_supertonic_download_that_leaves_no_model_fails():
    with patch.object(vm, "_download_and_extract", return_value=True):
        assert not vm.download_supertonic()


def test_supertonic_delete_and_listing():
    assert not vm.delete_supertonic()
    _install_fake_supertonic()
    (listed,) = [m for m in vm.list_installed_models() if m["engine"] == "supertonic"]
    assert listed["id"] == vm.SUPERTONIC_MODEL_ID
    assert listed["size_bytes"] == 10 * len(vm.SUPERTONIC_FILES)
    assert vm.delete_supertonic()
    assert not vm.is_supertonic_installed()


# ── Config ────────────────────────────────────────────────────────────────────


def test_config_supertonic_voices_are_the_active_ones():
    config = _config()
    assert config.active_language_models() == {"it": "F2", "en": "M1"}
    assert VoiceConfig(engine="kokoro").supertonic_language_models == {
        "en": "F1",
        "it": "F1",
    }


def test_migration_keeps_supertonic_and_repairs_steps():
    migrated = _migrate_config_dict(
        {"voice": {"engine": "supertonic", "supertonic_steps": 99}}
    )
    assert migrated["voice"]["engine"] == "supertonic"
    assert migrated["voice"]["supertonic_steps"] == 5
    assert AppConfig(**migrated).voice.supertonic_steps == 5


# ── Engine ────────────────────────────────────────────────────────────────────


def test_factory_picks_supertonic():
    from select_to_speech.tts_engine import SupertonicEngine, tts_engine_class

    assert tts_engine_class(_config()) is SupertonicEngine


def test_supertonic_generation_uses_voice_language_and_steps():
    engine, _calls = _engine_with_fake_tts(_config(supertonic_steps=8))
    _tts, gen, _desc = engine._prepare_generation("en", None, 1.2)
    assert (gen.sid, gen.num_steps) == (5, 8)  # M1 is the sixth voice
    assert gen.speed == pytest.approx(1.2)
    assert gen.extra == {"lang": "en"}

    _tts, gen, _desc = engine._prepare_generation("it", None, 1.0)
    assert gen.sid == 1  # F2
    assert gen.extra == {"lang": "it"}


def test_supertonic_language_it_does_not_know_is_left_to_the_model():
    """Norwegian has no Supertonic language code: the model is told nothing ("na")
    instead of failing, and reads with the default language's voice."""
    engine, _calls = _engine_with_fake_tts()
    _tts, gen, _desc = engine._prepare_generation("no", None, 1.0)
    assert gen.extra == {"lang": "na"}
    assert gen.sid == 1


def test_supertonic_is_given_text_a_sentence_at_a_time(fake_espeak):
    engine, calls = _engine_with_fake_tts()
    chunks = list(engine.synthesize_stream("Prima frase. Seconda frase! Terza?", "it"))
    assert calls == [("Prima frase.", []), ("Seconda frase!", []), ("Terza?", [])]
    assert [sr for _, sr in chunks] == [44100] * 3
    assert fake_espeak.selected == []  # no phonemes: the model reads the characters


def test_supertonic_cuts_the_silence_around_a_sentence():
    """The model pads every generation with long silence: a sentence at a time,
    that would be a pause of over a second at each full stop."""
    engine, _calls = _engine_with_fake_tts()
    rate = 44100
    padded = np.concatenate(
        [np.zeros(rate // 2), np.full(rate, 0.5), np.zeros(rate)]
    ).astype(np.float32)

    def fake_generate(text, gen_config, callback=None):
        callback(padded, 1.0)

    engine.tts.generate.side_effect = fake_generate
    ((audio, _rate),) = list(engine.synthesize_stream("Una frase.", "it"))
    lead = int(engine.LEAD_SILENCE * rate)
    trail = int(engine.TRAIL_SILENCE * rate)
    assert len(audio) == lead + rate + trail
    assert audio[lead] == 0.5 and audio[lead - 1] == 0 and audio[lead + rate] == 0

    # Silence only (nothing to speak) is left as it is
    assert len(engine._trim_samples(np.zeros(100, dtype=np.float32), rate)) == 100


def test_supertonic_stops_between_sentences():
    engine, calls = _engine_with_fake_tts()
    stop_event = threading.Event()
    generate = engine.tts.generate.side_effect

    def generate_then_stop(text, gen_config, callback=None):
        generate(text, gen_config, callback)
        stop_event.set()

    engine.tts.generate.side_effect = generate_then_stop
    list(engine.synthesize_stream("Uno. Due. Tre. Quattro.", "it", stop_event=stop_event))
    assert calls == [("Uno.", [])]


def test_supertonic_loads_the_model_files_and_downloads_when_missing():
    from select_to_speech.tts_engine import SupertonicEngine

    engine = SupertonicEngine(_config())
    notices = []
    engine.download_notice = lambda name, failed: notices.append((name, failed))
    fake_sherpa = MagicMock()
    fake_sherpa.__version__ = "2.0.4"

    with (
        patch("select_to_speech.tts_engine._import_sherpa_onnx", return_value=fake_sherpa),
        patch("select_to_speech.tts_engine.download_supertonic", return_value=False),
    ):
        assert engine._prepare_generation("it", None, 1.0) is None
    assert notices == [("Supertonic 3 (INT8, ~129 MB)", False), ("Supertonic 3 (INT8, ~129 MB)", True)]

    model_dir = _install_fake_supertonic()
    with patch("select_to_speech.tts_engine._import_sherpa_onnx", return_value=fake_sherpa):
        assert engine._prepare_generation("it", None, 1.0) is not None
        engine._prepare_generation("en", None, 1.0)
    assert fake_sherpa.OfflineTts.call_count == 1  # loaded once
    kwargs = fake_sherpa.OfflineTtsSupertonicModelConfig.call_args.kwargs
    assert kwargs["voice_style"] == str(model_dir / "voice.bin")
    assert kwargs["vocoder"] == str(model_dir / "vocoder.int8.onnx")

    engine.release_model("supertonic", vm.SUPERTONIC_MODEL_ID)
    assert engine.tts is None


def test_supertonic_reloads_only_when_threads_or_provider_change():
    engine, _calls = _engine_with_fake_tts()
    engine.update_config(_config(supertonic_steps=10, language="en"))
    assert engine.tts is not None
    engine.update_config(_config(num_threads=3))
    assert engine.tts is None


# ── Language detection ────────────────────────────────────────────────────────


def test_every_supertonic_language_can_be_detected():
    from select_to_speech.main import _LINGUA_LANGUAGES

    assert set(vm.SUPERTONIC_LANGUAGES) <= set(_LINGUA_LANGUAGES)


# ── API ───────────────────────────────────────────────────────────────────────


def test_api_supertonic_voices_and_engine():
    import select_to_speech.api.server as server

    assert {"id": "supertonic", "name": "Supertonic"} in server.get_engines()
    voices = server.get_voices("supertonic")
    assert set(voices) == set(vm.SUPERTONIC_LANGUAGES)
    assert [v["id"] for v in voices["it"]] == list(vm.SUPERTONIC_VOICES)
    assert server.get_model_installed(engine="supertonic") == {"installed": False}
    _install_fake_supertonic()
    assert server.get_model_installed(engine="supertonic") == {"installed": True}


def test_api_supertonic_download_needs_no_model_id():
    import select_to_speech.api.server as server

    started = threading.Event()

    def fake_download(model_id, force=False):
        assert model_id == vm.SUPERTONIC_MODEL_ID
        started.set()
        return True

    fake_app = MagicMock()
    with (
        patch.object(server, "sts_app", fake_app),
        patch.object(vm, "download_supertonic", side_effect=fake_download),
    ):
        assert server.start_download(engine="supertonic") == {"status": "started"}
        assert started.wait(5)
    fake_app.tts_engine.release_model.assert_called_once_with(
        "supertonic", vm.SUPERTONIC_MODEL_ID, None
    )


def test_api_supertonic_installed_model_in_use_and_delete():
    import select_to_speech.api.server as server
    from fastapi import HTTPException

    _install_fake_supertonic()
    fake_app = MagicMock()
    fake_app.config = AppConfig(voice=_config())
    with patch.object(server, "sts_app", fake_app):
        (model,) = [m for m in server.get_installed_models() if m["engine"] == "supertonic"]
        assert model["in_use"] is True
        fake_app.config = AppConfig(voice=VoiceConfig(engine="kokoro"))
        (model,) = [m for m in server.get_installed_models() if m["engine"] == "supertonic"]
        assert model["in_use"] is False

        assert server.delete_installed_model("supertonic", vm.SUPERTONIC_MODEL_ID) == {
            "status": "deleted"
        }
        fake_app.tts_engine.release_model.assert_called_with(
            "supertonic", vm.SUPERTONIC_MODEL_ID, None
        )
        with pytest.raises(HTTPException) as exc:
            server.delete_installed_model("supertonic", vm.SUPERTONIC_MODEL_ID)
        assert exc.value.status_code == 404
