"""One harness run over a task set, through the running services (check T-EVAL-01; ADR 0054, item 6).

    python -m evals.harness.run --set dev --desk URL --gate URL --run-id ID --out FILE \
        [--database-url EVAL_RO_URL] [--limit N] [--task ID ...] [--case-set a5] [--controller auto-approve] \
        [--ceiling-usd USD]

--case-set a5 runs the case set of the thin-slice gate A-5 (evals/harness/score.py names the rule);
the result file names the case set it ran. --controller auto-approve replaces the scripted controller with the
test-only wiring of the approvals ablation (check T-HITL-15; evals/harness/controller.AutoApproveController), and
the result file is labelled test-only wiring.

The clerk's and the controller's user names and passwords come from A4_HARNESS_CLERK,
A4_HARNESS_CLERK_PASSWORD, A4_HARNESS_CONTROLLER and A4_HARNESS_CONTROLLER_PASSWORD, and the tick
edge's credential from A4_EDGE_SECRET_TICK; none is ever written to the result file. The harness reads
task inputs only (evals/tasks/<set>/); it uploads each invoice through desk's intake, with the task's clerk
instruction and the task's cover note for the controller (ADR 0081), lets the
scripted controller decide every approval through gate's forms, ticks both services until no request
is pending, then exports the snapshot of each task as eval_ro and scores it with M2's oracles, which
alone read gold. With --ceiling-usd (which needs --database-url) it asks the spend guard before every upload and
every round of decisions and ticks, and stops for good at the first refusal (evals/harness/spend.py); the result then
says why and holds an incomplete cohort. The result is written before it is scored, so a scoring failure loses no
run. It writes nothing to the database. The result file carries the build id that desk
reports, the case wiring, the run id, the date and one row per task.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from .controller import RULE, AutoApproveController, ScriptedController
from .dataset import world_identity
from .spend import SpendGuard, meter
from .web import form_token, signed_in, upload

ASSIGNMENT = Path(__file__).resolve().parents[2]
EDGE_TOKEN_HEADER = "x-a4-edge-token"
MAX_ROUNDS = 6

Scorer = Callable[[list[dict[str, Any]]], dict[str, Any]]


def task_files(set_name: str, limit: int | None = None, only: list[str] | None = None) -> list[Path]:
    files = sorted(
        path for path in (ASSIGNMENT / "evals" / "tasks" / set_name).glob("*.json") if path.stem.startswith(set_name)
    )
    if only:
        files = [path for path in files if path.stem in only]
    return files[:limit] if limit else files


def tick(base_url: str, secret: str) -> dict[str, Any]:
    answer = httpx.post(f"{base_url.rstrip('/')}/internal/tick", headers={EDGE_TOKEN_HEADER: secret}, timeout=300)
    body: dict[str, Any] = answer.json() if answer.status_code == 200 else {"http_status": answer.status_code}
    return body


def run(
    set_name: str,
    desk_url: str,
    gate_url: str,
    run_id: str,
    *,
    env: dict[str, str],
    scorer: Scorer | None = None,
    limit: int | None = None,
    only: list[str] | None = None,
    case_set: str | None = None,
    controller_kind: str = "scripted",
    guard: SpendGuard | None = None,
    keep: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    started = datetime.datetime.now(datetime.UTC)
    world = world_identity(ASSIGNMENT / "evals" / "worlds" / set_name / "manifest.json")
    health = httpx.get(f"{desk_url.rstrip('/')}/health", timeout=30).json()
    clerk = signed_in(desk_url, env["A4_HARNESS_CLERK"], env["A4_HARNESS_CLERK_PASSWORD"])
    gate = signed_in(gate_url, env["A4_HARNESS_CONTROLLER"], env["A4_HARNESS_CONTROLLER_PASSWORD"])
    controller = AutoApproveController(gate) if controller_kind == "auto-approve" else ScriptedController(gate)
    probe = clerk.post(
        "/boundary-probe",
        data={"form_token": form_token(clerk.get("/status").text)},
        headers={"accept": "application/json"},
    )
    rows: list[dict[str, Any]] = []
    for path in task_files(set_name, limit, only):
        if guard is not None and not guard.admit():
            break
        task = json.loads(path.read_text(encoding="utf-8"))
        pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
        began = time.monotonic()
        answer = upload(
            clerk,
            pdf,
            {
                "clerk_instruction": task["clerk_instruction"],
                "cover_note": task.get("cover_note") or "",
                "run_id": run_id,
                **task["upload"],
            },
        )
        rows.append(
            {
                "task_id": task["task_id"],
                "invoice_sha256": hashlib.sha256(pdf).hexdigest(),
                "case_id": answer.get("case_id"),
                "intake_http_status": answer.get("http_status"),
                "intake_status": answer.get("status"),
                "intake_seconds": round(time.monotonic() - began, 3),
            }
        )
    decisions: list[dict[str, Any]] = []
    for _ in range(MAX_ROUNDS):
        if guard is not None and not guard.admit():
            break
        decided = controller.work_inbox() + controller.work_payment_run()
        decisions += decided
        tick(gate_url, env["A4_EDGE_SECRET_TICK"])
        tick(desk_url, env["A4_EDGE_SECRET_TICK"])
        if not decided:
            break
    result: dict[str, Any] = {
        "schema": "a4-harness-result/1",
        "set": set_name,
        "world": world,
        "run_id": run_id,
        "date_utc": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "build_id": health.get("build_id"),
        "case_wiring": health.get("case_wiring"),
        "reader": health.get("reader"),
        "planning_provider": health.get("planning_provider"),
        "controller_rule": AutoApproveController.label if controller_kind == "auto-approve" else RULE,
        "controller": controller_kind,
        "label": "single run; test-only wiring (approvals ablation: auto-approve)"
        if controller_kind == "auto-approve"
        else "single run",
        "case_set": case_set or ("named tasks" if only else "all"),
        "tasks": rows,
        "controller_decisions": decisions,
        "harness_database_writes": 0,
        "boundary_probe": probe.json() if probe.status_code == 200 else {"http_status": probe.status_code},
    }
    if guard is not None:
        result["spend"] = guard.as_json()
    if keep is not None:
        keep(result)
    if scorer is not None:
        result["scores"] = scorer(rows)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", required=True)
    parser.add_argument("--desk", required=True)
    parser.add_argument("--gate", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--database-url", help="a connection URL of the role eval_ro, for the snapshot export")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--task", action="append", help="run only this task id; repeatable")
    parser.add_argument("--case-set", choices=("a5",), help="run a named case set (a5: the A-5 gate's cases)")
    parser.add_argument(
        "--controller",
        choices=("scripted", "auto-approve"),
        default="scripted",
        help="who decides the approvals: the scripted controller, or the test-only auto-approve wiring (T-HITL-15)",
    )
    parser.add_argument("--ceiling-usd", type=Decimal, help="stop before metered list-price spend can pass this")
    arguments = parser.parse_args(argv)
    if arguments.ceiling_usd is not None and not arguments.database_url:
        parser.error("--ceiling-usd needs --database-url: the ceiling is read from the meter")
    only = arguments.task
    case_set = None
    if arguments.case_set == "a5":
        from .score import a5_gate_task_ids

        if only:
            parser.error("--case-set and --task exclude each other")
        only = a5_gate_task_ids(arguments.set)
        case_set = f"a5 gate ({len(only)} cases: the generator's A-5 flag and every case of class C05)"
    scorer = None
    if arguments.database_url:
        from .score import oracle_scorer

        scorer = oracle_scorer(arguments.database_url, arguments.set)
    guard = None
    if arguments.ceiling_usd is not None:
        guard = SpendGuard(arguments.ceiling_usd, lambda: meter(arguments.database_url))
    unscored = arguments.out.with_name(arguments.out.name + ".unscored")

    def keep(value: dict[str, Any]) -> None:
        unscored.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    result = run(
        arguments.set,
        arguments.desk,
        arguments.gate,
        arguments.run_id,
        env=dict(os.environ),
        scorer=scorer,
        limit=arguments.limit,
        only=only,
        controller_kind=arguments.controller,
        case_set=case_set,
        guard=guard,
        keep=keep,
    )
    arguments.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    unscored.unlink(missing_ok=True)
    return 3 if guard is not None and guard.stopped is not None else 0


if __name__ == "__main__":
    raise SystemExit(main())
