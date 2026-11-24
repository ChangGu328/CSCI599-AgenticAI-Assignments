"""Start and stop the local PostgreSQL container of the M1 spikes (ADR 0031, item 5).

Written for the coordinator, who runs it; it needs only the Python standard
library and Docker. The container runs the pinned pgvector image as
csci599-a4-m1-pg and publishes PostgreSQL on 127.0.0.1:55431 only. It uses
trust authentication, so no password exists to hand around; the port is bound
to the loopback address, the data is synthetic, and the container keeps no
volume past its life: stop removes it with its data.

usage, from assignment4/:
    python3 spikes/a2_approval_seam/pg_container.py start|status|stop [--dry-run]

start prints the export line of A2_SPIKE_DATABASE_URL once PostgreSQL answers.
--dry-run prints the Docker commands and runs nothing.
"""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

CONTAINER = "csci599-a4-m1-pg"
IMAGE = "pgvector/pgvector:pg17@sha256:b513c48566e4777cd3370451400000c78eda6a08131d68f4c31d4a76f27bd8fd"
BIND_ADDRESS = "127.0.0.1"
HOST_PORT = 55431
DATABASE = "a4_m1_spike"
DSN_ENV = "A2_SPIKE_DATABASE_URL"
DATABASE_URL = f"postgresql://postgres@{BIND_ADDRESS}:{HOST_PORT}/{DATABASE}"
READY_TIMEOUT_S = 90.0


@dataclass(frozen=True)
class Completed:
    returncode: int
    output: str


Execute = Callable[[Sequence[str]], Completed]


def run_command(command: Sequence[str]) -> Completed:
    done = subprocess.run(list(command), check=False, capture_output=True, text=True)
    return Completed(done.returncode, (done.stdout + done.stderr).strip())


def start_command() -> list[str]:
    return [
        "docker",
        "run",
        "--detach",
        "--rm",
        "--name",
        CONTAINER,
        "--publish",
        f"{BIND_ADDRESS}:{HOST_PORT}:5432",
        "--env",
        "POSTGRES_HOST_AUTH_METHOD=trust",
        "--env",
        f"POSTGRES_DB={DATABASE}",
        "--label",
        "app=csci599-a4",
        "--label",
        "purpose=m1-spike",
        IMAGE,
    ]


def ready_command() -> list[str]:
    # Over TCP inside the container: on first start the image runs a setup server on its socket only.
    return [
        "docker",
        "exec",
        CONTAINER,
        "pg_isready",
        "--host",
        "127.0.0.1",
        "--username",
        "postgres",
        "--dbname",
        DATABASE,
    ]


def status_command() -> list[str]:
    return ["docker", "ps", "--all", "--filter", f"name=^{CONTAINER}$", "--format", "{{.Names}} {{.Status}} {{.Ports}}"]


def stop_command() -> list[str]:
    return ["docker", "stop", CONTAINER]


def start(execute: Execute, sleep: Callable[[float], None], clock: Callable[[], float]) -> int:
    started = execute(start_command())
    if started.returncode != 0:
        print(f"docker run failed: {started.output}", file=sys.stderr)
        return 1
    deadline = clock() + READY_TIMEOUT_S
    while execute(ready_command()).returncode != 0:
        if clock() > deadline:
            print(f"PostgreSQL did not answer within {READY_TIMEOUT_S:.0f} s; stop the container and retry")
            return 1
        sleep(1.0)
    print(f"export {DSN_ENV}={DATABASE_URL}")
    return 0


def plan(action: str) -> list[list[str]]:
    """The commands an action runs, in order."""
    if action == "start":
        return [start_command(), ready_command()]
    return [status_command() if action == "status" else stop_command()]


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="The local PostgreSQL container of the M1 spikes.")
    parser.add_argument("action", choices=("start", "status", "stop"))
    parser.add_argument("--dry-run", action="store_true", help="print the Docker commands and run nothing")
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    execute: Execute = run_command,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    args = parse_args(argv)
    if args.dry_run:
        for command in plan(args.action):
            print(shlex.join(command))
        return 0
    try:
        if args.action == "start":
            return start(execute, sleep, clock)
        done = execute(plan(args.action)[0])
    except FileNotFoundError:
        print("docker was not found on PATH", file=sys.stderr)
        return 1
    print(done.output)
    return done.returncode


if __name__ == "__main__":
    raise SystemExit(main())
