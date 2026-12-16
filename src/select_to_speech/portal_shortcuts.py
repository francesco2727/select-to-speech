"""Global shortcuts on GNOME and KDE Plasma (Wayland) through the XDG GlobalShortcuts portal.

Under Wayland the X11 keyboard listener (pynput, through XWayland) hears keys only
while an X11 application has the focus (on KDE, also the keys KWin lets X11
applications eavesdrop), and it only listens: the application in front receives
the combination too, so Alt+T both reads and opens Firefox's Tools menu.

GNOME 48+ and Plasma 5.27+ give applications global shortcuts through
``org.freedesktop.portal.GlobalShortcuts``: the app asks for them, the desktop
shows the user a dialog to allow them (and remembers the answer), holds the keys
so that no application receives them, and reports every press with
``Activated``. Without that portal the X11 listener is all there is.
"""

import logging
import re
import secrets
import threading
from typing import Any, Callable, Iterable, Optional

logger = logging.getLogger(__name__)

PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
SHORTCUTS_INTERFACE = "org.freedesktop.portal.GlobalShortcuts"
REQUEST_INTERFACE = "org.freedesktop.portal.Request"
SESSION_INTERFACE = "org.freedesktop.portal.Session"
REGISTRY_INTERFACE = "org.freedesktop.host.portal.Registry"

# Matches the installed .desktop file: the desktop lists the shortcuts under this app
APP_ID = "select-to-speech-gui"

# Reasons a shortcut does not work, as reported to the GUI
REASON_NEEDS_PORTAL = "needs_portal"
REASON_REJECTED = "rejected"
REASON_ERROR = "error"
# The desktop keeps another key for the shortcut than the one in the settings: it
# offers the app's key only the first time, then the user changes it in the desktop
REASON_DESKTOP_KEY = "desktop_key"

# How long to wait for the portal; binding waits for the user's answer
REQUEST_TIMEOUT = 10.0
BIND_TIMEOUT = 600.0

_DESCRIPTIONS = {
    "play": "Read the selected text",
    "pause": "Pause or resume reading",
    "stop": "Stop reading",
    "ocr": "Read a region of the screen",
    "pointer": "Read under the pointer",
}

# pynput key names -> XKB keysym names (the trigger syntax of the portal)
_KEYSYMS = {
    "esc": "Escape",
    "escape": "Escape",
    "enter": "Return",
    "return": "Return",
    "tab": "Tab",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "page_up": "Page_Up",
    "page_down": "Page_Down",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "pause": "Pause",
    "print_screen": "Print",
    **{f"f{n}": f"F{n}" for n in range(1, 25)},
}

_MODIFIERS = {
    "alt": "ALT",
    "ctrl": "CTRL",
    "control": "CTRL",
    "shift": "SHIFT",
    "cmd": "LOGO",
    "super": "LOGO",
}


def portal_trigger(hotkey: str) -> str:
    """``<alt>+<esc>`` (pynput) -> ``ALT+Escape`` (XDG shortcuts syntax)."""
    parts = []
    for token in [t for t in hotkey.split("+") if t] or ["+"]:
        name = token.strip("<>").lower() if token.startswith("<") else token
        if name in _MODIFIERS:
            parts.append(_MODIFIERS[name])
        else:
            parts.append(_KEYSYMS.get(name, name))
    return "+".join(parts)


# Spoken when a key is changed in the settings while the desktop holds the shortcuts
_DESKTOP_KEY_MESSAGES: dict[str, dict[str, str]] = {
    "kde": {
        "en": "The shortcuts are managed by the system. To change them, open System Settings, Keyboard, Shortcuts, Select to Speech.",
        "it": "Le scorciatoie sono gestite dal sistema. Per cambiarle, apri Impostazioni di sistema, Tastiera, Scorciatoie, Select to Speech.",
        "es": "Los atajos los gestiona el sistema. Para cambiarlos, abre Preferencias del sistema, Teclado, Atajos de teclado, Select to Speech.",
        "fr": "Les raccourcis sont gérés par le système. Pour les changer, ouvrez Configuration du système, Clavier, Raccourcis, Select to Speech.",
        "pt": "Os atalhos são geridos pelo sistema. Para os alterar, abra as Configurações do sistema, Teclado, Atalhos, Select to Speech.",
    },
    "gnome": {
        "en": "The shortcuts are managed by the system. To change them, open GNOME Settings, Apps, Select to Speech.",
        "it": "Le scorciatoie sono gestite dal sistema. Per cambiarle, apri Impostazioni di GNOME, App, Select to Speech.",
        "es": "Los atajos los gestiona el sistema. Para cambiarlos, abre Configuración de GNOME, Aplicaciones, Select to Speech.",
        "fr": "Les raccourcis sont gérés par le système. Pour les changer, ouvrez Paramètres de GNOME, Applications, Select to Speech.",
        "pt": "Os atalhos são geridos pelo sistema. Para os alterar, abra as Definições do GNOME, Aplicações, Select to Speech.",
    },
}


def desktop_key_message(language: str, gnome: bool) -> str:
    """What to say when a key changed in the settings stays the desktop's one."""
    texts = _DESKTOP_KEY_MESSAGES["gnome" if gnome else "kde"]
    return texts.get(language, texts["en"])


# Names the desktops use in trigger descriptions -> one spelling
_TRIGGER_ALIASES = {
    "control": "ctrl",
    "primary": "ctrl",
    "super": "logo",
    "meta": "logo",
    "cmd": "logo",
    "esc": "escape",
    "return": "enter",
    "pgup": "page_up",
    "pgdown": "page_down",
}


def _trigger_keys(text: str) -> Optional[frozenset]:
    """Keys of a trigger as a set (``"Alt+U"`` -> {alt, u}); None if unreadable."""
    if "<" in text:
        # GNOME: "Press <Alt>q" (the verb is translated)
        text = re.sub(r"<([^>]+)>", r"\1+", text[text.index("<") :])
    tokens = [t.strip().lower() for t in text.split("+") if t.strip()]
    if not tokens or any(" " in t for t in tokens):
        return None
    return frozenset(_TRIGGER_ALIASES.get(t, t) for t in tokens)


def trigger_labels(description: str) -> list[str]:
    """Keys of a trigger description to show (``"Press <Alt>q"`` -> ["Alt", "Q"])."""
    if not description:
        return []
    if "<" in description:
        text = re.sub(r"<([^>]+)>", r"\1+", description[description.index("<") :])
    else:
        text = description
    labels = [t.strip() for t in text.split("+") if t.strip()]
    if any(" " in label for label in labels):
        return [description]  # several triggers, or a format we do not know
    return [label.upper() if len(label) == 1 else label for label in labels]


def same_trigger(description: str, hotkey: str) -> bool:
    """Whether the desktop's trigger description is the pynput hotkey; True when unsure."""
    held = _trigger_keys(description)
    return held is None or held == _trigger_keys(portal_trigger(hotkey))


def _request_path(unique_name: str, token: str) -> str:
    sender = unique_name.lstrip(":").replace(".", "_")
    return f"{PORTAL_PATH}/request/{sender}/{token}"


class PortalUnavailable(Exception):
    """The portal cannot give shortcuts: ``reason`` is ``needs_portal`` when the
    session has no GlobalShortcuts portal (GNOME before 48), ``error`` when it has
    one but refused the session (e.g. the app id could not be registered)."""

    def __init__(self, message: str, reason: str = REASON_NEEDS_PORTAL):
        super().__init__(message)
        self.reason = reason


class _JeepneyPortalBus:
    """The session bus, through jeepney's threaded router (replaced by a fake in tests)."""

    def __init__(self):
        from jeepney.io.threading import open_dbus_router

        # A context manager: entered here, left in close()
        self._router_cm = open_dbus_router(bus="SESSION")
        self._router = self._router_cm.__enter__()

    @property
    def unique_name(self) -> str:
        return self._router.unique_name

    def call(
        self,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        args: tuple = (),
        timeout: float = REQUEST_TIMEOUT,
    ) -> tuple:
        from jeepney import DBusAddress, MessageType, new_method_call

        address = DBusAddress(path, bus_name=PORTAL_SERVICE, interface=interface)
        reply = self._router.send_and_get_reply(
            new_method_call(address, member, signature or None, args), timeout=timeout
        )
        if reply.header.message_type == MessageType.error:
            raise OSError(f"{member} failed: {reply.header.fields} {reply.body}")
        return reply.body

    def subscribe(self, path: Optional[str], interface: str, member: str) -> Any:
        """A queue of the bodies of the signals that match (``path`` None: any path)."""
        import queue

        from jeepney import MatchRule
        from jeepney.bus_messages import message_bus

        rule = MatchRule(type="signal", interface=interface, member=member, path=path)
        raw: "queue.Queue[Any]" = queue.Queue()
        self._router.filter(rule, queue=raw, bufsize=64)
        self._router.send_and_get_reply(message_bus.AddMatch(rule), timeout=REQUEST_TIMEOUT)
        return _BodyQueue(raw)

    def close(self) -> None:
        try:
            self._router_cm.__exit__(None, None, None)
        except Exception:
            pass


class _BodyQueue:
    """Hands out the bodies of the messages a jeepney filter receives."""

    def __init__(self, raw: Any):
        self._raw = raw

    def get(self, timeout: Optional[float] = None) -> tuple:
        return self._raw.get(timeout=timeout).body


class PortalShortcutListener:
    """Holds the shortcuts through the GlobalShortcuts portal.

    Same interface as the Windows listener: ``start()``, ``stop()``, ``errors``
    (hotkey -> reason) and ``set_active()``.

    ``hotkeys`` maps pynput-style hotkeys to callbacks, ``actions`` the same hotkeys
    to the action names used as shortcut ids. ``bus_factory`` opens the session bus.
    """

    def __init__(
        self,
        hotkeys: dict[str, Callable[[], None]],
        actions: dict[str, str],
        bus_factory: Optional[Callable[[], Any]] = None,
    ):
        self._hotkeys = dict(hotkeys)
        self._actions = dict(actions)
        self._by_action = {action: hk for hk, action in self._actions.items()}
        self._bus_factory = bus_factory or _JeepneyPortalBus
        self._bus: Any = None
        self._session: Optional[str] = None
        self._stopping = threading.Event()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._bound = False
        # Version of the portal interface: 2 adds ConfigureShortcuts
        self.version = 0
        self.errors: dict[str, str] = {}
        # What GNOME shows for each shortcut once bound (e.g. "Alt+Q")
        self.triggers: dict[str, str] = {}

    # --- lifecycle -------------------------------------------------------

    def start(self) -> None:
        """Open a session; the shortcuts are bound in the background.

        Raises ``PortalUnavailable`` when the session has no GlobalShortcuts portal,
        so that the caller can fall back to the X11 listener.
        """
        try:
            self._bus = self._bus_factory()
        except Exception as exc:
            raise PortalUnavailable(f"no session bus: {exc}") from exc
        self._register_app()
        try:
            reply = self._bus.call(
                PORTAL_PATH,
                "org.freedesktop.DBus.Properties",
                "Get",
                "ss",
                (SHORTCUTS_INTERFACE, "version"),
            )
            try:
                self.version = int(_variant(reply[0]))
            except Exception:
                self.version = 1
        except Exception as exc:
            self._close_bus()
            raise PortalUnavailable(str(exc)) from exc
        try:
            self._session = self._create_session()
        except Exception as exc:
            self._close_bus()
            raise PortalUnavailable(
                f"CreateSession failed: {exc}", reason=REASON_ERROR
            ) from exc
        self._spawn(self._bind_and_listen, "PortalShortcuts")

    def stop(self) -> None:
        self._stopping.set()
        if self._bus is not None and self._session:
            try:
                self._bus.call(self._session, SESSION_INTERFACE, "Close")
            except Exception as exc:
                logger.debug(f"Closing the shortcut session failed: {exc}")
        self._close_bus()

    def join(self, timeout: Optional[float] = None) -> None:
        for thread in self._threads:
            thread.join(timeout)

    def set_active(self, hotkeys: Iterable[str], active: bool) -> None:
        """Nothing to do: pause and stop stay held for the whole session.

        Unlike Windows, they cannot be held only during a reading: GNOME and KDE
        keep the shortcuts of the last bind, so binding pause and stop again for
        each reading would show the user the permission dialog every time.
        """

    # --- portal calls ----------------------------------------------------

    def _register_app(self) -> None:
        """Tell the portal who we are (xdg-desktop-portal 1.19+).

        GNOME refuses sessions to applications without an app id; GNOME and KDE
        keep the allowed shortcuts under it and show the app's name in their
        dialog. The id must name an installed .desktop file
        (``select-to-speech-gui.desktop``).
        """
        try:
            self._bus.call(PORTAL_PATH, REGISTRY_INTERFACE, "Register", "sa{sv}", (APP_ID, {}))
        except Exception as exc:
            logger.warning(f"Could not register the app id with the portal: {exc}")

    def _request(self, member: str, signature: str, args_for: Callable[[str], tuple], timeout: float) -> dict:
        """Call a portal method that answers with a Request ``Response`` signal."""
        token = "sts_" + secrets.token_hex(6)
        responses = self._bus.subscribe(
            _request_path(self._bus.unique_name, token), REQUEST_INTERFACE, "Response"
        )
        self._bus.call(PORTAL_PATH, SHORTCUTS_INTERFACE, member, signature, args_for(token))
        code, results = responses.get(timeout=timeout)
        if code != 0:
            raise PermissionError(f"{member} answered {code}")
        return results

    def _create_session(self) -> str:
        results = self._request(
            "CreateSession",
            "a{sv}",
            lambda token: (
                {
                    "handle_token": ("s", token),
                    "session_handle_token": ("s", "sts_session_" + secrets.token_hex(4)),
                },
            ),
            REQUEST_TIMEOUT,
        )
        return _variant(results["session_handle"])

    def _bind(self) -> None:
        shortcuts = [
            (
                action,
                {
                    "description": ("s", _DESCRIPTIONS.get(action, action)),
                    "preferred_trigger": ("s", portal_trigger(hotkey)),
                },
            )
            for hotkey, action in self._actions.items()
        ]
        try:
            results = self._request(
                "BindShortcuts",
                "oa(sa{sv})sa{sv}",
                lambda token: (self._session, shortcuts, "", {"handle_token": ("s", token)}),
                BIND_TIMEOUT,
            )
        except PermissionError:
            self.errors = {hk: REASON_REJECTED for hk in self._actions}
            logger.warning("The desktop did not allow the shortcuts")
            return
        bound = {}
        for shortcut_id, props in _variant(results.get("shortcuts", ("a(sa{sv})", []))):
            bound[shortcut_id] = _variant(props.get("trigger_description", ("s", "")))
        with self._lock:
            self.triggers = bound
            self._bound = True
            self._update_errors()
        logger.info(f"Shortcuts held through the portal: {bound}")

    def _update_errors(self) -> None:
        # A shortcut the user left without a key (KDE keeps it, with an empty
        # trigger, once its key is removed in the dialog) does nothing either
        errors = {}
        for hk, action in self._actions.items():
            if not self.triggers.get(action):
                errors[hk] = REASON_REJECTED
            elif not same_trigger(self.triggers[action], hk):
                errors[hk] = REASON_DESKTOP_KEY
        self.errors = errors

    def _bind_and_listen(self) -> None:
        try:
            activations = self._bus.subscribe(None, SHORTCUTS_INTERFACE, "Activated")
            self._bind()
        except Exception as exc:
            if not self._stopping.is_set():
                logger.error(f"Binding the shortcuts through the portal failed: {exc}")
                self.errors = {hk: REASON_ERROR for hk in self._actions}
            return
        while not self._stopping.is_set():
            try:
                session, shortcut_id, _timestamp, _options = activations.get(timeout=0.5)
            except Exception:
                continue
            if session != self._session:
                continue
            with self._lock:
                callback = self._hotkeys.get(self._by_action.get(shortcut_id, ""))
            if callback is not None:
                try:
                    callback()
                except Exception as exc:
                    logger.error(f"Shortcut '{shortcut_id}' failed: {exc}", exc_info=True)

    @property
    def configurable(self) -> bool:
        """Whether the desktop can open its own page of the app's shortcuts."""
        return self.version >= 2 and self._session is not None

    def configure(self) -> None:
        """Open the desktop's page where the user changes the app's shortcuts.

        ``ConfigureShortcuts`` (portal version 2): on KDE it opens System Settings
        at the app's shortcuts. Raises ``PortalUnavailable`` without it.
        """
        if not self.configurable or self._bus is None:
            raise PortalUnavailable("the desktop cannot open its shortcut settings")
        self._bus.call(
            PORTAL_PATH,
            SHORTCUTS_INTERFACE,
            "ConfigureShortcuts",
            "osa{sv}",
            (self._session, "", {}),
            REQUEST_TIMEOUT,
        )

    def desktop_keys(self) -> dict[str, list[str]]:
        """Keys the desktop holds for each action (``{"play": ["Alt", "T"]}``)."""
        with self._lock:
            return {
                action: trigger_labels(self.triggers.get(action, ""))
                for action in self._actions.values()
            }

    @property
    def action_names(self) -> frozenset:
        return frozenset(self._actions.values())

    def retarget(
        self, hotkeys: dict[str, Callable[[], None]], actions: dict[str, str]
    ) -> None:
        """Take new keys and callbacks for the same actions, keeping the session.

        The desktop keeps the keys it holds whatever the settings say, so a new
        session would change nothing; and closing one while the desktop's dialog
        is open makes KDE store every shortcut without a key.
        """
        with self._lock:
            self._hotkeys = dict(hotkeys)
            self._actions = dict(actions)
            self._by_action = {action: hk for hk, action in self._actions.items()}
            if self._bound:
                self._update_errors()

    # --- helpers ---------------------------------------------------------

    def _spawn(self, target: Callable[[], None], name: str) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        self._threads.append(thread)
        thread.start()

    def _close_bus(self) -> None:
        if self._bus is not None:
            try:
                self._bus.close()
            except Exception:
                pass
            self._bus = None


def _variant(value: Any) -> Any:
    """The value of a D-Bus variant as jeepney gives it (``(signature, value)``)."""
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
        return value[1]
    return value
