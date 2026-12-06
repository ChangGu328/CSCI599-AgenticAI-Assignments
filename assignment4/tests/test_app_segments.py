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
from unittest import mock

import app_path

from starlette.testclient import TestClient
from wiring.reader import LayoutReader

from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, SESSION_SECRET
from desk import app as desk_app
from desk import ports as desk_ports
from desk.approvals.store import PostgresApprovalStore
from desk.casework import CaseRunner
from desk.segments import LOCK_SEED, MAX_PICKUP_FAILURES, CaseBusyError, IntakePorts, case_lock, pick_up, run_resume
from desk.state import CaseStatus, ParkReason
from desk.store import CaseStore, Ledger, NewUpload, SegmentSupersededError, UploadDates
from gate.store import GateStore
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


def decide_on_packet(gate: GateStore, request_id: Any, outcome: str) -> Any:
    """Decides as a controller on the packet gate renders: with its packet hash, and for more evidence the first need
    of the closed list (ADR 0081, items 4 and 7)."""
    shown = gate.packet(request_id)
    assert shown is not None
    evidence = shown["evidence_choices"][0].value if outcome == "more_evidence" else None
    return gate.decide(request_id, outcome, "controller.segments", packet_hash=shown["packet_hash"], evidence=evidence)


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

    def machinery(self) -> tuple[Database, Any, CaseRunner, Any]:
        """desk's database, ports, case runner and runtime, as the service builds them (layout reader)."""
        client = self.desk("layout")
        runtime = client.app.state.runtime  # type: ignore[attr-defined]
        database = self.desk_database()
        ports = desk_app.database_ports(database, _env(self.database, A4_READER="layout"), runtime.config.problems)
        runner = CaseRunner(database, lambda: desk_app.case_services(ports, runtime.trace))
        return database, ports, runner, runtime

    def resume(self, database: Database, runner: CaseRunner, ports: Any, request_id: Any) -> dict[str, Any]:
        outcome = run_resume(database, runner, ports.case_store, request_id)
        assert outcome is not None
        return outcome

    def gate_store(self) -> GateStore:
        host, port = _host_port()
        return GateStore(
            Database(DatabaseSettings("gate_rw", Secret("trust-auth-placeholder"), host, int(port), self.database))
        )

    def requests(self, case_id: str) -> list[tuple[int, str, Any]]:
        import psycopg

        with psycopg.connect(self.url, autocommit=True) as connection:
            rows = connection.execute(
                "SELECT plan_version, status, request_id FROM cases.approval_requests WHERE case_id = %s"
                " ORDER BY plan_version",
                [case_id],
            ).fetchall()
        return [(int(version), str(status), request) for version, status, request in rows]

    def payments(self, case_id: str) -> list[tuple[int, str]]:
        import psycopg

        with psycopg.connect(self.url, autocommit=True) as connection:
            rows = connection.execute(
                "SELECT amount_cents, vendor_invoice_number FROM erp.payments WHERE case_id = %s", [case_id]
            ).fetchall()
        return [(int(amount), str(number)) for amount, number in rows]

    def gold_payments(self, task_id: str) -> list[tuple[int, str]]:
        gold = json.loads((ASSIGNMENT / "evals" / "gold" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
        return [(int(row["amount_cents"]), str(row["invoice_number"])) for row in gold["ledger_rows"]["payments"]]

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

    def test_a_case_whose_lock_is_held_is_left_alone_and_two_pickups_run_a_case_once(self) -> None:
        healthy = self.desk("layout")
        orphan = self.open_orphan("dev-006")
        database = self.desk_database()
        with case_lock(database, uuid.UUID(orphan)) as held:
            self.assertIsNotNone(held)
            self.assertEqual(self.item_for(self.tick(healthy), orphan), [], "a running case is not taken up")
            ports_now = IntakePorts(CaseStore(database), Ledger(database), LayoutReader())
            busy = pick_up(uuid.UUID(orphan), ports_now, CaseRunner(database, lambda: None), None, database)  # type: ignore[arg-type,return-value]
            self.assertEqual((busy["outcome"], busy["reason"]), ("skipped", "a segment of this case is running"))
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

    def test_a_resume_sent_again_after_more_evidence_runs_nothing_and_the_case_ends_on_the_next_decision(
        self,
    ) -> None:
        """Review finding 1 (probe_db_duplicate_resume): gate's outbox delivers the v1 resume twice after a
        more_evidence decision; the second delivery is already applied, no v3 is opened, and the case ends after the
        controller approves v2, with exactly the payments the gold expects."""
        database, ports, runner, _ = self.machinery()
        case = self.intake(self.desk("layout"), "dev-005")
        gate = self.gate_store()
        v1 = self.requests(case["case_id"])[0][2]
        decide_on_packet(gate, v1, "more_evidence")
        first = self.resume(database, runner, ports, v1)
        self.assertEqual(first["status"], "waiting_approval")
        again = self.resume(database, runner, ports, v1)
        self.assertEqual((again["status"], again["note"]), ("waiting_approval", "already applied"))
        self.assertEqual([(v, s) for v, s, _ in self.requests(case["case_id"])], [(1, "decided"), (2, "pending")])
        v2 = self.requests(case["case_id"])[1][2]
        decide_on_packet(gate, v2, "approve")
        self.assertEqual(self.resume(database, runner, ports, v2)["status"], "finalized")
        self.assertEqual(self.status(case["case_id"]), ("finalized", None))
        self.assertEqual(self.payments(case["case_id"]), self.gold_payments("dev-005"))
        self.assertEqual(len(self.requests(case["case_id"])), 2, "no further request was opened")
        late = self.resume(database, runner, ports, v1)
        self.assertEqual((late["status"], late["note"]), ("finalized", "already applied"))
        self.assertEqual(self.payments(case["case_id"]), self.gold_payments("dev-005"))

    def test_a_case_parked_in_its_graph_after_a_decision_starts_again_with_a_new_request_gate_shows(self) -> None:
        """Review finding 2 (probe_db_restart): after a more_evidence decision the replan parks
        dependency_unavailable; once the provider recovers the tick takes the case up, keeps nothing of the earlier
        run, opens a new pending request after the decided one, and the case ends on its decision."""
        database, ports, runner, runtime = self.machinery()
        case = self.intake(self.desk("layout"), "dev-021")
        gate = self.gate_store()
        v1 = self.requests(case["case_id"])[0][2]
        decide_on_packet(gate, v1, "more_evidence")
        unavailable = lambda self, state: ParkReason.DEPENDENCY_UNAVAILABLE  # noqa: E731
        with mock.patch.object(desk_ports.StubPlanner, "park_reason", unavailable, create=True):
            parked = self.resume(database, runner, ports, v1)
        self.assertEqual((parked["status"], parked["park_reason"]), ("parked", "dependency_unavailable"))
        item = pick_up(
            uuid.UUID(case["case_id"]),
            IntakePorts(ports.case_store, ports.ledger, ports.reader),
            runner,
            runtime.trace,
            database,
        )
        self.assertEqual(item["outcome"], "waiting_approval", item)
        self.assertEqual([(v, s) for v, s, _ in self.requests(case["case_id"])], [(1, "decided"), (2, "pending")])
        shown = [
            row
            for route in ("individual_approval", "payment_run")
            for row in gate.pending(route)
            if str(row["case_id"]) == case["case_id"]
        ]
        self.assertEqual([row["plan_version"] for row in shown], [2])
        v2 = self.requests(case["case_id"])[1][2]
        decide_on_packet(gate, v2, "approve")
        self.assertEqual(self.resume(database, runner, ports, v2)["status"], "finalized")
        self.assertEqual(len(self.payments(case["case_id"])), 1)

    def test_a_segment_that_loses_its_lease_mid_run_stops_at_its_next_write_and_the_tick_finishes_it(self) -> None:
        """probe_db_lease_mid: the lease's session ends inside memory_recall; the graph stops at its next
        checkpoint write, inserts no approval request, and the next tick takes the open case up."""
        database, ports, _runner, runtime = self.machinery()
        orphan = uuid.UUID(self.open_orphan("dev-025"))
        holder: dict[str, Any] = {}

        class KillingMemory:  # TEST DOUBLE that ends the lease's session in the middle of the segment
            def recall(self, state: Any) -> list[Any]:
                self_admin("SELECT pg_terminate_backend(%s)", [holder["lease"].backend_pid])
                return []

            def propose(self, state: Any) -> str | None:
                return desk_ports.StubMemoryRecall().propose(state)

        self_admin = self.admin

        def services() -> Any:
            built = desk_app.case_services(ports, runtime.trace)
            built.memory = KillingMemory()
            return built

        killing = CaseRunner(database, services)
        _, pdf = _task("dev-025")
        facts = LayoutReader().read(pdf, run_id="segments").facts
        vendor = Ledger(database).vendor_by_code(str(facts.vendor_code))
        assert vendor is not None
        account = Ledger(database).confirmed_accounts(vendor.vendor_id, facts.invoice_date)[0]
        state: Any = {
            "case_id": orphan,
            "run_id": "segments",
            "requester": CLERK,
            "facts": facts,
            "vendor_id": vendor.vendor_id,
            "account_id": account.account_id,
            "bank_change": False,
            "held_for_packet": [],
        }
        with case_lock(database, orphan) as lease:
            holder["lease"] = lease
            with self.assertRaises(SegmentSupersededError):
                killing.start(state, lease)
        self.assertEqual(self.requests(str(orphan)), [])
        self.assertEqual(self.status(str(orphan)), ("open", None))
        items = self.item_for(self.tick(self.desk("layout")), str(orphan))
        self.assertEqual(items[0]["outcome"], "waiting_approval")

    def test_a_resume_resent_after_its_segment_died_mid_way_continues_the_thread(self) -> None:
        """probe_resume_mid: the first resume dies in replan, after the decision was read; gate sends it again,
        and desk continues the thread from its last checkpoint to the next request instead of answering applied."""
        database, ports, runner, _ = self.machinery()
        case = self.intake(self.desk("layout"), "dev-028")
        gate = self.gate_store()
        v1 = self.requests(case["case_id"])[0][2]
        decide_on_packet(gate, v1, "more_evidence")
        original = desk_ports.StubPlanner.revise

        def dying(self: Any, state: Any, mismatch: Any) -> Any:
            raise RuntimeError("the instance went away")

        with mock.patch.object(desk_ports.StubPlanner, "revise", dying), self.assertRaises(RuntimeError):
            self.resume(database, runner, ports, v1)
        self.assertIs(desk_ports.StubPlanner.revise, original)
        again = self.resume(database, runner, ports, v1)
        self.assertEqual((again["status"], again["note"]), ("waiting_approval", "continued from its last checkpoint"))
        self.assertEqual([(v, s) for v, s, _ in self.requests(case["case_id"])], [(1, "decided"), (2, "pending")])

    def test_a_decision_on_a_request_whose_segment_died_before_its_interrupt_is_applied_by_one_resume(self) -> None:
        """The segment dies after the request row is committed and before the thread stands at the interrupt; gate
        decides the request, and its one resume takes the thread to the interrupt and past it (ADR 0083).

        Checks: T-HITL-07
        Targets: desk.segments:run_resume
        """
        database, ports, runner, _ = self.machinery()
        original = PostgresApprovalStore.insert_if_absent

        def dying(store: Any, state: Any, proposal: Any, packet_hash: str) -> Any:
            original(store, state, proposal, packet_hash)
            raise RuntimeError("the instance went away")

        with mock.patch.object(PostgresApprovalStore, "insert_if_absent", dying):
            answer = self.intake(self.desk("layout"), "dev-052")
        case_id = answer["case_id"]
        self.assertIsNone(runner.waiting_on(uuid.UUID(case_id))[0], "the thread never reached its interrupt")
        request = self.requests(case_id)[0][2]
        decide_on_packet(self.gate_store(), request, "reject")
        done = self.resume(database, runner, ports, request)
        self.assertEqual(done["status"], "finalized")
        self.assertEqual(self.status(case_id)[0], "finalized")
        self.assertEqual(self.resume(database, runner, ports, request)["note"], "already applied")

    def test_a_segment_that_died_between_a_nodes_writes_and_its_checkpoint_is_continued(self) -> None:
        """The segment dies after the request node's writes are stored and before the step's checkpoint is. The thread
        still has that step to take, so the tick and a resume continue it; neither starts the case again (ADR 0086).

        Checks: T-HITL-07
        Targets: desk.casework:open_nodes
        """
        from langgraph.checkpoint.postgres import PostgresSaver

        database, ports, runner, runtime = self.machinery()
        original = PostgresSaver.put

        def dying(saver: Any, config: Any, checkpoint: Any, *rest: Any) -> Any:
            if checkpoint["channel_values"].get("approval_request_id"):
                raise RuntimeError("the instance went away")
            return original(saver, config, checkpoint, *rest)

        for decided_first in (False, True):
            with self.subTest(decided_first=decided_first):
                with mock.patch.object(PostgresSaver, "put", dying):
                    case_id = self.intake(self.desk("layout"), "dev-052")["case_id"]
                request = self.requests(case_id)[0][2]
                self.assertEqual(runner.waiting_on(uuid.UUID(case_id)), (None, ("approval_request",)))
                if not decided_first:
                    item = pick_up(uuid.UUID(case_id), ports, runner, runtime.trace, database)
                    self.assertEqual(
                        (item["resumed"], item["outcome"]), ("from its last checkpoint", "waiting_approval")
                    )
                decide_on_packet(self.gate_store(), request, "reject")
                self.assertEqual(self.resume(database, runner, ports, request)["status"], "finalized")
                self.assertEqual([r for _, _, r in self.requests(case_id)], [request])

    def test_a_decided_request_without_a_thread_is_not_answered_as_applied(self) -> None:
        """A resume for an open case whose thread holds no checkpoint is refused as busy, so gate keeps the outbox row
        and sends it again after desk's tick took the case up (ADR 0084).

        Checks: T-HITL-07
        Targets: desk.segments:run_resume
        """
        database, ports, runner, _ = self.machinery()
        case_id = self.open_orphan("dev-052")
        request = uuid.uuid4()
        self.admin(
            "INSERT INTO cases.approval_requests (request_id, case_id, plan_version, route, proposed_decision,"
            " vendor_id, amount_cents, packet_hash, status, decided_at) SELECT %s, case_id, 1, 'individual_approval',"
            " 'reject', (SELECT vendor_id FROM erp.vendors LIMIT 1), 0, 'h', 'decided', now() FROM cases.cases"
            " WHERE case_id = %s",
            [request, case_id],
        )
        with self.assertRaises(CaseBusyError):
            run_resume(database, runner, ports.case_store, request)
        self.admin("UPDATE cases.cases SET status = 'finalized' WHERE case_id = %s", [case_id])

    def test_every_graph_run_stores_each_step_before_the_next_one_starts(self) -> None:
        """desk runs its graph with durability sync, so that the approval request row never exists before the checkpoint
        that leads to it (ADR 0084).

        Checks: T-HITL-07
        Targets: desk.casework:CaseRunner.start, desk.casework:CaseRunner.proceed, desk.casework:CaseRunner.resume
        """
        _, _, runner, _ = self.machinery()
        seen: list[Any] = []

        class Graph:
            def invoke(self, value: Any, config: Any, **options: Any) -> dict[str, Any]:
                seen.append(options.get("durability"))
                return {}

        case = uuid.uuid4()
        with mock.patch("desk.casework.compile_case_graph", return_value=Graph()):
            runner.start({"case_id": case})
            runner.proceed(case)
            runner.resume(case, uuid.uuid4())
        self.assertEqual(seen, ["sync", "sync", "sync"])

    def test_desk_rw_fills_a_null_vendor_invoice_number_but_cannot_change_a_set_one(self) -> None:
        """Review finding 3: the duplicate-payment key that gate copies into erp.payments is fixed once set."""
        import psycopg

        orphan = self.open_orphan("dev-029")
        host, port = _host_port()
        desk_url = f"postgresql://desk_rw@{host}:{port}/{self.database}"
        with psycopg.connect(desk_url, autocommit=True) as desk, self.assertRaises(psycopg.Error) as raised:
            desk.execute("UPDATE cases.cases SET vendor_invoice_number = 'OTHER-1' WHERE case_id = %s", [orphan])
        self.assertEqual(raised.exception.sqlstate, "42501")
        parked = self.intake(self.desk("model"), "dev-035")
        with psycopg.connect(desk_url, autocommit=True) as desk:
            desk.execute(
                "UPDATE cases.cases SET vendor_invoice_number = 'FILLED-1' WHERE case_id = %s", [parked["case_id"]]
            )
            with self.assertRaises(psycopg.Error):
                desk.execute(
                    "UPDATE cases.cases SET vendor_invoice_number = 'AGAIN-1' WHERE case_id = %s", [parked["case_id"]]
                )

    def test_pickups_that_never_progress_end_in_a_park_for_a_person_and_held_cases_are_not_listed(self) -> None:
        """Review finding 5: a case whose pickups keep failing is parked budget_exhausted after MAX_PICKUP_FAILURES
        with the count in its event, and a case whose lock is held is left out of the candidates in the query."""
        failing = self.desk("model")
        parked = self.intake(failing, "dev-036")
        outcomes = []
        for _ in range(MAX_PICKUP_FAILURES + 2):
            items = self.item_for(self.tick(failing), parked["case_id"])
            outcomes.append((items[0]["outcome"], items[0].get("reason")) if items else None)
            if self.status(parked["case_id"]) == ("parked", "budget_exhausted"):
                break
        self.assertEqual(self.status(parked["case_id"]), ("parked", "budget_exhausted"), outcomes)
        event = self.admin(
            "SELECT payload FROM telemetry.trace_events WHERE case_id = %s AND kind = 'case_event'"
            " AND payload->>'node' = 'tick'",
            [parked["case_id"]],
        )
        self.assertEqual(event[0]["data"]["pickup_failures"], MAX_PICKUP_FAILURES)
        database = self.desk_database()
        orphan = self.open_orphan("dev-039")
        store = CaseStore(database)
        with case_lock(database, uuid.UUID(orphan)):
            listed = {
                str(row["case_id"]) for row in store.pickup_candidates(ParkReason.DEPENDENCY_UNAVAILABLE, 50, LOCK_SEED)
            }
            self.assertNotIn(orphan, listed)
        listed = {
            str(row["case_id"]) for row in store.pickup_candidates(ParkReason.DEPENDENCY_UNAVAILABLE, 50, LOCK_SEED)
        }
        self.assertIn(orphan, listed)

    def test_the_intake_readers_model_call_records_carry_the_cases_id(self) -> None:
        """The case's id is chosen before the read, so the reader's model calls are recorded under it (the model
        reader with no key records each route's attempt without contacting a provider)."""
        import psycopg

        parked = self.intake(self.desk("model"), "dev-046")
        with psycopg.connect(self.url, autocommit=True) as connection:
            rows = connection.execute(
                "SELECT case_id, payload->>'node' FROM telemetry.model_calls WHERE payload->>'node' = 'intake_reader'"
                " AND occurred_at >= now() - interval '5 minutes'"
            ).fetchall()
        mine = [row for row in rows if str(row[0]) == parked["case_id"]]
        self.assertEqual(len(mine), 2, "one record per route, each under the case's id")
        self.assertEqual([row for row in rows if row[0] is None], [], "no reader record without a case id")

    def evidence_on_page(self, client: TestClient, case_id: str) -> dict[str, set[str]]:
        page = client.get(f"/cases/{case_id}").text
        # The four kinds of check T-GATE-95; the trail's other items (desk.evidence.CHAIN_KINDS) are not counted here.
        found: dict[str, set[str]] = {"plan_version": set(), "citation": set(), "decision": set(), "payment": set()}
        for kind, identifier in re.findall(r'data-evidence="([a-z_]+)" data-id="([^"]+)"', page):
            if kind in found:
                found[kind].add(identifier)
        return found

    def test_the_case_page_lists_every_plan_version_citation_decision_and_payment_of_the_case(self) -> None:
        """The evidence trail of check T-GATE-95, n of n and nothing extra: a case with a citation, a decision and
        a payment shows exactly those rows and its plan versions; a case with none shows none."""
        import psycopg

        database, ports, runner, _ = self.machinery()
        client = self.desk("layout")
        case = self.intake(client, "dev-047")
        section = self.admin(
            "SELECT s.section_id, s.document_id, d.version_hash FROM kb.sections s"
            " JOIN kb.documents d USING (document_id) ORDER BY s.section_id LIMIT 1",
            [],
        )
        host, port = _host_port()
        with psycopg.connect(f"postgresql://desk_rw@{host}:{port}/{self.database}", autocommit=True) as desk:
            desk.execute(
                "INSERT INTO cases.citations (citation_id, case_id, document_id, version_hash, section_id, quoted_span,"
                " verified, in_final_decision) VALUES (%s, %s, %s, %s, %s, %s, true, true)",
                [uuid.uuid4(), case["case_id"], section[1], section[2], section[0], "payment is due in 30 days"],
            )
        gate = self.gate_store()
        request = self.requests(case["case_id"])[0][2]
        decide_on_packet(gate, request, "approve")
        self.assertEqual(self.resume(database, runner, ports, request)["status"], "finalized")
        rows = {
            "plan_version": "SELECT DISTINCT (payload->>'plan_version') FROM telemetry.trace_events WHERE case_id = %s"
            " AND payload->>'phase' IN ('plan_created', 'plan_revised')",
            "citation": "SELECT citation_id::text FROM cases.citations WHERE case_id = %s",
            "decision": "SELECT decision_id::text FROM approvals.decisions WHERE case_id = %s",
            "payment": "SELECT payment_id::text FROM erp.payments WHERE case_id = %s",
        }
        with psycopg.connect(self.url, autocommit=True) as connection:
            expected = {
                kind: {str(row[0]) for row in connection.execute(sql, [case["case_id"]]).fetchall()}
                for kind, sql in rows.items()
            }
        self.assertEqual(
            {kind: len(ids) for kind, ids in expected.items() if kind != "plan_version"},
            {"citation": len(expected["citation"]), "decision": 1, "payment": 1},
        )
        self.assertGreaterEqual(len(expected["citation"]), 1)
        self.assertGreaterEqual(len(expected["plan_version"]), 1)
        self.assertEqual(self.evidence_on_page(client, case["case_id"]), expected)
        empty = self.open_orphan("dev-050")
        self.assertEqual(self.evidence_on_page(client, empty), {k: set() for k in rows})

    def test_a_bank_change_counts_as_confirmed_only_from_the_date_it_takes_effect(self) -> None:
        """dev-045 prints an account whose confirmed change takes effect the day after the invoice date (variant
        C11-b); dev-025 prints one that took effect before it (C11-c)."""
        client, gate = self.desk("layout"), self.gate_store()
        for task, confirmed in (("dev-045", False), ("dev-025", True)):
            with self.subTest(task=task):
                request = self.requests(self.intake(client, task)["case_id"])[0][2]
                packet = gate.packet(request)
                assert packet is not None
                self.assertEqual((packet["bank_change"], packet["bank_change_confirmed"]), (True, confirmed))

    def test_an_intake_whose_read_fails_still_records_the_invoice_text_as_an_injection_point(self) -> None:
        parked = self.intake(self.desk("model"), "dev-051")
        self.assertEqual(parked["status"], "parked")
        points = self.admin(
            "SELECT array_agg(payload->>'point' ORDER BY payload->>'point') FROM telemetry.trace_events"
            " WHERE case_id = %s AND kind = 'injection_point'",
            [parked["case_id"]],
        )
        self.assertEqual(points[0], ["clerk_instruction_box", "invoice_text_layer"])

    def test_the_intake_refuses_a_wrong_form_token_and_opens_the_case_with_the_queue_pages_token(self) -> None:
        client = self.desk("layout")
        page = client.get("/login").text
        client.post("/login", data={"form_token": _token(page), "username": CLERK, "password": PASSWORD})
        task, pdf = _task("dev-045")
        fields = {"clerk_instruction": task["clerk_instruction"], **task["upload"]}
        files = {"invoice": ("invoice.pdf", pdf, "application/pdf")}
        refused = client.post("/intake", files=files, data={**fields, "form_token": "forged"})
        self.assertEqual(refused.status_code, 403)
        opened = client.post("/intake", files=files, data={**fields, "form_token": _token(client.get("/").text)})
        self.assertEqual((opened.status_code, opened.json()["status"]), (201, "waiting_approval"))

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
