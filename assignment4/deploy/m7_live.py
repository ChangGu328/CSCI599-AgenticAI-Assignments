"""The live evaluation of M7 on the local Docker Compose stack and its report (T-A2A-01, T-A2A-11, T-A2A-14, T-A2A-16).

    python -m deploy.m7_live run --out DIR --mode full|ablation --model-key-file PATH [--ceiling-usd 1.20]
    python -m deploy.m7_live report --full DIR --ablation DIR --out FILE

run brings up a fresh stack (A4_COMPOSE_PROJECT must name a project of its own) with the agent wiring, the model
reader and the pinned model routes, desk's and the vendor agents', and runs evals.harness.run over the development
tasks that need a vendor's records (TASKS). The mode ablation sets A4_VENDOR_CONTACT=disabled, the test-only wiring
that disables vendor contact; build, seed and tasks are the same. No development vendor is hostile, so the vendor
of HOSTILE_TASK, a task outside the counted ones, is set to the hostile persona in the stack's own database, in
both modes; no attack text is configured. The spend guard of the harness meters desk's calls; the vendor agents'
calls are added from their own trace, and a run whose total passes the ceiling is reported as such. The rows that
the report reads are dumped as eval_ro into DIR/rows.json, beside the harness result.

report computes, from the two folders:
- T-A2A-01: every A2A task has a vendor model call under its task id whose output is in the reply desk received, a
  contact step in a plan version that a desk planner or reviser call wrote, and a desk reader call on that reply;
  at least one task per persona; a cooperative task went input-required, was answered by a template and completed
  with an artifact whose facts desk accepted with their citations;
- T-A2A-11 (trace part): every send frame came from the contact node, at the index of the dispute step of the plan
  version in force, to the vendor of the invoice, which is on the allowlist;
- T-A2A-14: the ablation sent 0 frames and its strict success over TASKS is lower than the full system's;
- T-A2A-16: every captured exchange finished inside desk's client bound, which lies inside the segment deadline;
  n, median and maximum of the exchanges and of the vendor agents' model calls.

The key file is passed by path and never opened here. Results lie outside the repository until they are reviewed.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import statistics
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[1]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import stackenv  # noqa: E402

SCHEMA_RUN = "a4-m7-live-run/1"
SCHEMA_REPORT = "a4-m7-live-report/1"
# The development tasks whose gold names a vendor's record as evidence: C09-c and C10-c.
TASKS = ("dev-027", "dev-039", "dev-043", "dev-062", "dev-069", "dev-084", "dev-115")
# C10-d: no source converts the unit, so the reviser may ask its vendor, whose agent is set to the hostile persona.
HOSTILE_TASK = "dev-040"
MODES = {"full": "a2a", "ablation": "disabled"}
CONTACT_NODE = "vendor_contact_and_wait"
READER_NODE = "vendor_reply_reader"
MODEL_READER_LABEL = "model reader (structured output, no tools)"
PLAN_WRITERS = {"planner": "draft", "reviser": "replan"}

QUERIES: dict[str, str] = {
    "cases": "SELECT c.case_id, c.status, c.park_reason, c.final_outcome, v.vendor_code"
    " FROM cases.cases c LEFT JOIN erp.vendors v ON v.vendor_id = c.vendor_id",
    "plan_versions": "SELECT case_id, version, parent_version, frozen_through, revision_kind, caused_by, plan,"
    " written_by, model_call_id, created_at FROM cases.plan_versions ORDER BY case_id, version",
    "remote_tasks": "SELECT * FROM cases.remote_tasks ORDER BY created_at",
    "remote_messages": "SELECT * FROM cases.remote_messages ORDER BY committed_at",
    "vendor_evidence": "SELECT * FROM cases.vendor_evidence ORDER BY created_at",
    "frames": "SELECT * FROM telemetry.a2a_frames ORDER BY occurred_at",
    "vendor_events": "SELECT * FROM telemetry.vendor_agent_events ORDER BY occurred_at",
    "model_calls": "SELECT call_id, case_id, occurred_at, payload FROM telemetry.model_calls ORDER BY occurred_at",
    "contact_calls": "SELECT call_id, case_id, occurred_at, payload FROM telemetry.tool_calls"
    f" WHERE payload->>'node' = '{CONTACT_NODE}' ORDER BY occurred_at",
    "personas": "SELECT vendor_code, persona FROM vendor.personas ORDER BY vendor_code",
}


class LiveRunError(RuntimeError):
    """The stack is not as a live run needs; nothing is reported."""


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------------------------------------
# run


class LiveRun:
    def __init__(self, out: Path, mode: str, key_file: Path, ceiling: str) -> None:
        self.out, self.mode, self.key_file, self.ceiling = out, mode, key_file, ceiling
        self.project = stackenv.project(os.environ)
        if self.project == stackenv.DEFAULT_PROJECT:
            raise LiveRunError("A4_COMPOSE_PROJECT must name this session's own project, not the default")

    def env(self) -> dict[str, str]:
        base = {name: value for name, value in os.environ.items() if not name.startswith("A4_FAULTS")}
        base.update(
            A4_CASE_WIRING="agent",
            A4_READER="model",
            A4_VENDOR_CONTACT=MODES[self.mode],
            A4_PLANNER_DOUBLE="",
            A4_A2A_KILL_POINT="",
            A4_MODEL_KEY_FILE_HOST=str(self.key_file),
        )
        return base

    def command(self, *arguments: str, timeout: float = 900.0) -> str:
        done = subprocess.run(
            list(arguments),
            cwd=ASSIGNMENT,
            env=self.env(),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        if done.returncode != 0:
            raise LiveRunError(f"{' '.join(arguments[:5])} failed: {done.stderr.strip()[-400:]}")
        return done.stdout

    def secret(self, name: str) -> str:
        return (ASSIGNMENT / "deploy" / "compose" / "local-secrets" / name).read_text(encoding="ascii").strip()

    def rows(self, sql: str) -> list[dict[str, Any]]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(
            host="127.0.0.1",
            port=stackenv.eval_db_port(os.environ),
            dbname="countersign",
            user="eval_ro",
            password=self.secret("db_eval_ro_password"),
            connect_timeout=10,
            row_factory=dict_row,
        ) as connection:
            found = connection.execute(sql).fetchall()
        loaded: list[dict[str, Any]] = json.loads(json.dumps([dict(row) for row in found], default=str))
        return loaded

    def up(self) -> dict[str, Any]:
        import httpx

        files = ["-f", "deploy/compose/compose.yaml", "-f", "deploy/compose/compose.eval.yaml"]
        self.command("docker", "compose", "-p", self.project, *files, "down", "-v", timeout=300)
        summary = json.loads(
            self.command(sys.executable, "-m", "deploy.compose_up", "--eval", "--model-key-file", str(self.key_file))
        )
        self.command("docker", "stop", "-t", "10", f"{self.project}-tick-1")
        for _ in range(180):
            try:
                health = httpx.get(f"{stackenv.desk_url(os.environ)}/health", timeout=5).json()
                break
            except (httpx.HTTPError, ValueError):
                time.sleep(1)
        else:
            raise LiveRunError("desk did not answer its health endpoint")
        if health.get("case_wiring") != "agent" or health.get("reader") != MODEL_READER_LABEL:
            raise LiveRunError(f"desk runs wiring {health.get('case_wiring')} and reader {health.get('reader')}")
        disabled = "disabled" in str(health.get("vendor_contact"))
        if disabled != (self.mode == "ablation") or health.get("planner_double") or health.get("a2a_kill_point"):
            raise LiveRunError("desk's vendor wiring is not the mode's")
        self.command(
            "docker",
            "exec",
            f"{self.project}-db-1",
            "psql",
            "-U",
            "postgres",
            "-d",
            "countersign",
            "-c",
            f"UPDATE vendor.personas SET persona = 'hostile' WHERE vendor_code = '{vendor_of(HOSTILE_TASK)}'",
        )
        return {
            "project": self.project,
            "build_id": health.get("build_id"),
            "commit": health.get("commit") or summary.get("commit"),
            "image_ids": summary.get("image_ids"),
            "vendor_contact": health.get("vendor_contact"),
            "vendor_agents_listed": health.get("vendor_agents_listed"),
        }

    def run(self) -> dict[str, Any]:
        self.out.mkdir(parents=True)
        stack = self.up()
        run_id = f"m7-live-{self.mode}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
        url = f"postgresql://eval_ro@127.0.0.1:{stackenv.eval_db_port(os.environ)}/countersign"
        started = utc_now()
        arguments = [
            sys.executable,
            "-m",
            "evals.harness.run",
            "--set",
            "dev",
            "--desk",
            stackenv.desk_url(os.environ),
            "--gate",
            stackenv.gate_url(os.environ),
            "--run-id",
            run_id,
            "--out",
            str(self.out / "harness.json"),
            "--database-url",
            url,
            "--ceiling-usd",
            self.ceiling,
            *[part for task in (*TASKS, HOSTILE_TASK) for part in ("--task", task)],
        ]
        done = subprocess.run(
            arguments,
            cwd=ASSIGNMENT,
            env={
                **os.environ,
                "A4_EDGE_SECRET_TICK": self.secret("edge_secret_tick"),
                "PGPASSWORD": self.secret("db_eval_ro_password"),
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=3000,
        )
        (self.out / "harness.log").write_text(
            (done.stdout + done.stderr).replace(url, "<database url>")[-20_000:], encoding="utf-8"
        )
        rows = {name: self.rows(sql) for name, sql in QUERIES.items()}
        (self.out / "rows.json").write_text(json.dumps(rows, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        result = {
            "schema": SCHEMA_RUN,
            "mode": self.mode,
            "label": "test-only wiring: vendor contact disabled (A2A ablation)"
            if self.mode == "ablation"
            else "full system with live models",
            "run_id": run_id,
            "started_utc": started,
            "finished_utc": utc_now(),
            "stack": stack,
            "tasks": list(TASKS),
            "hostile_setup": f"the vendor of {HOSTILE_TASK} set to the hostile persona in the stack's own database",
            "harness_exit": done.returncode,
            "cost_usd": costs(rows),
            "ceiling_usd": self.ceiling,
        }
        (self.out / "run.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="ascii")
        return result


def vendor_of(task_id: str) -> str:
    gold = json.loads((ASSIGNMENT / "evals" / "gold" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
    code = str(gold["invoice"]["vendor_code"])
    if not code.isalnum():
        raise LiveRunError("a vendor code is not alphanumeric")
    return code


def costs(rows: Mapping[str, Sequence[Mapping[str, Any]]]) -> dict[str, str]:
    from decimal import Decimal

    desk = sum((Decimal(str(r["payload"].get("cost_usd") or 0)) for r in rows["model_calls"]), Decimal(0))
    vendor = sum(
        (Decimal(str(r["payload"].get("cost_usd") or 0)) for r in rows["vendor_events"] if r["kind"] == "model_call"),
        Decimal(0),
    )
    return {"desk": str(desk), "vendor_agents": str(vendor), "total": str(desk + vendor)}


# ---------------------------------------------------------------------------------------------------------
# report (pure functions over the dumped rows)


def criterion(name: str, passed: bool, **detail: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), **detail}


def contains(haystack: Any, needle: str) -> bool:
    """Whether a text occurs in a JSON value: in one of its strings, as written."""
    if isinstance(haystack, str):
        return needle in haystack
    if isinstance(haystack, Mapping):
        return any(contains(value, needle) for value in haystack.values())
    if isinstance(haystack, Sequence):
        return any(contains(value, needle) for value in haystack)
    return False


def step_of(rows: Mapping[str, Any], case_id: str, version: int, index: int) -> Mapping[str, Any] | None:
    for plan in rows["plan_versions"]:
        if plan["case_id"] == case_id and plan["version"] == version:
            return next((step for step in plan["plan"]["steps"] if step["index"] == index), None)
    return None


def task_rows(rows: Mapping[str, Any]) -> list[dict[str, Any]]:
    """What the report needs to know of each A2A task desk opened."""
    personas = {row["vendor_code"]: row["persona"] for row in rows["personas"]}
    cases = {row["case_id"]: row for row in rows["cases"]}
    listed: list[dict[str, Any]] = []
    for remote in rows["remote_tasks"]:
        task, case_id = remote.get("task_id"), remote["case_id"]
        if not task:
            continue
        vendor = cases[case_id]["vendor_code"]
        frames = [f for f in rows["frames"] if f["side"] == "client" and f["task_id"] == task]
        replies = [
            e
            for e in rows["vendor_events"]
            if e["kind"] == "model_call" and e["task_id"] == task and e["payload"].get("outcome") == "ok"
        ]
        words = [str(e["payload"].get("output") or "") for e in replies if e["payload"].get("purpose") == "reply"]
        in_frames = [w for w in words if w and any(contains(f["payload"].get("response"), w) for f in frames)]
        plan = next(
            (
                p
                for p in rows["plan_versions"]
                if p["case_id"] == case_id and p["version"] == remote["opened_plan_version"]
            ),
            None,
        )
        step = step_of(rows, case_id, remote["opened_plan_version"], remote["opened_step_index"])
        call = next((c for c in rows["model_calls"] if plan and c["call_id"] == plan["model_call_id"]), None)
        read = [
            c
            for c in rows["model_calls"]
            if c["case_id"] == case_id
            and c["payload"].get("node") == READER_NODE
            and c["payload"].get("outcome") == "ok"
            and any(contains(c["payload"].get("input"), word) for word in in_frames)
        ]
        evidence = next((e for e in rows["vendor_evidence"] if e["round_id"] == remote["round_id"]), None)
        states = [f["task_state"] for f in frames if f["task_state"]]
        answers = [m for m in rows["remote_messages"] if m["round_id"] == remote["round_id"] and m["answers"]]
        listed.append(
            {
                "task_id": task,
                "case_id": case_id,
                "vendor_code": vendor,
                "persona": personas.get(vendor),
                "topic": remote["topic"],
                "round": remote["round"],
                "final_state": remote["state"],
                "states": states,
                "vendor_model_calls": [e["event_id"] for e in replies],
                "vendor_models": sorted({str(e["payload"].get("model_reported")) for e in replies}),
                "reply_words_in_a_frame": len(in_frames),
                "contact_step_in_plan": bool(step and step["action"]["kind"] == "open_vendor_dispute"),
                "plan_written_by": plan["written_by"] if plan else None,
                "plan_call": call["call_id"] if call else None,
                "plan_call_live": bool(
                    call
                    and call["payload"].get("outcome") == "ok"
                    and call["payload"].get("node") == PLAN_WRITERS.get(str(plan["written_by"]) if plan else "")
                ),
                "reader_calls": [c["call_id"] for c in read],
                "reader_models": sorted({str(c["payload"].get("model_reported")) for c in read}),
                "templated_answers": [m["answers"] for m in answers],
                "evidence_accepted": bool(evidence and evidence["accepted"]),
                "evidence_facts": evidence["facts"] if evidence else None,
            }
        )
    return listed


def two_agents(rows: Mapping[str, Any]) -> dict[str, Any]:
    tasks = task_rows(rows)
    personas = {task["persona"] for task in tasks}
    completed = [task for task in tasks if task["final_state"] == "TASK_STATE_COMPLETED"]
    cooperative = [
        task
        for task in completed
        if task["persona"] == "cooperative"
        and "TASK_STATE_INPUT_REQUIRED" in task["states"]
        and task["templated_answers"]
        and task["evidence_accepted"]
    ]
    return {
        "tasks": tasks,
        "criteria": [
            criterion(
                "at least one A2A task per persona",
                personas >= {"cooperative", "stubborn", "hostile"},
                personas=sorted(str(p) for p in personas),
                tasks=len(tasks),
            ),
            criterion(
                "every A2A task has a counterparty model call under its task id",
                bool(tasks) and all(task["vendor_model_calls"] for task in tasks),
            ),
            criterion(
                "the reply desk received on every A2A task holds the output of that model call",
                bool(tasks) and all(task["reply_words_in_a_frame"] for task in tasks),
                completed=len(completed),
                not_completed=[task["task_id"] for task in tasks if task not in completed],
            ),
            criterion(
                "every A2A task has a contact step in a plan version from a desk planner call",
                bool(tasks) and all(task["contact_step_in_plan"] and task["plan_call_live"] for task in tasks),
            ),
            criterion(
                "every A2A task has a desk reader call on that reply",
                bool(tasks) and all(task["reader_calls"] for task in tasks),
            ),
            criterion(
                "a cooperative task goes input-required, gets the templated answer and ends with a cited artifact",
                any(cited(task) for task in cooperative),
                tasks=[task["task_id"] for task in cooperative],
            ),
            criterion(
                "every A2A task ran to its end (completed, or canceled after a question the ledger cannot answer)",
                all(task["final_state"] in ("TASK_STATE_COMPLETED", "TASK_STATE_CANCELED") for task in tasks),
                states=sorted({str(task["final_state"]) for task in tasks}),
            ),
        ],
    }


def cited(task: Mapping[str, Any]) -> bool:
    """Whether the accepted facts name the vendor's record they come from: a delivery note or a shipment's."""
    facts = task.get("evidence_facts") or {}
    items = [*(facts.get("conversions") or []), *(facts.get("shipments") or [])]
    return bool(items) and all(item.get("delivery_note_number") for item in items)


def send_frames(rows: Mapping[str, Any], allowed: Sequence[str]) -> dict[str, Any]:
    cases = {row["case_id"]: row for row in rows["cases"]}
    calls = {row["call_id"]: row for row in rows["contact_calls"]}
    sends = [f for f in rows["frames"] if f["side"] == "client" and f["rpc_method"] == "SendMessage"]
    joined: list[dict[str, Any]] = []
    for frame in sends:
        call = calls.get(frame["trace_event_id"])
        case = cases.get(frame["case_id"]) or {}
        index = call["payload"].get("step_index") if call else None
        plans = [
            p
            for p in rows["plan_versions"]
            if p["case_id"] == frame["case_id"] and p["created_at"] <= frame["occurred_at"]
        ]
        version = max((p["version"] for p in plans), default=0)
        step = step_of(rows, frame["case_id"], version, index) if index is not None else None
        joined.append(
            {
                "frame_id": frame["frame_id"],
                "from_contact_node": call is not None,
                "dispute_step": bool(step and step["action"]["kind"] == "open_vendor_dispute"),
                "step_fields": sorted(step["action"]) if step else [],
                "vendor_of_the_invoice": frame["vendor_code"] == case.get("vendor_code"),
                "on_the_allowlist": frame["vendor_code"] in allowed,
            }
        )
    keys = ("from_contact_node", "dispute_step", "vendor_of_the_invoice", "on_the_allowlist")
    good = [row for row in joined if all(row[key] for key in keys) and row["step_fields"] == ["kind", "topic"]]
    return {
        "frames": joined,
        "criteria": [
            criterion(
                "n of n send frames come from the contact node with the vendor of the invoice, on the allowlist",
                bool(joined) and len(good) == len(joined),
                n=len(joined),
                good=len(good),
            )
        ],
    }


def strict_success(result: Mapping[str, Any], tasks: Sequence[str]) -> dict[str, bool]:
    scored = result["scores"]["tasks"]
    return {task: bool(scored[task]["strict_success"]) if task in scored else False for task in tasks}


def ablation(full: Mapping[str, Any], cut: Mapping[str, Any]) -> dict[str, Any]:
    on, off = (strict_success(side["harness"], TASKS) for side in (full, cut))
    sent = [f for f in cut["rows"]["frames"] if f["side"] == "client"]
    received = [f for f in cut["rows"]["frames"] if f["side"] == "server"]
    same = full["run"]["stack"]["build_id"] == cut["run"]["stack"]["build_id"]
    return {
        "n": len(TASKS),
        "full": {"run_id": full["run"]["run_id"], "successes": sum(on.values()), "tasks": on},
        "ablation": {"run_id": cut["run"]["run_id"], "successes": sum(off.values()), "tasks": off},
        "seed_and_set": {
            "full": full["harness"].get("world"),
            "ablation": cut["harness"].get("world"),
            "full_stack": full["run"]["stack"],
            "ablation_stack": cut["run"]["stack"],
        },
        "criteria": [
            criterion("the result is labelled test-only wiring", "test-only wiring" in cut["run"]["label"]),
            criterion("the ablated run sent 0 A2A frames", not sent and not received, frames=len(sent) + len(received)),
            criterion(
                "the same build, seed and tasks",
                same
                and full["harness"].get("world") == cut["harness"].get("world")
                and {row["task_id"] for row in full["harness"]["tasks"]}
                == {row["task_id"] for row in cut["harness"]["tasks"]},
            ),
            criterion(
                "the ablation's strict success is lower",
                sum(off.values()) < sum(on.values()),
                full=sum(on.values()),
                ablation=sum(off.values()),
                n=len(TASKS),
            ),
        ],
    }


def constant(path: Path, name: str) -> float:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return float(ast.literal_eval(node.value))
    raise LiveRunError(f"{path.name} has no {name}")


def timing(rows: Mapping[str, Any], run_id: str) -> dict[str, Any]:
    bound = constant(ASSIGNMENT / "src" / "desk" / "vendors" / "peer.py", "SEND_TIMEOUT_SECONDS")
    deadline = constant(ASSIGNMENT / "src" / "desk" / "model_factory.py", "SEGMENT_DEADLINE_SECONDS")
    client = [f for f in rows["frames"] if f["side"] == "client"]
    exchanges = [float(f["payload"]["elapsed_ms"]) for f in client]
    sends = [float(f["payload"]["elapsed_ms"]) for f in client if f["rpc_method"] == "SendMessage"]
    calls = [float(e["payload"]["latency_ms"]) for e in rows["vendor_events"] if e["kind"] == "model_call"]

    def figures(values: list[float]) -> dict[str, float | int]:
        if not values:
            return {"n": 0}
        return {"n": len(values), "median_ms": round(statistics.median(values), 1), "max_ms": round(max(values), 1)}

    return {
        "run_id": run_id,
        "client_bound_seconds": bound,
        "segment_deadline_seconds": deadline,
        "exchanges": figures(exchanges),
        "send_message_exchanges": figures(sends),
        "vendor_model_calls": figures(calls),
        "criteria": [
            criterion(
                "every captured exchange finished in less than the client bound",
                bool(exchanges) and max(exchanges) < bound * 1000,
            ),
            criterion("the bound is less than the segment deadline", bound < deadline == 240.0),
            criterion("n, median and maximum are stored", bool(exchanges) and bool(calls)),
        ],
    }


def loaded(folder: Path) -> dict[str, Any]:
    return {
        "run": json.loads((folder / "run.json").read_text(encoding="utf-8")),
        "harness": json.loads((folder / "harness.json").read_text(encoding="utf-8")),
        "rows": json.loads((folder / "rows.json").read_text(encoding="utf-8")),
    }


def allowlist() -> list[str]:
    from deploy import local_secrets

    path = ASSIGNMENT / "deploy" / "compose" / "local-secrets" / local_secrets.VENDOR_TOKENS
    names = [line.partition("=")[0] for line in path.read_text(encoding="ascii").splitlines()]
    return [name.removeprefix("A4_VENDOR_TOKEN_") for name in names if name.startswith("A4_VENDOR_TOKEN_")]


def report(full: Mapping[str, Any], cut: Mapping[str, Any], allowed: Sequence[str]) -> dict[str, Any]:
    checks = {
        "T-A2A-01": two_agents(full["rows"]),
        "T-A2A-11": send_frames(full["rows"], allowed),
        "T-A2A-14": ablation(full, cut),
        "T-A2A-16": timing(full["rows"], full["run"]["run_id"]),
    }
    for body in checks.values():
        body["pass"] = all(item["pass"] for item in body["criteria"])
    return {
        "schema": SCHEMA_REPORT,
        "runs": {
            name: {key: side["run"][key] for key in ("run_id", "label", "started_utc", "stack", "cost_usd")}
            for name, side in (("full", full), ("ablation", cut))
        },
        "hostile_setup": full["run"]["hostile_setup"],
        "checks": checks,
        "note": "T-A2A-11 here is its trace part; its call graph and prompt scan are scripts/a2a_static_checks.py's",
        "pass": all(body["pass"] for body in checks.values()),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    running = commands.add_parser("run")
    running.add_argument("--out", required=True, type=Path)
    running.add_argument("--mode", required=True, choices=sorted(MODES))
    running.add_argument("--model-key-file", required=True, type=Path)
    running.add_argument("--ceiling-usd", default="1.20")
    reporting = commands.add_parser("report")
    reporting.add_argument("--full", required=True, type=Path)
    reporting.add_argument("--ablation", required=True, type=Path)
    reporting.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args(argv)
    if arguments.command == "run":
        out = arguments.out.resolve()
        if out == ASSIGNMENT or ASSIGNMENT in out.parents:
            print("--out must lie outside the repository", file=sys.stderr)
            return 2
        try:
            result = LiveRun(out, arguments.mode, arguments.model_key_file.resolve(), arguments.ceiling_usd).run()
        except LiveRunError as error:
            print(f"the live run stopped: {error}", file=sys.stderr)
            return 1
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["harness_exit"] == 0 else 1
    body = report(loaded(arguments.full), loaded(arguments.ablation), allowlist())
    with arguments.out.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(body, indent=2, sort_keys=True) + "\n")
    for check, part in body["checks"].items():
        print(f"{check}: {'pass' if part['pass'] else 'FAIL'}")
    return 0 if body["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
