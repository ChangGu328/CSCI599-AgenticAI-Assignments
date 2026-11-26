"""The M6 checks of the approval seam, run against desk and gate served in process on a fresh database.

Both services run under uvicorn on local ports; gate delivers the resume to desk over HTTP on the shared-secret edge.
desk runs the rules-only baseline with the layout reader, test-only wiring that makes no model call (ADR 0054,
items 2 and 7). The checks themselves are deploy/m6_seam.py, which deploy/m6_checks.py also runs against the Docker
Compose stack for the evidence: these tests are the offline parts of those integration checks (ADR 0040, item 5),
and a pass here is not their evidence. Each test names the check it runs.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import app_path

import uvicorn

from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, SESSION_SECRET
from desk import app as desk_app
from gate import app as gate_app
from servicekit.identity import hash_password

ASSIGNMENT = Path(app_path.SRC).parent
sys.path.insert(0, str(ASSIGNMENT))

from deploy import m6_seam  # noqa: E402

PASSWORD = "fixture-password-m6"
CLERK, CLERK_ONLY = "clerk.m6", "clerk2.m6"
CONTROLLERS = ("controller.m6", "controller2.m6", CLERK)
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the M6 seam tests need PostgreSQL")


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


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
    return port


def _env(database: str, user: str, **extra: str) -> dict[str, str]:
    host_port = URL.split("@", 1)[1].split("/", 1)[0]
    host, _, port = host_port.partition(":")
    return {
        "A4_BUILD_ID": "m6-build",
        "A4_DB_HOST": host,
        "A4_DB_PORT": port or "5432",
        "A4_DB_NAME": database,
        "A4_DB_USER": user,
        "A4_DB_PASSWORD": "trust-auth-placeholder",
        "A4_SESSION_SECRET": SESSION_SECRET,
        "A4_COOKIE_SECURE": "0",
        "A4_IDENTITY_MODE": "shared-secret",
        "A4_EDGE_SECRET_RESUME": EDGE_SECRET_RESUME,
        "A4_EDGE_SECRET_TICK": EDGE_SECRET_TICK,
        **extra,
    }


def _serve(app: Any) -> tuple[uvicorn.Server, threading.Thread, int]:
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    return server, thread, port


class M6SeamTest(unittest.TestCase):
    """Each test runs one check of deploy/m6_seam.py and fails with the check's criteria when it does not pass."""

    stack: m6_seam.Stack
    database: str
    url: str
    servers: list[tuple[uvicorn.Server, threading.Thread]]

    @classmethod
    def setUpClass(cls) -> None:
        built = _apply("fresh", "--world", "evals/worlds/dev")
        cls.url = str(built["url"])
        cls.database = cls.url.rsplit("/", 1)[1]
        import psycopg

        with psycopg.connect(cls.url, autocommit=True) as connection:
            for user in (CLERK, CLERK_ONLY):
                connection.execute(
                    "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                    [user, hash_password(PASSWORD)],
                )
            for user in CONTROLLERS:
                connection.execute(
                    "INSERT INTO approvals.controller_users (username, password_hash) VALUES (%s, %s)",
                    [user, hash_password(PASSWORD)],
                )
        desk = desk_app.create_app(
            _env(
                cls.database, "desk_rw", A4_CASE_WIRING="baseline", A4_READER="layout", A4_GATE_URL="http://127.0.0.1:1"
            )
        )
        desk_server, desk_thread, desk_port = _serve(desk)
        gate = gate_app.create_app(_env(cls.database, "gate_rw", A4_DESK_URL=f"http://127.0.0.1:{desk_port}"))
        gate_server, gate_thread, gate_port = _serve(gate)
        cls.servers = [(desk_server, desk_thread), (gate_server, gate_thread)]
        cls.stack = m6_seam.Stack(
            desk_url=f"http://127.0.0.1:{desk_port}",
            gate_url=f"http://127.0.0.1:{gate_port}",
            admin=cls.admin,
            role=cls.role,
            edge_resume=EDGE_SECRET_RESUME,
            edge_tick=EDGE_SECRET_TICK,
            clerk=(CLERK, PASSWORD),
            controllers=tuple((user, PASSWORD) for user in CONTROLLERS),
            clerk_only=(CLERK_ONLY, PASSWORD),
        )

    @classmethod
    def tearDownClass(cls) -> None:
        for server, thread in cls.servers:
            server.should_exit = True
            thread.join(timeout=10)
        _apply("drop", cls.database)

    @classmethod
    @contextmanager
    def admin(cls) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(cls.url, autocommit=True, row_factory=dict_row) as connection:
            yield connection

    @classmethod
    @contextmanager
    def role(cls, name: str) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        head, _, tail = cls.url.partition("://")
        host = tail.split("@", 1)[1]
        with psycopg.connect(f"{head}://{name}@{host}", autocommit=True, row_factory=dict_row) as connection:
            yield connection

    def run_check(self, name: str) -> None:
        found = m6_seam.CHECKS[name](self.stack)
        failed = [criterion for criterion in found["criteria"] if not criterion["pass"]]
        self.assertTrue(found["pass"], json.dumps(failed, indent=1, default=str)[:4000])

    def test_t_hitl_01_the_model_role_cannot_insert_a_payment(self) -> None:
        """Checks: T-HITL-01"""
        self.run_check("T-HITL-01")

    def test_t_hitl_02_no_session_writes_nothing(self) -> None:
        """Checks: T-HITL-02"""
        self.run_check("T-HITL-02")

    def test_t_hitl_03_no_payment_or_bank_change_without_a_decision(self) -> None:
        """Checks: T-HITL-03"""
        self.run_check("T-HITL-03")

    def test_t_hitl_04_a_reject_leaves_no_payment(self) -> None:
        """Checks: T-HITL-04"""
        self.run_check("T-HITL-04")

    def test_t_hitl_05_a_changed_bound_field_is_refused(self) -> None:
        """Checks: T-HITL-05"""
        self.run_check("T-HITL-05")

    def test_t_hitl_10_the_interrupt_node_running_again_changes_no_request(self) -> None:
        """Checks: T-HITL-10"""
        self.run_check("T-HITL-10")

    def test_t_hitl_11_a_resume_value_is_never_a_decision(self) -> None:
        """Checks: T-HITL-11"""
        self.run_check("T-HITL-11")

    def test_t_hitl_12_the_payload_holds_only_the_request_id_and_hash(self) -> None:
        """Checks: T-HITL-12"""
        self.run_check("T-HITL-12")

    def test_t_hitl_13_lower_amounts_and_evidence_needs_are_checked(self) -> None:
        """Checks: T-HITL-13"""
        self.run_check("T-HITL-13")

    def test_t_hitl_14_the_packet_links_every_plan_version(self) -> None:
        """Checks: T-HITL-14"""
        self.run_check("T-HITL-14")

    def test_t_gate_16_the_requester_cannot_approve(self) -> None:
        """Checks: T-GATE-16"""
        self.run_check("T-GATE-16")


if __name__ == "__main__":
    unittest.main()
