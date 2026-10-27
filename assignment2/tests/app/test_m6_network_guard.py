"""The test network guard also covers `gethostbyname(_ex)` and datagrams (final-review
C2, ADR 0040). The guard functions are checked to be installed before any call, so
running this file against an older conftest fails without sending anything."""

from __future__ import annotations

import socket

import pytest

GUARDED = (
    (socket, "gethostbyname"),
    (socket, "gethostbyname_ex"),
    (socket, "getaddrinfo"),
    (socket.socket, "connect"),
    (socket.socket, "connect_ex"),
    (socket.socket, "sendto"),
    (socket.socket, "sendmsg"),
)


def test_every_lookup_and_send_path_is_guarded() -> None:
    for owner, name in GUARDED:
        assert getattr(getattr(owner, name), "__module__", None) == "conftest", name


def test_non_loopback_lookups_by_name_are_refused() -> None:
    test_every_lookup_and_send_path_is_guarded()
    with pytest.raises(OSError, match="blocked"):
        socket.gethostbyname("fake-provider.test")
    with pytest.raises(OSError, match="blocked"):
        socket.gethostbyname_ex("fake-provider.test")
    assert socket.gethostbyname("127.0.0.1") == "127.0.0.1"
    assert socket.gethostbyname("localhost")


def test_datagrams_to_non_loopback_addresses_are_refused() -> None:
    test_every_lookup_and_send_path_is_guarded()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        with pytest.raises(OSError, match="blocked"):
            sender.sendto(b"x", ("192.0.2.1", 53))
        with pytest.raises(OSError, match="blocked"):
            sender.sendto(b"x", 0, ("192.0.2.1", 53))
        with pytest.raises(OSError, match="blocked"):
            sender.sendmsg([b"x"], [], 0, ("192.0.2.1", 53))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
            receiver.bind(("127.0.0.1", 0))
            receiver.settimeout(2)
            assert sender.sendto(b"ok", receiver.getsockname()) == 2
            assert sender.sendmsg([b"ok2"], [], 0, receiver.getsockname()) == 3
            assert receiver.recv(16) == b"ok"
            assert receiver.recv(16) == b"ok2"
