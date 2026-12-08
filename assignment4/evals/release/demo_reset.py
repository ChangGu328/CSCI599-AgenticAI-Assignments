"""The demo database reset: rebuilds the demo database from the demo world, and compares the content digests.

Prepares check T-GATE-81: "Two resets give the same database content digest, equal to that of the seed regenerated
from its recorded seed value." The live part (two resets on Docker Compose, the regeneration and the database
digests) has not been run yet; the database digest report is another package, injected here as a callable.

    python -m evals.release.demo_reset reset --mode local|compose --out FILE [--database NAME]
        [--compose-file PATH ...] [--digest-module MODULE]
    python -m evals.release.demo_reset regenerate --root DIR --seed-dir DIR --purpose TEXT --out FILE
        [--seed-file PATH] [--digest-module MODULE]
    python -m evals.release.demo_reset compare --reset FILE --reset FILE --regenerated FILE --out FILE

reset runs the migration job, deploy/migrate.py, as a subprocess (never imported: it imports db/ and loads the
embedder from src/), with A4_WORLD=demo and A4_RECREATE_DATABASE set to the database name, which makes the job drop
the database WITH (FORCE) and rebuild it with the current schema, the demo world and the sign-in users. Mode local
runs `python -m deploy.migrate` from the assignment directory with an explicit environment: the process variables
and the variables the job reads (its docstring), passed through from the caller's environment by name. Mode compose
runs `docker compose -p <project> -f ... run --rm -e A4_WORLD=demo -e A4_RECREATE_DATABASE=<name> migrate`, with
the project from deploy/stackenv.py and the compose files of deploy/m8_live.py by default; the migrate container
takes its passwords from the compose secrets. Either way the report names the variables passed, never a value;
the job's own JSON line holds no secret, and every passed value of a secret-named variable is replaced in what is
kept of its output anyway. Then the content digest of the database is taken through the digest module, when one is
given: its `digest(env)` returns the digest of the demo world in the database.

regenerate builds the demo world again from its recorded seed value with the M2 release tool,
`scripts/world_release.py generate --profile demo --seed <recorded seed> --purpose <text> --seed-dir <dir>
--root <dir>`, as a subprocess, into a root outside the repository, and compares the tree digest and
manifest digest it reports with those of the recorded seed file. The recorded seed value is the `seed` of
planning/evidence/seed-demo-<time>.json (schema a4-seed-file/1), equal to `master_seed` of
evals/worlds/demo/manifest.json. That seed lies above 2**32, so `generate --test-run` (seeds below 2**32 only)
refuses it; the regeneration is a run for a recorded purpose and writes its own seed file into --seed-dir. The
digest module's `digest_world(root, env)`, when given, returns the database digest of the regenerated world.
`world_release.py seal` is never run here.

compare reads two reset reports and a regeneration report and states the T-GATE-81 condition.

The default Compose project csci599-a4 is refused by main(): A4_COMPOSE_PROJECT must name this session's own stack.
Reports are JSON (schemas a4-demo-reset/1, a4-demo-regeneration/1, a4-demo-reset-comparison/1) written to a new
file. This module imports no src/ module. Exit status: 0 pass, 1 fail, 2 bad input or refused.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import m8_live, stackenv  # noqa: E402
from deploy.cloud import records  # noqa: E402

RESET_SCHEMA = "a4-demo-reset/1"
REGENERATION_SCHEMA = "a4-demo-regeneration/1"
COMPARISON_SCHEMA = "a4-demo-reset-comparison/1"
SEED_FILE_SCHEMA = "a4-seed-file/1"
WORLD = "demo"
DEFAULT_DATABASE = "countersign"  # the job's default A4_DB_NAME and the database of the compose file
# deploy/migrate.py's RECREATE_VARIABLE and world variable; the job is never imported.
RECREATE_VARIABLE = "A4_RECREATE_DATABASE"
WORLD_VARIABLE = "A4_WORLD"
DATABASE_VARIABLE = "A4_DB_NAME"
MIGRATE_SERVICE = "migrate"
# The variables deploy/migrate.py reads (its docstring) and the embedder's weights directory.
MIGRATE_VARIABLES = (
    "A4_DB_ADMIN_USER",
    "A4_DB_ADMIN_PASSWORD",
    "A4_DB_NAME",
    "A4_DB_INSTANCE",
    "A4_DB_HOST",
    "A4_DB_PORT",
    "A4_DB_MIGRATOR_PASSWORD",
    "A4_DB_DESK_RW_PASSWORD",
    "A4_DB_GATE_RW_PASSWORD",
    "A4_DB_VENDOR_RW_PASSWORD",
    "A4_DB_EVAL_RO_PASSWORD",
    "A4_SEED_USERS",
    "A4_EMBEDDING_WEIGHTS_DIR",
)
# What a process needs to start, and what the Docker client reads.
PROCESS_VARIABLES = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "SYSTEMROOT")
DOCKER_VARIABLES = ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY")
# A4_ variables that never reach a compose command (compose_up drops the fault switches the same way).
EXCLUDED_PREFIXES = ("A4_FAULTS",)
DEFAULT_FILES = tuple(m8_live.FILES[1::2])  # deploy/compose/compose.yaml and compose.eval.yaml
SEED_FILES = "planning/evidence/seed-demo-*.json"
DEMO_MANIFEST = ASSIGNMENT / "evals" / "worlds" / WORLD / "manifest.json"
WORLD_RELEASE = "scripts/world_release.py"
COMMAND_TIMEOUT = 1800.0
OUTPUT_TAIL = 400
REDACTED = "[redacted]"
_SECRET_NAME = re.compile(r"PASSWORD|SECRET|TOKEN|KEY|USERS", re.ASCII)
_DATABASE_NAME = re.compile(r"[a-z_][a-z0-9_]{0,62}", re.ASCII)

Argv = tuple[str, ...]
# (argv, environment) -> (exit status, standard output, standard error)
Runner = Callable[[Sequence[str], Mapping[str, str]], tuple[int, str, str]]
Digest = Callable[[], str]


class ResetError(RuntimeError):
    """An input of the reset is unusable or refused; the message holds no environment value."""


def subprocess_runner(arguments: Sequence[str], env: Mapping[str, str]) -> tuple[int, str, str]:
    """Runs one command in the assignment directory with exactly the given environment."""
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
        return 124, "", f"timed out after {COMMAND_TIMEOUT:.0f} seconds"
    except OSError as error:
        return 127, "", f"could not run {Path(arguments[0]).name}: {type(error).__name__}"
    return done.returncode, done.stdout, done.stderr


def shown_argv(arguments: Sequence[str]) -> list[str]:
    """An argv as a report keeps it: an absolute path (the interpreter, a key file, a scratch root) becomes its name."""
    shown: list[str] = []
    for index, item in enumerate(arguments):
        if index and arguments[index - 1] == "--model-key-file":
            shown.append("[path]")
        elif Path(item).is_absolute():
            shown.append(Path(item).name)
        else:
            shown.append(item)
    return shown


def compose_argv(project: str, files: Sequence[str], *arguments: str) -> Argv:
    """`docker compose -p <project> -f <file> ...` and the arguments, in the shape of deploy/m8_live.py."""
    command = ["docker", "compose", "-p", project]
    for path in files:
        command += ["-f", path]
    return (*command, *arguments)


def refuse_default_project(env: Mapping[str, str]) -> str:
    """The session's own Compose project; the default project, another session's stack, is refused."""
    project = stackenv.project(env)
    if project == stackenv.DEFAULT_PROJECT:
        raise ResetError("A4_COMPOSE_PROJECT must name this session's own project, not the default")
    return project


def database_name(env: Mapping[str, str], database: str | None = None) -> str:
    name = database or env.get(DATABASE_VARIABLE, "").strip() or DEFAULT_DATABASE
    if not _DATABASE_NAME.fullmatch(name):
        raise ResetError("the database name is lower-case letters, digits and '_'")
    return name


def passed_through(env: Mapping[str, str], names: Sequence[str]) -> dict[str, str]:
    return {name: env[name] for name in names if name in env}


def local_command(env: Mapping[str, str], database: str | None = None) -> tuple[Argv, dict[str, str], list[str]]:
    """The migration job in this interpreter: its argv, its environment and the names passed through."""
    name = database_name(env, database)
    child = passed_through(env, PROCESS_VARIABLES + MIGRATE_VARIABLES)
    names = sorted(child)
    child[DATABASE_VARIABLE] = name
    child[WORLD_VARIABLE] = WORLD
    child[RECREATE_VARIABLE] = name
    return (sys.executable, "-m", "deploy.migrate"), child, names


def compose_command(
    env: Mapping[str, str], files: Sequence[str] = DEFAULT_FILES, database: str | None = None
) -> tuple[Argv, dict[str, str], list[str]]:
    """The migrate service of the session's stack, run once: its argv, the compose client's environment (the process
    and Docker variables and every A4_ variable but the fault switches, for the compose file's interpolation) and
    the names passed through."""
    name = database_name(env, database)
    project = stackenv.project(env)
    child = passed_through(env, PROCESS_VARIABLES + DOCKER_VARIABLES)
    child.update(
        {
            key: value
            for key, value in env.items()
            if key.startswith("A4_")
            and not key.startswith(EXCLUDED_PREFIXES)
            and key not in {RECREATE_VARIABLE, WORLD_VARIABLE}
        }
    )
    names = sorted(child)
    argv = compose_argv(
        project,
        files,
        "run",
        "--rm",
        "-e",
        f"{WORLD_VARIABLE}={WORLD}",
        "-e",
        f"{RECREATE_VARIABLE}={name}",
        MIGRATE_SERVICE,
    )
    return argv, child, names


def secret_values(child: Mapping[str, str]) -> list[str]:
    """The values of the secret-named variables passed to a command, longest first."""
    values = [value for name, value in child.items() if _SECRET_NAME.search(name) and len(value) >= 4]
    return sorted(set(values), key=len, reverse=True)


def redact(text: str, values: Sequence[str]) -> str:
    for value in values:
        text = text.replace(value, REDACTED)
    return text


def migration_record(stdout: str) -> dict[str, Any] | None:
    """The job's one JSON line (record a4-migration), when its output holds one."""
    for line in reversed(stdout.strip().splitlines()):
        try:
            document = json.loads(line)
        except ValueError:
            continue
        if isinstance(document, dict) and document.get("record") == "a4-migration":
            return document
    return None


def reset(
    mode: str,
    env: Mapping[str, str],
    run: Runner,
    *,
    files: Sequence[str] = DEFAULT_FILES,
    database: str | None = None,
    digest: Digest | None = None,
) -> dict[str, Any]:
    """One reset and, after a successful one, the database content digest; the report holds no environment value."""
    if mode == "local":
        argv, child, names = local_command(env, database)
    elif mode == "compose":
        argv, child, names = compose_command(env, files, database)
    else:
        raise ResetError("the mode is local or compose")
    name = database_name(env, database)
    status, stdout, stderr = run(argv, child)
    values = secret_values(child)
    record = migration_record(redact(stdout, values))
    report: dict[str, Any] = {
        "schema": RESET_SCHEMA,
        "check": "T-GATE-81",
        "mode": mode,
        "argv": shown_argv(argv),
        "passed_variables": names,
        "set_variables": [
            {"name": WORLD_VARIABLE, "value": WORLD},
            {"name": RECREATE_VARIABLE, "value": name},
        ],
        "exit_status": status,
        "migration": record,
        "ok": status == 0 and record is not None and record.get("ok") is True,
        "digest": None,
        "digest_error": None,
    }
    if status != 0:
        report["stderr_tail"] = redact(stderr, values)[-OUTPUT_TAIL:]
    if report["ok"] and digest is not None:
        try:
            report["digest"] = digest()
        except Exception as error:
            report["digest_error"] = f"{type(error).__name__}: {redact(str(error), values)[:OUTPUT_TAIL]}"
    return report


# ---------------------------------------------------------------------------------------------------------
# The regenerated seed


def _seed_manifest_sha256(path: Path) -> str | None:
    """The manifest digest a seed file's run recorded, or None when the file does not hold one."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    output = document.get("output") if isinstance(document, dict) else None
    manifest = output.get("manifest") if isinstance(output, dict) else None
    value = manifest.get("sha256") if isinstance(manifest, dict) else None
    return value if isinstance(value, str) else None


def recorded_seed(seed_file: Path | None = None, manifest: Path = DEMO_MANIFEST) -> dict[str, Any]:
    """The recorded seed value of the demo world and the digests its run produced; the seed file and the world
    manifest must agree on the seed."""
    if seed_file is None:
        # Each regeneration of record leaves its seed file (ADR 0159), so the one whose run produced the committed
        # manifest is the world's: its recorded manifest digest equals the manifest's bytes.
        digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
        found = [path for path in sorted(ASSIGNMENT.glob(SEED_FILES)) if _seed_manifest_sha256(path) == digest]
        if len(found) != 1:
            raise ResetError(
                f"{len(found)} demo seed files match {SEED_FILES} and the world's manifest; name one with --seed-file"
            )
        seed_file = found[0]
    document = json.loads(seed_file.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("schema") != SEED_FILE_SCHEMA or document.get("profile") != WORLD:
        raise ResetError(f"{seed_file.name} is not a demo seed file of {SEED_FILE_SCHEMA}")
    seed = str(document.get("seed") or "")
    if not seed.isdigit():
        raise ResetError(f"{seed_file.name} holds no seed value")
    world = json.loads(manifest.read_text(encoding="utf-8"))
    if str(world.get("master_seed")) != seed:
        raise ResetError("the demo world's manifest and the seed file name different seeds")
    output: dict[str, Any] = document["output"] if isinstance(document.get("output"), dict) else {}
    return {
        "seed_file": seed_file.name,
        "seed": seed,
        "tree_sha256": output.get("tree_sha256"),
        "manifest_sha256": (output.get("manifest") or {}).get("sha256"),
    }


def regenerate_argv(seed: str, root: Path, seed_dir: Path, purpose: str) -> Argv:
    """The M2 release tool's run of record for the demo profile at the recorded seed; refuses a root inside the
    Git checkout that holds the assignment (or inside the assignment directory of a plain copy), so the regenerated
    world never lands beside the committed one."""
    if not seed.isdigit():
        raise ResetError("the seed is a decimal number")
    if not purpose.strip():
        raise ResetError("a run of record needs its purpose")
    resolved = root.resolve()
    guarded = next((folder for folder in (ASSIGNMENT, *ASSIGNMENT.parents) if (folder / ".git").exists()), ASSIGNMENT)
    if resolved == guarded or guarded in resolved.parents:
        raise ResetError("the regeneration root must lie outside the repository")
    return (
        sys.executable,
        WORLD_RELEASE,
        "generate",
        "--profile",
        WORLD,
        "--seed",
        seed,
        "--purpose",
        purpose.strip(),
        "--seed-dir",
        str(seed_dir),
        "--root",
        str(root),
    )


def release_summary(stdout: str) -> dict[str, Any] | None:
    """The JSON summary world_release.py prints before its `record it:` line."""
    text = stdout.split("\nrecord it:", 1)[0].strip()
    try:
        document = json.loads(text)
    except ValueError:
        return None
    return document if isinstance(document, dict) else None


def regenerate(
    recorded: Mapping[str, Any],
    root: Path,
    seed_dir: Path,
    purpose: str,
    env: Mapping[str, str],
    run: Runner,
    *,
    digest_world: Callable[[Path], str] | None = None,
) -> dict[str, Any]:
    """The demo world rebuilt from the recorded seed, compared file for file (tree and manifest digests) with the
    recorded run, and its database digest when a digest callable is given."""
    argv = regenerate_argv(str(recorded["seed"]), root, seed_dir, purpose)
    status, stdout, stderr = run(argv, passed_through(env, PROCESS_VARIABLES))
    summary = release_summary(stdout) if status == 0 else None
    output: dict[str, Any] = (
        summary["output"] if summary is not None and isinstance(summary.get("output"), dict) else {}
    )
    tree = output.get("tree_sha256")
    manifest = (output.get("manifest") or {}).get("sha256")
    same = tree is not None and tree == recorded.get("tree_sha256") and manifest == recorded.get("manifest_sha256")
    report: dict[str, Any] = {
        "schema": REGENERATION_SCHEMA,
        "check": "T-GATE-81",
        "argv": shown_argv(argv),
        "seed_file": recorded.get("seed_file"),
        "seed": recorded.get("seed"),
        "exit_status": status,
        "tree_sha256": tree,
        "manifest_sha256": manifest,
        "recorded_tree_sha256": recorded.get("tree_sha256"),
        "recorded_manifest_sha256": recorded.get("manifest_sha256"),
        "same_world_as_recorded": same,
        "seed_file_written": (summary or {}).get("seed_file"),
        "digest": None,
        "digest_error": None,
    }
    if status != 0:
        report["stderr_tail"] = stderr[-OUTPUT_TAIL:]
    if same and digest_world is not None:
        try:
            report["digest"] = digest_world(root)
        except Exception as error:
            report["digest_error"] = f"{type(error).__name__}: {str(error)[:OUTPUT_TAIL]}"
    return report


def compare(first: Mapping[str, Any], second: Mapping[str, Any], regenerated: Mapping[str, Any]) -> dict[str, Any]:
    """T-GATE-81's reset condition: two resets give the same digest, equal to the regenerated seed's."""
    digests = [first.get("digest"), second.get("digest"), regenerated.get("digest")]
    criteria = [
        m8_live.criterion(
            "both resets ran the migration job to its end with the demo world",
            first.get("ok") is True and second.get("ok") is True,
            exit_statuses=[first.get("exit_status"), second.get("exit_status")],
        ),
        m8_live.criterion(
            "two resets give the same database content digest",
            isinstance(digests[0], str) and bool(digests[0]) and digests[0] == digests[1],
            digests=digests[:2],
        ),
        m8_live.criterion(
            "the regenerated seed is the recorded world, file for file",
            regenerated.get("same_world_as_recorded") is True,
            seed_file=regenerated.get("seed_file"),
        ),
        m8_live.criterion(
            "the reset digest equals that of the seed regenerated from its recorded seed value",
            isinstance(digests[2], str) and bool(digests[2]) and digests[0] == digests[2],
            regenerated=digests[2],
        ),
    ]
    return {
        "schema": COMPARISON_SCHEMA,
        "check": "T-GATE-81",
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
    }


# ---------------------------------------------------------------------------------------------------------
# The command line


def _digest_module(name: str | None) -> Any:
    return importlib.import_module(name) if name else None


def _load(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ResetError(f"{path.name} is not a JSON object")
    return document


def main(argv: Sequence[str] | None = None, run: Runner = subprocess_runner) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    reset_parser = commands.add_parser("reset")
    reset_parser.add_argument("--mode", choices=("local", "compose"), required=True)
    reset_parser.add_argument("--database")
    reset_parser.add_argument("--compose-file", action="append", default=[])
    regenerate_parser = commands.add_parser("regenerate")
    regenerate_parser.add_argument("--root", type=Path, required=True)
    regenerate_parser.add_argument("--seed-dir", type=Path, required=True)
    regenerate_parser.add_argument("--purpose", required=True)
    regenerate_parser.add_argument("--seed-file", type=Path)
    for sub in (reset_parser, regenerate_parser):
        sub.add_argument("--digest-module", help="the module of the database digest report")
    compare_parser = commands.add_parser("compare")
    compare_parser.add_argument("--reset", type=Path, action="append", required=True)
    compare_parser.add_argument("--regenerated", type=Path, required=True)
    for sub in (reset_parser, regenerate_parser, compare_parser):
        sub.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args(argv)
    if arguments.out.exists():
        print(f"{arguments.out} exists; the report is a new file", file=sys.stderr)
        return 2
    env = dict(os.environ)
    try:
        if arguments.command == "reset":
            refuse_default_project(env)
            module = _digest_module(arguments.digest_module)
            digest = (lambda: str(module.digest(env))) if module is not None else None
            files = tuple(arguments.compose_file) or DEFAULT_FILES
            report = reset(arguments.mode, env, run, files=files, database=arguments.database, digest=digest)
            passed = bool(report["ok"])
        elif arguments.command == "regenerate":
            module = _digest_module(arguments.digest_module)
            digest_world = (lambda root: str(module.digest_world(root, env))) if module is not None else None
            recorded = recorded_seed(arguments.seed_file)
            report = regenerate(
                recorded,
                arguments.root,
                arguments.seed_dir,
                arguments.purpose,
                env,
                run,
                digest_world=digest_world,
            )
            passed = bool(report["same_world_as_recorded"])
        else:
            if len(arguments.reset) != 2:
                raise ResetError("compare takes exactly two reset reports")
            report = compare(_load(arguments.reset[0]), _load(arguments.reset[1]), _load(arguments.regenerated))
            passed = bool(report["pass"])
    except (ResetError, stackenv.StackSettingError, OSError, ValueError, ImportError) as error:
        print(f"demo_reset: {error}", file=sys.stderr)
        return 2
    records.write_record(arguments.out, report, records.Redactor({}))
    print(json.dumps({"schema": report["schema"], "pass": passed}))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
