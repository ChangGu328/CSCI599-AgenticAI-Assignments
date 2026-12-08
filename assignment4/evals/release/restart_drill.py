"""The restart drill of T-DEP-06 on the session's Docker Compose stack: long-term state read back after each restart.

Prepares check T-DEP-06: "After each of 5 steps (3 app containers, database, whole stack) every probe record (paid
case, pending approval, parked case, memory fact and, while A2A is claimed, a vendor-task wait) reads back with an
equal content hash, n of n; the named volume keeps its creation time; parked and waiting cases complete, 0
resends." The drill on the release-candidate images has not been run yet; the probe writer and reader are another
package, injected here.

    python -m evals.release.restart_drill --out FILE --probe-module MODULE [--a2a-claimed]
        [--images production|eval] [--model-key-file PATH] [--timeout-seconds 300]

The whole run on the production images (ADR 0128 keeps the fault plan in them for the M10 drills), in order:

    python -m evals.release.probes stack-up --tick            # compose.yaml + compose.db-port.yaml, digests shown
    A4_PROBE_FILE=FILE python -m evals.release.probes write --target compose --out FILE [--a2a-claimed]
    A4_PROBE_FILE=FILE python -m evals.release.restart_drill --out REPORT --probe-module evals.release.probes
        [--a2a-claimed]                                         # (one command line)

The probe writer stops the tick service, writes the paid case and its memory fact, the vendor wait while
counterparty is stopped, the parked case while desk runs with A4_FAULTS=model_provider=http_5xx, and the pending
approval, takes each failure away right after its upload, and leaves the tick stopped (evals/release/probes.py).

The read window: before the first read the drill stops the tick service again (`docker compose stop tick`, a no-op
when it is stopped) and reads the tick container's state; any tick would take up the parked case and the wait and
change their hashes. Steps, in order, each followed by a wait until desk, gate, counterparty and db report healthy
(Docker's health status; running for a container without a health check), the probe read, the volume read and the
tick container's state (stopped, or no container): `docker compose restart desk`, then gate, counterparty and db,
then `docker compose down` WITHOUT -v and the stack brought up again with `python -m evals.release.probes stack-up`,
which sets the image digests the status pages show as deploy/compose_up.py does and keeps the tick service at 0
containers (compose_up would start it, and the tick driver ticks at once). After the last step, in a finally on every
path, the tick service is started again (`docker compose up -d --no-deps --no-build tick`; a failure is printed with
the command), and only then the completion reader runs. The compose arguments are those of deploy/m8_live.py
(project from A4_COMPOSE_PROJECT through deploy/stackenv.py, the files of --images: compose.yaml with
compose.db-port.yaml for the production images, or with compose.eval.yaml for desk's evaluation image) and the
volume is read as m8_live reads it: `docker volume inspect --format "{{.Name}} {{.CreatedAt}}" <project>_db-data`.
No command that removes a volume is ever run: a guard refuses `down -v`, `down --volumes`, `rm -v` and
`docker volume rm|prune` before the runner sees them.

Before the first step the probe reader gives the records (kind, probe id, content hash) and the volume is read;
after each step both are read again and compared: every record of the first read must come back with an equal hash.
At the end the completion reader states whether each parked case and each vendor-task wait completed and how many
messages were sent again (probes.measure_completion defines both). The probe module exposes `read_probes(env)` (a
list of objects with kind, probe and sha256) and `completion(env)` (an object with cases, each with kind, probe and
completed, and resends); the probe package evals/release/probes.py implements it (its env names the probe file in
A4_PROBE_FILE), with the kind names of deploy/db_report.py PROBE_TABLES.

The report (schema a4-restart-drill/1) holds the tick journal, the steps with their commands (absolute paths shown
by name, the key file as [path]), exit statuses, health, probe comparison, volume and tick state, and the criteria;
it is written to a new file.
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
from evals.release import demo_reset, probes  # noqa: E402

SCHEMA = "a4-restart-drill/1"
SERVICES = m8_live.SERVICES  # desk, gate, counterparty, db: the four containers restarted in turn
APP_SERVICES = tuple(service for service in SERVICES if service != "db")
IMAGES = "production"
FILES = probes.FILE_SETS[IMAGES]  # deploy/compose/compose.yaml and compose.db-port.yaml: the production images
VOLUME = "db-data"
VOLUME_FORMAT = "{{.Name}} {{.CreatedAt}}"
HEALTH_FORMAT = probes.HEALTH_FORMAT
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


def up_command(model_key_file: str | None = None, images: str = IMAGES) -> Argv:
    """The stack brought up again as compose_up does (the image digests the status pages show), with the files of the
    drill and the tick service at 0 containers (probes stack-up): compose_up would start the tick, which ticks at
    once and would take up the parked case and the wait before the step's read."""
    command: Argv = (sys.executable, "-m", "evals.release.probes", "stack-up", "--images", images)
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


def tick_argv(env: Mapping[str, str]) -> Argv:
    return ("docker", "inspect", "--format", probes.STATE_FORMAT, stackenv.container(env, probes.TICK_SERVICE))


def read_tick(run: Runner, env: Mapping[str, str]) -> dict[str, Any]:
    """The tick container's state; no container (removed by down, or kept at 0 by stack-up) is stopped too."""
    status, output = run(tick_argv(env))
    state = output.strip() if status == 0 and output.strip() else None
    return {"state": state or "no container", "stopped": state != "running"}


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


def run_step(
    call: Runner,
    env: Mapping[str, str],
    step: Step,
    before: Mapping[tuple[str, str], str],
    volume_before: str | None,
    read_probes: ProbeReader,
    *,
    timeout: float,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
) -> dict[str, Any]:
    """One step: its commands, the wait for health, the probe read, the volume and the tick container's state."""
    project = stackenv.project(env)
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
    tick = read_tick(call, env)
    passed = all_healthy and comparison is not None and comparison["all_equal"] and kept and tick["stopped"]
    return {
        "step": step.name,
        "ran": True,
        "commands": [demo_reset.shown_argv(command) for command in step.commands],
        "exit_statuses": statuses,
        "health": health,
        "probes": comparison,
        "probe_read_error": read_error,
        "volume": volume,
        "volume_kept": kept,
        "tick": tick,
        "pass": passed,
    }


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
    """The five steps with their reads, inside the read window: the tick service is stopped before the first read
    (a no-op after the probe writer, which leaves it stopped), stays stopped through every step (step 5 brings the
    stack up with the tick at 0 containers), and is started again in a finally; the completion read comes after.
    A step whose command fails or whose containers stay unhealthy stops the drill (later steps: not run)."""
    project = stackenv.project(env)
    call, issued = guarded(run)
    started = clock()
    stop, start = probes.compose_tick_commands(project, files)
    ticks: dict[str, Any] = {"stop": None, "before_first_read": None, "start": None}
    before: dict[tuple[str, str], str] = {}
    volume_before: str | None = None
    results: list[dict[str, Any]] = []
    plan = steps(project, files, up)
    try:
        stop_status, _ = call(stop)
        ticks["stop"] = {"command": demo_reset.shown_argv(stop), "exit_status": stop_status}
        ticks["before_first_read"] = read_tick(call, env)
        if stop_status == 0 and ticks["before_first_read"]["stopped"]:
            before = probe_index(read_probes())
            volume_before = read_volume(call, project)
        stopped = not before
        for step in plan:
            if stopped:
                results.append({"step": step.name, "ran": False, "pass": False})
                continue
            result = run_step(
                call, env, step, before, volume_before, read_probes, timeout=timeout, sleep=sleep, monotonic=monotonic
            )
            results.append(result)
            stopped = not (result["health"] and all(healthy(value) for value in result["health"].values()))
    finally:
        try:
            start_status, _ = call(start)
        except Exception as error:  # printed below like a failed start
            start_status = -1
            ticks["start_error"] = type(error).__name__
        ticks["start"] = {"command": demo_reset.shown_argv(start), "exit_status": start_status}
        if start_status != 0:
            by_hand = " ".join(demo_reset.shown_argv(start))
            print(
                f"restart_drill: the tick service was not started again; start it by hand: {by_hand}", file=sys.stderr
            )
    done: Mapping[str, Any] | None = None
    completion_error: str | None = None
    try:
        done = completion()
    except Exception as error:
        completion_error = f"{type(error).__name__}: {str(error)[:TAIL]}"
    required = (*PROBE_KINDS, A2A_PROBE_KIND) if a2a_claimed else PROBE_KINDS
    kinds = {kind: sum(1 for key in before if key[0] == kind) for kind in required}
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
            "no tick ran in the read window: the tick service was stopped before the first read and after every step,"
            " and started again before the completion read",
            (ticks["stop"] or {}).get("exit_status") == 0
            and bool((ticks["before_first_read"] or {}).get("stopped"))
            and all((result.get("tick") or {}).get("stopped") for result in results)
            and ticks["start"]["exit_status"] == 0,
            ticks=ticks,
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
        "ticks": ticks,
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
    parser.add_argument("--model-key-file", help="passed to probes stack-up when the stack comes up again")
    parser.add_argument(
        "--images", choices=tuple(probes.FILE_SETS), default=IMAGES, help="the Compose files of the stack"
    )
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
            files=probes.FILE_SETS[arguments.images],
            up=up_command(arguments.model_key_file, arguments.images),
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
