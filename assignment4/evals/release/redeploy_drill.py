"""The redeploy drill of T-DEP-07 on the deployed release candidate: probe records read before and after a new
revision of every service, with the revision names and the request logs.

    python3 -m evals.release.redeploy_drill --project ID --suffix SUFFIX --probe KIND:UUID [--probe KIND:UUID]...
        [--hold-minutes 10] [--live --out FILE] [--read-back FILE] [--completion FILE]
    python3 -m evals.release.redeploy_drill judge --before FILE --redeploy FILE --after FILE --out FILE
        [--rows FILE] [--read-back FILE] [--completion FILE] [--drill FILE]

Pass condition of T-DEP-07: "3 of 3 services serve a new revision name at 100 percent of traffic; every probe record
(paid case, pending approval, parked case, memory fact and, while A2A is claimed, a vendor-task wait) reads back from
the new revisions with an identical content hash, n of n; parked and waiting cases then complete, 0 resends."

The whole run: the probe writer pauses both scheduler jobs, writes the probes (the parked case while desk runs a
revision with A4_FAULTS=model_provider=http_5xx, removed right after) and leaves the jobs paused
(`python -m evals.release.probes write --target cloud --project ID --out FILE`); this drill runs with the probes of
that file; the writer reads them back during the hold (`probes read-back --target cloud --no-tick`) and, after the
drill resumed the jobs, measures the completion (`probes completion --target cloud`); judge takes the files.

A live run, in order, inside the read window: pause both Cloud Scheduler jobs (evals/release/probes.py
pause_scheduler, shared with the scale-in drill; a job the probe writer left paused counts as paused once its state
reads PAUSED), because a tick with healthy dependencies would take up the parked case and the vendor wait and change
their hashes; read the probe records (evals/release/db_reads.py probes: an execution of the migration job as eval_ro,
content hashes only); redeploy every service with deploy/cloud/redeploy.py (`services update --revision-suffix`,
counterparty, gate, desk; the same images, so the release candidate's digests stay); read the probe records again;
hold up to --hold-minutes (default 10; it ends early once the --read-back file exists) while the probe writer reads
them back through the services' own pages after the switch (its JSON lists each probe with the service, the time and
whether its page showed the record); read the request logs of the drill window (evals/release/instances.py); then,
in a finally on every path, resume both jobs (a failure is printed with the command). The probe writer states
whether the parked and waiting cases completed and how many messages were sent again (--completion: cases with kind,
probe and completed, and resends). The two files are new paths, read at the end of a live run; without them their
criteria stay unmeasured, so the result is incomplete, never passed, and judge measures them later from saved files.

Criteria: new_revisions (each service's journal entry passed: its new revision <service>-<suffix> is the latest
ready one and serves 100 percent), probes_equal (n of n equal hashes, db_reads.compare_probes), read_back_on_new
revisions (every probe read back through its service after the switch, its page showed the record, and the request
rows of those reads name the new revision), complete_no_resends (every parked case and vendor-task wait completed,
0 resends; probes.measure_completion defines both), ticks_paused_in_window (both jobs paused before the first read and
resumed after the last; judge needs --drill for it). The result has the form of deploy/cloud/live_record.result and
goes to a new file with the project id redacted. Without --live the plan is printed and nothing runs; a live run
changes the shared deployment (three new revisions, the scheduler jobs paused for the window) and is the owner's to
start. This module imports no src/ module. Exit status: 0 pass, 1 fail or
incomplete, 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import db_report  # noqa: E402
from deploy.cloud import names, redeploy  # noqa: E402
from deploy.cloud.live_record import (  # noqa: E402
    Criterion,
    Live,
    LiveCheckError,
    iso,
    parse_time,
    result,
    write_result,
)
from deploy.cloud.records import CredentialShapeError, project_redactor, utc_now, write_record  # noqa: E402
from deploy.cloud.runner import SubprocessRunner, shown  # noqa: E402
from evals.release import db_reads, instances, probes  # noqa: E402

CHECK = "T-DEP-07"
COMPLETING_KINDS = frozenset({"parked_case", "vendor_wait"})
LOG_MARGIN = timedelta(minutes=2)

Sleep = Callable[[float], None]


def _entries(value: Any, key: str) -> list[Mapping[str, Any]]:
    items = value.get(key) if isinstance(value, Mapping) else None
    return [item for item in items if isinstance(item, Mapping)] if isinstance(items, list) else []


def read_back_criterion(
    redeploy_record: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], read_back: Mapping[str, Any] | None
) -> Criterion:
    clause = "every probe record reads back through its service after the switch, served by the new revision"
    if read_back is None:
        return Criterion("read_back_on_new_revisions", clause, None, None, "no read-back file of the probe writer")
    switches = instances.switch_times(redeploy_record)
    expected = {
        str(entry.get("service")): entry.get("expected_revision") for entry in _entries(redeploy_record, "services")
    }
    reads = _entries(read_back, "reads")
    checked = []
    for item in reads:
        service = str(item.get("service"))
        moment = parse_time(item.get("time"))
        switch = switches.get(service)
        after = moment is not None and switch is not None and moment >= switch + instances.SWITCH_GRACE
        window = [
            row
            for row in rows
            if row.get("service") == service
            and moment is not None
            and (seen := parse_time(row.get("time"))) is not None
            and abs((seen - moment).total_seconds()) <= 5
        ]
        served_new = bool(window) and all(row.get("revision") == expected.get(service) for row in window)
        checked.append(
            {
                "kind": item.get("kind"),
                "probe": item.get("probe"),
                "service": service,
                "after_switch": after,
                "shown": item.get("shown") is True,
                "served_by_new_revision": served_new,
            }
        )
    passed = bool(checked) and all(
        row["after_switch"] and row["shown"] and row["served_by_new_revision"] for row in checked
    )
    return Criterion("read_back_on_new_revisions", clause, passed, {"reads": checked})


def completion_criterion(completion: Mapping[str, Any] | None, probes: Sequence[tuple[str, str]]) -> Criterion:
    clause = "parked and waiting cases then complete, 0 resends"
    if completion is None:
        return Criterion("complete_no_resends", clause, None, None, "no completion file of the probe writer")
    cases = {(str(item.get("kind")), str(item.get("probe"))): item for item in _entries(completion, "cases")}
    wanted = [(kind, key) for kind, key in probes if kind in COMPLETING_KINDS]
    rows = [
        {"kind": kind, "probe": key, "completed": cases.get((kind, key), {}).get("completed") is True}
        for kind, key in wanted
    ]
    resends = completion.get("resends")
    passed = all(row["completed"] for row in rows) and resends == 0
    return Criterion("complete_no_resends", clause, passed, {"cases": rows, "resends": resends})


def window_criterion(window: Mapping[str, Any] | None) -> Criterion:
    """The read window of a live run: both scheduler jobs paused before the first read and resumed after the last."""
    clause = "no tick ran in the read window: both scheduler jobs paused before the first read, resumed after the last"
    if window is None:
        return Criterion(
            "ticks_paused_in_window", clause, None, None, "no live run result: its window journal gives it"
        )
    paused = sorted(str(step.get("job")) for step in _entries(window, "pause") if step.get("passed") is True)
    resumed = sorted(str(step.get("job")) for step in _entries(window, "resume") if step.get("passed") is True)
    jobs = sorted(names.SCHEDULER_JOBS)
    measured = {"paused": paused, "resumed": resumed, "stopped": window.get("stopped")}
    return Criterion("ticks_paused_in_window", clause, paused == jobs and resumed == jobs, measured)


def judge(
    before: Mapping[str, Any],
    redeploy_record: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    rows: Sequence[Mapping[str, Any]] = (),
    read_back: Mapping[str, Any] | None = None,
    completion: Mapping[str, Any] | None = None,
) -> list[Criterion]:
    services = {str(entry.get("service")): entry for entry in _entries(redeploy_record, "services")}
    new = {
        service: {
            "expected": services.get(service, {}).get("expected_revision"),
            "percent": services.get(service, {}).get("percent"),
            "passed": services.get(service, {}).get("passed") is True,
        }
        for service in names.SERVICES
    }
    comparison = db_reads.compare_probes(before, after)
    probes = [(str(row["kind"]), str(row["id"])) for row in comparison["probes"]]
    return [
        Criterion(
            "new_revisions",
            "3 of 3 services serve a new revision name at 100 percent of traffic",
            all(entry["passed"] and entry["percent"] == 100 for entry in new.values()),
            {"suffix": redeploy_record.get("suffix"), "services": new},
        ),
        Criterion(
            "probes_equal",
            "every probe record reads back with an identical content hash, n of n",
            comparison["passed"],
            {key: comparison[key] for key in ("executions", "probes", "equal", "n")},
            comparison["reason"],
        ),
        read_back_criterion(redeploy_record, rows, read_back),
        completion_criterion(completion, probes),
    ]


def _read_json(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    value = json.loads(path.read_text(encoding="ascii"))
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} holds no JSON object")
    return value


def plan_lines(project: str, suffix: str, records: Sequence[tuple[str, Any]], hold_minutes: int) -> list[str]:
    lines = ["# 0. pause both scheduler jobs for the read window (no tick may take up the parked case or the wait):"]
    lines += [shown(probes.scheduler_job(project, "pause", job)) for job in names.SCHEDULER_JOBS]
    lines.append("# 1. read the probe records (an execution of the migration job as eval_ro):")
    lines.append(shown(db_reads.probes_execution(project, records)))
    lines.append("# 2. redeploy every service with an explicit revision suffix (same images):")
    lines += [shown(argv) for _service, argv in redeploy.plan(project, suffix)]
    lines.append("# 3. read the probe records again; hold for the probe writer's read-back; read the request logs:")
    lines.append(shown(db_reads.probes_execution(project, records)))
    lines.append(f"# (hold of up to {hold_minutes} minutes; python3 -m evals.release.instances read --from --to)")
    lines.append("# 4. on every path: resume both scheduler jobs; then the probe writer's completion command:")
    lines += [shown(probes.scheduler_job(project, "resume", job)) for job in names.SCHEDULER_JOBS]
    return lines


def live_drill(
    session: Live,
    suffix: str,
    records: Sequence[tuple[str, Any]],
    *,
    read_back_path: Path | None,
    hold_minutes: int,
    sleep: Sleep,
) -> dict[str, Any]:
    """The live run inside the read window: both scheduler jobs paused before the first read and resumed in a
    finally after the request logs, on every path; a failed pause reads and redeploys nothing."""
    started = parse_time(utc_now())
    command = db_reads.probes_execution(session.project, records)
    window: dict[str, Any] = {"pause": [], "hold": None, "resume": [], "stopped": None}
    before: dict[str, Any] = {"error": "not read"}
    after: dict[str, Any] = {"error": "not read"}
    record: dict[str, Any] = {"suffix": suffix, "services": [], "note": "not run"}
    rows: list[dict[str, Any]] = []
    rows_error: str | None = "not read"
    touched: list[str] = []
    try:
        if not probes.pause_scheduler(session, window["pause"], touched):
            window["stopped"] = "a scheduler job could not be paused, so nothing was read or redeployed"
        else:
            before = db_reads.run_report(session, command, "probes", sleep=sleep)
            record = redeploy.redeploy(session.runner, session.project, suffix)
            after = db_reads.run_report(session, command, "probes", sleep=sleep)
            print(
                f"the new revisions serve: the probe writer may read the probes back now (hold of up to {hold_minutes}"
                " minutes; the scheduler jobs stay paused until it ends)",
                flush=True,
            )
            window["hold"] = probes.hold(read_back_path, hold_minutes, sleep)
            ended = parse_time(utc_now())
            if started is not None and ended is not None:
                entries, rows_error = session.json(
                    instances.request_logs(session.project, names.SERVICES, started - LOG_MARGIN, ended + LOG_MARGIN)
                )
                rows = instances.request_rows(entries)
    except (Exception, KeyboardInterrupt) as stop:  # recorded; the resume below runs and the result is written
        window["stopped"] = f"stopped by {type(stop).__name__}"
    finally:
        window["resume"] = probes.resume_scheduler(session, touched)
    return {
        "started": started,
        "before": before,
        "after": after,
        "redeploy": record,
        "rows": rows,
        "rows_error": rows_error,
        "window": window,
    }


def main(argv: Sequence[str] | None = None, *, live: Live | None = None, sleep: Sleep = time.sleep) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["judge"]:
        return judge_main(arguments[1:])
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.release.redeploy_drill", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored)")
    parser.add_argument("--suffix", required=True, help="the revision suffix of the drill")
    parser.add_argument("--probe", type=db_report.probe_argument, action="append", required=True, help="KIND:UUID")
    parser.add_argument("--live", action="store_true", help="run the drill; without it the plan is printed")
    parser.add_argument("--out", type=Path, help="the new JSON file of the result")
    parser.add_argument("--hold-minutes", type=int, default=probes.DEFAULT_HOLD_MINUTES, help="read-back hold")
    parser.add_argument("--read-back", type=Path, help="the probe writer's read-back file (new; read at the end)")
    parser.add_argument("--completion", type=Path, help="the probe writer's completion file (new; read at the end)")
    args = parser.parse_args(arguments)
    try:
        names.check_project_id(args.project)
        redeploy.plan(args.project, args.suffix)
        if args.hold_minutes < 0:
            raise ValueError("--hold-minutes is a whole number of minutes, 0 or more")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not args.live:
        print("\n".join(plan_lines(args.project, args.suffix, args.probe, args.hold_minutes)))
        return 0
    if args.out is None or args.out.exists():
        parser.error("a live run needs a new --out file")
    if any(path is not None and path.exists() for path in (args.read_back, args.completion)):
        parser.error("the probe writer's files of a live run are new paths: they are written during or after it")
    session = live or Live(project=args.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
    session.read_number()
    run = live_drill(
        session, args.suffix, args.probe, read_back_path=args.read_back, hold_minutes=args.hold_minutes, sleep=sleep
    )
    read_back, read_back_note = probes.late_json(args.read_back)
    completion, completion_note = probes.late_json(args.completion)
    before, record, after, rows, started = run["before"], run["redeploy"], run["after"], run["rows"], run["started"]
    criteria = judge(before, record, after, rows=rows, read_back=read_back, completion=completion)
    criteria.append(window_criterion(run["window"]))
    outcome = result(
        CHECK,
        "redeploy-drill",
        criteria,
        method=(
            "drill: scheduler jobs paused, probe reads, a revision-suffix redeploy of every service, probe reads, the"
            " probe writer's read-back, request logs, then the jobs resumed"
        ),
        reads={"before": before, "after": after},
        redeploy=record,
        window=run["window"],
        request_rows={"n": len(rows), "error": run["rows_error"], "window_start": iso(started) if started else None},
        probe_writer_files={"read_back": read_back_note, "completion": completion_note},
        reads_made=session.reads,
    )
    try:
        write_result(args.out, outcome, session)
    except (OSError, CredentialShapeError, LiveCheckError) as error:
        print(f"the result could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"{CHECK}: {'passed' if outcome['passed'] else 'did not pass'}")
    return 0 if outcome["passed"] else 1


def judge_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.redeploy_drill judge")
    parser.add_argument("--before", type=Path, required=True, help="a db_reads probes read")
    parser.add_argument("--redeploy", type=Path, required=True, help="a redeploy journal (a4-redeploy-record/1)")
    parser.add_argument("--after", type=Path, required=True, help="a db_reads probes read")
    parser.add_argument("--rows", type=Path, help="request rows of evals/release/instances.py read")
    parser.add_argument("--read-back", type=Path)
    parser.add_argument("--completion", type=Path)
    parser.add_argument("--drill", type=Path, help="the live run's result, for its read-window journal")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("the output file exists; give a new path")
    try:
        before, record, after = (_read_json(path) or {} for path in (args.before, args.redeploy, args.after))
        rows_file = _read_json(args.rows) or {}
        read_back, completion = _read_json(args.read_back), _read_json(args.completion)
        drill_file = _read_json(args.drill)
    except (OSError, ValueError) as error:
        print(f"unreadable input: {type(error).__name__}", file=sys.stderr)
        return 2
    criteria = judge(
        before, record, after, rows=_entries(rows_file, "rows"), read_back=read_back, completion=completion
    )
    window = drill_file.get("window") if drill_file is not None else None
    criteria.append(window_criterion(window if isinstance(window, Mapping) else None))
    outcome = result(CHECK, "redeploy-drill", criteria, method="drill: judged from saved reads", redeploy=record)
    try:
        write_record(args.out, outcome, project_redactor("<no-project>", None))
    except (OSError, CredentialShapeError) as error:
        print(f"the result could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"{CHECK}: {'passed' if outcome['passed'] else 'did not pass'}")
    return 0 if outcome["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
