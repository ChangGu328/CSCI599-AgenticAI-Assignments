"""The probe clients of spikes A-4, A-1 and A-8: one subcommand per spike, one JSON file per run.

Dry run is the default and prints what a live run does. A live run always writes its record to the
path given by --out, which must not exist yet, with the project id, the project number, the service
URLs and any personal account replaced by placeholders and local paths made relative. A record is
complete only when the probe reached its end; one that stopped early, also before its first call or
by an interruption, is marked incomplete and names the reason, and keeps what was measured before.
Exit status: 0 when the gate passed, 3 when it did not, 1 when the probe could not finish.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx

from . import names
from .a2a_link import probe as a2a_probe
from .db_roles import probe as db_probe
from .edge_identity import probe as edge_probe
from .evidence import CredentialShapeError, utc_now, write_result
from .probing import Identity, ProbeContext, gate, new_record, open_context
from .runner import Runner, SubprocessRunner

SPIKE_IDS = {"a4": ("A-4", db_probe.CHECK_IDS), "a1": ("A-1", a2a_probe.CHECK_IDS), "a8": ("A-8", edge_probe.CHECK_IDS)}
# The reason a probe gives for stopping early is kept to this many characters, after redaction.
ERROR_TEXT_LIMIT = 500


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Probe clients of spikes A-4, A-1 and A-8. Dry run unless --live.")
    spikes = parser.add_subparsers(dest="spike", required=True)
    helps = {
        "a4": "spike A-4: database roles, connection budget, cold start (check T-DEP-01)",
        "a1": "spike A-1: a2a-sdk 1.3.1 between the two services (check T-GATE-10)",
        "a8": "spike A-8: identity tokens on the three edges of ADR 0014 (check T-GATE-31)",
    }
    for name, help_text in helps.items():
        command = spikes.add_parser(name, help=help_text)
        command.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored in a file)")
        command.add_argument("--out", required=True, type=Path, help="new JSON file for the result")
        command.add_argument("--live", action="store_true", help="act; without it the plan is only printed")
    spikes.choices["a4"].add_argument(
        "--idle-minutes", type=float, default=0.0, help="wait this long before the cold-start samples"
    )
    spikes.choices["a1"].add_argument("--round-trips", type=int, default=a2a_probe.ROUND_TRIPS)
    spikes.choices["a8"].add_argument(
        "--calls",
        type=int,
        default=edge_probe.CALLS,
        help=f"calls per edge and mode, at least {edge_probe.CALLS} (T-GATE-31); every call must behave",
    )
    return parser


def _plan(args: argparse.Namespace) -> list[str]:
    if args.spike == "a4":
        return db_probe.plan(args.project)
    if args.spike == "a1":
        return a2a_probe.plan(args.project, args.round_trips)
    return edge_probe.plan(args.project, args.calls)


def _runner_for(args: argparse.Namespace) -> Callable[[ProbeContext, dict[str, Any]], None]:
    if args.spike == "a4":
        return lambda ctx, record: db_probe.run(ctx, record, idle_minutes=args.idle_minutes)
    if args.spike == "a1":
        return lambda ctx, record: a2a_probe.run(ctx, record, round_trips=args.round_trips)
    return lambda ctx, record: edge_probe.run(ctx, record, calls=args.calls)


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner | None = None,
    http_factory: Callable[[], httpx.Client] = httpx.Client,
) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        names.check_project_id(args.project)
    except ValueError as error:
        parser.error(str(error))
    if args.spike == "a8" and args.calls < edge_probe.CALLS:
        parser.error(f"--calls must be at least {edge_probe.CALLS}: T-GATE-31 counts 10 of 10 per edge and mode")
    if args.out.exists():
        parser.error("the result file exists; give a new path")
    if not args.live:
        print(f"Dry run of the {args.spike} probe: nothing below is run. Add --live to act.")
        for line in _plan(args):
            print(line)
        return 0
    spike, check_ids = SPIKE_IDS[args.spike]
    record = new_record(spike, check_ids)
    identity = Identity(args.project)
    reached_end = False
    try:
        with http_factory() as http:
            ctx = open_context(args.project, runner or SubprocessRunner(), http, identity=identity)
            _runner_for(args)(ctx, record)
        reached_end = True
    except Exception as error:  # keep what was measured, and say why the probe stopped
        # Redacted before it is cut, so that an identifier across the cut is replaced whole.
        record["error"] = identity.redactor().excerpt(f"{type(error).__name__}: {error}", ERROR_TEXT_LIMIT)
    finally:  # also on an interruption, which then propagates once the record is written
        record["complete"] = reached_end
        if not reached_end:
            record.setdefault("error", "the probe was interrupted before its end")
            record.setdefault("gate", gate([]))
            record.setdefault("finished_at_utc", utc_now())
        try:
            write_result(args.out, record, identity.redactor())
            written = True
        except (CredentialShapeError, OSError) as error:
            print(f"not written: {type(error).__name__}: {error}", file=sys.stderr)
            written = False
    for condition in record["gate"]["conditions"]:
        print(f"{'PASS' if condition['passed'] else 'FAIL'} {condition['name']}")
    if not reached_end:
        print(f"stopped: {record['error']}", file=sys.stderr)
        return 1
    if not written:
        return 1
    return 0 if record["gate"]["passed"] else 3
