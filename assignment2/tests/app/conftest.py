"""Shared pytest setup for the application tests: no test may reach the network.

An autouse guard refuses DNS lookups of any host that is not a loopback address or
`localhost` (`getaddrinfo`, `gethostbyname`, `gethostbyname_ex`), and refuses socket
connections and datagrams (`connect`, `connect_ex`, `sendto`, `sendmsg`) to any
non-loopback IP address, so an ordinary test can never contact a provider, Tavily,
or any other host (AGENTS.md; coordinator audits of M5, findings 27, D34, and C2;
ADR 0039, ADR 0040). In-process transports (httpx ASGI, the fake MCP server) and
servers on 127.0.0.1 are unaffected. A test may still replace
`socket.socket.connect` itself (monkeypatch restores both).

gRPC resolves and connects in its own C core, past every Python socket function, so
the guard also refuses gRPC channels (`grpc.secure_channel`, `grpc.insecure_channel`,
and their `grpc.aio` forms) to any target that is not loopback; the Firestore
emulator on localhost still works (ADR 0044: an offline test once sent one anonymous
request to Firestore's public endpoint through gRPC).
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Any

import pytest

LOOPBACK_NAMES = ("localhost",)
GRPC_SCHEMES = ("dns:///", "dns:", "ipv4:", "ipv6:")


def is_loopback(host: Any) -> bool:
    name = host.decode() if isinstance(host, bytes) else str(host)
    if name in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(name.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def grpc_target_host(target: Any) -> str:
    """The host of a gRPC target such as `dns:///host:443`, `ipv4:127.0.0.1:8080`, or
    `[::1]:8080`."""
    text = str(target)
    for scheme in GRPC_SCHEMES:
        if text.startswith(scheme):
            text = text[len(scheme) :]
            break
    text = text.split(",", 1)[0]
    host = text.rpartition(":")[0] if text.count(":") == 1 or text.startswith("[") else text
    return host.strip("[]") or text


def guard_grpc(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        import grpc
        import grpc.aio
    except ImportError:  # pragma: no cover - grpc is installed with the Firestore client
        return

    def guarded(module: Any, name: str) -> None:
        real = getattr(module, name)

        def channel(target: Any, *args: Any, **kwargs: Any) -> Any:
            if not is_loopback(grpc_target_host(target)):
                raise OSError(f"network access is blocked in tests (gRPC channel to {target})")
            return real(target, *args, **kwargs)

        monkeypatch.setattr(module, name, channel)

    for module in (grpc, grpc.aio):
        guarded(module, "secure_channel")
        guarded(module, "insecure_channel")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    guard_grpc(monkeypatch)
    real_lookup = socket.getaddrinfo
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def lookup(host: Any, *args: Any, **kwargs: Any) -> Any:
        if host is not None and not is_loopback(host):
            raise OSError(f"network access is blocked in tests (lookup of {host})")
        return real_lookup(host, *args, **kwargs)

    def allowed(sock: socket.socket, address: Any) -> bool:
        if sock.family not in (socket.AF_INET, socket.AF_INET6):
            return True  # Unix sockets and socket pairs stay local
        return isinstance(address, tuple) and is_loopback(address[0])

    def connect(sock: socket.socket, address: Any) -> Any:
        if not allowed(sock, address):
            raise OSError(f"network access is blocked in tests (connect to {address!r})")
        return real_connect(sock, address)

    def connect_ex(sock: socket.socket, address: Any) -> Any:
        if not allowed(sock, address):
            raise OSError(f"network access is blocked in tests (connect to {address!r})")
        return real_connect_ex(sock, address)

    real_by_name = socket.gethostbyname
    real_by_name_ex = socket.gethostbyname_ex
    real_sendto = socket.socket.sendto
    real_sendmsg = socket.socket.sendmsg

    def by_name(host: Any) -> Any:
        if not is_loopback(host):
            raise OSError(f"network access is blocked in tests (lookup of {host})")
        return real_by_name(host)

    def by_name_ex(host: Any) -> Any:
        if not is_loopback(host):
            raise OSError(f"network access is blocked in tests (lookup of {host})")
        return real_by_name_ex(host)

    def sendto(sock: socket.socket, data: Any, *args: Any) -> Any:
        # sendto(data, address) or sendto(data, flags, address)
        if not allowed(sock, args[-1]):
            raise OSError(f"network access is blocked in tests (sendto {args[-1]!r})")
        return real_sendto(sock, data, *args)

    def sendmsg(sock: socket.socket, buffers: Any, *args: Any) -> Any:
        # sendmsg(buffers[, ancdata[, flags[, address]]]); without an address the
        # socket must already be connected, which connect() has checked.
        if len(args) >= 3 and args[2] is not None and not allowed(sock, args[2]):
            raise OSError(f"network access is blocked in tests (sendmsg {args[2]!r})")
        return real_sendmsg(sock, buffers, *args)

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(socket, "gethostbyname", by_name)
    monkeypatch.setattr(socket, "gethostbyname_ex", by_name_ex)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", sendto)
    monkeypatch.setattr(socket.socket, "sendmsg", sendmsg)
