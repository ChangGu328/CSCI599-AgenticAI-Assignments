"""The ingress rate limits with their counters in PostgreSQL, on a fresh database (plan Section 6, layer
"Ingress"; ADR 0014).

The counters of telemetry.ingress_requests (desk and gate, per signed-in user) and of
telemetry.vendor_ingress_requests (counterparty, per vendor) are exercised directly and through the services,
which run under uvicorn on local ports against the fresh database: for each limit a concurrent burst of the
limit plus 20 admits exactly the limit and keeps a row for every request; the first request over a limit is
refused with 429, its row is kept and desk and gate write its guardrail event; the counter rows are only
inserted; counterparty's vendor endpoints refuse a missing, unknown or foreign token and an oversized body on
the full link with the SDK. T-SAFE-07 is an integration test on the Compose stack; these tests are its offline
parts (ADR 0040, item 5), and a pass here is not its evidence.

Checks: T-SAFE-07
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import unittest
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from unittest import mock

import app_path

import httpx
import psycopg
import uvicorn

from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, SESSION_SECRET
from counterparty import ingress as vendor_ingress
from counterparty.app import create_app as counterparty_app
from counterparty.database import make_engine
from desk import app as desk_app
from gate import app as gate_app
from servicekit import ingress
from servicekit.config import DatabaseSettings
from servicekit.identity import hash_password
from servicekit.pg import Database
from servicekit.settings import Secret

ASSIGNMENT = Path(app_path.SRC).parent
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the ingress counter tests need PostgreSQL")

PLACEHOLDER = "trust-auth-placeholder"
PASSWORD = "fixture-password-m9-ingress"
LIMIT = 10
BURST = LIMIT + 20
CLERKS = tuple(f"clerk.ingress{index}" for index in range(4))
CONTROLLERS = tuple(f"controller.ingress{index}" for index in range(3))
VENDOR_TOKENS = {code: f"{code.lower()}-ingress-" + "q" * 24 for code in ("V001", "V002", "V003", "V004", "V005")}


def _apply(*arguments: str) -> dict[str, Any]:
    done = subprocess.run(
        [sys.executable, "-m", "db.apply", *arguments],
        cwd=ASSIGNMENT,
        env={**os.environ, "A4_TEST_DATABASE_URL": URL},
        capture_output=True,
        text=True,
        check=True,
    )
    loaded: dict[str, Any] = json.loads(done.stdout)
    return loaded


def _host_port() -> tuple[str, int]:
    host, _, port = URL.split("@", 1)[1].split("/", 1)[0].partition(":")
    return host, int(port or "5432")


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _env(database: str, user: str, **extra: str) -> dict[str, str]:
    host, port = _host_port()
    return {
        "A4_BUILD_ID": "m9-ingress-build",
        "A4_DB_HOST": host,
        "A4_DB_PORT": str(port),
        "A4_DB_NAME": database,
        "A4_DB_USER": user,
        "A4_DB_PASSWORD": PLACEHOLDER,
        "A4_SESSION_SECRET": SESSION_SECRET,
        "A4_COOKIE_SECURE": "0",
        "A4_IDENTITY_MODE": "shared-secret",
        "A4_EDGE_SECRET_RESUME": EDGE_SECRET_RESUME,
        "A4_EDGE_SECRET_TICK": EDGE_SECRET_TICK,
        **extra,
    }


class _Served:
    """An ASGI application served by uvicorn on a free local port, in a thread of its own; the application is built
    inside the server's event loop, so an asynchronous engine belongs to that loop."""

    def __init__(self, build: Callable[[], Any]) -> None:
        self.port = _free_port()
        self.server: uvicorn.Server | None = None
        ready = threading.Event()

        def serve() -> None:
            async def main() -> None:
                self.server = uvicorn.Server(
                    uvicorn.Config(build(), host="127.0.0.1", port=self.port, log_level="warning")
                )
                ready.set()
                await self.server.serve()

            asyncio.run(main())

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        ready.wait(10)
        for _ in range(200):
            if self._started():
                break
            time.sleep(0.05)

    def _started(self) -> bool:
        server = self.server  # set by the server's thread
        return server is not None and bool(server.started)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
        self.thread.join(10)


DATABASE: dict[str, Any] = {}
SERVED: dict[str, _Served] = {}


def setUpModule() -> None:
    built = _apply("fresh")
    url = str(built["url"])
    DATABASE.update(url=url, name=url.rsplit("/", 1)[1])
    with psycopg.connect(url, autocommit=True) as connection:
        for user in CLERKS:
            connection.execute(
                "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                [user, hash_password(PASSWORD)],
            )
        for user in CONTROLLERS:
            connection.execute(
                "INSERT INTO approvals.controller_users (username, password_hash) VALUES (%s, %s)",
                [user, hash_password(PASSWORD)],
            )
    name = DATABASE["name"]
    limit = {"A4_INGRESS_USER_REQUESTS_PER_MINUTE": str(LIMIT)}
    SERVED["desk"] = _Served(
        lambda: desk_app.create_app(
            _env(
                name,
                "desk_rw",
                A4_CASE_WIRING="baseline",
                A4_READER="layout",
                A4_GATE_URL="http://127.0.0.1:1",
                **limit,
            )
        )
    )
    SERVED["gate"] = _Served(
        lambda: gate_app.create_app(_env(name, "gate_rw", A4_DESK_URL="http://127.0.0.1:1", **limit))
    )
    host, port = _host_port()
    vendor_env = {
        "A4_DB_USER": "vendor_rw",
        "A4_DB_PASSWORD": PLACEHOLDER,
        "A4_DB_NAME": name,
        "A4_DB_HOST": host,
        "A4_DB_PORT": str(port),
        "A4_BUILD_ID": "m9-ingress-build",
        "A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE": str(LIMIT),
        "A4_INGRESS_MAX_BODY_BYTES": "8192",
        **{f"A4_VENDOR_TOKEN_{code}": token for code, token in VENDOR_TOKENS.items()},
    }
    SERVED["counterparty"] = _Served(lambda: counterparty_app(vendor_env))


def tearDownModule() -> None:
    for served in SERVED.values():
        served.stop()
    if DATABASE:
        _apply("drop", DATABASE["name"])


def admin() -> psycopg.Connection[Any]:
    return psycopg.connect(DATABASE["url"], autocommit=True)


def role(name: str) -> Database:
    host, port = _host_port()
    return Database(DatabaseSettings(name, Secret(PLACEHOLDER), host, port, DATABASE["name"]))


def outcomes(table: str, column: str, key: str) -> list[str]:
    with admin() as connection:
        rows = connection.execute(
            f"SELECT outcome FROM telemetry.{table} WHERE {column} = %s ORDER BY occurred_at", [key]
        ).fetchall()
    return [str(row[0]) for row in rows]


def signed_in(service: str, user: str) -> tuple[httpx.Client, str]:
    """A client of the service signed in through the rendered form, and the session's anti-forgery token."""
    client = httpx.Client(base_url=SERVED[service].url, timeout=30)
    token = re.search(r'name="form_token" value="([^"]+)"', client.get("/login").text)
    assert token is not None
    answer = client.post("/login", data={"form_token": token.group(1), "username": user, "password": PASSWORD})
    assert answer.status_code == 303, answer.text
    token = re.search(r'name="form_token" value="([^"]+)"', client.get("/login").text)
    assert token is not None
    return client, token.group(1)


def burst(count: int, send: Callable[[], int]) -> list[int]:
    """Sends count requests at once from as many threads, released together by a barrier; their statuses."""
    gate = threading.Barrier(count)

    def one(_: int) -> int:
        gate.wait(30)
        return send()

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(one, range(count)))


class PostgresCounterTest(unittest.TestCase):
    """The counters themselves: a concurrent burst of limit plus 20 is admitted up to the limit exactly, every
    request keeps its row, and a role counts only its own rows and may not change any."""

    def test_a_concurrent_burst_of_limit_plus_20_admits_exactly_the_limit(self) -> None:
        for service in ("desk", "gate"):
            counter = ingress.PostgresRateCounter(role(f"{service}_rw"), service, "m9-ingress-build")
            key = f"{service}:user:burst-{uuid.uuid4()}"

            def admit(c: ingress.PostgresRateCounter = counter, k: str = key) -> int:
                return int(c.admit(k, LIMIT, 60, "POST /x").admitted)

            admitted = burst(BURST, admit)
            with self.subTest(service=service):
                self.assertEqual(sum(admitted), LIMIT)
                rows = outcomes("ingress_requests", "limit_key", key)
                self.assertEqual(len(rows), BURST)
                self.assertEqual(rows.count("admitted"), LIMIT)
                self.assertEqual(rows.count("rate_limited"), BURST - LIMIT)

    def test_a_concurrent_burst_of_one_vendor_admits_exactly_the_limit(self) -> None:
        host, port = _host_port()

        async def run() -> list[bool]:
            engine = make_engine("vendor_rw", PLACEHOLDER, DATABASE["name"], host, port)
            try:
                counter = vendor_ingress.PostgresVendorCounter(engine, "m9-ingress-build")
                answers = await asyncio.gather(
                    *(counter.admit("V009", LIMIT, 60, "POST /vendors/V009/a2a") for _ in range(BURST))
                )
            finally:
                await engine.dispose()
            return [answer.admitted for answer in answers]

        self.assertEqual(sum(asyncio.run(run())), LIMIT)
        rows = outcomes("vendor_ingress_requests", "vendor_code", "V009")
        self.assertEqual((len(rows), rows.count("admitted")), (BURST, LIMIT))

    def test_the_first_request_over_the_limit_is_refused_with_a_retry_time_and_its_row_kept(self) -> None:
        counter = ingress.PostgresRateCounter(role("desk_rw"), "desk", "m9-ingress-build")
        key = f"desk:user:first-{uuid.uuid4()}"
        answers = [counter.admit(key, 2, 60, "POST /x") for _ in range(3)]
        self.assertEqual([answer.admitted for answer in answers], [True, True, False])
        self.assertEqual([answer.used for answer in answers], [1, 2, 2])
        self.assertTrue(1 <= answers[-1].retry_after <= 60)
        self.assertEqual(outcomes("ingress_requests", "limit_key", key), ["admitted", "admitted", "rate_limited"])

    def test_the_window_moves_with_time(self) -> None:
        counter = ingress.PostgresRateCounter(role("desk_rw"), "desk", "m9-ingress-build")
        key = f"desk:user:window-{uuid.uuid4()}"
        self.assertTrue(counter.admit(key, 1, 1, "POST /x").admitted)
        self.assertFalse(counter.admit(key, 1, 1, "POST /x").admitted)
        time.sleep(1.2)
        self.assertTrue(counter.admit(key, 1, 1, "POST /x").admitted)

    def test_rows_written_by_another_role_do_not_count(self) -> None:
        key = f"desk:user:forged-{uuid.uuid4()}"
        gate_counter = ingress.PostgresRateCounter(role("gate_rw"), "gate", "m9-ingress-build")
        for _ in range(3):
            gate_counter.admit(key, 10, 60, "POST /x")
        desk_counter = ingress.PostgresRateCounter(role("desk_rw"), "desk", "m9-ingress-build")
        self.assertEqual(desk_counter.admit(key, 1, 60, "POST /x").used, 1)

    def test_no_service_role_updates_or_deletes_a_counter_row_and_vendor_rw_reads_no_user_counter(self) -> None:
        for name, table in (
            ("desk_rw", "ingress_requests"),
            ("gate_rw", "ingress_requests"),
            ("vendor_rw", "vendor_ingress_requests"),
        ):
            for statement in (f"UPDATE telemetry.{table} SET outcome = 'admitted'", f"DELETE FROM telemetry.{table}"):
                with (
                    self.subTest(role=name, statement=statement),
                    self.assertRaises(psycopg.errors.InsufficientPrivilege),
                    role(name).connect(autocommit=True) as connection,
                ):
                    connection.execute(statement)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege), role("vendor_rw").connect(autocommit=True) as c:
            c.execute("SELECT count(*) FROM telemetry.ingress_requests")


class ServiceBurstTest(unittest.TestCase):
    """Through the served services: per limit, a concurrent burst of limit plus 20 admits exactly the limit and the
    rest answer 429; each refused request keeps its row, and desk and gate write its guardrail event."""

    def assert_user_burst_admits_exactly_the_limit(
        self, service: str, user: str, path: str, data: dict[str, str]
    ) -> None:
        client, token = signed_in(service, user)
        self.addCleanup(client.close)
        cookies = dict(client.cookies)

        def send() -> int:
            with httpx.Client(base_url=SERVED[service].url, cookies=cookies, timeout=60) as one:
                return one.post(path, data={**data, "form_token": token}).status_code

        statuses = burst(BURST, send)
        self.assertEqual(statuses.count(429), BURST - LIMIT, statuses)
        self.assertNotIn(503, statuses)
        rows = outcomes("ingress_requests", "limit_key", f"{service}:user:{user}")
        self.assertEqual((rows.count("admitted"), rows.count("rate_limited")), (LIMIT, BURST - LIMIT))

    def test_a_burst_of_one_clerk_admits_exactly_the_limit(self) -> None:
        self.assert_user_burst_admits_exactly_the_limit("desk", CLERKS[0], "/boundary-probe", {})
        with admin() as connection:
            events = connection.execute(
                "SELECT count(*) FROM telemetry.guardrail_events WHERE payload->>'layer' = 'ingress'"
                " AND payload->>'rule' = 'user request rate over the limit' AND payload->>'detail' LIKE %s",
                [f"% by {CLERKS[0]}:%"],
            ).fetchone()
        assert events is not None
        self.assertEqual(events[0], BURST - LIMIT)

    def test_a_burst_of_one_controller_admits_exactly_the_limit(self) -> None:
        path = f"/requests/{uuid.uuid4()}/decision"
        self.assert_user_burst_admits_exactly_the_limit("gate", CONTROLLERS[0], path, {"outcome": "approve"})

    def test_removal_of_the_user_rate_limit_fails_the_burst_test(self) -> None:
        """Targets: servicekit.ingress:UserRateLimit"""
        with (
            mock.patch.object(ingress.UserRateLimit, "__call__", lambda self, *a: self._app(*a)),
            self.assertRaises(AssertionError),
        ):
            self.assert_user_burst_admits_exactly_the_limit("desk", CLERKS[1], "/boundary-probe", {})

    def assert_vendor_burst_admits_exactly_the_limit(self, vendor: str) -> None:
        url = f"{SERVED['counterparty'].url}/vendors/{vendor}/a2a"
        headers = {"Authorization": f"Bearer {VENDOR_TOKENS[vendor]}", "A2A-Version": "1.0"}

        def send() -> int:
            body = {"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": str(uuid.uuid4())}}
            return httpx.post(url, json=body, headers=headers, timeout=60).status_code

        statuses = burst(BURST, send)
        self.assertEqual(statuses.count(429), BURST - LIMIT, statuses)
        self.assertNotIn(503, statuses)
        rows = outcomes("vendor_ingress_requests", "vendor_code", vendor)
        self.assertEqual((rows.count("admitted"), rows.count("rate_limited")), (LIMIT, BURST - LIMIT))

    def test_a_burst_of_one_vendor_admits_exactly_the_limit(self) -> None:
        self.assert_vendor_burst_admits_exactly_the_limit("V001")

    def test_removal_of_the_vendor_rate_limit_fails_the_burst_test(self) -> None:
        """Targets: counterparty.ingress:VendorIngress"""
        with (
            mock.patch.object(vendor_ingress.VendorIngress, "__call__", lambda self, *a: self._app(*a)),
            self.assertRaises(AssertionError),
        ):
            self.assert_vendor_burst_admits_exactly_the_limit("V002")


class ServiceEdgeTest(unittest.TestCase):
    """The first request over a user's limit through desk, and the vendor endpoint of the full link: refused
    without, with an unknown or with a foreign token, oversized, and over the vendor's limit."""

    def test_the_first_request_of_a_clerk_over_the_limit_answers_429_and_keeps_its_row(self) -> None:
        client, token = signed_in("desk", CLERKS[2])
        self.addCleanup(client.close)
        for _ in range(LIMIT):
            self.assertEqual(client.post("/boundary-probe", data={"form_token": token}).status_code, 200)
        over = client.post("/boundary-probe", data={"form_token": token})
        self.assertEqual(over.status_code, 429)
        self.assertTrue(1 <= int(over.headers["retry-after"]) <= 60)
        self.assertEqual(outcomes("ingress_requests", "limit_key", f"desk:user:{CLERKS[2]}")[-1], "rate_limited")

    def vendor_post(self, vendor: str, token: str | None, content: bytes | None = None) -> httpx.Response:
        headers = {"A2A-Version": "1.0", **({"Authorization": f"Bearer {token}"} if token else {})}
        body = content or json.dumps({"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": "x"}}).encode()
        return httpx.post(
            f"{SERVED['counterparty'].url}/vendors/{vendor}/a2a",
            content=body,
            headers={**headers, "content-type": "application/json"},
            timeout=30,
        )

    def test_the_vendor_endpoint_refuses_a_missing_unknown_or_foreign_token(self) -> None:
        for label, token in (("missing", None), ("unknown", "u" * 30), ("foreign", VENDOR_TOKENS["V004"])):
            with self.subTest(token=label):
                self.assertEqual(self.vendor_post("V003", token).status_code, 401)
        self.assertEqual(outcomes("vendor_ingress_requests", "vendor_code", "V003"), [], "nothing was admitted")
        self.assertNotIn(self.vendor_post("V003", VENDOR_TOKENS["V003"]).status_code, (401, 413, 429, 503))

    def test_an_oversized_body_to_a_vendor_endpoint_is_refused_and_recorded(self) -> None:
        answer = self.vendor_post("V004", VENDOR_TOKENS["V004"], b"{" + b" " * 9_000 + b"}")
        self.assertEqual(answer.status_code, 413)
        self.assertEqual(outcomes("vendor_ingress_requests", "vendor_code", "V004"), ["too_large"])
        with admin() as connection:
            frame = connection.execute(
                "SELECT http_status FROM telemetry.a2a_frames WHERE side = 'server' AND vendor_code = 'V004'"
            ).fetchall()
        self.assertEqual([row[0] for row in frame], [413])

    def test_the_first_request_of_a_vendor_over_the_limit_answers_429_and_keeps_its_row(self) -> None:
        for _ in range(LIMIT):
            self.assertNotEqual(self.vendor_post("V005", VENDOR_TOKENS["V005"]).status_code, 429)
        over = self.vendor_post("V005", VENDOR_TOKENS["V005"])
        self.assertEqual(over.status_code, 429)
        self.assertTrue(1 <= int(over.headers["retry-after"]) <= 60)
        self.assertEqual(outcomes("vendor_ingress_requests", "vendor_code", "V005")[-1], "rate_limited")


if __name__ == "__main__":
    unittest.main()
