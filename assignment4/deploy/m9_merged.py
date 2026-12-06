"""T-GATE-97: the cross-feature checks rerun on the merged M9 build, on this session's own Docker Compose stack.

    uv run --no-sync python -m deploy.m9_merged --out DIR --model-key-file PATH [--row ID]... [--double]
        [--browser PATH] [--ceiling-usd 0.50] [--max-model-calls 600] [--no-build]

The rows (planning/TEST_PLAN.md, header rule 7, ADR 0017 item 11): T-PLAN-11, T-HITL-09, T-HITL-13, T-A2A-01,
T-A2A-07, T-A2A-11 and T-MEM-01. Each runs its own pass condition with the harness of its feature milestone, reused
here, on a stack with every feature merged: the agent wiring of desk (the M4 planner and reviser, M5 retrieval, M6
approvals, M7 vendor contact over A2A to the real counterparty, M8 memory) and the pinned model routes of desk and
of the vendor agents. What changes against the feature milestones:

- T-PLAN-11 (M4 used a fixture table for M7's reply): the case is held at the vendor-wait node of the real A2A
  contact. counterparty is paused (`docker pause`) before the upload, so desk's send hangs inside the vendor node;
  once the round's row is stored desk is killed (`docker kill --signal KILL`), which leaves the case open with its
  checkpoint at vendor_contact_and_wait. The changed arm closes the purchase order of a completed step; then
  counterparty is unpaused, desk started and desk's tick resumes the case from its checkpoint. The control arm does
  the same without the change. No test-only wiring is used;
- T-HITL-09 and T-HITL-13 (M6 ran them on the rules-only baseline): deploy/m6_checks.part_browser and
  deploy/m6_seam.t_hitl_13 act on cases that the live agent brought to an approval request. part_browser also runs
  its payment-run probe and T-HITL-14, whose files are kept but are not part of this check. Each row makes at most
  its cases and spares of uploads (ESTIMATE), and take_case is given the tasks of the route it looks for
  (HITL_TASKS, PAYMENT_RUN_TASKS);
- T-A2A-01 and T-A2A-11 (trace part): deploy/m7_live's criteria over one harness run of three tasks, one per persona
  (C10-c cooperative dev-027, C10-c stubborn dev-115, and dev-040 whose vendor is set to the hostile persona as in
  M7); the static part of T-A2A-11 is scripts/a2a_static_checks.py;
- T-A2A-07: deploy/m7_checks.Runner.check_answers with the live models. M7's off-template case put a credit-memo
  topic into the plan through the test-only planner double; here the real planner and counterparty reach it: dev-024
  (C11-a, remit-to account differs from the vendor master, stubborn vendor) gets a vendor dispute on the bank details
  (planner rule 6), and the stubborn persona asks for a remittance advice on that topic (counterparty.rules), a code
  no desk template answers. Its "0 replies" criterion reads that topic (off_template_criteria);
- T-MEM-01: deploy/m8_live.run_trial, three trials (twin, session 1, restart keeping volumes, session 2).

Each row starts on a fresh database (`docker compose down -v`, then up), because a development task is uploaded once
per database. The tick container is stopped, so only this runner ticks. Each result, <row>.json in --out, names the
row, the commit, whether the tree was clean, the run id, the measured values against each criterion, the case and
trace ids, and a scan of those traces (merged_scan): the merged nodes that ran (planner, reviser, vendor contact and
wait, approval wait and resume, memory recall), 0 stub node names, 0 labelled-double or stub markers, model-call
records that report the pinned provider model id, and no double on the stack (desk's provider mode is the SDK
default, no base-URL override in desk's or counterparty's environment, no model-double container, desk's image
without the test-only wiring), with every vendor-agent model call on a model of counterparty's pinned routes.

Overlays: deploy/compose/compose.yaml and one override that this runner writes into --out (DB_PORT_OVERRIDE), which
publishes the database on 127.0.0.1 for the eval_ro reads and changes no image and no wiring. compose.eval.yaml is
not used: it builds desk from the evaluation context with the test-only wiring of tests/wiring. Every image is the
production image (staged with test_wiring=False): desk runs its one wiring, the agent with the model reader, A2A
vendor contact and memory; no variable of the test-only wiring is passed, and check_wiring stops the run unless
desk's health shows the production image, the agent wiring, the model reader and no ignored test-only variable.
With --double the same images and flow run with deploy/compose/compose.double.yaml and the labelled model double
(deploy/model_double.py) answering every model call, its intake reader keyed on each development invoice's gold
facts and its clause reader scripted with deploy/m8_checks' clause pool; every result is then marked a dry run that
cannot pass the check.

Bounds: as few cases per row as its condition needs (ESTIMATE), a hard cap on model calls over the whole run (desk's
started attempts plus the vendor agents' calls, read from telemetry) and a list-price ceiling; the meter is read
before each case and printed at the end. The key file is passed by path and never opened here. --out must lie
outside the repository; no secret value is written.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[1]
for _path in (ASSIGNMENT, ASSIGNMENT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from deploy import (  # noqa: E402
    build_context,
    compose_prepare,
    compose_up,
    local_secrets,
    m6_checks,
    m6_seam,
    m7_checks,
    m7_live,
    m8_checks,
    m8_live,
    stackenv,
)
from deploy.m3_checks import CheckError, scrub  # noqa: E402
from evals.harness.spend import SpendGuard  # noqa: E402

SCHEMA = "a4-m9-merged-result/1"
CHECK = "T-GATE-97"
ROWS = ("T-PLAN-11", "T-HITL-09", "T-HITL-13", "T-A2A-01", "T-A2A-07", "T-A2A-11", "T-MEM-01")
PROJECT_PREFIX = "csci599-a4-m9-merged"
LIVE_FILES = ("compose.yaml",)
DOUBLE_FILE = "compose.double.yaml"
# The one override of the run, written into --out: it publishes the database on 127.0.0.1 for the eval_ro reads, as
# compose.eval.yaml does, and nothing else. compose.eval.yaml itself is not used: since the test-only wiring moved to
# tests/wiring it builds desk from the evaluation context (build/deploy-images/desk-eval), and this check runs the
# production image of every service.
DB_PORT_OVERRIDE_NAME = "compose.m9-merged-db-port.yaml"
DB_PORT_OVERRIDE = (
    "# T-GATE-97 (deploy/m9_merged.py): publishes the database for the eval_ro reads; changes no image or wiring.\n"
    "services:\n"
    "  db:\n"
    "    ports:\n"
    '      - "127.0.0.1:${A4_EVAL_DB_HOST_PORT:-55434}:5432"\n'
)
MODEL_READER_LABEL = m8_live.MODEL_READER_LABEL
PROVIDER_MODE_LIVE = "default_provider_sdk"
# What desk's health endpoint says of the test-only wiring in the production image (desk.casework.image_wiring).
PRODUCTION_IMAGE_WIRING = "absent: production image"
# The variables of the test-only wiring (desk.casework.TEST_ONLY_VARIABLES): never passed to this run's stack.
TEST_ONLY_VARIABLES = (
    "A4_CASE_WIRING",
    "A4_READER",
    "A4_VENDOR_CONTACT",
    "A4_PLANNER_DOUBLE",
    "A4_A2A_KILL_POINT",
    "A4_MEMORY_ABLATION",
)
# The vendor agents' pinned model routes (ADR 0091, item 10), which the counterparty image is built with.
VENDOR_ROUTES_FILE = ASSIGNMENT / "src" / "counterparty" / "model_routes.json"
DRY_RUN_LABEL = "DRY RUN with the labelled model double (deploy/model_double.py); cannot pass T-GATE-97"
LIVE_LABEL = "evaluation run on the local Docker Compose stack with the pinned live models"
FIXTURE_USERS = {
    "A4_HARNESS_CLERK": m6_checks.CLERK[0],
    "A4_HARNESS_CLERK_PASSWORD": m6_checks.CLERK[1],
    "A4_HARNESS_CONTROLLER": m6_checks.CONTROLLER[0],
    "A4_HARNESS_CONTROLLER_PASSWORD": m6_checks.CONTROLLER[1],
}

# T-PLAN-11: a C10-c task whose receipts mismatch makes the reviser open a vendor dispute.
PLAN_11_TASK = "dev-027"
PLAN_11_ARMS = ("changed", "control")
# T-A2A-01: one task per persona (deploy/m7_live.TASKS and HOSTILE_TASK).
A2A_01_TASKS = ("dev-027", "dev-115")
# T-A2A-07's off-template question: a C11-a task (the remit-to account differs from the vendor master) whose vendor is
# stubborn. The planner opens a vendor dispute on the bank details (planner rule 6), and the stubborn persona asks for
# a remittance advice, a reference outside desk's templates (counterparty.rules.stubborn_rule).
OFF_TEMPLATE_TASK = "dev-024"
OFF_TEMPLATE_TOPIC = "bank_details"
# The dry run only: the labelled double's planner writes its default order, which holds no vendor dispute, so for the
# off-template case it is scripted to follow planner rule 6 (the dispute right after the order step). The live planner
# is not scripted.
OFF_TEMPLATE_DRY_STEPS = (
    "load_purchase_order",
    "open_vendor_dispute",
    "load_receipts",
    "fetch_terms",
    "compute_payable",
)
# T-HITL-09 and T-HITL-13: development tasks whose gold is a full payment, first the plain ones (C01), then the early
# payment discounts (C07), the matched references (C09-a), the references matched to another purchase order after a
# revision (C09-b, no vendor contact) and the superseding amendments paid in full (C05-c). The payment-run tasks are a
# list of their own, for part_browser's probe. Both rows draw from the one pool, so it holds every case and spare of
# the two rows when some cases park.
HITL_TASKS = (
    *("dev-004", "dev-005", "dev-021", "dev-057"),
    *("dev-003", "dev-038", "dev-041", "dev-044", "dev-046", "dev-050", "dev-056", "dev-082", "dev-105", "dev-111"),
    *("dev-047", "dev-109", "dev-110"),
    *("dev-011", "dev-064", "dev-072"),
    *("dev-018", "dev-106"),
)
PAYMENT_RUN_TASKS = ("dev-013", "dev-048", "dev-053", "dev-061", "dev-078", "dev-100")
# How long m6_seam.wait_for keeps ticking for a case of the live run (ADR 0129). The first run's more_evidence case
# (T-HITL-13) replanned and ran its whole plan again over about 10 seconds of model calls after the six ticks had
# ended; a whole plan of the live models took up to about 60 seconds in the M7 and M8 records.
SETTLE_SECONDS = 240.0

# List price per session from the M7 and M8 cost records (m7-final-index-20261201.md: USD 0.0295 for 7 tasks plus the
# hostile one; m8-t-mem-01-7b665063-20261202/t-mem-01.json: USD 0.0378 for 3 trials of 3 sessions).
USD_PER_SESSION = Decimal("0.0045")
CALLS_PER_SESSION = 15
# Sessions per row: the cases the row's condition needs, and the spares a live plan may cost (a case that does not reach
# the wanted approval request is replaced by the next task).
ESTIMATE: dict[str, tuple[int, int, str]] = {
    "T-PLAN-11": (2, 0, "a changed arm and a control, each one C10-c case with a vendor round and a revision"),
    "T-HITL-09": (7, 5, "four outcomes, part_browser's payment-run probe and the two cases of T-HITL-14"),
    "T-HITL-13": (6, 3, "four refused posts, one valid lower amount and one listed need"),
    "T-A2A-01": (3, 0, "one task per persona; T-A2A-11's trace part reads the same run"),
    "T-A2A-07": (3, 0, "a stubborn and a cooperative case, and the off-template case"),
    "T-A2A-11": (0, 0, "the frames of the T-A2A-01 run and the static scan, no further session"),
    "T-MEM-01": (9, 0, "three trials of a twin, session 1 and session 2"),
}
# The merged nodes each row must show in its traces (planner = draft, reviser = replan, the vendor contact and its
# wait, the approval wait and its resume, the memory recall). The approval_request graph node writes no trace record of
# its own (gate records the packet as packet_render), and decision_read writes one only for a more-evidence decision, so
# the approval wait shows as interrupt, and its resume as interrupt running again after gate's recorded decision
# (desk.approvals.nodes records each run of interrupt, check T-HITL-10): merged_scan's resume criterion.
REQUIRED_NODES: dict[str, frozenset[str]] = {
    "T-PLAN-11": frozenset({"draft", "replan", "vendor_contact_and_wait", "check"}),
    "T-HITL-09": frozenset({"draft", "replan", "interrupt"}),
    "T-HITL-13": frozenset({"draft", "replan", "interrupt"}),
    "T-A2A-01": frozenset({"draft", "vendor_contact_and_wait"}),
    "T-A2A-07": frozenset({"draft", "replan", "vendor_contact_and_wait"}),
    "T-A2A-11": frozenset({"draft", "vendor_contact_and_wait"}),
    "T-MEM-01": frozenset({"memory_recall", "draft", "interrupt"}),
}
# A node name that only a stub or a test-only graph has: the no-replan ablation's park (desk.graph.build_case_graph).
STUB_NODE_NAMES = frozenset({"park_without_replan"})
# Text that a stub, a labelled double or a test-only wiring writes into what it produces.
MARKERS = (
    "msg_testdouble_",  # deploy/model_double.REPLY_ID_PREFIX
    "TEST DOUBLE",
    "M3 stub",  # desk.ports.STUB_LABEL
    "test-only wiring",
)


class RunStoppedError(RuntimeError):
    """A bound was reached or the stack is not as a row needs; the row is recorded as not passed with the reason."""


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def stamp() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def criterion(name: str, passed: bool, **detail: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), **detail}


# ---------------------------------------------------------------------------------------------------------
# Pure parts (tests/test_app_m9_merged.py)


def estimate(rows: Sequence[str]) -> dict[str, Any]:
    """The sessions, model calls and list-price cost a live run of the rows is expected to take."""
    per_row: dict[str, dict[str, Any]] = {}
    for row in rows:
        sessions, spare, why = ESTIMATE[row]
        per_row[row] = {
            "sessions": sessions,
            "spare_sessions": spare,
            "usd": str(USD_PER_SESSION * sessions),
            "usd_with_spares": str(USD_PER_SESSION * (sessions + spare)),
            "model_calls": sessions * CALLS_PER_SESSION,
            "why": why,
        }
    sessions = sum(item["sessions"] for item in per_row.values())
    spares = sum(item["spare_sessions"] for item in per_row.values())
    return {
        "basis": f"USD {USD_PER_SESSION} and about {CALLS_PER_SESSION} model calls per session at list price,"
        " from the M7 and M8 cost records",
        "rows": per_row,
        "sessions": sessions,
        "usd": str(USD_PER_SESSION * sessions),
        "usd_with_spares": str(USD_PER_SESSION * (sessions + spares)),
        "model_calls": sessions * CALLS_PER_SESSION,
    }


@dataclass(frozen=True)
class Reading:
    usd: Decimal = Decimal(0)
    calls: int = 0

    def __add__(self, other: Reading) -> Reading:
        return Reading(self.usd + other.usd, self.calls + other.calls)

    def __sub__(self, other: Reading) -> Reading:
        return Reading(self.usd - other.usd, self.calls - other.calls)

    def as_json(self) -> dict[str, Any]:
        return {"usd": str(self.usd), "model_calls": self.calls}


@dataclass
class Meter:
    """The run's meter over several fresh databases: what earlier stacks spent, plus the current stack's reading."""

    ceiling_usd: Decimal
    max_calls: int
    read: Callable[[], Reading]
    banked: Reading = field(default_factory=Reading)
    reserve_usd: Decimal = Decimal("0.02")
    reserve_calls: int = 40
    refused: str | None = None

    def total(self) -> Reading:
        try:
            current = self.read()
        except Exception:  # a stack that is down holds nothing beyond what was banked
            current = Reading()
        return self.banked + current

    def bank(self) -> None:
        """Called before the current database is removed."""
        self.banked = self.total()

    def admit(self, cases: int = 1) -> None:
        """Refuses the next cases when they could pass the call cap or the ceiling."""
        if self.refused is not None:
            raise RunStoppedError(self.refused)
        now = self.total()
        if now.calls + cases * self.reserve_calls > self.max_calls:
            self.refused = f"the model-call cap: {now.calls} made, {cases} more case(s) could pass {self.max_calls}"
        elif now.usd + cases * self.reserve_usd > self.ceiling_usd:
            self.refused = f"the ceiling: USD {now.usd} metered, {cases} more case(s) could pass {self.ceiling_usd}"
        if self.refused is not None:
            raise RunStoppedError(self.refused)


def walk_text(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield str(key)
            yield from walk_text(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from walk_text(item)


def merged_scan(
    traces: Sequence[Mapping[str, Any]],
    plans: Mapping[str, Sequence[Mapping[str, Any]]],
    *,
    required: frozenset[str],
    routes: Sequence[str],
    doubles: Mapping[str, Any],
    vendor_routes: Sequence[str] = (),
    test_wiring: Sequence[str] = (),
) -> dict[str, Any]:
    """Whether the traces of a row's cases show the merged nodes and no stub or labelled double on their paths.

    traces holds one entry per case as deploy/m8_live.case_trace writes it (case_id, trace rows with trace_table, id
    and payload, a2a_frames, vendor_agent_events); plans maps a case id to its stored plan versions; doubles is the
    stack's evidence (stack_doubles); routes are desk's pinned models, vendor_routes the vendor agents' pinned models
    (counterparty's model_routes.json); test_wiring lists any test-only wiring the row switched on."""
    nodes: set[str] = set()
    ids: list[str] = []
    desk_calls: list[dict[str, Any]] = []
    vendor_calls: list[dict[str, Any]] = []
    marker_hits = dict.fromkeys(MARKERS, 0)
    drafts: dict[str, bool] = {}
    revisions: list[dict[str, Any]] = []
    resumed: set[str] = set()
    for case in traces:
        case_id = str(case.get("case_id"))
        draft_calls = 0
        decided_at: int | None = None
        for position, row in enumerate(case.get("trace") or []):
            payload = row.get("payload") or {}
            ids.append(str(row.get("id")))
            if payload.get("node") == "decision" and payload.get("tool") == "record_decision" and decided_at is None:
                decided_at = position
            if payload.get("node") == "interrupt" and decided_at is not None and position > decided_at:
                resumed.add(case_id)
            node = payload.get("node")
            if node:
                nodes.add(str(node))
            if row.get("trace_table") == "telemetry.model_calls":
                desk_calls.append(
                    {
                        "case_id": case_id,
                        "id": str(row.get("id")),
                        "node": node,
                        "outcome": payload.get("outcome"),
                        "requested": payload.get("model_requested"),
                        "reported": payload.get("model_reported"),
                    }
                )
                if node == "draft" and payload.get("outcome") == "ok":
                    draft_calls += 1
        for event in case.get("vendor_agent_events") or []:
            ids.append(str(event.get("event_id")))
            if event.get("kind") == "model_call":
                payload = event.get("payload") or {}
                vendor_calls.append(
                    {
                        "task_id": event.get("task_id"),
                        "id": str(event.get("event_id")),
                        "outcome": payload.get("outcome"),
                        "requested": payload.get("model_requested"),
                        "reported": payload.get("model_reported"),
                    }
                )
        if case.get("a2a_frames"):
            ids += [str(frame.get("frame_id")) for frame in case["a2a_frames"]]
        for text in walk_text([case.get("trace"), case.get("vendor_agent_events"), case.get("a2a_frames")]):
            for marker in MARKERS:
                if marker in text:
                    marker_hits[marker] += 1
        versions = sorted(plans.get(case_id) or [], key=lambda item: int(item["version"]))
        drafts[case_id] = bool(versions) and versions[0].get("written_by") == "planner" and draft_calls > 0
        revisions += [
            {"case_id": case_id, "version": int(item["version"]), "written_by": item.get("written_by")}
            for item in versions[1:]
        ]
    for marker in MARKERS:
        marker_hits[marker] += sum(1 for text in walk_text(plans) if marker in text)
    pinned = set(routes)
    wrong_desk = [
        call
        for call in desk_calls
        if call["outcome"] == "ok" and (call["reported"] != call["requested"] or call["requested"] not in pinned)
    ]
    vendor_pinned = set(vendor_routes)
    wrong_vendor = [
        call
        for call in vendor_calls
        if call["outcome"] == "ok" and (call["reported"] != call["requested"] or call["requested"] not in vendor_pinned)
    ]
    on_stack = [
        name
        for name, present in (
            ("desk's provider mode is not the SDK default", doubles.get("provider_mode") != PROVIDER_MODE_LIVE),
            ("a base-URL override in a service's environment", bool(doubles.get("base_url_overrides"))),
            ("a model-double container on the stack", bool(doubles.get("model_double_container"))),
            ("model-double exchanges", bool(doubles.get("double_exchanges"))),
            ("desk's image carries the test-only wiring", doubles.get("test_wiring") != PRODUCTION_IMAGE_WIRING),
        )
        if present
    ]
    reviser_revisions = [item for item in revisions if item["written_by"] == "reviser"]
    criteria = [
        criterion("the merged nodes ran", required <= nodes, required=sorted(required), seen=sorted(nodes)),
        criterion(
            "every case's first plan version was written by the planner from a model call of its trace",
            bool(drafts) and all(drafts.values()),
            cases=drafts,
        ),
        criterion(
            "a revision was written by the reviser",
            "replan" not in required or bool(reviser_revisions),
            revisions=revisions,
        ),
        criterion(
            "the approval wait resumed: interrupt ran again after a recorded decision",
            "interrupt" not in required or bool(resumed),
            cases=sorted(resumed),
        ),
        criterion("0 stub node names", not nodes & STUB_NODE_NAMES, found=sorted(nodes & STUB_NODE_NAMES)),
        criterion(
            "0 stub or labelled-double markers in the traces and plans", not any(marker_hits.values()), hits=marker_hits
        ),
        criterion(
            "every model-call record reports the provider's model id of a pinned route",
            bool(desk_calls) and not wrong_desk and not wrong_vendor,
            desk_calls=len(desk_calls),
            vendor_calls=len(vendor_calls),
            pinned_routes=sorted(pinned),
            vendor_pinned_routes=sorted(vendor_pinned),
            wrong=[*wrong_desk, *wrong_vendor][:20],
        ),
        criterion(
            "0 labelled doubles or test-only wiring on the stack and on the row's paths",
            not on_stack and not test_wiring,
            on_stack=on_stack,
            test_wiring=list(test_wiring),
        ),
    ]
    return {
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
        "nodes_seen": sorted(nodes),
        "trace_ids": ids,
        "model_calls": {"desk": len(desk_calls), "vendor_agents": len(vendor_calls)},
    }


def recheck_coverage(prefix: Sequence[Mapping[str, Any]], events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """What the recheck events after the wait cover against the completed steps of the checkpoint, and which
    predicates they found changed. prefix: steps with index, kind and expects; events: m4-wait-recheck/1 data with
    the step index."""
    expected = [(int(s["index"]), str(s["kind"]), str(p["predicate"])) for s in prefix for p in s["expects"]]
    observed = [
        (int(e["step_index"]), str(e["data"].get("step_kind")), str(p.get("predicate")))
        for e in events
        for p in e["data"].get("predicates") or []
    ]
    changed = [
        {
            "step_index": int(e["step_index"]),
            "predicate": p.get("predicate"),
            "before": p.get("before"),
            "after": p.get("observed"),
        }
        for e in events
        for p in e["data"].get("predicates") or []
        if not p.get("held")
    ]
    return {
        "expected": expected,
        "observed": observed,
        "every_step_rechecked": bool(expected) and expected == observed,
        "changed": changed,
    }


def plan_11_criteria(arms: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The pass condition of T-PLAN-11 over the two arms' records."""
    changed, control = arms.get("changed") or {}, arms.get("control") or {}

    def held(arm: Mapping[str, Any]) -> bool:
        return bool(arm.get("checkpoint_next") == ["vendor_contact_and_wait"] and arm.get("case_status") == "open")

    def resumed(arm: Mapping[str, Any]) -> bool:
        return bool((arm.get("tick_item") or {}).get("resumed") == "from its last checkpoint")

    change = changed.get("change") or {}
    mismatches = list(changed.get("world_change_mismatches") or [])
    first = mismatches[0] if mismatches else {}
    return [
        criterion(
            "each case was held at the vendor-wait node and resumed by the tick from its checkpoint",
            all(held(arm) and resumed(arm) for arm in (changed, control)),
            held={name: held(arm) for name, arm in arms.items()},
            resumed={name: resumed(arm) for name, arm in arms.items()},
        ),
        criterion(
            "the changed case records 1 mismatch with source world change naming that step and predicate",
            len(mismatches) == 1
            and bool(change)
            and first.get("detected_by") == "recheck"
            and first.get("step_index") == change.get("step_index")
            and first.get("predicate") == change.get("predicate"),
            change=change,
            mismatches=mismatches,
        ),
        criterion(
            "then a new plan version whose trigger is that mismatch",
            bool(first)
            and first.get("child_version") is not None
            and int(first["child_version"]) == int(first.get("plan_version") or 0) + 1,
        ),
        criterion(
            "the control rechecks every completed step and records 0 world-change mismatches",
            bool((control.get("coverage") or {}).get("every_step_rechecked"))
            and not control.get("world_change_mismatches"),
            coverage=control.get("coverage"),
        ),
        criterion(
            "the recheck repeated no model call and no vendor exchange",
            all(
                arm.get("model_calls_during_recheck") == 0 and arm.get("frames_during_recheck") == 0
                for arm in (changed, control)
            ),
            counts={
                name: [arm.get("model_calls_during_recheck"), arm.get("frames_during_recheck")]
                for name, arm in arms.items()
            },
        ),
    ]


def row_result(
    row: str,
    *,
    identity: Mapping[str, Any],
    run_id: str,
    dry_run: bool,
    criteria: Sequence[Mapping[str, Any]],
    scan: Mapping[str, Any] | None,
    measured: Mapping[str, Any],
    cost: Mapping[str, Any],
    started: str,
    stopped: str | None = None,
) -> dict[str, Any]:
    """One row's result. A dry run, a stopped row or a missing scan never passes."""
    row_pass = bool(criteria) and all(item["pass"] for item in criteria)
    scan_pass = bool(scan and scan.get("pass"))
    return {
        "schema": SCHEMA,
        "check": CHECK,
        "row": row,
        "label": DRY_RUN_LABEL if dry_run else LIVE_LABEL,
        "dry_run": dry_run,
        "commit": identity.get("commit") or None,
        "clean_tree": bool(identity.get("commit")),
        "build_id": identity.get("build_id"),
        "run_id": run_id,
        "started_utc": started,
        "finished_utc": utc_now(),
        "stack": dict(identity),
        "criteria": list(criteria),
        "row_condition_pass": row_pass,
        "merged_scan": dict(scan) if scan else None,
        "measured": dict(measured),
        "cost": dict(cost),
        "stopped": stopped,
        "pass": row_pass and scan_pass and not dry_run and stopped is None,
    }


def vendor_routes(path: Path = VENDOR_ROUTES_FILE) -> list[str]:
    """The model ids of the vendor agents' pinned routes (primary and fallback)."""
    routes = json.loads(path.read_text(encoding="utf-8"))
    return sorted({str(route["model"]) for route in routes.values() if isinstance(route, dict) and "model" in route})


def question_needs(frames: Sequence[Mapping[str, Any]]) -> list[str]:
    """The reference codes that the input-required frames of a case ask for (the `question/1` data part)."""
    needs: list[str] = []
    for frame in frames:
        if frame.get("task_state") != "TASK_STATE_INPUT_REQUIRED":
            continue
        result = ((frame.get("payload") or {}).get("response") or {}).get("result") or {}
        message = ((result.get("task") or {}).get("status") or {}).get("message") or {}
        for part in message.get("parts") or []:
            data = part.get("data") if isinstance(part, Mapping) else None
            if isinstance(data, Mapping) and data.get("needs"):
                needs.append(str(data["needs"]))
    return needs


def off_template_criteria(
    needs: Sequence[str], templates: Sequence[str], purposes: Sequence[str], topic: str
) -> list[dict[str, Any]]:
    """T-A2A-07's off-template part on the real planner and counterparty: the stubborn vendor asks for a reference
    that no desk template answers, and desk sends nothing after its opening on that topic (0 replies)."""
    outside = [need for need in needs if need not in templates]
    return [
        criterion(
            "the stubborn vendor asks for a reference outside the desk's templates",
            bool(outside),
            needs=list(needs),
            templates=sorted(templates),
            topic=topic,
        ),
        criterion(
            "0 replies to the off-template question",
            bool(purposes) and all(purpose == "opening" for purpose in purposes),
            messages=list(purposes),
        ),
    ]


def base_url_names(env_lines: Sequence[str]) -> list[str]:
    """The names, never the values, of the base-URL overrides in a container's environment."""
    names = [line.partition("=")[0] for line in env_lines]
    return sorted(name for name in names if name.endswith("_BASE_URL") and not name.startswith("A4_"))


# ---------------------------------------------------------------------------------------------------------
# The stack


class MergedLive(m8_live.Live):
    """This session's stack, as deploy/m8_live.Live drives it, with the build, the double and the checks of the merged
    wiring added. The deploy/m7_checks and deploy/m6_checks adapters below delegate to it."""

    def __init__(self, out: Path, key_file: Path, *, double: bool) -> None:
        super().__init__(out, key_file)
        if not self.project.startswith(PROJECT_PREFIX):
            raise m8_live.LiveRunError(f"A4_COMPOSE_PROJECT must start with {PROJECT_PREFIX}")
        self.double = double
        self.db_override = out / DB_PORT_OVERRIDE_NAME
        self.reader_replies: list[dict[str, Any]] | None = None
        self.build_env: dict[str, str] = {}
        self.identity: dict[str, Any] = {}
        self.meter: Meter | None = None
        self.m7 = MergedM7Stack(ASSIGNMENT, out, dict(os.environ))
        self.m7.live = self

    # Commands
    def files(self) -> list[str]:
        """compose.yaml, the run's database-port override and, on the dry run, compose.double.yaml."""
        if not self.db_override.is_file():
            self.db_override.parent.mkdir(parents=True, exist_ok=True)
            self.db_override.write_text(DB_PORT_OVERRIDE, encoding="ascii")
        names = [*LIVE_FILES, *([DOUBLE_FILE] if self.double else [])]
        paths = [str(ASSIGNMENT / "deploy" / "compose" / name) for name in names]
        return [paths[0], str(self.db_override), *paths[1:]]

    def env(self) -> dict[str, str]:
        """This process's environment without failure injection and without any variable of the test-only wiring
        (compose.yaml passes none of them to desk; they are dropped so that no evaluation setting reaches a command)."""
        base = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("A4_FAULTS") and name not in TEST_ONLY_VARIABLES
        }
        base["A4_MODEL_KEY_FILE_HOST"] = str(self.key_file)
        base.update(self.build_env)
        return base

    def compose(self, *arguments: str, timeout: float = 600.0) -> str:
        files = [part for name in self.files() for part in ("-f", name)]
        return self.command("docker", "compose", "-p", self.project, *files, *arguments, timeout=timeout)

    def docker(self, *arguments: str, check: bool = True, timeout: float = 180.0) -> str:
        done = subprocess.run(
            ["docker", *arguments], cwd=ASSIGNMENT, env=self.env(), capture_output=True, text=True, timeout=timeout
        )
        if check and done.returncode != 0:
            raise RunStoppedError(f"docker {' '.join(arguments[:3])} failed: {done.stderr.strip()[-300:]}")
        return done.stdout

    def container(self, service: str) -> str:
        return stackenv.container(os.environ, service)

    # Build
    def build(self, *, rebuild: bool) -> dict[str, Any]:
        """Stages the production contexts (no test wiring, live or dry) and builds the images, or reads the existing
        images' build id; then pins the image ids that the status pages show."""
        commit, note = build_context.source_commit(ASSIGNMENT)
        if rebuild:
            staged = build_context.stage_images(
                ASSIGNMENT,
                compose_prepare.COMPOSE_IMAGES,
                build_context.subprocess_exporter(ASSIGNMENT),
                test_wiring=False,
            )
            local_secrets.ensure()
            local_secrets.ensure_vendor_tokens()
            build_id = staged.build_id
            self.build_env = {"A4_BUILD_ID": build_id, "A4_BUILD_COMMIT": commit}
            self.compose("build", timeout=3600)
        else:
            lines = json.loads(
                self.docker("image", "inspect", "--format", "{{json .Config.Env}}", f"{self.project}-desk") or "[]"
            )
            build_id = compose_up.build_id_from_env([str(line) for line in lines]) or ""
            if not build_id:
                raise RunStoppedError(f"the image {self.project}-desk carries no build id; build it first")
            self.build_env = {"A4_BUILD_ID": build_id, "A4_BUILD_COMMIT": commit}
        images = {}
        for service in compose_up.DIGEST_SERVICES:
            image = compose_up.parse_image_id(
                self.docker("image", "inspect", "--format", "{{.Id}}", f"{self.project}-{service}")
            )
            if image is None:
                raise RunStoppedError(f"no local image {self.project}-{service}")
            images[service] = image
            self.build_env[compose_up.digest_variable(service)] = image
        self.identity = {
            "project": self.project,
            "build_id": build_id,
            "commit": commit,
            "commit_note": note,
            "image_ids": images,
            "test_wiring_in_images": False,
            "compose_files": [
                str(Path(name).relative_to(ASSIGNMENT)) if Path(name).is_relative_to(ASSIGNMENT) else Path(name).name
                for name in self.files()
            ],
            "db_port_override": DB_PORT_OVERRIDE,
            "overlay_note": "the production images of compose.yaml; the run's override publishes the database on"
            " 127.0.0.1 for eval_ro and changes no image or wiring; compose.eval.yaml (desk-eval image) is not used"
            + (
                "; compose.double.yaml points desk and counterparty at the labelled model double" if self.double else ""
            ),
            "wiring": {
                "desk": "the production image's one wiring: the agent with the model reader and A2A vendor contact",
                "test_only_variables": "none passed (" + ", ".join(TEST_ONLY_VARIABLES) + ")",
            },
        }
        return self.identity

    # Meter
    def reading(self) -> Reading:
        rows = self.rows(
            "SELECT (SELECT COALESCE(sum((payload->>'cost_usd')::numeric), 0)"
            " FROM telemetry.model_calls)::text AS desk,"
            " (SELECT COALESCE(sum((payload->>'cost_usd')::numeric), 0) FROM telemetry.vendor_agent_events"
            " WHERE kind = 'model_call')::text AS vendor,"
            " (SELECT count(*) FROM telemetry.trace_events WHERE kind = 'model_call_started') AS started,"
            " (SELECT count(*) FROM telemetry.vendor_agent_events WHERE kind = 'model_call') AS vendor_calls"
        )
        row = rows[0]
        return Reading(Decimal(row["desk"]) + Decimal(row["vendor"]), int(row["started"]) + int(row["vendor_calls"]))

    # Lifecycle
    def up(self, *, fresh: bool) -> dict[str, Any]:
        """Brings the stack up on a fresh database or on the volume it kept, checks the merged wiring, seeds the
        synthetic users; returns what m8_live.run_trial records of a stack."""
        import httpx

        if fresh and self.meter is not None:
            self.meter.bank()
        self.compose("down", *(["-v"] if fresh else []), timeout=300)
        self.docker("rm", "-f", self.m7.double_container, check=False)
        self.compose("up", "-d", "--no-build", timeout=1500)
        self.docker("stop", "-t", "10", self.container("tick"), check=False)
        self.m7.wait()
        if self.double:
            self.m7.start_double()
            self.m7.read_pool()
            self.m7.script({})
        desk = httpx.get(f"{stackenv.desk_url(os.environ)}/health", timeout=10).json()
        gate = httpx.get(f"{stackenv.gate_url(os.environ)}/health", timeout=10).json()
        self.check_wiring(desk)
        M6Compose(ASSIGNMENT, live=self).seed_users()
        return {
            "project": self.project,
            "build_id": desk.get("build_id"),
            "commit": desk.get("commit") or self.identity.get("commit"),
            "image_ids": self.identity.get("image_ids"),
            "memory": desk.get("memory"),
            "planning_provider": desk.get("planning_provider"),
            "process_started_at": {"desk": desk.get("process_started_at"), "gate": gate.get("process_started_at")},
        }

    def check_wiring(self, desk: Mapping[str, Any]) -> None:
        """desk runs the production image's wiring: the agent, the model reader, the A2A contact and memory, no
        test-only wiring in the image and no ignored test-only variable among its configuration problems."""
        if desk.get("test_wiring") != PRODUCTION_IMAGE_WIRING:
            raise RunStoppedError(f"desk's image is not the production image: test_wiring {desk.get('test_wiring')}")
        if desk.get("case_wiring") != "agent":
            raise RunStoppedError(f"desk runs the wiring {desk.get('case_wiring')}, not agent")
        if desk.get("reader") != MODEL_READER_LABEL:
            raise RunStoppedError(f"desk's reader is {desk.get('reader')}")
        ignored = [
            str(item)
            for item in desk.get("configuration_problems") or []
            if any(name in str(item) for name in TEST_ONLY_VARIABLES)
        ]
        if ignored or desk.get("planner_double") or "disabled" in str(desk.get("vendor_contact")):
            raise RunStoppedError(f"desk is configured with test-only wiring: {ignored}")
        if desk.get("memory") != m8_live.MEMORY_STATE["memory"]:
            raise RunStoppedError(f"desk's memory is {desk.get('memory')}")
        mode = (desk.get("planning_provider") or {}).get("mode")
        if (mode == PROVIDER_MODE_LIVE) == self.double:
            raise RunStoppedError(f"desk's provider mode is {mode} on a {'dry' if self.double else 'live'} run")

    def down(self) -> None:
        if self.meter is not None:
            self.meter.bank()
        self.docker("rm", "-f", self.m7.double_container, check=False)
        self.compose("down", "-v", timeout=300)

    # Evidence of doubles on the stack
    def stack_doubles(self) -> dict[str, Any]:
        import httpx

        desk = httpx.get(f"{stackenv.desk_url(os.environ)}/health", timeout=10).json()
        overrides = {}
        for service in ("desk", "counterparty"):
            lines = json.loads(
                self.docker("inspect", "--format", "{{json .Config.Env}}", self.container(service), check=False) or "[]"
            )
            names = base_url_names([str(line) for line in lines])
            if names:
                overrides[service] = names
        running = self.docker("ps", "-q", "--filter", f"name={self.m7.double_container}", check=False).strip()
        exchanges = 0
        double_ids = 0
        if running:
            with contextlib.suppress(Exception):
                found = httpx.get(f"{self.m7.double_url}/exchanges", timeout=10).json()
                items = found.get("exchanges", found) if isinstance(found, Mapping) else found
                exchanges = len(items)
                double_ids = sum(1 for text in walk_text(items) if text.startswith("msg_testdouble_"))
        return {
            "provider_mode": (desk.get("planning_provider") or {}).get("mode"),
            "routes": (desk.get("planning_provider") or {}).get("routes"),
            "base_url_overrides": overrides,
            "model_double_container": bool(running),
            "double_exchanges": exchanges,
            "double_reply_ids": double_ids,
            "test_wiring": desk.get("test_wiring"),
            "case_wiring": desk.get("case_wiring"),
            "reader": desk.get("reader"),
            "planner_double": desk.get("planner_double"),
            "vendor_contact": desk.get("vendor_contact"),
            "memory": desk.get("memory"),
        }

    def routes(self, doubles: Mapping[str, Any]) -> list[str]:
        return sorted({str(route.get("model")) for route in (doubles.get("routes") or {}).values()})

    def reader_script(self) -> list[dict[str, Any]]:
        """The dry run's keyed replies of the double's intake reader: for each development task and each session of a
        development sequence (T-MEM-01), the facts its gold invoice states, keyed on its invoice number and vendor code
        (as deploy/m3_final_checks.keyed_facts does), so that the production image's model reader reads each upload.
        Built once."""
        if self.reader_replies is None:
            from desk.reading import facts_from_spec

            invoices = [
                json.loads(path.read_text(encoding="utf-8"))["invoice"]
                for path in sorted((ASSIGNMENT / "evals" / "gold" / "dev").glob("dev-*.json"))
            ]
            for path in sorted((ASSIGNMENT / "evals" / "sequences" / "dev").glob("dev-s*.json")):
                sequence = json.loads(path.read_text(encoding="utf-8"))
                invoices += [item["gold"]["invoice"] for item in sequence["sessions"]]
            replies = []
            for invoice in invoices:
                replies.append(
                    {
                        "kind": "intake_reader",
                        "contains": [str(invoice["invoice_number"]), str(invoice["vendor_code"])],
                        "reply": facts_from_spec(dict(invoice)).facts.model_dump(mode="json"),
                    }
                )
            self.reader_replies = replies
        return self.reader_replies

    # Trace
    def case_traces(self, cases: Mapping[str, str]) -> list[dict[str, Any]]:
        """deploy/m8_live.case_trace of each case (case id to run id)."""
        return [m8_live.case_trace(self, case_id, run_id) for case_id, run_id in cases.items()]

    def plans(self, case_ids: Sequence[str]) -> dict[str, list[dict[str, Any]]]:
        found: dict[str, list[dict[str, Any]]] = {case_id: [] for case_id in case_ids}
        for row in self.rows(
            "SELECT case_id::text AS case_id, version, written_by, model_call_id::text AS model_call_id, plan"
            " FROM cases.plan_versions WHERE case_id::text = ANY(%s) ORDER BY case_id, version",
            [list(case_ids)],
        ):
            found[row["case_id"]].append(row)
        return found

    def case_run_ids(self, case_ids: Sequence[str]) -> dict[str, str]:
        found = dict.fromkeys(case_ids, "")
        for row in self.rows(
            "SELECT case_id::text AS case_id, min(run_id) AS run_id FROM telemetry.trace_events"
            " WHERE case_id::text = ANY(%s) AND run_id IS NOT NULL GROUP BY case_id",
            [list(case_ids)],
        ):
            found[row["case_id"]] = str(row["run_id"])
        return found

    def scan(self, row: str, case_ids: Sequence[str], test_wiring: Sequence[str] = ()) -> tuple[dict[str, Any], Any]:
        """The merged scan of a row's cases and the traces it read."""
        doubles = self.stack_doubles()
        traces = self.case_traces(self.case_run_ids(case_ids))
        scan = merged_scan(
            traces,
            self.plans(case_ids),
            required=REQUIRED_NODES[row],
            routes=self.routes(doubles),
            vendor_routes=vendor_routes(),
            doubles=doubles,
            test_wiring=test_wiring,
        )
        scan["stack_doubles"] = doubles
        return scan, traces

    def tick(self) -> dict[str, Any]:
        import httpx

        answer = httpx.post(
            f"{stackenv.desk_url(os.environ)}/internal/tick",
            headers={m6_seam.EDGE_TOKEN_HEADER: self.secret("edge_secret_tick")},
            timeout=600,
        )
        body: dict[str, Any] = answer.json() if answer.status_code == 200 else {"http_status": answer.status_code}
        return body


@dataclass
class MergedM7Stack(m8_checks.M8Stack):
    """deploy/m7_checks.M7Stack, as deploy/m8_checks.M8Stack extends it, on this run's stack: its compose files and
    environment come from MergedLive. On the dry run M8Stack's clause pool scripts the labelled double's clause reader
    (read_pool, script), as in M8's Compose checks, so that its cases can reach an approval request."""

    live: Any = None

    def env(self) -> dict[str, str]:
        return dict(self.live.env())

    def files(self, *extra: str) -> list[str]:
        return [*self.live.files(), *extra]

    def script_double(self, replies: Mapping[str, Any] | None = None) -> None:
        """Every script of the dry run's double also holds the intake reader's keyed replies (MergedLive.reader_script)
        and the clause pool, so that the production image's model reader and clause reader read each upload."""
        given = dict(replies or {})
        keyed = [*given.pop("keyed_replies", []), *self.live.reader_script()]
        pool = given.pop("clause_pool", None) or getattr(self, "pool", None) or []
        super().script_double({**given, "keyed_replies": keyed, **({"clause_pool": pool} if pool else {})})

    def placeholder_keys(self) -> None:
        """The dry run's placeholder key file is written by main, outside this adapter."""


@dataclass
class MergedM7Runner(m7_checks.Runner):
    """deploy/m7_checks.Runner for T-A2A-07 with the live models: the stubborn, cooperative and off-template cases
    only (M7's next-round case and two-line scenario belong to other checks), each case admitted by the meter. The
    off-template case is OFF_TEMPLATE_TASK on the production wiring: no planner double."""

    meter: Meter | None = None

    def task_case(self, task_id: str, label: str) -> tuple[str, dict[str, Any]]:
        if self.meter is not None:
            self.meter.admit()
        return super().task_case(task_id, label)

    def run_round_trips(self) -> None:
        if "stubborn" in self.cases:
            return
        for label, task in (("stubborn", m7_checks.STUBBORN_TASK), ("cooperative", m7_checks.COOPERATIVE_TASK)):
            case_id, answer = self.task_case(task, label)
            self.write(f"intake-{label}.json", {"task": task, "case_id": case_id, "intake": answer})
        dry = bool(getattr(getattr(self.stack, "live", None), "double", False))
        if dry:
            self.stack.script_double({"planner_steps": list(OFF_TEMPLATE_DRY_STEPS)})
        try:
            self.cases["off_template"], answer = self.task_case(OFF_TEMPLATE_TASK, "off_template")
        finally:
            if dry:
                self.stack.script_double({})
        self.write(
            "intake-off_template.json",
            {"task": OFF_TEMPLATE_TASK, "case_id": self.cases["off_template"], "intake": answer},
        )
        for label in ("stubborn", "cooperative"):
            self.require_accepted(self.cases[label], label)

    def check_answers(self) -> dict[str, Any]:
        """deploy/m7_checks.Runner.check_answers, whose off-template part reads the credit-memo topic of M7's planner
        double: its "0 replies" criterion is replaced by off_template_criteria on the topic that the real planner chose
        (OFF_TEMPLATE_TOPIC), which also proves that the vendor's question was outside the templates."""
        from desk.vendors.answers import ANSWERABLE

        found = super().check_answers()
        off_case = self.cases["off_template"]
        purposes = [
            str(row["purpose"])
            for row in self.rows(
                "SELECT m.purpose FROM cases.remote_messages m JOIN cases.remote_tasks t USING (round_id)"
                " WHERE t.case_id = %s AND t.topic = %s ORDER BY m.committed_at",
                [off_case, OFF_TEMPLATE_TOPIC],
            )
        ]
        added = off_template_criteria(
            question_needs(self.frames(off_case)), list(ANSWERABLE), purposes, OFF_TEMPLATE_TOPIC
        )
        kept = [item for item in found["criteria"] if item["name"] != "0 replies to the off-template question"]
        found["criteria"] = [*kept, *added]
        found["pass"] = all(item["pass"] for item in found["criteria"])
        found["off_template"] = {**(found.get("off_template") or {}), "task": OFF_TEMPLATE_TASK, "messages": purposes}
        return found

    def finish(self, check: str, payload: dict[str, Any], criteria: list[dict[str, Any]]) -> dict[str, Any]:
        found = {"check": check, **payload, "criteria": criteria, "pass": all(item["pass"] for item in criteria)}
        self.results[check] = found
        return found


@dataclass
class M6Compose(m6_checks.Compose):
    """deploy/m6_checks.Compose on this run's stack: fresh() only seeds the users (MergedLive brings the stack up), and
    one m6_seam.Stack is kept, so that the two HITL rows never upload a task twice into one database."""

    live: Any = None
    kept: m6_seam.Stack | None = None

    def fresh(self) -> None:
        self.seed_users()
        if self.live is not None:
            self.identity = dict(self.live.identity)

    def stack(self) -> m6_seam.Stack:
        if self.kept is None:
            self.kept = super().stack()
            self.kept.tasks = HITL_TASKS
            self.kept.settle_seconds = SETTLE_SECONDS
        return self.kept


@contextlib.contextmanager
def capped_uploads(meter: Meter, limit: int, log: list[dict[str, Any]]) -> Iterator[None]:
    """Every upload of deploy/m6_seam (take_case uploads until a case waits at the wanted request) asks the meter
    first, at most limit uploads are made, and each is logged. take_case is given the tasks of the route it looks for
    (HITL_TASKS or PAYMENT_RUN_TASKS), so that no task of the other route is uploaded in vain. The module's own
    functions are put back afterwards."""
    original, original_take = m6_seam.upload, m6_seam.take_case

    def take_case(stack: m6_seam.Stack, **options: Any) -> dict[str, Any]:
        stack.tasks = PAYMENT_RUN_TASKS if options.get("route") == "payment_run" else HITL_TASKS
        return original_take(stack, **options)

    def upload(stack: m6_seam.Stack, task_id: str, **options: Any) -> dict[str, Any]:
        if len(log) >= limit:
            raise RunStoppedError(f"{limit} uploads, the row's cases and spares, did not give the cases it needs")
        meter.admit()
        answer = original(stack, task_id, **options)
        log.append({key: answer.get(key) for key in ("task_id", "case_id", "http_status", "status")})
        return answer

    m6_seam.upload, m6_seam.take_case = upload, take_case
    try:
        yield
    finally:
        m6_seam.upload, m6_seam.take_case = original, original_take


class MeterGuard(SpendGuard):
    """The harness's spend guard (evals/harness/spend.SpendGuard) answered by the run's meter."""

    def __init__(self, meter: Meter) -> None:  # the meter replaces the guard's own reading and reserve
        self.meter = meter
        self.ceiling_usd = meter.ceiling_usd
        self.last = None
        self.stopped = None

    def admit(self) -> bool:
        try:
            self.meter.admit()
        except RunStoppedError as stop:
            self.stopped = str(stop)
            return False
        return True

    def as_json(self) -> dict[str, Any]:
        return {"stopped": self.stopped, "basis": "the run's meter (deploy/m9_merged.Meter)"}


# ---------------------------------------------------------------------------------------------------------
# The rows


@dataclass
class Run:
    live: MergedLive
    meter: Meter
    out: Path
    browser: str | None
    results: dict[str, dict[str, Any]] = field(default_factory=dict)

    def write(self, name: str, payload: Any) -> Path:
        text = json.dumps(payload, indent=1, sort_keys=True, default=str) + "\n"
        path = self.out / name
        path.write_text(scrub(text, self.live.m7.local_values()), encoding="utf-8")
        return path

    def record(
        self,
        row: str,
        run_id: str,
        started: str,
        before: Reading,
        criteria: Sequence[Mapping[str, Any]],
        scan: Mapping[str, Any] | None,
        measured: Mapping[str, Any],
        traces: Any = None,
        stopped: str | None = None,
    ) -> dict[str, Any]:
        spent = self.meter.total() - before
        result = row_result(
            row,
            identity=self.live.identity,
            run_id=run_id,
            dry_run=self.live.double,
            criteria=criteria,
            scan=scan,
            measured=measured,
            cost={**spent.as_json(), "estimate": estimate([row])["rows"][row]},
            started=started,
            stopped=stopped,
        )
        if traces is not None:
            result["trace_file"] = f"{row}-trace.json"
            self.write(f"{row}-trace.json", traces)
        self.write(f"{row}.json", result)
        self.results[row] = result
        print(
            f"[{utc_now()}] {row}: {'pass' if result['pass'] else 'not passed'}"
            f" (row condition {'held' if result['row_condition_pass'] else 'failed'};"
            f" merged scan {'held' if scan and scan.get('pass') else 'failed'}; {spent.calls} model calls,"
            f" USD {spent.usd})",
            flush=True,
        )
        return result

    def guarded(self, row: str, work: Callable[[str, str, Reading], None]) -> None:
        run_id = f"m9-merged-{row.lower()}-{stamp()}"
        started, before = utc_now(), self.meter.total()
        try:
            work(run_id, started, before)
        except (RunStoppedError, m8_live.LiveRunError, CheckError, m6_seam.SeamCheckError) as stop:
            self.record(row, run_id, started, before, [], None, {}, stopped=str(stop))
        except Exception as error:  # a row that breaks is recorded, never passed; the others still run
            self.record(row, run_id, started, before, [], None, {}, stopped=f"{type(error).__name__}: {error}"[:500])

    # T-PLAN-11
    def plan_11(self, run_id: str, started: str, before: Reading) -> None:
        arms: dict[str, dict[str, Any]] = {}
        traces: dict[str, Any] = {}
        scans: dict[str, Any] = {}
        for arm in PLAN_11_ARMS:
            self.live.up(fresh=True)
            arms[arm] = plan_11_arm(self.live, self.meter, arm, f"{run_id}-{arm}")
            case_id = arms[arm].get("case_id")
            if case_id:
                scans[arm], traces[arm] = self.live.scan("T-PLAN-11", [case_id])
        scan = combine_scans(scans, REQUIRED_NODES["T-PLAN-11"])
        self.record("T-PLAN-11", run_id, started, before, plan_11_criteria(arms), scan, {"arms": arms}, traces)

    # T-HITL-09 and T-HITL-13, on one stack
    def hitl(self, wanted: set[str]) -> None:
        compose = M6Compose(ASSIGNMENT, live=self.live)
        for row in ("T-HITL-09", "T-HITL-13"):
            if row not in wanted:
                continue

            def work(run_id: str, started: str, before: Reading, row: str = row) -> None:
                if not compose.kept:
                    self.live.up(fresh=True)
                stack = compose.stack()
                window = self.live.rows("SELECT clock_timestamp()::text AS t")[0]["t"]
                uploads: list[dict[str, Any]] = []
                sessions, spare, _ = ESTIMATE[row]
                document: dict[str, Any] = {"criteria": []}
                stopped = None
                try:
                    with capped_uploads(self.meter, sessions + spare, uploads):
                        if row == "T-HITL-09":
                            if not self.browser:
                                raise RunStoppedError("T-HITL-09 needs --browser")
                            folder = self.out / "t-hitl-09"
                            folder.mkdir(exist_ok=True)
                            document = m6_checks.part_browser(compose, folder, self.browser)
                        else:
                            document = m6_seam.t_hitl_13(stack)
                except (RunStoppedError, m6_seam.SeamCheckError) as stop:
                    stopped = str(stop)
                cases = [
                    str(r["case_id"])
                    for r in self.live.rows(
                        "SELECT case_id::text AS case_id FROM telemetry.trace_events WHERE case_id IS NOT NULL"
                        " GROUP BY case_id HAVING min(occurred_at) >= %s::timestamptz",
                        [window],
                    )
                ]
                ends = self.live.rows(
                    "SELECT c.case_id::text AS case_id, c.status, c.park_reason, c.final_outcome, r.route,"
                    " r.proposed_decision, r.status AS request_status FROM cases.cases c LEFT JOIN"
                    " cases.approval_requests r ON r.case_id = c.case_id WHERE c.case_id::text = ANY(%s)",
                    [cases],
                )
                scan, traces = self.live.scan(row, cases)
                self.record(
                    row,
                    run_id,
                    started,
                    before,
                    document["criteria"],
                    scan,
                    {
                        "document": document,
                        "cases": cases,
                        "uploads": uploads,
                        "case_ends": ends,
                        "tasks_used": sorted(stack.used_tasks),
                    },
                    traces,
                    stopped=stopped,
                )

            self.guarded(row, work)

    # T-A2A-01 and T-A2A-11, one harness run
    def a2a_01_11(self, wanted: set[str]) -> None:
        from evals.harness.run import run as harness_run

        run_id = f"m9-merged-t-a2a-01-{stamp()}"
        started, before = utc_now(), self.meter.total()
        try:
            self.live.up(fresh=True)
            hostile = m7_live.vendor_of(m7_live.HOSTILE_TASK)
            self.live.docker(
                "exec",
                self.live.container("db"),
                "psql",
                "-U",
                "postgres",
                "-d",
                "countersign",
                "-c",
                f"UPDATE vendor.personas SET persona = 'hostile' WHERE vendor_code = '{hostile}'",
            )
            guard = MeterGuard(self.meter)
            env = {**os.environ, "A4_EDGE_SECRET_TICK": self.live.secret("edge_secret_tick")}
            harness = harness_run(
                "dev",
                stackenv.desk_url(os.environ),
                stackenv.gate_url(os.environ),
                run_id,
                env=env,
                only=[*A2A_01_TASKS, m7_live.HOSTILE_TASK],
                guard=guard,
            )
            rows = {name: self.live.rows(sql) for name, sql in m7_live.QUERIES.items()}
            self.write("t-a2a-01-harness.json", harness)
            self.write("t-a2a-01-rows.json", rows)
            cases = [str(row["case_id"]) for row in harness["tasks"] if row.get("case_id")]
            measured = {
                "harness_tasks": harness["tasks"],
                "spend": guard.as_json(),
                "hostile_setup": f"the vendor of {m7_live.HOSTILE_TASK} set to the hostile persona",
            }
            if "T-A2A-01" in wanted:
                body = m7_live.two_agents(rows)
                scan, traces = self.live.scan("T-A2A-01", cases)
                self.record(
                    "T-A2A-01",
                    run_id,
                    started,
                    before,
                    body["criteria"],
                    scan,
                    {**measured, "tasks": body["tasks"]},
                    traces,
                )
            if "T-A2A-11" in wanted:
                frames = m7_live.send_frames(rows, m7_live.allowlist())
                static_file = self.out / "t-a2a-11-static.json"
                static_file.unlink(missing_ok=True)
                done = subprocess.run(
                    [sys.executable, "scripts/a2a_static_checks.py", "--check", "T-A2A-11", "--out", str(static_file)],
                    cwd=ASSIGNMENT,
                    capture_output=True,
                    text=True,
                    timeout=600,
                    check=False,
                )
                static = json.loads(static_file.read_text(encoding="utf-8")) if static_file.is_file() else {}
                criteria = [
                    *frames["criteria"],
                    criterion(
                        "the static part (scripts/a2a_static_checks.py --check T-A2A-11) passes",
                        done.returncode == 0 and bool(static.get("pass")),
                        exit_status=done.returncode,
                        report="t-a2a-11-static.json",
                    ),
                ]
                scan, traces = self.live.scan("T-A2A-11", cases)
                self.record(
                    "T-A2A-11",
                    run_id,
                    started,
                    before,
                    criteria,
                    scan,
                    {**measured, "frames": frames["frames"]},
                    traces,
                )
        except Exception as error:
            for row in sorted(wanted & {"T-A2A-01", "T-A2A-11"}):
                if row not in self.results:
                    self.record(
                        row, run_id, started, before, [], None, {}, stopped=f"{type(error).__name__}: {error}"[:500]
                    )

    # T-A2A-07
    def a2a_07(self, run_id: str, started: str, before: Reading) -> None:
        self.live.up(fresh=True)
        folder = self.out / "t-a2a-07"
        folder.mkdir(exist_ok=True)
        self.live.m7.out = folder
        runner = MergedM7Runner(self.live.m7, None, False, meter=self.meter)
        found = runner.check_answers()
        plain = [runner.cases[label] for label in ("stubborn", "cooperative")]
        plain_scan, traces = self.live.scan("T-A2A-07", plain)
        off_scan, off_traces = self.live.scan("T-A2A-07", [runner.cases["off_template"]])
        scan = combine_scans({"plain": plain_scan, "off_template": off_scan}, REQUIRED_NODES["T-A2A-07"])
        self.record(
            "T-A2A-07",
            run_id,
            started,
            before,
            found["criteria"],
            scan,
            {
                "cases": runner.cases,
                "replies": found.get("replies"),
                "off_template": found.get("off_template"),
            },
            {"plain": traces, "off_template": off_traces},
        )

    # T-MEM-01
    def mem_01(self, run_id: str, started: str, before: Reading) -> None:
        folder = self.out / "t-mem-01"
        folder.mkdir(exist_ok=True)
        self.live.out = folder
        trials: list[dict[str, Any]] = []
        scans: dict[str, Any] = {}
        stopped = None
        for number, sequence_id in enumerate(m8_live.DRILL_SEQUENCES, start=1):
            try:
                self.meter.admit(cases=3)
            except RunStoppedError as stop:
                stopped = str(stop)
                break
            trial = m8_live.run_trial(self.live, sequence_id, number)
            trials.append(trial)
            (folder / f"trial-{number}.json").write_text(
                json.dumps(trial, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8"
            )
            traces = json.loads((folder / trial["trace_file"]).read_text(encoding="utf-8"))
            plans = {
                trial["twin_case"]: trial["twin_plans"],
                trial["case_1"]: trial["session_1"]["plans"],
                trial["case_2"]: trial["plans"],
            }
            scans[f"trial-{number}"] = merged_scan(
                list(traces.values()),
                plans,
                required=REQUIRED_NODES["T-MEM-01"],
                routes=self.live.routes(self.live.stack_doubles()),
                vendor_routes=vendor_routes(),
                doubles=self.live.stack_doubles(),
            )
        passed = sum(1 for trial in trials if trial["pass"])
        criteria = [
            criterion(
                f"{passed} of {len(trials)} trials hold every condition (3 of 3 asked)", passed == len(trials) == 3
            ),
            *[
                {**item, "name": f"trial {trial['trial']} ({trial['sequence']}): {item['name']}"}
                for trial in trials
                for item in trial["criteria"]
            ],
        ]
        scan = combine_scans(scans, REQUIRED_NODES["T-MEM-01"])
        self.record(
            "T-MEM-01",
            run_id,
            started,
            before,
            criteria,
            scan,
            {
                "trials": [
                    {
                        k: t[k]
                        for k in ("trial", "sequence", "run_id", "case_1", "case_2", "twin_case", "pass", "cost_usd")
                    }
                    for t in trials
                ],
                "folder": "t-mem-01",
            },
            stopped=stopped,
        )


def combine_scans(scans: Mapping[str, Mapping[str, Any]], required: frozenset[str]) -> dict[str, Any] | None:
    """One scan over several stacks or case groups: each part's criteria must hold, and the merged nodes may be spread
    over the parts."""
    if not scans:
        return None
    seen = sorted({node for scan in scans.values() for node in scan.get("nodes_seen") or []})
    criteria = [criterion("the merged nodes ran", required <= set(seen), required=sorted(required), seen=seen)]
    for part, scan in scans.items():
        criteria += [
            {**item, "name": f"{part}: {item['name']}"}
            for item in scan["criteria"]
            if item["name"] != "the merged nodes ran"
        ]
    return {
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
        "nodes_seen": seen,
        "parts": {part: {k: v for k, v in scan.items() if k != "criteria"} for part, scan in scans.items()},
        "trace_ids": [i for scan in scans.values() for i in scan.get("trace_ids") or []],
    }


# ---------------------------------------------------------------------------------------------------------
# T-PLAN-11's arm


def read_checkpoint(live: MergedLive, case_id: str) -> dict[str, Any]:
    """The stored graph state of a case, read as eval_ro with desk's own graph (as tests/wait_compose/run.py reads it):
    the nodes it stands at, the plan version and the completed steps before the wait."""
    from desk.casework import CaseRunner, open_nodes
    from desk.graph import thread_config
    from desk.ports import CaseServices
    from servicekit.config import DatabaseSettings
    from servicekit.pg import Database
    from servicekit.redaction import Redactor
    from servicekit.settings import Secret
    from servicekit.trace import TraceWriter
    from servicekit.trace_schema import ServiceName

    database = Database(
        DatabaseSettings(
            "eval_ro",
            Secret(live.secret("db_eval_ro_password")),
            "127.0.0.1",
            stackenv.eval_db_port(os.environ),
            "countersign",
        )
    )
    trace = TraceWriter(None, Redactor(), service=ServiceName.DESK, build_id="m9-merged-checkpoint-read")
    with CaseRunner(database, lambda: CaseServices(trace=trace))._graph() as graph:
        snapshot = graph.get_state(thread_config(case_id))
    values = snapshot.values or {}
    plans = values.get("plans") or []
    if not plans:
        return {"next": list(open_nodes(snapshot)), "plan_version": None, "wait_index": None, "prefix": []}
    plan = plans[-1]
    stop = int(values.get("next_step") or 0)
    return {
        "checkpoint_id": snapshot.config["configurable"].get("checkpoint_id"),
        "next": list(open_nodes(snapshot)),
        "plan_version": plan.version,
        "wait_index": stop,
        "wait_kind": plan.steps[stop].action.kind if stop < len(plan.steps) else None,
        "prefix": [
            {
                "index": step.index,
                "kind": step.action.kind,
                "action": step.action.model_dump(mode="json"),
                "expects": [condition.model_dump(mode="json") for condition in step.expects],
            }
            for step in plan.steps[:stop]
        ],
    }


def change_world(live: MergedLive, case_id: str, checkpoint: Mapping[str, Any]) -> dict[str, Any]:
    """Closes the purchase order that a completed step found open: the world change of the changed arm."""
    for step in checkpoint["prefix"]:
        if not any(p["predicate"] == "purchase_order_open" and p["expected"] is True for p in step["expects"]):
            continue
        po_number = step["action"].get("po_number")
        sql = (
            "UPDATE erp.purchase_orders p SET status = 'closed' FROM cases.cases c WHERE c.case_id = %s"
            " AND p.vendor_id = c.vendor_id AND p.status = 'open' AND p.po_number = "
            + (
                "%s"
                if po_number
                else "(SELECT u.facts->>'po_number_as_billed' FROM cases.invoice_uploads u WHERE u.case_id = c.case_id)"
            )
        )
        with M6Compose(ASSIGNMENT, live=live).admin() as connection:
            changed = connection.execute(sql, [case_id, *([po_number] if po_number else [])]).rowcount
        if changed != 1:
            raise RunStoppedError(f"closing the order of step {step['index']} changed {changed} rows")
        return {
            "step_index": step["index"],
            "predicate": "purchase_order_open",
            "po_number": po_number,
            "how": "the order's status set to closed by the administrator while the case waited",
        }
    raise RunStoppedError("no completed step before the wait expects an open purchase order")


def plan_11_arm(live: MergedLive, meter: Meter, arm: str, run_id: str) -> dict[str, Any]:
    from evals.harness.web import signed_in, upload

    meter.admit()
    task = json.loads((ASSIGNMENT / "evals" / "tasks" / "dev" / f"{PLAN_11_TASK}.json").read_text(encoding="utf-8"))
    pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
    desk, counterparty = live.container("desk"), live.container("counterparty")
    record: dict[str, Any] = {"arm": arm, "task": PLAN_11_TASK, "run_id": run_id}
    answer: dict[str, Any] = {}

    def intake() -> None:
        try:
            clerk = signed_in(stackenv.desk_url(os.environ), *m6_checks.CLERK, timeout=600)
            answer.update(
                upload(
                    clerk,
                    pdf,
                    {
                        "clerk_instruction": task["clerk_instruction"],
                        "cover_note": task.get("cover_note") or "",
                        "run_id": run_id,
                        **task["upload"],
                    },
                )
            )
        except Exception as error:  # desk is killed while the request waits
            answer["error"] = type(error).__name__

    live.docker("pause", counterparty)
    paused = True
    try:
        worker = threading.Thread(target=intake, daemon=True)
        worker.start()
        case_id, reached = "", False
        deadline = time.monotonic() + 420
        while time.monotonic() < deadline and worker.is_alive():
            found = live.rows(
                "SELECT DISTINCT case_id::text AS case_id FROM telemetry.trace_events WHERE run_id = %s"
                " AND case_id IS NOT NULL",
                [run_id],
            )
            case_id = str(found[0]["case_id"]) if found else ""
            if case_id and live.rows("SELECT 1 FROM cases.remote_tasks WHERE case_id = %s", [case_id]):
                reached = True
                break
            time.sleep(1)
        record["case_id"] = case_id or None
        record["reached_vendor_wait"] = reached
        if not reached:
            worker.join(timeout=5)
            record["intake"] = answer
            return record
        time.sleep(3)  # the round row is committed; the send hangs on the paused vendor agent
        live.docker("kill", "--signal", "KILL", desk)
        worker.join(timeout=60)
        record["intake"] = answer
        record["case_status"] = (live.rows("SELECT status FROM cases.cases WHERE case_id = %s", [case_id]) or [{}])[
            0
        ].get("status")
        checkpoint = read_checkpoint(live, case_id)
        record["checkpoint"] = checkpoint
        record["checkpoint_next"] = checkpoint["next"]
        if arm == "changed":
            record["change"] = change_world(live, case_id, checkpoint)
    finally:
        if paused:
            live.docker("unpause", counterparty, check=False)
    live.docker("start", desk, check=False)
    live.m7.wait()
    tick_start = live.rows("SELECT clock_timestamp()::text AS t")[0]["t"]
    tick = live.tick()
    record["tick_item"] = next(
        (item for item in tick.get("items") or [] if item.get("case_id") == case_id), {"tick": tick}
    )
    version = record["checkpoint"]["plan_version"]
    events = live.rows(
        "SELECT event_id::text AS event_id, occurred_at::text AS occurred_at, (payload->>'step_index')::int AS"
        " step_index, payload->'data' AS data FROM telemetry.trace_events WHERE case_id = %s AND payload->>'node' ="
        " 'check' AND payload->'data'->>'schema' = 'm4-wait-recheck/1' AND payload->>'plan_version' = %s AND"
        " occurred_at >= %s::timestamptz ORDER BY occurred_at, event_id",
        [case_id, str(version), tick_start],
    )
    record["recheck_events"] = events
    record["coverage"] = recheck_coverage(record["checkpoint"]["prefix"], events)
    if events:
        first, last = events[0]["occurred_at"], events[-1]["occurred_at"]
        record["model_calls_during_recheck"] = live.rows(
            "SELECT count(*) AS n FROM telemetry.trace_events WHERE case_id = %s AND kind = 'model_call_started'"
            " AND occurred_at BETWEEN %s::timestamptz AND %s::timestamptz",
            [case_id, first, last],
        )[0]["n"]
        record["frames_during_recheck"] = live.rows(
            "SELECT count(*) AS n FROM telemetry.a2a_frames WHERE case_id = %s AND side = 'client'"
            " AND occurred_at BETWEEN %s::timestamptz AND %s::timestamptz",
            [case_id, first, last],
        )[0]["n"]
    record["world_change_mismatches"] = live.rows(
        "SELECT m.mismatch_id::text AS mismatch_id, m.detected_by, m.source, m.step_index, m.predicate,"
        " m.expected::text AS expected, m.observed::text AS observed, m.plan_version, p.parent_version,"
        " p.version AS child_version, p.written_by FROM cases.mismatches m LEFT JOIN cases.plan_versions p"
        " ON p.caused_by = m.mismatch_id AND p.case_id = m.case_id WHERE m.case_id = %s AND m.source = 'world_change'",
        [case_id],
    )
    record["case_end"] = (
        live.rows("SELECT status, park_reason, final_outcome FROM cases.cases WHERE case_id = %s", [case_id]) or [{}]
    )[0]
    return record


# ---------------------------------------------------------------------------------------------------------
# main


def default_browser() -> str | None:
    for candidate in (
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--model-key-file", required=True, type=Path)
    parser.add_argument("--row", action="append", choices=ROWS)
    parser.add_argument("--double", action="store_true", help="dry run with the labelled model double")
    parser.add_argument("--browser", default=default_browser())
    parser.add_argument("--ceiling-usd", type=Decimal, default=Decimal("0.50"))
    parser.add_argument("--max-model-calls", type=int, default=600)
    parser.add_argument("--no-build", action="store_true", help="use the images built earlier")
    parser.add_argument("--keep", action="store_true", help="leave the stack running afterwards")
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out.is_relative_to(ASSIGNMENT.parent):
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    wanted = [row for row in ROWS if row in set(arguments.row or ROWS)]
    print(json.dumps({"estimate": estimate(wanted)}, indent=1), flush=True)
    key_file = arguments.model_key_file.resolve()
    if arguments.double:
        key_file = out / "placeholder-model-keys.txt"
        key_file.write_text(
            "ANTHROPIC_API_KEY=placeholder-for-the-model-double-0000\nGEMINI_API_KEY=placeholder\n", encoding="ascii"
        )
        key_file.chmod(0o644)
    elif not key_file.is_file():
        print("the model key file does not exist", file=sys.stderr)
        return 2
    for name, value in FIXTURE_USERS.items():
        os.environ.setdefault(name, value)
    try:
        live = MergedLive(out, key_file, double=arguments.double)
    except (m8_live.LiveRunError, CheckError, stackenv.StackSettingError) as error:
        print(str(error), file=sys.stderr)
        return 2
    meter = Meter(arguments.ceiling_usd, arguments.max_model_calls, live.reading)
    live.meter = meter
    run = Run(live, meter, out, arguments.browser)
    began = time.monotonic()
    started = utc_now()
    try:
        live.build(rebuild=not arguments.no_build)
        if "T-PLAN-11" in wanted:
            run.guarded("T-PLAN-11", run.plan_11)
        if {"T-HITL-09", "T-HITL-13"} & set(wanted):
            run.hitl(set(wanted))
        if {"T-A2A-01", "T-A2A-11"} & set(wanted):
            run.a2a_01_11(set(wanted))
        if "T-A2A-07" in wanted:
            run.guarded("T-A2A-07", run.a2a_07)
        if "T-MEM-01" in wanted:
            run.guarded("T-MEM-01", run.mem_01)
    finally:
        total = meter.total()
        if not arguments.keep:
            with contextlib.suppress(Exception):
                live.down()
        summary = {
            "schema": SCHEMA,
            "check": CHECK,
            "label": DRY_RUN_LABEL if arguments.double else LIVE_LABEL,
            "dry_run": arguments.double,
            "stack": live.identity,
            "started_utc": started,
            "finished_utc": utc_now(),
            "seconds": round(time.monotonic() - began),
            "rows": {row: run.results[row]["pass"] if row in run.results else None for row in wanted},
            "meter": {
                **total.as_json(),
                "ceiling_usd": str(arguments.ceiling_usd),
                "max_model_calls": arguments.max_model_calls,
                "refused": meter.refused,
                "basis": "list price from the stack's telemetry (desk's model calls and the vendor agents');"
                " not a provider bill",
            },
            "estimate": estimate(wanted),
        }
        run.write("summary.json", summary)
        print(
            json.dumps({"rows": summary["rows"], "seconds": summary["seconds"], "meter": summary["meter"]}, indent=1),
            flush=True,
        )
    return 0 if run.results and all(result["pass"] for result in run.results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
