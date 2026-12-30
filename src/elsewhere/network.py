"""Taking the internet away from a command while leaving localhost alone.

Three ways to do it, best first:

* `NamespaceAirgap` (Linux): a private network stack. Everything on localhost is
  bridged into it, and a tiny name server writes down who the command asks for.
* `SeatbeltAirgap` (macOS): the kernel sandbox behind `sandbox-exec`.
* `ProxyAirgap` (anywhere else): a proxy that refuses every request. Only stops
  programs that honour HTTP_PROXY, and the report says so.
"""

from __future__ import annotations

import ctypes
import fcntl
import json
import os
import re
import selectors
import shutil
import socket
import struct
import subprocess
import sys
import threading
from typing import Dict, List, Mapping, Optional, Set, Tuple, Type, Union

from .sandbox import Sandbox

_PROXY_VARIABLES = tuple(
    variant
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "FTP_PROXY", "NO_PROXY")
    for variant in (name, name.lower())
)

_SEATBELT_PROFILE = """\
(version 1)
(allow default)
(deny network-outbound)
(allow network-outbound (remote ip "localhost:*"))
(allow network-outbound (remote unix-socket))
(deny network-outbound (literal "/private/var/run/mDNSResponder"))
"""

_CLONE_NEWUSER = 0x10000000
_CLONE_NEWNET = 0x40000000
_SIOCSIFFLAGS = 0x8914
_SIOCSIFADDR = 0x8916
_SIOCSIFNETMASK = 0x891C
_IFF_UP = 0x1

#: One message can carry 253 sockets: two per port, plus the name servers.
_MOST_PORTS = 120


class NamespaceAirgap:
    note = ""

    def __init__(self, env: Mapping[str, str]) -> None:
        #: Names the command tried to look up, in order.
        self.hosts: List[str] = []
        self._ports = sorted(_listening_ports() - _proxy_ports(env))[:_MOST_PORTS]
        self._servers, self._search = _resolver_configuration()
        self._ours, self._theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        self._selector = selectors.DefaultSelector()
        self._done = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @staticmethod
    def works() -> bool:
        if not sys.platform.startswith("linux"):
            return False
        try:
            return subprocess.run(["true"], preexec_fn=_enter_private_network).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def attach(self, box: Sandbox) -> None:
        for name in _PROXY_VARIABLES:
            box.env.pop(name, None)
        box.in_child.append(self._open_doors)
        box.after_start.append(self._serve)

    def close(self) -> None:
        self._done.set()
        if self._thread:
            self._thread.join()
        for key in list(self._selector.get_map().values()):
            key.fileobj.close()  # type: ignore[union-attr]
        self._selector.close()
        self._ours.close()
        self._theirs.close()

    # -- in the child: a socket belongs to the network it was created in ------------------

    def _open_doors(self) -> None:
        """Enter the private network, listen there, and hand the sockets to our parent."""
        _enter_private_network()
        doors: List[socket.socket] = []
        labels: List[Tuple[str, Union[int, str]]] = []
        for port in self._ports:
            for family, address in ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")):
                door = _bound_socket(family, socket.SOCK_STREAM, address, port)
                if door:
                    doors.append(door)
                    labels.append(("tcp", port))
        for number, address in enumerate(self._servers):
            if not address.startswith("127."):
                _add_loopback_address(number, address)
            door = _bound_socket(socket.AF_INET, socket.SOCK_DGRAM, address, 53)
            if door:
                doors.append(door)
                labels.append(("dns", address))
        message = json.dumps(labels).encode()
        socket.send_fds(self._theirs, [message], [door.fileno() for door in doors])

    # -- in our own process, which still has the real network ------------------------------

    def _serve(self) -> None:
        self._ours.settimeout(5)
        message, descriptors, _, _ = socket.recv_fds(self._ours, 65536, 253)
        for (kind, detail), descriptor in zip(json.loads(message), descriptors):
            door = socket.socket(fileno=descriptor)
            door.setblocking(False)
            self._selector.register(door, selectors.EVENT_READ, (kind, detail))
        self._thread = threading.Thread(target=self._answer_doors, daemon=True)
        self._thread.start()

    def _answer_doors(self) -> None:
        while not self._done.is_set():
            for key, _ in self._selector.select(timeout=0.05):
                kind, detail = key.data
                door = key.fileobj
                assert isinstance(door, socket.socket)
                try:
                    if kind == "dns":
                        self._refuse_lookup(door)
                    else:
                        _bridge_visitor(door, detail)
                except OSError:
                    continue

    def _refuse_lookup(self, door: socket.socket) -> None:
        packet, sender = door.recvfrom(4096)
        name, end = dns_question(packet)
        if name:
            self._remember(name)
            # Same id, same question: "server failure", as on a plane.
            header = packet[:2] + struct.pack("!HHHHH", 0x8182, 1, 0, 0, 0)
            door.sendto(header + packet[12:end], sender)

    def _remember(self, name: str) -> None:
        for suffix in self._search:
            if name.endswith("." + suffix):
                name = name[: -len(suffix) - 1]
        if name not in self.hosts and is_foreign(name):
            self.hosts.append(name)


class SeatbeltAirgap:
    note = ""

    def __init__(self, env: Mapping[str, str]) -> None:
        self.hosts: List[str] = []

    @staticmethod
    def works() -> bool:
        if sys.platform != "darwin" or not shutil.which("sandbox-exec"):
            return False
        probe = ["sandbox-exec", "-p", _SEATBELT_PROFILE, "/usr/bin/true"]
        return subprocess.run(probe, stderr=subprocess.DEVNULL).returncode == 0

    def attach(self, box: Sandbox) -> None:
        for name in _PROXY_VARIABLES:
            box.env.pop(name, None)
        box.wrapper[:0] = ["sandbox-exec", "-p", _SEATBELT_PROFILE]

    def close(self) -> None:
        pass


class SeatbeltWithInternet(SeatbeltAirgap):
    """Takes nothing away. What fails in here is not looking for the internet."""

    def attach(self, box: Sandbox) -> None:
        # Unless it forbids something, macOS does not count it as a sandbox.
        profile = '(version 1)(allow default)(deny network-outbound (literal "/nowhere"))'
        box.wrapper[:0] = ["sandbox-exec", "-p", profile]


class ProxyAirgap:
    note = "only blocks programs that honour HTTP_PROXY"

    def __init__(self, env: Mapping[str, str]) -> None:
        self.hosts: List[str] = []
        self._server = socket.create_server(("127.0.0.1", 0))
        self._server.settimeout(0.05)
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._refuse, daemon=True)

    @staticmethod
    def works() -> bool:
        return True

    def attach(self, box: Sandbox) -> None:
        address = f"http://127.0.0.1:{self._server.getsockname()[1]}"
        for name in _PROXY_VARIABLES:
            box.env[name] = "localhost,127.0.0.1,::1" if "no_" in name.lower() else address
        box.env["NODE_USE_ENV_PROXY"] = "1"
        self._thread.start()

    def close(self) -> None:
        self._done.set()
        if self._thread.is_alive():
            self._thread.join()
        self._server.close()

    def _refuse(self) -> None:
        while not self._done.is_set():
            try:
                visitor, _ = self._server.accept()
            except OSError:
                continue
            with visitor:
                try:
                    visitor.settimeout(1)
                    request = visitor.recv(4096).decode("latin-1")
                    wanted = re.match(r"\w+ (?:\w+://)?([\w.-]+)", request)
                    if wanted and wanted[1] not in self.hosts:
                        self.hosts.append(wanted[1])
                    visitor.sendall(b"HTTP/1.1 502 No internet here\r\nContent-Length: 0\r\n\r\n")
                except OSError:
                    continue


Airgap = Union[NamespaceAirgap, SeatbeltAirgap, ProxyAirgap]


def best_airgap() -> Type[Airgap]:
    kinds: Tuple[Type[Airgap], ...] = (NamespaceAirgap, SeatbeltAirgap)
    return next((kind for kind in kinds if kind.works()), ProxyAirgap)


def is_foreign(name: str) -> bool:
    """Whether looking up `name` means wanting to talk to another machine."""
    local = {"localhost", "ip6-localhost", socket.gethostname(), socket.gethostname() + ".local"}
    return name not in local and not name.endswith((".arpa", ".localhost"))


def dns_question(packet: bytes) -> Tuple[str, int]:
    """The name a DNS query asks for, and where the question ends in the packet."""
    labels, position = [], 12
    while position < len(packet) and packet[position]:
        length = packet[position]
        labels.append(packet[position + 1 : position + 1 + length].decode("ascii", "replace"))
        position += 1 + length
    return ".".join(labels).lower(), position + 5


# -- Linux plumbing --------------------------------------------------------------------------


def _enter_private_network() -> None:
    """Leave the machine's network for an empty one. Needs no privileges on most systems."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.unshare(_CLONE_NEWNET) != 0:
        user, group = os.getuid(), os.getgid()
        if libc.unshare(_CLONE_NEWUSER | _CLONE_NEWNET) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        _write("/proc/self/setgroups", "deny")
        _write("/proc/self/uid_map", f"{user} {user} 1")
        _write("/proc/self/gid_map", f"{group} {group} 1")
    _set_interface("lo", _SIOCSIFFLAGS, struct.pack("H", _IFF_UP))


def _write(path: str, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY)
    try:
        os.write(descriptor, text.encode())
    finally:
        os.close(descriptor)


def _add_loopback_address(number: int, address: str) -> None:
    def sockaddr(text: str) -> bytes:
        return struct.pack("HH4s8x", socket.AF_INET, 0, socket.inet_aton(text))

    alias = f"lo:{number + 1}"
    try:
        _set_interface(alias, _SIOCSIFADDR, sockaddr(address))
        _set_interface(alias, _SIOCSIFNETMASK, sockaddr("255.255.255.255"))
    except OSError:
        pass  # lookups will time out instead of failing at once


def _set_interface(name: str, request: int, value: bytes) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as handle:
        fcntl.ioctl(handle, request, struct.pack("16s24s", name.encode(), value))


def _bound_socket(family: int, kind: int, address: str, port: int) -> Optional[socket.socket]:
    try:
        handle = socket.socket(family, kind)
    except OSError:
        return None
    try:
        if family == socket.AF_INET6:
            handle.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        handle.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        handle.bind((address, port))
        if kind == socket.SOCK_STREAM:
            handle.listen(64)
        return handle
    except OSError:
        handle.close()
        return None


def _listening_ports() -> Set[int]:
    """TCP ports something on this machine is listening on."""
    ports = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table, encoding="ascii") as rows:
                for row in list(rows)[1:]:
                    fields = row.split()
                    if fields[3] == "0A":
                        ports.add(int(fields[1].rsplit(":", 1)[1], 16))
        except OSError:
            continue
    return ports


def _proxy_ports(env: Mapping[str, str]) -> Set[int]:
    """Local ports that lead to the internet and therefore must stay closed."""
    addresses = re.compile(r"(?:localhost|127\.0\.0\.1|\[::1\]):(\d+)")
    return {
        int(port)
        for name, value in env.items()
        if "proxy" in name.lower() and "no_proxy" not in name.lower()
        for port in addresses.findall(value)
    }


def _resolver_configuration() -> Tuple[List[str], List[str]]:
    servers: List[str] = []
    search: List[str] = []
    try:
        with open("/etc/resolv.conf", encoding="utf-8", errors="replace") as lines:
            for line in lines:
                words = line.split()
                if len(words) > 1 and words[0] == "nameserver" and ":" not in words[1]:
                    servers.append(words[1])
                elif len(words) > 1 and words[0] in ("search", "domain"):
                    search = [word.rstrip(".").lower() for word in words[1:]]
    except OSError:
        pass
    return servers[:3], [suffix for suffix in search if suffix]


def _bridge_visitor(door: socket.socket, port: int) -> None:
    """Connect somebody inside the private network to the real service on localhost."""
    visitor, _ = door.accept()
    visitor.setblocking(True)
    for address in ("127.0.0.1", "::1"):
        try:
            service = socket.create_connection((address, port), timeout=5)
        except OSError:
            continue
        service.settimeout(None)
        threading.Thread(target=_bridge, args=(visitor, service), daemon=True).start()
        return
    visitor.close()


def _bridge(one: socket.socket, other: socket.socket) -> None:
    there = threading.Thread(target=_pump, args=(one, other), daemon=True)
    there.start()
    _pump(other, one)
    there.join()
    one.close()
    other.close()


def _pump(source: socket.socket, sink: socket.socket) -> None:
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            sink.sendall(data)
    except OSError:
        pass
    try:
        sink.shutdown(socket.SHUT_WR)
    except OSError:
        pass


def hosts_in(output: str) -> List[str]:
    """Hosts a failed command complains about, for when nobody saw it look them up."""
    patterns = (
        r"(?:ENOTFOUND|EAI_AGAIN)\s+([\w-]+(?:\.[\w-]+)+)",
        r"[Cc]ould not resolve host:?\s+([\w-]+(?:\.[\w-]+)+)",
        r"[Ff]ailed to resolve '([\w-]+(?:\.[\w-]+)+)'",
        r"host='([\w-]+(?:\.[\w-]+)+)'",
        r"lookup ([\w-]+(?:\.[\w-]+)+)(?: on |:)",
    )
    found: Dict[str, None] = {}
    for pattern in patterns:
        found.update(dict.fromkeys(re.findall(pattern, output)))
    return [name for name in found if is_foreign(name)]
