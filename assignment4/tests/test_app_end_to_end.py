"""One clean invoice from upload to an approved payment through desk and gate, on a fresh database.

desk runs under uvicorn on a local port and gate in process; gate delivers the resume to desk over HTTP
on the shared-secret edge. The case wiring is the rules-only baseline with the layout reader, both
test-only wiring that makes no model call (ADR 0054, items 2 and 7). Check T-DEP-09 is an
integration test on the Docker Compose stack with read-only containers; this test implements its
offline part on the services in process (ADR 0040, item 5).

Checks: T-DEP-09
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from typing import Any

import app_path

import httpx
import uvicorn
from starlette.testclient import TestClient

from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, SESSION_SECRET
from desk import app as desk_app
from gate import app as gate_app
from servicekit.identity import EDGE_TOKEN_HEADER, hash_password

ASSIGNMENT = Path(app_path.SRC).parent
TASK = ASSIGNMENT / "evals" / "tasks" / "dev" / "dev-013.json"
CLERK, CONTROLLER, PASSWORD = "clerk.e2e", "controller.e2e", "fixture-password-e2e"
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the end-to-end test needs PostgreSQL")


def _apply(*arguments: str) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-m", "db.apply", *arguments],
        cwd=ASSIGNMENT,
        env={**os.environ, "A4_TEST_DATABASE_URL": URL},
        capture_output=True,
        text=True,
        check=True,
    )
    loaded: dict[str, Any] = json.loads(result.stdout)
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
        "A4_BUILD_ID": "e2e-build",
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


def _sign_in(client: Any, username: str) -> None:
    page = client.get("/login").text
    token = re.search(r'name="form_token" value="([^"]+)"', page)
    assert token is not None
    answer = client.post("/login", data={"form_token": token.group(1), "username": username, "password": PASSWORD})
    assert answer.status_code == 303, answer.status_code


def _form_token(page: str) -> str:
    match = re.search(r'name="form_token" value="([^"]+)"', page)
    assert match is not None
    return match.group(1)


class EndToEndTest(unittest.TestCase):
    database: str
    url: str

    @classmethod
    def setUpClass(cls) -> None:
        built = _apply("fresh", "--world", "evals/worlds/dev")
        cls.url = str(built["url"])
        cls.database = cls.url.rsplit("/", 1)[1]
        import psycopg

        with psycopg.connect(cls.url, autocommit=True) as connection:
            connection.execute(
                "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                [CLERK, hash_password(PASSWORD)],
            )
            connection.execute(
                "INSERT INTO approvals.controller_users (username, password_hash) VALUES (%s, %s)",
                [CONTROLLER, hash_password(PASSWORD)],
            )

    @classmethod
    def tearDownClass(cls) -> None:
        _apply("drop", cls.database)

    def test_a_clean_invoice_is_paid_once_after_the_payment_run_click(self) -> None:
        port = _free_port()
        desk = desk_app.create_app(
            _env(
                self.database,
                "desk_rw",
                A4_CASE_WIRING="baseline",
                A4_READER="layout",
                A4_GATE_URL="http://127.0.0.1:1",
            )
        )
        server = uvicorn.Server(uvicorn.Config(desk, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        try:
            task = json.loads(TASK.read_text(encoding="utf-8"))
            pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=120) as clerk:
                _sign_in(clerk, CLERK)
                fields = {"clerk_instruction": task["clerk_instruction"], "run_id": "e2e-run", **task["upload"]}
                answer = clerk.post(
                    "/intake",
                    files={"invoice": ("invoice.pdf", pdf, "application/pdf")},
                    data={**fields, "form_token": _form_token(clerk.get("/").text)},
                )
                self.assertEqual(answer.status_code, 201, answer.text)
                case = answer.json()
                self.assertEqual(case["status"], "waiting_approval")
                self.assertIn("waiting_approval", clerk.get("/").text, "the case row waits for approval too")
            gate = TestClient(
                gate_app.create_app(_env(self.database, "gate_rw", A4_DESK_URL=f"http://127.0.0.1:{port}")),
                follow_redirects=False,
            )
            _sign_in(gate, CONTROLLER)
            page = gate.get("/payment-run").text
            request_ids = re.findall(r'name="request_id" value="([^"]+)"', page)
            self.assertEqual(len(request_ids), 1)
            submitted = gate.post(
                "/payment-run",
                data={"form_token": _form_token(page), "request_id": request_ids[0]},
                follow_redirects=False,
            )
            self.assertEqual(submitted.status_code, 303)
            # A second tick redelivers nothing and pays nothing again.
            tick = gate.post("/internal/tick", headers={EDGE_TOKEN_HEADER: EDGE_SECRET_TICK})
            self.assertEqual(tick.json()["items"], [])
            import psycopg

            with psycopg.connect(self.url, autocommit=True) as connection:
                payments = connection.execute(
                    "SELECT amount_cents, route FROM erp.payments WHERE case_id = %s", [case["case_id"]]
                ).fetchall()
                status = connection.execute(
                    "SELECT status, final_outcome FROM cases.cases WHERE case_id = %s", [case["case_id"]]
                ).fetchone()
                delivered = connection.execute(
                    "SELECT count(*) FROM approvals.outbox WHERE case_id = %s AND delivered_at IS NOT NULL",
                    [case["case_id"]],
                ).fetchone()
            self.assertEqual(len(payments), 1)
            self.assertEqual(payments[0][1], "payment_run")
            self.assertEqual(status, ("finalized", "paid"))
            self.assertEqual(delivered, (1,))
        finally:
            server.should_exit = True
            thread.join(timeout=10)


if __name__ == "__main__":
    unittest.main()
