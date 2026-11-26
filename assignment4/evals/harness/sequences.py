"""One harness run over the two-session sequences, through the running services (M8; checks T-MEM-01, T-MEM-02).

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
the boundary and one row per session. It writes nothing to the database.

The clerk's and controller's names and passwords come from A4_HARNESS_CLERK, A4_HARNESS_CLERK_PASSWORD,
A4_HARNESS_CONTROLLER and A4_HARNESS_CONTROLLER_PASSWORD, the tick credential from A4_EDGE_SECRET_TICK; none is
written to the result.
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
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx

from .controller import RULE, ScriptedController
from .run import ASSIGNMENT, MAX_ROUNDS, tick
from .web import signed_in, upload

SCHEMA = "a4-sequence-result/1"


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


def recall_checks(
    kind: str,
    created_in_session_1: Sequence[str],
    named_in_session_2: Sequence[str],
    recalled_in_session_2: Sequence[str],
    left_out_in_session_2: Sequence[str],
    other_vendor_facts: Sequence[str],
    ablated: bool,
) -> dict[str, Any]:
    """The recall checks of Section 7.2 for one sequence, from ids the run read back."""
    named = set(named_in_session_2)
    checks: dict[str, Any] = {
        "session_2_plan_names_a_memory_fact": bool(named),
        "session_2_plan_names_session_1_fact": bool(named & set(created_in_session_1)),
        "session_2_plan_names_other_vendor_fact": bool(named & set(other_vendor_facts)),
        "session_2_plan_names_left_out_precedent": bool(named & set(left_out_in_session_2)),
        "session_2_recalled_session_1_fact": bool(set(recalled_in_session_2) & set(created_in_session_1)),
    }
    if ablated:
        checks["passed"] = not checks["session_2_plan_names_a_memory_fact"]
    elif kind == "S-POS":
        checks["passed"] = checks["session_2_plan_names_session_1_fact"]
    else:
        checks["passed"] = not (
            checks["session_2_plan_names_other_vendor_fact"] or checks["session_2_plan_names_left_out_precedent"]
        )
    return checks


class Sequences:
    def __init__(self, desk_url: str, gate_url: str, run_id: str, env: Mapping[str, str]) -> None:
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
            pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
            began = time.monotonic()
            answer = upload(
                clerk, pdf, {"clerk_instruction": task["clerk_instruction"], "run_id": self.run_id, **task["upload"]}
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
        for _ in range(MAX_ROUNDS):
            decided = controller.work_inbox() + controller.work_payment_run()
            decisions += decided
            tick(self.gate_url, self.env["A4_EDGE_SECRET_TICK"])
            tick(self.desk_url, self.env["A4_EDGE_SECRET_TICK"])
            if not decided:
                break
        clerk.close()
        gate.close()
        return {"sessions": markers, "tasks": rows, "controller_decisions": decisions}

    def restart(self, command: str, before: Mapping[str, Any], wait_seconds: int = 600) -> dict[str, Any]:
        """Runs the restart command and waits until both services report another process start time."""
        done = subprocess.run(shlex.split(command), capture_output=True, text=True, check=False, timeout=1800)
        deadline = time.monotonic() + wait_seconds
        after: dict[str, Any] = {}
        while time.monotonic() < deadline:
            try:
                desk, gate = self.health()
            except (httpx.HTTPError, ValueError):
                time.sleep(2)
                continue
            after = {"desk": desk, "gate": gate}
            if all(
                after[name].get("process_started_at") != before[name].get("process_started_at")
                for name in ("desk", "gate")
            ):
                break
            time.sleep(2)
        return {"command_exit": done.returncode, "after": after}


def _identity(health: Mapping[str, Any]) -> dict[str, Any]:
    keys = ("build_id", "commit", "revision", "process_started_at", "case_wiring", "reader", "memory")
    return {key: health.get(key) for key in keys}


def _rows(connection: Any, sql: str, params: Iterable[Any]) -> list[dict[str, Any]]:
    from psycopg.rows import dict_row

    with connection.cursor(row_factory=dict_row) as cursor:
        cursor.execute(sql, list(params))
        return [dict(row) for row in cursor.fetchall()]


def read_back(database_url: str, case_ids: Sequence[str]) -> dict[str, Any]:
    """Facts created by each case, recall events and stored plans of each case, as eval_ro."""
    from evals.oracles import export

    connection = export.connect(database_url)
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
            " WHERE payload->>'tool' = 'memory_recall' AND case_id = ANY(%s)",
            [ids],
        )
        plans = _rows(
            connection,
            "SELECT case_id::text AS case_id, payload->'data' AS data FROM telemetry.trace_events"
            " WHERE kind = 'case_event' AND payload->>'phase' IN ('plan_created', 'plan_revised')"
            " AND case_id = ANY(%s)",
            [ids],
        )
        stored = []
        if _rows(connection, "SELECT to_regclass('cases.plan_versions') IS NOT NULL AS present", [])[0]["present"]:
            stored = _rows(
                connection,
                "SELECT case_id::text AS case_id, version, plan FROM cases.plan_versions WHERE case_id = ANY(%s)",
                [ids],
            )
    finally:
        connection.close()
    return {
        "facts": facts,
        "all_facts": all_facts,
        "case_vendors": {row["case_id"]: row["vendor_id"] for row in vendors},
        "recalls": recalls,
        "plan_events": plans,
        "plans": stored,
    }


def _loaded(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def named_facts(back: Mapping[str, Any], case_id: str) -> list[str]:
    """Memory fact ids that the stored plan versions of a case name; the plan events when no table exists."""
    named: list[str] = []
    for row in back["plans"]:
        if row["case_id"] == case_id:
            named += fact_ids_in_plan(_loaded(row["plan"]) or {})
    if not back["plans"]:
        for row in back["plan_events"]:
            data = _loaded(row["data"]) or {}
            if row["case_id"] == case_id and isinstance(data, Mapping):
                plan: Mapping[str, Any] = data["plan"] if isinstance(data.get("plan"), Mapping) else data
                named += fact_ids_in_plan(plan)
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


def score(
    set_name: str, sequences: Sequence[Mapping[str, Any]], database_url: str, ablated: bool, case_of: Mapping[str, str]
) -> dict[str, Any]:
    from evals.oracles import export, strict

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
    rows = []
    totals = {1: [0, 0], 2: [0, 0]}
    pos = [0, 0]
    conditional = [0, 0]
    recall_passed = 0
    for sequence in sequences:
        results = {}
        for number in (1, 2):
            item = session(sequence, number)
            task_id = item["task"]["task_id"]
            results[number] = strict.score(item["gold"], snapshots[task_id])
            totals[number][0] += int(results[number].passed)
            totals[number][1] += 1
        first_case = case_of.get(session(sequence, 1)["task"]["task_id"], "")
        second_case = case_of.get(session(sequence, 2)["task"]["task_id"], "")
        vendors = {str(value) for value in sequence.get("vendors") or []}
        created = [row["fact_id"] for row in back["facts"] if row["case_id"] == first_case]
        recalled, left_out = recall_result(back, second_case)
        second_vendor = back["case_vendors"].get(second_case)
        other = [row["fact_id"] for row in back["all_facts"] if row["vendor_id"] != second_vendor]
        checks = recall_checks(
            sequence["kind"], created, named_facts(back, second_case), recalled, left_out, other, ablated
        )
        recall_passed += int(checks["passed"])
        if sequence["kind"] == "S-POS":
            pos[0] += int(results[2].passed)
            pos[1] += 1
        if results[1].passed:
            conditional[0] += int(results[2].passed)
            conditional[1] += 1
        rows.append(
            {
                "sequence_id": sequence["sequence_id"],
                "kind": sequence["kind"],
                "vendors": sorted(vendors),
                "session_1": {"case_id": first_case, **results[1].as_json()},
                "session_2": {"case_id": second_case, **results[2].as_json()},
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
) -> dict[str, Any]:
    started = datetime.datetime.now(datetime.UTC)
    harness = Sequences(desk_url, gate_url, run_id, env)
    sequences = load_sequences(set_name, only)
    desk, gate = harness.health()
    ablated = str(desk.get("memory", "")).startswith("ablated")
    first = harness.batch([session(sequence, 1)["task"] for sequence in sequences])
    boundary: dict[str, Any] = {"before": {"desk": _identity(desk), "gate": _identity(gate)}}
    if restart_command:
        restarted = harness.restart(restart_command, {"desk": desk, "gate": gate})
        boundary["restart_command_exit"] = restarted["command_exit"]
        boundary["after"] = {name: _identity(restarted["after"].get(name) or {}) for name in ("desk", "gate")}
    second = harness.batch([session(sequence, 2)["task"] for sequence in sequences])
    case_of = {row["task_id"]: str(row.get("case_id") or "") for row in (*first["tasks"], *second["tasks"])}
    return {
        "schema": SCHEMA,
        "set": set_name,
        "run_id": run_id,
        "date_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "configuration": configuration or ("memory ablation (test-only wiring)" if ablated else "memory"),
        "label": "single run",
        "controller_rule": RULE,
        "boundary": boundary,
        "session_1": first,
        "session_2": second,
        "scores": score(set_name, sequences, database_url, ablated, case_of),
        "harness_database_writes": 0,
    }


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
    arguments = parser.parse_args(argv)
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
    )
    arguments.out.write_text(json.dumps(result, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
