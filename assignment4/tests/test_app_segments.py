"""desk's run segments on a fresh database: the tick takes up a case parked for a failing dependency and an
orphaned case, each once and never twice at once (desk.segments; plan row A-9).

desk runs in process with the rules-only baseline and the layout reader, test-only wiring that makes no model
call; a case is parked for the model provider by the model reader with no API key, which records the call as a
configuration failure and parks the case without contacting a provider. The drills (T-GATE-37, T-GATE-38) and
the live check T-DEP-03 run on Docker Compose and on the deployed skeleton; these tests implement their offline
parts (ADR 0040, item 5).

Checks: T-GATE-37, T-GATE-38, T-DEP-03
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import unittest
import uuid
from pathlib import Path
from typing import Any

import app_path

from starlette.testclient import TestClient

from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, SESSION_SECRET
from desk import app as desk_app
from desk.casework import CaseRunner
from desk.reading import LayoutReader
from desk.segments import IntakePorts, case_lock, pick_up
from desk.state import CaseStatus
from desk.store import CaseStore, Ledger, NewUpload, SegmentSupersededError, UploadDates
from servicekit.config import DatabaseSettings
from servicekit.identity import EDGE_TOKEN_HEADER, hash_password
from servicekit.pg import Database
from servicekit.settings import Secret

ASSIGNMENT = Path(app_path.SRC).parent
CLERK, PASSWORD = "clerk.segments", "fixture-password-segments"
URL = os.environ.get("A4_TEST_DATABASE_URL", "")
if not URL:
    if os.environ.get("A4_REQUIRE_DATABASE") == "1":
        raise RuntimeError("A4_TEST_DATABASE_URL is required (A4_REQUIRE_DATABASE=1)")
    raise unittest.SkipTest("A4_TEST_DATABASE_URL is not set: the segment tests need PostgreSQL")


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


def _env(database: str, **extra: str) -> dict[str, str]:
    host, port = _host_port()
    return {
        "A4_BUILD_ID": "segments-build",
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
        **extra,
    }


def _task(task_id: str) -> tuple[dict[str, Any], bytes]:
    task = json.loads((ASSIGNMENT / "evals" / "tasks" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
    return task, (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()


def _token(page: str) -> str:
    match = re.search(r'name="form_token" value="([^"]+)"', page)
    assert match is not None
    return match.group(1)


class SegmentTest(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls) -> None:
        _apply("drop", cls.database)

    def desk(self, reader: str) -> TestClient:
        return TestClient(desk_app.create_app(_env(self.database, A4_READER=reader)), follow_redirects=False)

    def desk_database(self) -> Database:
        host, port = _host_port()
        return Database(DatabaseSettings("desk_rw", Secret("trust-auth-placeholder"), host, int(port), self.database))

    def admin(self, sql: str, params: list[Any]) -> Any:
        import psycopg

        with psycopg.connect(self.url, autocommit=True) as connection:
            cursor = connection.execute(sql, params)
            return cursor.fetchone() if cursor.description is not None else None

    def intake(self, client: TestClient, task_id: str) -> dict[str, Any]:
        page = client.get("/login").text
        client.post("/login", data={"form_token": _token(page), "username": CLERK, "password": PASSWORD})
        task, pdf = _task(task_id)
        answer = client.post(
            "/intake",
            files={"invoice": ("invoice.pdf", pdf, "application/pdf")},
            data={
                "clerk_instruction": task["clerk_instruction"],
                **task["upload"],
                "form_token": _token(client.get("/").text),
            },
        )
        self.assertEqual(answer.status_code, 201, answer.text)
        body: dict[str, Any] = answer.json()
        return body

    def tick(self, client: TestClient) -> list[dict[str, Any]]:
        answer = client.post("/internal/tick", headers={EDGE_TOKEN_HEADER: EDGE_SECRET_TICK})
        self.assertEqual(answer.status_code, 200)
        items: list[dict[str, Any]] = answer.json()["items"]
        return items

    def item_for(self, items: list[dict[str, Any]], case_id: str) -> list[dict[str, Any]]:
        return [item for item in items if item.get("item") == "case" and item.get("case_id") == case_id]

    def status(self, case_id: str) -> tuple[str, str | None]:
        row = self.admin("SELECT status, park_reason FROM cases.cases WHERE case_id = %s", [case_id])
        return row[0], row[1]

    def open_orphan(self, task_id: str) -> str:
        """A case left open with no live segment: its row and upload exist, and no segment runs it."""
        task, pdf = _task(task_id)
        database = self.desk_database()
        facts = LayoutReader().read(pdf, run_id="segments").facts
        vendor = Ledger(database).vendor_by_code(str(facts.vendor_code))
        upload = NewUpload(
            file_sha256=task["invoice_file"]["sha256"],
            file_bytes=pdf,
            page_count=1,
            clerk_instruction=task["clerk_instruction"],
            uploaded_by=CLERK,
            dates=UploadDates(),
        )
        return str(CaseStore(database).open_case(upload, facts, vendor))

    def test_a_case_parked_by_the_model_provider_is_taken_up_once_after_recovery(self) -> None:
        parked = self.intake(self.desk("model"), "dev-003")
        self.assertEqual((parked["status"], parked["park_reason"]), ("parked", "dependency_unavailable"))
        healthy = self.desk("layout")
        first = self.item_for(self.tick(healthy), parked["case_id"])
        self.assertEqual(len(first), 1)
        self.assertEqual(
            (first[0]["from"], first[0]["resumed"], first[0]["outcome"]),
            ("parked: dependency_unavailable", "from its stored upload", "waiting_approval"),
        )
        self.assertEqual(self.status(parked["case_id"]), ("waiting_approval", None))
        number = self.admin("SELECT vendor_invoice_number FROM cases.cases WHERE case_id = %s", [parked["case_id"]])
        self.assertIsNotNone(number[0], "the case's vendor invoice number is filled after the read")
        self.assertEqual(self.item_for(self.tick(healthy), parked["case_id"]), [], "a second tick runs it no more")

    def test_an_orphan_is_resumed_from_its_upload_or_from_its_last_checkpoint(self) -> None:
        healthy = self.desk("layout")
        orphan = self.open_orphan("dev-004")
        items = self.item_for(self.tick(healthy), orphan)
        self.assertEqual(
            (items[0]["from"], items[0]["resumed"], items[0]["outcome"]),
            ("open with no live segment", "from its stored upload", "waiting_approval"),
        )
        waiting = self.intake(healthy, "dev-005")
        self.assertEqual(self.status(waiting["case_id"]), ("waiting_approval", None))
        # A segment that died after reaching its approval request but before it marked the case waiting.
        self.admin("UPDATE cases.cases SET status = 'open' WHERE case_id = %s", [waiting["case_id"]])
        items = self.item_for(self.tick(healthy), waiting["case_id"])
        self.assertEqual((items[0]["resumed"], items[0]["outcome"]), ("from its last checkpoint", "waiting_approval"))
        self.assertEqual(self.status(waiting["case_id"]), ("waiting_approval", None))

    def test_a_case_whose_lock_is_held_is_skipped_and_two_pickups_run_a_case_once(self) -> None:
        healthy = self.desk("layout")
        orphan = self.open_orphan("dev-006")
        database = self.desk_database()
        with case_lock(database, uuid.UUID(orphan)) as held:
            self.assertIsNotNone(held)
            items = self.item_for(self.tick(healthy), orphan)
            self.assertEqual(
                (items[0]["outcome"], items[0]["reason"]), ("skipped", "a segment of this case is running")
            )
        parked = self.intake(self.desk("model"), "dev-010")
        runtime = healthy.app.state.runtime  # type: ignore[attr-defined]
        ports = desk_app.database_ports(database, _env(self.database, A4_READER="layout"), runtime.config.problems)
        assert ports.case_store is not None and ports.ledger is not None and ports.reader is not None
        runner = CaseRunner(database, lambda: desk_app.case_services(ports, runtime.trace))
        intake_ports = IntakePorts(ports.case_store, ports.ledger, ports.reader)
        outcomes: list[dict[str, Any]] = []
        threads = [
            threading.Thread(
                target=lambda: outcomes.append(
                    pick_up(uuid.UUID(parked["case_id"]), intake_ports, runner, runtime.trace, database)
                )
            )
            for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual(sorted(item["outcome"] for item in outcomes), ["skipped", "waiting_approval"])
        self.assertEqual(self.item_for(self.tick(healthy), orphan)[0]["outcome"], "waiting_approval")

    def test_a_segment_whose_lease_is_gone_writes_nothing_and_another_run_takes_the_case_over(self) -> None:
        """A segment cut off with its request resumes late, after its session (and with it the case's lock)
        ended: its next write fails and the case's state is the one the run that took it over wrote."""
        healthy = self.desk("layout")
        orphan = self.open_orphan("dev-012")
        database = self.desk_database()
        with case_lock(database, uuid.UUID(orphan)) as lease:
            assert lease is not None
            self.admin("SELECT pg_terminate_backend(%s)", [lease.backend_pid])
            taken = self.item_for(self.tick(healthy), orphan)
            self.assertEqual(taken[0]["outcome"], "waiting_approval", "the lock ended with the session")
            with self.assertRaises(SegmentSupersededError):
                CaseStore(database).bound(lease).set_status(
                    uuid.UUID(orphan), CaseStatus.FINALIZED, final_outcome="held"
                )
            with self.assertRaises(SegmentSupersededError):
                lease.check()
        self.assertEqual(self.status(orphan), ("waiting_approval", None))

    def test_a_resume_sent_again_after_the_case_ended_is_answered_as_applied(self) -> None:
        healthy = self.desk("layout")
        waiting = self.intake(healthy, "dev-011")
        request = self.admin("SELECT request_id FROM cases.approval_requests WHERE case_id = %s", [waiting["case_id"]])
        self.admin(
            "UPDATE cases.cases SET status = 'finalized', final_outcome = 'held' WHERE case_id = %s",
            [waiting["case_id"]],
        )
        answer = healthy.post(
            "/internal/resume", json={"request_id": str(request[0])}, headers={EDGE_TOKEN_HEADER: EDGE_SECRET_RESUME}
        )
        self.assertEqual(answer.status_code, 200)
        self.assertEqual((answer.json()["status"], answer.json()["note"]), ("finalized", "already applied"))


if __name__ == "__main__":
    unittest.main()
