"""A compositor for the tests: it reads the requests of the client under test,
answers the ones every client waits for, and sends the events a test asks for."""

import struct
from collections import deque

from select_to_speech.wayland.client import INTERFACES, decode_arguments, encode_arguments, encode_message

# What KWin and wlroots compositors offer, with the versions that matter
DEFAULT_GLOBALS = [
    ("wl_compositor", 6),
    ("wl_subcompositor", 1),
    ("wl_shm", 2),
    ("wl_seat", 9),
    ("wp_viewporter", 1),
    ("wp_cursor_shape_manager_v1", 1),
    ("zwlr_layer_shell_v1", 4),
    ("wl_output", 4),
]


class FakeCompositor:
    """Use as the ``transport`` of a Connection."""

    def __init__(self, globals_=None, output_names=("DP-1",)):
        self.globals = list(DEFAULT_GLOBALS if globals_ is None else globals_)
        self.output_names = list(output_names)
        # interface of every object the client created, by id
        self.objects = {1: "wl_display"}
        # (interface, object id, request, arguments) in the order received
        self.requests = []
        self.fds = []
        self.closed = False
        self._incoming = deque()
        self._outputs_bound = 0
        self._configured = set()
        self.configure_size = (1920, 1080)
        # Called one at a time when the client waits and nothing is left to read:
        # each sends the next events of a test's story
        self.script = deque()

    # --- Transport ----------------------------------------------------------------

    def send(self, data, fds):
        self.fds.extend(fds)
        offset = 0
        while offset < len(data):
            object_id, word = struct.unpack_from("<II", data, offset)
            size, opcode = word >> 16, word & 0xFFFF
            self._request(object_id, opcode, data[offset + 8 : offset + size])
            offset += size

    def receive(self, timeout):
        if not self._incoming and self.script:
            self.script.popleft()()
        if not self._incoming:
            return None
        return self._incoming.popleft(), []

    def close(self):
        self.closed = True

    # --- Requests -----------------------------------------------------------------

    def _request(self, object_id, opcode, payload):
        interface = INTERFACES[self.objects[object_id]]
        message = interface.requests[opcode]
        args = decode_arguments(message.signature, payload, deque())
        created = None
        for kind, value in zip(message.signature, args):
            if kind == "n":
                created = value
        if created is not None:
            self.objects[created] = args[1] if interface.name == "wl_registry" else message.creates
        self.requests.append((interface.name, object_id, message.name, tuple(args)))
        self._answer(interface.name, object_id, message.name, args, created)

    def _answer(self, interface, object_id, request, args, created):
        if (interface, request) == ("wl_display", "sync"):
            self.event(created, "done", 0)
            self.event(1, "delete_id", created)
        elif (interface, request) == ("wl_display", "get_registry"):
            for name, (global_name, version) in enumerate(self._expanded_globals(), start=1):
                self.event(created, "global", name, global_name, version)
        elif (interface, request) == ("wl_registry", "bind"):
            if args[1] == "wl_seat":
                self.event(created, "capabilities", 3)
            elif args[1] == "wl_output":
                self.event(created, "geometry", 0, 0, 600, 340, 0, "make", "model", 0)
                self.event(created, "name", self.output_names[self._outputs_bound])
                self._outputs_bound += 1
        elif (interface, request) == ("wl_surface", "commit"):
            layer = self.layer_surface_of(object_id)
            if layer is not None and layer not in self._configured:
                self._configured.add(layer)
                self.event(layer, "configure", 7, *self.configure_size)

    def _expanded_globals(self):
        out = []
        for name, version in self.globals:
            out.extend([(name, version)] * (len(self.output_names) if name == "wl_output" else 1))
        return out

    # --- For the tests ------------------------------------------------------------

    def event(self, object_id, name, *args):
        interface = INTERFACES[self.objects[object_id]]
        opcode = [e.name for e in interface.events].index(name)
        payload, _ = encode_arguments(interface.events[opcode].signature, args)
        self._incoming.append(encode_message(object_id, opcode, payload))

    def ids(self, interface):
        return [i for i, name in self.objects.items() if name == interface]

    def sent(self, interface, request=None):
        return [
            (object_id, name, args)
            for iface, object_id, name, args in self.requests
            if iface == interface and (request is None or name == request)
        ]

    def layer_surface_of(self, surface_id):
        for _, _, args in self.sent("zwlr_layer_shell_v1", "get_layer_surface"):
            if args[1] == surface_id:
                return args[0]
        return None
