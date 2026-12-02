"""A run segment that dies inside a plan: the segment that continues the thread proposes what one segment proposes.

What the steps of a plan establish (the terms, the order, the read proofs, the gaps) lives in the memory of one run
segment, and the thread continues from its last checkpoint (ADR 0064). These tests end a segment at every boundary
between two nodes: before a node runs (its predecessor's checkpoint is stored), and after a node ran (its effects
are made and its checkpoint is not). desk's tick then continues the case, as it does after the death of an instance.
desk runs in process on PostgreSQL with the development world, and the model is the labelled TEST DOUBLE provider of
tests/test_app_m6_replan_merged.py; no test calls a provider or the network.
"""

from __future__ import annotations

import unittest
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from unittest import mock

import app_path  # noqa: F401

import test_app_m4_database as m4_database
import test_app_m6_replan_merged as merged
import test_app_segments as segments
from langchain_core.runnables import RunnableLambda
from psycopg.pq import TransactionStatus
from test_app_m6_replan_merged import ReadingProvider, choosing, drafted

from desk import app as desk_app
from desk import graph as desk_graph
from desk.agent.dispatcher import AgentDispatcher
from desk.agent.services import AgentContext, AgentVerifier
from desk.approvals.nodes import make_approval_request
from desk.planning.continuation import Continuation
from desk.planning.vocabulary import make_step
from desk.ports import CaseServices, StubVendorContact
from desk.state import (
    CaseState,
    ComputePayable,
    MismatchRecord,
    MismatchSource,
    PlanStep,
    PlanVersion,
    Predicate,
    StepOutcome,
    Verification,
)
from desk.store import CaseStore
from gate.store import GateStore
from servicekit.pg import Database
from servicekit.redaction import Redactor
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName

ORDER, RECEIPTS, FETCH, PAYABLE = "load_purchase_order", "load_receipts", "fetch_terms", "compute_payable"


class InstanceGoneError(RuntimeError):
    """TEST DOUBLE of the death of an instance."""


class DispatchDeath:
    """Ends the segment once, where the dispatcher would run a step of the given kind."""

    def __init__(self, kind: str) -> None:
        self.kind, self.died, real = kind, False, AgentDispatcher.run

        def run(this: AgentDispatcher, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
            if step.action.kind == kind and not self.died:
                self.died = True
                raise InstanceGoneError(kind)
            return real(this, state, step, plan_version)

        self.run = run


class Death:
    """Ends the segment once, at the n-th node that it enters (before) or leaves (after); the node's name is kept."""

    def __init__(self, at: int, when: str) -> None:
        self.at, self.when, self.entered = at, when, 0
        self.node: str | None = None

    def wrapped(self, name: str, action: Callable[[Any], Any]) -> Callable[[Any], Any]:
        def node(state: Any) -> Any:
            self.entered += 1
            here = self.entered == self.at and self.node is None
            if here and self.when == "before":
                self.node = name
                raise InstanceGoneError(name)
            result = action(state)
            if here:
                self.node = name
                raise InstanceGoneError(name)
            return result

        return node


@contextmanager
def dying(death: Death) -> Iterator[Death]:
    build = desk_graph.build_case_graph

    def with_death(services: CaseServices, **more: Any) -> Any:
        graph: Any = build(services, **more)
        for name, spec in graph.nodes.items():
            spec.runnable = RunnableLambda(death.wrapped(name, spec.runnable.invoke))
        return graph

    with mock.patch.object(desk_graph, "build_case_graph", with_death):
        yield death


class KeptSessions:
    """TEST DOUBLE of a connection pool. The boundary tests run some hundred segments, and a segment opens about a
    hundred database sessions, which uses up the local ports of one machine. A plain session that ends its block idle
    is kept for the next block; a lease's session is its own, as in the service."""

    def __init__(self) -> None:
        self.idle: dict[tuple[str, str, bool], list[Any]] = {}

    @contextmanager
    def connect(self, database: Database, *, autocommit: bool = False, keepalive: bool = False) -> Iterator[Any]:
        if keepalive:
            with CONNECT(database, autocommit=autocommit, keepalive=True) as own:
                yield own
            return
        settings = database.settings
        free = self.idle.setdefault((settings.conninfo(), settings.password.reveal(), autocommit), [])
        while free and (free[-1].closed or free[-1].broken):
            free.pop()
        if free:
            held = free.pop()
        else:
            opened = CONNECT(database, autocommit=autocommit)
            held = opened.__enter__()
            held.kept_by = opened  # the block that closes it
        try:
            yield held
        finally:
            if not autocommit and not held.closed:
                held.rollback()  # what a closed connection does with an open transaction
            if not held.closed and held.info.transaction_status == TransactionStatus.IDLE:
                free.append(held)
            else:
                held.close()

    def close(self) -> None:
        for free in self.idle.values():
            for held in free:
                held.close()
        self.idle.clear()


CONNECT = Database.connect


class ContinuationTest(m4_database.M4DatabaseTest):
    """A continued plan proposes what an uninterrupted run proposes, wherever the segment before it ended.

    Checks: T-PLAN-01, T-PLAN-11, T-PLAN-14
    """

    maxDiff = None

    def setUp(self) -> None:
        kept = KeptSessions()
        self.addCleanup(kept.close)
        patched = mock.patch.object(Database, "connect", lambda database, **how: kept.connect(database, **how))
        patched.start()
        self.addCleanup(patched.stop)

    def proposals(self, case: str) -> list[tuple[Any, ...]]:
        return self.rows(
            "SELECT status, proposed_decision, amount_cents, route FROM cases.approval_requests"
            " WHERE case_id = %s ORDER BY plan_version",
            [case],
        )

    def provider(self, plan: tuple[str, ...], preferences: tuple[str, ...]) -> ReadingProvider:
        provider = ReadingProvider(reviser=choosing(*preferences)) if preferences else ReadingProvider()
        if plan:
            provider.drafter = drafted(*plan)
        return provider

    def outcome(self, case: str) -> tuple[Any, ...]:
        status = self.rows("SELECT status, park_reason FROM cases.cases WHERE case_id = %s", [case])[0]
        return (*status, self.proposals(case))

    def settle(self, client: Any, case: str) -> None:
        for _ in range(4):
            if self.rows("SELECT status FROM cases.cases WHERE case_id = %s", [case])[0][0] != "open":
                return
            self.tick(client)

    def test_a_segment_that_dies_between_two_steps_proposes_the_same(self) -> None:
        for task, plan, kind in (
            ("dev-022", (ORDER, "prices", RECEIPTS, "payment", PAYABLE), RECEIPTS),
            ("dev-044", (ORDER, "payment", RECEIPTS, "prices", PAYABLE), RECEIPTS),
            ("dev-064", (), PAYABLE),
        ):
            with self.subTest(task=task):
                client = self.desk(self.provider(plan, ("accept_observed", "recheck")))
                whole = self.outcome(self.intake(client, task)["case_id"])
                self.assertEqual(whole[0], "waiting_approval", whole)
                death = DispatchDeath(kind)
                with mock.patch.object(AgentDispatcher, "run", death.run):
                    case = self.intake(client, task)["case_id"]
                self.assertTrue(death.died)
                self.settle(client, case)
                self.assertEqual(self.outcome(case), whole)

    def versions(self, case: str) -> list[tuple[Any, ...]]:
        return self.rows("SELECT version FROM cases.plan_versions WHERE case_id = %s ORDER BY version", [case])

    def every_boundary(self, task: str, plan: tuple[str, ...] = (), preferences: tuple[str, ...] = ()) -> None:
        """From the first dispatch to the approval request, before and after each node."""
        client = self.desk(self.provider(plan, preferences))
        first = self.intake(client, task)["case_id"]
        whole, revised = self.outcome(first), self.versions(first)
        self.assertEqual(whole[0], "waiting_approval", whole)
        for when in ("before", "after"):
            for at in range(3, 60):
                with dying(Death(at, when)) as death:
                    case = self.intake(client, task)["case_id"]
                self.assertIsNotNone(death.node)
                with self.subTest(when=when, at=at, node=death.node):
                    self.settle(client, case)
                    self.assertEqual(self.outcome(case), whole)
                    self.assertEqual(self.versions(case), revised, "a continuation spends no revision")
                if death.node == "approval_request":
                    break

    def test_every_boundary_of_two_reads_of_terms(self) -> None:
        self.every_boundary("dev-022", (ORDER, "prices", RECEIPTS, "payment", PAYABLE))

    def test_the_packet_is_built_on_a_whole_assessment(self) -> None:
        """The assessment that the approval request reads (M8 reads the vendor factors it used from it) is the one an
        uninterrupted run builds, never one rebuilt from part of the steps and never none, at each boundary after the
        last read, also when the segment ends between decide and the request.

        Targets: desk.planning.continuation:Continuation._approval_request
        """
        seen: list[Any] = []

        def recording(services: CaseServices) -> Any:
            node = make_approval_request(services)

            def approval_request(state: CaseState) -> dict[str, Any]:
                context = getattr(services.retriever, "_context", None)
                seen.append(context.work(state).assessment if context is not None else "no context")
                return dict(node(state))

            return approval_request

        plan = (ORDER, "prices", RECEIPTS, "payment", PAYABLE)
        client = self.desk(self.provider(plan, ()))
        with mock.patch.object(desk_graph, "make_approval_request", recording):
            self.intake(client, "dev-022")
            self.assertIsNotNone(seen[-1])
            whole = seen[-1]
            for when in ("before", "after"):
                for at in range(11, 18):  # from the last retrieval to the approval request
                    with dying(Death(at, when)) as death:
                        case = self.intake(client, "dev-022")["case_id"]
                    with self.subTest(when=when, at=at, node=death.node):
                        self.settle(client, case)
                        self.assertEqual(seen[-1], whole)
                        self.assertEqual(self.outcome(case)[0], "waiting_approval")

    def test_every_boundary_of_a_discount_read_before_the_prices(self) -> None:
        self.every_boundary("dev-044", (ORDER, "payment", RECEIPTS, "prices", PAYABLE))

    def test_every_boundary_of_an_accepted_observation(self) -> None:
        self.every_boundary("dev-064", (), ("accept_observed", "recheck"))

    def test_every_boundary_of_a_vendor_dispute(self) -> None:
        """The vendor contact is a labelled TEST DOUBLE over the M3 stub: no vendor agent runs here. Each contact sees
        what the steps before it established, as M7's question rests on the terms and the order.

        Targets: desk.planning.continuation:Continuation._vendor
        """
        build = desk_app.case_services
        asked: list[tuple[Any, ...]] = []

        class SeeingVendor(StubVendorContact):
            def __init__(self, context: Any) -> None:
                self.context = context

            def contact_and_wait(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
                work = self.context.work(state)
                asked.append((work.terms, sorted(work.reads), work.order_step_ran, work.order))
                return super().contact_and_wait(state, step, plan_version)

        def with_vendor(ports: Any, trace: Any) -> CaseServices:
            services = build(ports, trace)
            services.vendors = SeeingVendor(getattr(services.retriever, "_context", None))
            return services

        preferences = ("vendor_dispute_shipment_quantity", "accept_observed", "recheck")
        with mock.patch.object(desk_app, "case_services", with_vendor):
            self.every_boundary("dev-001", (), preferences)
        self.assertGreater(len(asked), 1)
        self.assertTrue(asked[0][2], "the plan loads its order before it asks")
        self.assertEqual([seen for seen in asked if seen != asked[0]], [], "every contact sees the same work")

    def test_a_plan_is_established_again_without_a_model_or_a_vendor(self) -> None:
        """The continuation reads the ledger and the receipts; the clause reader and the vendor are not asked again.

        Targets: desk.planning.continuation:Continuation.guarded, desk.planning.wait:revalidate
        """
        provider = self.provider((ORDER, "prices", RECEIPTS, "payment", PAYABLE), ())
        client = self.desk(provider)
        with mock.patch.object(AgentDispatcher, "run", DispatchDeath(PAYABLE).run):
            case = self.intake(client, "dev-022")["case_id"]
        calls = [request.node for request in provider.received]
        self.assertGreaterEqual(calls.count("retrieval"), 2)
        self.settle(client, case)
        self.assertEqual([request.node for request in provider.received], calls)
        self.assertEqual(
            [row[0] for row in self.again(case)],
            [ORDER, FETCH, RECEIPTS, FETCH],
        )

    def again(self, case: str) -> list[tuple[Any, ...]]:
        return self.rows(
            "SELECT payload->'data'->>'step_kind', payload->>'phase' FROM telemetry.trace_events WHERE case_id = %s"
            " AND payload->'data'->>'schema' = 'm4-continuation-recheck/1' ORDER BY occurred_at, event_id",
            [case],
        )

    def test_one_segment_establishes_nothing_again(self) -> None:
        client = self.desk(self.provider((ORDER, "prices", RECEIPTS, "payment", PAYABLE), ()))
        self.assertEqual(self.again(self.intake(client, "dev-022")["case_id"]), [])

    def test_a_segment_that_dies_twice_proposes_the_same(self) -> None:
        plan = (ORDER, "prices", RECEIPTS, "payment", PAYABLE)
        client = self.desk(self.provider(plan, ()))
        whole = self.outcome(self.intake(client, "dev-022")["case_id"])
        for first, second in (("before", 2), ("after", 3)):
            with self.subTest(first=first, second=second):
                with dying(Death(12, first)) as death:
                    case = self.intake(client, "dev-022")["case_id"]
                self.assertIsNotNone(death.node)
                with dying(Death(second, "after")) as death:
                    self.tick(client)
                self.assertIsNotNone(death.node)
                self.settle(client, case)
                self.assertEqual(self.outcome(case), whole)

    def test_a_world_that_changed_meanwhile_is_a_mismatch_and_not_a_stale_proposal(self) -> None:
        """Checks: T-PLAN-11"""
        for kind, at in ((PAYABLE, None), (None, "decide")):
            with self.subTest(kind=kind, at=at):
                client = self.desk(
                    self.provider((ORDER, "prices", RECEIPTS, "payment", PAYABLE), ("park_for_a_person",))
                )
                if kind is not None:
                    with mock.patch.object(AgentDispatcher, "run", DispatchDeath(kind).run):
                        case = self.intake(client, "dev-022")["case_id"]
                else:
                    with dying(Death(16, "before")) as death:
                        case = self.intake(client, "dev-022")["case_id"]
                    self.assertEqual(death.node, at)
                order = self.rows(
                    "SELECT p.po_id FROM erp.purchase_orders AS p JOIN cases.invoice_uploads AS u"
                    " ON p.po_number = u.facts->>'po_number_as_billed' WHERE u.case_id = %s",
                    [case],
                )[0][0]
                self.admin("UPDATE erp.purchase_orders SET status = 'closed' WHERE po_id = %s", [order])
                try:
                    self.tick(client)
                finally:
                    self.admin("UPDATE erp.purchase_orders SET status = 'open' WHERE po_id = %s", [order])
                self.assertEqual(
                    self.rows(
                        "SELECT step_index, predicate, source, detected_by FROM cases.mismatches WHERE case_id = %s"
                        " ORDER BY created_at LIMIT 1",
                        [case],
                    ),
                    [(0, "purchase_order_open", "world_change", "recheck")],
                )
                self.assertEqual(self.outcome(case)[0], "parked")
                self.assertEqual(self.proposals(case), [])

    def test_a_missing_receipt_parks_and_the_tick_starts_the_case_again(self) -> None:
        plan = (ORDER, "prices", RECEIPTS, "payment", PAYABLE)
        client = self.desk(self.provider(plan, ()))
        whole = self.outcome(self.intake(client, "dev-022")["case_id"])
        for node_at in (10, 11, 13, 15, 16):
            with self.subTest(at=node_at):
                with dying(Death(node_at, "before")) as death:
                    case = self.intake(client, "dev-022")["case_id"]
                self.assertIsNotNone(death.node)
                with mock.patch.object(CaseStore, "wait_receipt", return_value=None):
                    self.tick(client)
                self.assertEqual(self.outcome(case), ("parked", "dependency_unavailable", []), death.node)
                self.tick(client)
                self.assertEqual(self.outcome(case), whole)

    def test_a_verification_that_found_a_reason_to_park_still_parks_the_case(self) -> None:
        """Checks: T-PLAN-08

        Targets: desk.planning.continuation:Continuation._replan
        """
        verify = AgentVerifier.verify

        def unverified(this: AgentVerifier, state: CaseState) -> Verification:
            with mock.patch.object(AgentContext, "unverified_sections", lambda *_: ["a section"]):
                return verify(this, state)

        provider = self.provider((ORDER, "prices", RECEIPTS, "payment", PAYABLE), ("recheck",))
        client = self.desk(provider)
        with mock.patch.object(AgentVerifier, "verify", unverified):
            first = self.intake(client, "dev-022")["case_id"]
            whole, revised = self.outcome(first), self.versions(first)
            self.assertEqual(whole, ("parked", "evidence_gap", []))
            with dying(Death(16, "before")) as death:
                case = self.intake(client, "dev-022")["case_id"]
            self.assertEqual(death.node, "replan")
            self.settle(client, case)
        self.assertEqual((self.outcome(case), self.versions(case)), (whole, revised))
        self.assertNotIn("replan", [request.node for request in provider.received], "the reviser is not asked")

    def test_a_request_for_evidence_whose_segment_dies_proposes_the_same(self) -> None:
        """A re-sent resume continues the plan that the request caused.

        Checks: T-HITL-13
        """
        plan = (ORDER, "prices", RECEIPTS, "payment", PAYABLE)
        for at in (4, 6, 9, 11, 14, 15):
            with self.subTest(at=at):
                client, gate = self.desk(self.provider(plan, ("recheck",))), self.gate_store()
                case = self.intake(client, "dev-022")["case_id"]
                request = merged.MergedReplanTest.ask_only(self, gate, case, "goods_receipt")  # type: ignore[arg-type]
                with dying(Death(at, "after")) as death:
                    merged.MergedReplanTest.deliver(self, client, request)  # type: ignore[arg-type]
                self.assertIsNotNone(death.node)
                answer = merged.MergedReplanTest.resume(self, client, request)  # type: ignore[arg-type]
                self.assertEqual(answer["status"], "waiting_approval", answer)
                first, second = self.proposals(case)
                self.assertEqual((first[0], second[0]), ("decided", "pending"))
                self.assertEqual(first[1:], second[1:])

    def gate_store(self) -> GateStore:
        return segments.SegmentTest.gate_store(self)  # type: ignore[arg-type]


class FailedVerificationTest(unittest.TestCase):
    """The reason to park and the ban on accepting what verify saw live in memory too.

    Checks: T-PLAN-08
    Targets: desk.planning.continuation:Continuation._replan
    """

    def test_a_segment_that_continues_at_replan_verifies_again_first(self) -> None:
        step = make_step(0, ComputePayable(invoice_id=uuid.uuid4()))
        plan = PlanVersion(version=1, steps=(step,))
        observed = tuple((c.predicate, c.expected) for c in step.expects)
        done = StepOutcome(plan_version=1, step_index=0, held=True, observed=observed)
        mismatch = MismatchRecord(
            mismatch_id=uuid.uuid4(),
            plan_version=1,
            step_index=0,
            predicate=Predicate.PAYABLE_COMPUTED,
            expected=True,
            observed=False,
            source=MismatchSource.LEDGER_STATE,
            evidence_ids=(),
        )
        order: list[str] = []

        def recheck(state: Any, again: PlanStep, version: int) -> StepOutcome:
            order.append("recheck")
            return done

        def revised(state: Any) -> dict[str, Any]:
            order.append("replan")
            return {}

        dispatcher = SimpleNamespace(
            recheck=recheck,
            note_verification=lambda state, seen: order.append("noted" if seen == mismatch else "another"),
        )
        verifier = SimpleNamespace(verify=lambda state: order.append("verify"))
        trace = TraceWriter(None, Redactor(), service=ServiceName.DESK, build_id="continuation")
        services: Any = SimpleNamespace(
            dispatcher=dispatcher, verifier=verifier, retriever=None, planner=None, cases=None, trace=trace
        )
        with mock.patch("desk.planning.wait.case_event"):
            continuation = Continuation(services)
            replan = continuation.guarded("replan", revised)
            state: Any = {
                "case_id": uuid.uuid4(),
                "run_id": "r",
                "plans": [plan],
                "next_step": 1,
                "outcomes": [done],
                "mismatches": [mismatch],
            }
            replan(state)
            self.assertEqual(order, ["recheck", "verify", "noted", "replan"])
            order.clear()
            replan(state)
            self.assertEqual(order, ["replan"], "a segment that holds the steps does nothing again")
