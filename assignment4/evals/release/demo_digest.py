"""The database content digest of the demo world on the session's Compose stack: the digest module of the demo reset.

Prepares check T-GATE-81: "Two resets give the same database content digest, equal to that of the seed regenerated
from its recorded seed value." evals/release/demo_reset.py takes the digest as an injected module; this is the one for
Docker Compose:

    python -m evals.release.demo_reset reset --mode compose ... --digest-module evals.release.demo_digest --out FILE
    python -m evals.release.demo_reset regenerate ... --digest-module evals.release.demo_digest --out FILE

- digest(env): the content digest of the world loaded in the stack's database. It runs the repository's own report,
  `python -m deploy.db_report digest` (as eval_ro, with A4_WORLD=demo: per table of the world package the row count
  and the SHA-256 of the rows' text, and one digest over them), once in the stack's migrate service: `docker compose
  -p <project> -f ... run --rm -T -e A4_WORLD=demo migrate python -m deploy.db_report digest`. The migrate container
  holds every role's password through the compose secrets, so no password passes through this process.
- digest_world(root, env): the same digest for the world that `demo_reset regenerate` wrote under ROOT. The
  regenerated package ROOT/evals/worlds/demo is bind-mounted read-only over the image's world package
  (IMAGE_WORLD, where deploy/migrate.py world_directory finds it), loaded by the migration job exactly as a reset
  loads it (A4_WORLD=demo, A4_RECREATE_DATABASE=<database>), and digested by the same report with the same mount, so
  the report's package rows and file digests are those of the regenerated files. The database then holds the
  regenerated world: a run that follows resets again.

The stack is the session's own: the project of deploy/stackenv.py, where the default project csci599-a4 (another
session's stack) is refused, and the compose files of A4_DEMO_COMPOSE_FILES (comma separated, relative to the
assignment; default DEFAULT_FILES, the demo's own of evals/release/demo_content.py). The compose client gets the
environment demo_reset.compose_command gives the reset (the process and Docker variables and the A4_ variables but
the fault switches, the world and the recreate switch). A report that is not ok, names another world or holds rows
that differ in number from the world package fails the digest with the report's error; the error text has every
passed secret value replaced. With A4_DEMO_DIGEST_DIR set, each report line (counts and digests only) is also written
there as a new JSON file.

This module imports no src/ module: deploy/db_report.py and deploy/migrate.py run inside the migrate container only.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from evals.release import demo_reset  # noqa: E402

REPORT_RECORD = "a4-db-report/1"
MIGRATION_RECORD = "a4-migration"
WORLD = demo_reset.WORLD
IMAGE_WORLD = f"/app/src/migrate/worlds/{WORLD}"
DIGEST_ARGV = ("python", "-m", "deploy.db_report", "digest")
DEFAULT_FILES = (
    "deploy/compose/compose.yaml",
    "deploy/compose/compose.eval.yaml",
    "deploy/compose/compose.double.yaml",
)
FILES_VARIABLE = "A4_DEMO_COMPOSE_FILES"
KEEP_VARIABLE = "A4_DEMO_DIGEST_DIR"
OUTPUT_TAIL = demo_reset.OUTPUT_TAIL

Runner = demo_reset.Runner


class DigestError(RuntimeError):
    """The digest could not be taken; the message holds no secret value."""


def compose_files(env: Mapping[str, str]) -> tuple[str, ...]:
    files = tuple(item.strip() for item in env.get(FILES_VARIABLE, "").split(",") if item.strip())
    return files or DEFAULT_FILES


def _stack(env: Mapping[str, str]) -> tuple[str, tuple[str, ...], dict[str, str], list[str]]:
    """The session's project (the default refused), its compose files, the compose client's environment and the
    secret values passed in it."""
    try:
        project = demo_reset.refuse_default_project(env)
    except (demo_reset.ResetError, ValueError) as error:
        raise DigestError(str(error)) from None
    files = compose_files(env)
    _argv, child, _names = demo_reset.compose_command(env, files)
    return project, files, child, demo_reset.secret_values(child)


def json_record(stdout: str, record: str) -> dict[str, Any] | None:
    """The last line of the output that is a JSON object of the record kind."""
    for line in reversed(stdout.strip().splitlines()):
        try:
            document = json.loads(line)
        except ValueError:
            continue
        if isinstance(document, dict) and document.get("record") == record:
            return document
    return None


def mount_arguments(root: Path) -> tuple[str, ...]:
    """The read-only bind mount of a regenerated world package over the image's; refuses a root without one."""
    world = (Path(root) / "evals" / "worlds" / WORLD).resolve()
    if not (world / "manifest.json").is_file():
        raise DigestError(f"the regenerated root holds no evals/worlds/{WORLD}/manifest.json")
    if ":" in str(world):
        raise DigestError("the regenerated world's path holds ':', the mount's delimiter")
    return ("-v", f"{world}:{IMAGE_WORLD}:ro")


def keep(env: Mapping[str, str], report: Mapping[str, Any], label: str) -> None:
    """Writes a report line as a new numbered JSON file under A4_DEMO_DIGEST_DIR, when it is set."""
    folder = env.get(KEEP_VARIABLE, "")
    if not folder:
        return
    path = Path(folder)
    path.mkdir(parents=True, exist_ok=True)
    index = len(list(path.glob("*.json"))) + 1
    with (path / f"{index:02d}-{label}.json").open("x", encoding="ascii") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")


def _failure(what: str, status: int, stdout: str, stderr: str, secrets: Sequence[str]) -> DigestError:
    tail = demo_reset.redact(f"{stdout[-OUTPUT_TAIL:]} {stderr[-OUTPUT_TAIL:]}".strip(), secrets)
    return DigestError(f"{what} exited {status}: {tail}")


def digest_report(
    env: Mapping[str, str], run: Runner, mount: Sequence[str] = (), *, label: str = "reset"
) -> dict[str, Any]:
    """db_report's digest line of the demo world in the stack's database, checked: ok, the demo world, and every
    table's row count equal to the world package's."""
    project, files, child, secrets = _stack(env)
    argv = demo_reset.compose_argv(project, files, "run", "--rm", "-T", *mount, "-e", f"A4_WORLD={WORLD}", "migrate")
    status, stdout, stderr = run((*argv, *DIGEST_ARGV), child)
    report = json_record(stdout, REPORT_RECORD)
    if report is not None:
        keep(env, report, label)
    if status != 0 or report is None:
        raise _failure("db_report digest", status, stdout, stderr, secrets)
    if report.get("ok") is not True:
        raise DigestError(f"db_report digest did not report ok: {demo_reset.redact(str(report.get('error')), secrets)}")
    if report.get("world") != WORLD:
        raise DigestError(f"db_report digest reported the world {report.get('world')!r}, not {WORLD}")
    if report.get("rows_match_package") is not True:
        raise DigestError("the database's row counts differ from the world package's")
    if not isinstance(report.get("sha256"), str) or not report["sha256"]:
        raise DigestError("db_report digest gave no digest")
    return report


def digest(env: Mapping[str, str], run: Runner = demo_reset.subprocess_runner) -> str:
    """The content digest of the demo world in the stack's database (demo_reset's digest(env))."""
    return str(digest_report(env, run)["sha256"])


def load_world(root: Path, env: Mapping[str, str], run: Runner = demo_reset.subprocess_runner) -> dict[str, Any]:
    """Loads the regenerated world under ROOT through the migration job, as a reset loads the image's; returns the
    job's record."""
    project, files, child, secrets = _stack(env)
    database = demo_reset.database_name(env)
    argv = demo_reset.compose_argv(
        project,
        files,
        "run",
        "--rm",
        "-T",
        *mount_arguments(root),
        "-e",
        f"{demo_reset.WORLD_VARIABLE}={WORLD}",
        "-e",
        f"{demo_reset.RECREATE_VARIABLE}={database}",
        "migrate",
    )
    status, stdout, stderr = run(argv, child)
    record = json_record(demo_reset.redact(stdout, secrets), MIGRATION_RECORD)
    if record is not None:
        keep(env, record, "regenerated-load")
    if status != 0 or record is None:
        raise _failure("the load of the regenerated world", status, stdout, stderr, secrets)
    if record.get("ok") is not True:
        raise DigestError("the load of the regenerated world did not report ok")
    return record


def digest_world(root: Path, env: Mapping[str, str], run: Runner = demo_reset.subprocess_runner) -> str:
    """The content digest of the world regenerated under ROOT, loaded into the stack's database (demo_reset's
    digest_world(root, env))."""
    load_world(root, env, run)
    return str(digest_report(env, run, mount_arguments(root), label="regenerated")["sha256"])


if __name__ == "__main__":
    print(digest(dict(os.environ)))
