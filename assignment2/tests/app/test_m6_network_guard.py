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


def test_grpc_channels_to_non_loopback_targets_are_refused() -> None:
    """ADR 0044: gRPC connects in its own C core, past the socket guard."""
    import grpc
    import grpc.aio

    for module in (grpc, grpc.aio):
        for name in ("secure_channel", "insecure_channel"):
            assert getattr(getattr(module, name), "__module__", None) == "conftest", name
    with pytest.raises(OSError, match="blocked"):
        grpc.insecure_channel("firestore.googleapis.com:443")
    with pytest.raises(OSError, match="blocked"):
        grpc.aio.secure_channel(
            "dns:///firestore.googleapis.com:443", grpc.ssl_channel_credentials()
        )
    grpc.insecure_channel("localhost:8080").close()
    grpc.insecure_channel("127.0.0.1:8080").close()
    grpc.insecure_channel("[::1]:8080").close()


@pytest.mark.asyncio
async def test_an_offline_firestore_client_cannot_reach_google() -> None:
    from google.auth.credentials import AnonymousCredentials
    from google.cloud.firestore_v1.async_client import AsyncClient

    client = AsyncClient(project="demo-offline-test", credentials=AnonymousCredentials())
    with pytest.raises(OSError, match="blocked"):
        await client.collection("unit_tests").document("d").get()
