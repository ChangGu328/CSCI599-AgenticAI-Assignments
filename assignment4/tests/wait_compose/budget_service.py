"""Isolated T-PLAN-10 desk. The labelled planner double repeats a real failing step; it does not set any budget,
write a plan version, alter a checkpoint, park a case or make the decision. The ordinary graph does that work.
A committed fixture observation pauses the second revision attempt. Only a new process may continue it.
"""

from __future__ import annotations

import os
import socket
from pathlib import Path
from typing import Any
from uuid import UUID

import uvicorn
from psycopg.types.json import Jsonb
from worker import DB_NAME, fixture_app, source_digest

from desk import app as desk_app
from desk.agent.services import AgentPlanner
from desk.casework import CaseRunner
from desk.graph import thread_config
from desk.planning.planner import RevisionOutcome
from desk.planning.revision import Alternative, AlternativeKind, build_revision
from desk.ports import Budget, CaseServices
from desk.state import BudgetUse, CaseState, CaseStatus, LedgerKind, LedgerRef, MismatchRecord, ParkReason, PlanVersion
from servicekit.config import DatabaseSettings
from servicekit.pg import Database
from servicekit.redaction import Redactor
from servicekit.settings import Secret
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName


def fixture_database(name: str, *, in_container: bool) -> Database:
    if not DB_NAME.fullmatch(name):
        raise ValueError("a preflighted scratch name is required")
    host = "host.docker.internal" if in_container else "127.0.0.1"
    return Database(DatabaseSettings("desk_rw", Secret("trust-auth-placeholder"), host, 55434, name))


def checkpoint(db: Database, case_id: UUID) -> dict[str, Any]:
    """Read the service's actual saved thread, without invoking it. Export only closed case state."""
    trace = TraceWriter(None, Redactor(), service=ServiceName.DESK, build_id="budget-checkpoint-inspection")
    runner = CaseRunner(db, lambda: CaseServices(trace=trace))
    with runner._graph() as graph:
        state = graph.get_state(thread_config(str(case_id)))
    values = state.values
    if values.get("case_id") != case_id or not isinstance(values.get("budget_use"), BudgetUse):
        raise ValueError("missing budget checkpoint for the fixture case")
    return {
        "checkpoint_id": state.config["configurable"]["checkpoint_id"],
        "case_id": str(case_id),
        "run_id": values["run_id"],
        "next_nodes": list(state.next),
        # Top-level string enums may deserialize as plain strings; validate their closed values either way.
        "status": CaseStatus(values["status"]).value,
        "park_reason": ParkReason(values["park_reason"]).value if values.get("park_reason") is not None else None,
        "budget_use": values["budget_use"].model_dump(mode="json"),
        "versions": [p.version for p in values["plans"]],
        "mismatch_ids": [str(m.mismatch_id) for m in values.get("mismatches", [])],
        "has_proposal": values.get("proposal") is not None,
        "has_approval_request": values.get("approval_request_id") is not None,
        "has_decision": values.get("decision_seen") is not None,
    }


class PauseBetweenRevisionsError(RuntimeError):
    """End the first HTTP segment before revision two. The driver performs the actual Compose restart."""


class RepeatFailedStep:
    label = "TEST DOUBLE planner: repeat the failed postcondition using the ordinary version builder"

    def __init__(self, delegate: AgentPlanner, db: Database, process: str, budget: Budget) -> None:
        self.draft = delegate.draft
        self.draft_outcome = delegate.draft_outcome
        self.park_reason = delegate.park_reason
        self.db, self.process, self.budget = db, process, budget

    def revision(self, state: CaseState, mismatch: MismatchRecord) -> RevisionOutcome:
        use = state["budget_use"]
        # These rows observe the invocation, never control its count or the budget check in make_replan.
        with self.db.transaction() as conn:
            old = conn.execute(
                "SELECT process FROM budget_fixture.entries WHERE case_id=%s AND action='pause'", (state["case_id"],)
            ).fetchone()
            pause = use.revisions == 1 and (old is None or old["process"] == self.process)
            action = ("pause" if old is None else "still_paused") if pause else "repeat"
            conn.execute(
                "INSERT INTO budget_fixture.entries(case_id,process,action,used,limit_revisions,steps,limit_steps,"
                "plan_version,mismatch_id) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    state["case_id"],
                    self.process,
                    action,
                    use.revisions,
                    self.budget.max_revisions,
                    use.steps,
                    self.budget.max_steps,
                    state["plans"][-1].version,
                    mismatch.mismatch_id,
                ),
            )
        if pause:
            raise PauseBetweenRevisionsError("fixture is waiting for the physical restart")
        choice = Alternative("recheck", AlternativeKind.RECHECK)
        vendor = LedgerRef(kind=LedgerKind.VENDOR, code=state["facts"].vendor_code, ledger_id=state["vendor_id"])
        child = build_revision(state["plans"][-1], mismatch, choice, vendor=vendor, has_goods=True)
        return RevisionOutcome(child, choice, (choice,), "reviser", None)

    def revise(self, state: CaseState, mismatch: MismatchRecord | None) -> PlanVersion:
        if mismatch is None:
            raise AssertionError("the fixture cannot revise without a recorded mismatch")
        revised = self.revision(state, mismatch).plan
        assert revised is not None
        return revised


def main() -> None:
    name = os.environ["A4_BUDGET_FIXTURE_DB"]
    db = fixture_database(name, in_container=True)
    # /proc stat field 22 (start time in clock ticks). The container hostname stays fixed on compose restart.
    ticks = int(Path("/proc/self/stat").read_text().rsplit(") ", 1)[1].split()[19])
    process = f"{socket.gethostname()}:{ticks}"
    digest = source_digest(Path(desk_app.__file__).parent)

    def configure(services: CaseServices, shared_db: Database) -> None:
        if not isinstance(services.planner, AgentPlanner):
            raise TypeError("expected regular desk planner as delegate")
        services.planner = RepeatFailedStep(services.planner, shared_db, process, services.budget)

    app = fixture_app(name, "budget-" + digest[:16], configure=configure)
    with db.connect(autocommit=True) as conn:
        paused = conn.execute("SELECT case_id FROM budget_fixture.entries WHERE action='pause'").fetchall()
    if len(paused) > 1:
        raise ValueError("this scratch fixture accepts one case only")
    # Measured in the newly started desk process BEFORE the HTTP listener (and therefore before its first tick).
    fresh_read = checkpoint(db, paused[0]["case_id"]) if paused else None
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO budget_fixture.boots(process,desk_sha256,checkpoint) VALUES (%s,%s,%s)",
            (process, digest, Jsonb(fresh_read) if fresh_read is not None else None),
        )
    uvicorn.run(app, host="0.0.0.0", port=8080, log_level="error", access_log=False)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Never expose connection strings, fixture request bodies or raw service errors in drill evidence.
        print(
            f"BUDGET_FIXTURE_START_FAILURE {type(error).__name__} {getattr(error, 'sqlstate', None) or 'none'}",
            flush=True,
        )
        raise SystemExit(1) from None
