"""Speed, silence and loudness of a sentence, between the model and the player."""

import numpy as np
import pytest

from select_to_speech.audio_shaping import (
    EDGE_SILENCE,
    TARGET_RMS,
    SpeedResponse,
    VolumeLeveler,
    apply_volume,
    soft_limit,
    speech_rms,
    time_stretch,
    trim_silence,
    with_pause,
)

RATE = 24000


def _tone(seconds: float, level: float, rate: int = RATE) -> np.ndarray:
    t = np.arange(int(seconds * rate)) / rate
    return (level * np.sin(2 * np.pi * 200 * t)).astype(np.float32)


def _silence(seconds: float, rate: int = RATE) -> np.ndarray:
    return np.zeros(int(seconds * rate), dtype=np.float32)


# ── Speed ─────────────────────────────────────────────────────────────────────


def test_speed_of_a_model_that_follows_is_passed_on():
    response = SpeedResponse([(0.5, 0.5), (3.0, 3.0)])
    for speed in (0.5, 1.0, 1.7, 3.0):
        asked, stretch = response.plan(speed)
        assert asked == pytest.approx(speed) and stretch == 1.0


def test_speed_asks_a_weak_model_for_more():
    """A model that gives 1.5x when asked for 2 is asked for 2 to give 1.5."""
    response = SpeedResponse([(0.5, 0.6), (1.0, 1.0), (2.0, 1.5), (3.0, 1.8)])
    asked, stretch = response.plan(1.5)
    assert asked == pytest.approx(2.0) and stretch == 1.0
    asked, stretch = response.plan(1.25)
    assert asked == pytest.approx(1.5) and stretch == 1.0


def test_speed_beyond_the_model_is_left_to_the_stretch():
    response = SpeedResponse([(0.5, 0.6), (1.0, 1.0), (2.0, 1.5), (3.0, 1.8)])
    asked, stretch = response.plan(2.7)
    assert asked == 3.0
    assert stretch == pytest.approx(2.7 / 1.8)
    # ...and below what it can slow down to
    asked, stretch = response.plan(0.5)
    assert asked == 0.5
    assert stretch == pytest.approx(0.5 / 0.6)


def test_speed_base_shifts_what_1_means():
    response = SpeedResponse([(0.5, 0.5), (1.0, 1.0), (2.0, 2.0)], base=1.2)
    assert response.plan(1.0) == (pytest.approx(1.2), 1.0)
    assert response.plan(1.5) == (pytest.approx(1.8), 1.0)


def test_speed_pace_is_done_on_the_audio():
    """A model that reads worse when hurried: its slowness is made up by the stretch."""
    response = SpeedResponse([(0.5, 0.5), (1.0, 1.0)], pace=1.2)
    assert response.plan(1.0) == (1.0, pytest.approx(1.2))
    assert response.plan(0.5) == (pytest.approx(0.6), 1.0)


@pytest.mark.parametrize("name", ["KokoroEngine", "PiperEngine", "SupertonicEngine"])
@pytest.mark.parametrize("speed", [0.5, 0.75, 1.0, 1.5, 2.0, 3.0])
def test_every_engine_reaches_every_speed_of_the_settings(name, speed):
    """Model speed and stretch together give the speed asked, with every engine."""
    from select_to_speech import tts_engine

    response = getattr(tts_engine, name).SPEED
    asked, stretch = response.plan(speed)
    pace_1 = response.pace * response._obtained_at(response.base)
    reached = response._obtained_at(asked) * stretch / pace_1
    assert reached == pytest.approx(speed, rel=0.04)
    assert 0.3 < stretch < 3.5


def test_time_stretch_shortens_the_audio_and_keeps_the_pitch():
    tone = _tone(2.0, 0.5)
    faster = time_stretch(tone, RATE, 1.5)
    assert len(faster) == pytest.approx(len(tone) / 1.5, rel=0.02)
    spectrum = np.abs(np.fft.rfft(faster))
    peak_hz = np.argmax(spectrum) * RATE / len(faster)
    assert peak_hz == pytest.approx(200, abs=5)
    assert time_stretch(tone, RATE, 1.0) is tone


# ── Silence ───────────────────────────────────────────────────────────────────


def test_trim_silence_keeps_a_short_margin():
    padded = np.concatenate([_silence(0.5), _tone(1.0, 0.5), _silence(0.7)])
    trimmed = trim_silence(padded, RATE)
    assert len(trimmed) == pytest.approx((1.0 + 2 * EDGE_SILENCE) * RATE, abs=RATE * 0.01)
    # Nothing but silence: left as it is
    assert len(trim_silence(_silence(0.2), RATE)) == int(0.2 * RATE)


def test_pause_is_appended_as_silence():
    tone = _tone(0.5, 0.5)
    paused = with_pause(tone, RATE, 0.25)
    assert len(paused) == len(tone) + RATE // 4
    assert not paused[len(tone) :].any()
    assert with_pause(tone, RATE, 0.0) is tone


# ── Loudness ──────────────────────────────────────────────────────────────────


def test_speech_rms_ignores_pauses():
    spoken = _tone(1.0, 0.5)
    with_gap = np.concatenate([spoken, _silence(3.0)])
    assert speech_rms(with_gap, RATE) == pytest.approx(speech_rms(spoken, RATE), rel=0.02)
    assert speech_rms(_silence(1.0), RATE) is None


def test_leveler_brings_voices_to_the_same_loudness():
    leveler = VolumeLeveler()
    loud, quiet = _tone(1.0, 0.6), _tone(1.0, 0.06)
    for key, voice in (("loud", loud), ("quiet", quiet)):
        gain = leveler.gain(key, voice, RATE)
        assert speech_rms(voice * gain, RATE) == pytest.approx(TARGET_RMS, rel=0.08)


def test_leveler_gain_moves_slowly_and_is_bounded():
    leveler = VolumeLeveler()
    first = leveler.gain("voice", _tone(1.0, 0.2), RATE)
    # A much quieter sentence of the same voice moves the gain only part of the way
    second = leveler.gain("voice", _tone(1.0, 0.05), RATE)
    assert first < second < first * 4 * 0.5
    # Silence keeps the gain of the voice; a faint noise is not blown up
    assert leveler.gain("voice", _silence(1.0), RATE) == second
    assert VolumeLeveler().gain("noise", _tone(1.0, 0.021), RATE) <= 4.0


def test_soft_limit_rounds_the_peaks_and_leaves_the_rest():
    quiet = _tone(0.1, 0.5)
    assert soft_limit(quiet) is quiet
    loud = _tone(0.1, 1.8)
    limited = soft_limit(loud)
    assert np.abs(limited).max() <= 1.0
    below_knee = np.abs(loud) < 0.8
    assert np.array_equal(limited[below_knee], loud[below_knee])
    # Rounded, not cut: no run of samples stuck at full scale
    assert np.sum(np.abs(limited) >= 0.9999) < np.sum(np.abs(loud) >= 1.0) / 2


def test_apply_volume():
    tone = _tone(0.1, 0.25)
    assert np.abs(apply_volume(tone, 2.0)).max() == pytest.approx(0.5, rel=0.01)
    assert np.abs(apply_volume(tone, 8.0)).max() <= 1.0
    assert not apply_volume(tone, 0.0).any()
