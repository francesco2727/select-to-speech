import pytest
from unittest.mock import MagicMock, patch
import sys
import threading

import numpy as np

from select_to_speech.tts_engine import BaseTTSEngine
from select_to_speech.config import VoiceConfig


class DummyEngine(BaseTTSEngine):
    def synthesize_stream(self, text, language=None, speed=1.0, volume=1.0):
        pass

    def stop(self):
        pass


def test_sanitize_text():
    config = VoiceConfig()
    engine = DummyEngine(config)

    dirty_text = 'Hello """world"""!  \n\tHow are you?'
    clean_text = engine._sanitize_text(dirty_text)

    assert clean_text == 'Hello "world"! How are you?'

    # Test typographical apostrophes, quotes, and newlines
    typo_text = "l’app funziona con un’ora di ritardo, c’è chi dice: «bravo»!\nAltra riga di prova"
    sanitized = engine._sanitize_text(typo_text)
    assert "l'app" in sanitized
    assert "un'ora" in sanitized
    assert "c'è" in sanitized
    assert '"bravo"' in sanitized
    assert "«" not in sanitized
    assert "»" not in sanitized
    # Unpunctuated newline should receive a period
    assert 'bravo"! Altra riga di prova' in sanitized


def test_preprocess_text():
    config = VoiceConfig()
    engine = DummyEngine(config)

    # Italian math symbols & dots in domains/filenames
    text_it = "Il file.py sul dominio portal.azure.com contiene il 5% di codice + 3 - 2 * 4 / 2 = 10, che è > di 9 e < di 11. Anche -5 è negativo."
    processed_it = engine.preprocess_text(text_it, language="it")

    assert "file punto py" in processed_it
    assert "portal punto azure punto com" in processed_it
    assert "5 percento" in processed_it
    assert "più" in processed_it
    assert "meno" in processed_it
    assert "per" in processed_it
    assert "diviso" in processed_it
    assert "uguale" in processed_it
    assert "maggiore di" in processed_it
    assert "minore di" in processed_it
    assert "meno 5" in processed_it

    # Test decimal numbers and version strings are kept as is
    dec_test = "Il valore pi è 3.14 o 10.5 e la versione è 1.0."
    processed_dec = engine.preprocess_text(dec_test, language="it")
    assert "3.14" in processed_dec
    assert "10.5" in processed_dec
    assert "1.0" in processed_dec

    # Test English translations
    text_en = "File file.py at google.com has 5% plus 3 - 2 * 4 / 2 = 10. Also -5."
    processed_en = engine.preprocess_text(text_en, language="en")

    assert "file dot py" in processed_en
    assert "google dot com" in processed_en
    assert "5 percent" in processed_en
    assert "plus" in processed_en
    assert "minus" in processed_en
    assert "times" in processed_en
    assert "divided by" in processed_en
    assert "equals" in processed_en
    assert "minus 5" in processed_en


def test_preprocess_at_sign():
    engine = DummyEngine(VoiceConfig())
    it = engine.preprocess_text("Scrivi a mario@example.com", language="it")
    assert "mario chiocciola example punto com" in " ".join(it.split())
    en = engine.preprocess_text("Ping @alice", language="en")
    assert "at alice" in " ".join(en.split())
    # Languages without a word table keep the symbol untouched
    assert "@" in engine.preprocess_text("a@b", language="pl")


def test_preprocess_currencies():
    config = VoiceConfig()
    engine = DummyEngine(config)

    # Italian currency tests ($ = dollari, € = euro, £ = sterline, ¥ = yen)
    text_it = "Costa $100 oppure 50€ con sconto di £20,50 o ¥1000. Guadagno $100 milioni. Il simbolo $ rappresenta i dollari."
    processed_it = engine.preprocess_text(text_it, language="it")
    assert "100 dollari" in processed_it
    assert "50 euro" in processed_it
    assert "20,50 sterline" in processed_it
    assert "1000 yen" in processed_it
    assert "100 milioni dollari" in processed_it
    assert "dollari" in processed_it

    # Check sanitized Italian text (normalizes multiple spaces to single spaces)
    sanitized_it = engine._sanitize_text(text_it, language="it")
    assert "Il simbolo dollari rappresenta" in sanitized_it
    assert "Costa 100 dollari oppure 50 euro" in sanitized_it

    # English currency tests
    text_en = "Price is $100 or 50€ and $100 million in total."
    processed_en = engine.preprocess_text(text_en, language="en")
    assert "100 dollars" in processed_en
    assert "50 euros" in processed_en
    assert "100 million dollars" in processed_en

    # Spanish currency tests
    text_es = "El precio es $100 o 50€."
    processed_es = engine.preprocess_text(text_es, language="es")
    assert "100 dólares" in processed_es
    assert "50 euros" in processed_es

    # French currency tests
    text_fr = "Le prix est $100 ou 50€."
    processed_fr = engine.preprocess_text(text_fr, language="fr")
    assert "100 dollars" in processed_fr
    assert "50 euros" in processed_fr

    # German currency tests
    text_de = "Der Preis beträgt $100 oder 50€."
    processed_de = engine.preprocess_text(text_de, language="de")
    assert "100 Dollar" in processed_de
    assert "50 Euro" in processed_de

    # Japanese currency tests
    text_ja = "価格は$100または50€です。"
    processed_ja = engine.preprocess_text(text_ja, language="ja")
    assert "100 ドル" in processed_ja
    assert "50 ユーロ" in processed_ja


def test_base_tts_engine_update_config():
    config1 = VoiceConfig(model="af_heart")
    engine = DummyEngine(config1)
    assert engine.voice_config.model == "af_heart"

    config2 = VoiceConfig(model="am_adam")
    engine.update_config(config2)
    assert engine.voice_config.model == "am_adam"


def test_kokoro_engine_update_config_same_model():
    from select_to_speech.tts_engine import KokoroEngine

    config1 = VoiceConfig(model="kokoro-multi-lang-v1_0", language="it")
    engine = KokoroEngine(config1)
    engine.tts = MagicMock()

    config2 = VoiceConfig(model="kokoro-multi-lang-v1_0", language="en")
    engine.update_config(config2)

    assert engine.model_id == "kokoro-multi-lang-v1_0"
    assert engine.voice_config.language == "en"
    assert engine.tts is not None


def test_kokoro_engine_update_config_model_change():
    from select_to_speech.tts_engine import KokoroEngine

    config1 = VoiceConfig(model="kokoro-multi-lang-v1_0")
    engine = KokoroEngine(config1)
    engine.tts = MagicMock()

    config2 = VoiceConfig(model="kokoro-int8-multi-lang-v1_0")
    engine.update_config(config2)

    assert engine.model_id == "kokoro-int8-multi-lang-v1_0"
    assert engine.model_dir.name == "kokoro-int8-multi-lang-v1_0"
    assert engine.tts is None


def test_kokoro_synthesize_stream_native_callback():
    from select_to_speech.tts_engine import KokoroEngine
    import numpy as np

    config = MagicMock()
    config.model = "af_heart"
    engine = KokoroEngine(config)

    def fake_generate(text, gen_config, callback=None):
        if callback:
            # Simulate 2 batch callbacks
            s1 = np.ones(500, dtype=np.float32) * 0.1
            cont = callback(s1, 0.5)
            if cont:
                s2 = np.ones(500, dtype=np.float32) * 0.2
                callback(s2, 1.0)
        ret = MagicMock()
        ret.samples = np.ones(1000, dtype=np.float32)
        ret.sample_rate = 24000
        return ret

    with patch.object(engine, "_init_tts", return_value=True):
        engine.tts = MagicMock()
        engine.tts.sample_rate = 24000
        engine.tts.generate.side_effect = fake_generate

        chunks = list(
            engine.synthesize_stream(
                "Questa è una frase lunga di test per lo streaming."
            )
        )
        assert len(chunks) == 2
        for data, sr in chunks:
            assert sr == 24000
            assert len(data) > 0


def test_kokoro_synthesize_stream_early_stop():
    from select_to_speech.tts_engine import KokoroEngine
    import numpy as np
    import threading

    config = MagicMock()
    config.model = "af_heart"
    engine = KokoroEngine(config)
    stop_event = threading.Event()

    calls = []

    def fake_generate(text, gen_config, callback=None):
        if callback:
            s1 = np.ones(500, dtype=np.float32) * 0.1
            calls.append(1)
            stop_event.set()  # Stop triggered after 1st batch
            cont = callback(s1, 0.5)
            if cont:
                s2 = np.ones(500, dtype=np.float32) * 0.2
                calls.append(2)
                callback(s2, 1.0)
        ret = MagicMock()
        return ret

    with patch.object(engine, "_init_tts", return_value=True):
        engine.tts = MagicMock()
        engine.tts.sample_rate = 24000
        engine.tts.generate.side_effect = fake_generate

        chunks = list(
            engine.synthesize_stream(
                "Testo con stop anticipato.", stop_event=stop_event
            )
        )
        assert len(chunks) <= 1
        assert len(calls) == 1


@pytest.mark.parametrize("version", ["1.13.8", "2.0.3", ""])
def test_init_tts_rejects_sherpa_onnx_without_phoneme_input(version):
    """Before 2.0.4 the voices cannot be given the phonemes the app computes."""
    import types
    from select_to_speech.tts_engine import KokoroEngine

    config = MagicMock()
    config.model = "af_heart"
    engine = KokoroEngine(config)

    fake_sherpa = types.ModuleType("sherpa_onnx")
    fake_sherpa.__version__ = version

    with patch.dict(sys.modules, {"sherpa_onnx": fake_sherpa}):
        with patch.object(engine, "ensure_model_downloaded", return_value=True):
            assert engine._init_tts() is False
            assert engine.tts is None


@pytest.mark.parametrize("version", ["2.0.4", "2.1.0"])
def test_init_tts_accepts_sherpa_onnx_v2(version):
    import types
    from select_to_speech.tts_engine import KokoroEngine

    config = MagicMock()
    config.model = "af_heart"
    config.num_threads = 4
    config.provider = "cpu"
    engine = KokoroEngine(config)

    fake_sherpa = types.ModuleType("sherpa_onnx")
    fake_sherpa.__version__ = version
    fake_sherpa.OfflineTtsKokoroModelConfig = MagicMock()
    fake_sherpa.OfflineTtsModelConfig = MagicMock()
    fake_sherpa.OfflineTtsConfig = MagicMock()
    fake_sherpa.OfflineTts = MagicMock()

    with patch.dict(sys.modules, {"sherpa_onnx": fake_sherpa}):
        with patch.object(engine, "ensure_model_downloaded", return_value=True):
            assert engine._init_tts() is True
            assert engine.tts is not None
    # espeak-ng is no longer inside sherpa-onnx: no data directory is passed
    kwargs = fake_sherpa.OfflineTtsKokoroModelConfig.call_args.kwargs
    assert "data_dir" not in kwargs and "dict_dir" not in kwargs


def _kokoro_engine_with_fake_tts(language_models, language="en"):
    from select_to_speech.config import VoiceConfig
    from select_to_speech.tts_engine import KokoroEngine

    engine = KokoroEngine(
        VoiceConfig(engine="kokoro", language=language, language_models=language_models)
    )
    calls = []

    def fake_generate(text, gen_config, callback=None):
        phonemes = ["".join(chr(c) for c in s) for s in gen_config.phoneme_codepoints]
        calls.append((text, phonemes))
        callback(np.ones(10, dtype=np.float32), 1.0)

    engine.tts = MagicMock(sample_rate=24000)
    engine.tts.generate.side_effect = fake_generate
    return engine, calls


def test_kokoro_gives_the_model_phonemes_a_sentence_at_a_time(fake_espeak):
    engine, calls = _kokoro_engine_with_fake_tts({"it": "if_sara"}, language="it")
    with patch.object(engine, "_init_tts", return_value=True):
        chunks = list(
            engine.synthesize_stream("Prima frase, con virgola. Seconda frase!", "it")
        )
    assert calls == [
        ("", ["Prima frase, con virgola."]),
        ("", ["Seconda frase!"]),
    ]
    assert len(chunks) == 2
    assert fake_espeak.selected == ["it"]


@pytest.mark.parametrize(
    "voice, espeak_voice", [("af_heart", "en-us"), ("bf_emma", "en-gb-x-rp")]
)
def test_kokoro_english_voices_use_their_accent(fake_espeak, voice, espeak_voice):
    engine, _calls = _kokoro_engine_with_fake_tts({"en": voice})
    with patch.object(engine, "_init_tts", return_value=True):
        list(engine.synthesize_stream("A sentence.", "en"))
    assert fake_espeak.selected == [espeak_voice]


def test_kokoro_chinese_is_given_as_text(fake_espeak):
    """Chinese is converted by the lexicon of the model, inside sherpa-onnx."""
    engine, calls = _kokoro_engine_with_fake_tts({"zh": "zf_xiaobei"}, language="zh")
    with patch.object(engine, "_init_tts", return_value=True):
        list(engine.synthesize_stream("你好。再见。", "zh"))
    assert calls == [("你好。", []), ("再见。", [])]
    assert fake_espeak.selected == []


def test_kokoro_stops_between_sentences(fake_espeak):
    engine, calls = _kokoro_engine_with_fake_tts({"it": "if_sara"}, language="it")
    stop_event = threading.Event()
    original = engine.tts.generate.side_effect

    def generate_then_stop(text, gen_config, callback=None):
        original(text, gen_config, callback)
        stop_event.set()

    engine.tts.generate.side_effect = generate_then_stop
    with patch.object(engine, "_init_tts", return_value=True):
        list(engine.synthesize_stream("Uno. Due. Tre.", "it", stop_event=stop_event))
    assert len(calls) == 1


def _speaking_engine(audio, sentences_audio):
    """A Kokoro engine whose fake model returns the given audio for each sentence."""
    from select_to_speech.config import AudioConfig

    engine, calls = _kokoro_engine_with_fake_tts({"it": "if_sara"}, language="it")
    engine.audio_config = AudioConfig(**audio)
    pending = list(sentences_audio)

    def fake_generate(text, gen_config, callback=None):
        calls.append(gen_config.speed)
        callback(pending.pop(0), 1.0)

    engine.tts.generate.side_effect = fake_generate
    return engine, calls


def _padded_tone(level, rate=24000):
    t = np.arange(rate) / rate
    tone = (level * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    return np.concatenate([np.zeros(rate // 2, np.float32), tone, np.zeros(rate, np.float32)])


def test_sentence_silence_is_replaced_by_the_pause_of_the_settings():
    engine, _calls = _speaking_engine(
        {"sentence_pause": 0.5, "normalize_volume": False}, [_padded_tone(0.5)]
    )
    with patch.object(engine, "_init_tts", return_value=True):
        ((audio, rate),) = list(engine.synthesize_stream("Una frase.", "it"))
    # One second of speech, its own 1.5 s of silence cut, half a second of pause
    assert len(audio) == pytest.approx(1.56 * rate, abs=0.02 * rate)
    assert not audio[-rate // 2 + 10 :].any()


def test_sentence_pause_shortens_with_the_speed():
    engine, _calls = _speaking_engine(
        {"sentence_pause": 0.6, "normalize_volume": False}, [_padded_tone(0.5)]
    )
    with patch.object(engine, "_init_tts", return_value=True):
        ((audio, rate),) = list(engine.synthesize_stream("Una frase.", "it", speed=2.0))
    assert not audio[-int(0.3 * rate) + 10 :].any()
    assert audio[-int(0.4 * rate)] != 0 or audio[-int(0.4 * rate) + 1] != 0


def test_voices_are_levelled_unless_turned_off():
    from select_to_speech.audio_shaping import TARGET_RMS, speech_rms

    engine, _calls = _speaking_engine({"normalize_volume": True}, [_padded_tone(0.6)])
    with patch.object(engine, "_init_tts", return_value=True):
        ((audio, rate),) = list(engine.synthesize_stream("Una frase.", "it"))
    assert speech_rms(audio, rate) == pytest.approx(TARGET_RMS, rel=0.08)

    engine, _calls = _speaking_engine({"normalize_volume": False}, [_padded_tone(0.6)])
    with patch.object(engine, "_init_tts", return_value=True):
        ((audio, rate),) = list(engine.synthesize_stream("Una frase.", "it"))
    assert np.abs(audio).max() == pytest.approx(0.6, rel=0.01)


def test_kokoro_is_asked_for_the_speed_that_gives_the_pace_wanted():
    """Kokoro gives 1.82x when asked for 2: for 1.82x it is asked for 2, and for
    3x it is asked for all it has and the audio is stretched."""
    engine, calls = _speaking_engine({}, [_padded_tone(0.5), _padded_tone(0.5)])
    with patch.object(engine, "_init_tts", return_value=True):
        list(engine.synthesize_stream("Una frase.", "it", speed=1.82))
        ((audio, rate),) = list(engine.synthesize_stream("Una frase.", "it", speed=3.0))
    assert calls[0] == pytest.approx(2.0, abs=0.01)
    assert calls[1] == pytest.approx(2.5)
    # 1 s of speech at the model's 2.01x, stretched to 3x: 0.67 s, plus the pause
    speech = len(audio) / rate - 0.25 / 3.0
    assert speech == pytest.approx((1.0 + 0.06) * 2.01 / 3.0, abs=0.05)


def test_missing_espeak_voice_is_an_error_not_silence(monkeypatch):
    from conftest import FakeEspeak
    from select_to_speech import phonemizer

    monkeypatch.setattr(
        phonemizer, "_shared", phonemizer.EspeakPhonemizer(FakeEspeak(voices=()))
    )
    engine, calls = _kokoro_engine_with_fake_tts({"it": "if_sara"}, language="it")
    with patch.object(engine, "_init_tts", return_value=True):
        with pytest.raises(phonemizer.PhonemizerUnavailable):
            list(engine.synthesize_stream("Una frase.", "it"))
    assert calls == []


def test_kokoro_announces_a_download_and_its_failure(monkeypatch):
    from select_to_speech import voice_manager
    from select_to_speech.tts_engine import KokoroEngine

    engine = KokoroEngine(VoiceConfig(engine="kokoro"))
    notices = []
    engine.download_notice = lambda name, failed: notices.append((name, failed))
    monkeypatch.setattr(voice_manager, "is_kokoro_installed", lambda _m: False)
    monkeypatch.setattr(voice_manager, "download_kokoro", lambda _m: False)

    assert engine.ensure_model_downloaded() is False
    name = voice_manager.KOKORO_MODELS[engine.model_id]["name"]
    assert notices == [(name, False), (name, True)]


def test_kokoro_says_nothing_when_the_model_is_there(monkeypatch):
    from select_to_speech import voice_manager
    from select_to_speech.tts_engine import KokoroEngine

    engine = KokoroEngine(VoiceConfig(engine="kokoro"))
    notices = []
    engine.download_notice = lambda name, failed: notices.append((name, failed))
    monkeypatch.setattr(voice_manager, "is_kokoro_installed", lambda _m: True)
    assert engine.ensure_model_downloaded() is True
    assert notices == []
