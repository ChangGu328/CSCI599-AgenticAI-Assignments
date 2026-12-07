"""The A2A timing reader of M10 (check T-A2A-17): the durations of the exchanges desk's client captured on the
deployed release candidate, against desk's client bound and the request timeouts of desk and counterparty.

Pass condition of T-A2A-17: every captured exchange finished below desk's client bound, the bound is below the
request timeout configured on desk and on counterparty (both values recorded), and n, median and maximum are stored
with the run ids and the revisions. Zero exchanges is a failure, not a pass. The live run of the development cases on
Cloud Run belongs to the M10 live check; this module reads its rows and is tested with synthetic frames only.

    python3 -m evals.release.a2a_timing --rows FILE [--rows FILE]... --out FILE [--run-id ID]...
        (--services FILE | --live --project PROJECT_ID)

Inputs:

- rows: JSON files in the rows format of deploy/m7_live.py: rows["frames"] are telemetry.a2a_frames rows (side,
  rpc_method, run_id and payload.elapsed_ms) and rows["vendor_events"], when present, the vendor agents' events
  (kind and payload.latency_ms). The deployed rows will come from a database report job in the same shape. Each
  frame is reduced, as it is read and before anything is computed or written, to its timing fields: side,
  rpc_method, run_id and elapsed_ms; each vendor event to its kind and latency_ms. The request, the response, the
  URL, the redaction markers and every other content field are dropped there. Only client frames count (the
  exchanges desk's client captured); with --run-id only the frames of those runs count.
- desk's client bound: SEND_TIMEOUT_SECONDS of src/desk/vendors/peer.py, read with deploy/m7_live.constant (a read
  of the syntax tree, never an import).
- the request timeout and the serving revision of desk and counterparty: `gcloud run services describe
  --format=json(spec.template.spec.timeoutSeconds,status.latestReadyRevisionName)`, read live with --live (a
  value-free read: a number and a name), or from --services FILE, a JSON object from each Cloud Run service name to
  that describe output.

The figures of each run and of all runs together (n, median and maximum of the exchanges, of the SendMessage
exchanges and of the vendor agents' model calls) come from deploy/m7_live.timing over the reduced rows; its own
criteria, those of T-A2A-16, are not used here. The result has the form of deploy/cloud/live_record.result (schema
a4-live-check/1) with the bound, both timeouts, both revisions, the run ids and the figures, and the reduced exchanges
(run id, method, duration). It is written to a new file: offline with local paths and Cloud Run addresses scrubbed,
live by live_record.write_result, which also redacts the project id and number (the live read refuses to run when
the project number cannot be read).

Exit status: 0 when every criterion passed, 1 when one failed or was not measured, 2 when an input cannot be read.
Known limits: the timeout read is the service template's, which is the serving revision's when the service routes to
its latest revision (as the deploy leaves it); a frame without a numeric elapsed_ms is counted as unjudged and fails
the first criterion.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from deploy import m7_live
from deploy.cloud import commands, names
from deploy.cloud.live_record import Criterion, Live, LiveCheckError, dig, result, write_result
from deploy.cloud.records import ASSIGNMENT_DIR
from deploy.cloud.runner import SubprocessRunner
from evals.release.rc_record import file_digest, write_offline

CHECK = "T-A2A-17"
SUBCOMMAND = "timing"
BOUND_SOURCE = ("src/desk/vendors/peer.py", "SEND_TIMEOUT_SECONDS")
TIMED_SERVICES = (names.DESK, names.COUNTERPARTY)
TIMEOUT_FORMAT = "json(spec.template.spec.timeoutSeconds,status.latestReadyRevisionName)"
CLIENT = "client"


class TimingError(ValueError):
    """An input cannot be read; the message names it."""


def service_timeout(project: str, service: str) -> commands.Argv:
    """The request timeout of a service and its latest ready revision; value-free (a number and a name)."""
    return (
        "gcloud",
        "run",
        "services",
        "describe",
        service,
        f"--region={names.REGION}",
        f"--project={project}",
        f"--format={TIMEOUT_FORMAT}",
    )


def client_bound() -> float:
    """desk's client bound in seconds, read from the syntax tree of src/desk/vendors/peer.py."""
    path, name = BOUND_SOURCE
    return m7_live.constant(ASSIGNMENT_DIR / path, name)


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if number >= 0 else None


def reduce_frame(frame: Any) -> dict[str, Any]:
    """The timing fields of one frame, in the shape deploy/m7_live.timing reads; nothing else of it is kept."""
    if not isinstance(frame, Mapping):
        return {"side": None, "rpc_method": None, "run_id": None, "payload": {"elapsed_ms": None}}
    run_id = frame.get("run_id")
    method = frame.get("rpc_method")
    return {
        "side": frame.get("side") if isinstance(frame.get("side"), str) else None,
        "rpc_method": method if isinstance(method, str) else None,
        "run_id": run_id if isinstance(run_id, str) and run_id else None,
        "payload": {"elapsed_ms": _number(dig(frame, "payload", "elapsed_ms"))},
    }


def elapsed(frame: Mapping[str, Any]) -> float | None:
    value = dig(frame, "payload", "elapsed_ms")
    return float(value) if isinstance(value, int | float) else None


def reduce_event(event: Any) -> dict[str, Any] | None:
    """The kind and latency of a vendor agent's event, or None when it has no numeric latency."""
    if not isinstance(event, Mapping):
        return None
    latency = _number(dig(event, "payload", "latency_ms"))
    kind = event.get("kind")
    return {"kind": kind, "payload": {"latency_ms": latency}} if isinstance(kind, str) and latency is not None else None


def reduce_rows(rows: Any) -> dict[str, list[dict[str, Any]]]:
    """The rows with every content field dropped: frames and vendor events reduced to their timing fields. A saved read
    of evals/release/db_reads.py a2a-timing holds the rows under its "report" key; they are taken from there."""
    if isinstance(rows, Mapping) and "frames" not in rows and isinstance(rows.get("report"), Mapping):
        rows = rows["report"]
    frames = rows.get("frames") if isinstance(rows, Mapping) else None
    if not isinstance(frames, list):
        raise TimingError("the rows hold no list of frames")
    events = rows.get("vendor_events") if isinstance(rows, Mapping) else None
    reduced_events = [reduce_event(event) for event in events] if isinstance(events, list) else []
    return {
        "frames": [reduce_frame(frame) for frame in frames],
        "vendor_events": [event for event in reduced_events if event is not None],
    }


def _figures(rows: Mapping[str, Any], label: str) -> dict[str, Any]:
    """deploy/m7_live.timing over reduced rows, without its T-A2A-16 criteria."""
    measured = m7_live.timing({"frames": list(rows["frames"]), "vendor_events": list(rows["vendor_events"])}, label)
    return {key: measured[key] for key in ("run_id", "exchanges", "send_message_exchanges", "vendor_model_calls")}


def parse_services(data: Any) -> dict[str, dict[str, Any]]:
    """The request timeout (seconds) and the latest ready revision of desk and counterparty."""
    found: dict[str, dict[str, Any]] = {}
    for service in TIMED_SERVICES:
        entry = data.get(service) if isinstance(data, Mapping) else None
        timeout = _number(dig(entry, "spec", "template", "spec", "timeoutSeconds"))
        revision = dig(entry, "status", "latestReadyRevisionName")
        found[service] = {
            "timeout_seconds": timeout,
            "revision": revision if isinstance(revision, str) and revision else None,
        }
    return found


def judge(
    row_sets: Sequence[Mapping[str, Any]],
    services: Mapping[str, Mapping[str, Any]],
    *,
    bound: float,
    run_ids: Sequence[str] = (),
    sources: Sequence[Mapping[str, str]] = (),
) -> dict[str, Any]:
    """The T-A2A-17 result from reduced rows and the services' timeouts and revisions."""
    wanted = set(run_ids)
    counted: list[dict[str, Any]] = []
    dropped = {"server_frames": 0, "other_runs": 0}
    events: list[dict[str, Any]] = []
    for rows in row_sets:
        events += list(rows.get("vendor_events", []))
        for frame in rows.get("frames", []):
            if frame.get("side") != CLIENT:
                dropped["server_frames"] += 1
            elif wanted and frame.get("run_id") not in wanted:
                dropped["other_runs"] += 1
            else:
                counted.append(frame)
    timed = [frame for frame in counted if elapsed(frame) is not None]
    unjudged = len(counted) - len(timed)
    without_run = sum(1 for frame in timed if frame["run_id"] is None)
    found_runs = sorted({frame["run_id"] for frame in timed if frame["run_id"] is not None})
    bound_ms = bound * 1000
    at_or_above = [frame for frame in timed if (elapsed(frame) or 0.0) >= bound_ms]
    overall = _figures({"frames": timed, "vendor_events": events}, ",".join(found_runs) or "none")
    runs = [
        _figures({"frames": [frame for frame in timed if frame["run_id"] == run], "vendor_events": []}, run)
        for run in found_runs
    ]
    exchanges = overall["exchanges"]
    timeouts = {service: services.get(service, {}).get("timeout_seconds") for service in TIMED_SERVICES}
    revisions = {service: services.get(service, {}).get("revision") for service in TIMED_SERVICES}
    criteria = [
        Criterion(
            "exchanges-below-bound",
            "every captured exchange finished below desk's client bound",
            bool(timed) and not at_or_above and unjudged == 0,
            {
                "client_bound_seconds": bound,
                "n": len(timed),
                "max_ms": exchanges.get("max_ms"),
                "at_or_above_bound": len(at_or_above),
                "without_a_duration": unjudged,
            },
            note=None if timed else "no exchange was captured: zero exchanges is a failure",
        ),
        Criterion(
            "bound-below-timeouts",
            "the bound is below the request timeout configured on desk and on counterparty (both values recorded)",
            None
            if any(value is None for value in timeouts.values())
            else all(bound < float(value) for value in timeouts.values() if value is not None),
            {"client_bound_seconds": bound, "request_timeout_seconds": timeouts},
        ),
        Criterion(
            "figures-stored",
            "n, median and maximum are stored with the run ids and the revisions",
            bool(timed)
            and without_run == 0
            and bool(found_runs)
            and all(isinstance(value, str) and value for value in revisions.values()),
            {
                "n": exchanges.get("n"),
                "median_ms": exchanges.get("median_ms"),
                "max_ms": exchanges.get("max_ms"),
                "run_ids": found_runs,
                "exchanges_without_a_run_id": without_run,
                "revisions": revisions,
            },
        ),
    ]
    return result(
        CHECK,
        SUBCOMMAND,
        criteria,
        client_bound_seconds=bound,
        client_bound_source=f"{BOUND_SOURCE[0]} {BOUND_SOURCE[1]}",
        request_timeout_seconds=timeouts,
        revisions=revisions,
        run_ids=found_runs,
        overall=overall,
        runs=runs,
        exchanges=[
            {"run_id": frame["run_id"], "rpc_method": frame["rpc_method"], "elapsed_ms": elapsed(frame)}
            for frame in timed
        ],
        dropped=dropped,
        sources=[dict(source) for source in sources],
    )


def read_services(live: Live) -> dict[str, Any]:
    """The describe output of desk and counterparty (timeout and revision only)."""
    found: dict[str, Any] = {}
    for service in TIMED_SERVICES:
        data, _ = live.json(service_timeout(live.project, service))
        found[service] = data
    return found


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise TimingError(f"{path.name} cannot be read as JSON: {type(error).__name__}") from None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.a2a_timing", description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=Path, action="append", required=True, help="a rows file; repeatable")
    parser.add_argument("--run-id", action="append", default=[], help="count only these runs; repeatable")
    parser.add_argument("--services", type=Path, help="the describe output of desk and counterparty, read earlier")
    parser.add_argument("--live", action="store_true", help="read the timeouts and revisions now (value-free)")
    parser.add_argument("--project", help="the project id, with --live only")
    parser.add_argument("--out", type=Path, required=True, help="the result, a new JSON file")
    arguments = parser.parse_args(argv)
    if arguments.out.exists():
        print(f"{arguments.out.name} exists; the result is a new file", file=sys.stderr)
        return 2
    try:
        row_sets = [reduce_rows(load_json(path)) for path in arguments.rows]
        sources = [file_digest(path) for path in arguments.rows]
        bound = client_bound()
        if arguments.live:
            if not arguments.project:
                raise TimingError("--live needs --project PROJECT_ID")
            live = Live(names.check_project_id(arguments.project), SubprocessRunner(ASSIGNMENT_DIR))
            if live.read_number() is None:
                raise TimingError("the project number could not be read; nothing was read or written")
            record = judge(
                row_sets, parse_services(read_services(live)), bound=bound, run_ids=arguments.run_id, sources=sources
            )
            record["reads"] = live.reads
            write_result(arguments.out, record, live)
        else:
            if arguments.services is None:
                raise TimingError("give --services FILE, or --live --project PROJECT_ID")
            services = parse_services(load_json(arguments.services))
            record = judge(row_sets, services, bound=bound, run_ids=arguments.run_id, sources=sources)
            write_offline(arguments.out, record)
    except (LiveCheckError, ValueError, OSError, m7_live.LiveRunError) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(f"{'passed' if record['passed'] else 'not passed'}: wrote {arguments.out.name}")
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
