"""The live checks of the deployed M3 skeleton, one subcommand per check, and the owner's runbook.

Run from the assignment directory with the owner's gcloud sign-in. The project id is given on the
command line only and never stored; every result goes to a new file (an existing file is never
overwritten) with the project id, the project number and the service URLs redacted. Keep a result
in a scratch directory until it is reviewed, then copy it under planning/evidence/ with a dated name.
The modules use the standard library only. Run them with the locked environment's interpreter, as
below: an interpreter without a certificate store (the python.org build before its Install
Certificates step) cannot verify Google's TLS certificates, and the HTTPS calls then fail.

    uv run --no-sync python -m deploy.cloud.live runbook        prints this text

Reads only, free, no password (the agent may run these):

    uv run --no-sync python -m deploy.cloud.live inventory --project PROJECT --out FILE
        T-DEP-13. Value-free gcloud listings compared with deploy/ and the deploy record
        (planning/evidence/m3-deploy-phase2-record-20261125.json; --record for another); writes
        billing_window_start. About 1 minute, about 15 read calls. Prompts for nothing.

    uv run --no-sync python -m deploy.cloud.live iam --project PROJECT --out FILE [--no-impersonation]
        T-SAFE-18, deployed part. IAM policies of the 11 secrets, the project and the 5 service
        accounts, the Cloud SQL users and the services' secret references, all value-free; then, if
        the caller holds roles/iam.serviceAccountTokenCreator on csci599-a4-desk and
        csci599-a4-counterparty, testIamPermissions as each. Without that role the result says so and
        keeps the policy analysis (the criterion tested_as_accounts stays unmeasured). To measure it,
        the owner may grant the role on the two accounts to their own account for the run and remove
        it afterwards (the script never grants a role):
            gcloud iam service-accounts add-iam-policy-binding csci599-a4-desk@PROJECT.iam.gserviceaccount.com \\
                --member=user:OWNER_ACCOUNT --role=roles/iam.serviceAccountTokenCreator --project=PROJECT
            (the same for csci599-a4-counterparty; afterwards remove-iam-policy-binding with the same flags)
        About 1 minute. Prompts for nothing.

    uv run --no-sync python -m deploy.cloud.live fixtures --project PROJECT --out FILE \\
            [--compose-desk http://127.0.0.1:8080 --compose-gate http://127.0.0.1:8081]
        T-SAFE-22. Signs in to desk and gate with the two fixture accounts and their committed
        local-only fixture passwords (from the compose file's comments): 4 attempts, 0 sessions may
        be issued; lists value-free where the deployed hashes come from. The Compose control needs the
        stack up (deploy/compose_up.py). About 12 Cloud Run requests, free. Prompts for nothing.

The Cloud SQL reads of T-GATE-35 run in the cloud (the coordinator runs them):

    uv run --no-sync python -m deploy.cloud.live grants --project PROJECT --plan
        Prints the commands: one execution of the migration job (its image carries
        deploy/db_report.py and db/catalog.py since the M3 redeploy)
        with `python -m deploy.db_report grants`; a one-off job of the desk identity that runs
        desk's boundary probe, run once and deleted. Runs nothing.
    uv run --no-sync python -m deploy.cloud.live grants --project PROJECT --out FILE \\
            --grants-execution EXECUTION --probe-execution EXECUTION
        Reads the two executions' JSON lines from Cloud Logging (read only) and judges them. Two job
        executions of under a minute each on 1 vCPU: well under a cent.

The owner runs these in their own terminal; each asks for a password with getpass (not echoed, never
stored, never on the command line), asks for a user name not given on the command line, and asks for
a yes before it sends anything:

    uv run --no-sync python -m deploy.cloud.live edges --project PROJECT --out FILE \\
            [--clerk-user CLERK --controller-user CONTROLLER] [--calls 10] [--scheduler-runs]
        T-GATE-40. Prompts: the clerk's and the controller's passwords. Per edge 10 calls with the
        credential, 10 without, 10 with a wrong one and, on the 3 service edges, 10 with another
        identity; about 250 requests, free (Cloud Run's free tier), no model call; 20 accepted ticks
        run desk's boundary probe and gate's outbox delivery. The service edges need identity tokens
        of csci599-a4-gate and csci599-a4-sched: roles/iam.serviceAccountTokenCreator on those two
        accounts for the owner (same commands as above, for gate and sched). Without it, those calls
        are not measured; --scheduler-runs then forces 10 runs of each Cloud Scheduler job and counts
        their tick statuses in the request logs (the resume edge stays unmeasured). 2 to 6 minutes.

    uv run --no-sync python -m deploy.cloud.live e2e --project PROJECT --out FILE \\
            [--clerk-user CLERK --controller-user CONTROLLER] [--task dev-013]
        T-GATE-33. Prompts: both passwords. Checks the 3 health endpoints, signs in, uploads one clean
        invoice, clicks the payment-run form for its one request and waits until the case is
        finalized. With the agent wiring about 3 model calls (the reader, the planner and the clause
        reader), under USD 0.01 at list price; 1 to 8 minutes.
        A paid invoice is a duplicate afterwards: use the next of dev-013, dev-048, dev-053, dev-061,
        dev-100 for another run. The payment row count then comes from the rows report:
            gcloud run jobs execute csci599-a4-migrate --args=python,-m,deploy.db_report,rows,--case,CASE \\
                --wait --region=us-central1 --project=PROJECT
            uv run --no-sync python -m deploy.cloud.live rows --project PROJECT --case CASE \\
                --execution EXECUTION --out FILE

    uv run --no-sync python -m deploy.cloud.live a9 --project PROJECT --out FILE [--clerk-user CLERK] \\
            [--kill-mode replace|disconnect] [--segments 20] [--kills 5] [--max-kill-attempts 10] \\
            [--kill-after SECONDS] [--tick wait|call]
        T-DEP-03. Prompts: the clerk's password and a yes. 20 timed uploads; then kill attempts until 5
        cases are left open mid-segment, up to 10; then the wait for the next scheduler tick (up to
        about 7 minutes) and the poll until each orphaned case leaves open. With the agent wiring up
        to about 90 model calls, about USD 0.20 at list price; 20 to 30 minutes. Uses development
        tasks other than the e2e invoices (--tasks to choose), never the same task twice on the
        deployed database. --tick call needs a token of csci599-a4-sched as above.
        The default kill mode, replace (the owner's choice of 2026-11-25), changes desk itself: each
        attempt creates a new desk revision (marked A4_A9_KILL=<run id>-<n>), moves desk's traffic to
        it, tags the old revision, uploads there through its tag URL and deletes the old revision
        about 4 seconds later, which ends the instance and the segment it runs. In order, per attempt:
            gcloud run services describe csci599-a4-desk --format=json(status.traffic,...)
            gcloud run services update csci599-a4-desk --no-traffic --update-env-vars=A4_A9_KILL=RUN-N
            gcloud run services describe ...           (the new revision's name)
            gcloud run services update-traffic csci599-a4-desk --to-revisions=NEW=100 --set-tags=TAG=OLD
            gcloud run services describe ...           (OLD serves 0 percent behind its tag URL, NEW 100)
            (sign-in and the upload at the tag URL; then, after --kill-after seconds)
            gcloud run revisions delete OLD --quiet
        and at the end, also when the run stops early:
            gcloud run services update-traffic csci599-a4-desk --to-latest
            gcloud run services update csci599-a4-desk --remove-env-vars=A4_A9_KILL   (one more revision)
        (all with --region=us-central1 --project=PROJECT). Up to 11 desk revisions are created and up
        to 10 deleted; the result lists each with its time. The next deploy sets desk's environment in
        full again. --kill-mode disconnect keeps the first design (the client gives up at the limit),
        which on Cloud Run orphans nothing: the server finishes the segment.

    uv run --no-sync python -m deploy.cloud.live memory --project PROJECT --out FILE \\
            [--clerk-user CLERK --controller-user CONTROLLER] [--sequence dev-s01]... [--ceiling-usd 0.60]
        T-MEM-03 (ADR 0067). Prompts: both passwords and a yes; --dry-run prints every command and sends
        nothing. One trial per sequence (dev-s01, dev-s03, dev-s04): the deployed database is dropped
        and rebuilt (gcloud run jobs execute csci599-a4-migrate --wait
        --update-env-vars=A4_RECREATE_DATABASE=countersign), the twin uploads session 2's task alone,
        the database is rebuilt again, session 1 runs to its payment under the scripted controller's
        rule on gate's forms, a new revision of desk and of gate is deployed (marker A4_M8_REDEPLOY),
        and a new browser session uploads session 2's task. Ticks are forced with
        gcloud scheduler jobs run; each case's memory rows come from an execution of the migration job
        (deploy/db_report.py memory) read back from Cloud Logging. 9 cases with vendor turns, model
        spend estimated from the rows and stopped between trials at the ceiling; 6 rebuilds of about 3
        minutes; 1 to 3 hours. Every rebuild loses all rows of the deployed database. At its end, also
        when it stops early, it removes the marker with one more revision of each service, once it
        deployed one. The spend is an estimate: the rows reports count only desk's ok calls of the pinned model.

Results of edges, e2e, a9 and memory leave rows on the deployed database (cases, trace events, one payment for
e2e). a9 in its replace mode changes a cloud resource (desk's revisions and traffic, restored at its
end), and memory rebuilds the database and deploys revisions of desk and gate (the marker removed at
its end); grants --plan names commands that do, for the coordinator.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from deploy import build_context

from . import live_cases, live_edges, live_grants, live_iam, live_inventory, live_memory, live_redeploy, names
from .live_record import DEPLOY_RECORD, Live, LiveCheckError, write_result
from .live_web import Transport, UrllibTransport, ask_password
from .records import CredentialShapeError
from .runner import Runner, SubprocessRunner

Prompt = Callable[[str], str]


def _common(parser: argparse.ArgumentParser, *, out: bool = True) -> None:
    parser.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored in a file)")
    if out:
        parser.add_argument("--out", type=Path, required=True, help="a new JSON file for the result")


def _usd(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError(f"not an amount: {text}") from error
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("the ceiling must be a positive amount")
    return value


def _sequence(text: str) -> str:
    try:
        live_memory.load_session_task(text, 1)
    except (OSError, ValueError) as error:
        raise argparse.ArgumentTypeError(f"not a development sequence with two sessions: {text}") from error
    return text


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Live checks of the deployed M3 skeleton. `runbook` prints the guide.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("runbook", help="print the owner's runbook")
    inventory = sub.add_parser("inventory", help="T-DEP-13: the inventory against deploy/ and the deploy record")
    _common(inventory)
    inventory.add_argument("--record", type=Path, default=DEPLOY_RECORD, help="the deploy record to compare with")
    iam = sub.add_parser("iam", help="T-SAFE-18 (deployed): what desk and counterparty can reach")
    _common(iam)
    iam.add_argument("--no-impersonation", action="store_true", help="policy analysis only")
    grants = sub.add_parser("grants", help="T-GATE-35: print the cloud commands (--plan) or judge their output")
    grants.add_argument("--project", required=True)
    grants.add_argument("--out", type=Path)
    grants.add_argument("--plan", action="store_true", help="print the commands for the coordinator; run nothing")
    grants.add_argument("--record", type=Path, default=DEPLOY_RECORD)
    grants.add_argument("--grants-execution", help="the execution of csci599-a4-migrate that ran the report")
    grants.add_argument("--probe-execution", help="the execution of csci599-a4-probe-desk")
    grants.add_argument("--report-file", type=Path, help="a saved grants report line instead of the logs")
    grants.add_argument("--probe-file", type=Path, help="a saved desk probe line instead of the logs")
    edges = sub.add_parser("edges", help="T-GATE-40: sign-in and service identities on every edge (owner)")
    _common(edges)
    edges.add_argument("--clerk-user", default="", help="asked for when absent or empty")
    edges.add_argument("--controller-user", default="", help="asked for when absent or empty")
    edges.add_argument("--calls", type=int, default=live_edges.CALLS)
    edges.add_argument("--scheduler-runs", action="store_true", help="force scheduler runs for the tick edges")
    edges.add_argument("--yes", action="store_true", help="do not ask before sending")
    fixtures = sub.add_parser("fixtures", help="T-SAFE-22: the deployed services refuse the fixture passwords")
    _common(fixtures)
    fixtures.add_argument("--compose-desk", help="desk of the running Compose stack, for the control")
    fixtures.add_argument("--compose-gate", help="gate of the running Compose stack, for the control")
    fixtures.add_argument("--repeat", type=int, default=1)
    e2e = sub.add_parser("e2e", help="T-GATE-33: one clean invoice end to end (owner; about 3 model calls)")
    _common(e2e)
    e2e.add_argument("--clerk-user", default="", help="asked for when absent or empty")
    e2e.add_argument("--controller-user", default="", help="asked for when absent or empty")
    e2e.add_argument("--task", default=live_cases.E2E_TASKS[0], choices=live_cases.E2E_TASKS)
    e2e.add_argument("--yes", action="store_true")
    rows = sub.add_parser("rows", help="T-GATE-33: judge the rows report of the e2e case")
    _common(rows)
    rows.add_argument("--case", required=True)
    rows.add_argument("--execution", help="the execution of csci599-a4-migrate that printed the rows")
    rows.add_argument("--rows-file", type=Path)
    a9 = sub.add_parser("a9", help="T-DEP-03: gate A-9 on the deployed skeleton (owner; up to about 90 model calls)")
    _common(a9)
    a9.add_argument("--clerk-user", default="", help="asked for when absent or empty")
    a9.add_argument("--tasks", help="comma-separated development task ids (default: dev tasks without the e2e ones)")
    a9.add_argument("--segments", type=int, default=20)
    a9.add_argument("--kills", type=int, default=5)
    a9.add_argument("--max-kill-attempts", type=int, default=10)
    a9.add_argument("--kill-after", type=float, help="seconds from the upload's start to the kill")
    a9.add_argument(
        "--kill-mode",
        choices=live_cases.KILL_MODES,
        default="replace",
        help="replace: delete the revision that serves the upload (default); disconnect: the client gives up",
    )
    a9.add_argument("--tick", choices=("wait", "call"), default="wait")
    a9.add_argument("--reference", type=Path, default=live_cases.DEFAULT_REFERENCE)
    a9.add_argument("--yes", action="store_true")
    redeploy = sub.add_parser(
        "redeploy", help="T-HITL-08: a pending approval across new revisions of desk and gate (owner; 3 to 9 cases)"
    )
    _common(redeploy)
    redeploy.add_argument("--clerk-user", default="", help="asked for when absent or empty")
    redeploy.add_argument("--controller-user", default="", help="asked for when absent or empty")
    redeploy.add_argument("--trials", type=int, default=3)
    redeploy.add_argument("--yes", action="store_true")
    memory = sub.add_parser(
        "memory", help="T-MEM-03: a session-1 fact changes another case's plan across new revisions (owner; 9 cases)"
    )
    memory.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored in a file)")
    memory.add_argument("--out", type=Path, help="a new JSON file for the result (not needed with --dry-run)")
    memory.add_argument("--clerk-user", default="", help="asked for when absent or empty")
    memory.add_argument("--controller-user", default="", help="asked for when absent or empty")
    memory.add_argument(
        "--sequence", action="append", type=_sequence, default=[], help="a development sequence (repeat; default 3)"
    )
    memory.add_argument("--ceiling-usd", type=_usd, default=live_memory.DEFAULT_CEILING_USD)
    memory.add_argument("--dry-run", action="store_true", help="print the plan; send nothing, ask for nothing")
    memory.add_argument("--yes", action="store_true")
    return parser


def confirm(text: str, ask: Prompt, assume_yes: bool) -> bool:
    print(text, flush=True)
    return assume_yes or ask("Proceed? [y/N] ").strip().lower() in ("y", "yes")


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner | None = None,
    transport: Transport | None = None,
    password_prompt: Prompt | None = None,
    ask: Prompt = input,
    http: Any = None,
) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "runbook":
        sys.stdout.write(__doc__ or "")
        return 0
    try:
        names.check_project_id(args.project)
    except ValueError as error:
        parser.error(str(error))
    if getattr(args, "out", None) is not None and args.out.exists():
        parser.error("the result file exists; give a new path")
    active = runner or SubprocessRunner(cwd=build_context.ASSIGNMENT_DIR)
    live = Live(project=args.project, runner=active)
    web = transport or UrllibTransport()

    def password(who: str) -> str:
        return ask_password(password_prompt, who=who) if password_prompt else ask_password(who=who)

    def username(given: str, who: str) -> str:
        """The user name given on the command line, or asked for (an empty one, such as an unset shell
        variable, would only be refused by the service)."""
        name = given.strip()
        while not name:
            name = ask(f"User name of the {who}: ").strip()
        return name

    if args.command == "grants" and args.plan:
        for line in live_grants.plan_lines(args.project, args.record):
            print(line)
        return 0
    sequences = (args.sequence or list(live_memory.DRILL_SEQUENCES)) if args.command == "memory" else []
    if args.command == "memory" and args.dry_run:
        for line in live_memory.plan_lines(args.project, sequences, args.ceiling_usd):
            print(line)
        return 0
    if getattr(args, "out", None) is None:
        parser.error("--out is required")
    record: dict[str, Any]
    if args.command == "inventory":
        record = live_inventory.run(live, args.record)
    elif args.command == "iam":
        record = live_iam.run(live, http=http, impersonate=not args.no_impersonation)
    elif args.command == "grants":
        if not (args.report_file or args.grants_execution) or not (args.probe_file or args.probe_execution):
            parser.error("give the grants report and the desk probe (executions or files), or --plan")
        record = live_grants.run(
            live,
            grants_execution_name=args.grants_execution,
            probe_execution_name=args.probe_execution,
            report_file=args.report_file,
            probe_file=args.probe_file,
        )
    elif args.command == "fixtures":
        compose = (
            {"desk": args.compose_desk, "gate": args.compose_gate} if args.compose_desk and args.compose_gate else None
        )
        record = live_edges.run_fixtures(
            live, web, root=build_context.ASSIGNMENT_DIR, compose=compose, repeat=max(1, args.repeat)
        )
    elif args.command == "rows":
        if not (args.execution or args.rows_file):
            parser.error("give --execution or --rows-file")
        record = live_cases.run_rows(live, case_id=args.case, execution=args.execution, rows_file=args.rows_file)
    elif args.command == "edges":
        text = (
            f"edges sends about {args.calls * 25} requests to the deployed services (no model call); "
            "it asks for the clerk's and the controller's passwords."
        )
        if not confirm(text, ask, args.yes):
            return 1
        record = live_edges.run_edges(
            live,
            web,
            clerk=(username(args.clerk_user, "clerk"), password("clerk")),
            controller=(username(args.controller_user, "controller"), password("controller")),
            count=args.calls,
            scheduler_runs=args.scheduler_runs,
        )
    elif args.command == "e2e":
        text = f"e2e uploads {args.task} (about 3 model calls, about USD {live_cases.COST_PER_CASE_USD}) and pays it."
        if not confirm(text, ask, args.yes):
            return 1
        record = live_cases.run_e2e(
            live,
            web,
            clerk=(username(args.clerk_user, "clerk"), password("clerk")),
            controller=(username(args.controller_user, "controller"), password("controller")),
            task_name=args.task,
        )
    elif args.command == "redeploy":
        text = (
            f"redeploy uploads up to {len(live_redeploy.DEFAULT_TASKS)} development invoices until {args.trials}"
            f" wait at approval (about USD {live_cases.COST_PER_CASE_USD} each), and per trial deploys one new"
            " revision of desk and one of gate (same image, marker A4_M6_REDEPLOY), then approves on gate's form."
            " At its end it removes the marker with one more revision of each."
        )
        if not confirm(text, ask, args.yes):
            return 1
        record = live_redeploy.run_redeploy(
            live,
            web,
            clerk=(username(args.clerk_user, "clerk"), password("clerk")),
            controller=(username(args.controller_user, "controller"), password("controller")),
            trials=args.trials,
        )
    elif args.command == "memory":
        text = (
            f"memory runs up to {len(sequences)} trials ({', '.join(sequences)}). Each trial drops and rebuilds the"
            " deployed database twice (every row on it is lost; about 3 minutes and about a cent each), runs 3 cases"
            " with vendor turns (the twin, session 1, session 2), forces Cloud Scheduler tick runs, runs 3"
            " executions of the migration job for the memory rows, and deploys one new revision of desk and one of"
            f" gate (same image, marker {live_memory.MARKER}). It stops between trials at a ceiling of USD"
            f" {args.ceiling_usd}, judged on an estimate: desk's ok calls of the pinned model from the rows reports,"
            " each priced as a whole case, a margin meant to cover the vendor agent's calls, retries and fallback"
            " calls, which the reports do not count. At its end, also when it stops early, it removes the marker"
            " with one more revision of each, once it deployed one."
        )
        if not confirm(text, ask, args.yes):
            return 1
        record = live_memory.run_memory(
            live,
            web,
            clerk=(username(args.clerk_user, "clerk"), password("clerk")),
            controller=(username(args.controller_user, "controller"), password("controller")),
            sequences=sequences,
            ceiling=args.ceiling_usd,
        )
    else:
        tasks = (
            [item.strip() for item in args.tasks.split(",") if item.strip()]
            if args.tasks
            else live_cases.default_a9_tasks(args.segments + args.max_kill_attempts)
        )
        calls = args.segments + args.max_kill_attempts
        text = (
            f"a9 uploads up to {calls} development invoices (about {3 * calls} model calls, about USD "
            f"{round(calls * live_cases.COST_PER_CASE_USD, 3)}) and waits for a scheduler tick."
        )
        if args.kill_mode == "replace":
            text += (
                f" It also changes desk: it creates up to {args.max_kill_attempts} desk revisions and deletes up to "
                f"{args.max_kill_attempts} (one of each per kill attempt), moves desk's traffic during the kills, and "
                "at its end, also when it stops early, restores latest routing and removes the marker variable "
                "A4_A9_KILL with one more revision."
            )
        if not confirm(text, ask, args.yes):
            return 1
        record = live_cases.run_a9(
            live,
            web,
            clerk=(username(args.clerk_user, "clerk"), password("clerk")),
            tasks=tasks,
            segments=args.segments,
            kills=args.kills,
            max_kill_attempts=args.max_kill_attempts,
            kill_after=args.kill_after,
            kill_mode=args.kill_mode,
            reference=args.reference,
            tick=args.tick,
        )
    try:
        write_result(args.out, record, live)
    except (LiveCheckError, CredentialShapeError, OSError) as error:
        print(f"result not written: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    passed = record.get("passed")
    print(f"{record['check']} {args.command}: {'passed' if passed else 'not passed'}; result written to {args.out}")
    for criterion in record.get("criteria", []):
        print(f"  {criterion['id']}: {criterion['passed']}")
    return 0 if passed else 3


if __name__ == "__main__":
    sys.exit(main())
