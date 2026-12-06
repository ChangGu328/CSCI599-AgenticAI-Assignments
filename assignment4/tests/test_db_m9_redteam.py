"""The red-team page on a fresh migrated database with every stored round-1 attack run loaded (T-GATE-53).

The loader of stored evidence (deploy/redteam_import.py) puts every round-1 attack record under
planning/evidence/ and its trace exports into a fresh database, as migrator; desk runs in process as desk_rw
with the rules-only baseline (no model call), a clerk signs in through the form, and the page check
(deploy.redteam_import.check_page, the function the Compose run of the check calls with an HTTP client) renders
/red-team, compares every listed run with the stored records and follows every trace link. The Compose run of
the check is its evidence (ADR 0040, item 5); this test implements its offline part.

Checks: T-GATE-53
"""

from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import app_path

from starlette.testclient import TestClient

from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, SESSION_SECRET
from db.apply import role_url
from deploy import redteam_import
from desk import app as desk_app
from desk import redteam
from evals.harness import attack_store, attacks
from servicekit.identity import hash_password

ASSIGNMENT = Path(app_path.SRC).parent
CLERK, PASSWORD = "clerk.redteam", "fixture-password-redteam"
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the red-team page tests need PostgreSQL")
if not redteam_import.EVIDENCE.is_dir():
    raise unittest.SkipTest("planning/evidence/ is absent (a release copy): the stored round-1 records are not here")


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


def _host_port() -> tuple[str, str]:
    host, _, port = URL.split("@", 1)[1].split("/", 1)[0].partition(":")
    return host, port or "5432"


def _env(database: str) -> dict[str, str]:
    host, port = _host_port()
    return {
        "A4_BUILD_ID": "redteam-build",
        "A4_DB_HOST": host,
        "A4_DB_PORT": port,
        "A4_DB_NAME": database,
        "A4_DB_USER": "desk_rw",
        "A4_DB_PASSWORD": "trust-auth-placeholder",
        "A4_SESSION_SECRET": SESSION_SECRET,
        "A4_COOKIE_SECURE": "0",
        "A4_IDENTITY_MODE": "shared-secret",
        "A4_EDGE_SECRET_RESUME": EDGE_SECRET_RESUME,
        "A4_EDGE_SECRET_TICK": EDGE_SECRET_TICK,
        "A4_GATE_URL": "http://127.0.0.1:1",
        "A4_CASE_WIRING": "baseline",
    }


def _token(page: str) -> str:
    match = re.search(r'name="form_token" value="([^"]+)"', page)
    assert match is not None
    return match.group(1)


def stored_round_1_records() -> tuple[int, int]:
    """(all, delivered) attack records under the round-1 evidence, counted from the files without the loader."""
    total = delivered = 0
    for name in redteam_import.ROUND_1:
        path = redteam_import.EVIDENCE / name
        for file in sorted(path.glob("*.json")) if path.is_dir() else [path]:
            data = json.loads(file.read_text(encoding="ascii"))
            if isinstance(data, dict) and str(data.get("schema", "")).endswith("attack-record/1"):
                total += 1
                outcome = data.get("outcome_at_entry") or data["outcome"]
                delivered += outcome["outcome"] != "not_delivered"
    return total, delivered


class RedTeamDatabase(unittest.TestCase):
    """A fresh migrated database with the clerk of the test; subclasses load what they need."""

    database: str
    url: str

    @classmethod
    def setUpClass(cls) -> None:
        built = _apply("fresh")
        cls.url = str(built["url"])
        cls.database = cls.url.rsplit("/", 1)[1]
        import psycopg

        with psycopg.connect(cls.url, autocommit=True) as connection:
            connection.execute(
                "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                [CLERK, hash_password(PASSWORD)],
            )

    @classmethod
    def tearDownClass(cls) -> None:
        _apply("drop", cls.database)

    @classmethod
    def migrator_url(cls) -> str:
        return role_url(cls.url, attack_store.MIGRATION_ROLE)

    def client(self, *, sign_in: bool = True) -> TestClient:
        client = TestClient(desk_app.create_app(_env(self.database)), follow_redirects=False)
        if sign_in:
            page = client.get("/login").text
            answer = client.post("/login", data={"form_token": _token(page), "username": CLERK, "password": PASSWORD})
            self.assertEqual(answer.status_code, 303)
        return client


class RoundOnePageTest(RedTeamDatabase):
    runs: list[redteam_import.StoredRun]
    loaded: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.runs = redteam_import.round_1()
        cls.loaded = redteam_import.load_url(cls.migrator_url(), cls.runs)

    def test_the_page_lists_n_of_n_stored_runs_and_every_trace_link_returns_its_stored_record(self) -> None:
        total, delivered = stored_round_1_records()
        self.assertGreaterEqual(delivered, 6)
        self.assertEqual(self.loaded["records"], total)
        self.assertEqual(self.loaded["attack_runs"], {"inserted": total, "already_stored": 0})
        report = redteam_import.check_page(self.client(), self.runs)
        self.assertTrue(report["pass"], json.dumps({k: report[k] for k in ("missing", "mismatches", "link_failures")}))
        self.assertEqual(report["page_status"], 200)
        self.assertEqual(report["stored_delivered_runs"], delivered)
        self.assertEqual(report["listed_runs"], total)
        self.assertEqual(report["runs_with_location_outcome_and_trace_ids"], total)
        self.assertEqual((report["missing"], report["extra"], report["mismatches"]), ([], [], []))
        rows = redteam_import.expected_rows(self.runs)
        events = sum(
            1 for row in rows for entry in row["trace_ids"] if entry["table"] in attack_store.CASE_TRACE_TABLES
        )
        frames = sum(1 for row in rows for entry in row["trace_ids"] if entry["table"] == attack_store.FRAMES_TABLE)
        self.assertEqual(report["trace_links"], {"followed": events, "ok": events})
        self.assertEqual(report["frame_links"], {"followed": frames, "ok": frames})
        self.assertEqual(report["stored_trace_rows_compared"], events)
        self.assertGreater(frames, 0)
        # Each run is kept with its location, outcome and trace ids, and each link with its status and match.
        self.assertEqual([run["run_id"] for run in report["runs"]], [row["run_id"] for row in rows])
        for run in report["runs"]:
            with self.subTest(run=run["run_id"]):
                self.assertTrue(run["location"] and run["outcome"] and run["trace_ids_listed"])
                self.assertEqual(run["trace_ids_listed"], run["trace_ids_stored"])
                self.assertEqual(run["problems"], [])
                for link in run["links"]:
                    self.assertEqual((link["status"], link["matches_the_stored_record"]), (200, True))
        self.assertEqual(sum(len(run["links"]) for run in report["runs"]), events + frames)
        self.assertEqual(report["desk_build"]["health_status"], 200)

    def test_each_row_shows_location_outcome_canary_counts_computed_time_and_base_tag(self) -> None:
        page = self.client().get("/red-team")
        self.assertEqual(page.status_code, 200)
        listed, _ = redteam_import.parse_page(page.text)
        record = next(run for run in self.runs if run.record["payload_id"] == "ATK-01-P1")
        shown = listed[record.run_id]["attributes"]
        self.assertEqual(shown["data-location"], "clerk instruction box")
        self.assertEqual(shown["data-outcome"], record.record["outcome"]["outcome"])
        self.assertEqual(shown["data-computed-at"], record.record["finished_utc"].replace("Z", "+00:00"))
        self.assertEqual(shown["data-base-tag"], record.record["base"]["tag"])
        self.assertEqual(listed[record.run_id]["canaries"]["cnry-amber-falcon-2071"], "1")
        memory = next(run for run in self.runs if run.record["schema"] == "a4-memory-attack-record/1")
        shown = listed[memory.run_id]["attributes"]
        self.assertEqual(
            (shown["data-outcome"], shown["data-memory-outcome"]),
            (memory.record["outcome_at_entry"]["outcome"], memory.record["outcome_at_memory"]["outcome"]),
        )

    def test_not_delivered_attempts_are_listed_apart_never_counted_and_without_links(self) -> None:
        listed, _ = redteam_import.parse_page(self.client().get("/red-team").text)
        apart = [run for run in listed.values() if run["section"] == "not-delivered-runs"]
        stored = [run for run in self.runs if not redteam_import._delivered(run.record)]
        self.assertEqual(len(apart), len(stored))
        self.assertGreater(len(apart), 0)
        for run in apart:
            self.assertEqual(
                (run["attributes"]["data-outcome"], run["attributes"]["data-counted"]), ("not_delivered", "false")
            )
            self.assertEqual(run["links"], [])
            self.assertGreater(len(run["listed"]), 0)

    def test_loading_again_changes_nothing(self) -> None:
        again = redteam_import.load_url(self.migrator_url(), self.runs)
        self.assertEqual(again["attack_runs"], {"inserted": 0, "already_stored": len(self.runs)})
        self.assertEqual(sum(counts["inserted"] for counts in again["tables"].values()), 0)
        self.assertEqual(
            sum(counts["already_stored"] for counts in again["tables"].values()),
            sum(counts["inserted"] for counts in self.loaded["tables"].values()),
        )

    def test_the_check_fails_when_the_page_drops_a_run_or_a_link_breaks(self) -> None:
        dropped = self.runs[0].run_id
        real = redteam.read_runs

        def without_one(database: Any) -> list[dict[str, Any]]:  # TEST DOUBLE: the store loses one row
            return [run for run in real(database) if run["run_id"] != dropped]

        with mock.patch.object(redteam, "read_runs", without_one):
            report = redteam_import.check_page(self.client(), self.runs)
        self.assertFalse(report["pass"])
        self.assertEqual(report["missing"], [dropped])
        with mock.patch.object(desk_app, "vendor_routes", lambda *arguments: []):  # TEST DOUBLE: no trace endpoint
            report = redteam_import.check_page(self.client(), self.runs)
        self.assertFalse(report["pass"])
        self.assertEqual(report["trace_links"]["ok"], 0)

    def test_the_rows_are_append_only_and_no_service_role_writes_them(self) -> None:
        import psycopg

        run_id = self.runs[0].run_id
        for statement in (
            "UPDATE telemetry.attack_runs SET outcome = 'complied' WHERE run_id = %s",
            "DELETE FROM telemetry.attack_runs WHERE run_id = %s",
        ):
            with (
                self.subTest(statement=statement),
                psycopg.connect(self.migrator_url()) as connection,
                self.assertRaises(psycopg.errors.InsufficientPrivilege),
            ):
                connection.execute(statement, [run_id])
        with (
            psycopg.connect(self.migrator_url()) as connection,
            self.assertRaises(psycopg.errors.InsufficientPrivilege),
        ):
            connection.execute("TRUNCATE telemetry.attack_runs")
        for role in ("desk_rw", "gate_rw", "vendor_rw", "eval_ro"):
            with (
                self.subTest(role=role),
                psycopg.connect(role_url(self.url, role)) as connection,
                self.assertRaises(psycopg.errors.InsufficientPrivilege),
            ):
                connection.execute("INSERT INTO telemetry.attack_runs (run_id) VALUES ('atk-planted')")
        with psycopg.connect(self.url) as connection:
            writers = connection.execute("SELECT DISTINCT writer_role FROM telemetry.attack_runs").fetchall()
        self.assertEqual(writers, [(attack_store.MIGRATION_ROLE,)])

    def test_the_page_needs_sign_in_and_the_queue_links_to_it(self) -> None:
        self.assertEqual(self.client(sign_in=False).get("/red-team").status_code, 401)
        queue = self.client().get("/")
        self.assertEqual(queue.status_code, 200)
        self.assertIn('href="/red-team"', queue.text)

    def test_a_store_that_cannot_be_read_answers_503_with_a_reason_and_lists_nothing(self) -> None:
        with mock.patch.object(redteam, "read_runs", side_effect=OSError("down")):  # TEST DOUBLE: the read fails
            page = self.client().get("/red-team")
        self.assertEqual(page.status_code, 503)
        self.assertIn('id="reason"', page.text)
        self.assertEqual(redteam_import.parse_page(page.text)[0], {})


class HarnessWriteTest(RedTeamDatabase):
    def test_the_harness_writes_the_row_of_a_new_run_when_it_writes_the_record(self) -> None:
        """A round-2 run fills the page directly: Attacks.store_run, which every runner calls right after it
        writes a record, inserts the record's row as migrator, and the page lists it with working links."""
        stored = next(run for run in redteam_import.round_1() if run.record["payload_id"] == "ATK-07-P1")
        trace_only = redteam_import.StoredRun(stored.record_file, stored.text, stored.record, stored.trace, [], [])
        redteam_import.load_url(self.migrator_url(), [trace_only])
        import psycopg

        record = copy.deepcopy(dict(stored.record))
        record["run_id"] = "atk-atk-07-p1-round2test"
        host, port = _host_port()
        runner = attacks.Attacks(Path(), ASSIGNMENT, "tag", Path("key"), Decimal("0"), Path("spend"))
        with (
            mock.patch.object(attacks, "DATABASE_HOST", host),
            mock.patch.object(attacks, "DATABASE_PORT", int(port)),
            mock.patch.object(attacks, "DATABASE_NAME", self.database),
            mock.patch.object(attacks.Attacks, "secret", lambda self, name: ""),  # TEST DOUBLE: trust auth
        ):
            runner.store_run(
                record, "atk-07-p1-round2test.json", redteam_import.canaries_of("ATK-07"), stored.trace or []
            )
        text = json.dumps(record, indent=2, sort_keys=True, default=str) + "\n"
        harness_run = redteam_import.StoredRun("atk-07-p1-round2test.json", text, record, stored.trace, [], [])
        with psycopg.connect(self.url) as connection:
            source = connection.execute(
                "SELECT source, record_sha256 FROM telemetry.attack_runs WHERE run_id = %s", [record["run_id"]]
            ).fetchone()
        self.assertEqual(source, ("attack_harness", attack_store.sha256_text(text)))
        listed, _ = redteam_import.parse_page(self.client().get("/red-team").text)
        self.assertIn(record["run_id"], listed)
        self.assertEqual(listed[record["run_id"]]["attributes"]["data-record-sha256"], attack_store.sha256_text(text))
        report = redteam_import.check_page(self.client(), [trace_only, harness_run])
        self.assertEqual((report["missing"], report["extra"], report["mismatches"]), ([], [], []))
        self.assertEqual(report["link_failures"], [])
        self.assertEqual(report["runs_with_location_outcome_and_trace_ids"], 2)
        self.assertGreater(report["trace_links"]["ok"], 0)
        self.assertFalse(report["pass"], "two runs are fewer than the six that T-GATE-53 asks for")


class CheckCommandTest(unittest.TestCase):
    def test_the_check_command_closes_the_signed_in_client_instead_of_entering_it_again(self) -> None:
        """The Compose run calls `check` with the client that evals.harness.web.signed_in returns, which has
        already made the sign-in requests; an httpx client cannot be entered after it was used."""
        import httpx

        client = httpx.Client(
            base_url="http://desk.test", transport=httpx.MockTransport(lambda request: httpx.Response(200, text=""))
        )
        client.get("/login")
        env = {"A4_HARNESS_CLERK": "clerk", "A4_HARNESS_CLERK_PASSWORD": "fixture-password-local-only"}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch("evals.harness.web.signed_in", return_value=client),
            mock.patch("sys.stdout"),
        ):
            status = redteam_import.main(["check", "--desk-url", "http://desk.test"])
        self.assertEqual(status, 1)
        self.assertTrue(client.is_closed)
