"""What is done to the audio of a sentence between the voice model and the player.

The models differ in ways the settings should not show: how fast they speak at
"speed 1", how far they follow a speed, how loud each voice is, how much silence
they leave around a sentence. This module evens that out:

- ``SpeedResponse``: the speed to ask a model for, and what is left to do by
  stretching the audio, so that a speed means the same with every engine;
- ``trim_silence`` and a pause of a chosen length after each sentence;
- ``VolumeLeveler``: the same loudness for every voice;
- ``soft_limit``: a volume above 1 rounds the peaks instead of cutting them.
"""

import logging
from bisect import bisect_left
from typing import Optional, Sequence

import numpy as np

logger = logging.getLogger(__name__)

# Below this level a sample counts as silence (the models are not perfectly quiet)
SILENCE_LEVEL = 0.01
# Silence kept around the speech of a sentence, before the pause is added (seconds)
EDGE_SILENCE = 0.03


# ── Speed ─────────────────────────────────────────────────────────────────────


class SpeedResponse:
    """How a voice model follows the speed it is asked for.

    ``points`` are measurements ``(speed asked of the model, speed obtained)``,
    relative to the model at speed 1 and counting speech only. ``base`` is the
    model speed that gives the pace the app calls 1.0; ``pace`` does the same
    without asking the model for it, for a model that reads worse when hurried.
    Beyond the last point the model no longer follows (or loses words): the
    rest is done on the audio.
    """

    def __init__(
        self,
        points: Sequence[tuple[float, float]],
        base: float = 1.0,
        pace: float = 1.0,
    ):
        self._asked = [p[0] for p in points]
        self._obtained = [p[1] for p in points]
        self.base = base
        self.pace = pace

    def _obtained_at(self, asked: float) -> float:
        return float(np.interp(asked, self._asked, self._obtained))

    def plan(self, speed: float) -> tuple[float, float]:
        """``(speed to ask the model, stretch left to apply to its audio)``.

        The stretch is 1.0 when the model reaches the speed by itself.
        """
        target = speed * self.pace * self._obtained_at(self.base)
        lowest, highest = self._obtained[0], self._obtained[-1]
        reachable = min(max(target, lowest), highest)
        # Invert the measured curve (it rises with the speed asked)
        index = bisect_left(self._obtained, reachable)
        if index == 0:
            asked = self._asked[0]
        else:
            x0, x1 = self._asked[index - 1], self._asked[index]
            y0, y1 = self._obtained[index - 1], self._obtained[index]
            asked = x0 + (x1 - x0) * (reachable - y0) / (y1 - y0)
        stretch = target / reachable
        if abs(stretch - 1.0) < 0.03:
            stretch = 1.0
        return asked, stretch


def time_stretch(samples: np.ndarray, sample_rate: int, factor: float) -> np.ndarray:
    """The same speech ``factor`` times faster, at the same pitch."""
    if factor == 1.0 or len(samples) == 0:
        return samples
    try:
        from pedalboard import time_stretch as stretch

        stretched = stretch(samples, float(sample_rate), stretch_factor=factor)
        return np.asarray(stretched, dtype=np.float32).reshape(-1)
    except Exception as exc:  # the speed is then only what the model reached
        logger.warning(f"Could not stretch the audio by {factor:.2f}: {exc}")
        return samples


# ── Silence ───────────────────────────────────────────────────────────────────


def trim_silence(
    samples: np.ndarray, sample_rate: int, keep: float = EDGE_SILENCE
) -> np.ndarray:
    """Cut the silence before and after the speech, keeping ``keep`` seconds.

    Audio that is silence only is returned as it is.
    """
    loud = np.flatnonzero(np.abs(samples) > SILENCE_LEVEL)
    if loud.size == 0:
        return samples
    margin = int(keep * sample_rate)
    start = max(0, int(loud[0]) - margin)
    end = min(len(samples), int(loud[-1]) + 1 + margin)
    return samples[start:end]


def with_pause(samples: np.ndarray, sample_rate: int, pause: float) -> np.ndarray:
    """The audio followed by ``pause`` seconds of silence."""
    count = int(max(0.0, pause) * sample_rate)
    if count == 0:
        return samples
    return np.concatenate([samples, np.zeros(count, dtype=samples.dtype)])


# ── Loudness ──────────────────────────────────────────────────────────────────

# Level every voice is brought to: RMS of the spoken parts, -20 dBFS
TARGET_RMS = 0.1
_FRAME_SECONDS = 0.02
_SPEECH_LEVEL = 0.02
_MAX_GAIN = 4.0  # 12 dB either way: a faint noise is not turned into speech
# Soft limiter: untouched below the knee, rounded towards 1.0 above it
_LIMIT_KNEE = 0.8


def speech_rms(samples: np.ndarray, sample_rate: int) -> Optional[float]:
    """RMS of the parts where someone speaks (pauses do not count), or None."""
    frame = max(1, int(_FRAME_SECONDS * sample_rate))
    count = len(samples) // frame
    if count == 0:
        return None
    frames = samples[: count * frame].reshape(count, frame)
    spoken = frames[np.abs(frames).max(axis=1) > _SPEECH_LEVEL]
    if len(spoken) == 0:
        return None
    return float(np.sqrt(np.mean(np.square(spoken, dtype=np.float64))))


class VolumeLeveler:
    """Brings every voice to the same loudness.

    The gain of a voice is measured on its sentences and moves slowly, so that a
    short or stressed sentence does not jump in volume; each voice (``key``) has
    its own, which is why switching language does not change the volume.
    """

    def __init__(self, target_rms: float = TARGET_RMS, smoothing: float = 0.3):
        self.target_rms = target_rms
        self.smoothing = smoothing
        self._gains: dict[str, float] = {}

    def gain(self, key: str, samples: np.ndarray, sample_rate: int) -> float:
        rms = speech_rms(samples, sample_rate)
        previous = self._gains.get(key)
        if rms is None:
            return previous if previous is not None else 1.0
        wanted = min(max(self.target_rms / rms, 1.0 / _MAX_GAIN), _MAX_GAIN)
        if previous is None:
            gain = wanted
        else:
            gain = previous + self.smoothing * (wanted - previous)
        self._gains[key] = gain
        return gain


def soft_limit(samples: np.ndarray) -> np.ndarray:
    """Keep the audio within ±1 by rounding the peaks instead of cutting them."""
    magnitude = np.abs(samples)
    if not len(samples) or float(magnitude.max()) <= _LIMIT_KNEE:
        return samples
    room = 1.0 - _LIMIT_KNEE
    over = magnitude > _LIMIT_KNEE
    limited = samples.copy()
    limited[over] = np.sign(samples[over]) * (
        _LIMIT_KNEE + room * np.tanh((magnitude[over] - _LIMIT_KNEE) / room)
    )
    return limited


def apply_volume(samples: np.ndarray, volume: float) -> np.ndarray:
    """The audio at ``volume`` (1.0: unchanged), never beyond full scale."""
    if volume != 1.0:
        samples = samples * np.float32(volume)
    return soft_limit(samples)
