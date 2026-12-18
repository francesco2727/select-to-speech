import queue
import threading
import time

import pytest

from select_to_speech import portal_shortcuts as gs
from select_to_speech.portal_shortcuts import (
    PortalShortcutListener,
    PortalUnavailable,
    portal_trigger,
)


class FakePortalBus:
    """The portal as seen through the bus: answers requests with Response signals."""

    unique_name = ":1.42"

    def __init__(self, has_portal=True, bind_code=0, bound=None, keys=None, version=1):
        self.has_portal = has_portal
        self.version = version
        self.keys = keys or {}  # trigger the desktop reports per id, if not the preferred one
        self.bind_code = bind_code
        self.bound = bound  # shortcut ids GNOME allows (None: all of them)
        self.calls = []
        self.subscriptions: dict[tuple, queue.Queue] = {}
        self.closed = False

    def subscribe(self, path, interface, member):
        q = queue.Queue()
        self.subscriptions[(path, interface, member)] = q
        return q

    def _respond(self, token, code, results):
        path = gs._request_path(self.unique_name, token)
        self.subscriptions[(path, gs.REQUEST_INTERFACE, "Response")].put((code, results))

    def call(self, path, interface, member, signature="", args=(), timeout=None):
        self.calls.append((interface, member, args))
        if member == "Get":
            if not self.has_portal:
                raise OSError("org.freedesktop.DBus.Error.UnknownInterface")
            return (("u", self.version),)
        if member == "CreateSession":
            token = args[0]["handle_token"][1]
            self._respond(token, 0, {"session_handle": ("s", "/session/1")})
        elif member == "BindShortcuts":
            session, shortcuts, _parent, options = args
            token = options["handle_token"][1]
            allowed = [
                (
                    sid,
                    {
                        "trigger_description": (
                            "s",
                            self.keys.get(sid, props["preferred_trigger"][1]),
                        )
                    },
                )
                for sid, props in shortcuts
                if self.bound is None or sid in self.bound
            ]
            self._respond(token, self.bind_code, {"shortcuts": ("a(sa{sv})", allowed)})
        return ()

    def press(self, shortcut_id, session="/session/1"):
        self.subscriptions[(None, gs.SHORTCUTS_INTERFACE, "Activated")].put(
            (session, shortcut_id, 0, {})
        )

    def close(self):
        self.closed = True


def _listener(bus, **callbacks):
    actions = {"<alt>+q": "play", "<alt>+w": "pause", "<alt>+s": "stop"}
    hotkeys = {hk: callbacks.get(a, lambda: None) for hk, a in actions.items()}
    return PortalShortcutListener(hotkeys, actions, bus_factory=lambda: bus)


def _wait(condition, timeout=2.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


@pytest.mark.parametrize(
    "hotkey, trigger",
    [
        ("<alt>+<esc>", "ALT+Escape"),
        ("<alt>+q", "ALT+q"),
        ("<ctrl>+<alt>+<f5>", "CTRL+ALT+F5"),
        ("<cmd>+<space>", "LOGO+space"),
    ],
)
def test_portal_trigger(hotkey, trigger):
    assert portal_trigger(hotkey) == trigger


@pytest.mark.parametrize(
    "description, hotkey, same",
    [
        ("Alt+T", "<alt>+t", True),  # KDE
        ("Alt+Y", "<alt>+t", False),
        ("Press <Alt>q", "<alt>+q", True),  # GNOME
        ("Premi <Alt>q", "<alt>+w", False),  # GNOME, translated
        ("Alt+Esc", "<alt>+<esc>", True),
        ("Meta+Ctrl+F5", "<ctrl>+<cmd>+<f5>", True),
        ("Press <Alt>q or <Alt>w", "<alt>+s", True),  # unreadable: assume it is
    ],
)
def test_same_trigger(description, hotkey, same):
    assert gs.same_trigger(description, hotkey) is same


def test_a_key_kept_by_the_desktop_is_reported():
    """The desktop offers the app's key only once: a later change stays in the settings."""
    bus = FakePortalBus(keys={"play": "Alt+Y"})
    listener = _listener(bus)
    listener.start()
    try:
        assert _wait(lambda: listener.errors)
        assert listener.errors == {"<alt>+q": "desktop_key"}
    finally:
        listener.stop()


def test_retarget_keeps_the_session_and_takes_the_new_keys():
    bus = FakePortalBus(keys={"play": "ALT+q"})
    listener = _listener(bus)
    listener.start()
    try:
        assert _wait(lambda: listener.triggers)
        sessions = [c for c in bus.calls if c[1] == "CreateSession"]
        read = threading.Event()
        # The settings now say Alt+T; the desktop still holds Alt+Q
        listener.retarget(
            {"<alt>+t": read.set, "<alt>+w": lambda: None, "<alt>+s": lambda: None},
            {"<alt>+t": "play", "<alt>+w": "pause", "<alt>+s": "stop"},
        )
        assert listener.errors == {"<alt>+t": "desktop_key"}
        bus.press("play")
        assert read.wait(2)
        assert [c for c in bus.calls if c[1] == "CreateSession"] == sessions
        assert ("org.freedesktop.portal.Session", "Close", ()) not in bus.calls
    finally:
        listener.stop()


@pytest.mark.parametrize(
    "description, labels",
    [
        ("Alt+T", ["Alt", "T"]),
        ("Press <Alt>q", ["Alt", "Q"]),
        ("Ctrl+Alt+R", ["Ctrl", "Alt", "R"]),
        ("", []),
    ],
)
def test_trigger_labels(description, labels):
    assert gs.trigger_labels(description) == labels


def test_desktop_keys_and_configure_on_portal_version_2():
    bus = FakePortalBus(keys={"play": "Alt+T"}, version=2)
    listener = _listener(bus)
    listener.start()
    try:
        assert _wait(lambda: listener.triggers)
        assert listener.desktop_keys()["play"] == ["Alt", "T"]
        assert listener.configurable
        listener.configure()
        call = [c for c in bus.calls if c[1] == "ConfigureShortcuts"]
        assert call and call[0][2][0] == "/session/1"
    finally:
        listener.stop()


def test_configure_needs_portal_version_2():
    bus = FakePortalBus(version=1)
    listener = _listener(bus)
    listener.start()
    try:
        assert not listener.configurable
        with pytest.raises(PortalUnavailable):
            listener.configure()
    finally:
        listener.stop()


def test_without_portal_start_raises_so_the_x11_listener_takes_over():
    bus = FakePortalBus(has_portal=False)
    with pytest.raises(PortalUnavailable):
        _listener(bus).start()
    assert bus.closed


def test_shortcuts_are_bound_with_preferred_triggers_and_run_their_callbacks():
    bus = FakePortalBus()
    played = threading.Event()
    listener = _listener(bus, play=played.set)
    listener.start()
    try:
        assert _wait(lambda: listener.triggers)
        assert listener.triggers == {"play": "ALT+q", "pause": "ALT+w", "stop": "ALT+s"}
        assert listener.errors == {}
        register = [c for c in bus.calls if c[1] == "Register"]
        assert register and register[0][2][0] == "select-to-speech-gui"
        bus.press("play")
        assert played.wait(2)
    finally:
        listener.stop()
    assert ("org.freedesktop.portal.Session", "Close", ()) in bus.calls


def test_activations_of_another_session_are_ignored():
    bus = FakePortalBus()
    played = threading.Event()
    listener = _listener(bus, play=played.set)
    listener.start()
    try:
        assert _wait(lambda: listener.triggers)
        bus.press("play", session="/session/other")
        assert not played.wait(0.3)
    finally:
        listener.stop()


def test_shortcuts_the_user_refuses_are_reported():
    bus = FakePortalBus(bound={"play"})
    listener = _listener(bus)
    listener.start()
    try:
        assert _wait(lambda: listener.errors)
        assert listener.errors == {"<alt>+w": "rejected", "<alt>+s": "rejected"}
    finally:
        listener.stop()


def test_a_shortcut_left_without_a_key_is_reported():
    """KDE keeps a shortcut whose key the user removed, with an empty trigger."""
    bus = FakePortalBus(keys={"play": ""})
    listener = _listener(bus)
    listener.start()
    try:
        assert _wait(lambda: listener.errors)
        assert listener.errors == {"<alt>+q": "rejected"}
    finally:
        listener.stop()


def test_a_cancelled_dialog_rejects_every_shortcut():
    bus = FakePortalBus(bind_code=1)
    listener = _listener(bus)
    listener.start()
    try:
        assert _wait(lambda: listener.errors)
        assert set(listener.errors.values()) == {"rejected"}
        assert len(listener.errors) == 3
    finally:
        listener.stop()


def test_jeepney_bus_enters_the_router_context(monkeypatch):
    """open_dbus_router is a context manager: the bus must use what it yields."""
    import contextlib

    pytest.importorskip("jeepney")  # a Linux-only dependency
    from jeepney import MessageType
    from types import SimpleNamespace

    events = []

    class Router:
        unique_name = ":1.7"

        def send_and_get_reply(self, message, timeout=None):
            events.append(message.header.fields)
            return SimpleNamespace(
                header=SimpleNamespace(message_type=MessageType.method_return, fields={}),
                body=("ok",),
            )

    @contextlib.contextmanager
    def fake_open_dbus_router(bus):
        events.append("enter")
        yield Router()
        events.append("exit")

    import jeepney.io.threading as jt

    monkeypatch.setattr(jt, "open_dbus_router", fake_open_dbus_router)
    bus = gs._JeepneyPortalBus()
    assert bus.unique_name == ":1.7"
    assert bus.call(gs.PORTAL_PATH, gs.SHORTCUTS_INTERFACE, "Get") == ("ok",)
    bus.close()
    assert events[0] == "enter" and events[-1] == "exit"


def test_a_refused_session_is_an_error_not_a_missing_portal():
    """GNOME refuses sessions to apps whose id could not be registered."""

    class NoAppIdBus(FakePortalBus):
        def call(self, path, interface, member, signature="", args=(), timeout=None):
            if member == "CreateSession":
                raise OSError("org.freedesktop.portal.Error.NotAllowed: An app id is required")
            return super().call(path, interface, member, signature, args, timeout)

    with pytest.raises(PortalUnavailable) as err:
        _listener(NoAppIdBus()).start()
    assert err.value.reason == "error"


def test_a_missing_portal_says_so():
    with pytest.raises(PortalUnavailable) as err:
        _listener(FakePortalBus(has_portal=False)).start()
    assert err.value.reason == "needs_portal"
