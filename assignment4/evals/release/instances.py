"""The Cloud Run request logs of M10 with instance ids and revision names, and the T-MEM-14 judge over them.

    python3 -m evals.release.instances read --project ID --from TIME --to TIME --out FILE [--service NAME]...
    python3 -m evals.release.instances mem14 --logs FILE --redeploy FILE --recall-from TIME --recall-to TIME
        --out FILE [--recall-path PREFIX]

read takes the request log entries of the services (resource.type cloud_run_revision, log
run.googleapis.com/requests) between two UTC times with a value-free format: the time, the service, the revision,
the instance id (labels.instanceId), the method, the status and the URL, of which only the path is kept (no host, no
query). The rows go to a new file with the project id and long digit runs redacted.

mem14 judges T-MEM-14 for one full storyboard run: "3 of 3 services serve a new revision with the beat's suffix at
100 percent of traffic before the recall; the recall is served by a desk instance id first seen after the deploy; 0
requests reach an old revision of any service after the switch." Its inputs are the rows of read, the journal of
deploy/cloud/redeploy.py --record (schema a4-redeploy-record/1: per service the expected revision
<service>-<suffix>, the traffic after the update and updated_utc, the time the update returned, which is the
service's switch time) and the time window of the recall request (the demo driver's log gives it; --recall-path
narrows the desk requests of that window to those whose path starts with the prefix). An instance is first seen at
its earliest request in the rows; it is new when that request came after the redeploy started (the journal's
started_utc, or desk's switch for a journal without it) and reached the beat's desk revision, since Cloud Run routes
to a ready revision a moment before the update returns (ADR 0176). The rows must start before the deploy: the judge
requires desk requests before that start (an old instance seen), else the "first seen after" clause is unmeasured.
updated_utc has whole
seconds, so a request counts as after a switch from one second past it; an in-flight request that started before the
switch is not late.

T-DEP-07 and T-DEP-05 read the same rows (evals/release/redeploy_drill.py; the T-DEP-05 drill waits for the owner's
choice of how an instance is replaced). This module imports no src/ module and runs nothing without its read
command's own gcloud call. Exit status: 0 pass, 1 fail, 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy.cloud import names  # noqa: E402
from deploy.cloud.commands import Argv  # noqa: E402
from deploy.cloud.live_record import Criterion, Live, LiveCheckError, iso, parse_time, result, write_result  # noqa: E402
from deploy.cloud.records import CredentialShapeError, project_redactor, write_record  # noqa: E402
from deploy.cloud.runner import SubprocessRunner  # noqa: E402

CHECK_MEM14 = "T-MEM-14"
ROWS_SCHEMA = "a4-request-rows/1"
REQUEST_FORMAT = (
    "json(timestamp,resource.labels.service_name,resource.labels.revision_name,labels.instanceId,"
    "httpRequest.requestMethod,httpRequest.status,httpRequest.requestUrl)"
)
LIMIT = 5000
SWITCH_GRACE = timedelta(seconds=1)


def request_query(project: str, services: Sequence[str], start: datetime, end: datetime) -> str:
    wanted = " OR ".join(f'resource.labels.service_name="{service}"' for service in services)
    return (
        f'resource.type="cloud_run_revision" AND ({wanted}) '
        f'AND logName="projects/{project}/logs/run.googleapis.com%2Frequests" '
        f'AND timestamp>="{iso(start)}" AND timestamp<="{iso(end)}"'
    )


def request_logs(project: str, services: Sequence[str], start: datetime, end: datetime) -> Argv:
    if end <= start:
        raise ValueError("the window ends after it starts")
    unknown = sorted(set(services) - set(names.SERVICES))
    if unknown or not services:
        raise ValueError(f"not services of the deployment: {', '.join(unknown) or 'none given'}")
    return (
        "gcloud",
        "logging",
        "read",
        request_query(project, services, start, end),
        f"--project={project}",
        "--order=asc",
        f"--limit={LIMIT}",
        f"--format={REQUEST_FORMAT}",
    )


def _dig(item: Any, *keys: str) -> Any:
    for key in keys:
        item = item.get(key) if isinstance(item, Mapping) else None
    return item


def request_rows(entries: Any) -> list[dict[str, Any]]:
    """The value-free rows of request log entries, oldest first: no host, no query string."""
    rows = []
    for entry in entries if isinstance(entries, list) else []:
        moment = parse_time(_dig(entry, "timestamp"))
        if moment is None:
            continue
        url = _dig(entry, "httpRequest", "requestUrl")
        rows.append(
            {
                "time": iso(moment),
                "service": _dig(entry, "resource", "labels", "service_name"),
                "revision": _dig(entry, "resource", "labels", "revision_name"),
                "instance": _dig(entry, "labels", "instanceId"),
                "method": _dig(entry, "httpRequest", "requestMethod"),
                "status": _dig(entry, "httpRequest", "status"),
                "path": urlsplit(url).path if isinstance(url, str) else None,
            }
        )
    return sorted(rows, key=lambda row: row["time"])


def first_seen(rows: Sequence[Mapping[str, Any]]) -> dict[str, datetime]:
    """The time of each instance's earliest request in the rows."""
    seen: dict[str, datetime] = {}
    for row in rows:
        moment = parse_time(row.get("time"))
        instance = row.get("instance")
        if moment is not None and isinstance(instance, str) and instance and instance not in seen:
            seen[instance] = moment
    return seen


def first_rows(rows: Sequence[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """Each instance's earliest request row (the rows are sorted by time)."""
    found: dict[str, Mapping[str, Any]] = {}
    for row in sorted(rows, key=lambda item: str(item.get("time"))):
        instance = row.get("instance")
        if isinstance(instance, str) and instance and instance not in found and parse_time(row.get("time")):
            found[instance] = row
    return found


def switch_times(redeploy: Mapping[str, Any]) -> dict[str, datetime]:
    times: dict[str, datetime] = {}
    for entry in redeploy.get("services") or []:
        moment = parse_time(entry.get("updated_utc")) if isinstance(entry, Mapping) else None
        if moment is not None:
            times[str(entry["service"])] = moment
    return times


def late_requests(
    rows: Sequence[Mapping[str, Any]], redeploy: Mapping[str, Any], services: Sequence[str] = names.SERVICES
) -> list[dict[str, Any]]:
    """Requests that reached a revision other than the beat's after the service's switch."""
    switches = switch_times(redeploy)
    expected = {
        str(entry.get("service")): entry.get("expected_revision")
        for entry in redeploy.get("services") or []
        if isinstance(entry, Mapping)
    }
    late = []
    for row in rows:
        service = row.get("service")
        moment = parse_time(row.get("time"))
        switch = switches.get(str(service))
        if service not in services or moment is None or switch is None:
            continue
        if moment >= switch + SWITCH_GRACE and row.get("revision") != expected.get(str(service)):
            late.append(dict(row))
    return late


def judge_mem14(
    rows: Sequence[Mapping[str, Any]],
    redeploy: Mapping[str, Any],
    recall: tuple[datetime, datetime],
    recall_path: str | None = None,
) -> list[Criterion]:
    services = {str(entry.get("service")): entry for entry in redeploy.get("services") or [] if isinstance(entry, dict)}
    suffix = redeploy.get("suffix")
    switches = switch_times(redeploy)
    serving = {
        service: {
            "expected": services.get(service, {}).get("expected_revision"),
            "percent": services.get(service, {}).get("percent"),
            "switched_utc": iso(switches[service]) if service in switches else None,
            "before_recall": service in switches and switches[service] < recall[0],
        }
        for service in names.SERVICES
    }
    all_new = all(
        services.get(service, {}).get("passed") is True
        and serving[service]["expected"] == f"{service}-{suffix}"
        and serving[service]["percent"] == 100
        and serving[service]["before_recall"]
        for service in names.SERVICES
    )
    criteria = [
        Criterion(
            "new_revisions_before_recall",
            "3 of 3 services serve a new revision with the beat's suffix at 100 percent before the recall",
            all_new if redeploy.get("schema") == "a4-redeploy-record/1" else None,
            {"suffix": suffix, "services": serving},
        )
    ]
    desk_switch = switches.get(names.DESK)
    # "After the deploy" counts from the redeploy's start (the journal's started_utc; a journal without it falls back
    # to desk's switch). Cloud Run routes to a new revision once it is ready, a moment before the update command
    # returns, so an instance of the new revision can be first seen before updated_utc (ADR 0176). An instance is new
    # when its earliest request is after that start and reached the beat's desk revision.
    deploy_start = parse_time(redeploy.get("started_utc")) or desk_switch
    expected_desk = next(
        (
            str(entry.get("expected_revision"))
            for entry in redeploy.get("services") or []
            if isinstance(entry, Mapping) and entry.get("service") == names.DESK
        ),
        None,
    )
    desk_rows = [row for row in rows if row.get("service") == names.DESK]
    earliest = first_rows(desk_rows)
    recall_rows = [
        row
        for row in desk_rows
        if (moment := parse_time(row.get("time"))) is not None
        and recall[0] <= moment <= recall[1]
        and (recall_path is None or str(row.get("path") or "").startswith(recall_path))
    ]
    old_seen = deploy_start is not None and any(
        (moment := parse_time(row.get("time"))) is not None and moment < deploy_start for row in desk_rows
    )

    def new_instance(instance: str) -> bool:
        first = earliest.get(instance)
        moment = parse_time(first.get("time")) if first is not None else None
        return (
            deploy_start is not None
            and moment is not None
            and moment > deploy_start
            and first is not None
            and first.get("revision") == expected_desk
        )

    fresh = [row for row in recall_rows if new_instance(str(row.get("instance")))]
    measured = old_seen and bool(recall_rows)
    criteria.append(
        Criterion(
            "recall_on_new_instance",
            "the recall is served by a desk instance id first seen after the deploy",
            (len(fresh) == len(recall_rows)) if measured else None,
            {
                "recall_requests": len(recall_rows),
                "on_instances_first_seen_after_the_deploy": len(fresh),
                "instances": sorted({str(row.get("instance")) for row in recall_rows}),
                "desk_requests_before_the_switch": old_seen,
            },
            None if measured else "no recall request in the window, or no desk request before the switch",
        )
    )
    late = late_requests(rows, redeploy)
    criteria.append(
        Criterion(
            "no_request_to_an_old_revision",
            "0 requests reach an old revision of any service after the switch",
            not late if len(switches) == len(names.SERVICES) else None,
            {"late_requests": late[:20], "n": len(late)},
            None if len(switches) == len(names.SERVICES) else "a service has no switch time",
        )
    )
    return criteria


def _time(text: str) -> datetime:
    moment = parse_time(text)
    if moment is None:
        raise argparse.ArgumentTypeError(f"not a UTC time: {text!r}")
    return moment


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="ascii"))


def main(argv: Sequence[str] | None = None, *, live: Live | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.instances", description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    read = modes.add_parser("read", help="the request log rows of the services between two times")
    read.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored)")
    read.add_argument("--from", dest="start", type=_time, required=True)
    read.add_argument("--to", dest="end", type=_time, required=True)
    read.add_argument("--service", action="append", choices=names.SERVICES)
    read.add_argument("--out", type=Path, required=True)
    mem14 = modes.add_parser("mem14", help="judge T-MEM-14 for one full storyboard run")
    mem14.add_argument("--logs", type=Path, required=True)
    mem14.add_argument("--redeploy", type=Path, required=True)
    mem14.add_argument("--recall-from", type=_time, required=True)
    mem14.add_argument("--recall-to", type=_time, required=True)
    mem14.add_argument("--recall-path")
    mem14.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("the output file exists; give a new path")
    if args.mode == "read":
        try:
            names.check_project_id(args.project)
            command = request_logs(args.project, args.service or names.SERVICES, args.start, args.end)
        except ValueError as bad:
            parser.error(str(bad))
        session = live or Live(project=args.project, runner=SubprocessRunner(cwd=ASSIGNMENT))
        session.read_number()
        entries, read_error = session.json(command)
        rows = request_rows(entries)
        record = {
            "schema": ROWS_SCHEMA,
            "window": [iso(args.start), iso(args.end)],
            "rows": rows,
            "truncated": len(rows) >= LIMIT,
            "error": read_error,
        }
        try:
            write_result(args.out, record, session)
        except (OSError, CredentialShapeError, LiveCheckError) as failure:
            print(f"the rows could not be written: {type(failure).__name__}", file=sys.stderr)
            return 1
        print(f"{len(rows)} request rows{'' if read_error is None else ' (the read failed)'}")
        return 0 if read_error is None and not record["truncated"] else 1
    try:
        logs = _read_json(args.logs)
        redeploy = _read_json(args.redeploy)
        if not isinstance(logs, dict) or not isinstance(redeploy, dict):
            raise ValueError("an input holds no JSON object")
    except (OSError, ValueError) as error:
        print(f"unreadable input: {type(error).__name__}", file=sys.stderr)
        return 2
    criteria = judge_mem14(logs.get("rows") or [], redeploy, (args.recall_from, args.recall_to), args.recall_path)
    record = result(
        CHECK_MEM14,
        "memory-beat-redeploy",
        criteria,
        method="live check: value-free request logs and the redeploy journal of one full storyboard run",
        recall_window=[iso(args.recall_from), iso(args.recall_to)],
    )
    try:
        write_record(args.out, record, project_redactor("<no-project>", None))
    except (OSError, CredentialShapeError) as failure:
        print(f"the result could not be written: {type(failure).__name__}", file=sys.stderr)
        return 1
    print(f"{CHECK_MEM14}: {'passed' if record['passed'] else 'did not pass'}")
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
