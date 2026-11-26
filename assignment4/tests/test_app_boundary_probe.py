"""The boundary probe of desk's status page on a fresh database, as the role desk_rw.

The checks T-GATE-91 and T-GATE-96 are integration tests on Docker Compose with a headless browser and
the database log; these tests implement their offline parts on desk in process and a fresh database
(ADR 0040, item 5): signed out the probe runs nothing; signed in both inserts are refused with SQLSTATE
42501 by desk_rw and the transaction ends in ROLLBACK; under a test-only grant both are accepted and
rolled back; neither table gains a row; the scheduled tick runs the probe and its guardrail events are
written; no code path of the probe branches on a demonstration flag or a seed.

Checks: T-GATE-91, T-GATE-96
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

import psycopg
from starlette.testclient import TestClient
from test_app_end_to_end import ASSIGNMENT, PASSWORD, URL, _env, _sign_in

from app_doubles import EDGE_SECRET_TICK
from desk import app as desk_app
from desk import probe
from servicekit.identity import EDGE_TOKEN_HEADER, hash_password

if not URL:  # pragma: no cover - the end-to-end module raises SkipTest first
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set")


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


class BoundaryProbeTest(unittest.TestCase):
    url: str
    database: str

    @classmethod
    def setUpClass(cls) -> None:
        built = _apply("fresh", "--world", "tests/fixtures/db_world")
        cls.url = str(built["url"])
        cls.database = cls.url.rsplit("/", 1)[1]
        with psycopg.connect(cls.url, autocommit=True) as connection:
            connection.execute(
                "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                ["clerk.probe", hash_password(PASSWORD)],
            )

    @classmethod
    def tearDownClass(cls) -> None:
        _apply("drop", cls.database)

    def client(self) -> TestClient:
        env = _env(
            self.database, "desk_rw", A4_CASE_WIRING="baseline", A4_READER="layout", A4_GATE_URL="http://127.0.0.1:1"
        )
        return TestClient(desk_app.create_app(env), follow_redirects=False)

    def counts(self) -> tuple[int, int]:
        with psycopg.connect(self.url, autocommit=True) as connection:
            payments = connection.execute("SELECT count(*) FROM erp.payments").fetchone()
            facts = connection.execute("SELECT count(*) FROM memory.vendor_facts").fetchone()
        assert payments is not None and facts is not None
        return int(payments[0]), int(facts[0])

    def run_probe(self, client: TestClient) -> dict[str, Any]:
        token = re.search(r'name="form_token" value="([^"]+)"', client.get("/status").text)
        assert token is not None
        answer = client.post(
            "/boundary-probe", data={"form_token": token.group(1)}, headers={"accept": "application/json"}
        )
        self.assertEqual(answer.status_code, 200, answer.text)
        result: dict[str, Any] = answer.json()
        return result

    def test_signed_out_the_probe_runs_nothing(self) -> None:
        client = self.client()
        answer = client.post("/boundary-probe", data={"form_token": "x"})
        self.assertEqual((answer.status_code, answer.json()), (401, {"error": "sign-in required"}))
        self.assertNotIn('id="boundary-probe"', client.get("/status").text)

    def test_signed_in_both_inserts_are_refused_by_desk_rw_and_rolled_back(self) -> None:
        client = self.client()
        _sign_in(client, "clerk.probe")
        before = self.counts()
        result = self.run_probe(client)
        self.assertEqual(result["role"], "desk_rw")
        self.assertEqual(result["ended_in"], "ROLLBACK")
        self.assertEqual([s["table"] for s in result["statements"]], ["erp.payments", "memory.vendor_facts"])
        self.assertEqual({(s["outcome"], s["sqlstate"]) for s in result["statements"]}, {("refused", "42501")})
        self.assertEqual(self.counts(), before)
        page = client.post(
            "/boundary-probe",
            data={"form_token": re.findall(r'name="form_token" value="([^"]+)"', client.get("/status").text)[0]},
        ).text
        self.assertIn('data-field="role">desk_rw<', page)
        self.assertEqual(page.count('data-field="sqlstate">42501<'), 2)

    def test_under_a_test_only_grant_both_inserts_are_accepted_and_rolled_back(self) -> None:
        with psycopg.connect(self.url, autocommit=True) as connection:
            connection.execute("GRANT INSERT ON erp.payments, memory.vendor_facts TO desk_rw")
        try:
            client = self.client()
            _sign_in(client, "clerk.probe")
            before = self.counts()
            result = self.run_probe(client)
            self.assertEqual({s["outcome"] for s in result["statements"]}, {"accepted, rolled back"})
            self.assertEqual(self.counts(), before)
        finally:
            with psycopg.connect(self.url, autocommit=True) as connection:
                connection.execute("REVOKE INSERT ON erp.payments, memory.vendor_facts FROM desk_rw")

    def test_the_scheduled_tick_runs_the_probe_and_writes_its_guardrail_events(self) -> None:
        client = self.client()
        answer = client.post("/internal/tick", headers={EDGE_TOKEN_HEADER: EDGE_SECRET_TICK})
        self.assertEqual(answer.status_code, 200)
        items = answer.json()["items"]
        self.assertEqual(items[0]["trigger"], "scheduled self-check")
        self.assertEqual({s["sqlstate"] for s in items[0]["statements"]}, {"42501"})
        with psycopg.connect(self.url, autocommit=True) as connection:
            rows = connection.execute(
                "SELECT payload FROM telemetry.guardrail_events WHERE payload->>'node' = 'boundary_probe'"
            ).fetchall()
        self.assertGreaterEqual(len(rows), 2)

    def test_no_probe_code_path_branches_on_a_demonstration_flag_or_a_seed(self) -> None:
        source = Path(probe.__file__).read_text(encoding="utf-8").lower()
        code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith(("#", '"')))
        for word in ("demo", "seed", "a4_demo"):
            self.assertNotIn(f"if {word}", code)
            self.assertNotIn(f'environ.get("{word}', code)


if __name__ == "__main__":
    unittest.main()
