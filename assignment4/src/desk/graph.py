"""The case graph of desk: the M3 skeleton with a named stub node per feature (check T-GATE-12).

The node names are fixed in M3 and recorded with the schema digests in desk/schemas/fixed.json.
Each name is the snake_case form of the node list of check T-GATE-12: draft, dispatch, check,
replan, verify, decide, retrieval, approval request, interrupt, decision read, vendor contact and
wait, memory recall, finalize. Intake (validating the upload, parsing it and reading its untrusted
text into closed types) runs before a case's graph starts, so a case enters the graph with closed
facts only.

Routing (plan Sections 4.1, 4.2 and 5): memory recall, then draft; each step is dispatched, a
fetch-terms step goes through retrieval and a vendor dispute through the vendor contact, and every
step is checked; a mismatch goes to replan, and replan parks the case when its budget is spent;
after the last step comes verify, and decide is reachable only from verify; then the approval
request, the interrupt and the decision read, and finalize.

The graph is compiled only with a checkpointer passed in; the service passes the PostgreSQL
checkpointer of desk.checkpoint (check T-DEP-08).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from .approvals.nodes import make_approval_request, make_decision_read, make_interrupt, route_after_decision_read
from .memory.nodes import make_memory_recall
from .planning.continuation import GUARDED_NODES, Continuation
from .planning.nodes import (
    make_check,
    make_decide,
    make_dispatch,
    make_draft,
    make_no_replan_stop,
    make_replan,
    make_verify,
    route_after_approval_request,
    route_after_check,
    route_after_decide,
    route_after_dispatch,
    route_after_replan,
    route_after_verify,
)
from .ports import CaseServices
from .retrieval.nodes import make_retrieval
from .state import CaseState, CaseStatus
from .vendors.nodes import make_vendor_contact_and_wait

NODE_NAMES: tuple[str, ...] = (
    "draft",
    "dispatch",
    "check",
    "replan",
    "verify",
    "decide",
    "retrieval",
    "approval_request",
    "interrupt",
    "decision_read",
    "vendor_contact_and_wait",
    "memory_recall",
    "finalize",
)
# Which feature package owns each node (plan Section 11.3).
NODE_PACKAGES: dict[str, str] = {
    "draft": "desk.planning",
    "dispatch": "desk.planning",
    "check": "desk.planning",
    "replan": "desk.planning",
    "verify": "desk.planning",
    "decide": "desk.planning",
    "retrieval": "desk.retrieval",
    "approval_request": "desk.approvals",
    "interrupt": "desk.approvals",
    "decision_read": "desk.approvals",
    "vendor_contact_and_wait": "desk.vendors",
    "memory_recall": "desk.memory",
    "finalize": "desk.graph",
}
FIXED_FILE = Path(__file__).resolve().parent / "schemas" / "fixed.json"


def final_outcome(state: CaseState) -> str:
    """paid when gate made a payment, rejected when the controller or the proposal rejected, held otherwise."""
    seen = state.get("decision_seen")
    proposal = state.get("proposal")
    if seen is not None and seen.payment_id is not None:
        return "paid"
    if (seen is not None and seen.outcome == "rejected") or (
        proposal is not None and proposal.decision.value == "reject"
    ):
        return "rejected"
    return "held"


def make_finalize(services: CaseServices) -> Any:
    def finalize(state: CaseState) -> dict[str, Any]:
        case_id = state.get("case_id")
        if state.get("status") == CaseStatus.PARKED:
            if case_id is not None:
                services.cases.set_status(case_id, CaseStatus.PARKED, park_reason=state.get("park_reason"))
            return {}
        if case_id is not None:
            services.cases.set_status(case_id, CaseStatus.FINALIZED, final_outcome=final_outcome(state))
        return {"status": CaseStatus.FINALIZED}

    return finalize


def build_case_graph(services: CaseServices, *, without_replan: bool = False) -> StateGraph[CaseState]:
    """Build the release graph, or the evaluation variant whose revision routes end at a park."""
    graph: StateGraph[CaseState] = StateGraph(CaseState)
    nodes = {
        "draft": make_draft(services),
        "dispatch": make_dispatch(services),
        "check": make_check(services),
        "replan": make_replan(services),
        "verify": make_verify(services),
        "decide": make_decide(services),
        "retrieval": make_retrieval(services),
        "approval_request": make_approval_request(services),
        "interrupt": make_interrupt(services),
        "decision_read": make_decision_read(services),
        "vendor_contact_and_wait": make_vendor_contact_and_wait(services),
        "memory_recall": make_memory_recall(services),
        "finalize": make_finalize(services),
    }
    # What the steps of a plan establish lives in the memory of one segment (ADR 0064).
    continuation = Continuation(services)
    for name in GUARDED_NODES:
        nodes[name] = continuation.guarded(name, nodes[name])
    revision_target = "replan"
    if without_replan:
        revision_target = "park_without_replan"
        del nodes["replan"]
        nodes[revision_target] = make_no_replan_stop(services)
    for name, action in nodes.items():
        graph.add_node(name, action)
    graph.add_edge(START, "memory_recall")
    graph.add_edge("memory_recall", "draft")
    graph.add_conditional_edges(
        "draft",
        lambda state: "finalize" if state.get("status") == CaseStatus.PARKED else "dispatch",
        ["dispatch", "finalize"],
    )
    graph.add_conditional_edges("dispatch", route_after_dispatch, ["retrieval", "vendor_contact_and_wait", "check"])
    graph.add_edge("retrieval", "check")
    graph.add_edge("vendor_contact_and_wait", "check")
    graph.add_conditional_edges(
        "check",
        route_after_check,
        {"replan": revision_target, "dispatch": "dispatch", "verify": "verify", "finalize": "finalize"},
    )
    if without_replan:
        graph.add_edge(revision_target, "finalize")
    else:
        graph.add_conditional_edges("replan", route_after_replan, ["dispatch", "finalize"])
    graph.add_conditional_edges(
        "verify", route_after_verify, {"decide": "decide", "replan": revision_target, "finalize": "finalize"}
    )
    graph.add_conditional_edges("decide", route_after_decide, ["approval_request", "finalize"])
    graph.add_conditional_edges("approval_request", route_after_approval_request, ["interrupt", "finalize"])
    graph.add_edge("interrupt", "decision_read")
    graph.add_conditional_edges(
        "decision_read",
        route_after_decision_read,
        {"interrupt": "interrupt", "replan": revision_target, "finalize": "finalize"},
    )
    graph.add_edge("finalize", END)
    return graph


def compile_case_graph(
    services: CaseServices, checkpointer: BaseCheckpointSaver[Any], *, without_replan: bool = False
) -> Any:
    """The compiled case graph; a checkpointer is required, never optional."""
    return build_case_graph(services, without_replan=without_replan).compile(checkpointer=checkpointer)


def thread_config(case_id: str) -> dict[str, Any]:
    """The checkpoint thread of a case: `case:<uuid>`."""
    return {"configurable": {"thread_id": f"case:{case_id}"}}


def load_fixed() -> dict[str, Any]:
    """The node list and schema digests recorded in M3."""
    loaded: dict[str, Any] = json.loads(FIXED_FILE.read_text(encoding="utf-8"))
    return loaded
