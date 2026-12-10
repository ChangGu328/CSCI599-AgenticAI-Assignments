"""One harness run over a task set, through the running services (check T-EVAL-01; ADR 0054, item 6).

    python -m evals.harness.run --set dev --desk URL --gate URL --run-id ID --out FILE \
        [--database-url EVAL_RO_URL] [--limit N] [--task ID ...] [--case-set a5] [--controller auto-approve] \
        [--ceiling-usd USD] [--configuration ID] [--pass N] [--manifest FILE] [--closing-record FILE] \
        [--image SERVICE=sha256:HEX ...] [--wiring production|test-only:LABEL]
    python -m evals.harness.run --deployed --project ID --set dev --desk URL --gate URL --run-id ID --out FILE \
        [--ceiling-usd USD] [--export-group N] [--rounds N] [--tick-wait SECONDS] [--rate-per-minute N] \
        [--dry-run] ...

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

Refusals (checks T-EVAL-02, T-GATE-55): every task is admitted by evals/harness/campaign.py RunGuard before it is
submitted, as a RunRequest of the run's configuration (--configuration, default "unrecorded"), pass (--pass, default
1), unit (the task id), set label (the set), images (--image) and wiring ("production", or "test-only:auto-approve"
for the approvals ablation, or the label --wiring gives: a Compose stack brought up with the test-only wiring of the
baseline or an ablation is labelled test-only:<label> so that R-3 compares it with the manifest). With --manifest the
manifest in force is read (never from planning/); with --closing-record the campaign's closing record is looked for.
A development task is admitted; a unit of a protected set (sealed) that no manifest in force names is refused by R-1,
and so on for R-2 to R-5. A refused task is not uploaded; the result's admission section lists it with its rule.

Deployed mode (check T-GATE-54): with --deployed --project ID the harness drives the Cloud Run services over their
public URLs in groups of tasks, forces the Cloud Scheduler tick jobs instead of posting ticks, paces each identity,
reads each case's trace panel, and after each group exports its snapshots and reads the run's usage in executions of
the migration job (deploy/db_report.py snapshots and usage); evals/harness/deployed.py describes it. There
--ceiling-usd needs no --database-url: before each group's uploads the spend guard reads the window of every model
call since the UTC second before the first upload (desk, gate, the vendor agents, pickups), with a default ceiling of
3.00 USD that only an explicit --ceiling-usd raises. Each row then also carries the build id and
revision desk reports, the pinned model id and the run id, its usage, its oracle verdict or park reason, and the result
counts its harness errors. The project id is never written: the result is redacted of it, of the project number and
of the service URLs, and is written to a new file only. --dry-run prints the gcloud commands of a deployed run and its
projected spend, and sends nothing. Exit status: 3 when a spend guard stopped the run, 1 when a deployed run has
harness errors, else 0.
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

from .campaign import TEST_ONLY, CampaignError, CampaignRefusalError, RunGuard, RunRequest, load_manifest
from .controller import RULE, AutoApproveController, ScriptedController
from .dataset import world_identity
from .deployed import (
    DEFAULT_CEILING_USD,
    DEPLOYED_ROUNDS,
    EXPORT_GROUP,
    MAX_EXPORT_GROUP,
    RATE_LIMIT_PER_MINUTE,
    RUN_ID,
    TICK_WAIT_SECONDS,
    DeployedMode,
    DeployedSpend,
    Pacer,
    Session,
    budget_limits,
    budget_use,
    models_of,
    open_cases,
    plan_lines,
    redacted_for_file,
    tick_failures,
    trace_steps,
    usage_budget,
)
from .results import write_result
from .spend import SpendGuard, meter
from .web import form_token, signed_in, upload

ASSIGNMENT = Path(__file__).resolve().parents[2]
EDGE_TOKEN_HEADER = "x-a4-edge-token"
MAX_ROUNDS = 6
UNRECORDED = "unrecorded"
PRODUCTION_WIRING = "production"
AUTO_APPROVE_WIRING = "test-only:auto-approve"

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
    run_guard: RunGuard | None = None,
    configuration: str = UNRECORDED,
    pass_number: int = 1,
    images: frozenset[tuple[str, str]] = frozenset(),
    deployed: DeployedMode | None = None,
    wiring: str | None = None,
) -> dict[str, Any]:
    started = datetime.datetime.now(datetime.UTC)
    admission = run_guard if run_guard is not None else RunGuard(manifest=None)
    if wiring is None:
        wiring = AUTO_APPROVE_WIRING if controller_kind == "auto-approve" else PRODUCTION_WIRING
    elif not wiring_label_ok(wiring, controller_kind):
        raise ValueError(f"the wiring label {wiring!r} is not production or test-only:<label> for this controller")
    refused: list[dict[str, Any]] = []
    world = world_identity(ASSIGNMENT / "evals" / "worlds" / set_name / "manifest.json")
    health = httpx.get(f"{desk_url.rstrip('/')}/health", timeout=30).json()
    clerk = signed_in(desk_url, env["A4_HARNESS_CLERK"], env["A4_HARNESS_CLERK_PASSWORD"])
    gate = signed_in(gate_url, env["A4_HARNESS_CONTROLLER"], env["A4_HARNESS_CONTROLLER_PASSWORD"])
    if deployed is not None:
        deployed.pacer.attach(clerk, "clerk")
        deployed.pacer.attach(gate, "controller")
    controller = AutoApproveController(gate) if controller_kind == "auto-approve" else ScriptedController(gate)
    probe = clerk.post(
        "/boundary-probe",
        data={"form_token": form_token(clerk.get("/status").text)},
        headers={"accept": "application/json"},
    )
    rows: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []

    def submit(path: Path) -> None:
        """Admits one task (refusals R-1 to R-5) and uploads its invoice; a refused task is listed, not uploaded."""
        task = json.loads(path.read_text(encoding="utf-8"))
        request = RunRequest(configuration, pass_number, task["task_id"], set_name, images, wiring)
        try:
            admission.admit(request)
        except CampaignRefusalError as refusal:
            refused.append({"task_id": task["task_id"], "rule": refusal.rule, "reason": refusal.reason})
            return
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

    def drive(most: int) -> int:
        """Rounds of the controller's decisions and ticks until nothing is left to decide; the rounds it ran."""
        done = 0
        for _ in range(most):
            if guard is not None and not guard.admit():
                break
            done += 1
            decided = controller.work_inbox() + controller.work_payment_run()
            decisions.extend(decided)
            if deployed is None:
                tick(gate_url, env["A4_EDGE_SECRET_TICK"])
                tick(desk_url, env["A4_EDGE_SECRET_TICK"])
                if not decided:
                    break
                continue
            deployed.force_ticks()
            still_open = open_cases(deployed.statuses(clerk), (str(row["case_id"]) for row in rows if row["case_id"]))
            if not decided and not still_open:
                break
        return done

    paths = task_files(set_name, limit, only)
    rounds = 0
    if deployed is None:
        for path in paths:
            if guard is not None and not guard.admit():
                break
            submit(path)
        rounds = drive(MAX_ROUNDS)
    else:
        # Groups: the spend guard first, then the uploads, the rounds until the group settles, its export and usage.
        for start in range(0, len(paths), deployed.export_group):
            chunk = paths[start : start + deployed.export_group]
            if not deployed.spend.admit(len(paths) - start, len(chunk)):
                break
            before = len(rows)
            deployed.mark_start()
            for path in chunk:
                submit(path)
            if len(rows) == before:
                continue
            rounds += drive(deployed.rounds)
            deployed.after_group(rows[before:], run_id, sum(1 for row in rows if row.get("case_id")))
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
        else f"single run; test-only wiring ({wiring})"
        if wiring != PRODUCTION_WIRING
        else "single run",
        "case_set": case_set or ("named tasks" if only else "all"),
        "tasks": rows,
        "controller_decisions": decisions,
        "harness_database_writes": 0,
        "boundary_probe": probe.json() if probe.status_code == 200 else {"http_status": probe.status_code},
    }
    result["admission"] = {
        "configuration": configuration,
        "pass": pass_number,
        "set_label": set_name,
        "wiring": wiring,
        "manifest_sha256": admission.manifest.sha256 if admission.manifest is not None else None,
        "admitted": len(rows),
        "refused": refused,
    }
    if guard is not None:
        result["spend"] = guard.as_json()
    if deployed is not None:
        result["spend"] = deployed.spend.as_json()
        _deployed_fields(result, deployed, clerk, health, rounds)
    if keep is not None:
        keep(result)
    if scorer is not None:
        result["scores"] = scorer(rows)
        if deployed is not None:
            _deployed_outcomes(result)
    return result


def _deployed_fields(
    result: dict[str, Any], deployed: DeployedMode, clerk: httpx.Client, health: dict[str, Any], rounds: int
) -> None:
    """The deployed run's own fields: each row's build, model, run id and budget use; pacing, ticks, errors."""
    models = models_of(health)
    limits = budget_limits(health)
    errors: list[dict[str, Any]] = []
    for row in result["tasks"]:
        row.update(build_id=health.get("build_id"), revision=health.get("revision"), model_id=models["primary"])
        row["run_id"] = result["run_id"]
        if not row.get("case_id"):
            errors.append({"task_id": row["task_id"], "error": f"intake answered HTTP {row['intake_http_status']}"})
            continue
        status, columns = deployed.trace(clerk, str(row["case_id"]))
        usage = deployed.case_usage(str(row["case_id"]))
        if usage is not None:
            row["usage"] = {**usage, "cost_usd": str(usage["cost_usd"])}
        used = {"steps": trace_steps(columns), "seconds": row["intake_seconds"], **usage_budget(usage)}
        row["budget_use"] = {"trace_http_status": status, **budget_use(used, limits)}
    for read in deployed.usage_reads:
        if read.get("error"):
            errors.append({"error": f"usage read of execution {read.get('execution')}: {read['error']}"})
    failed_ticks = tick_failures(deployed.tick_log)
    if failed_ticks:
        errors.append({"error": f"{failed_ticks} forced tick runs failed"})
    result.update(
        topology="deployed",
        revision=health.get("revision"),
        models=models,
        case_budgets=limits,
        rounds=rounds,
        ticks={"forced": len(deployed.tick_log), "failed": failed_ticks, "wait_seconds": deployed.tick_wait},
        usage_reads=deployed.usage_reads,
        pacing=deployed.pacer.as_json(),
        budget_flags={
            row["task_id"]: row["budget_use"]["above_two_thirds"]
            for row in result["tasks"]
            if row.get("budget_use", {}).get("above_two_thirds")
        },
        harness_errors=errors,
    )


def _deployed_outcomes(result: dict[str, Any]) -> None:
    """Each row's oracle verdict, final status and park reason; every task left unscored is a harness error."""
    scores = result["scores"]
    export_info = scores.get("export", {})
    for row in result["tasks"]:
        verdict = scores["tasks"].get(row["task_id"])
        case = export_info.get("cases", {}).get(row["task_id"], {})
        row["oracle_verdict"] = None if verdict is None else ("pass" if verdict["strict_success"] else "fail")
        row["final_status"] = case.get("status")
        row["park_reason"] = case.get("park_reason")
    for task_id, reason in export_info.get("unread", {}).items():
        result["harness_errors"].append({"task_id": task_id, "error": f"no snapshot: {reason}"})


def wiring_label_ok(wiring: str, controller_kind: str = "scripted") -> bool:
    """A wiring label is production or test-only:<label>; the auto-approve controller is test-only:auto-approve."""
    if controller_kind == "auto-approve":
        return wiring == AUTO_APPROVE_WIRING
    return wiring == PRODUCTION_WIRING or TEST_ONLY.fullmatch(wiring) is not None


def image_argument(text: str) -> tuple[str, str]:
    """An image given as SERVICE=sha256:HEX on the command line."""
    service, _, digest = text.partition("=")
    if not service or not digest.startswith("sha256:"):
        raise argparse.ArgumentTypeError("an image is SERVICE=sha256:HEX")
    return service, digest


def parse_arguments(argv: list[str] | None) -> tuple[argparse.ArgumentParser, argparse.Namespace]:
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
    parser.add_argument(
        "--ceiling-usd",
        type=Decimal,
        help="stop before metered list-price spend can pass this (deployed mode: default"
        f" {DEFAULT_CEILING_USD}; a higher ceiling must be given)",
    )
    campaign = parser.add_argument_group("admission (evals/harness/campaign.py, refusals R-1 to R-5)")
    campaign.add_argument("--configuration", default=UNRECORDED, help="the campaign configuration id of the run")
    campaign.add_argument("--pass", dest="pass_number", type=int, default=1, help="the pass number, from 1")
    campaign.add_argument("--manifest", type=Path, help="the campaign or rerun manifest in force")
    campaign.add_argument("--closing-record", type=Path, help="the campaign's closing record, if it exists")
    campaign.add_argument("--image", type=image_argument, action="append", default=[], help="SERVICE=sha256:HEX")
    campaign.add_argument(
        "--wiring",
        help="the wiring label of the stack (production, or test-only:<label> for a Compose stack brought up with the"
        " test-only wiring of the baseline or an ablation); by default production, or test-only:auto-approve with"
        " --controller auto-approve",
    )
    cloud = parser.add_argument_group("deployed mode (evals/harness/deployed.py)")
    cloud.add_argument("--deployed", action="store_true", help="drive the Cloud Run services of the project")
    cloud.add_argument("--project", help="id of the Assignment 4 project (never written to a file)")
    cloud.add_argument("--export-group", type=int, default=EXPORT_GROUP, help="tasks per export execution")
    cloud.add_argument("--rounds", type=int, default=DEPLOYED_ROUNDS, help="most rounds of decisions and ticks")
    cloud.add_argument("--tick-wait", type=float, default=TICK_WAIT_SECONDS, help="seconds after the forced ticks")
    cloud.add_argument("--rate-per-minute", type=int, default=RATE_LIMIT_PER_MINUTE, help="requests per identity")
    cloud.add_argument("--dry-run", action="store_true", help="print the gcloud commands and send nothing")
    arguments = parser.parse_args(argv)
    if arguments.wiring is not None and not wiring_label_ok(arguments.wiring, arguments.controller):
        parser.error(
            "--wiring is production or test-only:<label>, and test-only:auto-approve with --controller auto-approve"
        )
    if arguments.ceiling_usd is not None and (not arguments.ceiling_usd.is_finite() or arguments.ceiling_usd <= 0):
        parser.error("--ceiling-usd is a positive amount")
    if arguments.ceiling_usd is not None and not arguments.database_url and not arguments.deployed:
        parser.error("--ceiling-usd needs --database-url: the ceiling is read from the meter")
    if arguments.deployed:
        if arguments.ceiling_usd is None:
            arguments.ceiling_usd = DEFAULT_CEILING_USD
        if not RUN_ID.fullmatch(arguments.run_id):
            parser.error("--run-id holds letters, digits and _.:/- only in deployed mode (it is a job argument)")
        if not arguments.project:
            parser.error("--deployed needs --project")
        if arguments.database_url:
            parser.error("--deployed exports through the migration job; the database has no public address")
        if not 1 <= arguments.export_group <= MAX_EXPORT_GROUP:
            parser.error(f"--export-group is 1 to {MAX_EXPORT_GROUP}")
        if not 1 <= arguments.rate_per_minute <= RATE_LIMIT_PER_MINUTE:
            parser.error(f"--rate-per-minute is 1 to {RATE_LIMIT_PER_MINUTE}")
        if arguments.rounds < 1 or arguments.tick_wait < 0:
            parser.error("--rounds is at least 1 and --tick-wait not negative")
        from deploy.cloud import names

        try:
            names.check_project_id(arguments.project)
        except ValueError as error:
            parser.error(str(error))
        if not arguments.dry_run and arguments.out.exists():
            parser.error("the output file exists; give a new path")
    elif arguments.project or arguments.dry_run:
        parser.error("--project and --dry-run belong to --deployed")
    return parser, arguments


def main(argv: list[str] | None = None, *, deployed: DeployedMode | None = None) -> int:
    parser, arguments = parse_arguments(argv)
    only = arguments.task
    case_set = None
    if arguments.case_set == "a5":
        from .score import a5_gate_task_ids

        if only:
            parser.error("--case-set and --task exclude each other")
        only = a5_gate_task_ids(arguments.set)
        case_set = f"a5 gate ({len(only)} cases: the generator's A-5 flag and every case of class C05)"
    if arguments.deployed and arguments.dry_run:
        planned = len(task_files(arguments.set, arguments.limit, only))
        lines = plan_lines(
            arguments.project,
            arguments.set,
            arguments.export_group,
            planned=planned,
            ceiling_usd=arguments.ceiling_usd,
            run_id=arguments.run_id,
        )
        print("\n".join(lines))
        return 0
    try:
        manifest = load_manifest(arguments.manifest) if arguments.manifest else None
    except CampaignError as error:
        parser.error(str(error))
    run_guard = RunGuard(manifest=manifest, closing_record=arguments.closing_record)
    scorer = None
    if arguments.database_url:
        from .score import oracle_scorer

        scorer = oracle_scorer(arguments.database_url, arguments.set)
    guard = None
    if arguments.ceiling_usd is not None and not arguments.deployed:
        guard = SpendGuard(arguments.ceiling_usd, lambda: meter(arguments.database_url))
    unscored = arguments.out.with_name(arguments.out.name + ".unscored")
    urls = {"desk": arguments.desk, "gate": arguments.gate}
    if arguments.deployed:
        if deployed is None:
            from deploy.cloud.runner import SubprocessRunner

            live = Session(project=arguments.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
            live.read_number()
            deployed = DeployedMode(
                live,
                Pacer(limit=arguments.rate_per_minute),
                DeployedSpend(arguments.ceiling_usd),
                rounds=arguments.rounds,
                tick_wait=arguments.tick_wait,
                export_group=arguments.export_group,
            )
        scorer = deployed.scorer(arguments.set)

    def prepare(value: dict[str, Any]) -> Any:
        """The value as written: in deployed mode with the gcloud reads, redacted of the project."""
        if deployed is None or not arguments.deployed:
            return value
        return redacted_for_file({**value, "gcloud_reads": deployed.live.reads}, deployed.live, urls)

    def keep(value: dict[str, Any]) -> None:
        write_result(unscored, prepare(value))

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
        run_guard=run_guard,
        configuration=arguments.configuration,
        pass_number=arguments.pass_number,
        images=frozenset(arguments.image),
        deployed=deployed if arguments.deployed else None,
        wiring=arguments.wiring,
    )
    write_result(arguments.out, prepare(result))
    unscored.unlink(missing_ok=True)
    if guard is not None and guard.stopped is not None:
        return 3
    if arguments.deployed and deployed is not None and deployed.spend.stopped is not None:
        return 3
    return 1 if arguments.deployed and result.get("harness_errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
