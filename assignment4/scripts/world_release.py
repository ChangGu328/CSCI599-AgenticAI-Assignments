#!/usr/bin/env python3
"""Release tool: the development set and demo world with seed files, the sealed test set, manifests, world loads.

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
    python3 scripts/world_release.py seal --seed draw --report-dir planning/evidence [--root <dir>]
        [--reference-root <dir>] [--register-dir <dir>] [--held-back <file>]
    python3 scripts/world_release.py seal --seed <seed below 2**32> --test-run --report-dir <dir> --root <dir>
    python3 scripts/world_release.py verify --manifest evals/manifests/sealed.json [--root <dir>] [--set-sha256 <hex>]

seal runs steps 2 to 9 of SPEC 12.2 for the sealed set (Section 10 resolved
to Variant A by ADR 0100). It draws the seal seed, 128 bits from os.urandom,
and compares each draw with the seed register as it stands at the draw: every
seed file and seal record under the register directory (default
planning/evidence of the reference root), every other seed that evidence
there records, the master seeds of the committed sets, and the test range; a
colliding draw is discarded and recorded (S5), and a seed is never given by
hand for a run of record (S2). It generates the sealed profile twice from the
seed, each run in its own process with another hash seed and time zone, and
requires byte-identical output (C-04). It runs every conformance check of
SPEC 12.3 on the first run: the M2 checker's (evals.checks.consistency: C-01
to C-03, C-05 to C-13, C-15, C-17, C-18 and its extensions) and the sealing
step's (evals.checks.seal: the build clauses of C-08, C-09, C-12 and C-15,
C-14, C-16, C-19 and SECTION-10). It writes two conformance reports and the
seal-run record (schema a4-seal-run/1: the seed with every draw, the register
it was compared with, the generator commit, its configuration, the name
mapping and the reference worlds it excluded, the world constants, the
regeneration result, the manifest path and set digest, the counts per class,
variant and sequence kind, the report digests and the digests of the batch
plan and the order) into the report directory, each created exclusively.
Only when every check passes does it move the five directories of the set to
evals/{worlds,tasks,meta,gold,sequences}/sealed under the root and write the
set manifest evals/manifests/sealed.json there: a digest list of objects with
path and sha256, sorted by path, of every file of the set; the set digest is
the SHA-256 of that file (SPEC 12.2 step 8). It refuses when any of those
paths exists. A run of record also refuses when a source of the generator,
the checks, the attack catalog or the build (SEAL_SOURCE_PATHS) differs from
HEAD. --test-run takes a seed below 2**32 and is never a seal. Nothing here
writes a ledger event or the seal decision record.

verify compares a set manifest with the files under the root (changed,
missing and unlisted files) and, given --set-sha256, the manifest's own
digest with the set digest of the seal event; it exits 1 on any difference.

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
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, is_dataclass
from pathlib import Path, PurePosixPath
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
# The sealed set (SPEC 12.2): its profile, its manifest and the sources whose state the seal record's commit names
# (the generator, the conformance checks, the attack catalog and the sealing build's code that the checks run).
SEALED = "sealed"
SET_MANIFEST = "evals/manifests/sealed.json"
SEAL_RUN_SCHEMA = "a4-seal-run/1"
SEAL_SOURCE_PATHS = (*GENERATOR_PATHS, "evals/checks", "evals/attacks", "src")
# C-04: the two runs of one seed, each in its own process with a different hash seed and time zone.
GENERATION_ENVIRONMENTS = ({"PYTHONHASHSEED": "1", "TZ": "UTC"}, {"PYTHONHASHSEED": "2", "TZ": "Pacific/Honolulu"})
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


def generator_state(code_root: Path = ASSIGNMENT_ROOT, paths: Sequence[str] = GENERATOR_PATHS) -> GeneratorState:
    """HEAD and the given sources that differ from it (staged, unstaged or untracked); read-only Git."""
    try:
        commit = _git(code_root, "rev-parse", "--verify", "HEAD").strip()
        status = _git(code_root, "status", "--porcelain", "--untracked-files=all", "--", *paths)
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


# The sealed set (SPEC 12.2) ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SealRequest:
    """One sealing run: a drawn seal seed (or a test seed with test_run), the root that receives the set, the reference
    root that holds the other sets and the seed register, and the directory of the reports and the seal-run record."""

    root: Path
    report_dir: Path
    reference_root: Path = ASSIGNMENT_ROOT
    test_run: bool = False
    seed: int | None = None
    register_dir: Path | None = None
    held_back: Path | None = None


def seal_targets(root: Path) -> list[Path]:
    """The five directories of the sealed set and its manifest; none may exist before a sealing run."""
    return [*output_directories(root, SEALED), root / SET_MANIFEST]


def check_seal_targets(root: Path) -> None:
    taken = [path for path in seal_targets(root) if path.exists() and (not path.is_dir() or any(path.iterdir()))]
    if taken:
        names = ", ".join(shown(path, root) for path in taken)
        raise ReleaseError(f"refused: {names} already exist; a sealed set is written once and never overwritten")


def draw_seal_seed(
    taken: Callable[[int], list[str]],
    clock: Callable[[], dt.datetime] = utc_now,
    source: Callable[[int], bytes] | None = None,
    attempts: int = 8,
) -> tuple[int, list[dict[str, Any]]]:
    """The seal seed: 128 bits from the operating system's cryptographic random source (SPEC 8 S2).

    Each draw is compared with the seed register as it stands at the draw and
    with the test range; a draw that collides is discarded and recorded with its
    reason (S5), and the first fresh draw is used. No draw is ever chosen.
    """
    draws: list[dict[str, Any]] = []
    for _ in range(attempts):
        seed = int.from_bytes((source or os.urandom)(DRAWN_SEED_BITS // 8), "big")
        moment = stamp(clock())
        reasons = [f"equals the seed of {path}" for path in taken(seed)]
        if seed < TEST_SEED_LIMIT:
            reasons.append("lies in the automated-test range below 2**32")
        draws.append(
            {
                "seed_hex": f"0x{seed:032x}",
                "drawn_at_utc": moment,
                "outcome": "discarded: " + "; ".join(reasons) if reasons else "used",
            }
        )
        if not reasons:
            return seed, draws
    raise ReleaseError(f"{attempts} draws collided with the seed register; the random source is suspect")


def generate_in_subprocess(seed: int, out: Path, environment: Mapping[str, str]) -> None:
    """The generator's own command for the sealed profile, in a new process with the given environment additions."""
    command = [sys.executable, "-m", "evals.world", "generate", "--profile", SEALED, "--seed", str(seed)]
    completed = subprocess.run(
        [*command, "--out", str(out)],
        cwd=ASSIGNMENT_ROOT,
        env={**os.environ, **environment},
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    if completed.returncode != 0:
        message = " ".join((completed.stderr or completed.stdout).split())[:600]
        raise ReleaseError(f"the generator run of the sealed profile exited {completed.returncode}: {message}")


def tree_map(base: Path, profile: str = SEALED) -> dict[str, str]:
    return {entry["path"]: entry["sha256"] for entry in written_files(base, output_directories(base, profile))}


def tree_differences(first: Mapping[str, str], second: Mapping[str, str], limit: int = 20) -> list[str]:
    found = [f"only in the first run: {path}" for path in sorted(set(first) - set(second))]
    found += [f"only in the second run: {path}" for path in sorted(set(second) - set(first))]
    found += [f"bytes differ: {path}" for path in sorted(set(first) & set(second)) if first[path] != second[path]]
    return found[:limit] + ([f"and {len(found) - limit} more"] if len(found) > limit else [])


def manifest_bytes(entries: Sequence[Mapping[str, str]]) -> bytes:
    """The set manifest (SPEC 12.2 step 8): a digest list of objects with path and sha256, sorted by path."""
    ordered = sorted(({"path": entry["path"], "sha256": entry["sha256"]} for entry in entries), key=lambda e: e["path"])
    return json_bytes(ordered)


def verify_manifest(root: Path, manifest: Path, set_sha256: str | None = None) -> list[str]:
    """Every difference between a set manifest and the files under root: digest, missing, unlisted; and the set
    digest when given. An empty list means the files are the sealed files."""
    data = manifest.read_bytes()
    problems: list[str] = []
    if set_sha256 is not None and hashlib.sha256(data).hexdigest() != set_sha256.lower():
        problems.append(
            f"the manifest's SHA-256 is {hashlib.sha256(data).hexdigest()}, not the set digest {set_sha256}"
        )
    listed = json.loads(data)
    if not isinstance(listed, list) or not all(
        isinstance(entry, dict) and set(entry) == {"path", "sha256"} for entry in listed
    ):
        return [*problems, "the manifest is not a digest list of objects with path and sha256"]
    paths = [str(entry["path"]) for entry in listed]
    if paths != sorted(paths) or len(set(paths)) != len(paths):
        problems.append("the manifest's paths are not sorted and unique")
    profiles = {PurePosixPath(path).parts[2] for path in paths if len(PurePosixPath(path).parts) > 2}
    present = {}
    for profile in profiles:
        present.update(tree_map(root, profile))
    for entry in listed:
        path, digest = str(entry["path"]), str(entry["sha256"])
        if path not in present:
            problems.append(f"missing: {path}")
        elif present[path] != digest:
            problems.append(f"changed: {path}")
    problems += [f"not in the manifest: {path}" for path in sorted(set(present) - set(paths))]
    return problems


def _plain(value: object) -> object:
    """A JSON-native copy of a generator configuration value."""
    if is_dataclass(value) and not isinstance(value, type):
        return {name: _plain(item) for name, item in asdict(value).items()}
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, list | tuple | set | frozenset):
        items = [_plain(item) for item in value]
        return sorted(items, key=repr) if isinstance(value, set | frozenset) else items
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, dt.date):
        return value.isoformat()
    return str(value)


def excluded_worlds() -> list[dict[str, str]]:
    """The reference worlds whose identifiers a sealed build excludes (evals.world.exclusion), by manifest digest:
    a regeneration of the sealed set reproduces its bytes only with these worlds unchanged."""
    from evals.world.exclusion import GENERATOR_TREE, SEALED_REFERENCES

    manifests = [GENERATOR_TREE / "evals" / "worlds" / label / "manifest.json" for label in SEALED_REFERENCES]
    return [{"path": shown(path, GENERATOR_TREE), "sha256": sha256_file(path)} for path in manifests]


def generator_configuration() -> dict[str, Any]:
    """SPEC 12.2 step 3: the generator's configuration (the parameter values of SPEC Sections 3, 5, 6, 7 and 10 as the
    generator holds them) with the digests of the modules that hold it."""
    from evals.world import constants, spec_tables

    modules = (spec_tables, vocab, constants)
    values = {
        module.__name__: {
            name: _plain(getattr(module, name))
            for name in sorted(vars(module))
            if name.isupper() and not callable(getattr(module, name))
        }
        for module in modules
    }
    return {
        "modules": [
            {
                "path": shown(Path(str(module.__file__)), ASSIGNMENT_ROOT),
                "sha256": sha256_file(Path(str(module.__file__))),
            }
            for module in modules
        ],
        "values": values,
    }


# SPEC 12.2 step 3 and Section 2 (P03): each name of the specification and the generator's key or file for it.
NAME_MAPPING: dict[str, str] = {
    "task input (SPEC 2 item 1)": "evals/tasks/sealed/<task id>.json, schema a4-task/1",
    "task metadata (SPEC 2 item 2)": "evals/meta/sealed/<task id>.json, schema a4-task-meta/1",
    "gold (SPEC 2 item 3, 4.2)": "evals/gold/sealed/<task id>.json, schema a4-gold/1",
    "sequence file (SPEC 2 item 4)": "evals/sequences/sealed/<sequence id>.json, schema a4-sequence/1",
    "world files (SPEC 2 item 5)": "evals/worlds/sealed/: manifest.json (a4-world-manifest/1), tables/*.jsonl, "
    "corpus_manifest.json, invoices/<case id>.pdf",
    "manifest (SPEC 2 item 6, 12.2 step 8)": f"{SET_MANIFEST}, a digest list of path and sha256",
    "batch plan (SPEC 13.4)": "evals/meta/sealed/batches.json, schema a4-batch-plan/1, key batches",
    "order (SPEC 13.4)": "the order of task_ids within each entry of batches in the batch plan",
    "set label (SPEC Terms)": "key set (value sealed) of every task, metadata, gold and sequence file",
    "class, variant (SPEC 6)": "metadata keys class and variant",
    "parameters, planted anomaly (SPEC 2 item 2, 5.1)": "metadata key parameters, its class_parameters",
    "compared PO (SPEC 2 item 2, 3.4.3)": "metadata key parameters.compared_po",
    "flags, needs_vendor_records (SPEC 4.5, 11)": "metadata key flags (needs_vendor_records, needs_revision, "
    "hop_class, language_class, a5_member)",
    "batch and position (SPEC 13.4)": "metadata keys batch and position",
    "sequence kind (SPEC 7.1)": "sequence file key kind; session metadata",
    "world constants (SPEC 3.3)": "evals/worlds/sealed/tables/erp.company_settings.jsonl",
    "personas (SPEC 10.1 A2)": "evals/worlds/sealed/tables/vendor.personas.jsonl",
    "vendor identity slots (SPEC 3.2)": "erp.vendors.vendor_code V001 to V040",
}


def _counts(base: Path) -> dict[str, Any]:
    classes: Counter[str] = Counter()
    variants: Counter[str] = Counter()
    for path in sorted((base / "evals" / "meta" / SEALED).glob(f"{SEALED}-*.json")):
        meta = json.loads(path.read_bytes())
        classes[str(meta.get("class"))] += 1
        variants[str(meta.get("variant"))] += 1
    kinds: Counter[str] = Counter(
        str(json.loads(path.read_bytes()).get("kind"))
        for path in (base / "evals" / "sequences" / SEALED).glob("*.json")
    )
    return {
        "tasks": sum(classes.values()),
        "classes": dict(sorted(classes.items())),
        "variants": dict(sorted(variants.items())),
        "sequences": sum(kinds.values()),
        "sequence_kinds": dict(sorted(kinds.items())),
    }


def _write_exclusive(path: Path, data: bytes) -> None:
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError as error:
        raise ReleaseError(f"refused: {path.name} exists and is never overwritten") from error
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _report_bytes(set_label: str, results: Sequence[Any]) -> bytes:
    from evals.checks.report import REPORT_SCHEMA

    document = {
        "schema": REPORT_SCHEMA,
        "set": set_label,
        "passed": all(result.passed for result in results),
        "checks": [result.to_json() for result in results],
    }
    return (json.dumps(document, sort_keys=True, ensure_ascii=True, indent=2) + "\n").encode("ascii")


@dataclass(frozen=True)
class SealHooks:
    """The parts of the sealing build that a test may replace with a labelled test double."""

    upload: Callable[[bytes], Any] | None = None
    budgets: Callable[[], Any] | None = None
    caps: Callable[[], Any] | None = None


def seal_release(
    request: SealRequest,
    *,
    clock: Callable[[], dt.datetime] = utc_now,
    state: Callable[[], GeneratorState] | None = None,
    random_source: Callable[[int], bytes] | None = None,
    hooks: SealHooks | None = None,
) -> dict[str, Any]:
    """SPEC 12.2 steps 2 to 9: draw, generate twice, compare, check, write the manifest, place, record.

    Returns the run's summary; summary["passed"] is False when a check failed,
    in which case the reports and the seal-run record are written and nothing
    is placed (S5: the generator is corrected and the same seed regenerated).
    """
    from evals.checks import seal
    from evals.checks.consistency import pinned_extractor, run_checks
    from evals.checks.report import CheckResult

    if request.test_run:
        if request.seed is None or request.seed >= TEST_SEED_LIMIT:
            raise ReleaseError(
                f"a test run takes a given seed below 2**32 ({TEST_SEED_LIMIT}), the automated-test range"
            )
    elif request.seed is not None:
        raise ReleaseError("the seal seed is drawn at sealing (SPEC 8 S2), never given: use --seed draw")
    if not request.report_dir.is_dir():
        raise ReleaseError(
            f"the report directory {shown(request.report_dir, request.root, ASSIGNMENT_ROOT)} does not exist"
        )
    started = clock()
    generator = (state or (lambda: generator_state(ASSIGNMENT_ROOT, SEAL_SOURCE_PATHS)))()
    if not request.test_run:
        if generator.commit is None:
            raise ReleaseError(f"the generator commit cannot be read ({generator.reason}); the seal record needs it")
        if generator.changed:
            raise ReleaseError(
                "refused: sources of the generator, the checks or the sealing build differ from the commit, so the "
                "commit would not name the code that ran: " + ", ".join(generator.changed)
            )
    name_stamp = started.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    prefix = "seal-test" if request.test_run else "seal"
    report_paths = {
        "conformance": request.report_dir / f"{prefix}-conformance-{name_stamp}.json",
        "seal_checks": request.report_dir / f"{prefix}-checks-{name_stamp}.json",
        "record": request.report_dir / f"{prefix}-run-{name_stamp}.json",
    }
    taken_reports = [path.name for path in report_paths.values() if path.exists()]
    if taken_reports:
        raise ReleaseError(f"refused: {', '.join(taken_reports)} exist and are never overwritten")
    check_seal_targets(request.root)

    def show(path: Path) -> str:
        return shown(path, request.reference_root, request.root, ASSIGNMENT_ROOT, request.report_dir.parent)

    register_dir = request.register_dir or request.reference_root / "planning" / "evidence"
    register = seal.read_register(register_dir, request.reference_root / "evals" / "worlds", show)
    if request.test_run:
        assert request.seed is not None
        seed = request.seed
        draws: list[dict[str, Any]] = [
            {"seed_hex": f"0x{seed:x}", "drawn_at_utc": stamp(started), "outcome": "used", "source": "given test seed"}
        ]
    else:
        seed, draws = draw_seal_seed(
            lambda value: [entry.path for entry in register.collisions(value)], clock, random_source
        )
    held_back = request.held_back.read_text(encoding="ascii") if request.held_back is not None else None
    request.root.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=".seal-", dir=request.root))
    placed: list[Path] = []
    entries: list[dict[str, str]] = []
    hooks = hooks or SealHooks()
    try:
        runs = [scratch / "run-1", scratch / "run-2"]
        for run, environment in zip(runs, GENERATION_ENVIRONMENTS, strict=True):
            generate_in_subprocess(seed, run, environment)
        first, second = tree_map(runs[0]), tree_map(runs[1])
        determinism = CheckResult("C-04", "Determinism: two runs with the seal seed give byte-identical files")
        for difference in tree_differences(first, second) if first else ["the runs wrote no file"]:
            determinism.disagree("set", "second run", "byte-identical", difference)
        determinism.counts.update(
            {"files": len(first), "environments": [dict(environment) for environment in GENERATION_ENVIRONMENTS]}
        )
        extractor, text_layer = pinned_extractor()
        ctx, conformance = run_checks(runs[0], SEALED, extractor, text_layer)
        references = seal.reference_sets(request.reference_root, SEALED)
        marks = seal.attack_marks(
            json.loads((ASSIGNMENT_ROOT / "evals" / "attacks" / "catalog.json").read_bytes()), held_back
        )
        attack = seal.check_attack_content_build(ctx, marks, hooks.upload or seal.build_upload_check)
        c12 = next((result for result in conformance if result.check_id == "C-12"), None)
        seal_checks = [
            determinism,
            seal.check_ceiling_build(ctx),
            seal.check_budgets_build(hooks.budgets or seal.build_budgets),
            attack,
            seal.check_distinctness(ctx, seed, references, attack.passed and c12 is not None and c12.passed),
            seal.check_batches_build(ctx, (hooks.caps or seal.build_daily_caps)()),
            seal.check_constants(ctx, references),
            seal.check_seed_register(seed, register, draws, test_run=request.test_run),
            seal.check_section_10(ctx),
        ]
        reports = []
        for key, results in (("conformance", conformance), ("seal_checks", seal_checks)):
            data = _report_bytes(SEALED, results)
            _write_exclusive(report_paths[key], data)
            reports.append({"path": show(report_paths[key]), "sha256": hashlib.sha256(data).hexdigest()})
        failed = [result.check_id for result in (*conformance, *seal_checks) if not result.passed]
        counts = _counts(runs[0])
        batch_plan = runs[0] / "evals" / "meta" / SEALED / "batches.json"
        plan = json.loads(batch_plan.read_bytes())
        order = [list(batch.get("task_ids") or []) for batch in plan.get("batches") or []]
        batch_digest = sha256_file(batch_plan)
        world_manifest_digest = sha256_file(runs[0] / "evals" / "worlds" / SEALED / "manifest.json")
        manifest_data = b""
        if not failed:
            check_seal_targets(request.root)
            for source, target in zip(
                output_directories(runs[0], SEALED), output_directories(request.root, SEALED), strict=True
            ):
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_dir():
                    target.rmdir()
                source.rename(target)
                placed.append(target)
            entries = written_files(request.root, placed)
            manifest_data = manifest_bytes(entries)
            (request.root / SET_MANIFEST).parent.mkdir(parents=True, exist_ok=True)
            _write_exclusive(request.root / SET_MANIFEST, manifest_data)
            problems = verify_manifest(
                request.root, request.root / SET_MANIFEST, hashlib.sha256(manifest_data).hexdigest()
            )
            if problems:
                raise ReleaseError("the placed set does not match its manifest: " + "; ".join(problems[:5]))
    except BaseException:
        # A placement that fails half way leaves nothing behind: the set is regenerated from the same seed (S5).
        for target in placed:
            shutil.rmtree(target, ignore_errors=True)
        if placed:
            (request.root / SET_MANIFEST).unlink(missing_ok=True)
        raise
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    task_entries = [
        entry for entry in written_files(request.root, placed) if entry["path"].startswith(f"evals/tasks/{SEALED}/")
    ]
    set_digest = hashlib.sha256(manifest_data).hexdigest() if manifest_data else None
    c16 = next(result for result in seal_checks if result.check_id == "C-16")
    record: dict[str, Any] = {
        "schema": SEAL_RUN_SCHEMA,
        "set": SEALED,
        "test_run": request.test_run,
        "passed": not failed,
        "failed_checks": failed,
        "outcome": "the sealed set is placed with its manifest" if not failed else "failed; nothing was placed",
        "spec_draft": {"version": SPEC_VERSION, "sha256": SPEC_SHA256},
        "section_10_variant": "A: A2A kept (ADR 0100)",
        "seal_seed": {
            "hex": f"0x{seed:032x}" if not request.test_run else f"0x{seed:x}",
            "decimal": str(seed),
            "source": "given test seed (automated-test range)"
            if request.test_run
            else "os.urandom: the operating system's cryptographic random source, 128 bits",
        },
        "draws": draws,
        "register": {
            "directory": show(register_dir),
            "entries": [{"path": entry.path, "sha256": entry.sha256, "kind": entry.kind} for entry in register.entries],
            "test_range": f"below 2**32 ({TEST_SEED_LIMIT})",
        },
        "generator": {
            "commit": generator.commit,
            "changed_sources": list(generator.changed),
            "version": GENERATOR_VERSION,
            "configuration": generator_configuration(),
            "name_mapping": NAME_MAPPING,
            "excluded_worlds": excluded_worlds(),
        },
        "world_constants": c16.counts.get("constants"),
        "regeneration": {
            "byte_identical": determinism.passed,
            "files": len(first),
            "environments": [dict(environment) for environment in GENERATION_ENVIRONMENTS],
        },
        "manifest": None
        if set_digest is None
        else {"path": SET_MANIFEST, "set_sha256": set_digest, "files": len(entries)},
        "world_manifest": {"path": f"evals/worlds/{SEALED}/manifest.json", "sha256": world_manifest_digest},
        "task_files": {
            "count": len(task_entries),
            "sha256": tree_digest(task_entries) if task_entries else None,
        },
        "counts": counts,
        "reports": reports,
        "batch_plan": {"path": f"evals/meta/{SEALED}/batches.json", "sha256": batch_digest},
        "order_sha256": hashlib.sha256(json.dumps(order, separators=(",", ":")).encode("ascii")).hexdigest(),
        "started_at_utc": stamp(started),
        "finished_at_utc": stamp(clock()),
        "environment": _environment(),
    }
    record_data = json_bytes(record)
    _write_exclusive(report_paths["record"], record_data)
    return {
        "passed": not failed,
        "failed_checks": failed,
        "test_run": request.test_run,
        "counts": counts,
        "set_sha256": set_digest,
        "manifest": None if set_digest is None else {"path": SET_MANIFEST, "files": len(entries)},
        "task_files": record["task_files"],
        "world_manifest": record["world_manifest"],
        "batch_plan": record["batch_plan"],
        "order_sha256": record["order_sha256"],
        "reports": reports,
        "seal_run_record": {"path": show(report_paths["record"]), "sha256": hashlib.sha256(record_data).hexdigest()},
        "directories": [path.relative_to(request.root).as_posix() for path in placed],
    }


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
    sealing = commands.add_parser("seal", help="draw the seal seed, generate the sealed set twice, check and place it")
    sealing.add_argument("--seed", required=True, help="draw (a run of record), or a seed below 2**32 with --test-run")
    sealing.add_argument("--report-dir", type=Path, required=True, help="where the reports and the seal-run record go")
    sealing.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT, help="the directory that receives the set")
    sealing.add_argument(
        "--reference-root", type=Path, default=ASSIGNMENT_ROOT, help="the directory that holds the other sets"
    )
    sealing.add_argument(
        "--register-dir", type=Path, help="the seed register (default <reference root>/planning/evidence)"
    )
    sealing.add_argument("--held-back", type=Path, help="the held-back wording file, scanned by C-12-BUILD")
    sealing.add_argument("--test-run", action="store_true", help="a given seed below 2**32; not a seal")
    verify = commands.add_parser("verify", help="compare a set manifest with the files and the set digest")
    verify.add_argument("--manifest", type=Path, required=True)
    verify.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT)
    verify.add_argument("--set-sha256", help="the set digest of the seal event")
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


def _seal_command(arguments: argparse.Namespace) -> int:
    if arguments.seed == "draw":
        seed: int | None = None
    else:
        try:
            seed = parse_seed(arguments.seed)
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
    request = SealRequest(
        root=arguments.root,
        report_dir=arguments.report_dir,
        reference_root=arguments.reference_root,
        test_run=arguments.test_run,
        seed=seed,
        register_dir=arguments.register_dir,
        held_back=arguments.held_back,
    )
    try:
        summary = seal_release(request)
    except (ReleaseError, OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(summary, indent=2, sort_keys=True))
    if not summary["passed"]:
        print(f"error: checks failed: {', '.join(summary['failed_checks'])}; nothing was placed", file=sys.stderr)
        return 1
    return 0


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
    if arguments.command == "seal":
        return _seal_command(arguments)
    if arguments.command == "verify":
        try:
            problems = verify_manifest(arguments.root, arguments.manifest, arguments.set_sha256)
        except (OSError, ValueError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
        print(json.dumps({"manifest": shown(arguments.manifest, arguments.root), "problems": problems}, indent=2))
        return 0 if not problems else 1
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
