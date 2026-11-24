"""One worker process of the crash trials of spike A-2.

The runner starts one worker per step of a trial and kills it with SIGKILL when
it reports the crash point given with --crash-at. Every line the worker writes
to standard output is one JSON object: a node entry, the crash point, or the
result of its command. The connection string comes only from the environment
variable A2_SPIKE_DATABASE_URL, never from the command line.

Commands:
  start    desk starts the case and runs it up to its interrupt
  recover  desk continues a run that a kill stopped (the restart of desk)
  inspect  reads the pending interrupt of the case back from the checkpointer
  decide   gate decides the request: one approval in one transaction
  deliver  gate's relay delivers the undelivered resumes of the case
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, NoReturn, TextIO

import pg_store
from langgraph.checkpoint.postgres import PostgresSaver
from seam import CrashHook, CrashPoint, Desk, NodeEntry, Phase, build_desk, deliver_resumes, submit_decision

DSN_ENV = "A2_SPIKE_DATABASE_URL"
EXIT_NO_DSN = 2
EXIT_NOT_KILLED = 3
CASE_COMMANDS = ("start", "recover", "inspect", "deliver")


def emit(event: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(event, sort_keys=True) + "\n")
    sys.stdout.flush()


@dataclass
class JsonLineTracer:
    """Writes each node entry to standard output at once, so that the entry outlives a kill."""

    phase: Phase = Phase.START

    def node_entered(self, node: str, case_id: str) -> None:
        emit({"event": "node", **NodeEntry(node, case_id, self.phase, os.getpid()).as_dict()})


@dataclass(frozen=True)
class StopAtCrashPoint:
    """Reports its crash point on standard output and waits there for the runner's SIGKILL."""

    point: CrashPoint | None
    stdin: TextIO
    exit_process: Callable[[int], NoReturn] = os._exit

    def reached(self, point: CrashPoint) -> None:
        if point != self.point:
            return
        emit({"event": "crash_point", "point": point.value, "pid": os.getpid()})
        # The runner never writes to standard input, so this read ends only if the runner went away.
        self.stdin.read()
        self.exit_process(EXIT_NOT_KILLED)


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="One step of a spike A-2 crash trial.")
    parser.add_argument("--schema", required=True, help="the run schema that the runner created")
    parser.add_argument("--crash-at", choices=[point.value for point in CrashPoint], help="where to wait for SIGKILL")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in CASE_COMMANDS:
        commands.add_parser(name).add_argument("--case", required=True)
    decide = commands.add_parser("decide")
    decide.add_argument("--request", required=True)
    decide.add_argument("--packet-hash", required=True)
    return parser.parse_args(argv)


def run_command(args: argparse.Namespace, desk: Desk, crash: CrashHook) -> dict[str, Any]:
    if args.command == "decide":
        return asdict(submit_decision(desk.store, crash, args.request, args.packet_hash))
    case_id: str = args.case
    if args.command == "start":
        desk.start(case_id)
        return {"pending": desk.pending_interrupts(case_id)}
    if args.command == "recover":
        return {"action": desk.recover(case_id), "pending": desk.pending_interrupts(case_id)}
    if args.command == "inspect":
        return {"pending": desk.pending_interrupts(case_id), "next": desk.next_nodes(case_id)}
    delivered = deliver_resumes(desk.store, desk, crash, case_id)
    return {"delivered": [asdict(row) for row in delivered]}


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] = os.environ) -> int:
    args = parse_args(argv)
    dsn = environ.get(DSN_ENV, "")
    if not dsn:
        print(f"worker: set {DSN_ENV} to the database connection string", file=sys.stderr)
        return EXIT_NO_DSN
    crash = StopAtCrashPoint(None if args.crash_at is None else CrashPoint(args.crash_at), sys.stdin)
    with pg_store.connect(dsn, args.schema) as store_conn, pg_store.connect(dsn, args.schema) as saver_conn:
        desk = build_desk(pg_store.PgSeamStore(store_conn), JsonLineTracer(), crash, PostgresSaver(saver_conn))
        emit({"event": "result", "command": args.command, **run_command(args, desk, crash)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
