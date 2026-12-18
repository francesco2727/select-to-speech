from types import SimpleNamespace

import pytest

from select_to_speech.desktop_notify import DesktopNotifier, download_texts


class FakeBus:
    def __init__(self, reply_id=7, error=False):
        self.sent = []
        self.closed = False
        self._reply_id = reply_id
        self._error = error

    def send_and_get_reply(self, message, timeout):
        from jeepney import MessageType

        self.sent.append(message)
        kind = MessageType.error if self._error else MessageType.method_return
        return SimpleNamespace(header=SimpleNamespace(message_type=kind), body=(self._reply_id,))

    def close(self):
        self.closed = True


def test_notify_sends_a_notification_and_replaces_it_next_time():
    pytest.importorskip("jeepney")  # a Linux-only dependency
    buses = [FakeBus(reply_id=7), FakeBus(reply_id=7)]
    notifier = DesktopNotifier(bus_factory=lambda: buses.pop(0) if buses else None)
    first, second = buses
    notifier.notify("Title", "Body")
    notifier.notify("Failed", "Body")

    msg = first.sent[0]
    assert msg.header.fields[3] == "Notify"  # member
    app, replaces, icon, summary, body, actions, hints, timeout = msg.body
    assert (app, replaces, summary, body) == ("Select to Speech", 0, "Title", "Body")
    assert icon == "com.selecttospeech.gui"
    assert second.sent[0].body[1] == 7  # replaces the first one
    assert first.closed and second.closed


def test_notify_without_a_session_bus_does_nothing():
    def no_bus():
        raise OSError("no bus")

    DesktopNotifier(bus_factory=no_bus).notify("Title", "Body")


def test_a_refused_notification_is_not_remembered():
    pytest.importorskip("jeepney")  # a Linux-only dependency
    bus = FakeBus(error=True)
    notifier = DesktopNotifier(bus_factory=lambda: bus)
    notifier.notify("Title", "Body")
    notifier.notify("Title", "Body")
    assert bus.sent[1].body[1] == 0


def test_download_texts_follow_the_language_and_fall_back_to_english():
    assert download_texts("it", "Kokoro", failed=False)[0] == "Scarico la voce"
    title, body = download_texts("de", "Kokoro", failed=True)
    assert title == "The voice could not be downloaded"
    assert body.startswith("Kokoro.")
