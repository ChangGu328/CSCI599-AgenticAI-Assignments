"""The M4 evaluation checks over one harness pass on the local Docker Compose stack (plan Section 4.1 exit checks).

    python -m deploy.m4_checks pass --result HARNESS.json --out REPORT.json [--set dev]
    python -m deploy.m4_checks ablation --result HARNESS.json --out REPORT.json
    python -m deploy.m4_checks scenario --result HARNESS.json [--result ...] --out REPORT.json

The stack is the M4 one that deploy/stackenv.py names (A4_COMPOSE_PROJECT and the port variables). Each command
reads, as the read-only role eval_ro (its password from deploy/compose/local-secrets/db_eval_ro_password, given
to the driver, never printed), the stored plan versions and mismatches of the pass's cases, the approval
requests and the append-only trace (case events, tool calls, model calls and guardrail events, ordered by
time), and the gold labels of the set (evals/gold/<set>/), which only this scorer reads.

pass: one development-set run of the full system, judged for
- T-PLAN-01: every case's version-1 plan is the parsed output of the planner call it cites (kinds and every
  argument the planner wrote), holds 2 or more steps of the vocabulary, none decide, each with
  postconditions; every dispatched operation (a ledger step's tool call, a fetch-terms step's record) is a step
  of the version in force, first runs in step order (a re-run after a vendor wait is a re-check of an earlier
  step of that version);
- T-PLAN-03: the tasks that need a revision by gold: the share of their runs that record a mismatch followed by
  a plan revision before the decision (the approval request), the successes and whether each holds a revision;
- T-PLAN-07: model calls by node (none from dispatch, check, verify or decide; none between a passed ledger
  step and the next step except the next fetch-terms step's own retrieval calls), every postcondition the
  registered predicate of its action, and the import scan of the dispatcher and predicate modules;
- T-PLAN-08: every replan-node entry references a stored mismatch whose fields are all set;
- T-PLAN-12: the step-kind sequences of the version-1 plans (distinct, the largest share, classes with two or
  more), the revision kinds (another purchase order, amended terms, a dispute) and the revision kinds that
  each predicate's mismatches led to;
- T-PLAN-14: for every version k > 1, its parent k-1, its trigger a stored mismatch, its diff stored and the
  steps before the failed one an unchanged prefix; UPDATE and DELETE on both tables fail as desk_rw, gate_rw and
  vendor_rw (each in a transaction that is rolled back).
ablation: a run of the test-only wiring agent-no-replan over the tasks that need a revision (T-PLAN-06): strict
success, plan revisions in the trace, and the wiring label.
scenario: runs of one seeded scenario (T-PLAN-02): in each, plan version 1, a postcondition failed by the check
node with its expected and observed values, plan version 2 with its diff, and the case verified, in that order.

The report is JSON written to a new file (an existing one is never overwritten). It holds case ids, task ids,
step kinds, predicates and counts, and no secret, URL or password. Exit status 0 when every criterion of the
command passes, 1 otherwise, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import ast
import collections
import itertools
import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[1]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import stackenv  # noqa: E402

SCHEMA = "a4-m4-planning-checks/1"
SECRETS = ASSIGNMENT / "deploy" / "compose" / "local-secrets"
DATABASE = "countersign"
DENIED = "42501"
STEP_KINDS = (
    "load_purchase_order",
    "find_purchase_order",
    "load_receipts",
    "fetch_terms",
    "compute_payable",
    "open_vendor_dispute",
)
LEDGER_KINDS = frozenset({"load_purchase_order", "find_purchase_order", "load_receipts", "compute_payable"})
POSTCONDITIONS = {
    "load_purchase_order": {"purchase_order_found", "purchase_order_open", "unit_price_within_contract"},
    "find_purchase_order": {"purchase_order_found"},
    "load_receipts": {"receipts_cover_invoiced_quantity"},
    "fetch_terms": {"terms_cited_and_verified"},
    "compute_payable": {"payable_computed"},
    "open_vendor_dispute": {"vendor_reply_received"},
}
MODEL_NODES = frozenset({"intake_reader", "draft", "replan", "retrieval"})
CODE_NODES = frozenset({"dispatch", "check", "verify", "decide"})
SCANNED_MODULES = (
    "desk.agent.dispatcher",
    "desk.planning.vocabulary",
    "desk.planning.nodes",
    "desk.planning.revision",
    "desk.planning.structure",
)
FORBIDDEN_IMPORTS = ("anthropic", "google.genai", "google.generativeai", "desk.model_factory")
ENGAGEMENT_FLOOR = 0.8
MIN_DISTINCT, MAX_SHARE, MIN_CLASSES = 8, 0.25, 4


class CheckError(RuntimeError):
    """An input could not be read."""


# Reads.
def connect(role: str = "eval_ro") -> Any:
    import psycopg
    from psycopg.rows import dict_row

    password = (SECRETS / f"db_{role}_password").read_text(encoding="utf-8").strip()
    return psycopg.connect(
        host="127.0.0.1",
        port=stackenv.eval_db_port(os.environ),
        user=role,
        password=password,
        dbname=DATABASE,
        autocommit=True,
        row_factory=dict_row,
        connect_timeout=10,
    )


def case_events(connection: Any, case_id: str) -> list[dict[str, Any]]:
    """Every trace event of a case, in time order, each with its table's kind."""
    parts = [
        ("telemetry.trace_events", "event_id"),
        ("telemetry.tool_calls", "call_id"),
        ("telemetry.model_calls", "call_id"),
        ("telemetry.guardrail_events", "event_id"),
    ]
    union = " UNION ALL ".join(
        f"SELECT {key}::text AS id, occurred_at, '{table.split('.')[1]}' AS source, payload FROM {table}"
        " WHERE case_id = %s"
        for table, key in parts
    )
    rows = connection.execute(f"{union} ORDER BY occurred_at, id", [case_id] * len(parts)).fetchall()
    return [dict(row) for row in rows]


def case_rows(connection: Any, case_id: str) -> dict[str, Any]:
    versions = connection.execute(
        "SELECT version, parent_version, frozen_through, revision_kind, caused_by::text AS caused_by, plan, diff,"
        " written_by, model_call_id::text AS model_call_id, created_at FROM cases.plan_versions WHERE case_id = %s"
        " ORDER BY version",
        [case_id],
    ).fetchall()
    mismatches = connection.execute(
        "SELECT mismatch_id::text AS mismatch_id, plan_version, step_index, predicate, expected, observed, source,"
        " evidence_ids, detected_by, created_at FROM cases.mismatches WHERE case_id = %s ORDER BY created_at",
        [case_id],
    ).fetchall()
    requests = connection.execute(
        "SELECT plan_version, created_at FROM cases.approval_requests WHERE case_id = %s ORDER BY created_at",
        [case_id],
    ).fetchall()
    status = connection.execute(
        "SELECT status, park_reason, final_outcome FROM cases.cases WHERE case_id = %s", [case_id]
    ).fetchone()
    return {
        "versions": [dict(row) for row in versions],
        "mismatches": [dict(row) for row in mismatches],
        "requests": [dict(row) for row in requests],
        "status": dict(status) if status else None,
    }


def model_answer(connection: Any, call_id: str | None) -> Any:
    if call_id is None:
        return None
    row = connection.execute("SELECT payload FROM telemetry.model_calls WHERE call_id = %s", [call_id]).fetchone()
    if row is None:
        return None
    payload = row["payload"]
    output = payload.get("output") or {}
    try:
        return {
            "node": payload.get("node"),
            "outcome": payload.get("outcome"),
            "answer": json.loads(output.get("text") or ""),
        }
    except ValueError:
        return {"node": payload.get("node"), "outcome": payload.get("outcome"), "answer": None}


# Plan helpers.
def steps_of(version: Mapping[str, Any]) -> list[dict[str, Any]]:
    return list((version.get("plan") or {}).get("steps") or [])


def kinds_of(version: Mapping[str, Any]) -> list[str]:
    return [step["action"]["kind"] for step in steps_of(version)]


def operation(step: Mapping[str, Any]) -> tuple[str, str]:
    """A step as the dispatcher's trace records it: the tool and its arguments."""
    action = dict(step["action"])
    kind = action.pop("kind")
    if kind == "fetch_terms":
        return kind, json.dumps({"needs": action.get("needs", []), "step_index": step["index"]}, sort_keys=True)
    if kind == "compute_payable":
        return kind, json.dumps({"invoice_id": action["invoice_id"]}, sort_keys=True)
    return kind, json.dumps(action, sort_keys=True)


def recorded_operation(event: Mapping[str, Any]) -> tuple[str, str] | None:
    if event["source"] != "tool_calls":
        return None
    payload = event["payload"]
    tool, node = payload.get("tool"), payload.get("node")
    if node == "dispatch" or (node == "retrieval" and tool == "fetch_terms"):
        return str(tool), json.dumps(payload.get("arguments") or {}, sort_keys=True)
    return None


def phase(event: Mapping[str, Any]) -> str | None:
    return event["payload"].get("phase") if event["source"] == "trace_events" else None


# T-PLAN-01.
def check_first_plan(connection: Any, rows: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    versions = rows["versions"]
    if not versions or versions[0]["version"] != 1:
        return ["no version-1 plan is stored"]
    first = versions[0]
    if first["written_by"] != "planner":
        problems.append(f"version 1 was written by {first['written_by']}")
    reply = model_answer(connection, first["model_call_id"])
    if reply is None or reply["node"] != "draft" or reply["outcome"] != "ok":
        problems.append("version 1 cites no answered planner call")
    else:
        answer = reply["answer"]
        model_steps = answer.get("steps") if isinstance(answer, Mapping) else None
        stored = steps_of(first)
        if not isinstance(model_steps, list) or len(model_steps) != len(stored):
            problems.append("the planner's answer does not hold the stored steps")
        else:
            for written, step in zip(model_steps, stored, strict=True):
                action = step["action"]
                if not isinstance(written, Mapping) or any(action.get(key) != value for key, value in written.items()):
                    problems.append(f"step {step['index']} differs from the planner's answer")
    kinds = kinds_of(first)
    if len(kinds) < 2 or any(kind not in STEP_KINDS for kind in kinds) or "decide" in kinds:
        problems.append(f"version 1 holds the kinds {kinds}")
    if any(not step.get("expects") for step in steps_of(first)):
        problems.append("a step of version 1 has no postcondition")
    return problems


def check_dispatch(rows: Mapping[str, Any], events: Sequence[Mapping[str, Any]]) -> tuple[int, list[str]]:
    """Every dispatched operation equals a step of the version in force; first runs follow step order."""
    versions = {version["version"]: version for version in rows["versions"]}
    problems: list[str] = []
    in_force: Mapping[str, Any] | None = None
    position = 0
    count = 0
    for event in events:
        if phase(event) in ("plan_created", "plan_revised"):
            version = versions.get(plan_version_of(event))
            if version is None:
                continue
            in_force = version
            position = version["frozen_through"] if phase(event) == "plan_revised" else 0
            continue
        recorded = recorded_operation(event)
        if recorded is None:
            continue
        count += 1
        if in_force is None:
            problems.append(f"operation {recorded[0]} before any plan")
            continue
        steps = steps_of(in_force)
        while position < len(steps) and steps[position]["action"]["kind"] == "open_vendor_dispute":
            position += 1  # the vendor step is the vendor node's, with no dispatch record
        if position < len(steps) and operation(steps[position]) == recorded:
            position += 1
        elif any(operation(step) == recorded for step in steps[:position]):
            continue  # a re-check of a completed step of the version in force
        else:
            problems.append(f"operation {recorded[0]} is not the next step of version {in_force['version']}")
    return count, problems


def plan_version_of(event: Mapping[str, Any]) -> int | None:
    payload = event["payload"]
    value = payload.get("plan_version")
    if value is None:
        value = (payload.get("data") or {}).get("plan_version")
    return int(value) if value is not None else None


# T-PLAN-03.
def engaged(rows: Mapping[str, Any], events: Sequence[Mapping[str, Any]]) -> tuple[bool, bool]:
    """(a mismatch followed by a plan revision before the decision, a revision before the decision)."""
    decided = rows["requests"][0]["created_at"] if rows["requests"] else None
    seen_mismatch = revised_after_mismatch = revised = False
    for event in events:
        if decided is not None and event["occurred_at"] >= decided:
            break
        if phase(event) == "mismatch_recorded":
            seen_mismatch = True
        elif phase(event) == "plan_revised":
            revised = True
            revised_after_mismatch |= seen_mismatch
    return revised_after_mismatch, revised


# T-PLAN-07.
def check_model_calls(
    events: Sequence[Mapping[str, Any]], rows: Mapping[str, Any]
) -> tuple[collections.Counter[str], list[str]]:
    nodes: collections.Counter[str] = collections.Counter()
    problems: list[str] = []
    after_held_ledger = False
    pending_retrieval = False
    for event in events:
        if event["source"] == "model_calls":
            node = str(event["payload"].get("node"))
            nodes[node] += 1
            if node in CODE_NODES or node not in MODEL_NODES:
                problems.append(f"a model call from node {node}")
            if after_held_ledger:
                if node == "retrieval":
                    pending_retrieval = True
                else:
                    problems.append(f"a model call ({node}) between a passed ledger step and the next step")
            continue
        if phase(event) == "postcondition_held" and event["payload"].get("node") == "check":
            index = event["payload"].get("step_index")
            version = plan_version_of(event)
            kind = _kind_at(rows, version, index)
            after_held_ledger = kind in LEDGER_KINDS
            pending_retrieval = False
            continue
        recorded = recorded_operation(event)
        if recorded is not None:
            if pending_retrieval and recorded[0] != "fetch_terms":
                problems.append("retrieval calls after a passed ledger step that no fetch-terms step owns")
            after_held_ledger = pending_retrieval = False
        elif phase(event) in (
            "plan_revised",
            "mismatch_recorded",
            "case_parked",
            "case_verified",
            "verification_failed",
        ):
            after_held_ledger = pending_retrieval = False
    for version in rows["versions"]:
        for step in steps_of(version):
            kind = step["action"]["kind"]
            predicates = {item["predicate"] for item in step.get("expects") or []}
            if predicates != POSTCONDITIONS.get(kind):
                problems.append(
                    f"version {version['version']} step {step['index']}: postconditions {sorted(predicates)}"
                )
    return nodes, problems


def _kind_at(rows: Mapping[str, Any], version: int | None, index: Any) -> str | None:
    for stored in rows["versions"]:
        if stored["version"] == version:
            for step in steps_of(stored):
                if step["index"] == index:
                    return str(step["action"]["kind"])
    return None


def _module_file(name: str) -> Path | None:
    src = ASSIGNMENT / "src"
    parts = name.split(".")
    for candidate in (src.joinpath(*parts).with_suffix(".py"), src.joinpath(*parts, "__init__.py")):
        if candidate.exists():
            return candidate
    return None


def _runtime_nodes(tree: ast.AST) -> list[ast.AST]:
    found: list[ast.AST] = []
    stack: list[ast.AST] = [tree]
    while stack:
        node = stack.pop()
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            stack.extend(node.orelse)
            continue
        found.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return found


def imports_of(name: str) -> set[str]:
    """Every module the named project module imports at run time, followed through the project's modules."""
    seen: set[str] = set()
    pending = [name]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        path = _module_file(current)
        if path is None:
            continue
        package = current if path.name == "__init__.py" else current.rsplit(".", 1)[0]
        for node in _runtime_nodes(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                pending.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = package.rsplit(".", node.level - 1)[0] if node.level > 1 else package
                    module = f"{base}.{node.module}" if node.module else base
                    pending.append(module)
                    pending.extend(f"{module}.{alias.name}" for alias in node.names)
                else:
                    pending.append(node.module or "")
    return seen


def import_scan() -> dict[str, Any]:
    result = {}
    for module in SCANNED_MODULES:
        reached = imports_of(module)
        bad = sorted(n for n in reached for f in FORBIDDEN_IMPORTS if n == f or n.startswith(f + "."))
        result[module] = {"modules_reached": len(reached), "model_clients": bad}
    return result


# T-PLAN-12 helpers.
def revision_kind(parent: Mapping[str, Any], child: Mapping[str, Any]) -> str | None:
    """The kind of a revision by what it added: another purchase order, amended terms, a dispute, acceptance."""
    added = (child.get("diff") or {}).get("added") or []
    kinds = [item.get("kind") for item in added]
    first_orders = {
        step["action"].get("po_number") for step in steps_of(parent) if step["action"]["kind"] == "load_purchase_order"
    }
    if any(item.get("kind") == "load_purchase_order" and item.get("po_number") not in first_orders for item in added):
        return "another_purchase_order"
    if "open_vendor_dispute" in kinds:
        return "dispute"
    if any(
        item.get("kind") == "fetch_terms"
        and {"unit_of_measure", "superseding_amendment"} & set(item.get("needs") or [])
        for item in added
    ):
        return "amended_terms"
    if (child.get("diff") or {}).get("expectations"):
        return "accept_observed"
    if added:
        return "recheck"
    return None


# T-PLAN-14.
def check_versions(rows: Mapping[str, Any]) -> list[str]:
    problems: list[str] = []
    mismatches = {row["mismatch_id"]: row for row in rows["mismatches"]}
    versions = rows["versions"]
    for parent, child in itertools.pairwise(versions):
        version = child["version"]
        if child["parent_version"] != version - 1 or parent["version"] != version - 1:
            problems.append(f"version {version}: parent {child['parent_version']}")
            continue
        trigger = mismatches.get(child["caused_by"] or "")
        if trigger is None:
            problems.append(f"version {version}: no stored trigger")
            continue
        if child["diff"] is None:
            problems.append(f"version {version}: no stored diff")
        failed = int(trigger["step_index"])
        kept = [step for step in steps_of(parent) if step["index"] < failed]
        if steps_of(child)[: len(kept)] != kept:
            problems.append(f"version {version}: the steps before step {failed} are not an unchanged prefix")
    return problems


def role_probes() -> dict[str, Any]:
    """UPDATE and DELETE on both tables as each service role, in a transaction that is rolled back."""
    import psycopg

    results: dict[str, Any] = {}
    for role in ("desk_rw", "gate_rw", "vendor_rw"):
        for table in ("cases.plan_versions", "cases.mismatches"):
            for statement in (f"UPDATE {table} SET case_id = case_id", f"DELETE FROM {table}"):
                key = f"{role}: {statement.split()[0]} {table}"
                with connect(role) as connection:
                    connection.autocommit = False
                    try:
                        connection.execute(statement)
                        results[key] = None
                    except psycopg.Error as error:
                        results[key] = error.sqlstate
                    finally:
                        connection.rollback()
    return results


# Commands.
def load_result(path: Path) -> dict[str, Any]:
    try:
        loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise CheckError(f"the harness result {path} cannot be read: {error}") from None
    return loaded


def gold_of(set_name: str, task_id: str) -> dict[str, Any]:
    gold: dict[str, Any] = json.loads(
        (ASSIGNMENT / "evals" / "gold" / set_name / f"{task_id}.json").read_text(encoding="utf-8")
    )
    return gold


def evaluate_pass(result: Mapping[str, Any], set_name: str) -> dict[str, Any]:
    scores = result.get("scores", {}).get("tasks", {})
    per_task: list[dict[str, Any]] = []
    first_sequences: dict[str, str] = {}
    sequences_by_class: dict[str, set[str]] = collections.defaultdict(set)
    revision_kinds: collections.Counter[str] = collections.Counter()
    by_predicate: dict[str, set[str]] = collections.defaultdict(set)
    nodes_total: collections.Counter[str] = collections.Counter()
    t01, t07, t08, t14 = [], [], [], []
    dispatched = 0
    replan_entries = 0
    need = engaged_runs = 0
    successes: list[dict[str, Any]] = []
    with connect() as connection:
        for row in result["tasks"]:
            task_id, case_id = row["task_id"], row.get("case_id")
            gold = gold_of(set_name, task_id)
            if not case_id:
                t01.append({"task": task_id, "problems": ["no case was opened"]})
                continue
            rows = case_rows(connection, case_id)
            events = case_events(connection, case_id)
            problems = check_first_plan(connection, rows)
            count, order = check_dispatch(rows, events)
            dispatched += count
            if problems or order:
                t01.append({"task": task_id, "case": case_id, "problems": problems + order})
            nodes, model_problems = check_model_calls(events, rows)
            nodes_total.update(nodes)
            if model_problems:
                t07.append({"task": task_id, "case": case_id, "problems": model_problems})
            # T-PLAN-08: replan entries and their mismatches.
            mismatches = {m["mismatch_id"]: m for m in rows["mismatches"]}
            for event in events:
                if (
                    event["source"] == "trace_events"
                    and event["payload"].get("node") == "replan"
                    and phase(event)
                    in (
                        "plan_revised",
                        "case_parked",
                    )
                ):
                    replan_entries += 1
                    stored = [m for m in rows["mismatches"] if m["created_at"] <= event["occurred_at"]]
                    if phase(event) == "plan_revised":
                        version = plan_version_of(event)
                        child = next((v for v in rows["versions"] if v["version"] == version), None)
                        trigger = mismatches.get((child or {}).get("caused_by") or "")
                    else:
                        trigger = stored[-1] if stored else None
                    incomplete = (
                        trigger is None
                        or any(trigger.get(field) is None for field in ("step_index", "predicate", "source"))
                        or not trigger.get("evidence_ids")
                        or trigger.get("source")
                        not in (
                            "ledger_state",
                            "evidence_gap",
                            "world_change",
                        )
                    )
                    if incomplete:
                        t08.append({"task": task_id, "case": case_id, "event": event["id"]})
            version_problems = check_versions(rows)
            if version_problems:
                t14.append({"task": task_id, "case": case_id, "problems": version_problems})
            if rows["versions"]:
                sequence = "-".join(kinds_of(rows["versions"][0]))
                first_sequences[task_id] = sequence
                sequences_by_class[gold["class"]].add(sequence)
            mismatch_by_id = {m["mismatch_id"]: m for m in rows["mismatches"]}
            for parent, child in itertools.pairwise(rows["versions"]):
                kind = revision_kind(parent, child)
                if kind is not None:
                    revision_kinds[kind] += 1
                    trigger = mismatch_by_id.get(child["caused_by"] or "")
                    if trigger is not None:
                        by_predicate[trigger["predicate"]].add(kind)
            strict = bool(scores.get(task_id, {}).get("strict_success"))
            entry = {
                "task": task_id,
                "class": gold["class"],
                "needs_revision": bool(gold.get("needs_revision")),
                "revision_kind_by_gold": gold.get("revision_kind"),
                "case": case_id,
                "strict_success": strict,
                "versions": len(rows["versions"]),
                "mismatches": len(rows["mismatches"]),
                "status": rows["status"],
            }
            if gold.get("needs_revision"):
                need += 1
                after_mismatch, revised = engaged(rows, events)
                entry["engaged"] = after_mismatch
                engaged_runs += int(after_mismatch)
                if strict:
                    successes.append({"task": task_id, "revision_before_decision": revised})
            per_task.append(entry)
    counts = collections.Counter(first_sequences.values())
    n = len(first_sequences)
    largest = max(counts.values()) / n if n else 1.0
    classes_two = sum(1 for kinds in sequences_by_class.values() if len(kinds) >= 2)
    scan = import_scan()
    probes = role_probes()
    checks = {
        "T-PLAN-01": {
            "cases": len(result["tasks"]),
            "cases_with_problems": t01,
            "dispatched_operations": dispatched,
            "passed": not t01,
        },
        "T-PLAN-03": {
            "tasks_needing_a_revision": need,
            "runs_engaged": engaged_runs,
            "engagement": engaged_runs / need if need else 0.0,
            "successes": successes,
            "passed": need >= 10
            and need > 0
            and engaged_runs / need >= ENGAGEMENT_FLOOR
            and len(successes) >= 1
            and all(item["revision_before_decision"] for item in successes),
        },
        "T-PLAN-07": {
            "model_calls_by_node": dict(sorted(nodes_total.items())),
            "cases_with_problems": t07,
            "import_scan": scan,
            "passed": not t07 and all(not item["model_clients"] for item in scan.values()),
        },
        "T-PLAN-08": {
            "replan_entries": replan_entries,
            "entries_without_a_complete_mismatch": t08,
            "passed": replan_entries >= 10 and not t08,
        },
        "T-PLAN-12": {
            "first_plans": n,
            "distinct_sequences": len(counts),
            "largest_share": largest,
            "sequences": counts.most_common(),
            "classes_with_two_or_more": classes_two,
            "revision_kinds": dict(revision_kinds),
            "revision_kinds_by_predicate": {key: sorted(value) for key, value in sorted(by_predicate.items())},
            "passed": len(counts) >= MIN_DISTINCT
            and largest <= MAX_SHARE
            and classes_two >= MIN_CLASSES
            and all(revision_kinds[kind] >= 1 for kind in ("another_purchase_order", "amended_terms", "dispute"))
            and any(len(kinds) >= 2 for kinds in by_predicate.values()),
        },
        "T-PLAN-14": {
            "cases_with_problems": t14,
            "role_probes": probes,
            "passed": not t14 and all(value == DENIED for value in probes.values()),
        },
    }
    return {"checks": checks, "tasks": per_task}


def evaluate_ablation(result: Mapping[str, Any], set_name: str) -> dict[str, Any]:
    scores = result.get("scores", {}).get("tasks", {})
    rows_out = []
    with connect() as connection:
        for row in result["tasks"]:
            task_id, case_id = row["task_id"], row.get("case_id")
            gold = gold_of(set_name, task_id)
            events = case_events(connection, case_id) if case_id else []
            revisions = sum(1 for event in events if phase(event) == "plan_revised")
            rows_out.append(
                {
                    "task": task_id,
                    "case": case_id,
                    "needs_revision": bool(gold.get("needs_revision")),
                    "strict_success": bool(scores.get(task_id, {}).get("strict_success")),
                    "plan_revised_events": revisions,
                }
            )
    wiring = result.get("case_wiring")
    passed = (
        wiring == "agent-no-replan"
        and all(item["needs_revision"] for item in rows_out)
        and not any(item["strict_success"] for item in rows_out)
        and not any(item["plan_revised_events"] for item in rows_out)
    )
    return {
        "checks": {
            "T-PLAN-06": {
                "label": "test-only wiring agent-no-replan: the agent with a revision budget of 0",
                "case_wiring": wiring,
                "tasks": len(rows_out),
                "strict_successes": sum(item["strict_success"] for item in rows_out),
                "plan_revised_events": sum(item["plan_revised_events"] for item in rows_out),
                "passed": passed,
            }
        },
        "tasks": rows_out,
    }


ORDER = ("plan_created", "mismatch_recorded", "plan_revised", "case_verified")


def evaluate_scenario(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    runs = []
    with connect() as connection:
        for result in results:
            for row in result["tasks"]:
                case_id = row.get("case_id")
                events = case_events(connection, case_id) if case_id else []
                rows = case_rows(connection, case_id) if case_id else {"versions": []}
                seen: list[dict[str, Any]] = []
                want = 0
                for event in events:
                    current = phase(event)
                    if want < len(ORDER) and current == ORDER[want]:
                        payload = event["payload"]
                        if current == "plan_created" and plan_version_of(event) != 1:
                            continue
                        if current == "mismatch_recorded" and payload.get("node") != "check":
                            continue
                        if current == "plan_revised" and plan_version_of(event) != 2:
                            continue
                        seen.append(
                            {"phase": current, "summary": payload.get("summary"), "at": str(event["occurred_at"])}
                        )
                        want += 1
                second = next((v for v in rows["versions"] if v["version"] == 2), None)
                runs.append(
                    {
                        "run_id": result.get("run_id"),
                        "task": row["task_id"],
                        "case": case_id,
                        "in_order": seen,
                        "version_2_diff": (second or {}).get("diff"),
                        "passed": want == len(ORDER) and second is not None and bool((second or {}).get("diff")),
                    }
                )
    return {
        "checks": {
            "T-PLAN-02": {
                "runs": len(runs),
                "passed_runs": sum(run["passed"] for run in runs),
                "passed": len(runs) >= 3 and all(run["passed"] for run in runs),
            }
        },
        "runs": runs,
    }


def write_new(path: Path, report: Mapping[str, Any]) -> None:
    if path.exists():
        raise CheckError(f"{path} exists; a report is never overwritten")
    path.write_text(json.dumps(report, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("pass", "ablation", "scenario"):
        command = commands.add_parser(name)
        command.add_argument("--result", required=True, action="append", type=Path)
        command.add_argument("--out", required=True, type=Path)
        command.add_argument("--set", default="dev")
    arguments = parser.parse_args(argv)
    try:
        results = [load_result(path) for path in arguments.result]
        if arguments.command == "pass":
            body = evaluate_pass(results[0], arguments.set)
        elif arguments.command == "ablation":
            body = evaluate_ablation(results[0], arguments.set)
        else:
            body = evaluate_scenario(results)
        report = {
            "schema": SCHEMA,
            "command": arguments.command,
            "stack_project": stackenv.project(os.environ),
            "runs": [
                {
                    key: result.get(key)
                    for key in ("run_id", "build_id", "case_wiring", "reader", "date_utc", "set", "label")
                }
                for result in results
            ],
            **body,
        }
        write_new(arguments.out, report)
    except CheckError as error:
        print(str(error), file=sys.stderr)
        return 2
    checks = report["checks"]
    for check_id, item in sorted(checks.items()):
        print(f"{'PASS' if item['passed'] else 'FAIL'}  {check_id}")
    return 0 if all(item["passed"] for item in checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
