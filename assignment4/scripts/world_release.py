#!/usr/bin/env python3
"""Release tool of the M2 world: generate the development set or the demo world, write its seed file, load a world.

Serves the M2 exit lines 3 and 5 (the generated world loads; the development
set exists), test-set specification (SPEC) Section 8, rules S1 to S3 (one seed
per run; a seed file for every generator run made for a recorded purpose,
never appended or edited; automated tests use seeds below 2**32 and write no
seed file) and rule D5 of Section 9 (the demo cases from the recorded seed
constraints), with contract Sections 6.1 to 6.3 (the package layout) and 9
(the world load).

Commands, from the assignment directory:

    python3 scripts/world_release.py generate --profile dev --seed <seed>|draw --purpose <text> --seed-dir <dir>
        [--root <dir>]
    python3 scripts/world_release.py generate --profile demo --seed <seed>|draw --purpose <text> --seed-dir <dir>
        [--constraints evals/constraints/demo.json] [--root <dir>]
    python3 scripts/world_release.py generate --profile dev|demo --seed <seed below 2**32> --test-run --root <dir>
    python3 scripts/world_release.py load --world <package> (--fresh [--keep] | --database <name>) [--report <json>]

generate builds the world of a profile and seed with the generator's own
command (evals.world generate) into a temporary directory under the root,
checks it, and moves its five directories into place under the root, which
stands for the assignment directory (default: the directory that holds this
script's parent): evals/worlds/<profile>, evals/tasks/<profile>,
evals/meta/<profile>, evals/gold/<profile> and, for the development set,
evals/sequences/<profile>. It refuses when any of them exists and is not an
empty directory, so a run never overwrites an earlier one. The checks before
the move: a development world holds 120 tasks and 30 sequences of all twelve
classes and the three sequence kinds; a demo world passes every check of
T-EVAL-17 that one world can show (evals.world.demo.check_outputs). A failed
check moves nothing.

A run for a recorded purpose (the default) takes a seed of at least 2**32,
a purpose and a seed directory (planning/evidence for a run of record), and
writes there a new seed file seed-<profile>-<UTC time>.json (schema
a4-seed-file/1): the seed, the purpose, the profile, the generator commit with
its version and SPEC digest, the start and end times in UTC, the constraints
digest of a demo world, and the digest of what the run produced (the world
manifest's SHA-256 and the SHA-256 of the sorted list of every written file
with its digest). The file is created exclusively: an existing file is never
overwritten, and a name already taken refuses the run before anything is
generated. The generator commit is HEAD of the Git checkout that holds this
script; a run of record is refused outside Git or when a generator source
(GENERATOR_PATHS) differs from HEAD, since the commit would then not name the
code that ran. --seed draw takes 128 bits from the operating system's random
source (secrets), as SPEC 8 S2 asks of the seal seed; any other seed of at
least 2**32 is taken as given. --test-run takes a seed below 2**32, the range
of the automated tests, and writes no seed file. Nothing here writes a ledger
event: the coordinator records the seed file with scripts/workflow.py record,
and generate prints the command.

load loads a world package into a database with db/apply.py, the world-load
code of the M2 design: --fresh creates a uniquely named database, runs the
bootstrap, the seven schema files, the grants and the load, and drops it at
the end unless --keep; --database loads into an existing database that holds
the schema. The administrator URL comes from A4_TEST_DATABASE_URL, as for
db/apply.py. After the load it counts the rows of every world table against
the manifest's counts and lists every constraint of the world schemas that
is not validated. The load runs in one transaction, so a constraint error
rolls it back: the report states constraint_errors 0 only for a load that
committed, and 1 with the SQLSTATE for one that a constraint violation (class
23) stopped. The report holds no URL and no absolute path.

Exit status: 0 on success, 1 when a run is refused or a check fails, 2 on a
usage error.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.world import GENERATOR_VERSION, SPEC_SHA256, SPEC_VERSION, demo, vocab  # noqa: E402
from evals.world.rng import parse_seed  # noqa: E402

SEED_FILE_SCHEMA = "a4-seed-file/1"
LOAD_REPORT_SCHEMA = "a4-world-load/1"
# SPEC 8 S3: automated tests of the generator use only seeds below 2**32 and write no seed file.
TEST_SEED_LIMIT = 2**32
DRAWN_SEED_BITS = 128
PROFILES = ("dev", "demo")
OUTPUT_KINDS = ("worlds", "tasks", "meta", "gold", "sequences")
# The development set (SPEC 1, 6.0 and 7.1): 120 tasks of the twelve classes and 30 sequences of three kinds.
DEV_TASKS = 120
DEV_SEQUENCES = 30
# The sources whose state the generator commit must name: the generator, the renderer, the demo constraints
# and this tool, with the dependency pins that decide the rendered bytes.
GENERATOR_PATHS = (
    "evals/__init__.py",
    "evals/world",
    "evals/render",
    "evals/constraints",
    "scripts/world_release.py",
    "pyproject.toml",
    "uv.lock",
)
ADMIN_URL_VARIABLE = "A4_TEST_DATABASE_URL"
CONSTRAINT_ERROR_CLASS = "SQLSTATE 23"


class ReleaseError(Exception):
    """A run is refused, or a step of it fails; the message says why."""


@dataclass(frozen=True)
class GeneratorState:
    """HEAD of the Git checkout that holds the generator, and the generator sources that differ from it."""

    commit: str | None
    changed: tuple[str, ...]
    reason: str = ""


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def stamp(moment: dt.datetime) -> str:
    """A UTC time as written in the seed file: 2026-11-24T10:00:00Z."""
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def json_bytes(document: object) -> bytes:
    """A JSON document as the repository writes evidence: sorted keys, ASCII, indent 2, one final newline."""
    return (json.dumps(document, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def shown(path: Path, *bases: Path) -> str:
    """A path for a report: relative to the first base that holds it, else only its name (no account name leaks)."""
    resolved = path.resolve()
    for base in bases:
        with contextlib.suppress(ValueError):
            return resolved.relative_to(base.resolve()).as_posix() or "."
    return f"<outside>/{resolved.name}"


def _git(code_root: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(code_root), *arguments], capture_output=True, text=True, check=False, timeout=60
    )
    if completed.returncode != 0:
        raise ReleaseError(f"git {arguments[0]} failed: {completed.stderr.strip() or completed.returncode}")
    return completed.stdout


def generator_state(code_root: Path = ASSIGNMENT_ROOT) -> GeneratorState:
    """HEAD and the generator sources that differ from it (staged, unstaged or untracked); read-only Git."""
    try:
        commit = _git(code_root, "rev-parse", "--verify", "HEAD").strip()
        status = _git(code_root, "status", "--porcelain", "--untracked-files=all", "--", *GENERATOR_PATHS)
    except (OSError, subprocess.SubprocessError, ReleaseError) as error:
        return GeneratorState(None, (), f"not a readable Git checkout: {error}")
    changed = tuple(sorted(line[3:] for line in status.splitlines() if line.strip()))
    return GeneratorState(commit, changed)


def draw_seed() -> int:
    """128 bits from the operating system's random source, at least 2**32 (SPEC 8 S2's form)."""
    while True:
        seed = secrets.randbits(DRAWN_SEED_BITS)
        if seed >= TEST_SEED_LIMIT:
            return seed


def check_seed(seed: int, *, test_run: bool) -> None:
    """A run of record takes a seed of at least 2**32; a test run one below it (SPEC 8 S3)."""
    if test_run and seed >= TEST_SEED_LIMIT:
        raise ReleaseError(f"a test run takes a seed below 2**32 ({TEST_SEED_LIMIT}), the automated-test range")
    if not test_run and seed < TEST_SEED_LIMIT:
        raise ReleaseError(
            f"seed {seed} lies in the automated-test range below 2**32 ({TEST_SEED_LIMIT}), which writes no seed "
            "file (SPEC 8 S3); a run for a recorded purpose takes a seed of at least 2**32, or --seed draw"
        )


def check_purpose(purpose: str) -> str:
    text = purpose.strip()
    if not text or not text.isascii() or not text.isprintable() or len(text) > 300:
        raise ReleaseError("the purpose is one line of printable ASCII, 1 to 300 characters")
    return text


def output_directories(root: Path, profile: str) -> list[Path]:
    return [root / "evals" / kind / profile for kind in OUTPUT_KINDS]


def check_targets(root: Path, profile: str) -> None:
    """Refuse when an output directory of the profile exists and is not empty (no run overwrites another)."""
    taken = [
        path
        for path in output_directories(root, profile)
        if path.exists() and (not path.is_dir() or any(path.iterdir()))
    ]
    if taken:
        names = ", ".join(shown(path, root) for path in taken)
        raise ReleaseError(f"refused: {names} already exist; a new run of the {profile} profile needs them removed")


def seed_file_path(seed_dir: Path, profile: str, moment: dt.datetime) -> Path:
    return seed_dir / f"seed-{profile}-{moment.astimezone(dt.UTC).strftime('%Y%m%dT%H%M%SZ')}.json"


def write_new_file(path: Path, data: bytes) -> None:
    """Create path exclusively, write and sync it; an existing file is never touched."""
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as error:
        raise ReleaseError(f"refused: the seed file {path.name} exists and is never overwritten") from error
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def written_files(root: Path, directories: Sequence[Path]) -> list[dict[str, str]]:
    """Every file under the given directories, as sorted objects with path (relative to root) and sha256."""
    entries = [
        {"path": path.relative_to(root).as_posix(), "sha256": sha256_file(path)}
        for directory in directories
        if directory.is_dir()
        for path in directory.rglob("*")
        if path.is_file()
    ]
    return sorted(entries, key=lambda entry: entry["path"])


def tree_digest(entries: Sequence[dict[str, str]]) -> str:
    """The SHA-256 of the sorted file list in compact canonical JSON."""
    return hashlib.sha256(json.dumps(list(entries), sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def check_dev_world(out: Path) -> list[str]:
    """A complete development set: 120 tasks, 30 sequences, the twelve classes and the three sequence kinds."""
    problems = []
    manifest = json.loads((out / "evals" / "worlds" / "dev" / "manifest.json").read_bytes())
    if manifest.get("classes") != list(vocab.CLASSES):
        problems.append(f"the manifest's classes are {manifest.get('classes')}, not the twelve classes")
    if manifest.get("sequence_kinds") != sorted(vocab.SEQUENCE_KINDS):
        problems.append(f"the manifest's sequence kinds are {manifest.get('sequence_kinds')}")
    tasks = len(list((out / "evals" / "tasks" / "dev").glob("*.json")))
    sequences = len(list((out / "evals" / "sequences" / "dev").glob("*.json")))
    if tasks != DEV_TASKS or sequences != DEV_SEQUENCES:
        problems.append(f"the set holds {tasks} tasks and {sequences} sequences, not {DEV_TASKS} and {DEV_SEQUENCES}")
    return problems


def _environment() -> dict[str, str | None]:
    try:
        from importlib.metadata import PackageNotFoundError, version
    except ImportError:  # pragma: no cover - the standard library always has it
        return {"python": platform.python_version(), "reportlab": None}
    try:
        reportlab = version("reportlab")
    except PackageNotFoundError:
        reportlab = None
    return {"python": platform.python_version(), "reportlab": reportlab}


@dataclass(frozen=True)
class GenerateRequest:
    profile: str
    seed: int
    root: Path
    test_run: bool
    purpose: str | None = None
    seed_dir: Path | None = None
    constraints: Path | None = None
    seed_drawn: bool = False


def _run_generator(request: GenerateRequest, out: Path, constraints: Path | None) -> str:
    """The generator's own command, in this interpreter; returns the line it prints (its errors reach stderr)."""
    from evals.world.__main__ import generate

    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        status = generate(request.profile, request.seed, out, constraints)
    if status != 0:
        raise ReleaseError(f"the generator refused the {request.profile} world of seed {request.seed} (exit {status})")
    return printed.getvalue().strip()


def generate_release(
    request: GenerateRequest,
    *,
    clock: Callable[[], dt.datetime] = utc_now,
    state: Callable[[], GeneratorState] = generator_state,
) -> dict[str, Any]:
    """Generate, check and place a world; write the seed file of a run of record. Returns the run's summary."""
    if request.profile not in PROFILES:
        raise ReleaseError(f"the release tool generates the profiles {', '.join(PROFILES)}, not {request.profile}")
    check_seed(request.seed, test_run=request.test_run)
    constraints_path = request.constraints
    recorded: demo.DemoConstraints | None = None
    if request.profile == "demo":
        constraints_path = constraints_path or ASSIGNMENT_ROOT / demo.CONSTRAINTS_PATH
        recorded = demo.read_constraints(constraints_path)
    elif constraints_path is not None:
        raise ReleaseError("only the demo profile takes recorded constraints")
    started = clock()
    generator: GeneratorState | None = None
    seed_path: Path | None = None
    purpose = ""
    if not request.test_run:
        if request.purpose is None or request.seed_dir is None:
            raise ReleaseError("a run for a recorded purpose needs --purpose and --seed-dir")
        purpose = check_purpose(request.purpose)
        if not request.seed_dir.is_dir():
            raise ReleaseError(f"the seed directory {shown(request.seed_dir, request.root)} does not exist")
        generator = state()
        if generator.commit is None:
            raise ReleaseError(f"the generator commit cannot be read ({generator.reason}); a seed file needs it")
        if generator.changed:
            raise ReleaseError(
                "refused: generator sources differ from the commit, so the commit would not name the code that ran: "
                + ", ".join(generator.changed)
            )
        seed_path = seed_file_path(request.seed_dir, request.profile, started)
        if seed_path.exists():
            raise ReleaseError(f"refused: the seed file {seed_path.name} exists and is never overwritten")
    elif request.purpose is not None or request.seed_dir is not None:
        raise ReleaseError("a test run writes no seed file: it takes neither --purpose nor --seed-dir")
    check_targets(request.root, request.profile)
    request.root.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=".release-", dir=request.root))
    try:
        out = scratch / "out"
        generator_line = _run_generator(request, out, constraints_path)
        demo_report: dict[str, Any] | None = None
        if recorded is not None:
            demo_report = demo.check_outputs(out, recorded)
            if not demo_report["passed"]:
                failed = [check["name"] for check in demo_report["checks"] if not check["passed"]]
                raise ReleaseError(f"the demo world fails T-EVAL-17 checks {failed}; nothing was placed")
        else:
            problems = check_dev_world(out)
            if problems:
                raise ReleaseError("the development set is incomplete; nothing was placed: " + "; ".join(problems))
        check_targets(request.root, request.profile)
        placed = []
        for source, target in zip(
            output_directories(out, request.profile), output_directories(request.root, request.profile), strict=True
        ):
            if not source.is_dir():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.is_dir():
                target.rmdir()
            source.rename(target)
            placed.append(target)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    entries = written_files(request.root, placed)
    manifest_path = request.root / "evals" / "worlds" / request.profile / "manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    generation = manifest.get("generation") if isinstance(manifest.get("generation"), dict) else {}
    output: dict[str, Any] = {
        "directories": [path.relative_to(request.root).as_posix() for path in placed],
        "manifest": {"path": manifest_path.relative_to(request.root).as_posix(), "sha256": sha256_file(manifest_path)},
        "files": len(entries),
        "tree_sha256": tree_digest(entries),
        "tasks": len(list((request.root / "evals" / "tasks" / request.profile).glob("*.json"))),
        "sequences": len(list((request.root / "evals" / "sequences" / request.profile).glob("*.json"))),
        "classes": manifest.get("classes"),
        "sequence_kinds": manifest.get("sequence_kinds"),
        "attempt": generation.get("attempt"),
    }
    summary: dict[str, Any] = {
        "profile": request.profile,
        "seed": str(request.seed),
        "test_run": request.test_run,
        "generator_output": generator_line,
        "output": output,
        "demo_checks_passed": None if demo_report is None else demo_report["passed"],
    }
    if seed_path is not None and generator is not None:
        record: dict[str, Any] = {
            "schema": SEED_FILE_SCHEMA,
            "seed": str(request.seed),
            "seed_hex": hex(request.seed),
            "seed_source": "drawn from the operating system's random source (secrets)"
            if request.seed_drawn
            else "given",
            "purpose": purpose,
            "profile": request.profile,
            "set": vocab.SET_LABELS[request.profile],
            "generator": {
                "commit": generator.commit,
                "version": GENERATOR_VERSION,
                "spec": {"version": SPEC_VERSION, "sha256": SPEC_SHA256},
            },
            "constraints": None
            if recorded is None or constraints_path is None
            else {"path": shown(constraints_path, ASSIGNMENT_ROOT), "sha256": recorded.sha256},
            "started_at_utc": stamp(started),
            "finished_at_utc": stamp(clock()),
            "output": output,
            "environment": _environment(),
        }
        data = json_bytes(record)
        write_new_file(seed_path, data)
        summary["seed_file"] = {
            "path": shown(seed_path, request.root, ASSIGNMENT_ROOT),
            "sha256": hashlib.sha256(data).hexdigest(),
        }
    return summary


# The world load ---------------------------------------------------------------------------------------------------

_UNVALIDATED_QUERY = """
    SELECT n.nspname || '.' || c.conname
    FROM pg_catalog.pg_constraint AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.connamespace
    WHERE n.nspname = ANY(%(schemas)s) AND NOT c.convalidated
    ORDER BY 1
"""


def count_rows(url: str, tables: Sequence[str]) -> dict[str, int]:
    """The row count of every given table, read as the URL's role."""
    from psycopg import sql

    from db import apply

    counts: dict[str, int] = {}
    with apply.connect(url) as conn:
        for name in tables:
            schema, table = name.split(".", 1)
            row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, table))).fetchone()
            counts[name] = int(row[0]) if row is not None else -1
    return counts


def unvalidated_constraints(url: str) -> list[str]:
    from db import apply

    with apply.connect(url) as conn:
        return [str(row[0]) for row in conn.execute(_UNVALIDATED_QUERY, {"schemas": list(apply.WORLD_SCHEMAS)})]


def verify_load(url: str, world: Path) -> dict[str, Any]:
    """The rows of every world table against its table file and the manifest's counts; unvalidated constraints.

    rows_counted must equal the rows of each tables/<schema>.<table>.jsonl
    (read and digest-checked by db/apply.py), and the manifest's counts, when
    it states them, must equal the same numbers.
    """
    from db import apply

    in_files = {name: len(table.rows) for name, table in sorted(apply.read_world(world).items())}
    manifest = json.loads((world / "manifest.json").read_bytes())
    stated = manifest.get("counts")
    counted = count_rows(url, sorted(in_files))
    unvalidated = unvalidated_constraints(url)
    return {
        "rows_expected": in_files,
        "rows_counted": counted,
        "manifest_counts_match": counted == in_files and (stated is None or stated == in_files),
        "unvalidated_constraints": unvalidated,
    }


def load_release(admin_url: str, world: Path, *, fresh: bool, database: str | None, keep: bool) -> dict[str, Any]:
    """Load a world package (db/apply.py) and verify it; the report states the constraint errors."""
    from db import apply

    world = world.resolve()
    report: dict[str, Any] = {
        "schema": LOAD_REPORT_SCHEMA,
        "world": {"path": shown(world, ASSIGNMENT_ROOT), "manifest_sha256": sha256_file(world / "manifest.json")},
        "fresh": fresh,
        "kept": keep if fresh else True,
        "constraint_errors": 0,
        "error": None,
    }
    created_name: str | None = None
    try:
        if fresh:
            created = apply.fresh(admin_url, world)
            created_name, target = created.name, created.url
            report["database"] = created.name
            report["steps"] = {name: step for name, step in created.steps.items() if name != "load"}
            report["rows_loaded"] = created.steps.get("load")
        else:
            if database is None:
                raise ReleaseError("load needs --fresh or --database")
            target = apply.database_url(admin_url, database)
            report["database"] = database
            report["rows_loaded"] = apply.load_world(target, world)
        report.update(verify_load(target, world))
    except apply.ApplyError as error:
        message = str(error)
        report["error"] = message
        report["constraint_errors"] = 1 if CONSTRAINT_ERROR_CLASS in message else 0
    finally:
        if fresh and created_name is not None and not keep:
            apply.drop_database(admin_url, created_name)
    report["passed"] = (
        report["error"] is None
        and report["constraint_errors"] == 0
        and report.get("manifest_counts_match") is True
        and report.get("unvalidated_constraints") == []
    )
    return report


# Command line -----------------------------------------------------------------------------------------------------


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 scripts/world_release.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    gen = commands.add_parser("generate", help="generate the development set or the demo world and its seed file")
    gen.add_argument("--profile", choices=PROFILES, required=True)
    gen.add_argument("--seed", required=True, help="a decimal or 0x seed, or draw for 128 random bits")
    gen.add_argument("--purpose", help="the recorded purpose, written into the seed file")
    gen.add_argument("--seed-dir", type=Path, help="the directory of the new seed file (planning/evidence)")
    gen.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT, help="the directory that stands for assignment4/")
    gen.add_argument("--constraints", type=Path, help="the demo constraints (default evals/constraints/demo.json)")
    gen.add_argument("--test-run", action="store_true", help="a seed below 2**32; no seed file")
    gen.add_argument("--report", type=Path, help="also write the run's summary as JSON here")
    load = commands.add_parser("load", help="load a world package into a database and verify it")
    load.add_argument("--world", type=Path, required=True)
    where = load.add_mutually_exclusive_group(required=True)
    where.add_argument("--fresh", action="store_true", help="create a fresh database, run every step, load")
    where.add_argument("--database", help="an existing database that holds the schema")
    load.add_argument("--keep", action="store_true", help="keep the fresh database (its name is reported)")
    load.add_argument("--report", type=Path, help="write the load report as JSON here")
    return parser


def _write_report(path: Path | None, document: dict[str, Any]) -> None:
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(json_bytes(document))


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    if arguments.command == "generate":
        drawn = arguments.seed == "draw"
        try:
            seed = draw_seed() if drawn else parse_seed(arguments.seed)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        request = GenerateRequest(
            profile=arguments.profile,
            seed=seed,
            root=arguments.root,
            test_run=arguments.test_run,
            purpose=arguments.purpose,
            seed_dir=arguments.seed_dir,
            constraints=arguments.constraints,
            seed_drawn=drawn,
        )
        try:
            summary = generate_release(request)
        except (ReleaseError, demo.DemoError, OSError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        _write_report(arguments.report, summary)
        print(json.dumps(summary, indent=2, sort_keys=True))
        if "seed_file" in summary:
            print(
                "record it: python3 scripts/workflow.py record --kind change --summary <text> "
                f"--evidence {summary['seed_file']['path']}"
            )
        return 0
    url = os.environ.get(ADMIN_URL_VARIABLE, "")
    if not url:
        print(f"error: set {ADMIN_URL_VARIABLE} to the administrator's database URL", file=sys.stderr)
        return 2
    try:
        report = load_release(
            url, arguments.world, fresh=arguments.fresh, database=arguments.database, keep=arguments.keep
        )
    except ImportError as error:
        print(f"error: psycopg is not available: {error}", file=sys.stderr)
        return 2
    except (ReleaseError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    _write_report(arguments.report, report)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
