"""Redeploys the Cloud Run services with an explicit revision suffix (M10; prepares checks T-DEP-07 and T-MEM-14).

    python -m deploy.cloud.redeploy --project ID --suffix SUFFIX [--service NAME]... [--live] [--record FILE]

Each named service (default: all three, counterparty first, then gate, then desk, so that desk's new instances meet
peers that already run their new revisions) gets one new revision named <service>-<suffix> from the image and the
configuration that it serves (`gcloud run services update <service> --revision-suffix=<suffix>`, built by
deploy/cloud/commands.py redeploy_service). No image is built, so the image digests of the release candidate stay
those of its record; nothing else of the configuration changes. Before and after each update the traffic of the
service is read with a value-free format (the revision names and percentages; the URLs of tags are dropped before
anything is kept), and a service passes when its new revision is the latest ready one and serves 100 percent of its
traffic; the time each update returned (updated_utc) is the service's switch time for the request-log readers. The
first update that fails stops the run; the services after it are listed as not run.

Dry run is the default and prints every command; --live acts. A live run changes the shared deployment and is the
owner's to start after the cost rule (a new revision costs nothing beyond Cloud Run's per-request billing). With
--record a live run writes its journal, schema a4-redeploy-record/1, to a new file with the project id and every run
of 10 or more digits redacted. Exit status: 0 when every service passed (or a dry run printed its commands), 1 when
one did not, 2 for wrong arguments.

The drills that use this redeploy (probe records written before and read back after, request logs with instance ids,
T-DEP-07 and T-MEM-14) live under evals/release/, outside src/, db/ and deploy/; this module is the deploy mechanics
only and is final before the release-candidate tag. It has not been run against the cloud yet.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from deploy import build_context

from . import commands, names
from .commands import Argv
from .live_kill import TRAFFIC_FORMAT, parse_traffic
from .records import CredentialShapeError, project_redactor, utc_now, write_record
from .runner import Runner, SubprocessRunner, shown

SCHEMA = "a4-redeploy-record/1"
ORDER = (names.COUNTERPARTY, names.GATE, names.DESK)
KEPT_TRAFFIC_FIELDS = ("revisionName", "percent", "tag", "latestRevision")


def describe_traffic(project: str, service: str) -> Argv:
    return (
        "gcloud",
        "run",
        "services",
        "describe",
        service,
        f"--region={names.REGION}",
        f"--project={project}",
        f"--format={TRAFFIC_FORMAT}",
    )


def ordered(services: Sequence[str]) -> list[str]:
    """The named services in the redeploy order, each once; ValueError for a name that is not a service."""
    unknown = sorted(set(services) - set(ORDER))
    if unknown:
        raise ValueError(f"not a service of the deployment: {', '.join(unknown)}")
    return [service for service in ORDER if service in set(services)]


def plan(project: str, suffix: str, services: Sequence[str] = ORDER) -> list[tuple[str, Argv]]:
    """The update of each service, in order; ValueError when the suffix gives an invalid revision name."""
    return [(service, commands.redeploy_service(project, service, suffix)) for service in ordered(services)]


def traffic_view(data: Any) -> dict[str, Any]:
    """The value-free part of a traffic description: revision names and percentages, never a URL."""
    traffic = parse_traffic(data)
    return {
        "entries": [{name: entry[name] for name in KEPT_TRAFFIC_FIELDS if name in entry} for entry in traffic.entries],
        "latest_created": traffic.latest_created,
        "latest_ready": traffic.latest_ready,
        "serving": traffic.serving(),
    }


def read_traffic(runner: Runner, project: str, service: str) -> tuple[dict[str, Any] | None, str | None]:
    outcome = runner.run(describe_traffic(project, service))
    if not outcome.ok:
        return None, f"describe exited {outcome.returncode}"
    try:
        return traffic_view(json.loads(outcome.stdout or "null")), None
    except ValueError:
        return None, "describe printed no JSON"


def judge(service: str, suffix: str, after: dict[str, Any] | None) -> dict[str, Any]:
    expected = commands.revision_name(service, suffix)
    if after is None:
        return {"expected_revision": expected, "passed": False, "reason": "the traffic after the update is unknown"}
    percent = sum(int(e.get("percent") or 0) for e in after["entries"] if e.get("revisionName") == expected)
    routes_latest = any(e.get("latestRevision") is True and e.get("percent") == 100 for e in after["entries"])
    if routes_latest and after["latest_ready"] == expected:
        percent = 100
    passed = after["latest_ready"] == expected and after["serving"] == expected and percent == 100
    return {"expected_revision": expected, "percent": percent, "passed": passed}


def redeploy(runner: Runner, project: str, suffix: str, services: Sequence[str] = ORDER) -> dict[str, Any]:
    """Updates each service in order and judges its traffic; stops at the first update that fails."""
    steps = plan(project, suffix, services)
    results: list[dict[str, Any]] = []
    stopped = False
    for service, argv in steps:
        if stopped:
            results.append({"service": service, "passed": False, "reason": "not run: an earlier update failed"})
            continue
        before, before_error = read_traffic(runner, project, service)
        outcome = runner.run(argv)
        entry: dict[str, Any] = {"service": service, "command": shown(argv), "before": before}
        if before_error:
            entry["before_error"] = before_error
        if not outcome.ok:
            entry.update(passed=False, reason=f"the update exited {outcome.returncode}")
            results.append(entry)
            stopped = True
            continue
        entry["updated_utc"] = utc_now()  # the switch: requests to the old revision after it count as late
        after, after_error = read_traffic(runner, project, service)
        entry["after"] = after
        if after_error:
            entry["after_error"] = after_error
        entry.update(judge(service, suffix, after))
        results.append(entry)
    return {
        "schema": SCHEMA,
        "suffix": suffix,
        "services": results,
        "passed": bool(results) and all(entry.get("passed") is True for entry in results),
    }


def main(argv: Sequence[str] | None = None, *, runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(description="Redeploy Cloud Run services with an explicit revision suffix.")
    parser.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored in a file)")
    parser.add_argument("--suffix", required=True, help="the revision suffix: lowercase letters, digits, hyphens")
    parser.add_argument("--service", action="append", choices=ORDER, help="a service to redeploy (default: all)")
    parser.add_argument("--live", action="store_true", help="act; without it the commands are only printed")
    parser.add_argument("--record", type=Path, help="write the journal of a live run to this new JSON file")
    args = parser.parse_args(argv)
    try:
        names.check_project_id(args.project)
        steps = plan(args.project, args.suffix, args.service or ORDER)
    except ValueError as error:
        parser.error(str(error))
    if args.record is not None and not args.live:
        parser.error("--record belongs to --live")
    if args.record is not None and args.record.exists():
        parser.error("the record file exists; give a new path")
    if not args.live:
        for _service, command in steps:
            print(shown(command))
        return 0
    active = runner or SubprocessRunner(cwd=build_context.ASSIGNMENT_DIR)
    started = utc_now()
    record = redeploy(active, args.project, args.suffix, args.service or ORDER)
    record.update(started_utc=started, finished_utc=utc_now())
    print(f"redeploy {'passed' if record['passed'] else 'did not pass'} for suffix {args.suffix}")
    if args.record is not None:
        try:
            write_record(args.record, record, project_redactor(args.project, None))
        except (OSError, CredentialShapeError) as error:
            print(f"the record could not be written: {type(error).__name__}", file=sys.stderr)
            return 1
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
