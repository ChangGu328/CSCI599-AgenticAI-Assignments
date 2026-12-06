"""The restart drill of T-DEP-06 on the session's Docker Compose stack: long-term state read back after each restart.

Prepares check T-DEP-06: "After each of 5 steps (3 app containers, database, whole stack) every probe record (paid
case, pending approval, parked case, memory fact and, while A2A is claimed, a vendor-task wait) reads back with an
equal content hash, n of n; the named volume keeps its creation time; parked and waiting cases complete, 0
resends." The drill on the release-candidate images has not been run yet; the probe writer and reader are another
package, injected here.

    python -m evals.release.restart_drill --out FILE --probe-module MODULE [--a2a-claimed]
        [--model-key-file PATH] [--timeout-seconds 300]

Steps, in order, each followed by a wait until desk, gate, counterparty and db report healthy (Docker's health
status; running for a container without a health check): `docker compose restart desk`, then gate, counterparty
and db, then `docker compose down` WITHOUT -v and the stack brought up again with `python -m deploy.compose_up
--eval` (the command deploy/m8_live.py uses, which sets the image digests the status pages show). The compose
arguments are those of deploy/m8_live.py (project from A4_COMPOSE_PROJECT through deploy/stackenv.py, the files
compose.yaml and compose.eval.yaml, the services desk, gate, counterparty and db) and the volume is read as
m8_live reads it: `docker volume inspect --format "{{.Name}} {{.CreatedAt}}" <project>_db-data`. No command that
removes a volume is ever run: a guard refuses `down -v`, `down --volumes`, `rm -v` and `docker volume rm|prune`
before the runner sees them.

Before the first step the probe reader gives the records (kind, probe id, content hash) and the volume is read;
after each step both are read again and compared: every record of the first read must come back with an equal hash.
At the end the completion reader states whether each parked case and each vendor-task wait completed and how many
messages were sent again. The probe module exposes `read_probes(env)` (a list of objects with kind, probe and
sha256) and `completion(env)` (an object with cases, each with kind, probe and completed, and resends); the probe
package evals/release/probes.py implements it (its env names the probe file in A4_PROBE_FILE), with the kind names
of deploy/db_report.py PROBE_TABLES.

The report (schema a4-restart-drill/1) holds the steps with their commands (absolute paths shown by name, the key
file as [path]), exit statuses, health, probe comparison and volume, and the criteria; it is written to a new file.
The default Compose project csci599-a4 is refused by main(). The command runner is injected, so the tests run no
Docker. This module imports no src/ module. Exit status: 0 pass, 1 fail, 2 bad input or refused.
"""

from __future__ import annotations

import argparse
import datetime as dt
import importlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import m8_live, stackenv  # noqa: E402
from deploy.cloud import records  # noqa: E402
from evals.release import demo_reset  # noqa: E402

SCHEMA = "a4-restart-drill/1"
SERVICES = m8_live.SERVICES  # desk, gate, counterparty, db: the four containers restarted in turn
APP_SERVICES = tuple(service for service in SERVICES if service != "db")
FILES = tuple(m8_live.FILES[1::2])  # deploy/compose/compose.yaml and compose.eval.yaml
VOLUME = "db-data"
VOLUME_FORMAT = "{{.Name}} {{.CreatedAt}}"
HEALTH_FORMAT = "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}"
HEALTHY = frozenset({"healthy"})
NO_HEALTH_CHECK = "running"
PROBE_KINDS = ("paid_case", "pending_approval", "parked_case", "memory_fact")
A2A_PROBE_KIND = "vendor_wait"  # the kind names of deploy/db_report.py PROBE_TABLES
COMPLETING_KINDS = ("parked_case", A2A_PROBE_KIND)
DEFAULT_TIMEOUT = 300.0
POLL_SECONDS = 2.0
COMMAND_TIMEOUT = 1800.0
TAIL = 300

Argv = tuple[str, ...]
# argv -> (exit status, standard output); the runner holds the environment and the working directory.
Runner = Callable[[Sequence[str]], tuple[int, str]]
ProbeReader = Callable[[], Sequence[Mapping[str, Any]]]
CompletionReader = Callable[[], Mapping[str, Any]]


class DrillError(RuntimeError):
    """The drill cannot go on, or a command would remove a volume; the message holds no secret."""


def removes_volumes(arguments: Sequence[str]) -> bool:
    """Whether a command would remove a volume: compose down or rm with -v/--volumes, or docker volume rm/prune."""
    items = list(arguments)
    if "compose" in items:
        verbs = [item for item in items if item in {"down", "rm"}]
        if verbs:
            after = items[items.index(verbs[0]) + 1 :]
            return any(item in {"-v", "--volumes"} or item.startswith("--volumes=") for item in after) or any(
                item.startswith("-") and not item.startswith("--") and "v" in item[1:] for item in after
            )
    return len(items) >= 3 and items[1] == "volume" and items[2] in {"rm", "remove", "prune"}


def guarded(run: Runner) -> tuple[Runner, list[list[str]]]:
    """The runner behind the volume guard, and the list of every command it ran (as shown in the report)."""
    issued: list[list[str]] = []

    def call(arguments: Sequence[str]) -> tuple[int, str]:
        if removes_volumes(arguments):
            raise DrillError("refused: a drill command would remove a volume")
        issued.append(demo_reset.shown_argv(arguments))
        return run(arguments)

    return call, issued


def subprocess_runner(env: Mapping[str, str]) -> Runner:
    """Commands in the assignment directory with this environment; standard error is kept short and not printed."""

    def run(arguments: Sequence[str]) -> tuple[int, str]:
        try:
            done = subprocess.run(
                list(arguments),
                cwd=ASSIGNMENT,
                env=dict(env),
                capture_output=True,
                text=True,
                check=False,
                timeout=COMMAND_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            return 124, ""
        except OSError:
            return 127, ""
        return done.returncode, done.stdout

    return run


@dataclass(frozen=True)
class Step:
    name: str
    commands: tuple[Argv, ...]


def up_command(model_key_file: str | None = None) -> Argv:
    """The stack brought up again as deploy/m8_live.py does: compose_up with the evaluation file."""
    command: Argv = (sys.executable, "-m", "deploy.compose_up", "--eval")
    return (*command, "--model-key-file", model_key_file) if model_key_file else command


def steps(project: str, files: Sequence[str] = FILES, up: Argv | None = None) -> list[Step]:
    """The five steps of T-DEP-06: each container restarted in turn, then down (volumes kept) and up."""
    plan = [
        Step(f"restart {service}", (demo_reset.compose_argv(project, files, "restart", service),))
        for service in SERVICES
    ]
    plan.append(
        Step(
            "down without removing volumes, then up",
            (demo_reset.compose_argv(project, files, "down"), up or up_command()),
        )
    )
    return plan


def volume_argv(project: str) -> Argv:
    return ("docker", "volume", "inspect", "--format", VOLUME_FORMAT, f"{project}_{VOLUME}")


def health_argv(container: str) -> Argv:
    return ("docker", "inspect", "--format", HEALTH_FORMAT, container)


def read_volume(run: Runner, project: str) -> str | None:
    status, output = run(volume_argv(project))
    text = output.strip()
    return text if status == 0 and text else None


def wait_healthy(
    run: Runner,
    env: Mapping[str, str],
    *,
    timeout: float,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
) -> dict[str, str | None]:
    """Polls the four containers until each is healthy (or running, without a health check) or the time is up."""
    deadline = monotonic() + timeout
    state: dict[str, str | None] = {}
    while True:
        for service in SERVICES:
            if state.get(service) in HEALTHY:
                continue
            status, output = run(health_argv(stackenv.container(env, service)))
            state[service] = output.strip() if status == 0 else None
        if all(healthy(value) for value in state.values()) or monotonic() >= deadline:
            return state
        sleep(POLL_SECONDS)


def healthy(value: str | None) -> bool:
    return value in HEALTHY or value == NO_HEALTH_CHECK


def probe_index(records_read: Sequence[Mapping[str, Any]]) -> dict[tuple[str, str], str]:
    """(kind, probe) -> content hash; a malformed or repeated record is an error."""
    index: dict[tuple[str, str], str] = {}
    for record in records_read:
        kind, probe, digest = record.get("kind"), record.get("probe"), record.get("sha256")
        if not all(isinstance(item, str) and item for item in (kind, probe, digest)):
            raise DrillError("a probe record names its kind, its probe and its sha256")
        key = (str(kind), str(probe))
        if key in index:
            raise DrillError(f"the probe {kind}/{probe} is read twice")
        index[key] = str(digest)
    return index


def compare_probes(before: Mapping[tuple[str, str], str], after: Mapping[tuple[str, str], str]) -> dict[str, Any]:
    equal = [key for key, digest in before.items() if after.get(key) == digest]
    changed = [key for key in before if key in after and after[key] != before[key]]
    missing = [key for key in before if key not in after]
    return {
        "n": len(before),
        "equal": len(equal),
        "changed": [{"kind": kind, "probe": probe} for kind, probe in changed],
        "missing": [{"kind": kind, "probe": probe} for kind, probe in missing],
        "all_equal": bool(before) and len(equal) == len(before),
    }


def utc_text() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def drill(
    run: Runner,
    env: Mapping[str, str],
    read_probes: ProbeReader,
    completion: CompletionReader,
    *,
    a2a_claimed: bool,
    files: Sequence[str] = FILES,
    up: Argv | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    clock: Callable[[], str] = utc_text,
) -> dict[str, Any]:
    """The five steps with their reads; a step whose command fails or whose containers stay unhealthy stops the drill
    (the later steps are recorded as not run)."""
    project = stackenv.project(env)
    call, issued = guarded(run)
    started = clock()
    before = probe_index(read_probes())
    volume_before = read_volume(call, project)
    required = (*PROBE_KINDS, A2A_PROBE_KIND) if a2a_claimed else PROBE_KINDS
    kinds = {kind: sum(1 for key in before if key[0] == kind) for kind in required}
    results: list[dict[str, Any]] = []
    stopped = False
    for step in steps(project, files, up):
        if stopped:
            results.append({"step": step.name, "ran": False, "pass": False})
            continue
        statuses = []
        for command in step.commands:
            status, _ = call(command)
            statuses.append(status)
            if status != 0:
                break
        commands_ok = len(statuses) == len(step.commands) and all(status == 0 for status in statuses)
        health = wait_healthy(call, env, timeout=timeout, sleep=sleep, monotonic=monotonic) if commands_ok else {}
        all_healthy = commands_ok and bool(health) and all(healthy(value) for value in health.values())
        comparison: dict[str, Any] | None = None
        read_error: str | None = None
        if all_healthy:
            try:
                comparison = compare_probes(before, probe_index(read_probes()))
            except Exception as error:
                read_error = f"{type(error).__name__}: {str(error)[:TAIL]}"
        volume = read_volume(call, project)
        kept = volume_before is not None and volume == volume_before
        passed = all_healthy and comparison is not None and comparison["all_equal"] and kept
        results.append(
            {
                "step": step.name,
                "ran": True,
                "commands": [demo_reset.shown_argv(command) for command in step.commands],
                "exit_statuses": statuses,
                "health": health,
                "probes": comparison,
                "probe_read_error": read_error,
                "volume": volume,
                "volume_kept": kept,
                "pass": passed,
            }
        )
        if not all_healthy:
            stopped = True
    done: Mapping[str, Any] | None = None
    completion_error: str | None = None
    try:
        done = completion()
    except Exception as error:
        completion_error = f"{type(error).__name__}: {str(error)[:TAIL]}"
    cases = [case for case in (done or {}).get("cases") or [] if isinstance(case, Mapping)]
    completed = {(str(case.get("kind")), str(case.get("probe"))) for case in cases if case.get("completed") is True}
    waiting = [key for key in before if key[0] in COMPLETING_KINDS and (a2a_claimed or key[0] != A2A_PROBE_KIND)]
    resends = (done or {}).get("resends")
    criteria = [
        m8_live.criterion(
            "the probe records hold every kind: " + ", ".join(required),
            all(count > 0 for count in kinds.values()),
            kinds=kinds,
        ),
        m8_live.criterion(
            "after each of the 5 steps every probe record reads back with an equal content hash, n of n",
            len(results) == len(SERVICES) + 1
            and all(result.get("probes") and result["probes"]["all_equal"] for result in results),
            per_step=[
                {"step": result["step"], "equal": (result.get("probes") or {}).get("equal"), "n": len(before)}
                for result in results
            ],
        ),
        m8_live.criterion(
            "the named volume keeps its creation time after each step",
            volume_before is not None and all(result.get("volume_kept") for result in results),
            volume=volume_before,
        ),
        m8_live.criterion(
            "every step's commands succeeded and the four containers were healthy after it",
            all(result.get("ran") and result.get("health") for result in results)
            and all(healthy(value) for result in results for value in (result.get("health") or {}).values()),
        ),
        m8_live.criterion(
            "parked and waiting cases complete, 0 resends",
            bool(waiting) and all(key in completed for key in waiting) and resends == 0,
            waiting=len(waiting),
            completed=sum(1 for key in waiting if key in completed),
            resends=resends,
        ),
        m8_live.criterion(
            "no command removed a volume", not any(removes_volumes(command) for command in issued), commands=issued
        ),
    ]
    return {
        "schema": SCHEMA,
        "check": "T-DEP-06",
        "project": project,
        "compose_files": list(files),
        "a2a_claimed": a2a_claimed,
        "started_at_utc": started,
        "finished_at_utc": clock(),
        "before": {"probes": len(before), "kinds": kinds, "volume": volume_before},
        "steps": results,
        "completion": {"cases": len(cases), "resends": resends, "error": completion_error},
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
    }


def main(argv: Sequence[str] | None = None, runner: Callable[[Mapping[str, str]], Runner] = subprocess_runner) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--probe-module", required=True, help="exposes read_probes(env) and completion(env)")
    parser.add_argument("--a2a-claimed", action="store_true", help="the A2A feature is claimed: add the vendor wait")
    parser.add_argument("--model-key-file", help="passed to deploy.compose_up when the stack comes up again")
    parser.add_argument("--timeout-seconds", type=float, default=DEFAULT_TIMEOUT)
    arguments = parser.parse_args(argv)
    env = dict(os.environ)
    try:
        if arguments.out.exists():
            raise DrillError(f"{arguments.out.name} exists; the report is a new file")
        demo_reset.refuse_default_project(env)
        module = importlib.import_module(arguments.probe_module)
        report = drill(
            runner(env),
            env,
            lambda: module.read_probes(env),
            lambda: module.completion(env),
            a2a_claimed=arguments.a2a_claimed,
            up=up_command(arguments.model_key_file),
            timeout=arguments.timeout_seconds,
        )
    except (DrillError, demo_reset.ResetError, ValueError, ImportError, OSError) as error:
        print(f"restart_drill: {error}", file=sys.stderr)
        return 2
    records.write_record(arguments.out, report, records.Redactor({}))
    print(json.dumps({"schema": SCHEMA, "pass": report["pass"]}))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
