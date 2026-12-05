"""The redeploy drill of T-DEP-07 on the deployed release candidate: probe records read before and after a new
revision of every service, with the revision names and the request logs.

    python3 -m evals.release.redeploy_drill --project ID --suffix SUFFIX --probe KIND:UUID [--probe KIND:UUID]...
        [--live --out FILE] [--read-back FILE] [--completion FILE]
    python3 -m evals.release.redeploy_drill judge --before FILE --redeploy FILE --after FILE --out FILE
        [--rows FILE] [--read-back FILE] [--completion FILE]

Pass condition of T-DEP-07: "3 of 3 services serve a new revision name at 100 percent of traffic; every probe record
(paid case, pending approval, parked case, memory fact and, while A2A is claimed, a vendor-task wait) reads back from
the new revisions with an identical content hash, n of n; parked and waiting cases then complete, 0 resends."

A live run, in order: read the probe records (evals/release/db_reads.py probes: an execution of the migration job
as eval_ro, content hashes only); redeploy every service with deploy/cloud/redeploy.py (`services update
--revision-suffix`, counterparty, gate, desk; the same images, so the release candidate's digests stay); read the
probe records again; read the request logs of the drill window (evals/release/instances.py). The probe records are
written beforehand by the probe writer, a separate package that also reads them back through the services' own pages
after the switch (--read-back: its JSON lists each probe with the service, the time and whether its page showed the
record) and states whether the parked and waiting cases completed and how many messages were sent again
(--completion: cases with kind, probe and completed, and resends). Without those two files their criteria stay
unmeasured, so the result is incomplete, never passed.

Criteria: new_revisions (each service's journal entry passed: its new revision <service>-<suffix> is the latest
ready one and serves 100 percent), probes_equal (n of n equal hashes, db_reads.compare_probes), read_back_on_new
revisions (every probe read back through its service after the switch, its page showed the record, and the request
rows of those reads name the new revision), complete_no_resends (every parked case and vendor-task wait completed,
0 resends). The result has the form of deploy/cloud/live_record.result and goes to a new file with the project id
redacted. Without --live the plan is printed and nothing runs; a live run changes the shared deployment (three new
revisions) and is the owner's to start. This module imports no src/ module. Exit status: 0 pass, 1 fail or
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
from evals.release import db_reads, instances  # noqa: E402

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


def plan_lines(project: str, suffix: str, probes: Sequence[tuple[str, Any]]) -> list[str]:
    lines = ["# 1. read the probe records (an execution of the migration job as eval_ro):"]
    lines.append(shown(db_reads.probes_execution(project, probes)))
    lines.append("# 2. redeploy every service with an explicit revision suffix (same images):")
    lines += [shown(argv) for _service, argv in redeploy.plan(project, suffix)]
    lines.append("# 3. read the probe records again, then the request logs of the drill window:")
    lines.append(shown(db_reads.probes_execution(project, probes)))
    lines.append("# (python3 -m evals.release.instances read --from <start> --to <end>)")
    return lines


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
    parser.add_argument("--read-back", type=Path, help="the probe writer's read-back file")
    parser.add_argument("--completion", type=Path, help="the probe writer's completion file")
    args = parser.parse_args(arguments)
    try:
        names.check_project_id(args.project)
        redeploy.plan(args.project, args.suffix)
        read_back, completion = _read_json(args.read_back), _read_json(args.completion)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    if not args.live:
        print("\n".join(plan_lines(args.project, args.suffix, args.probe)))
        return 0
    if args.out is None or args.out.exists():
        parser.error("a live run needs a new --out file")
    session = live or Live(project=args.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
    session.read_number()
    started = parse_time(utc_now())
    command = db_reads.probes_execution(args.project, args.probe)
    before = db_reads.run_report(session, command, "probes", sleep=sleep)
    record = redeploy.redeploy(session.runner, args.project, args.suffix)
    after = db_reads.run_report(session, command, "probes", sleep=sleep)
    ended = parse_time(utc_now())
    rows: list[dict[str, Any]] = []
    rows_error = None
    if started is not None and ended is not None:
        entries, rows_error = session.json(
            instances.request_logs(args.project, names.SERVICES, started - LOG_MARGIN, ended + LOG_MARGIN)
        )
        rows = instances.request_rows(entries)
    criteria = judge(before, record, after, rows=rows, read_back=read_back, completion=completion)
    outcome = result(
        CHECK,
        "redeploy-drill",
        criteria,
        method="drill: probe reads, a revision-suffix redeploy of every service, probe reads and request logs",
        reads={"before": before, "after": after},
        redeploy=record,
        request_rows={"n": len(rows), "error": rows_error, "window_start": iso(started) if started else None},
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
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("the output file exists; give a new path")
    try:
        before, record, after = (_read_json(path) or {} for path in (args.before, args.redeploy, args.after))
        rows_file = _read_json(args.rows) or {}
        read_back, completion = _read_json(args.read_back), _read_json(args.completion)
    except (OSError, ValueError) as error:
        print(f"unreadable input: {type(error).__name__}", file=sys.stderr)
        return 2
    criteria = judge(
        before, record, after, rows=_entries(rows_file, "rows"), read_back=read_back, completion=completion
    )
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
