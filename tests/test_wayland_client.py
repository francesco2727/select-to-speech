"""The Wayland wire protocol written by hand, against known bytes and a fake compositor."""

import os
import struct
import sys
from collections import deque

import pytest

from select_to_speech.wayland.client import (
    INTERFACES,
    Connection,
    Globals,
    WaylandError,
    decode_arguments,
    encode_arguments,
    encode_message,
    from_fixed,
    socket_path,
    to_fixed,
)
from wayland_fakes import FakeCompositor


def drain(connection):
    while connection.dispatch(0):
        pass


def test_message_header_is_object_then_size_and_opcode():
    # wl_display.get_registry(new id 2): object 1, opcode 1, 12 bytes
    assert encode_message(1, 1, struct.pack("<I", 2)) == bytes.fromhex("01000000" "01000c00" "02000000")


def test_strings_are_length_prefixed_terminated_and_padded():
    payload, fds = encode_arguments("s", ["wl_shm"])
    assert payload == struct.pack("<I", 7) + b"wl_shm\0" + b"\0"
    assert fds == []
    assert decode_arguments("s", payload, deque()) == ["wl_shm"]
    # A length that is already a multiple of four takes no padding
    assert len(encode_arguments("s", ["abc"])[0]) == 8


def test_every_argument_type_survives_a_round_trip():
    payload, fds = encode_arguments("iufsoah", [-5, 7, 12.5, "è", None, b"\x01\x02\x03", 42])
    assert fds == [42]
    assert decode_arguments("iufsoah", payload, deque([9])) == [-5, 7, 12.5, "è", 0, b"\x01\x02\x03", 9]


def test_fixed_point_has_eight_fractional_bits():
    assert to_fixed(1.5) == 384 and from_fixed(-256) == -1.0


def test_wrong_number_of_arguments_is_refused():
    with pytest.raises(ValueError):
        encode_arguments("ii", [1])


def test_opcodes_follow_the_protocol_files():
    def opcode(interface, request):
        return [m.name for m in INTERFACES[interface].requests].index(request)

    def event(interface, name):
        return [m.name for m in INTERFACES[interface].events].index(name)

    assert opcode("wl_surface", "commit") == 6
    assert opcode("wl_surface", "damage_buffer") == 9
    assert opcode("zwlr_layer_surface_v1", "ack_configure") == 6
    assert opcode("zwlr_layer_surface_v1", "set_keyboard_interactivity") == 4
    assert opcode("wp_viewport", "set_destination") == 2
    assert opcode("zwlr_screencopy_frame_v1", "copy") == 0
    assert event("wl_pointer", "button") == 3
    assert event("wl_keyboard", "key") == 3
    assert event("wl_output", "name") == 4
    assert event("zwlr_screencopy_frame_v1", "buffer_done") == 6


def test_globals_are_listed_and_bound_at_the_lower_version():
    compositor = FakeCompositor()
    connection = Connection(compositor)
    globals_ = Globals(connection)
    assert globals_.has("zwlr_layer_shell_v1") and not globals_.has("zwlr_screencopy_manager_v1")

    seat, version = globals_.bind("wl_seat", 5)
    assert version == 5
    bind = compositor.sent("wl_registry", "bind")[-1][2]
    assert bind[1:3] == ("wl_seat", 5) and bind[3] == seat.id
    assert compositor.objects[seat.id] == "wl_seat"
    with pytest.raises(WaylandError):
        globals_.bind("zwlr_screencopy_manager_v1")


def test_events_reach_the_listener_also_when_split_across_reads():
    compositor = FakeCompositor()
    connection = Connection(compositor)
    seat, _ = Globals(connection).bind("wl_seat", 5)
    seen = []
    seat.listener = lambda event, *args: seen.append((event, args))

    drain(connection)  # capabilities, sent on bind
    assert seen == [("capabilities", (3,))]
    compositor.event(seat.id, "name", "seat0")
    whole = compositor._incoming.pop()
    compositor._incoming.extend([whole[:5], whole[5:]])
    connection.dispatch(0)
    assert len(seen) == 1
    connection.dispatch(0)
    assert seen[-1] == ("name", ("seat0",))


def test_ids_freed_by_the_compositor_are_used_again():
    compositor = FakeCompositor()
    connection = Connection(compositor)
    connection.roundtrip()
    first = compositor.sent("wl_display", "sync")[0][2][0]
    drain(connection)  # delete_id for the callback
    connection.roundtrip()
    assert compositor.sent("wl_display", "sync")[1][2][0] == first


def test_an_error_from_the_compositor_is_raised():
    compositor = FakeCompositor()
    connection = Connection(compositor)
    compositor.event(1, "error", 1, 3, "invalid object")
    with pytest.raises(WaylandError, match="invalid object"):
        connection.dispatch(0)


def test_descriptors_of_events_nobody_listens_to_are_closed():
    compositor = FakeCompositor()
    connection = Connection(compositor)
    seat, _ = Globals(connection).bind("wl_seat", 5)
    drain(connection)
    keyboard = seat.request("get_keyboard")
    read_fd, write_fd = os.pipe()
    os.close(write_fd)
    compositor.event(keyboard.id, "keymap", 1, 0, 10)
    data = compositor._incoming.pop()
    compositor.receive = lambda timeout: (data, [read_fd])
    connection.dispatch(0)
    with pytest.raises(OSError):
        os.fstat(read_fd)


@pytest.mark.skipif(sys.platform != "linux", reason="Wayland sockets are Linux paths")
def test_no_socket_outside_a_wayland_session(monkeypatch):
    assert socket_path() is None
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    assert socket_path() == "/run/user/1000/wayland-1"
    monkeypatch.setenv("WAYLAND_DISPLAY", "/tmp/custom")
    assert socket_path() == "/tmp/custom"
