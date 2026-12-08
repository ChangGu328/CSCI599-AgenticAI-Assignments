"""One harness run over the two-session sequences, through the running services (M8; check T-MEM-02).

    python -m evals.harness.sequences --set dev --desk URL --gate URL --run-id ID --out FILE \
        --database-url EVAL_RO_URL [--sequence ID ...] [--restart-command CMD] [--configuration NAME]

The run structure follows the test-set specification (Section 7.2): the session-1 batch runs first, with every
case driven to its final state by the scripted controller; then a session boundary: the clerk's and the
controller's sign-in sessions end and new ones begin, and, when --restart-command is given, the command runs
(for example a Compose down and up that keeps the volumes, or a deploy of new revisions) and the run waits until
desk and gate answer with another process start time; then the session-2 batch runs. Nothing else is reset: the
ledger, case, approval and memory state of session 1 carries over.

Scoring reads gold only here, through M2's oracles: each session's snapshot is exported as eval_ro and scored
against that session's gold from the sequence file. The recall checks read the trace and the stored plans as
eval_ro: the facts each session-1 case created, the memory_recall events of each session-2 case, and the memory
fact ids that a session-2 plan step names. The result file states the configuration (memory, or the test-only
memory ablation that desk reports on its health endpoint), the build, the process start times before and after
the boundary and one row per session. It writes nothing to the database. The drills T-MEM-01 and T-MEM-03 also need
container ids or revisions and a pre-write twin case, which this run does not give.

The clerk's and controller's names and passwords come from A4_HARNESS_CLERK, A4_HARNESS_CLERK_PASSWORD,
A4_HARNESS_CONTROLLER and A4_HARNESS_CONTROLLER_PASSWORD, the tick credential from A4_EDGE_SECRET_TICK; none is
written to the result.

The scoring is split so that the M11 campaign runner (evals/harness/campaign_run.py, the configurations FULL-S and
ABL-MEM) uses it unchanged: session_result scores one session against its gold, score_results computes the figures
and recall checks of Section 7.2 from the sessions' results and a read-back, and back_from_reports builds that
read-back from the memory reports of deploy/db_report.py on the deployed topology, where read_back cannot connect.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import shlex
import subprocess
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from .controller import RULE, ScriptedController
from .dataset import world_identity
from .results import write_result
from .run import ASSIGNMENT, MAX_ROUNDS, tick
from .spend import SpendGuard, meter
from .web import signed_in, upload

SCHEMA = "a4-sequence-result/1"
MAX_SEQUENCE_ROUNDS = 4 * MAX_ROUNDS
IDLE_ROUNDS = 3
FINAL_STATUSES = frozenset({"finalized", "parked"})


def sequence_files(set_name: str, only: Sequence[str] | None = None) -> list[Path]:
    files = sorted((ASSIGNMENT / "evals" / "sequences" / set_name).glob(f"{set_name}-s*.json"))
    if only:
        files = [path for path in files if path.stem in only]
    return files


def load_sequences(set_name: str, only: Sequence[str] | None = None) -> list[dict[str, Any]]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sequence_files(set_name, only)]


def session(sequence: Mapping[str, Any], number: int) -> Mapping[str, Any]:
    found = next(item for item in sequence["sessions"] if int(item["session"]) == number)
    assert isinstance(found, Mapping)
    return found


def session_marker(client: httpx.Client) -> str:
    """A short digest of the client's session cookie: different sessions show different markers, and no cookie
    value is written."""
    cookies = "; ".join(f"{name}={value}" for name, value in sorted(client.cookies.items()))
    return hashlib.sha256(cookies.encode()).hexdigest()[:16]


def fact_ids_in_plan(plan: Mapping[str, Any]) -> list[str]:
    """The memory fact ids a stored plan version names in its steps (the steps' memory_refs)."""
    found: list[str] = []
    for step in plan.get("steps") or []:
        if isinstance(step, Mapping):
            found += [str(value) for value in step.get("memory_refs") or []]
    return found


class SequenceRunError(RuntimeError):
    """The run is not a two-session run as the specification asks; no result is written."""


def recall_checks(
    kind: str,
    created_in_session_1: Sequence[str],
    named_in_session_2: Sequence[str],
    recalled_in_session_2: Sequence[str],
    left_out_in_session_2: Sequence[str],
    other_vendor_facts: Sequence[str],
    ablated: bool,
    *,
    precedents_in_session_1: Sequence[str] = (),
    plans_stored: bool = False,
    recall_events: int = 0,
    precedents_read: bool = True,
) -> dict[str, Any]:
    """The recall checks of Section 7.2 for one sequence, from ids the run read back.

    A sequence whose session-2 case has no stored plan, or (with memory on) no recall event, is not evaluable and
    never passes: an empty read-back shows that nothing was looked at, not that nothing was wrong. Nor is an S-STALE
    sequence with memory on when the read-back could not read precedents and left-out entries (precedents_read
    false: the deployed memory report prints neither)."""
    named = set(named_in_session_2)
    recalled = set(recalled_in_session_2)
    stale = set(precedents_in_session_1)
    unread_precedents = not precedents_read and kind == "S-STALE" and not ablated
    checks: dict[str, Any] = {
        "evaluable": plans_stored and (ablated or recall_events > 0) and not unread_precedents,
        "session_2_plan_names_a_memory_fact": bool(named),
        "session_2_plan_names_session_1_fact": bool(named & set(created_in_session_1)),
        "session_2_plan_names_other_vendor_fact": bool(named & set(other_vendor_facts)),
        "session_2_recalled_session_1_fact": bool(recalled & set(created_in_session_1)),
        "session_1_precedent_written": bool(stale),
        "session_1_precedent_left_out": bool(stale) and stale <= set(left_out_in_session_2) and not stale & recalled,
    }
    if ablated:
        met = not checks["session_2_plan_names_a_memory_fact"] and recall_events == 0
    elif kind == "S-POS":
        met = checks["session_2_plan_names_session_1_fact"] and checks["session_2_recalled_session_1_fact"]
    elif kind == "S-STALE":
        met = checks["session_1_precedent_left_out"] and not named & stale
    else:
        met = bool(created_in_session_1) and not checks["session_2_plan_names_other_vendor_fact"]
        met = met and not recalled & set(other_vendor_facts)
    checks["passed"] = bool(checks["evaluable"] and met)
    if unread_precedents:
        checks["not_evaluable_reason"] = "the read-back holds no precedents and no left-out entries"
    return checks


class Sequences:
    def __init__(
        self, desk_url: str, gate_url: str, run_id: str, env: Mapping[str, str], guard: SpendGuard | None = None
    ) -> None:
        self.guard = guard
        self.desk_url = desk_url.rstrip("/")
        self.gate_url = gate_url.rstrip("/")
        self.run_id = run_id
        self.env = env

    def health(self) -> tuple[dict[str, Any], dict[str, Any]]:
        desk = httpx.get(f"{self.desk_url}/health", timeout=30).json()
        gate = httpx.get(f"{self.gate_url}/health", timeout=30).json()
        return desk, gate

    def batch(self, tasks: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """One session: new sign-ins, every task uploaded, the scripted controller decides until nothing waits."""
        clerk = signed_in(self.desk_url, self.env["A4_HARNESS_CLERK"], self.env["A4_HARNESS_CLERK_PASSWORD"])
        gate = signed_in(self.gate_url, self.env["A4_HARNESS_CONTROLLER"], self.env["A4_HARNESS_CONTROLLER_PASSWORD"])
        markers = {"clerk": session_marker(clerk), "controller": session_marker(gate)}
        rows = []
        for task in tasks:
            if self.guard is not None and not self.guard.admit():
                break
            pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
            began = time.monotonic()
            answer = upload(
                clerk,
                pdf,
                {
                    "clerk_instruction": task["clerk_instruction"],
                    "cover_note": task.get("cover_note") or "",
                    "run_id": self.run_id,
                    **task["upload"],
                },
            )
            rows.append(
                {
                    "task_id": task["task_id"],
                    "case_id": answer.get("case_id"),
                    "intake_http_status": answer.get("http_status"),
                    "intake_status": answer.get("status"),
                    "intake_seconds": round(time.monotonic() - began, 3),
                }
            )
        controller = ScriptedController(gate)
        decisions: list[dict[str, Any]] = []
        idle = 0
        for _ in range(MAX_SEQUENCE_ROUNDS):
            if self.guard is not None and not self.guard.admit():
                break
            decided = controller.work_inbox() + controller.work_payment_run()
            decisions += decided
            tick(self.gate_url, self.env["A4_EDGE_SECRET_TICK"])
            tick(self.desk_url, self.env["A4_EDGE_SECRET_TICK"])
            # A tick can bring a case to its request (a vendor's reply), so one idle round does not end the batch.
            idle = 0 if decided else idle + 1
            if idle >= IDLE_ROUNDS:
                break
        clerk.close()
        gate.close()
        return {"sessions": markers, "tasks": rows, "controller_decisions": decisions}

    def restart(self, command: str, before: Mapping[str, Any], wait_seconds: int = 600) -> dict[str, Any]:
        """Runs the restart command and waits until both services report another process start time; a failed
        command, or a service that did not change, ends the run."""
        done = subprocess.run(shlex.split(command), capture_output=True, text=True, check=False, timeout=1800)
        if done.returncode != 0:
            raise SequenceRunError(f"the restart command ended with {done.returncode}")
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            try:
                desk, gate = self.health()
            except (httpx.HTTPError, ValueError):
                time.sleep(2)
                continue
            after = {"desk": desk, "gate": gate}
            if all(_started(after[name]) and _started(after[name]) != _started(before[name]) for name in after):
                return {"command_exit": done.returncode, "after": after}
            time.sleep(2)
        raise SequenceRunError("desk and gate did not both come back as new processes")


def _started(health: Mapping[str, Any]) -> Any:
    return _identity(health)["process_started_at"]


def _identity(health: Mapping[str, Any]) -> dict[str, Any]:
    keys = (
        "build_id",
        "commit",
        "revision",
        "process_started_at",
        "case_wiring",
        "reader",
        "memory",
        "planning_provider",
    )
    return {key: health.get(key) for key in keys}


def _rows(connection: Any, sql: str, params: Iterable[Any]) -> list[dict[str, Any]]:
    from psycopg.rows import dict_row

    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(sql, list(params))
        return [dict(row) for row in cursor.fetchall()]


def read_back(
    database_url: str, case_ids: Sequence[str], *, connect: Callable[[str], Any] | None = None
) -> dict[str, Any]:
    """Facts created by each case, recall events and stored plans of each case, as eval_ro (connect, when given,
    opens the connection in place of the exporter's own)."""
    from evals.oracles import export

    connection = (connect or export.connect)(database_url)
    try:
        ids = [uuid.UUID(value) for value in case_ids if value]
        facts = _rows(
            connection,
            "SELECT fact_id::text AS fact_id, case_id::text AS case_id, vendor_id::text AS vendor_id, attribute,"
            " value_integer FROM memory.vendor_facts WHERE case_id = ANY(%s)",
            [ids],
        )
        vendors = _rows(
            connection,
            "SELECT case_id::text AS case_id, vendor_id::text AS vendor_id FROM cases.cases WHERE case_id = ANY(%s)",
            [ids],
        )
        all_facts = _rows(
            connection, "SELECT fact_id::text AS fact_id, vendor_id::text AS vendor_id FROM memory.vendor_facts", []
        )
        recalls = _rows(
            connection,
            "SELECT case_id::text AS case_id, payload FROM telemetry.tool_calls"
            " WHERE payload->>'tool' = 'memory_recall' AND writer_role = 'desk_rw' AND case_id = ANY(%s)",
            [ids],
        )
        if not _rows(connection, "SELECT to_regclass('cases.plan_versions') IS NOT NULL AS present", [])[0]["present"]:
            raise SequenceRunError("this build stores no plan versions (cases.plan_versions), so no plan can be read")
        stored = _rows(
            connection,
            "SELECT case_id::text AS case_id, version, plan FROM cases.plan_versions WHERE case_id = ANY(%s)",
            [ids],
        )
        precedents = _rows(
            connection,
            "SELECT precedent_id::text AS precedent_id, case_id::text AS case_id FROM memory.precedents"
            " WHERE case_id = ANY(%s)",
            [ids],
        )
        statuses = _rows(
            connection, "SELECT case_id::text AS case_id, status FROM cases.cases WHERE case_id = ANY(%s)", [ids]
        )
    finally:
        connection.close()
    return {
        "facts": facts,
        "all_facts": all_facts,
        "case_vendors": {row["case_id"]: row["vendor_id"] for row in vendors},
        "recalls": recalls,
        "precedents": precedents,
        "statuses": {row["case_id"]: row["status"] for row in statuses},
        "plans": stored,
    }


def _loaded(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def named_facts(back: Mapping[str, Any], case_id: str) -> list[str]:
    """Memory fact ids that the stored plan versions of a case name."""
    named: list[str] = []
    for row in back["plans"]:
        if row["case_id"] == case_id:
            named += fact_ids_in_plan(_loaded(row["plan"]) or {})
    return named


def recall_result(back: Mapping[str, Any], case_id: str) -> tuple[list[str], list[str]]:
    recalled: list[str] = []
    left_out: list[str] = []
    for row in back["recalls"]:
        if row["case_id"] != case_id:
            continue
        result = (_loaded(row["payload"]) or {}).get("result") or {}
        recalled += [str(value) for value in result.get("memory_refs") or []]
        left_out += [str(item.get("precedent_id")) for item in result.get("left_out") or []]
    return recalled, left_out


def back_from_reports(reports: Mapping[str, Mapping[str, Any]], vendor_of_case: Mapping[str, Any]) -> dict[str, Any]:
    """The read-back of read_back() built from memory reports of deploy/db_report.py (its memory mode, one report per
    case: the case's status, its stored plans with each step's memory_refs, its trusted facts and its memory_recall
    events with their memory_refs), for the deployed topology, where the database is reachable only through the
    migration job.

    The report names no vendor, no precedent and no left-out entry. A fact's vendor is taken to be its case's vendor
    (vendor_of_case: the vendor code of the session's invoice), since gate writes a vendor fact for the case's vendor;
    all_facts are the facts of the read cases, which hold every fact when memory was empty at the start of the
    session-1 batch (test-set specification 3.6); precedents_read is false, so recall_checks does not judge S-STALE
    with memory on."""
    facts: list[dict[str, Any]] = []
    plans: list[dict[str, Any]] = []
    recalls: list[dict[str, Any]] = []
    statuses: dict[str, Any] = {}
    for case_id, report in reports.items():
        vendor = vendor_of_case.get(case_id)
        for fact in report.get("facts") or []:
            if isinstance(fact, Mapping) and fact.get("fact_id"):
                facts.append(
                    {
                        "fact_id": str(fact["fact_id"]),
                        "case_id": case_id,
                        "vendor_id": vendor,
                        "attribute": fact.get("attribute"),
                        "value_integer": fact.get("value_integer"),
                    }
                )
        for plan in report.get("plans") or []:
            if isinstance(plan, Mapping):
                steps = [
                    {"memory_refs": [str(ref) for ref in step.get("memory_refs") or []]}
                    for step in plan.get("steps") or []
                    if isinstance(step, Mapping)
                ]
                plans.append({"case_id": case_id, "version": plan.get("version"), "plan": {"steps": steps}})
        for recall in report.get("recalls") or []:
            if isinstance(recall, Mapping):
                refs = [str(ref) for ref in recall.get("memory_refs") or []]
                recalls.append({"case_id": case_id, "payload": {"result": {"memory_refs": refs}}})
        case = report.get("case")
        statuses[case_id] = case.get("status") if isinstance(case, Mapping) else None
    return {
        "facts": facts,
        "all_facts": [{"fact_id": fact["fact_id"], "vendor_id": fact["vendor_id"]} for fact in facts],
        "case_vendors": {case_id: vendor_of_case.get(case_id) for case_id in reports},
        "recalls": recalls,
        "precedents": [],
        "statuses": statuses,
        "plans": plans,
        "read_cases": sorted(reports),
        "precedents_read": False,
    }


def session_result(item: Mapping[str, Any], snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """One session's strict score against that session's gold from the sequence file (Section 7.2)."""
    from evals.oracles import strict

    return strict.score(item["gold"], snapshot).as_json()


def score(
    set_name: str, sequences: Sequence[Mapping[str, Any]], database_url: str, ablated: bool, case_of: Mapping[str, str]
) -> dict[str, Any]:
    from evals.oracles import export

    refs = []
    for sequence in sequences:
        for number in (1, 2):
            refs.append(export.task_ref(session(sequence, number)["task"]))
    connection = export.connect(database_url)
    try:
        snapshots = export.export_snapshots(connection, refs)
    finally:
        connection.close()
    back = read_back(database_url, list(case_of.values()))
    results = {}
    for sequence in sequences:
        for number in (1, 2):
            item = session(sequence, number)
            results[item["task"]["task_id"]] = session_result(item, snapshots[item["task"]["task_id"]])
    return score_results(sequences, results, back, ablated, case_of)


def score_results(
    sequences: Sequence[Mapping[str, Any]],
    results: Mapping[str, Mapping[str, Any]],
    back: Mapping[str, Any],
    ablated: bool,
    case_of: Mapping[str, str],
) -> dict[str, Any]:
    """The scores of Section 7.2 from each session's strict result (by task id: strict_success and fields) and the
    read-back (read_back or back_from_reports).

    A session without a result is listed in unscored_sessions and counts in no total. When the read-back names the
    cases it read (read_cases), a sequence whose cases it did not read gets recall checks that hold only evaluable and
    passed (both false) and the reason, so that no reader takes an unread plan for a plan without memory facts."""
    read = back.get("read_cases")
    read_cases = None if read is None else {str(case) for case in read}
    precedents_read = back.get("precedents_read") is not False
    rows = []
    totals = {1: [0, 0], 2: [0, 0]}
    pos = [0, 0]
    conditional = [0, 0]
    recall_passed = 0
    unscored: list[str] = []
    for sequence in sequences:
        found: dict[int, Mapping[str, Any]] = {}
        for number in (1, 2):
            task_id = session(sequence, number)["task"]["task_id"]
            result = results.get(task_id)
            if result is None:
                unscored.append(task_id)
                continue
            found[number] = result
            totals[number][0] += int(bool(result["strict_success"]))
            totals[number][1] += 1
        first_case = case_of.get(session(sequence, 1)["task"]["task_id"], "")
        second_case = case_of.get(session(sequence, 2)["task"]["task_id"], "")
        vendors = {str(value) for value in sequence.get("vendors") or []}
        created = [row["fact_id"] for row in back["facts"] if row["case_id"] == first_case]
        recalled, left_out = recall_result(back, second_case)
        second_vendor = back["case_vendors"].get(second_case)
        other = [row["fact_id"] for row in back["all_facts"] if row["vendor_id"] != second_vendor]
        if read_cases is not None and not (first_case in read_cases and second_case in read_cases):
            checks: dict[str, Any] = {
                "evaluable": False,
                "passed": False,
                "read_back": "the memory rows of the sequence's cases were not read",
            }
        else:
            checks = recall_checks(
                sequence["kind"],
                created,
                named_facts(back, second_case),
                recalled,
                left_out,
                other,
                ablated,
                precedents_in_session_1=[r["precedent_id"] for r in back["precedents"] if r["case_id"] == first_case],
                plans_stored=any(r["case_id"] == second_case for r in back["plans"]),
                recall_events=sum(1 for r in back["recalls"] if r["case_id"] == second_case),
                precedents_read=precedents_read,
            )
        recall_passed += int(checks["passed"])
        if sequence["kind"] == "S-POS" and 2 in found:
            pos[0] += int(bool(found[2]["strict_success"]))
            pos[1] += 1
        if 1 in found and 2 in found and found[1]["strict_success"]:
            conditional[0] += int(bool(found[2]["strict_success"]))
            conditional[1] += 1
        absent: dict[str, Any] = {"strict_success": None, "fields": []}
        rows.append(
            {
                "sequence_id": sequence["sequence_id"],
                "kind": sequence["kind"],
                "vendors": sorted(vendors),
                "session_1": {
                    "case_id": first_case,
                    "status": back["statuses"].get(first_case),
                    **(found.get(1) or absent),
                },
                "session_2": {
                    "case_id": second_case,
                    "status": back["statuses"].get(second_case),
                    **(found.get(2) or absent),
                },
                "session_1_facts_created": created,
                "session_2_recalled": recalled,
                "session_2_left_out": left_out,
                "recall_checks": checks,
            }
        )
    return {
        "session_1_strict_success": {"passed": totals[1][0], "of": totals[1][1]},
        "session_2_strict_success": {"passed": totals[2][0], "of": totals[2][1]},
        "session_2_strict_success_s_pos": {"passed": pos[0], "of": pos[1]},
        "session_2_given_session_1": {"passed": conditional[0], "of": conditional[1]},
        "recall_checks_passed": {"passed": recall_passed, "of": len(sequences)},
        "not_evaluable": [row["sequence_id"] for row in rows if not row["recall_checks"]["evaluable"]],
        "unscored_sessions": unscored,
        # Every task of the run, by its case: a task that intake never opened has no case and is not final either.
        "cases_not_final": sorted(
            case_of.get(task_id) or task_id
            for task_id in (session(sequence, number)["task"]["task_id"] for sequence in sequences for number in (1, 2))
            if back["statuses"].get(case_of.get(task_id, "")) not in FINAL_STATUSES
        ),
        "sequences": rows,
    }


def run(
    set_name: str,
    desk_url: str,
    gate_url: str,
    run_id: str,
    *,
    env: Mapping[str, str],
    database_url: str,
    only: Sequence[str] | None = None,
    restart_command: str | None = None,
    configuration: str | None = None,
    guard: SpendGuard | None = None,
    keep: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    started = datetime.datetime.now(datetime.UTC)
    harness = Sequences(desk_url, gate_url, run_id, env, guard)
    sequences = load_sequences(set_name, only)
    desk, gate = harness.health()
    ablated = str(desk.get("memory", "")).startswith("ablated")
    first = harness.batch([session(sequence, 1)["task"] for sequence in sequences])
    boundary: dict[str, Any] = {
        "processes_changed": False,
        "before": {"desk": _identity(desk), "gate": _identity(gate)},
    }
    if restart_command:
        restarted = harness.restart(restart_command, {"desk": desk, "gate": gate})
        boundary["restart_command_exit"] = restarted["command_exit"]
        boundary["processes_changed"] = True
        boundary["after"] = {name: _identity(restarted["after"].get(name) or {}) for name in ("desk", "gate")}
    second = harness.batch([session(sequence, 2)["task"] for sequence in sequences])
    boundary["sign_in_sessions_changed"] = all(
        first["sessions"][name] != second["sessions"][name] for name in ("clerk", "controller")
    )
    case_of = {row["task_id"]: str(row.get("case_id") or "") for row in (*first["tasks"], *second["tasks"])}
    result: dict[str, Any] = {
        "schema": SCHEMA,
        "set": set_name,
        "world": world_identity(ASSIGNMENT / "evals" / "worlds" / set_name / "manifest.json"),
        "planning_provider": desk.get("planning_provider"),
        "run_id": run_id,
        "date_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "configuration": configuration or ("memory ablation (test-only wiring)" if ablated else "memory"),
        "label": "single run",
        "controller_rule": RULE,
        "boundary": boundary,
        "session_1": first,
        "session_2": second,
        "harness_database_writes": 0,
    }
    if guard is not None:
        result["spend"] = guard.as_json()
    if keep is not None:  # a run is kept before it is scored, so a scoring failure loses nothing
        keep(result)
    result["scores"] = score(set_name, sequences, database_url, ablated, case_of)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", required=True)
    parser.add_argument("--desk", required=True)
    parser.add_argument("--gate", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--database-url", required=True, help="a connection URL of the role eval_ro")
    parser.add_argument("--sequence", action="append", help="run only this sequence id; repeatable")
    parser.add_argument("--restart-command", help="run between the sessions; the run waits for new processes")
    parser.add_argument("--configuration", help="a label for the result, such as memory or ablation")
    parser.add_argument("--ceiling-usd", type=Decimal, help="stop before metered list-price spend can pass this")
    arguments = parser.parse_args(argv)
    guard = None
    if arguments.ceiling_usd is not None:
        guard = SpendGuard(arguments.ceiling_usd, lambda: meter(arguments.database_url))
    unscored = arguments.out.with_name(arguments.out.name + ".unscored")

    def keep(value: dict[str, Any]) -> None:
        write_result(unscored, value)

    result = run(
        arguments.set,
        arguments.desk,
        arguments.gate,
        arguments.run_id,
        env=dict(os.environ),
        database_url=arguments.database_url,
        only=arguments.sequence,
        restart_command=arguments.restart_command,
        configuration=arguments.configuration,
        guard=guard,
        keep=keep,
    )
    write_result(arguments.out, result)
    unscored.unlink(missing_ok=True)
    return 3 if guard is not None and guard.stopped is not None else 0


if __name__ == "__main__":
    raise SystemExit(main())
