"""The Wayland wire protocol, in plain Python.

Only what the screen capture needs: a connection to the compositor, the encoding
of requests and events, and the handful of interfaces listed in ``INTERFACES``.
They are declared here by hand, as in the protocol's XML files, so that no C
library or generated binding has to be shipped.

A message is a header of two 32-bit words (object id; size and opcode) followed
by its arguments, each padded to 32 bits. File descriptors travel beside the
bytes, as ancillary data of the socket.
"""

import logging
import os
import select
import socket
import struct
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol, Sequence

logger = logging.getLogger(__name__)

DISPLAY_ID = 1


class WaylandError(Exception):
    """The compositor cannot be reached, closed the connection or reported an error."""


@dataclass(frozen=True)
class Message:
    """A request or an event: its name, the types of its arguments and, for a
    request that creates an object, that object's interface.

    Argument types: ``i`` int, ``u`` unsigned, ``f`` fixed-point, ``s`` string,
    ``o`` object (None for a null one), ``n`` new object, ``a`` array of bytes,
    ``h`` file descriptor.
    """

    name: str
    signature: str = ""
    creates: Optional[str] = None


@dataclass(frozen=True)
class Interface:
    name: str
    requests: tuple[Message, ...] = ()
    events: tuple[Message, ...] = ()


def _interface(name: str, requests: Sequence[tuple] = (), events: Sequence[tuple] = ()) -> Interface:
    return Interface(name, tuple(Message(*r) for r in requests), tuple(Message(*e) for e in events))


# Requests and events in the order of the protocol files: the position is the opcode.
INTERFACES: dict[str, Interface] = {
    i.name: i
    for i in (
        _interface(
            "wl_display",
            [("sync", "n", "wl_callback"), ("get_registry", "n", "wl_registry")],
            [("error", "ous"), ("delete_id", "u")],
        ),
        # bind creates an object of the interface named in its arguments
        _interface("wl_registry", [("bind", "usun")], [("global", "usu"), ("global_remove", "u")]),
        _interface("wl_callback", [], [("done", "u")]),
        _interface(
            "wl_compositor",
            [("create_surface", "n", "wl_surface"), ("create_region", "n", "wl_region")],
        ),
        _interface("wl_region", [("destroy",), ("add", "iiii"), ("subtract", "iiii")]),
        _interface("wl_shm", [("create_pool", "nhi", "wl_shm_pool")], [("format", "u")]),
        _interface(
            "wl_shm_pool",
            [("create_buffer", "niiiiu", "wl_buffer"), ("destroy",), ("resize", "i")],
        ),
        _interface("wl_buffer", [("destroy",)], [("release",)]),
        _interface(
            "wl_surface",
            [
                ("destroy",),
                ("attach", "oii"),
                ("damage", "iiii"),
                ("frame", "n", "wl_callback"),
                ("set_opaque_region", "o"),
                ("set_input_region", "o"),
                ("commit",),
                ("set_buffer_transform", "i"),
                ("set_buffer_scale", "i"),
                ("damage_buffer", "iiii"),
                ("offset", "ii"),
            ],
            [
                ("enter", "o"),
                ("leave", "o"),
                ("preferred_buffer_scale", "i"),
                ("preferred_buffer_transform", "u"),
            ],
        ),
        _interface(
            "wl_subcompositor",
            [("destroy",), ("get_subsurface", "noo", "wl_subsurface")],
        ),
        _interface(
            "wl_subsurface",
            [
                ("destroy",),
                ("set_position", "ii"),
                ("place_above", "o"),
                ("place_below", "o"),
                ("set_sync",),
                ("set_desync",),
            ],
        ),
        _interface(
            "wl_seat",
            [
                ("get_pointer", "n", "wl_pointer"),
                ("get_keyboard", "n", "wl_keyboard"),
                ("get_touch", "n", "wl_touch"),
                ("release",),
            ],
            [("capabilities", "u"), ("name", "s")],
        ),
        _interface(
            "wl_pointer",
            [("set_cursor", "uoii"), ("release",)],
            [
                ("enter", "uoff"),
                ("leave", "uo"),
                ("motion", "uff"),
                ("button", "uuuu"),
                ("axis", "uuf"),
                ("frame",),
                ("axis_source", "u"),
                ("axis_stop", "uu"),
                ("axis_discrete", "ui"),
                ("axis_value120", "ui"),
                ("axis_relative_direction", "uu"),
            ],
        ),
        _interface(
            "wl_keyboard",
            [("release",)],
            [
                ("keymap", "uhu"),
                ("enter", "uoa"),
                ("leave", "uo"),
                ("key", "uuuu"),
                ("modifiers", "uuuuu"),
                ("repeat_info", "ii"),
            ],
        ),
        _interface(
            "wl_output",
            [("release",)],
            [
                ("geometry", "iiiiissi"),
                ("mode", "uiii"),
                ("done",),
                ("scale", "i"),
                ("name", "s"),
                ("description", "s"),
            ],
        ),
        _interface("wp_viewporter", [("destroy",), ("get_viewport", "no", "wp_viewport")]),
        _interface("wp_viewport", [("destroy",), ("set_source", "ffff"), ("set_destination", "ii")]),
        _interface(
            "wp_cursor_shape_manager_v1",
            [("destroy",), ("get_pointer", "no", "wp_cursor_shape_device_v1")],
        ),
        _interface("wp_cursor_shape_device_v1", [("destroy",), ("set_shape", "uu")]),
        _interface(
            "zwlr_layer_shell_v1",
            [("get_layer_surface", "noous", "zwlr_layer_surface_v1"), ("destroy",)],
        ),
        _interface(
            "zwlr_layer_surface_v1",
            [
                ("set_size", "uu"),
                ("set_anchor", "u"),
                ("set_exclusive_zone", "i"),
                ("set_margin", "iiii"),
                ("set_keyboard_interactivity", "u"),
                ("get_popup", "o"),
                ("ack_configure", "u"),
                ("destroy",),
            ],
            [("configure", "uuu"), ("closed",)],
        ),
        _interface(
            "zwlr_screencopy_manager_v1",
            [
                ("capture_output", "nio", "zwlr_screencopy_frame_v1"),
                ("capture_output_region", "nioiiii", "zwlr_screencopy_frame_v1"),
                ("destroy",),
            ],
        ),
        _interface(
            "zwlr_screencopy_frame_v1",
            [("copy", "o"), ("destroy",), ("copy_with_damage", "o")],
            [
                ("buffer", "uuuu"),
                ("flags", "u"),
                ("ready", "uuu"),
                ("failed",),
                ("damage", "uuuu"),
                ("linux_dmabuf", "uuu"),
                ("buffer_done",),
            ],
        ),
    )
}


def to_fixed(value: float) -> int:
    """A number as the protocol's 24.8 fixed-point."""
    return int(round(value * 256))


def from_fixed(value: int) -> float:
    return value / 256.0


def _pad(length: int) -> int:
    return (4 - length % 4) % 4


def encode_arguments(signature: str, args: Sequence[Any]) -> tuple[bytes, list[int]]:
    """Arguments as bytes, and the file descriptors that travel beside them."""
    if len(signature) != len(args):
        raise ValueError(f"{len(args)} arguments for signature '{signature}'")
    out = bytearray()
    fds: list[int] = []
    for kind, value in zip(signature, args):
        if kind == "i":
            out += struct.pack("<i", value)
        elif kind in "un":
            out += struct.pack("<I", value)
        elif kind == "o":
            out += struct.pack("<I", 0 if value is None else getattr(value, "id", value))
        elif kind == "f":
            out += struct.pack("<i", to_fixed(value))
        elif kind == "s":
            data = value.encode("utf-8") + b"\0"
            out += struct.pack("<I", len(data)) + data + b"\0" * _pad(len(data))
        elif kind == "a":
            out += struct.pack("<I", len(value)) + bytes(value) + b"\0" * _pad(len(value))
        elif kind == "h":
            fds.append(value)
        else:
            raise ValueError(f"unknown argument type '{kind}'")
    return bytes(out), fds


def decode_arguments(signature: str, data: bytes, fds: "deque[int]") -> list[Any]:
    """The arguments of an event. Objects come out as ids (0 for a null one)."""
    values: list[Any] = []
    offset = 0
    for kind in signature:
        if kind == "h":
            values.append(fds.popleft() if fds else -1)
            continue
        (word,) = struct.unpack_from("<I", data, offset)
        offset += 4
        if kind == "i":
            values.append(struct.unpack("<i", struct.pack("<I", word))[0])
        elif kind in "uon":
            values.append(word)
        elif kind == "f":
            values.append(from_fixed(struct.unpack("<i", struct.pack("<I", word))[0]))
        elif kind == "s":
            raw = data[offset : offset + word]
            values.append(raw.rstrip(b"\0").decode("utf-8", "replace") if word else None)
            offset += word + _pad(word)
        elif kind == "a":
            values.append(data[offset : offset + word])
            offset += word + _pad(word)
        else:
            raise ValueError(f"unknown argument type '{kind}'")
    return values


def encode_message(object_id: int, opcode: int, payload: bytes) -> bytes:
    size = 8 + len(payload)
    return struct.pack("<II", object_id, (size << 16) | opcode) + payload


class Transport(Protocol):
    """The socket to the compositor (replaced by a fake in tests)."""

    def send(self, data: bytes, fds: Sequence[int]) -> None: ...

    def receive(self, timeout: Optional[float]) -> Optional[tuple[bytes, list[int]]]:
        """Bytes and descriptors that arrived; None if nothing did within ``timeout``."""
        ...

    def close(self) -> None: ...


def socket_path() -> Optional[str]:
    """Where the compositor listens, None outside a Wayland session."""
    display = os.environ.get("WAYLAND_DISPLAY")
    if not display:
        return None
    if os.path.isabs(display):
        return display
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(runtime, display) if runtime else None


class SocketTransport:
    def __init__(self, path: Optional[str] = None):
        path = path or socket_path()
        if not path:
            raise WaylandError("not a Wayland session")
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._sock.connect(path)
        except OSError as e:
            self._sock.close()
            raise WaylandError(f"cannot connect to the compositor at {path}: {e}") from e

    def send(self, data: bytes, fds: Sequence[int]) -> None:
        try:
            if fds:
                sent = socket.send_fds(self._sock, [data], list(fds))
                data = data[sent:]
            if data:
                self._sock.sendall(data)
        except OSError as e:
            raise WaylandError(f"connection to the compositor lost: {e}") from e

    def receive(self, timeout: Optional[float]) -> Optional[tuple[bytes, list[int]]]:
        if not select.select([self._sock], [], [], timeout)[0]:
            return None
        try:
            data, fds, _, _ = socket.recv_fds(self._sock, 65536, 16)
        except OSError as e:
            raise WaylandError(f"connection to the compositor lost: {e}") from e
        if not data:
            raise WaylandError("the compositor closed the connection")
        return data, list(fds)

    def close(self) -> None:
        self._sock.close()


@dataclass
class Proxy:
    """An object of the compositor, on our side of the connection."""

    connection: "Connection"
    id: int
    interface: Interface
    # Called with the event's name and its arguments
    listener: Optional[Callable[..., None]] = None
    _opcodes: dict[str, int] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        self._opcodes = {m.name: i for i, m in enumerate(self.interface.requests)}

    def request(self, name: str, *args: Any, interface: Optional[str] = None) -> Optional["Proxy"]:
        """Send a request. One that creates an object returns it: the ``n`` argument
        is filled in here and must not be passed. ``interface`` names the object
        created by ``wl_registry.bind``."""
        opcode = self._opcodes[name]
        message = self.interface.requests[opcode]
        created: Optional[Proxy] = None
        values: list[Any] = []
        pending = iter(args)
        for kind in message.signature:
            if kind == "n":
                created = self.connection.create(interface or message.creates or "")
                values.append(created.id)
            else:
                values.append(next(pending))
        if next(pending, _NOTHING) is not _NOTHING:
            raise ValueError(f"too many arguments for {self.interface.name}.{name}")
        payload, fds = encode_arguments(message.signature, values)
        self.connection.send(encode_message(self.id, opcode, payload), fds)
        return created


_NOTHING = object()


class Connection:
    """The connection to the compositor: creates objects and hands out events."""

    def __init__(self, transport: Optional[Transport] = None):
        self._transport = transport if transport is not None else SocketTransport()
        self._objects: dict[int, Proxy] = {}
        self._free_ids: list[int] = []
        self._next_id = DISPLAY_ID
        self._buffer = bytearray()
        self._fds: deque[int] = deque()
        self.display = self.create("wl_display")
        self.display.listener = self._on_display_event

    def create(self, interface: str) -> Proxy:
        if interface not in INTERFACES:
            raise WaylandError(f"interface '{interface}' is not declared")
        if self._free_ids:
            object_id = self._free_ids.pop()
        else:
            object_id = self._next_id
            self._next_id += 1
        proxy = Proxy(self, object_id, INTERFACES[interface])
        self._objects[object_id] = proxy
        return proxy

    def send(self, data: bytes, fds: Sequence[int] = ()) -> None:
        self._transport.send(data, fds)

    def _on_display_event(self, event: str, *args: Any) -> None:
        if event == "error":
            object_id, code, message = args
            target = self._objects.get(object_id)
            name = target.interface.name if target else "object"
            raise WaylandError(f"{name}#{object_id}: error {code}: {message}")
        if event == "delete_id":
            # The compositor has let go of an object we destroyed: its id is free
            if self._objects.pop(args[0], None) is not None:
                self._free_ids.append(args[0])

    def dispatch(self, timeout: Optional[float] = None) -> bool:
        """Wait up to ``timeout`` for events and deliver them to the listeners.
        False if none arrived."""
        received = self._transport.receive(timeout)
        if received is None:
            return False
        data, fds = received
        self._buffer += data
        self._fds.extend(fds)
        while len(self._buffer) >= 8:
            object_id, word = struct.unpack_from("<II", self._buffer, 0)
            size, opcode = word >> 16, word & 0xFFFF
            if size < 8:
                raise WaylandError(f"malformed message of {size} bytes")
            if len(self._buffer) < size:
                break
            payload = bytes(self._buffer[8:size])
            del self._buffer[:size]
            self._deliver(object_id, opcode, payload)
        return True

    def _deliver(self, object_id: int, opcode: int, payload: bytes) -> None:
        proxy = self._objects.get(object_id)
        if proxy is None or opcode >= len(proxy.interface.events):
            # An event for an object already destroyed, or newer than what is declared
            return
        event = proxy.interface.events[opcode]
        args = decode_arguments(event.signature, payload, self._fds)
        if proxy.listener is None:
            for kind, value in zip(event.signature, args):
                if kind == "h" and value >= 0:
                    os.close(value)
            return
        proxy.listener(event.name, *args)

    def roundtrip(self, timeout: float = 5.0) -> None:
        """Wait until the compositor has handled every request sent so far."""
        done = []
        callback = self.display.request("sync")
        assert callback is not None
        callback.listener = lambda event, *args: done.append(True)
        deadline = time.monotonic() + timeout
        while not done:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WaylandError("the compositor did not answer")
            self.dispatch(remaining)

    def close(self) -> None:
        while self._fds:
            fd = self._fds.popleft()
            if fd >= 0:
                os.close(fd)
        self._transport.close()


class Globals:
    """What the compositor offers: interface name -> (registry name, version)."""

    def __init__(self, connection: Connection):
        self._connection = connection
        self._registry = connection.display.request("get_registry")
        assert self._registry is not None
        self._registry.listener = self._on_event
        self.offered: dict[str, list[tuple[int, int]]] = {}
        connection.roundtrip()

    def _on_event(self, event: str, *args: Any) -> None:
        if event == "global":
            name, interface, version = args
            self.offered.setdefault(interface, []).append((name, version))

    def has(self, interface: str) -> bool:
        return interface in self.offered

    def bind(self, interface: str, max_version: int = 1, index: int = 0) -> tuple[Proxy, int]:
        """The ``index``-th global of ``interface`` and the version bound."""
        if not self.has(interface) or index >= len(self.offered[interface]):
            raise WaylandError(f"the compositor does not offer {interface}")
        name, offered = self.offered[interface][index]
        version = min(offered, max_version)
        assert self._registry is not None
        proxy = self._registry.request("bind", name, interface, version, interface=interface)
        assert proxy is not None
        return proxy, version

    def count(self, interface: str) -> int:
        return len(self.offered.get(interface, []))
