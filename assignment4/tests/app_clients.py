"""In-process clients of the desk and gate services for the application tests. The database and peer
probes, and the counter store of the ingress rate limit, are replaced by TEST DOUBLES that answer ok, so a test
can break one dependency at a time."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest import mock

import app_path  # noqa: F401

from starlette.testclient import TestClient

from app_doubles import FakeUsers, MemorySink, service_env
from desk import app as desk_app
from gate import app as gate_app
from servicekit import ingress
from servicekit.config import static_dependency
from servicekit.health import OK


class MemoryRateCounter:
    """TEST DOUBLE of the ingress rate-limit counter (servicekit.ingress.PostgresRateCounter): counts in memory,
    with no window; the database-backed counter is tested in tests/test_db_m9_ingress.py."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, str, bool]] = []

    def admit(self, key: str, limit: int, window_seconds: int, route: str) -> ingress.Admission:
        used = sum(1 for row in self.rows if row[0] == key and row[2])
        admitted = used < limit
        self.rows.append((key, route, admitted))
        return ingress.Admission(admitted, used + int(admitted), limit, 0 if admitted else window_seconds)


@contextmanager
def healthy_network() -> Iterator[None]:
    """TEST DOUBLE probes for the database and the peer, answering ok, and an in-memory rate-limit counter."""

    def ok_database(settings: Any, reason: str | None = None, required: Any = ()) -> Any:
        return static_dependency("database", OK)

    def ok_peer(name: str, url: str | None) -> Any:
        return static_dependency(name, OK)

    with (
        mock.patch.object(desk_app, "database_dependency", ok_database),
        mock.patch.object(desk_app, "peer_dependency", ok_peer),
        mock.patch.object(gate_app, "database_dependency", ok_database),
        mock.patch.object(gate_app, "peer_dependency", ok_peer),
        mock.patch.object(ingress, "postgres_counter", lambda *args: MemoryRateCounter()),
    ):
        yield


def desk_client(**env: str) -> TestClient:
    ports = desk_app.DeskPorts(trace_sink=MemorySink(), users=FakeUsers())
    return TestClient(desk_app.create_app(service_env(**env), ports))


def gate_client(**env: str) -> TestClient:
    ports = gate_app.GatePorts(trace_sink=MemorySink(), users=FakeUsers("controller.fixture"))
    return TestClient(gate_app.create_app(service_env(A4_DB_USER="gate_rw", **env), ports))


def sign_in(client: TestClient, username: str, password: str) -> Any:
    """Signs in through the rendered form, with its anti-forgery token."""
    page = client.get("/login").text
    match = re.search(r'name="form_token" value="([^"]+)"', page)
    assert match is not None
    return client.post(
        "/login",
        data={"form_token": match.group(1), "username": username, "password": password},
        follow_redirects=False,
    )
