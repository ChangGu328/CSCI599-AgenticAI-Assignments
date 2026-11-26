"""The case graph against repeated resumes and restarts, and the lease binding of a segment (review of the drill
fixes, findings 1 and 2; plan Section 5, approval seam step 4).

The graph runs with an in-memory checkpointer (a TEST DOUBLE; the service uses PostgreSQL) and an approval store
double with the PostgreSQL store's semantics: one request id per (case, plan version), insert-if-absent. The
database-backed versions of these cases are in tests/test_app_segments.py.

Checks: T-GATE-37, T-GATE-38, T-DEP-03
"""

from __future__ import annotations

import unittest
import uuid
from typing import Any

import app_path  # noqa: F401

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app_doubles import sample_facts, writer
from desk.casework import bind_to_lease, leased_saver
from desk.checkpoint import checkpoint_serializer
from desk.graph import compile_case_graph, thread_config
from desk.ports import CaseServices, StubPlanner
from desk.segments import RESET_KEYS
from desk.state import BudgetUse, CaseStatus, DecisionSeen, ParkReason
from desk.store import SegmentSupersededError

NAMESPACE = uuid.UUID("6f1c3f0e-4d4b-4c61-9a59-3c1b9b0c5a10")


class Approvals:
    """TEST DOUBLE of PostgresApprovalStore: request id uuid5(case:version), insert-if-absent."""

    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, dict[str, Any]] = {}
        self.decisions: dict[uuid.UUID, str] = {}

    def insert_if_absent(self, state: Any, proposal: Any, packet_hash: str) -> uuid.UUID:
        version = state["plans"][-1].version if state.get("plans") else 1
        request_id = uuid.uuid5(NAMESPACE, f"{state['case_id']}:{version}")
        self.rows.setdefault(request_id, {"version": version, "status": "pending"})
        return request_id

    def read_decision(self, request_id: uuid.UUID) -> DecisionSeen | None:
        outcome = self.decisions.get(request_id)
        return None if outcome is None else DecisionSeen(request_id=request_id, outcome=outcome, payment_id=None)  # type: ignore[arg-type]

    def decide(self, request_id: uuid.UUID, outcome: str) -> None:
        self.rows[request_id]["status"] = "decided"
        self.decisions[request_id] = outcome

    def versions(self, status: str | None = None) -> list[int]:
        return sorted(row["version"] for row in self.rows.values() if status in (None, row["status"]))


class Cases:
    """TEST DOUBLE case recorder that keeps the status writes."""

    def __init__(self) -> None:
        self.statuses: list[tuple[CaseStatus, ParkReason | None]] = []

    def record_exceptions(self, *args: Any, **kwargs: Any) -> None:
        return None

    def record_citations(self, *args: Any, **kwargs: Any) -> None:
        return None

    def set_status(self, case_id: Any, status: CaseStatus, park_reason: Any = None, final_outcome: Any = None) -> None:
        self.statuses.append((status, park_reason))


class ParkOncePlanner(StubPlanner):
    """TEST DOUBLE planner that asks to park dependency_unavailable once (a model call failed in the replan)."""

    park_next = False

    def park_reason(self, state: Any) -> ParkReason | None:
        if self.park_next:
            self.park_next = False
            return ParkReason.DEPENDENCY_UNAVAILABLE
        return None


def graph(planner: StubPlanner | None = None) -> tuple[Any, Approvals, Cases]:
    approvals, cases = Approvals(), Cases()
    services = CaseServices(trace=writer(None), approvals=approvals, cases=cases, planner=planner or StubPlanner())
    return compile_case_graph(services, InMemorySaver(serde=checkpoint_serializer())), approvals, cases


class ResumeGuardTest(unittest.TestCase):
    """A resume routes on the decision of the request the case waits on and on no other."""

    def test_a_resume_delivered_twice_after_more_evidence_opens_no_further_request(self) -> None:
        app, approvals, _ = graph()
        case_id = uuid.uuid4()
        config = thread_config(str(case_id))
        v1 = app.invoke({"case_id": case_id, "facts": sample_facts()}, config)["approval_request_id"]
        approvals.decide(v1, "more_evidence")
        v2 = app.invoke(Command(resume={"request_id": str(v1)}), config)["approval_request_id"]
        self.assertNotEqual(v1, v2)
        repeated = app.invoke(Command(resume={"request_id": str(v1)}), config)
        self.assertEqual(repeated["approval_request_id"], v2, "the repeated v1 resume waits on v2 again")
        self.assertIsNone(repeated.get("decision_seen"), "v1's decision is cleared, so nothing routes on it")
        self.assertEqual(approvals.versions(), [1, 2])
        approvals.decide(v2, "approved")
        ended = app.invoke(Command(resume={"request_id": str(v2)}), config)
        self.assertEqual(ended["status"], CaseStatus.FINALIZED)
        self.assertEqual(approvals.versions(), [1, 2])

    def test_a_case_started_again_after_parking_keeps_nothing_of_the_earlier_run_but_its_plans(self) -> None:
        planner = ParkOncePlanner()
        app, approvals, _ = graph(planner)
        case_id = uuid.uuid4()
        config = thread_config(str(case_id))
        v1 = app.invoke({"case_id": case_id, "facts": sample_facts()}, config)["approval_request_id"]
        approvals.decide(v1, "more_evidence")
        planner.park_next = True
        parked = app.invoke(Command(resume={"request_id": str(v1)}), config)
        self.assertEqual(
            (parked["status"], parked["park_reason"]), (CaseStatus.PARKED, ParkReason.DEPENDENCY_UNAVAILABLE)
        )
        # desk.segments starts the case again with every key set (RESET_KEYS), as advance() passes it.
        again = app.invoke(
            {"case_id": case_id, "facts": sample_facts(), **RESET_KEYS, "budget_use": BudgetUse()}, config
        )
        self.assertTrue(again.get("__interrupt__"))
        self.assertEqual(approvals.versions("pending"), [2], "a new request after the decided v1, not v1 again")
        self.assertEqual(again["plans"][-1].version, 2)
        self.assertIsNone(again.get("decision_seen"))
        self.assertIsNone(again.get("park_reason"))
        self.assertEqual(again["budget_use"].revisions, 0)


class LeaseBindingTest(unittest.TestCase):
    """A segment's stores write through its lease, and its checkpoints check the lease first."""

    def test_the_case_and_approval_stores_are_bound_and_stubs_are_left_as_they_are(self) -> None:
        class Bindable:  # TEST DOUBLE store with the bound() of the PostgreSQL stores
            def __init__(self, lease: Any = None) -> None:
                self.lease = lease

            def bound(self, lease: Any) -> Any:
                return Bindable(lease)

        lease = object()
        services = CaseServices(trace=writer(None), cases=Bindable(), approvals=Bindable())  # type: ignore[arg-type]
        bound = bind_to_lease(services, lease)  # type: ignore[arg-type]
        self.assertIs(bound.cases.lease, lease)  # type: ignore[attr-defined]
        self.assertIs(bound.approvals.lease, lease)  # type: ignore[attr-defined]
        stubs = CaseServices(trace=writer(None))
        stub_cases = stubs.cases
        self.assertIs(bind_to_lease(stubs, lease).cases, stub_cases)  # type: ignore[arg-type]

    def test_the_checkpointer_refuses_every_write_once_the_lease_is_gone(self) -> None:
        class Gone:  # TEST DOUBLE lease whose session ended
            checks = 0

            def check(self) -> None:
                Gone.checks += 1
                raise SegmentSupersededError("gone")

        saver = leased_saver(object(), Gone())  # type: ignore[arg-type]
        config: Any = {"configurable": {"thread_id": "case:x", "checkpoint_ns": ""}}
        with self.assertRaises(SegmentSupersededError):
            saver.put(config, {}, {}, {})
        with self.assertRaises(SegmentSupersededError):
            saver.put_writes(config, [], "task")
        self.assertEqual(Gone.checks, 2)


if __name__ == "__main__":
    unittest.main()
