---
name: tts-audio-pipeline
description: Load this skill when working on the speech synthesis, text preprocessing, or audio playback pipeline (tts_engine.py, voice_manager.py, audio_player.py, sound_feedback.py, text_normalizer.py, punctuation_engine.py) — including Sherpa-ONNX Kokoro models, language detection, Pedalboard pitch shifting, PyAudio streaming, PulseAudio/PipeWire ducking, or the Windows voices and ducking (windows/sapi_engine.py, windows/ducking.py).
---

# TTS Synthesis, Text Preprocessing, and Audio Playback Pipeline

Scope: Text normalization, neural punctuation restoration, language detection, Sherpa-ONNX synthesis, voice management, and streaming audio playback in `src/select_to_speech/`.

## 1. End-to-End Processing Flow

1. **Text Normalization (`text_normalizer.py`)**:
   - `normalize_text_for_tts()` runs when `config.text_normalization` is enabled:
     - `dehyphenate()`: rejoins words split across line breaks (`"inter-\nfaccia"` → `"interfaccia"`).
     - `normalize_bullets_and_lists()`: strips bullet markers and ensures list items end with sentence-ending punctuation for natural prosody pauses.
     - `unwrap_lines()`: merges soft-wrapped lines within paragraphs while preserving double-newline paragraph breaks and appending periods after unpunctuated headers.
2. **Neural Punctuation (`punctuation_engine.py`)**:
   - `NeuralPunctuationEngine` wraps `sherpa_onnx.OfflinePunctuation` (`sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8`, stored in `~/.local/share/select-to-speech/punctuation/`).
   - Supports English (`en`) and Chinese (`zh`), lazily initialized and thread-safe via `self._lock`.
3. **Language Detection & Sentence Segmentation (`main.py` & `tts_engine.py`)**:
   - Uses `lingua-language-detector` (`_LINGUA_LANGUAGES` in `main.py`) to detect the language per segment when auto-detection or multi-language voice mapping is active. Read the language → voice map with `SelectToSpeechApp._language_voices()`, not from the configuration: the Windows engine fills it from the installed voices.
   - Expands currency symbols (`_CURRENCY_SYMBOLS`), math symbols (`_SYMBOL_WORDS`), and emojis (`emoji.demojize`) localized to the target language before synthesis.
4. **Synthesis (`tts_engine.py` & `voice_manager.py`)**: `tts_engine_class()` picks the engine from `voice.engine` (`kokoro`, `piper`, `supertonic`, or `windows`, see section 3). Sherpa-ONNX Kokoro:
   - Models live in `get_data_dir() / "voices"` (`~/.local/share/select-to-speech/voices/` on Linux):
     - `kokoro-multi-lang-v1_0` (FP32, `model.onnx`)
     - `kokoro-int8-multi-lang-v1_0` (INT8, `model.int8.onnx`)
   - Speaker names (`af_heart`, `if_sara`, etc.) map to integer IDs via `SPEAKER_TO_ID` / `ID_TO_SPEAKER` in `voice_manager.py` and language prefixes in `_KOKORO_LANG_PREFIXES`.
   - **Phonemes come from the app, not from sherpa-onnx** (`phonemizer.py`): sherpa-onnx 2.x has no espeak-ng, and its own English lexicon path silently skips the words it does not know. `EspeakPhonemizer` calls the espeak-ng of the `espeakng-loader` package through ctypes (one lock: espeak-ng has global state) and returns one phoneme string per sentence; the engines pass it as `GenerationConfig.phoneme_codepoints`. espeak-ng decides where clauses end (so `U.S.`, `3.5`, `e.g.` stay whole); the pause mark of each clause is read from the text it consumed (`_pause_mark`: a colon pauses like a comma, a dash like a semicolon, as in sherpa-onnx 1.x). Do not pass `data_dir` to the model configs (ignored since 2.0) and do not go back below `MIN_SHERPA_VERSION`.
   - Each engine says what the model is given in `_generation_units()`: `("phonemes", ipa)` or `("text", sentence)`, **one sentence per `generate()` call**, so that speech starts early and the stop request is seen between sentences. Kokoro: espeak-ng voice from `_KOKORO_LANG_CODES` (`en-gb-x-rp` for the `bf_`/`bm_` voices), Chinese as text (lexicon inside sherpa-onnx). Piper: the espeak-ng voice of `<voice>.onnx.json` (`piper_espeak_voice()`); a voice whose `phoneme_type` is not `espeak` is given text.
   - **Supertonic** (`SupertonicEngine`, model `sherpa-onnx-supertonic-3-tts-int8-2026-05-11`): one model, ten voices (`SUPERTONIC_VOICES`, F1–F5 then M1–M5 = speaker ids 0–9), 31 languages (`SUPERTONIC_LANGUAGES`), 44.1 kHz. It reads characters, not phonemes: the sentence goes in as text with `extra={"lang": code}` (`"na"` for a language it does not list) and `num_steps = voice.supertonic_steps`. The model pads every generation with about half a second of silence on each side, so `_trim_samples` cuts it to `LEAD_SILENCE`/`TRAIL_SILENCE`; given a whole text at once it would instead answer in blocks of ~20 s of audio. A language added to `SUPERTONIC_LANGUAGES` must also be in `_LINGUA_LANGUAGES` and in `packaging/build-lingua.sh` (`tests/test_supertonic.py` checks the first).
   - A missing espeak-ng or voice raises `PhonemizerUnavailable`, which ends the reading with the error sound: never fall back to passing text silently. `--check` reports it (`_check_espeak`).
   - A missing model is downloaded on first use. Every voice download goes through `voice_manager.DownloadTracker` (`try_begin()` refuses a second one), so `GET /download_status` shows it whoever started it. Engines call `self._announce_download(name, failed)` around it: the app sets `download_notice` to show a desktop notification (Linux).
5. **Streaming Playback, Pitch Shift & Ducking (`audio_player.py` & `sound_feedback.py`)**:
   - Synthesis runs in a producer thread pushing audio chunks to a bounded `queue.Queue`, consumed by `AudioPlayer.play_stream()`.
   - Pitch, bass and treble are one `pedalboard` board built by `AudioPlayer._tone_board()` (`PitchShift`, `LowShelfFilter`, `HighShelfFilter`), only with the effects that are not neutral.
   - **Numbers (`number_words.py`)**: only `SupertonicEngine.preprocess_text` writes numbers out in words (`prepare` before the symbol expansion, `spell_numbers` after it, with `num2words`); Kokoro and Piper leave digits to espeak-ng. An engine that gives its model text instead of phonemes must do the same.
6. **Sentence shaping (`audio_shaping.py`)**, in the worker of `_SherpaEngine.synthesize_stream`, on the audio of each sentence:
   - **Speed**: every engine class has a `SPEED = SpeedResponse(points, base)` with the measured response of its model (speed asked → speed obtained). `plan(speed)` returns the speed to ask the model and the stretch left for `time_stretch` (pedalboard). Never pass `audio.speed` to a model directly; a new engine needs its own measured curve (count speech only, without the silence at the edges).
   - `trim_silence` cuts the model's own silence, then `with_pause` appends `audio.sentence_pause / speed`.
   - `VolumeLeveler` (per voice key, `audio.normalize_volume`) and `apply_volume` (soft limiter, no hard clipping).
   - The app gives the engine the audio settings in `engine.audio_config` (`main.py`, at start and on every config change).
   - `AudioDucker` lowers background application sink-inputs via `pulsectl` on a dedicated daemon worker thread (`AudioDucker-Worker`) to avoid PulseAudio/PipeWire connection leaks, skipping its own process via `_is_own_sink_input()`.

## 2. Conventions & Safeguards

- **Thread Safety & Cancellation**:
  - Synthesis and playback run on background threads coordinated by `self._stop_event` (`threading.Event`). Any new loop in `tts_engine.py` or `audio_player.py` must check `stop_event.is_set()` promptly so user stop/pause shortcuts feel instantaneous.
  - Protect lazy model initialization or reconfiguration in `tts_engine.py` and `punctuation_engine.py` with locks.
- **Graceful Native Fallbacks**:
  - Never assume audio hardware, PulseAudio/PipeWire, or downloaded ONNX models exist at import or init time. Guard `pulsectl` with `try ... except (ImportError, OSError)` and check `is_kokoro_installed()` / `is_punct_model_installed()` before loading ONNX sessions.
- **Testing (`tests/`)**:
  - Run tests via `uv run pytest` (e.g., `uv run pytest tests/test_tts_engine.py tests/test_audio_player.py tests/test_text_normalizer.py`).
  - Mock `sherpa_onnx`, `pyaudio.PyAudio`, and `pulsectl.Pulse` in unit tests so tests pass in headless CI without audio devices or 350 MB model files.
  - `tests/conftest.py` replaces espeak-ng with `FakeEspeak` for every test (fixture `fake_espeak`: the "phonemes" are the text itself, and it records the voices asked for). Only `tests/test_phonemizer.py` loads the real library.
  - To check that a change keeps the phonemes of a language, compare them on real sentences before and after: a regular expression is not a substitute for espeak-ng's clause detection.

## 3. Windows

- **Windows voices (`windows/sapi_engine.py`)**: engine `windows`, the default on Windows and only built there; Kokoro and Piper stay selectable.
  - `WindowsVoiceEngine` renders with SAPI 5 through `comtypes` into a memory stream (22 kHz, 16-bit mono) and yields float32 samples like the Sherpa engines, so speed, volume, pitch, pause, stop, device and ducking go through the same playback pipeline. Do not let SAPI play to the speakers itself.
  - Both voice registries are listed (classic "Desktop" and OneCore).
  - Text is rendered piece by piece (`split_text`) with a stop check in between, so that stop is prompt.
  - All SAPI calls run on the single thread of `SapiBackend`: COM objects belong to the thread that created them.
  - No voice needs configuring: `installed_language_voices()` gives every installed language a voice, `voice.windows_language_models` overrides it, and a language without a voice is read with the default language's voice.
  - Nothing to download: `GET /engines` marks it `downloadable: false`.
- **Ducking (`windows/ducking.py`)**: `AudioDucker` keeps its queue and worker thread and delegates to `WindowsDucker` (per-application audio sessions via `pycaw`). That worker is the only thread allowed to touch those COM objects, and COM is never uninitialized per action. It ducks only sessions that are active and identifies its own by process id. `AudioDucker.restore_now()` waits for the restoration at shutdown.
- **Tests** inject fake backends (`tests/test_windows_voices.py`, `tests/test_windows_ducking.py`) and run on Linux.
- **Late binding only**: SAPI objects are created with `_create()` (`comtypes.client.CreateObject(progid, dynamic=True)`), never with a plain `CreateObject`/`GetModule`. Those wrap the object with a module generated from the type library (`comtypes.gen`), which comtypes accepts only if the library file has the date it had when the module was written: compiled into the installed program, the modules of the build machine were rejected on every other computer and no voice was found.
