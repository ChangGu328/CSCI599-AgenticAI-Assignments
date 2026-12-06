"""The scale-in drill of T-DEP-05 on the deployed release candidate: probe records read before and after an idle
window in which Cloud Run scales every service to zero, with the request logs that show the new instances.

    python3 -m evals.release.scale_in_drill --project ID --probe KIND:UUID [--probe KIND:UUID]... [--idle-minutes N]
        [--hold-minutes N] [--channel ID] [--live --out FILE] [--read-back FILE] [--completion FILE]
    python3 -m evals.release.scale_in_drill judge --before FILE --after FILE --rows FILE --out FILE [--drill FILE]
        [--read-back FILE] [--completion FILE]

Pass condition of T-DEP-05: "For 3 of 3 services the request log shows a new instance id under the same revision
name; every probe record (paid case, pending approval, parked case, memory fact and, while A2A is claimed, a
vendor-task wait) reads back with an identical content hash, n of n; parked and waiting cases then complete, 0
resends."

The method is idle scale-in. The test plan asks to force a new instance of each service without a new revision; the
services run with zero minimum instances, so the drill removes what keeps them warm and waits until Cloud Run has
stopped every instance, and the next request starts a new instance of the same revision. A decision record explains
why this counts as forcing a new instance without a new revision.

A live run, in order: read the latest ready revision of each service (`gcloud run services describe
--format=value(status.latestReadyRevisionName)`) and the probe records (evals/release/db_reads.py probes: an execution
of the migration job as eval_ro, content hashes only); pause what keeps the services warm: delete the alert policy and
the uptime check (deploy/cloud/monitoring.py delete_all, which is how the check is paused) and pause the two Cloud
Scheduler jobs (`gcloud scheduler jobs pause`); wait idle for --idle-minutes (default 20, at least 15: Cloud Run may
keep an idle instance for up to 15 minutes); read the probe records again; hold up to --hold-minutes (default 10)
while the probe writer reads the probes back through the services' own pages, which sends the first requests after
the idle window (the hold ends early once the --read-back file exists, then waits a minute for the request log); read
the revisions again and the request logs (evals/release/instances.py) from 30 minutes before the start, so that the
instances serving before the idle window are seen. Then, in a `finally` on every path (error, timeout, interrupt),
restore: resume the scheduler jobs and recreate the uptime check and the alert policy from their files
(monitoring.create_all) with the notification channel of --channel. A live run needs --channel; the channel id is
never printed, recorded or written, and a result that would hold it is refused. Each pause and restore action has a
journal entry with its outcome. A failed first probe read stops the drill before anything is paused; a failed pause
action skips the wait.

The probe records are written beforehand by the probe writer, a separate package that reads them back through the
services' pages after the idle window (--read-back: its JSON lists each probe with the service, the time and whether
its page showed the record) and states whether the parked and waiting cases completed and how many messages were sent
again (--completion: cases with kind, probe and completed, and resends). Both are written during or after a live run,
so a live run takes new paths and reads whichever file exists at its end. Without them their criteria stay
unmeasured, so the result is incomplete, never passed; judge measures them later from saved files: --before and
--after (probes reads of db_reads, or the live run's result), --rows (rows of instances read, or the live run's
result) and --drill (the live run's result, for its idle window, revision reads and restore journal; without it those
clauses stay unmeasured).

Criteria: new_instances (for desk, gate and counterparty: a request after the idle window on an instance id that no
request before the window named, every request of the service on one revision, and that revision still the latest
ready one before and after; counterparty is private, so its requests after the window come from desk's calls during
the read-back; a service with no request after the window fails, one with no request before it is unmeasured),
probes_equal (n of n equal hashes, db_reads.compare_probes), read_back_on_new_instances (every probe read back through
its service after the idle window, its page showed the record, and the request rows of those reads name new
instances), complete_no_resends (evals/release/redeploy_drill.py completion_criterion: every parked case and
vendor-task wait completed, 0 resends) and restored (both scheduler jobs resumed, the monitoring resources recreated).
The result has the form of deploy/cloud/live_record.result and goes to a new file with the project id redacted.

Without --live the plan is printed with placeholders and nothing runs. A live run changes the shared deployment: it
pauses the scheduler jobs and deletes and recreates the monitoring resources; it is the owner's to start. This module
imports no src/ module. Exit status: 0 pass, 1 fail or incomplete, 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import db_report  # noqa: E402
from deploy.cloud import live_redeploy, monitoring, names  # noqa: E402
from deploy.cloud.commands import Argv  # noqa: E402
from deploy.cloud.live_record import (  # noqa: E402
    Criterion,
    Live,
    LiveCheckError,
    iso,
    parse_time,
    result,
    write_result,
)
from deploy.cloud.records import CredentialShapeError, project_redactor, write_record  # noqa: E402
from deploy.cloud.runner import SubprocessRunner, shown  # noqa: E402
from evals.release import db_reads, instances, redeploy_drill  # noqa: E402

CHECK = "T-DEP-05"
SUBCOMMAND = "scale-in-drill"
JOURNAL_SCHEMA = "a4-scale-in-journal/1"
DEFAULT_IDLE_MINUTES = 20
MIN_IDLE_MINUTES = 15  # Cloud Run may keep an idle instance for up to 15 minutes
DEFAULT_HOLD_MINUTES = 10
HOLD_POLL_SECONDS = 30.0
LOG_SETTLE_SECONDS = 60.0  # a request reaches the request log a little after it was served
LOOKBACK = timedelta(minutes=30)
LOG_MARGIN = redeploy_drill.LOG_MARGIN
READ_WINDOW_SECONDS = 5.0  # the request rows of one read-back lie this close to the time it states
PROJECT_PLACEHOLDER = "<project>"
MONITORING = "monitoring"
DELETE_ACTION = "delete the alert policy and the uptime check"
RECREATE_ACTION = "recreate the uptime check and the alert policy"
METHOD = (
    "drill: idle scale-in (alert policy and uptime check deleted, scheduler jobs paused), probe reads before and "
    "after the idle window, the probe writer's read-back, request logs, then the restore"
)

Sleep = Callable[[float], None]
Clock = Callable[[], datetime]
Probes = Sequence[tuple[str, uuid.UUID]]


def _now() -> datetime:
    return datetime.now(UTC)


def _entries(value: Any, key: str) -> list[Mapping[str, Any]]:
    found = value.get(key) if isinstance(value, Mapping) else None
    return [item for item in found if isinstance(item, Mapping)] if isinstance(found, list) else []


def _mapping(value: Any, key: str) -> Mapping[str, Any]:
    found = value.get(key) if isinstance(value, Mapping) else None
    return found if isinstance(found, Mapping) else {}


def scheduler_job(project: str, verb: str, job: str) -> Argv:
    """Pauses or resumes one Cloud Scheduler job of the deployment."""
    if verb not in ("pause", "resume") or job not in names.SCHEDULER_JOBS:
        raise ValueError("pause or resume one scheduler job of the deployment")
    return ("gcloud", "scheduler", "jobs", verb, job, f"--location={names.REGION}", f"--project={project}")


# The live run.


def read_revisions(live: Live) -> dict[str, str | None]:
    """The latest ready revision of each service."""
    found: dict[str, str | None] = {}
    for service in names.SERVICES:
        value, _ = live.value(live_redeploy.serving_revision(live.project, service))
        found[service] = value or None
    return found


def probe_read(live: Live, command: Argv, sleep: Sleep, clock: Clock) -> dict[str, Any]:
    """One probes read in the form db_reads writes it (schema a4-db-read/1), with the time it ended."""
    entry = db_reads.run_report(live, command, "probes", sleep=sleep)
    return {"schema": db_reads.SCHEMA, "read_utc": iso(clock()), **entry, "passed": entry.get("error") is None}


def pause(live: Live, journal: dict[str, Any], touched: list[str]) -> bool:
    """Deletes the monitoring resources and pauses the scheduler jobs; each action is marked for the restore before
    it is tried, so that an action cut short is restored too."""
    steps: list[dict[str, Any]] = journal["pause"]
    touched.append(MONITORING)
    deletion = monitoring.delete_all(live.runner, live.project)
    steps.append({"action": DELETE_ACTION, "passed": deletion["passed"], "steps": deletion["steps"]})
    for job in names.SCHEDULER_JOBS:
        touched.append(job)
        outcome = live.run(scheduler_job(live.project, "pause", job))
        steps.append({"action": "pause", "job": job, "exit_status": outcome.returncode, "passed": outcome.ok})
    return all(step["passed"] for step in steps)


def restore(
    live: Live, touched: Sequence[str], check: Mapping[str, Any], policy: Mapping[str, Any], channel: str
) -> list[dict[str, Any]]:
    """Resumes the scheduler jobs and recreates the monitoring resources that the drill touched; each action is
    tried even when another failed. The monitoring commands go to the runner directly, so the channel id is never
    noted among the reads; create_all's journal masks it."""
    steps: list[dict[str, Any]] = []
    for job in names.SCHEDULER_JOBS:
        if job not in touched:
            continue
        try:
            outcome = live.run(scheduler_job(live.project, "resume", job))
            steps.append({"action": "resume", "job": job, "exit_status": outcome.returncode, "passed": outcome.ok})
        except Exception as error:  # the other actions are still tried
            steps.append({"action": "resume", "job": job, "passed": False, "error": type(error).__name__})
    if MONITORING in touched:
        try:
            created = monitoring.create_all(live.runner, live.project, check, policy, channel)
            step: dict[str, Any] = {"action": RECREATE_ACTION, "passed": created["passed"], "steps": created["steps"]}
            step.update({key: created[key] for key in ("uptime_checks", "alert_policies") if key in created})
            steps.append(step)
        except Exception as error:  # recorded, never raised from the restore
            steps.append({"action": RECREATE_ACTION, "passed": False, "error": type(error).__name__})
    return steps


def hold(path: Path | None, minutes: int, sleep: Sleep) -> dict[str, Any]:
    """Keeps the services unwarmed while the probe writer reads back; ends early once its read-back file exists."""
    limit, waited = minutes * 60.0, 0.0
    while waited < limit and not (path is not None and path.exists()):
        step = min(HOLD_POLL_SECONDS, limit - waited)
        sleep(step)
        waited += step
    if minutes > 0:
        sleep(LOG_SETTLE_SECONDS)
    return {"minutes": minutes, "waited_seconds": waited, "read_back_file_seen": path is not None and path.exists()}


def read_rows(live: Live, start: datetime, end: datetime) -> dict[str, Any]:
    """The request rows of the services between two times, in the form of instances read (a4-request-rows/1)."""
    entries, error = live.json(instances.request_logs(live.project, names.SERVICES, start, end))
    rows = instances.request_rows(entries)
    return {
        "schema": instances.ROWS_SCHEMA,
        "window": [iso(start), iso(end)],
        "rows": rows,
        "truncated": len(rows) >= instances.LIMIT,
        "error": error,
    }


def drill(
    live: Live,
    probes: Probes,
    *,
    channel: str,
    check: Mapping[str, Any],
    policy: Mapping[str, Any],
    idle_minutes: int = DEFAULT_IDLE_MINUTES,
    hold_minutes: int = DEFAULT_HOLD_MINUTES,
    read_back: Path | None = None,
    sleep: Sleep = time.sleep,
    clock: Clock = _now,
) -> dict[str, Any]:
    """Runs the drill and returns its journal, the two probe reads and the request rows; restores on every path."""
    started = clock()
    journal: dict[str, Any] = {
        "schema": JOURNAL_SCHEMA,
        "started_utc": iso(started),
        "idle_minutes": idle_minutes,
        "hold_minutes": hold_minutes,
        "revisions": {"before": read_revisions(live), "after": {}},
        "pause": [],
        "idle": None,
        "hold": None,
        "restore": [],
        "stopped": None,
    }
    command = db_reads.probes_execution(live.project, probes)
    reads: dict[str, Any] = {"before": probe_read(live, command, sleep, clock), "after": {}}
    rows: dict[str, Any] = {"rows": [], "error": "not read"}
    if reads["before"].get("error") is not None:
        journal["stopped"] = "the first probe read failed, so nothing was paused"
        return {"journal": journal, "reads": reads, "rows": rows}
    touched: list[str] = []
    try:
        if pause(live, journal, touched):
            idle_start = clock()
            sleep(idle_minutes * 60.0)
            idle_end = clock()
            journal["idle"] = {"started_utc": iso(idle_start), "ended_utc": iso(idle_end)}
            reads["after"] = probe_read(live, command, sleep, clock)
            print(
                f"the idle window ended at {iso(idle_end)}: the probe writer may read the probes back now "
                f"(hold of up to {hold_minutes} minutes)",
                flush=True,
            )
            journal["hold"] = hold(read_back, hold_minutes, sleep)
            journal["revisions"]["after"] = read_revisions(live)
            rows = read_rows(live, started - LOOKBACK, clock() + LOG_MARGIN)
        else:
            journal["stopped"] = "a pause action failed, so the drill did not wait"
    except (Exception, KeyboardInterrupt) as stop:  # recorded; the restore below runs and the result is written
        journal["stopped"] = f"stopped by {type(stop).__name__}"
    finally:
        journal["restore"] = restore(live, touched, check, policy, channel)
    return {"journal": journal, "reads": reads, "rows": rows}


# The judge.


def idle_window(journal: Mapping[str, Any]) -> tuple[datetime, datetime] | None:
    idle = _mapping(journal, "idle")
    start, end = parse_time(idle.get("started_utc")), parse_time(idle.get("ended_utc"))
    return (start, end) if start is not None and end is not None and start <= end else None


def _instance_ids(rows: Sequence[Mapping[str, Any]]) -> set[str]:
    return {row["instance"] for row in rows if isinstance(row.get("instance"), str) and row["instance"]}


def split_rows(
    rows: Sequence[Mapping[str, Any]], service: str, window: tuple[datetime, datetime]
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """The service's rows before, during and after the idle window."""
    before: list[Mapping[str, Any]] = []
    during: list[Mapping[str, Any]] = []
    after: list[Mapping[str, Any]] = []
    for row in rows:
        moment = parse_time(row.get("time"))
        if row.get("service") != service or moment is None:
            continue
        (before if moment < window[0] else after if moment >= window[1] else during).append(row)
    return before, during, after


def new_instances_criterion(
    rows: Sequence[Mapping[str, Any]], journal: Mapping[str, Any]
) -> tuple[Criterion, dict[str, set[str]]]:
    """The new-instance clause and, per service, the instance ids seen before the idle window."""
    clause = "for 3 of 3 services the request log shows a new instance id under the same revision name"
    window = idle_window(journal)
    if window is None:
        return Criterion("new_instances", clause, None, None, "no idle window: the live run's result gives it"), {}
    latest = {key: _mapping(_mapping(journal, "revisions"), key) for key in ("before", "after")}
    services: dict[str, dict[str, Any]] = {}
    old_ids: dict[str, set[str]] = {}
    for service in names.SERVICES:
        before, during, after = split_rows(rows, service, window)
        old_ids[service] = _instance_ids(before)
        new = sorted(_instance_ids(after) - old_ids[service])
        seen = sorted({str(row.get("revision")) for row in (*before, *during, *after)})
        ready = (latest["before"].get(service), latest["after"].get(service))
        same = len(seen) == 1 and ready[0] is not None and ready[0] == ready[1] == seen[0]
        passed: bool | None = bool(new) and same
        note = None
        if not after:
            passed, note = False, "no request after the idle window"
        elif not before:
            passed, note = None, "no request before the idle window, so no old instance to compare with"
        services[service] = {
            "requests_before": len(before),
            "requests_during": len(during),
            "requests_after": len(after),
            "instances_before": sorted(old_ids[service]),
            "new_instances": new,
            "revisions_in_rows": seen,
            "latest_ready_before": ready[0],
            "latest_ready_after": ready[1],
            "passed": passed,
            "note": note,
        }
    verdicts = [entry["passed"] for entry in services.values()]
    overall = False if any(v is False for v in verdicts) else None if any(v is None for v in verdicts) else True
    measured = {"idle_window": [iso(window[0]), iso(window[1])], "services": services}
    note = "a service has no request before the idle window" if overall is None else None
    return Criterion("new_instances", clause, overall, measured, note), old_ids


def read_back_criterion(
    read_back: Mapping[str, Any] | None,
    rows: Sequence[Mapping[str, Any]],
    window: tuple[datetime, datetime] | None,
    old_ids: Mapping[str, set[str]],
    probes: Sequence[tuple[str, str]],
) -> Criterion:
    clause = "every probe record reads back through its service after the idle window, served by a new instance"
    if read_back is None:
        return Criterion("read_back_on_new_instances", clause, None, None, "no read-back file of the probe writer")
    if window is None:
        return Criterion("read_back_on_new_instances", clause, None, None, "no idle window: the live run's result")
    checked = []
    for item in _entries(read_back, "reads"):
        service = str(item.get("service"))
        moment = parse_time(item.get("time"))
        near = [
            row
            for row in rows
            if row.get("service") == service
            and moment is not None
            and (seen := parse_time(row.get("time"))) is not None
            and abs((seen - moment).total_seconds()) <= READ_WINDOW_SECONDS
        ]
        old = old_ids.get(service, set())
        fresh = bool(near) and all(row.get("instance") and row.get("instance") not in old for row in near)
        checked.append(
            {
                "kind": item.get("kind"),
                "probe": item.get("probe"),
                "service": service,
                "after_idle_window": moment is not None and moment >= window[1],
                "shown": item.get("shown") is True,
                "requests": len(near),
                "served_by_new_instances": fresh,
            }
        )
    covered = {(str(row["kind"]), str(row["probe"])) for row in checked}
    missing = [{"kind": kind, "probe": key} for kind, key in probes if (kind, key) not in covered]
    passed = (
        bool(checked)
        and not missing
        and all(row["after_idle_window"] and row["shown"] and row["served_by_new_instances"] for row in checked)
    )
    return Criterion("read_back_on_new_instances", clause, passed, {"reads": checked, "probes_not_read_back": missing})


def restored_criterion(journal: Mapping[str, Any]) -> Criterion:
    clause = "the scheduler jobs were resumed and the uptime check and the alert policy were recreated"
    steps = _entries(journal, "restore")
    if not steps:
        paused_nothing = journal.get("schema") == JOURNAL_SCHEMA and not _entries(journal, "pause")
        note = "the drill paused nothing" if paused_nothing else "no restore journal: the live run's result gives it"
        return Criterion("restored", clause, None, None, note)
    resumed = sorted(
        str(step.get("job")) for step in steps if step.get("action") == "resume" and step.get("passed") is True
    )
    recreated = any(step.get("action") == RECREATE_ACTION and step.get("passed") is True for step in steps)
    passed = resumed == sorted(names.SCHEDULER_JOBS) and recreated and all(step.get("passed") is True for step in steps)
    actions = [{"action": step.get("action"), "job": step.get("job"), "passed": step.get("passed")} for step in steps]
    return Criterion("restored", clause, passed, {"resumed": resumed, "recreated": recreated, "actions": actions})


def judge(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    journal: Mapping[str, Any],
    *,
    rows: Sequence[Mapping[str, Any]] = (),
    read_back: Mapping[str, Any] | None = None,
    completion: Mapping[str, Any] | None = None,
) -> list[Criterion]:
    comparison = db_reads.compare_probes(before, after)
    probes = [(str(row["kind"]), str(row["id"])) for row in comparison["probes"]]
    fresh, old_ids = new_instances_criterion(rows, journal)
    return [
        fresh,
        Criterion(
            "probes_equal",
            "every probe record reads back with an identical content hash, n of n",
            comparison["passed"],
            {key: comparison[key] for key in ("executions", "probes", "equal", "n")},
            comparison["reason"],
        ),
        read_back_criterion(read_back, rows, idle_window(journal), old_ids, probes),
        redeploy_drill.completion_criterion(completion, probes),
        restored_criterion(journal),
    ]


# The command line.


def _read_json(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    value = json.loads(path.read_text(encoding="ascii"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} holds no JSON object")
    return value


def _late_json(path: Path | None) -> tuple[dict[str, Any] | None, str]:
    """A probe writer's file read at the end of a live run, and how it went."""
    if path is None:
        return None, "not given"
    if not path.exists():
        return None, "not written by the end of the run"
    try:
        return _read_json(path), "read at the end of the run"
    except (OSError, ValueError) as error:
        return None, f"unreadable ({type(error).__name__})"


def _part(value: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    """A probes read: the file itself, or the read under reads.<key> of the live run's result."""
    part = _mapping(value, "reads").get(key)
    return part if isinstance(part, Mapping) else value


def _rows(value: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The request rows of instances read, or those of the live run's result (request_rows) or its drill (rows)."""
    for key in ("request_rows", "rows"):
        if isinstance(value.get(key), Mapping):
            return _entries(value[key], "rows")
    return _entries(value, "rows")


def holds(text: str, value: str | None) -> bool:
    """Whether a text holds the value as a whole digit run (how the channel id would appear)."""
    if not value:
        return False
    return re.search(rf"(?<![0-9]){re.escape(value)}(?![0-9])", text) is not None


def verdict(outcome: Mapping[str, Any]) -> str:
    """passed; did not pass (a criterion failed); incomplete (none failed, one unmeasured)."""
    if outcome.get("passed") is True:
        return "passed"
    failed = any(criterion.get("passed") is False for criterion in _entries(outcome, "criteria"))
    return "did not pass" if failed else "incomplete"


def _minutes(low: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError("a whole number of minutes") from None
        if value < low:
            raise argparse.ArgumentTypeError(f"at least {low} minutes")
        return value

    return parse


def plan_lines(
    probes: Probes, check: Mapping[str, Any], policy: Mapping[str, Any], idle_minutes: int, hold_minutes: int
) -> list[str]:
    """The commands of a live run, with placeholders for the project, the ids and the channel."""
    project = PROJECT_PLACEHOLDER
    revisions = [shown(live_redeploy.serving_revision(project, service)) for service in names.SERVICES]
    read = shown(db_reads.probes_execution(project, probes))
    lines = ["# 1. read the latest ready revision of each service and the probe records (migration job, eval_ro):"]
    lines += [*revisions, read]
    lines.append(
        "# 2. pause what keeps the services warm: delete the alert policy and the uptime check, pause the jobs:"
    )
    lines += monitoring.dry_run_lines(project, check, policy, delete=True)
    lines += [shown(scheduler_job(project, "pause", job)) for job in names.SCHEDULER_JOBS]
    lines.append(f"# 3. wait idle for {idle_minutes} minutes (Cloud Run scales every service to zero), read again:")
    lines.append(read)
    lines.append(f"# 4. hold up to {hold_minutes} minutes for the probe writer's read-back, read the revisions again:")
    lines += revisions
    lines.append("# (the request log of the services from 30 minutes before the start: evals.release.instances)")
    lines.append("# 5. restore on every path: resume the jobs, recreate the uptime check and the alert policy:")
    lines += [shown(scheduler_job(project, "resume", job)) for job in names.SCHEDULER_JOBS]
    lines += monitoring.dry_run_lines(project, check, policy, delete=False)
    return lines


def main(
    argv: Sequence[str] | None = None, *, live: Live | None = None, sleep: Sleep = time.sleep, clock: Clock = _now
) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["judge"]:
        return judge_main(arguments[1:])
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.release.scale_in_drill", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored)")
    parser.add_argument("--probe", type=db_report.probe_argument, action="append", required=True, help="KIND:UUID")
    parser.add_argument("--idle-minutes", type=_minutes(MIN_IDLE_MINUTES), default=DEFAULT_IDLE_MINUTES)
    parser.add_argument("--hold-minutes", type=_minutes(0), default=DEFAULT_HOLD_MINUTES)
    parser.add_argument("--channel", help="numeric id of the notification channel (never printed, recorded or written)")
    parser.add_argument("--live", action="store_true", help="run the drill; without it the plan is printed")
    parser.add_argument("--out", type=Path, help="the new JSON file of the result")
    parser.add_argument("--read-back", type=Path, help="the probe writer's read-back file (new; read at the end)")
    parser.add_argument("--completion", type=Path, help="the probe writer's completion file (new; read at the end)")
    args = parser.parse_args(arguments)
    try:
        names.check_project_id(args.project)
        if args.channel is not None:
            monitoring.check_channel(args.channel)
        check = monitoring.load_uptime_check()
        policy = monitoring.load_alert_policy(check=check)
    except ValueError as error:
        parser.error(str(error))
    if not args.live:
        print("\n".join(plan_lines(args.probe, check, policy, args.idle_minutes, args.hold_minutes)))
        return 0
    if args.out is None or args.out.exists():
        parser.error("a live run needs a new --out file")
    if args.channel is None:
        parser.error("a live run needs --channel: it recreates the alert policy")
    if any(path is not None and path.exists() for path in (args.read_back, args.completion)):
        parser.error("the probe writer's files of a live run are new paths: they are written during or after it")
    session = live or Live(project=args.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
    session.read_number()
    run = drill(
        session,
        args.probe,
        channel=args.channel,
        check=check,
        policy=policy,
        idle_minutes=args.idle_minutes,
        hold_minutes=args.hold_minutes,
        read_back=args.read_back,
        sleep=sleep,
        clock=clock,
    )
    read_back, read_back_note = _late_json(args.read_back)
    completion, completion_note = _late_json(args.completion)
    reads = run["reads"]
    criteria = judge(
        reads["before"], reads["after"], run["journal"], rows=_rows(run), read_back=read_back, completion=completion
    )
    outcome = result(
        CHECK,
        SUBCOMMAND,
        criteria,
        method=METHOD,
        journal=run["journal"],
        reads=reads,
        request_rows=run["rows"],
        probe_writer_files={"read_back": read_back_note, "completion": completion_note},
        reads_made=session.reads,
    )
    if holds(json.dumps(outcome, default=str), args.channel):
        print("the result holds the channel id, so nothing was written", file=sys.stderr)
        return 1
    try:
        write_result(args.out, outcome, session)
    except (OSError, CredentialShapeError, LiveCheckError) as error:
        print(f"the result could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"{CHECK}: {verdict(outcome)}")
    return 0 if outcome["passed"] else 1


def judge_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.scale_in_drill judge")
    parser.add_argument("--before", type=Path, required=True, help="a db_reads probes read, or the live run's result")
    parser.add_argument("--after", type=Path, required=True, help="a db_reads probes read, or the live run's result")
    parser.add_argument("--rows", type=Path, required=True, help="rows of instances read, or the live run's result")
    parser.add_argument("--drill", type=Path, help="the live run's result: idle window, revisions, restore journal")
    parser.add_argument("--read-back", type=Path)
    parser.add_argument("--completion", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("the output file exists; give a new path")
    try:
        before, after, rows_file = (_read_json(path) or {} for path in (args.before, args.after, args.rows))
        journal = _mapping(_read_json(args.drill), "journal")
        read_back, completion = _read_json(args.read_back), _read_json(args.completion)
    except (OSError, ValueError) as error:
        print(f"unreadable input: {type(error).__name__}", file=sys.stderr)
        return 2
    criteria = judge(
        _part(before, "before"),
        _part(after, "after"),
        journal,
        rows=_rows(rows_file),
        read_back=read_back,
        completion=completion,
    )
    outcome = result(CHECK, SUBCOMMAND, criteria, method="drill: judged from saved reads", journal=journal or None)
    try:
        write_record(args.out, outcome, project_redactor("<no-project>", None))
    except (OSError, CredentialShapeError) as error:
        print(f"the result could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"{CHECK}: {verdict(outcome)}")
    return 0 if outcome["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
