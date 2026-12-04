"""Lowers the volume of other applications on Windows while speech plays.

Windows keeps one audio session per application and output device, each with its
own volume (what the Volume Mixer shows). Ducking sets the sessions of the other
applications to a low volume and puts their own volume back afterwards.
"""

import logging
import os
from typing import Any, Callable, Iterable, Optional

logger = logging.getLogger(__name__)

# AudioSessionState: a session is active while it is producing sound
_STATE_ACTIVE = 1


def _pycaw_sessions() -> Iterable[Any]:
    from pycaw.pycaw import AudioUtilities

    return AudioUtilities.GetAllSessions()


def _init_com() -> None:
    """Initialize COM on the calling thread (every thread using COM must)."""
    import comtypes

    try:
        comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    except OSError:
        # Already initialized in another mode by an import on this thread
        pass


class WindowsDucker:
    """Ducks and restores the audio sessions of other applications.

    Every method must be called from the same thread: the COM objects behind the
    sessions belong to the thread that created them.
    """

    def __init__(
        self,
        sessions: Optional[Callable[[], Iterable[Any]]] = None,
        init_thread: Optional[Callable[[], None]] = None,
    ):
        self._sessions = sessions or _pycaw_sessions
        self._init_thread = init_thread or _init_com
        self._thread_ready = False
        # session key -> volume it had before it was ducked
        self._original_volumes: dict[str, float] = {}

    def _all_sessions(self) -> list[Any]:
        if not self._thread_ready:
            # Once per thread, never per action: releasing COM while session objects
            # are still alive crashes when they are collected later
            self._init_thread()
            self._thread_ready = True
        return list(self._sessions())

    @staticmethod
    def _key(session: Any, index: int) -> str:
        """Identify one session: an application can have several (one per device)."""
        identifier = getattr(session, "InstanceIdentifier", None)
        if identifier:
            return str(identifier)
        return f"{getattr(session, 'ProcessId', 0)}:{index}"

    @staticmethod
    def _is_own(session: Any) -> bool:
        return getattr(session, "ProcessId", None) == os.getpid()

    @staticmethod
    def _is_active(session: Any) -> bool:
        return getattr(session, "State", _STATE_ACTIVE) == _STATE_ACTIVE

    def duck(self, volume: float) -> None:
        """Lower every other application that is currently producing sound.

        Silent sessions are left alone: Windows remembers each application's volume,
        so a session ducked and never restored (a killed daemon) would stay quiet.
        """
        for index, session in enumerate(self._all_sessions()):
            if self._is_own(session) or not self._is_active(session):
                continue
            control = getattr(session, "SimpleAudioVolume", None)
            if control is None:
                continue
            key = self._key(session, index)
            try:
                if key not in self._original_volumes:
                    current = float(control.GetMasterVolume())
                    if current <= volume:
                        continue  # already quieter than the ducked level
                    self._original_volumes[key] = current
                control.SetMasterVolume(volume, None)
            except Exception as e:
                logger.debug(f"Could not duck audio session {key}: {e}")

    def unduck(self) -> None:
        """Give every ducked session its volume back."""
        if not self._original_volumes:
            return
        try:
            for index, session in enumerate(self._all_sessions()):
                key = self._key(session, index)
                original = self._original_volumes.get(key)
                control = getattr(session, "SimpleAudioVolume", None)
                if original is None or control is None:
                    continue
                try:
                    control.SetMasterVolume(original, None)
                except Exception as e:
                    logger.debug(f"Could not restore audio session {key}: {e}")
        finally:
            self._original_volumes.clear()

    def ensure_own_volume_max(self) -> None:
        """Make sure our own session is not left lowered in the Volume Mixer."""
        for session in self._all_sessions():
            control = getattr(session, "SimpleAudioVolume", None)
            if control is not None and self._is_own(session):
                try:
                    control.SetMasterVolume(1.0, None)
                except Exception as e:
                    logger.debug(f"Could not raise our own audio session: {e}")
