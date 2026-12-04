"""Windows audio ducking, with fake audio sessions (runs on any platform)."""

import os
import sys
import threading
from unittest.mock import patch

import pytest

from select_to_speech import audio_player as audio_player_module
from select_to_speech.audio_player import AudioDucker
from select_to_speech.windows.ducking import WindowsDucker

ACTIVE, INACTIVE = 1, 0


class FakeVolume:
    def __init__(self, level: float, broken: bool = False):
        self.level = level
        self.broken = broken

    def GetMasterVolume(self) -> float:
        if self.broken:
            raise OSError("session gone")
        return self.level

    def SetMasterVolume(self, level: float, context) -> None:
        if self.broken:
            raise OSError("session gone")
        self.level = level


class FakeSession:
    def __init__(self, pid, level=1.0, state=ACTIVE, ident=None, broken=False):
        self.ProcessId = pid
        self.State = state
        self.InstanceIdentifier = ident
        self.SimpleAudioVolume = FakeVolume(level, broken)


def _ducker(sessions):
    init_threads: list[int] = []
    ducker = WindowsDucker(
        sessions=lambda: sessions,
        init_thread=lambda: init_threads.append(threading.get_ident()),
    )
    return ducker, init_threads


def test_ducks_other_applications_and_restores_their_own_volume():
    music = FakeSession(100, level=0.8, ident="music")
    video = FakeSession(200, level=0.5, ident="video")
    ducker, _ = _ducker([music, video])

    ducker.duck(0.2)
    assert (music.SimpleAudioVolume.level, video.SimpleAudioVolume.level) == (0.2, 0.2)

    ducker.unduck()
    # Each one back to what it had, not to full volume
    assert (music.SimpleAudioVolume.level, video.SimpleAudioVolume.level) == (0.8, 0.5)


def test_our_own_session_is_never_ducked():
    own = FakeSession(os.getpid(), level=1.0, ident="own")
    other = FakeSession(100, level=1.0, ident="other")
    ducker, _ = _ducker([own, other])

    ducker.duck(0.2)

    assert own.SimpleAudioVolume.level == 1.0
    assert other.SimpleAudioVolume.level == 0.2


def test_another_python_program_is_ducked_like_any_other():
    """Ownership is the process id only, not the executable's name."""
    other_python = FakeSession(os.getpid() + 1, level=1.0, ident="python.exe")
    ducker, _ = _ducker([other_python])

    ducker.duck(0.2)

    assert other_python.SimpleAudioVolume.level == 0.2


def test_silent_sessions_are_left_alone():
    """Windows remembers per-application volumes: do not touch what is not playing."""
    idle = FakeSession(100, level=1.0, state=INACTIVE, ident="idle")
    ducker, _ = _ducker([idle])

    ducker.duck(0.2)
    ducker.unduck()

    assert idle.SimpleAudioVolume.level == 1.0


def test_session_already_quieter_than_the_ducked_level_is_not_raised():
    quiet = FakeSession(100, level=0.05, ident="quiet")
    ducker, _ = _ducker([quiet])

    ducker.duck(0.2)
    assert quiet.SimpleAudioVolume.level == 0.05
    ducker.unduck()
    assert quiet.SimpleAudioVolume.level == 0.05


def test_ducking_twice_keeps_the_first_original_volume():
    music = FakeSession(100, level=0.8, ident="music")
    ducker, _ = _ducker([music])

    ducker.duck(0.2)
    ducker.duck(0.2)  # a second sentence starts while still ducked
    ducker.unduck()

    assert music.SimpleAudioVolume.level == 0.8


def test_sessions_of_one_application_are_tracked_separately():
    """One application, two output devices, two different volumes."""
    speakers = FakeSession(100, level=0.9, ident="app|speakers")
    headset = FakeSession(100, level=0.4, ident="app|headset")
    ducker, _ = _ducker([speakers, headset])

    ducker.duck(0.2)
    ducker.unduck()

    assert speakers.SimpleAudioVolume.level == 0.9
    assert headset.SimpleAudioVolume.level == 0.4


def test_a_session_that_fails_does_not_stop_the_others():
    gone = FakeSession(100, ident="gone", broken=True)
    music = FakeSession(200, level=0.8, ident="music")
    ducker, _ = _ducker([gone, music])

    ducker.duck(0.2)
    assert music.SimpleAudioVolume.level == 0.2
    ducker.unduck()
    assert music.SimpleAudioVolume.level == 0.8


def test_session_that_ended_while_ducked_is_forgotten():
    music = FakeSession(100, level=0.8, ident="music")
    sessions = [music]
    ducker, _ = _ducker(sessions)

    ducker.duck(0.2)
    sessions.clear()  # the application closed
    ducker.unduck()

    # A later session reusing the key must not inherit the stale volume
    reused = FakeSession(300, level=0.6, ident="music")
    sessions.append(reused)
    ducker.unduck()
    assert reused.SimpleAudioVolume.level == 0.6


def test_unduck_without_duck_does_not_enumerate_sessions():
    calls = []
    ducker = WindowsDucker(
        sessions=lambda: calls.append(1) or [], init_thread=lambda: None
    )
    ducker.unduck()
    assert calls == []


def test_ensure_own_volume_max_only_touches_our_session():
    own = FakeSession(os.getpid(), level=0.3, ident="own")
    other = FakeSession(100, level=0.3, ident="other")
    ducker, _ = _ducker([own, other])

    ducker.ensure_own_volume_max()

    assert own.SimpleAudioVolume.level == 1.0
    assert other.SimpleAudioVolume.level == 0.3


def test_com_is_initialized_once_per_thread_not_per_action():
    ducker, init_threads = _ducker([FakeSession(100, ident="a")])

    ducker.duck(0.2)
    ducker.unduck()
    ducker.ensure_own_volume_max()

    assert len(init_threads) == 1


# --- AudioDucker with the Windows backend ------------------------------------------


@pytest.fixture
def windows_audio_ducker(monkeypatch):
    music = FakeSession(100, level=0.8, ident="music")
    backend, init_threads = _ducker([music])
    monkeypatch.setattr(audio_player_module, "pulsectl", None)
    with patch.object(AudioDucker, "_make_windows_backend", return_value=backend):
        ducker = AudioDucker()
    return ducker, music, init_threads


def test_audio_ducker_drives_the_windows_backend_on_its_worker(windows_audio_ducker):
    ducker, music, init_threads = windows_audio_ducker
    assert ducker.available is True

    ducker.start_ducking()
    ducker._queue.join()
    assert music.SimpleAudioVolume.level == pytest.approx(0.2)

    ducker.stop_ducking()
    ducker._queue.join()
    assert music.SimpleAudioVolume.level == 0.8
    # COM objects belong to one thread: everything ran on the worker
    assert init_threads == [ducker._worker_thread.ident]


def test_audio_ducker_disabled_does_not_duck(windows_audio_ducker):
    ducker, music, _ = windows_audio_ducker
    ducker.enabled = False

    ducker.start_ducking()
    ducker._queue.join()

    assert music.SimpleAudioVolume.level == 0.8


def test_switching_ducking_off_while_speaking_still_restores(windows_audio_ducker):
    ducker, music, _ = windows_audio_ducker
    ducker.start_ducking()
    ducker._queue.join()

    ducker.enabled = False  # the user unticks the option mid-sentence
    ducker.stop_ducking()
    ducker._queue.join()

    assert music.SimpleAudioVolume.level == 0.8


def test_restore_now_waits_for_the_volumes_to_come_back(windows_audio_ducker):
    """At shutdown the daemon must not exit with other applications still lowered."""
    ducker, music, _ = windows_audio_ducker
    ducker.start_ducking()

    assert ducker.restore_now(timeout=5) is True
    assert music.SimpleAudioVolume.level == 0.8


def test_restore_now_without_backend_returns_at_once(monkeypatch):
    monkeypatch.setattr(audio_player_module, "pulsectl", None)
    with patch.object(AudioDucker, "_make_windows_backend", return_value=None):
        ducker = AudioDucker()
    assert ducker.available is False
    assert ducker.restore_now(timeout=5) is True
    assert ducker._queue.empty()


def test_linux_never_builds_the_windows_backend(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert AudioDucker._make_windows_backend() is None


def test_app_shutdown_restores_ducked_volumes():
    from unittest.mock import MagicMock

    from select_to_speech.main import SelectToSpeechApp

    app = MagicMock()
    SelectToSpeechApp.shutdown(app)

    app.audio_player.ducker.restore_now.assert_called_once()
