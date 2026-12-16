"""Desktop notifications on Linux (``org.freedesktop.Notifications``, through jeepney).

Used to say what the app is doing when it cannot say it aloud: a reading that
first has to download its voice waits half a minute in silence otherwise.
"""

import logging
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

NOTIFICATIONS_SERVICE = "org.freedesktop.Notifications"
NOTIFICATIONS_PATH = "/org/freedesktop/Notifications"
APP_NAME = "Select to Speech"
APP_ICON = "com.selecttospeech.gui"

# What a reading says while it downloads its voice, in the languages of the GUI
_TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "downloading": "Downloading the voice",
        "downloading_body": "{name}. Reading starts as soon as it is ready.",
        "failed": "The voice could not be downloaded",
        "failed_body": "{name}. Check the connection, or download it from the settings.",
    },
    "it": {
        "downloading": "Scarico la voce",
        "downloading_body": "{name}. La lettura parte appena è pronta.",
        "failed": "Non è stato possibile scaricare la voce",
        "failed_body": "{name}. Controlla la connessione, o scaricala dalle impostazioni.",
    },
    "es": {
        "downloading": "Descargando la voz",
        "downloading_body": "{name}. La lectura empieza en cuanto esté lista.",
        "failed": "No se pudo descargar la voz",
        "failed_body": "{name}. Comprueba la conexión, o descárgala desde los ajustes.",
    },
    "fr": {
        "downloading": "Téléchargement de la voix",
        "downloading_body": "{name}. La lecture commence dès qu'elle est prête.",
        "failed": "La voix n'a pas pu être téléchargée",
        "failed_body": "{name}. Vérifiez la connexion, ou téléchargez-la depuis les réglages.",
    },
}


def download_texts(language: str, name: str, failed: bool) -> tuple[str, str]:
    """Title and body of the download notice, in ``language`` (English if unknown)."""
    texts = _TEXTS.get(language, _TEXTS["en"])
    key = "failed" if failed else "downloading"
    return texts[key], texts[f"{key}_body"].format(name=name)


def _jeepney_bus() -> Any:
    from jeepney.io.blocking import open_dbus_connection

    return open_dbus_connection(bus="SESSION")


class DesktopNotifier:
    """Shows notifications; does nothing where there is no notification service.

    ``bus_factory`` opens the session bus (a fake in tests). A later notification
    replaces the previous one, so that "failed" takes the place of "downloading".
    """

    def __init__(self, bus_factory: Optional[Callable[[], Any]] = None):
        self._bus_factory = bus_factory or _jeepney_bus
        self._last_id = 0

    def notify(self, summary: str, body: str, timeout_ms: int = -1) -> None:
        try:
            from jeepney import DBusAddress, MessageType, new_method_call

            address = DBusAddress(
                NOTIFICATIONS_PATH,
                bus_name=NOTIFICATIONS_SERVICE,
                interface=NOTIFICATIONS_SERVICE,
            )
            message = new_method_call(
                address,
                "Notify",
                "susssasa{sv}i",
                (APP_NAME, self._last_id, APP_ICON, summary, body, [], {}, timeout_ms),
            )
            bus = self._bus_factory()
            try:
                reply = bus.send_and_get_reply(message, timeout=2)
            finally:
                bus.close()
            if reply.header.message_type == MessageType.error:
                logger.debug("Notification refused: %s", reply.body)
                return
            if reply.body:
                self._last_id = int(reply.body[0])
        except Exception as exc:
            # No session bus or no notification daemon: the reading goes on anyway
            logger.debug("Could not show a notification: %s", exc)
