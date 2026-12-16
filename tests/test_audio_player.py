"""
Tests for the AudioPlayer module
Tests cover initialization, playback, error handling, and cleanup
"""

import io
import queue
import wave
import pytest
from unittest.mock import MagicMock, patch

from select_to_speech.audio_player import _FRAMES_PER_BUFFER, AudioPlayer


def play_wav(player, audio_data, sample_rate=22050):
    """Play one WAV buffer through play_stream, the way the app feeds the player."""
    q = queue.Queue()
    q.put((audio_data, sample_rate))
    q.put(None)
    return player.play_stream(q)


class TestAudioPlayerInitialization:
    """Test AudioPlayer initialization"""

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_init_default_device(self, mock_pyaudio_class):
        """Test initialization with default device"""
        mock_pyaudio = MagicMock()
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()

        assert player.device_id is None
        assert player.stream is None
        assert player.is_playing is False
        assert player.pyaudio == mock_pyaudio
        mock_pyaudio_class.assert_called_once()

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_init_with_device_id(self, mock_pyaudio_class):
        """Test initialization with specific device ID"""
        mock_pyaudio = MagicMock()
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer(device_id=2)

        assert player.device_id == 2
        assert player.stream is None
        assert player.is_playing is False


class TestAudioPlayerPlayback:
    """Test AudioPlayer playback functionality"""

    def create_valid_wav_data(self, sample_rate=22050, channels=1, duration_ms=100):
        """Helper to create valid WAV audio data"""
        num_samples = int(sample_rate * duration_ms / 1000)
        sample_width = 2  # 16-bit

        # Create WAV file in memory
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(sample_width)
            wav_file.setframerate(sample_rate)
            # Write silence (zeros)
            silence = b"\x00" * (num_samples * channels * sample_width)
            wav_file.writeframes(silence)

        return wav_buffer.getvalue()

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_valid_audio(self, mock_pyaudio_class):
        """Test playing valid audio data"""
        # Setup mocks
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8  # Dummy format
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        audio_data = self.create_valid_wav_data()

        result = play_wav(player, audio_data, 22050)

        assert result is True
        assert player.is_playing is False  # Should be False after playback
        mock_stream.write.assert_called()
        mock_stream.stop_stream.assert_called_once()
        mock_stream.close.assert_called_once()

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_stream_opened_with_explicit_buffer_size(self, mock_pyaudio_class):
        """The stream must not use PortAudio's minimal latency, which underruns under PipeWire"""
        mock_pyaudio = MagicMock()
        mock_pyaudio.open.return_value = MagicMock()
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        assert play_wav(player, self.create_valid_wav_data(), 22050) is True

        kwargs = mock_pyaudio.open.call_args.kwargs
        assert kwargs["frames_per_buffer"] == _FRAMES_PER_BUFFER

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_empty_audio_data(self, mock_pyaudio_class):
        """Test playing with empty audio data"""
        mock_pyaudio = MagicMock()
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        result = play_wav(player, b"")

        # An empty chunk is skipped: nothing to play, no stream opened
        assert result is True
        mock_pyaudio.open.assert_not_called()

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_invalid_wav_data(self, mock_pyaudio_class):
        """Test playing with invalid WAV data"""
        mock_pyaudio = MagicMock()
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        # Invalid WAV data (just random bytes)
        invalid_data = b"this is not valid wav data"

        result = play_wav(player, invalid_data, 22050)

        assert result is False

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_stream_open_failure(self, mock_pyaudio_class):
        """Test handling when stream fails to open on all devices"""
        mock_pyaudio = MagicMock()
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio.open.side_effect = Exception("Device not available")
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer(device_id=0)
        audio_data = self.create_valid_wav_data()

        result = play_wav(player, audio_data, 22050)

        assert result is False

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_write_failure(self, mock_pyaudio_class):
        """Test handling when audio write fails during playback"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_stream.write.side_effect = Exception("Write failed")
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        audio_data = self.create_valid_wav_data()

        result = play_wav(player, audio_data, 22050)

        assert result is False
        mock_stream.stop_stream.assert_called_once()
        mock_stream.close.assert_called_once()

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_with_custom_channels(self, mock_pyaudio_class):
        """Test playing audio with multiple channels"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        audio_data = self.create_valid_wav_data(channels=2)

        result = play_wav(player, audio_data, 44100)

        assert result is True
        mock_stream.write.assert_called()

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_stream(self, mock_pyaudio_class):
        """Test streaming audio playback"""
        import queue

        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        audio_data = self.create_valid_wav_data()

        q = queue.Queue()
        q.put((audio_data, 22050))
        q.put(None)  # EOF

        result = player.play_stream(q)

        assert result is True
        mock_stream.write.assert_called()
        mock_stream.stop_stream.assert_called_once()
        mock_stream.close.assert_called_once()

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_stream_numpy_float32(self, mock_pyaudio_class):
        """Test streaming raw float32 numpy audio array without WAV decoding"""
        import queue
        import numpy as np

        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        samples = np.linspace(-0.5, 0.5, 2400, dtype=np.float32)

        q = queue.Queue()
        q.put((samples, 24000))
        q.put(None)  # EOF

        result = player.play_stream(q)

        assert result is True
        mock_stream.write.assert_called()
        mock_stream.stop_stream.assert_called_once()
        mock_stream.close.assert_called_once()

    def test_tone_board_holds_only_the_effects_asked_for(self):
        from pedalboard import HighShelfFilter, LowShelfFilter, PitchShift

        assert AudioPlayer._tone_board(1.0, 0.0, 0.0) is None
        board = AudioPlayer._tone_board(1.2, 0.0, -3.0)
        assert [type(effect) for effect in board] == [PitchShift, HighShelfFilter]
        assert board[1].gain_db == pytest.approx(-3.0)
        (bass,) = AudioPlayer._tone_board(1.0, 6.0, 0.0)
        assert isinstance(bass, LowShelfFilter) and bass.gain_db == pytest.approx(6.0)

    @pytest.mark.parametrize("bass, treble", [(9.0, 0.0), (0.0, 9.0)])
    def test_tone_changes_the_part_of_the_spectrum_it_names(self, bass, treble):
        import numpy as np

        rate = 24000
        t = np.arange(rate) / rate
        low = (0.1 * np.sin(2 * np.pi * 80 * t)).astype(np.float32)
        high = (0.1 * np.sin(2 * np.pi * 8000 * t)).astype(np.float32)
        board = AudioPlayer._tone_board(1.0, bass, treble)

        def level(x):
            return float(np.sqrt(np.mean(board(x, sample_rate=rate, reset=True)[2000:] ** 2)))

        raised, kept = (low, high) if bass else (high, low)
        assert level(raised) > 2.0 * 0.0707  # +9 dB is 2.8 times
        assert level(kept) == pytest.approx(0.0707, rel=0.1)

    @pytest.mark.parametrize(
        "sample_rate", [24000, 16000, 22050]
    )  # Kokoro, Piper x_low, Piper medium
    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_stream_pitch_keeps_end_of_audio(
        self, mock_pyaudio_class, sample_rate
    ):
        """Pitch shifting must not swallow the last ~1 s (PitchShift latency) of a reading."""
        import queue
        import numpy as np

        written = []
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_stream.write.side_effect = written.append
        mock_stream.get_output_latency.return_value = 0.0
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        player._find_output_devices = lambda force_refresh=False: [None]
        t = np.arange(sample_rate * 2) / sample_rate
        sentence = (0.5 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)

        q = queue.Queue()
        for _ in range(3):  # three "sentences", as sherpa streams them
            q.put((sentence, sample_rate))
        q.put(None)

        assert player.play_stream(q, pitch=1.5) is True
        out = (
            np.frombuffer(b"".join(written), dtype=np.int16).astype(np.float32)
            / 32768.0
        )
        n_in = 3 * len(sentence)
        assert len(out) >= n_in
        last_second = out[n_in - sample_rate : n_in]
        assert np.sqrt(np.mean(last_second**2)) > 0.1


class TestAudioPlayerDeviceHandling:
    """Test device handling and fallback mechanisms"""

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_device_fallback_mechanism(self, mock_pyaudio_class):
        """Test that fallback devices are tried when primary fails"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()

        # Make first attempt fail, second succeed
        mock_pyaudio.open.side_effect = [
            Exception("Device 0 failed"),
            mock_stream,  # Device 6 succeeds
        ]
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio.get_device_info_by_index.return_value = {"name": "Test Device"}
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer(device_id=0)
        audio_data = self.create_valid_wav_data()

        result = play_wav(player, audio_data, 22050)

        # Should succeed on fallback device
        assert result is True
        # open() should have been called twice (first failed, second succeeded)
        assert mock_pyaudio.open.call_count == 2

    def create_valid_wav_data(self, sample_rate=22050, channels=1, duration_ms=100):
        """Helper to create valid WAV audio data"""
        num_samples = int(sample_rate * duration_ms / 1000)
        sample_width = 2
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(sample_width)
            wav_file.setframerate(sample_rate)
            silence = b"\x00" * (num_samples * channels * sample_width)
            wav_file.writeframes(silence)
        return wav_buffer.getvalue()


class TestAudioPlayerCleanup:
    """Test cleanup and resource management"""

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_stop_with_active_stream(self, mock_pyaudio_class):
        """Test stopping with an active stream"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        player.stream = mock_stream
        player.is_playing = True

        player.stop()

        assert player._stop_requested is True
        assert player.is_playing is True  # Set to False by play thread, not stop()

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_stop_without_stream(self, mock_pyaudio_class):
        """Test stopping when no stream is active"""
        mock_pyaudio = MagicMock()
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        player.stream = None

        # Should not raise any exception
        player.stop()

        assert player.is_playing is False

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_stop_with_stream_close_error(self, mock_pyaudio_class):
        """Test handling errors when closing stream"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_stream.stop_stream.side_effect = Exception("Stop failed")
        mock_stream.close.side_effect = Exception("Close failed")
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        player.stream = mock_stream

        # Should not raise exception even when close operations fail
        player.stop()

        assert player._stop_requested is True

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_cleanup_on_deletion(self, mock_pyaudio_class):
        """Test cleanup when object is deleted"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        player.stream = mock_stream

        # Trigger __del__
        del player

        # Verify pyaudio.terminate() was called
        mock_pyaudio.terminate.assert_called_once()


class TestAudioPlayerEdgeCases:
    """Test edge cases and error conditions"""

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_multiple_times(self, mock_pyaudio_class):
        """Test playing multiple times sequentially"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        audio_data = self.create_valid_wav_data()

        # Play twice
        result1 = play_wav(player, audio_data, 22050)
        result2 = play_wav(player, audio_data, 22050)

        assert result1 is True
        assert result2 is True
        # Should open stream twice
        assert mock_pyaudio.open.call_count == 2

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_is_playing_flag(self, mock_pyaudio_class):
        """Test that is_playing flag is properly managed"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        audio_data = self.create_valid_wav_data()

        # Initially false
        assert player.is_playing is False

        # Simulate play (would be set to True during play, then False after)
        player.is_playing = True
        assert player.is_playing is True

        play_wav(player, audio_data, 22050)
        assert player.is_playing is False

    @patch("select_to_speech.audio_player.pyaudio.PyAudio")
    def test_play_after_stop_requested(self, mock_pyaudio_class):
        """Test that play_stream succeeds after stop() has been called previously"""
        mock_pyaudio = MagicMock()
        mock_stream = MagicMock()
        mock_pyaudio.open.return_value = mock_stream
        mock_pyaudio.get_format_from_width.return_value = 8
        mock_pyaudio_class.return_value = mock_pyaudio

        player = AudioPlayer()
        audio_data = self.create_valid_wav_data()

        # Call stop explicitly (as done when interrupting previous playback)
        player.stop()
        assert player._stop_requested is True

        # Next playback should clear _stop_requested and succeed
        res = play_wav(player, audio_data, 22050)
        assert res is True
        assert player._stop_requested is False

        # Same for play_stream
        player.stop()
        assert player._stop_requested is True
        q = queue.Queue()
        q.put((audio_data, 22050))
        q.put(None)
        res_stream = player.play_stream(q)
        assert res_stream is True
        assert player._stop_requested is False

    def create_valid_wav_data(self, sample_rate=22050, channels=1, duration_ms=100):
        """Helper to create valid WAV audio data"""
        num_samples = int(sample_rate * duration_ms / 1000)
        sample_width = 2
        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wav_file:
            wav_file.setnchannels(channels)
            wav_file.setsampwidth(sample_width)
            wav_file.setframerate(sample_rate)
            silence = b"\x00" * (num_samples * channels * sample_width)
            wav_file.writeframes(silence)
        return wav_buffer.getvalue()


if __name__ == "__main__":
    # Run tests with pytest
    pytest.main([__file__, "-v", "--tb=short"])
