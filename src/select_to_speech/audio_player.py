"""Audio playback using PyAudio"""

import io
import logging
import math
import os
import queue
import sys
import threading
import time
from typing import Optional

import pyaudio
import wave
import numpy as np
from pedalboard import HighShelfFilter, LowShelfFilter, Pedalboard, PitchShift

from .audio_shaping import soft_limit

# Where the "bass" and "treble" settings act: below the body of a voice, and
# above it where consonants are (clarity)
BASS_SHELF_HZ = 200.0
TREBLE_SHELF_HZ = 3500.0

try:
    import pulsectl
except (ImportError, OSError):
    pulsectl = None

logger = logging.getLogger(__name__)

# Bytes written to the output stream per call: small enough to react quickly to stop/pause
_CHUNK_BYTES = 4096

# Frames per PortAudio buffer (~43 ms at Kokoro's 24 kHz). Left unspecified, PortAudio picks the
# device's lowest latency (~8 ms on the PipeWire ALSA plugin), shorter than the graph cycle PipeWire
# runs at when another app is playing (1024/48000 = ~21 ms): the buffer then underruns every cycle
# and the voice crackles.
_FRAMES_PER_BUFFER = 1024


class AudioDucker:
    """Manages lowering background audio volumes asynchronously via a dedicated worker queue."""

    def __init__(self, duck_volume: float = 0.2):
        self.duck_volume = duck_volume
        self.enabled = True
        self._original_volumes: dict[int, list[float]] = {}
        self._pulse = None
        # Windows backend (audio sessions); None on Linux, where PulseAudio is used
        self._windows = self._make_windows_backend()
        self._queue: queue.Queue = queue.Queue()
        self._worker_thread = threading.Thread(
            target=self._worker_loop, daemon=True, name="AudioDucker-Worker"
        )
        self._worker_thread.start()

    @staticmethod
    def _make_windows_backend():
        if sys.platform != "win32":
            return None
        try:
            from .windows.ducking import WindowsDucker

            return WindowsDucker()
        except (ImportError, OSError) as e:
            logger.warning(f"Audio ducking is not available: {e}")
            return None

    @property
    def available(self) -> bool:
        """Whether a ducking backend exists on this system."""
        return self._windows is not None or bool(pulsectl)

    def _get_pulse(self):
        """Return a persistent Pulse connection for the worker thread, reconnecting if needed."""
        if not pulsectl:
            return None
        if self._pulse is None:
            self._pulse = pulsectl.Pulse("select-to-speech-ducker")
        return self._pulse

    def _reset_pulse(self) -> None:
        if self._pulse is not None:
            try:
                self._pulse.close()
            except Exception:
                pass
            self._pulse = None

    def _worker_loop(self) -> None:
        """Dedicated background loop that serializes all PulseAudio operations safely without leaks."""
        while True:
            action = self._queue.get()
            try:
                if action == "start":
                    self._do_duck()
                elif action == "stop":
                    self._do_unduck()
                elif action == "ensure_max":
                    self._do_ensure_own_volume_max()
            except Exception as e:
                logger.warning(f"AudioDucker action '{action}' failed: {e}")
                self._reset_pulse()
            finally:
                self._queue.task_done()

    def _is_own_sink_input(self, sink_input, my_pid: str) -> bool:
        """Check whether a PulseAudio/PipeWire sink-input belongs to this process."""
        pid_str = sink_input.proplist.get("application.process.id")
        if pid_str and str(pid_str) == my_pid:
            return True
        app_name = sink_input.proplist.get("application.name", "").lower()
        proc_bin = sink_input.proplist.get("application.process.binary", "").lower()
        return any(
            k in app_name or k in proc_bin
            for k in ("select-to-speech", "run_main", "python", "alsa plug-in")
        )

    def _do_duck(self) -> None:
        if self._windows is not None:
            if self.enabled:
                self._windows.duck(self.duck_volume)
            return
        if not self.enabled or not pulsectl:
            return

        try:
            pulse = self._get_pulse()
            if not pulse:
                return
            my_pid = str(os.getpid())
            sink_inputs = pulse.sink_input_list()

            for sink_input in sink_inputs:
                if self._is_own_sink_input(sink_input, my_pid):
                    continue

                if sink_input.index not in self._original_volumes:
                    self._original_volumes[sink_input.index] = (
                        pulse.volume_get_all_chans(sink_input)
                    )

                pulse.volume_set_all_chans(sink_input, self.duck_volume)
        except Exception as e:
            logger.warning(f"Failed to duck audio: {e}")
            self._reset_pulse()

    def _do_unduck(self) -> None:
        if self._windows is not None:
            # Even if ducking was switched off meanwhile: what was lowered comes back
            self._windows.unduck()
            return
        if not self.enabled or not pulsectl:
            self._original_volumes.clear()
            return

        if not self._original_volumes:
            return

        try:
            pulse = self._get_pulse()
            if not pulse:
                return
            for sink_input in pulse.sink_input_list():
                if sink_input.index in self._original_volumes:
                    pulse.volume_set_all_chans(
                        sink_input, self._original_volumes[sink_input.index]
                    )
        except Exception as e:
            logger.warning(f"Failed to restore audio volume: {e}")
            self._reset_pulse()
        finally:
            self._original_volumes.clear()

    def _do_ensure_own_volume_max(self) -> None:
        if self._windows is not None:
            self._windows.ensure_own_volume_max()
            return
        if not pulsectl:
            return
        try:
            pulse = self._get_pulse()
            if not pulse:
                return
            my_pid = str(os.getpid())
            for sink_input in pulse.sink_input_list():
                if self._is_own_sink_input(sink_input, my_pid):
                    pulse.volume_set_all_chans(sink_input, 1.0)
        except Exception as e:
            logger.warning(f"Failed to restore own audio volume: {e}")
            self._reset_pulse()

    def start_ducking(self) -> None:
        """Enqueue ducking request."""
        if not self.enabled or not self.available:
            return
        self._queue.put("start")

    def stop_ducking(self) -> None:
        """Enqueue volume restoration request."""
        if not self.available:
            return
        # On Windows the restoration runs even if ducking was switched off while
        # speech was playing: a lowered application must not stay lowered
        if not self.enabled and self._windows is None:
            return
        self._queue.put("stop")

    def ensure_own_volume_max(self) -> None:
        """Enqueue stream volume maximization request."""
        if not self.available:
            return
        self._queue.put("ensure_max")

    def restore_now(self, timeout: float = 2.0) -> bool:
        """Restore the ducked volumes and wait for it, before the process exits.

        The worker is a daemon thread: without waiting, a restoration still in its
        queue is lost at exit and the other applications stay quiet.
        """
        if not self.available:
            return True
        self._queue.put("stop")
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.01)
        return True


class AudioPlayer:
    """Audio playback handler using PyAudio"""

    def __init__(self, device_id: Optional[int] = None):
        self._device_id = device_id
        self._cached_devices: Optional[list[Optional[int]]] = None
        self._device_lock = threading.Lock()
        self.ducker = AudioDucker()
        self.ducker.enabled = False
        self.pyaudio = pyaudio.PyAudio()
        self.stream = None
        self.is_playing = False
        self._stop_requested = False
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._stream_lock = threading.Lock()
        self._play_lock = threading.Lock()

    @property
    def device_id(self) -> Optional[int]:
        with self._device_lock:
            return self._device_id

    @device_id.setter
    def device_id(self, value: Optional[int]) -> None:
        with self._device_lock:
            if self._device_id != value:
                self._device_id = value
                self._cached_devices = None

    def _find_output_devices(self, force_refresh: bool = False) -> list[Optional[int]]:
        with self._device_lock:
            if not force_refresh and self._cached_devices is not None:
                return list(self._cached_devices)

            devices: list[Optional[int]] = []
            if self._device_id is not None:
                devices.append(self._device_id)

            pipewire_ids: list[int] = []
            pulse_ids: list[int] = []

            try:
                device_count = self.pyaudio.get_device_count()
                for i in range(device_count):
                    try:
                        info = self.pyaudio.get_device_info_by_index(i)
                        if info.get("maxOutputChannels", 0) <= 0:
                            continue
                        name = info.get("name", "").lower()
                        if "pipewire" in name:
                            pipewire_ids.append(i)
                        elif "pulse" in name:
                            pulse_ids.append(i)
                    except Exception:
                        continue
            except Exception as e:
                logger.warning(f"Error scanning audio devices: {e}")

            devices.extend(pipewire_ids)
            devices.extend(pulse_ids)
            devices.append(None)  # Default fallback

            seen: set[Optional[int]] = set()
            unique: list[Optional[int]] = []
            for d in devices:
                if d not in seen:
                    seen.add(d)
                    unique.append(d)

            self._cached_devices = unique
            return list(self._cached_devices)

    def _open_stream_with_fallback(
        self, sample_width: int, n_channels: int, frame_rate: int
    ) -> bool:
        """Open a PyAudio output stream using cached devices, falling back to a fresh scan on failure."""
        devices = self._find_output_devices(force_refresh=False)
        for attempt in (1, 2):
            for dev_id in devices:
                try:
                    with self._stream_lock:
                        self.stream = self.pyaudio.open(
                            format=self.pyaudio.get_format_from_width(sample_width),
                            channels=n_channels,
                            rate=frame_rate,
                            output=True,
                            output_device_index=dev_id,
                            frames_per_buffer=_FRAMES_PER_BUFFER,
                        )
                    return True
                except Exception:
                    continue
            if attempt == 1:
                devices = self._find_output_devices(force_refresh=True)
        return False

    @staticmethod
    def _pitch_shift_pcm16(board: Pedalboard, frames: bytes, frame_rate: int) -> bytes:
        """Run 16-bit PCM frames through the pitch-shift board."""
        audio_float = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        processed = board(audio_float, sample_rate=frame_rate, reset=True)
        return (np.clip(processed, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()

    def _write_frames(self, frames: bytes) -> None:
        """Write PCM frames to the open stream in chunks, honouring pause and stop."""
        for i in range(0, len(frames), _CHUNK_BYTES):
            if self._stop_requested:
                break
            self._pause_event.wait()
            if self._stop_requested:
                break

            chunk = frames[i : i + _CHUNK_BYTES]
            if len(chunk) < _CHUNK_BYTES:
                chunk += b"\x00" * (_CHUNK_BYTES - len(chunk))

            with self._stream_lock:
                if self.stream and not self._stop_requested:
                    self.stream.write(chunk)

    def _drain(self) -> None:
        """Wait for the hardware buffer to empty so the last frames are not truncated."""
        if self._stop_requested or not self.stream:
            return
        try:
            latency = self.stream.get_output_latency()
            drain_time = max(0.15, min(latency * 1.2, 1.5))
        except Exception:
            drain_time = 0.3
        end_drain = time.time() + drain_time
        while time.time() < end_drain and not self._stop_requested:
            time.sleep(0.04)

    def _close_stream(self) -> None:
        with self._stream_lock:
            if self.stream:
                try:
                    self.stream.stop_stream()
                    self.stream.close()
                except Exception:
                    pass
                self.stream = None

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def pause(self) -> None:
        self._pause_event.clear()
        logger.info("Playback paused")

    def resume(self) -> None:
        self._pause_event.set()
        logger.info("Playback resumed")

    @staticmethod
    def _tone_board(pitch: float, bass: float, treble: float) -> Optional[Pedalboard]:
        """The effects for a reading (pitch, low and high tones), or None for none."""
        effects = []
        if pitch != 1.0:
            effects.append(PitchShift(semitones=12 * math.log2(pitch)))
        if bass != 0.0:
            effects.append(
                LowShelfFilter(cutoff_frequency_hz=BASS_SHELF_HZ, gain_db=bass)
            )
        if treble != 0.0:
            effects.append(
                HighShelfFilter(cutoff_frequency_hz=TREBLE_SHELF_HZ, gain_db=treble)
            )
        return Pedalboard(effects) if effects else None

    def play_stream(
        self,
        audio_generator_queue,
        pitch: float = 1.0,
        bass: float = 0.0,
        treble: float = 0.0,
    ) -> bool:
        with self._play_lock:
            self.is_playing = True
            self._stop_requested = False
            self.ducker.start_ducking()
            stream_opened = False
            board: Optional[Pedalboard] = None
            try:
                board = self._tone_board(pitch, bass, treble)
            except Exception as e:
                logger.error(
                    f"Failed to initialize the pitch and tone effects: {e}",
                    exc_info=True,
                )

            try:
                while not self._stop_requested:
                    try:
                        chunk_data = audio_generator_queue.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if chunk_data is None:
                        break

                    audio_data, sample_rate = chunk_data
                    if audio_data is None or (
                        isinstance(audio_data, (bytes, np.ndarray))
                        and len(audio_data) == 0
                    ):
                        continue

                    if isinstance(audio_data, np.ndarray):
                        n_channels = 1
                        sample_width = 2
                        frame_rate = sample_rate
                        audio_float = np.asarray(audio_data, dtype=np.float32)
                        if board is not None:
                            try:
                                # reset=True: Pedalboard compensates the ~1 s PitchShift latency and
                                # returns the whole chunk. With reset=False that second stayed in the
                                # plugin buffer and the end of every reading was cut off. Chunks are
                                # whole sentences, so resetting at their boundaries is inaudible.
                                audio_float = board(
                                    audio_float, sample_rate=frame_rate, reset=True
                                )
                            except Exception as e:
                                logger.error(
                                    f"Failed to apply pitch shift: {e}", exc_info=True
                                )
                        # The effects can raise the level: peaks are rounded, not cut
                        frames = (
                            (soft_limit(audio_float) * 32767.0)
                            .astype(np.int16)
                            .tobytes()
                        )
                    else:
                        audio_buffer = io.BytesIO(audio_data)
                        with wave.open(audio_buffer, "rb") as wav_file:
                            n_channels = wav_file.getnchannels()
                            sample_width = wav_file.getsampwidth()
                            frame_rate = wav_file.getframerate()
                            frames = wav_file.readframes(wav_file.getnframes())

                        if not frames:
                            continue

                        if board is not None and sample_width == 2:
                            try:
                                frames = self._pitch_shift_pcm16(
                                    board, frames, frame_rate
                                )
                            except Exception as e:
                                logger.error(
                                    f"Failed to apply pitch shift: {e}", exc_info=True
                                )

                    if not frames:
                        continue

                    if not stream_opened:
                        if not self._open_stream_with_fallback(
                            sample_width, n_channels, frame_rate
                        ):
                            logger.error(
                                "❌ All audio devices are busy or unavailable."
                            )
                            return False
                        stream_opened = True
                        self.ducker.ensure_own_volume_max()

                    self._write_frames(frames)

                if stream_opened:
                    self._drain()
                return not self._stop_requested

            except Exception as e:
                logger.error(f"Fatal stream playback error: {e}", exc_info=True)
                return False
            finally:
                self._close_stream()
                self.is_playing = False
                self.ducker.stop_ducking()

    def stop(self) -> None:
        self._stop_requested = True
        self._pause_event.set()
        logger.info("Audio player stop requested")

    def __del__(self) -> None:
        self._stop_requested = True
        if hasattr(self, "_pause_event") and self._pause_event:
            self._pause_event.set()
        if hasattr(self, "_stream_lock"):
            with self._stream_lock:
                if hasattr(self, "stream") and self.stream:
                    try:
                        self.stream.stop_stream()
                        self.stream.close()
                    except Exception:
                        pass
                    self.stream = None
        if hasattr(self, "pyaudio") and self.pyaudio:
            try:
                self.pyaudio.terminate()
            except Exception:
                pass
