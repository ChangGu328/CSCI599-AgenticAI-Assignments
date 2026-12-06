"""M4 planning on PostgreSQL: the stored plan versions and mismatches, their immutability for every role, the
revision budget kept in the checkpoint across a restart, and the world-change mismatch after a vendor wait.

desk runs in-process as the service builds it (desk.app.create_app with the agent wiring and the layout
reader) on a fresh database with the development world, with its real checkpointer, segments and tick
(tests/test_app_segments.py's machinery). The model is a labelled TEST DOUBLE provider adapter behind desk's
real model factory: the planner answers with the plan that deploy/model_double.planner_plan builds from the
case's own schema, the clause reader with the smallest object of its schema, and the reviser as each test
scripts it. Where a test needs a revision that always fails or a vendor that keeps the case waiting, a labelled
TEST DOUBLE replaces that one service. No test calls a provider or the network. The checks' evaluation runs and
drills are their evidence (ADR 0040, item 5); these tests are their offline parts, and M9 runs the checks that
need another feature's machinery again on the merged build (test-plan rule 7).
"""

from __future__ import annotations

import json
import os
import re
import unittest
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar
from unittest import mock
from uuid import UUID, uuid4

import app_path  # noqa: F401

import m4_fact_fixture
import test_app_segments as segments
from starlette.testclient import TestClient

from deploy import model_double
from desk import app as desk_app
from desk.casework import CaseRunner
from desk.graph import thread_config
from desk.model_factory import ROUTES_FILE, ModelFactory, ModelRequest, ProviderReply, Route, parse_routes
from desk.planning.planner import RevisionOutcome
from desk.planning.revision import Alternative, AlternativeKind, build_revision
from desk.ports import CaseServices
from desk.state import BudgetUse, CaseState, LedgerKind, LedgerRef, MismatchRecord, StepOutcome
from servicekit.pg import PostgresTraceSink
from servicekit.redaction import Redactor
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName

DENIED = "42501"
CLERK, PASSWORD = segments.CLERK, segments.PASSWORD


@dataclass
class DoubleProvider:
    """TEST DOUBLE provider adapter: the planner, the clause reader and the reviser answer from the request's
    own schema; the reviser's choice is scripted per test, and the chooser follows the fixed rule of deploy's double."""

    reviser: Callable[[ModelRequest], Any] = lambda request: model_double.reviser_choice(request.output_schema)
    provider: str = "claude_api"
    received: list[ModelRequest] = field(default_factory=list)
    drafter: Callable[[ModelRequest], Any] = lambda request: model_double.planner_plan(request.output_schema)

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        self.received.append(request)
        if request.node == "draft":
            answer: Any = self.drafter(request)
        elif request.node == "replan":
            answer = self.reviser(request)
        elif model_double.request_kind(request.system) == model_double.CHOOSER:  # M5's iterative retrieval
            answer = model_double.chooser_rule(request.user)
        else:
            answer = model_double.smallest(request.output_schema or {})
        return ProviderReply(
            model_reported=route.model,
            text=json.dumps(answer),
            tool_calls=(),
            input_tokens=500,
            output_tokens=50,
            stop="end_turn",
        )


class M4DatabaseTest(unittest.TestCase):
    database: str
    url: str

    @classmethod
    def setUpClass(cls) -> None:
        # With a preflight prefix each class creates exactly its advertised scratch database.
        # With none, local and CI runs retain their original random naming.
        prefix = os.environ.get("A4_M4_FIXTURE_PREFIX")
        slots = {
            "PlanRecordsTest": "01",
            "BudgetAcrossRestartTest": "02",
            "WorldChangeTest": "03",
            "MergedReplanTest": "04",
            "ContinuationTest": "05",
        }
        named = ["--name", f"a4_fresh_{prefix}{slots[cls.__name__]}"] if prefix is not None else []
        built = segments._apply("fresh", "--world", "evals/worlds/dev", *named)
        cls.url = str(built["url"])
        cls.database = cls.url.rsplit("/", 1)[1]
        # Register only after CREATE succeeded; unittest also runs this if the remaining setup fails.
        cls.addClassCleanup(segments._apply, "drop", cls.database)
        import psycopg

        from servicekit.identity import hash_password

        with psycopg.connect(cls.url, autocommit=True) as connection:
            connection.execute(
                "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)",
                [CLERK, hash_password(PASSWORD)],
            )

    # Machinery.
    def desk(self, provider: DoubleProvider) -> TestClient:
        env = segments._env(self.database, A4_READER="layout", A4_CASE_WIRING="agent")
        problems_env = dict(env)
        app_database = segments.SegmentTest.desk_database(self)  # type: ignore[arg-type]
        from servicekit.settings import Problems

        ports = desk_app.database_ports(app_database, problems_env, Problems())
        trace = TraceWriter(PostgresTraceSink(app_database), Redactor(), service=ServiceName.DESK, build_id="m4-db")
        routes = parse_routes(json.loads(ROUTES_FILE.read_text(encoding="utf-8")))
        ports.models = ModelFactory(routes, {"claude_api": provider}, trace, sleep=lambda _: None)
        return TestClient(desk_app.create_app(env, ports), follow_redirects=False)

    def admin(self, sql: str, params: list[Any]) -> Any:
        return segments.SegmentTest.admin(self, sql, params)  # type: ignore[arg-type]

    def rows(self, sql: str, params: list[Any]) -> list[tuple[Any, ...]]:
        import psycopg

        with psycopg.connect(self.url, autocommit=True) as connection:
            return list(connection.execute(sql, params).fetchall())

    def intake(self, client: TestClient, task_id: str) -> dict[str, Any]:
        return segments.SegmentTest.intake(self, client, task_id)  # type: ignore[arg-type]

    def tick(self, client: TestClient) -> list[dict[str, Any]]:
        return segments.SegmentTest.tick(self, client)  # type: ignore[arg-type]

    def sqlstate(self, role: str, statement: str, params: list[Any]) -> str | None:
        """The SQLSTATE of a statement run as the role (logged in as itself), rolled back; None on success."""
        import psycopg

        from db import apply

        with psycopg.connect(apply.role_url(self.url, role)) as connection:
            try:
                connection.execute(statement, params)
            except psycopg.Error as error:
                return error.sqlstate
            finally:
                connection.rollback()
        return None

    def checkpoint_revisions(self, case_id: str) -> int:
        database = segments.SegmentTest.desk_database(self)  # type: ignore[arg-type]
        runner = CaseRunner(database, lambda: CaseServices(trace=_silent_trace()))
        with runner._graph() as graph:
            values: Mapping[str, Any] = graph.get_state(thread_config(case_id)).values
        use = values.get("budget_use") or BudgetUse()
        return int(use.revisions)


def _silent_trace() -> TraceWriter:
    return TraceWriter(None, Redactor(), service=ServiceName.DESK, build_id="m4-db")


def _another_order_first(request: ModelRequest) -> dict[str, str]:
    return model_double.reviser_choice(request.output_schema, ["another_order_1"])


class PlanRecordsTest(M4DatabaseTest):
    """Every plan version and mismatch is an immutable row: UPDATE and DELETE fail for desk_rw, gate_rw and
    vendor_rw by grant and for the owning role by trigger; a version's parent, trigger and diff are stored.

    Checks: T-PLAN-14, T-PLAN-08, T-PLAN-01
    Targets: desk.store:CaseStore.record_plan_version, desk.store:CaseStore.record_mismatch
    """

    def test_a_revised_case_stores_its_versions_and_no_role_can_change_them(self) -> None:
        provider = DoubleProvider(reviser=_another_order_first)
        case = self.intake(self.desk(provider), "dev-064")  # C09-b: the printed order misses an item
        versions = self.rows(
            "SELECT version, parent_version, caused_by, written_by, model_call_id, diff FROM cases.plan_versions"
            " WHERE case_id = %s ORDER BY version",
            [case["case_id"]],
        )
        self.assertGreaterEqual(len(versions), 2, versions)
        first, second = versions[0], versions[1]
        self.assertEqual((first[0], first[1], first[3]), (1, None, "planner"))
        self.assertIsNotNone(first[4])  # the planner call it cites
        calls = self.rows(
            "SELECT count(*) FROM telemetry.model_calls WHERE call_id = %s AND payload->>'node' = 'draft'", [first[4]]
        )
        self.assertEqual(calls[0][0], 1)
        self.assertEqual((second[0], second[1], second[3]), (2, 1, "reviser"))
        mismatch = self.rows(
            "SELECT predicate, source, detected_by, cardinality(evidence_ids) FROM cases.mismatches"
            " WHERE mismatch_id = %s",
            [second[2]],
        )
        self.assertEqual(mismatch[0][:3], ("purchase_order_found", "ledger_state", "check"))
        self.assertGreaterEqual(mismatch[0][3], 1)
        self.assertTrue(second[5]["added"])
        for table, key in (("cases.plan_versions", "case_id"), ("cases.mismatches", "case_id")):
            for role in ("desk_rw", "gate_rw", "vendor_rw", "migrator"):
                with self.subTest(table=table, role=role):
                    update = self.sqlstate(
                        role, f"UPDATE {table} SET {key} = {key} WHERE {key} = %s", [case["case_id"]]
                    )
                    delete = self.sqlstate(role, f"DELETE FROM {table} WHERE {key} = %s", [case["case_id"]])
                    self.assertEqual((update, delete), (DENIED, DENIED))

    def test_recalled_fact_is_filtered_cited_persisted_and_shown_on_the_ordinary_case_page(self) -> None:
        """Normal desk intake and PostgreSQL; only the unmerged recall port and provider are test doubles.

        Checks: T-PLAN-01, T-PLAN-14, T-MEM-01
        Targets: desk.planning.fact_refs:confirmed_facts, desk.planning.screen:plan_view
        """
        from wiring.reader import LayoutReader

        task = "dev-009"
        facts = LayoutReader().read(segments._task(task)[1]).facts
        pack = next(line for line in facts.lines if line.unit == "PK")
        vendor = self.rows("SELECT vendor_id FROM erp.vendors WHERE vendor_code=%s", [facts.vendor_code])[0][0]
        other_vendor = self.rows(
            "SELECT vendor_id FROM erp.vendors WHERE vendor_id<>%s ORDER BY vendor_id LIMIT 1", [vendor]
        )[0][0]

        def key(line: Any) -> str:
            family, base = self.rows(
                "SELECT product_group,base_uom FROM erp.items WHERE item_number=%s", [line.item_number]
            )[0]
            return re.sub(r"[^a-z0-9]+", "_", f"conversion_{family}_{line.unit}_{base}".lower())

        others = {key(line): line for line in facts.lines if key(line) != key(pack)}
        recalled_line, unrecalled_line = list(others)[:2]
        attribute = key(pack)
        f = m4_fact_fixture.seed(self.url, vendor, other_vendor, attribute, recalled_line, unrecalled_line)
        missing = uuid4()

        class RecallDouble:
            def recall(self, state: CaseState) -> list[UUID]:
                return [f.claim, f.stale, f.foreign, f.different_family, f.other_current, f.current, missing]

            def propose(self, state: CaseState) -> str | None:
                return None

        def cite_receipts(request: ModelRequest) -> dict[str, Any]:
            answer = model_double.planner_plan(request.output_schema)
            for step in answer["steps"]:
                if step["kind"] == "load_receipts":
                    step["memory_refs"] = [str(f.other_current), str(f.current)]
            return answer

        original = desk_app.case_services

        def with_recall(ports: Any, trace: Any) -> CaseServices:
            services = original(ports, trace)
            services.memory = RecallDouble()
            return services

        provider = DoubleProvider(drafter=cite_receipts)
        with mock.patch.object(desk_app, "case_services", side_effect=with_recall):
            client = self.desk(provider)
            case = self.intake(client, task)
            page = client.get(f"/cases/{case['case_id']}").text
        drafts = [r for r in provider.received if r.node == "draft"]
        self.assertEqual(len(drafts), 1)
        offered = json.loads(drafts[0].user)["recalled_trusted_facts"]
        # In recall order; the stale fact was recalled first and is followed to the current one of its key.
        self.assertEqual([fact["fact_id"] for fact in offered], [str(f.current), str(f.other_current)])
        self.assertEqual(offered[0]["source_decision_id"], str(f.decision))
        self.assertEqual(offered[0]["line_numbers"], [pack.line_number])
        self.assertEqual(offered[0]["base_units_per_billed_unit"], 6)
        for ref in (f.stale, f.foreign, f.claim, f.different_family, f.not_recalled, missing):
            self.assertNotIn(str(ref), drafts[0].user)
        self.assertNotIn(attribute, drafts[0].user)
        versions = self.rows(
            "SELECT plan,diff FROM cases.plan_versions WHERE case_id=%s ORDER BY version", [case["case_id"]]
        )
        self.assertGreaterEqual(len(versions), 2)
        for plan, _ in versions:
            self.assertEqual(
                [(s["action"]["kind"], s["memory_refs"]) for s in plan["steps"] if s.get("memory_refs")],
                [("load_receipts", [str(f.other_current), str(f.current)])],
            )
        self.assertIn(str(f.current), json.dumps(versions[1][1]))
        self.assertIn("Trusted fact references</th>", page)
        self.assertIn(f'<code class="memory-ref">{f.current}</code>', page)
        diffs = re.findall(r'<ul class="plan-diff">(.*?)</ul>', page, flags=re.S)
        self.assertTrue(any(str(f.current) in diff for diff in diffs))
        self.assertEqual(self.rows("SELECT count(*) FROM erp.payments WHERE case_id=%s", [case["case_id"]])[0][0], 0)

    def test_the_case_page_shows_each_version_with_its_trigger_and_diff(self) -> None:
        provider = DoubleProvider(reviser=_another_order_first)
        client = self.desk(provider)
        case = self.intake(client, "dev-011")  # C09-b: the printed number is another vendor's order
        page = client.get(f"/cases/{case['case_id']}").text
        self.assertIn('id="plan-versions"', page)
        self.assertIn('data-version="2"', page)
        self.assertIn("Expectation not met: step 0: purchase_order_found expected True, observed False", page)
        self.assertIn("Diff from version 1", page)


class FailingReviser:
    """TEST DOUBLE of the reviser: every revision runs the failed step again unchanged, so every version fails
    the same postcondition; its first second call raises, as a process that dies between two revisions."""

    calls = 0
    died = False

    @classmethod
    def revision(cls, planner: Any, state: CaseState, mismatch: MismatchRecord) -> RevisionOutcome:
        cls.calls += 1
        if cls.calls == 2 and not cls.died:
            cls.died = True
            raise RuntimeError("TEST DOUBLE: desk went away between two revisions")
        recheck = Alternative("recheck", AlternativeKind.RECHECK)
        plan = state["plans"][-1]
        vendor = LedgerRef(kind=LedgerKind.VENDOR, code=state["facts"].vendor_code, ledger_id=state["vendor_id"])
        revised = build_revision(plan, mismatch, recheck, vendor=vendor, has_goods=True)
        return RevisionOutcome(revised, recheck, (recheck,), "reviser", None)


class BudgetAcrossRestartTest(M4DatabaseTest):
    """When the revision budget runs out the case is parked for a person with its mismatch history and no
    decision; the revision count is kept in the checkpoint across a restart of desk between two revisions.

    Checks: T-PLAN-10
    Targets: desk.planning.nodes:make_replan
    """

    def test_every_version_fails_and_the_case_parks_after_the_budget_across_a_restart(self) -> None:
        FailingReviser.calls, FailingReviser.died = 0, False
        provider = DoubleProvider()
        with mock.patch(
            "desk.agent.services.AgentPlanner.revision", lambda self, state, m: FailingReviser.revision(self, state, m)
        ):
            client = self.desk(provider)
            case = self.intake(client, "dev-040")  # C10-d: a pack unit no source converts
            case_id = case["case_id"]
            self.assertEqual(case["status"], "open")  # the segment died between two revisions
            before = self.checkpoint_revisions(case_id)
            self.assertEqual(before, 1)
            items = self.tick(client)
        after_resume = [item for item in items if item.get("case_id") == case_id]
        self.assertEqual(after_resume[0]["resumed"], "from its last checkpoint")
        bound = CaseServices(trace=_silent_trace()).budget.max_revisions
        status = self.rows("SELECT status, park_reason FROM cases.cases WHERE case_id = %s", [case_id])[0]
        self.assertEqual(status, ("parked", "budget_exhausted"))
        mismatches = self.rows("SELECT count(*) FROM cases.mismatches WHERE case_id = %s", [case_id])[0][0]
        versions = self.rows("SELECT count(*) FROM cases.plan_versions WHERE case_id = %s", [case_id])[0][0]
        self.assertEqual(mismatches, bound + 1)
        self.assertLessEqual(versions, bound + 1)
        for table in ("cases.approval_requests", "approvals.decisions", "erp.payments"):
            count = self.rows(f"SELECT count(*) FROM {table} WHERE case_id = %s", [case_id])[0][0]
            self.assertEqual(count, 0, table)
        self.assertEqual(self.checkpoint_revisions(case_id), bound)


class WaitingVendor:
    """TEST DOUBLE of the vendor contact: the first contact of a case keeps it waiting (its segment ends, the
    case stays open, the checkpoint is before the contact), and the next one answers with a reply."""

    waited: ClassVar[set[str]] = set()

    def contact_and_wait(self, state: CaseState, step: Any, plan_version: int) -> StepOutcome:
        case_id = str(state["case_id"])
        if case_id not in WaitingVendor.waited:
            WaitingVendor.waited.add(case_id)
            raise RuntimeError("TEST DOUBLE: the vendor has not answered yet")
        observed = tuple((condition.predicate, condition.expected) for condition in step.expects)
        return StepOutcome(plan_version=plan_version, step_index=step.index, held=True, observed=observed)


def _dispute_first(request: ModelRequest) -> dict[str, str]:
    return model_double.reviser_choice(request.output_schema, ["vendor_dispute_unit_conversion", "recheck"])


class WorldChangeTest(M4DatabaseTest):
    """After a durable wait for a vendor the completed steps are checked again: a predicate that changed during
    the wait yields a world-change mismatch and a revision; the control records none.

    Checks: T-PLAN-11
    Targets: desk.planning.nodes:recheck_after_wait, desk.planning.nodes:make_check
    """

    def run_case(self, task_id: str, *, change: bool) -> tuple[str, list[tuple[Any, ...]]]:
        original = desk_app.case_services

        def with_vendor(ports: Any, trace: Any) -> Any:
            built = original(ports, trace)
            built.vendors = WaitingVendor()
            return built

        provider = DoubleProvider(
            reviser=_dispute_first,
            drafter=lambda request: model_double.planner_plan(
                request.output_schema, ["load_purchase_order", "fetch_terms", "load_receipts", "compute_payable"]
            ),
        )
        with mock.patch.object(desk_app, "case_services", with_vendor):
            client = self.desk(provider)
            case = self.intake(client, task_id)
            case_id = case["case_id"]
            self.assertEqual(case["status"], "open")  # waiting for the vendor
            database = segments.SegmentTest.desk_database(self)  # type: ignore[arg-type]
            runner = CaseRunner(database, lambda: CaseServices(trace=_silent_trace()))
            self.assertEqual(runner.pending(UUID(case_id)), ("vendor_contact_and_wait",))
            plan = self.rows(
                "SELECT plan FROM cases.plan_versions WHERE case_id=%s ORDER BY version DESC LIMIT 1", [case_id]
            )[0][0]
            wait_index = next(s["index"] for s in plan["steps"] if s["action"]["kind"] == "open_vendor_dispute")
            prefix = plan["steps"][:wait_index]
            self.assertEqual([s["action"]["kind"] for s in prefix], ["load_purchase_order", "fetch_terms"])
            order = self.rows(
                "SELECT p.po_id FROM erp.purchase_orders AS p JOIN cases.invoice_uploads AS u"
                " ON p.po_number = u.facts->>'po_number_as_billed' WHERE u.case_id = %s",
                [case_id],
            )
            if change:  # the world changes during the wait: the loaded order is closed
                self.admin("UPDATE erp.purchase_orders SET status = 'closed' WHERE po_id = %s", [order[0][0]])
            items = self.tick(client)
            self.assertTrue(
                any(i.get("case_id") == case_id and i.get("resumed") == "from its last checkpoint" for i in items)
            )
        events = self.rows(
            "SELECT (payload->>'step_index')::int, payload->'data' FROM telemetry.trace_events WHERE case_id=%s "
            "AND payload->'data'->>'schema'='m4-wait-recheck/1' AND payload->>'plan_version'=%s "
            "ORDER BY occurred_at,event_id",
            [case_id, str(plan["version"])],
        )
        expected = [(s["index"], s["action"]["kind"], c["predicate"]) for s in prefix for c in s["expects"]]
        actual = [(idx, data["step_kind"], c["predicate"]) for idx, data in events for c in data["predicates"]]
        self.assertEqual(actual, expected)
        self.assertTrue(all(c["expected"] == c["before"] for _, data in events for c in data["predicates"]))
        failed = [(idx, c["predicate"]) for idx, data in events for c in data["predicates"] if not c["held"]]
        self.assertEqual(failed, [(0, "purchase_order_open")] if change else [])
        mismatches = self.rows(
            "SELECT mismatch_id, step_index, predicate, source, detected_by FROM cases.mismatches WHERE case_id = %s"
            " ORDER BY created_at",
            [case_id],
        )
        return case_id, mismatches

    def test_a_predicate_that_changed_during_the_wait_is_a_world_change_mismatch(self) -> None:
        case_id, mismatches = self.run_case("dev-027", change=True)  # C10-c: the vendor knows the pack size
        world = [row for row in mismatches if row[3] == "world_change"]
        self.assertEqual(len(world), 1, mismatches)
        self.assertEqual((world[0][1], world[0][2], world[0][4]), (0, "purchase_order_open", "recheck"))
        caused = self.rows(
            "SELECT version FROM cases.plan_versions WHERE case_id = %s AND caused_by = %s", [case_id, world[0][0]]
        )
        self.assertEqual(len(caused), 1)

    def test_the_control_rechecks_every_completed_step_and_records_no_world_change(self) -> None:
        _, mismatches = self.run_case("dev-043", change=False)  # C10-c, no change during the wait
        self.assertEqual([row for row in mismatches if row[3] == "world_change"], [])
        # run_case compared the complete predicate list with the stored pre-wait version, not a count floor.


if __name__ == "__main__":
    unittest.main()
