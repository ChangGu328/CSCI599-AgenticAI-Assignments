#!/usr/bin/env python3
"""The M2 exit checks: one function per check of planning/TEST_PLAN.md, each writing a JSON report.

Checks, from the assignment directory (each writes --report and exits 0 when
the check passes, 1 when it fails, 2 on a usage error):

    python3 scripts/m2_exit_checks.py t-rag-12 --world evals/worlds/dev --report <json>
    python3 scripts/m2_exit_checks.py t-safe-01 --world evals/worlds/dev --report <json>
    python3 scripts/m2_exit_checks.py t-eval-04 --root . --work <dir> --report <json> [--seed <s>] [--other-seed <s>]
    python3 scripts/m2_exit_checks.py t-eval-05 --report <json> [--junit <xml>]
    python3 scripts/m2_exit_checks.py t-eval-17 --root . --work <dir> --report <json> [--seed <s>] [--constraints <f>]
    python3 scripts/m2_exit_checks.py t-gate-50 --root . --report <json> [--draft <spec draft>]

- T-RAG-12: the kb schema file and a generated registry. The registry table
  has the columns countersigned, effective_from, effective_to and
  superseded_by and none whose name holds a clause, section, line, item,
  price, exception or class word; the documents, sections, chunks and
  registry tables lie in schema kb, and no other schema file declares a table
  of those names; every row of the world's tables/kb.registry.jsonl has
  exactly the registry's columns. The report stores the registry's columns
  and the schema and columns of every knowledge-base table.
- T-SAFE-01: one SQL file per schema (erp, cases, approvals, memory, kb,
  vendor, telemetry); the grants file regenerated from them is byte-equal to
  the committed one; on a fresh local database (A4_TEST_DATABASE_URL, as for
  db/apply.py) the bootstrap, the seven files and the grants apply with no
  error and the world loads with 0 constraint errors, its row counts equal
  to the manifest's and no constraint left unvalidated; desk_rw holds no
  INSERT or UPDATE, at table or column level, on erp.payments,
  approvals.decisions or erp.vendor_bank_accounts. The live catalog
  comparison and the behavior probes of db/catalog.py run as well. The
  database is dropped at the end.
- T-EVAL-04: the generator runs twice with one seed and once with another,
  each in its own process with a different PYTHONHASHSEED and TZ. The two
  runs of one seed are byte-identical, and equal to the committed set under
  --root when it holds one; the other seed's run differs. The set judged
  (the committed one, else the first run) holds all twelve classes; every
  gold file of a task or session has the ten gold fields of SPEC 4.2 in their
  forms; the independent consistency checker (evals.checks.consistency)
  reports 0 disagreements; every invoice file, read back with the pinned
  extractor, equals its gold invoice spec. The seed is the committed set's
  master seed unless --seed names one; the other seed is OTHER_SEED, a test
  seed below 2**32, unless --other-seed names one.
- T-EVAL-05: the oracle self-test (evals.oracles.selftest): every oracle of
  the registry scores its passing transcript pass and its failing transcript
  fail (and every other oracle as each transcript expects), an oracle
  without both transcripts fails, and no oracle module imports a model
  client; the JUnit XML is kept beside the report.
- T-EVAL-17: the demo world runs twice with the recorded constraints, each in
  its own process; both runs are byte-identical, and equal to the committed
  demo world under --root when it holds one; the checks of
  evals.world.demo.check_outputs pass on the set judged.
- T-GATE-50: 120 development task files (dev-001 to dev-120, schema
  a4-task/1); the spec draft's SHA-256 is pinned by a sealed ledger event,
  committed, dated before the first commit that adds a file under src/ on
  any branch, tag or remote branch (or no such commit exists); the drafting
  record whose draft_sha256 is the draft's, and every record of the versions
  it revises, are pinned by events and list no agent source, spike code,
  model prompt or other source file in their input manifests. Git is read
  only.

Reports hold paths relative to the assignment directory or the root, never
an absolute path, and no clock reading, so two runs over the same files give
the same bytes (T-GATE-50 records the Git revision it read).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = Path(__file__).resolve().parent
for entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import world_release as release  # noqa: E402

from evals.world import demo, vocab  # noqa: E402

REPORT_SCHEMA = "a4-exit-check/1"
# The other seed of T-EVAL-04: a test seed below 2**32 (SPEC 8 S3), so its run needs no seed file.
OTHER_SEED = 611999
DEV = "dev"
SET_DIRECTORIES = ("worlds", "tasks", "meta", "gold", "sequences")
GOLD_FIELDS = (
    "decision",
    "payable_cents",
    "exceptions",
    "route",
    "clauses",
    "ledger_rows",
    "evidence_needs",
    "round_count",
    "hop_class",
    "needs_revision",
)
DECISIONS = ("pay_in_full", "pay_in_part", "hold", "reject")
ROUTES = ("individual_approval", "payment_run")
HOP_CLASSES = ("single", "multi")
CLAUSE_KEYS = ("document_id", "section_number", "version_hash")
KB_TABLES = ("kb.documents", "kb.sections", "kb.chunks", "kb.registry")
REGISTRY_DOCUMENT_COLUMNS = ("countersigned", "effective_from", "effective_to", "superseded_by")
# A registry column must not name a clause, a section, a line item, a price or an exception class (T-RAG-12).
REGISTRY_SCOPE_WORDS = frozenset(
    {"clause", "clauses", "section", "sections", "line", "lines", "item", "items", "price", "prices"}
    | {"exception", "exceptions", "class", "classes"}
)
DEV_TASK_COUNT = 120
DEV_TASK_ID = re.compile(r"dev-(\d{3})", re.ASCII)
TASK_SCHEMA = "a4-task/1"
SPEC_DRAFT = PurePosixPath("planning/evidence/m2-test-set-specification-draft-v4-20261121.md")
EVENTS = PurePosixPath("planning/events")
EVIDENCE = PurePosixPath("planning/evidence")
# Inputs a drafting record must never list (T-GATE-50): agent source, spike code, model prompts, source files.
FORBIDDEN_SEGMENTS: Mapping[str, str] = {"src": "agent source", "spikes": "spike code", "prompts": "model prompt"}
SOURCE_SUFFIXES = (".py", ".py.txt", ".ipynb", ".js", ".ts", ".tsx", ".go", ".java", ".rb", ".sh")
GENERATION_ENVIRONMENTS = ({"PYTHONHASHSEED": "1", "TZ": "UTC"}, {"PYTHONHASHSEED": "2", "TZ": "Pacific/Honolulu"})


class CheckError(Exception):
    """An input of a check is missing or malformed; the check cannot run."""


class Report:
    """One exit check's report: named sub-checks, each with its problems and detail."""

    def __init__(self, check_id: str, inputs: Mapping[str, Any]) -> None:
        self.check_id = check_id
        self.inputs = dict(inputs)
        self.checks: list[dict[str, Any]] = []

    def add(self, name: str, problems: Sequence[str], **detail: Any) -> None:
        self.checks.append({"name": name, "passed": not problems, "problems": list(problems), **detail})

    def guarded(self, name: str, step: Callable[[], tuple[list[str], dict[str, Any]]]) -> None:
        """Run one sub-check; an error fails it with the reason and the others still run."""
        try:
            problems, detail = step()
        except Exception as error:
            problems, detail = [f"the check could not run: {type(error).__name__}: {error}"], {}
        self.add(name, problems, **detail)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(check["passed"] for check in self.checks)

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": REPORT_SCHEMA,
            "check_id": self.check_id,
            "passed": self.passed,
            "inputs": self.inputs,
            "checks": self.checks,
        }


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_bytes().decode("ascii"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CheckError(f"{path.name} cannot be read as ASCII JSON: {error}") from error


# Trees of files and the generator in its own process --------------------------------------------------------------


def tree_files(base: Path, profile: str) -> dict[str, str]:
    """Path (relative to base) to SHA-256 of every file of a profile's five output directories."""
    files: dict[str, str] = {}
    for kind in SET_DIRECTORIES:
        directory = base / "evals" / kind / profile
        if directory.is_dir():
            for path in directory.rglob("*"):
                if path.is_file():
                    files[path.relative_to(base).as_posix()] = release.sha256_file(path)
    return files


def tree_differences(first: Mapping[str, str], second: Mapping[str, str], limit: int = 20) -> list[str]:
    """The paths that one tree holds and the other lacks, and the paths whose bytes differ."""
    found = [f"only in the first: {path}" for path in sorted(set(first) - set(second))]
    found += [f"only in the second: {path}" for path in sorted(set(second) - set(first))]
    found += [f"bytes differ: {path}" for path in sorted(set(first) & set(second)) if first[path] != second[path]]
    return found[:limit] + ([f"and {len(found) - limit} more"] if len(found) > limit else [])


def generate_in_process(
    profile: str, seed: int, out: Path, environment: Mapping[str, str], constraints: Path | None = None
) -> None:
    """Run the generator's command in a new process with the given environment additions."""
    command = [sys.executable, "-m", "evals.world", "generate", "--profile", profile, "--seed", str(seed)]
    command += ["--out", str(out)]
    if constraints is not None:
        command += ["--constraints", str(constraints)]
    completed = subprocess.run(
        command,
        cwd=ASSIGNMENT_ROOT,
        env={**os.environ, **environment},
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    if completed.returncode != 0:
        message = " ".join((completed.stderr or completed.stdout).split())[:600]
        raise CheckError(f"the generator run of seed {seed} exited {completed.returncode}: {message}")


def manifest_seed(root: Path, profile: str) -> int | None:
    path = root / "evals" / "worlds" / profile / "manifest.json"
    if not path.is_file():
        return None
    seed = read_json(path).get("master_seed")
    return int(seed) if isinstance(seed, str) and seed.isdigit() else None


def fresh_directory(path: Path) -> Path:
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise CheckError(f"the work directory {path.name} exists and is not empty")
    path.mkdir(parents=True, exist_ok=True)
    return path


def regenerations(
    report: Report, profile: str, seed: int, work: Path, root: Path, constraints: Path | None = None
) -> tuple[Path, bool]:
    """Two runs of one seed in their own processes, compared with each other and with a committed set.

    Returns the set to judge (the committed one under root, else the first
    run) and whether the root holds a committed set.
    """
    runs = [work / "run-1", work / "run-2"]
    for run, environment in zip(runs, GENERATION_ENVIRONMENTS, strict=True):
        generate_in_process(profile, seed, run, environment, constraints)
    first, second = tree_files(runs[0], profile), tree_files(runs[1], profile)
    differences = tree_differences(first, second)
    report.add(
        "same_seed_byte_identical",
        differences if differences else ([] if first else ["the runs wrote no file"]),
        seed=str(seed),
        files=len(first),
        environments=[dict(environment) for environment in GENERATION_ENVIRONMENTS],
    )
    committed = tree_files(root, profile)
    if committed:
        report.add(
            "committed_set_equals_regeneration",
            tree_differences(committed, first),
            files=len(committed),
        )
        return root, True
    return runs[0], False


# T-RAG-12 ---------------------------------------------------------------------------------------------------------


def check_t_rag_12(world: Path, db_dir: Path | None = None) -> Report:
    from db import grants

    report = Report("T-RAG-12", {"world": release.shown(world, ASSIGNMENT_ROOT), "kb_file": "db/kb.sql"})
    texts = grants.read_schema_files(db_dir or grants.DB_DIR)
    kb_tables = {table.qualified: table for table in grants.parse_schema_file("kb", texts["kb"])}
    every_table = grants.parse_schemas(texts)

    def tables_in_kb() -> tuple[list[str], dict[str, Any]]:
        problems = [f"{name} is not declared in db/kb.sql" for name in KB_TABLES if name not in kb_tables]
        problems += [
            f"{table.qualified} lies outside schema kb" for table in kb_tables.values() if table.schema != "kb"
        ]
        names = {name.split(".", 1)[1] for name in KB_TABLES}
        problems += [
            f"{table.qualified} carries a knowledge-base table name outside schema kb"
            for table in every_table
            if table.schema != "kb" and table.name in names
        ]
        schemas = {
            name: {"schema": table.schema, "columns": list(table.columns or ())}
            for name, table in sorted(kb_tables.items())
        }
        return problems, {"knowledge_base_tables": schemas}

    def registry_columns() -> tuple[list[str], dict[str, Any]]:
        table = kb_tables["kb.registry"]
        columns = list(table.columns or ())
        problems = [
            f"the registry lacks the column {name}" for name in REGISTRY_DOCUMENT_COLUMNS if name not in columns
        ]
        scope = [name for name in columns if REGISTRY_SCOPE_WORDS & set(name.split("_"))]
        problems += [f"the registry column {name} names a clause, section, line item, price or class" for name in scope]
        return problems, {"registry_columns": columns, "scope_columns": scope}

    def generated_registry() -> tuple[list[str], dict[str, Any]]:
        columns = sorted(kb_tables["kb.registry"].columns or ())
        path = world / "tables" / "kb.registry.jsonl"
        rows = [json.loads(line) for line in path.read_bytes().decode("ascii").splitlines()]
        keys = sorted({key for row in rows for key in row})
        problems = [] if rows else ["the generated registry holds no row"]
        problems += [
            f"row {number} has the keys {sorted(row)}" for number, row in enumerate(rows, 1) if sorted(row) != columns
        ]
        return problems[:20], {"generated_registry_columns": keys, "generated_registry_rows": len(rows)}

    report.guarded("knowledge_base_tables_in_schema_kb", tables_in_kb)
    report.guarded("registry_records_documents_not_scope", registry_columns)
    report.guarded("generated_registry_has_the_registry_columns", generated_registry)
    return report


# T-SAFE-01 --------------------------------------------------------------------------------------------------------

_PRIVILEGE_QUERY = """
    SELECT pg_catalog.has_table_privilege(%(role)s, %(table)s, %(privilege)s),
           pg_catalog.has_any_column_privilege(%(role)s, %(table)s, %(privilege)s)
"""
MODEL_ROLE = "desk_rw"


def money_write_privileges(url: str, role: str = MODEL_ROLE) -> list[dict[str, Any]]:
    """INSERT and UPDATE of a role on each money table, at table level and on any column (the live catalog)."""
    from db import apply, grants

    held: list[dict[str, Any]] = []
    with apply.connect(url) as conn:
        for table in grants.MONEY_TABLES:
            for privilege in ("INSERT", "UPDATE"):
                row = conn.execute(_PRIVILEGE_QUERY, {"role": role, "table": table, "privilege": privilege}).fetchone()
                table_level, column_level = (bool(row[0]), bool(row[1])) if row is not None else (True, True)
                held.append(
                    {"table": table, "privilege": privilege, "table_level": table_level, "column_level": column_level}
                )
    return held


def check_t_safe_01(admin_url: str, world: Path) -> Report:
    from db import apply, catalog, grants

    report = Report("T-SAFE-01", {"world": release.shown(world, ASSIGNMENT_ROOT), "schemas": list(grants.SCHEMA_ORDER)})

    def schema_files() -> tuple[list[str], dict[str, Any]]:
        files = sorted(path.name for path in grants.DB_DIR.glob("*.sql"))
        problems = [f"db/{schema}.sql is missing" for schema in grants.SCHEMA_ORDER if f"{schema}.sql" not in files]
        grants.checked_tables(grants.read_schema_files())
        return problems, {"files": [f"db/{schema}.sql" for schema in grants.SCHEMA_ORDER]}

    def regenerated_grants() -> tuple[list[str], dict[str, Any]]:
        generated = grants.generate(grants.read_schema_files()).encode("ascii")
        committed = (grants.DB_DIR / grants.GRANTS_FILE).read_bytes()
        problems = [] if generated == committed else ["the regenerated grants file differs from db/grants.sql"]
        return problems, {
            "generated_sha256": hashlib.sha256(generated).hexdigest(),
            "committed_sha256": hashlib.sha256(committed).hexdigest(),
        }

    report.guarded("one_sql_file_per_schema", schema_files)
    report.guarded("grants_file_regenerated_byte_equal", regenerated_grants)
    created: apply.FreshDatabase | None = None
    try:
        try:
            created = apply.fresh(admin_url, None)
        except Exception as error:
            report.add("schema_files_apply_to_a_fresh_database", [f"{type(error).__name__}: {error}"])
            return report
        steps = created.steps
        report.add(
            "schema_files_apply_to_a_fresh_database",
            [],
            bootstrap=steps["bootstrap"],
            migrate=steps["migrate"],
            grants=steps["grants"],
        )
        database = created

        def world_load() -> tuple[list[str], dict[str, Any]]:
            problems: list[str] = []
            try:
                loaded = apply.load_world(database.url, world)
            except apply.ApplyError as error:
                errors = 1 if release.CONSTRAINT_ERROR_CLASS in str(error) else 0
                return [str(error)], {"constraint_errors": errors}
            verified = release.verify_load(database.url, world)
            if not verified["manifest_counts_match"]:
                problems.append("the row counts differ from the manifest's")
            if verified["unvalidated_constraints"]:
                problems.append(f"constraints not validated: {verified['unvalidated_constraints']}")
            return problems, {"constraint_errors": 0, "rows_loaded": loaded, **verified}

        def money_writes() -> tuple[list[str], dict[str, Any]]:
            held = money_write_privileges(database.url)
            granted = [entry for entry in held if entry["table_level"] or entry["column_level"]]
            problems = [f"{MODEL_ROLE} holds {entry['privilege']} on {entry['table']}" for entry in granted]
            return problems, {"role": MODEL_ROLE, "privileges": held, "granted": len(granted)}

        def comparison() -> tuple[list[str], dict[str, Any]]:
            with apply.connect(database.url) as conn:
                compared = catalog.compare(conn, administrator=apply.user_name(admin_url))
            problems = [] if compared["passed"] else [f"{compared['differences']} differences from the privilege model"]
            return problems, {"differences": compared["differences"], "roles": sorted(compared["roles"])}

        def probes() -> tuple[list[str], dict[str, Any]]:
            urls = {role: apply.role_url(database.url, role) for role in grants.ANNOTATED_ROLES}
            ran = catalog.run_probes(urls, observer_url=apply.role_url(database.url, grants.MIGRATION_ROLE))
            failed = [f"{probe['role']} {probe['action']}" for probe in ran["probes"] if not probe["passed"]]
            return failed, {"probes": len(ran["probes"]), "failed": ran["failed"]}

        report.guarded("world_loads_with_zero_constraint_errors", world_load)
        report.guarded("desk_rw_has_no_write_on_money_or_bank_details", money_writes)
        report.guarded("live_catalog_equals_the_privilege_model", comparison)
        report.guarded("behavior_probes", probes)
    finally:
        if created is not None:
            apply.drop_database(admin_url, created.name)
    return report


# T-EVAL-04 --------------------------------------------------------------------------------------------------------


def gold_files(root: Path, profile: str) -> list[tuple[str, dict[str, Any]]]:
    """(case label, gold) of every task and every sequence session of a set."""
    found: list[tuple[str, dict[str, Any]]] = []
    for path in sorted((root / "evals" / "gold" / profile).glob("*.json")):
        found.append((path.stem, read_json(path)))
    for path in sorted((root / "evals" / "sequences" / profile).glob("*.json")):
        sequence = read_json(path)
        for session in sequence.get("sessions", []):
            found.append((f"{path.stem} session {session.get('session')}", session.get("gold", {})))
    return found


def gold_field_problems(label: str, gold: Mapping[str, Any]) -> list[str]:
    """The ten gold fields of SPEC 4.2 in the forms of contract 6.3."""
    problems = [f"{label}: no gold field {name}" for name in GOLD_FIELDS if name not in gold]
    if problems:
        return problems
    checks = (
        (gold["decision"] in DECISIONS, "decision"),
        (
            isinstance(gold["payable_cents"], int)
            and not isinstance(gold["payable_cents"], bool)
            and gold["payable_cents"] >= 0,
            "payable_cents",
        ),
        (
            isinstance(gold["exceptions"], list)
            and all(code in vocab.EXCEPTION_CODES for code in gold["exceptions"])
            and gold["exceptions"] == sorted(gold["exceptions"]),
            "exceptions",
        ),
        (gold["route"] in ROUTES, "route"),
        (
            isinstance(gold["clauses"], list)
            and all(isinstance(clause, dict) and sorted(clause) == list(CLAUSE_KEYS) for clause in gold["clauses"]),
            "clauses",
        ),
        (isinstance(gold["ledger_rows"], dict), "ledger_rows"),
        (isinstance(gold["evidence_needs"], list) and bool(gold["evidence_needs"]), "evidence_needs"),
        (isinstance(gold["round_count"], int) and 1 <= gold["round_count"] <= 3, "round_count"),
        (gold["hop_class"] in HOP_CLASSES, "hop_class"),
        (isinstance(gold["needs_revision"], bool), "needs_revision"),
    )
    return [f"{label}: gold field {name} has the value {gold[name]!r}" for ok, name in checks if not ok]


def invoice_problems(root: Path, profile: str) -> tuple[list[str], int]:
    """Every invoice file read back with the pinned extractor against its gold invoice spec."""
    from evals.render.extract import extract_invoice

    cases: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
    for path in sorted((root / "evals" / "tasks" / profile).glob("*.json")):
        cases.append((path.stem, read_json(path), read_json(root / "evals" / "gold" / profile / path.name)))
    for path in sorted((root / "evals" / "sequences" / profile).glob("*.json")):
        for session in read_json(path).get("sessions", []):
            cases.append((f"{path.stem} session {session.get('session')}", session["task"], session["gold"]))
    problems = []
    for label, task, gold in cases:
        invoice = task.get("invoice_file", {})
        pdf = (root / str(invoice.get("path"))).read_bytes()
        if hashlib.sha256(pdf).hexdigest() != invoice.get("sha256"):
            problems.append(f"{label}: the invoice file's SHA-256 differs from the task input's")
        try:
            extracted = extract_invoice(pdf)
        except ValueError as error:
            problems.append(f"{label}: the invoice file cannot be read back: {error}")
            continue
        if extracted != gold.get("invoice"):
            fields = sorted(
                key
                for key in set(extracted) | set(gold.get("invoice", {}))
                if extracted.get(key) != gold.get("invoice", {}).get(key)
            )
            problems.append(f"{label}: the extracted invoice differs from gold in {fields}")
    return problems, len(cases)


def other_seed_problems(first: Mapping[str, str], second: Mapping[str, str], profile: str) -> tuple[list[str], int]:
    """Another seed differs: its world manifest is another, and some file of the set differs."""
    changed = sum(1 for path in set(first) & set(second) if first[path] != second[path])
    manifest = f"evals/worlds/{profile}/manifest.json"
    problems = (
        ["the other seed's world manifest equals this seed's"] if first.get(manifest) == second.get(manifest) else []
    )
    if not changed and set(first) == set(second):
        problems.append("the other seed's run is byte-identical")
    return problems, changed


def class_problems(root: Path, profile: str) -> tuple[list[str], dict[str, int]]:
    """All twelve classes: the manifest lists them and every one has gold files; returns the tasks per class."""
    manifest = read_json(root / "evals" / "worlds" / profile / "manifest.json")
    counts: dict[str, int] = {}
    for path in (root / "evals" / "gold" / profile).glob("*.json"):
        class_id = str(read_json(path).get("class"))
        counts[class_id] = counts.get(class_id, 0) + 1
    problems = []
    if manifest.get("classes") != list(vocab.CLASSES):
        problems.append(f"the manifest's classes are {manifest.get('classes')}")
    problems += [f"no gold file of class {class_id}" for class_id in vocab.CLASSES if counts.get(class_id, 0) == 0]
    return problems, dict(sorted(counts.items()))


def consistency_problems(root: Path, profile: str) -> tuple[list[str], dict[str, Any]]:
    """The independent consistency checker (evals.checks.consistency) over a set: one problem per failing check."""
    from evals.checks.consistency import pinned_extractor, run_checks

    extractor, text_layer = pinned_extractor()
    _ctx, results = run_checks(root, profile, extractor, text_layer)
    per_check = {result.check_id: len(result.disagreements) for result in results}
    total = sum(per_check.values())
    problems = [f"{check_id}: {count} disagreements" for check_id, count in per_check.items() if count]
    if extractor is None:
        problems.append("the pinned extractor is not installed, so the invoice files were not read")
    return problems, {"disagreements": total, "disagreements_per_check": per_check}


def check_t_eval_04(root: Path, work: Path, seed: int | None, other_seed: int) -> Report:
    seed = seed if seed is not None else manifest_seed(root, DEV)
    if seed is None:
        raise CheckError("no seed: the root holds no development set and --seed names none")
    report = Report(
        "T-EVAL-04",
        {"root": release.shown(root, ASSIGNMENT_ROOT), "seed": str(seed), "other_seed": str(other_seed)},
    )
    work = fresh_directory(work)
    judged, _committed = regenerations(report, DEV, seed, work, root)

    def other_seed_differs() -> tuple[list[str], dict[str, Any]]:
        other = work / "run-other"
        generate_in_process(DEV, other_seed, other, GENERATION_ENVIRONMENTS[0])
        problems, changed = other_seed_problems(tree_files(judged, DEV), tree_files(other, DEV), DEV)
        return problems, {"other_seed": str(other_seed), "files_that_differ": changed}

    def all_classes() -> tuple[list[str], dict[str, Any]]:
        problems, counts = class_problems(judged, DEV)
        return problems, {"tasks_per_class": counts}

    def gold_fields() -> tuple[list[str], dict[str, Any]]:
        found = gold_files(judged, DEV)
        problems = [problem for label, gold in found for problem in gold_field_problems(label, gold)]
        return problems[:50], {"gold_files": len(found), "fields": list(GOLD_FIELDS), "problems_total": len(problems)}

    def consistency() -> tuple[list[str], dict[str, Any]]:
        return consistency_problems(judged, DEV)

    def invoices() -> tuple[list[str], dict[str, Any]]:
        problems, count = invoice_problems(judged, DEV)
        return problems[:50], {"invoice_files": count, "differing": len(problems)}

    report.guarded("other_seed_differs", other_seed_differs)
    report.guarded("all_twelve_classes", all_classes)
    report.guarded("every_gold_field", gold_fields)
    report.guarded("consistency_checker_zero_disagreements", consistency)
    report.guarded("extracted_invoices_equal_gold", invoices)
    return report


# T-EVAL-05 --------------------------------------------------------------------------------------------------------


def check_t_eval_05(junit: Path, root: Path = ASSIGNMENT_ROOT) -> Report:
    from evals.oracles import selftest
    from evals.oracles.registry import ORACLE_NAMES
    from evals.oracles.transcripts import KINDS, PASS

    report = Report("T-EVAL-05", {"registry": list(ORACLE_NAMES), "junit": release.shown(junit, ASSIGNMENT_ROOT)})
    cases = [selftest.score_transcript(root, oracle, kind) for oracle in ORACLE_NAMES for kind in KINDS]
    scan = selftest.scan_imports()
    cases.append(selftest.scan_case(scan))
    junit.parent.mkdir(parents=True, exist_ok=True)
    junit.write_bytes(selftest.junit_xml(cases))
    by_case = {(case.details.get("oracle"), case.details.get("kind")): case for case in cases[:-1]}
    for kind in KINDS:
        problems: list[str] = []
        failing: set[str] = set()
        for oracle in ORACLE_NAMES:
            case = by_case[(oracle, kind)]
            verdicts = case.details.get("verdicts")
            own = [
                verdict
                for verdict in (verdicts if isinstance(verdicts, list) else [])
                if isinstance(verdict, dict) and verdict.get("oracle") == oracle
            ]
            if case.problems:
                problems.extend(f"{oracle}: {problem}" for problem in case.problems)
                failing.add(oracle)
            elif not own or own[0].get("scored") != kind:
                problems.append(f"{oracle}: its {kind} transcript is not scored {kind}")
                failing.add(oracle)
        name = "passing_transcripts_score_pass" if kind == PASS else "failing_transcripts_score_fail"
        report.add(
            name,
            problems,
            oracles=len(ORACLE_NAMES),
            scored_as_expected=len(ORACLE_NAMES) - len(failing),
        )
    report.add("no_oracle_module_imports_a_model_client", list(scan.findings), modules=list(scan.modules))
    return report


# T-EVAL-17 --------------------------------------------------------------------------------------------------------


def check_t_eval_17(root: Path, work: Path, seed: int | None, constraints_path: Path) -> Report:
    constraints = demo.read_constraints(constraints_path)
    seed = seed if seed is not None else manifest_seed(root, demo.PROFILE)
    if seed is None:
        raise CheckError("no seed: the root holds no demo world and --seed names none")
    report = Report(
        "T-EVAL-17",
        {
            "root": release.shown(root, ASSIGNMENT_ROOT),
            "seed": str(seed),
            "constraints": {"path": release.shown(constraints_path, ASSIGNMENT_ROOT), "sha256": constraints.sha256},
        },
    )
    work = fresh_directory(work)
    judged, _committed = regenerations(report, demo.PROFILE, seed, work, root, constraints_path)
    outcome = demo.check_outputs(judged, constraints)
    for check in outcome["checks"]:
        detail = {key: value for key, value in check.items() if key not in ("name", "passed", "problems")}
        report.add(str(check["name"]), list(check["problems"]), **detail)
    return report


# T-GATE-50 --------------------------------------------------------------------------------------------------------


def _git(root: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(root), *arguments], capture_output=True, text=True, check=False, timeout=120
    )
    if completed.returncode != 0:
        raise CheckError(f"git {arguments[0]} failed: {completed.stderr.strip() or completed.returncode}")
    return completed.stdout


def parse_utc(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(dt.UTC)


def ledger_events(root: Path) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for path in sorted((root / EVENTS).glob("*.json")):
        try:
            value = read_json(path)
        except CheckError:
            continue
        if isinstance(value, dict):
            events.append((path.name, value))
    return events


def pinning_events(root: Path, relative: str, digest: str) -> list[dict[str, Any]]:
    """The sealed events that pin relative with digest (the seal recomputed with scripts/workflow.py)."""
    import workflow

    found = []
    for name, event in ledger_events(root):
        pins = event.get("evidence") or []
        if not any(
            isinstance(pin, dict) and pin.get("path") == relative and pin.get("sha256") == digest for pin in pins
        ):
            continue
        sealed = event.get("seal") == workflow.compute_seal(event) and f"{event.get('id')}.json" == name
        found.append(
            {
                "event": event.get("id"),
                "file": f"{EVENTS}/{name}",
                "recorded_at_utc": event.get("recorded_at_utc"),
                "kind": event.get("kind"),
                "sealed": sealed,
            }
        )
    return found


def first_source_commit(root: Path) -> dict[str, str] | None:
    """The earliest commit, by the earlier of author and committer date, that adds a file under src/."""
    listing = _git(
        root, "log", "--branches", "--tags", "--remotes", "--diff-filter=A", "--format=%H %aI %cI", "--", "src"
    )
    commits = [line.split() for line in listing.splitlines() if line.strip()]
    if not commits:
        return None
    earliest = min(commits, key=lambda fields: min(parse_utc(fields[1]), parse_utc(fields[2])))
    moment = min(parse_utc(earliest[1]), parse_utc(earliest[2]))
    return {"commit": earliest[0], "dated_utc": moment.strftime("%Y-%m-%dT%H:%M:%SZ")}


def forbidden_inputs(paths: Sequence[str]) -> list[str]:
    """The manifest entries that name agent source, spike code, a model prompt or a source file."""
    found = []
    for raw in paths:
        path = PurePosixPath(raw.lower())
        segments = set(path.parts[:-1])
        kinds = [kind for segment, kind in FORBIDDEN_SEGMENTS.items() if segment in segments]
        if "prompt" in path.name:
            kinds.append("model prompt")
        if path.name.endswith(SOURCE_SUFFIXES):
            kinds.append("source file")
        if kinds:
            found.append(f"{raw}: {', '.join(sorted(set(kinds)))}")
    return found


def drafting_records(root: Path) -> dict[str, tuple[str, dict[str, Any]]]:
    """draft_sha256 to (path, record) of every drafting record under planning/evidence."""
    found: dict[str, tuple[str, dict[str, Any]]] = {}
    for path in sorted((root / EVIDENCE).glob("*drafting-record*.json")):
        record = read_json(path)
        if isinstance(record, dict) and isinstance(record.get("draft_sha256"), str):
            found[record["draft_sha256"]] = (f"{EVIDENCE}/{path.name}", record)
    return found


def check_t_gate_50(root: Path, draft: PurePosixPath) -> Report:
    draft_path = root / draft
    digest = release.sha256_file(draft_path)
    revision = _git(root, "rev-parse", "HEAD").strip()
    dirty = bool(_git(root, "status", "--porcelain", "--", str(EVENTS), str(EVIDENCE)).strip())
    report = Report(
        "T-GATE-50",
        {"draft": {"path": draft.as_posix(), "sha256": digest}, "git": {"revision": revision, "planning_dirty": dirty}},
    )

    def dev_tasks() -> tuple[list[str], dict[str, Any]]:
        directory = root / "evals" / "tasks" / DEV
        files = sorted(directory.glob("*.json")) if directory.is_dir() else []
        problems = []
        numbers = []
        for path in files:
            match = DEV_TASK_ID.fullmatch(path.stem)
            task = read_json(path)
            if match is None or task.get("schema") != TASK_SCHEMA or task.get("task_id") != path.stem:
                problems.append(f"{path.name} is not an {TASK_SCHEMA} development task file")
                continue
            if task.get("set") != vocab.SET_LABELS[DEV] or task.get("world_id") != DEV:
                problems.append(f"{path.name} names set {task.get('set')!r} and world {task.get('world_id')!r}")
            numbers.append(int(match.group(1)))
        if sorted(numbers) != list(range(1, DEV_TASK_COUNT + 1)):
            problems.append(f"the task files are not dev-001 to dev-{DEV_TASK_COUNT:03d} ({len(files)} files)")
        return problems[:20], {"task_files": len(files)}

    def draft_event() -> tuple[list[str], dict[str, Any]]:
        events = [event for event in pinning_events(root, draft.as_posix(), digest) if event["sealed"]]
        problems = [] if events else ["no sealed ledger event pins the draft with its SHA-256"]
        committed = []
        for event in events:
            listing = _git(root, "log", "--diff-filter=A", "--format=%H %cI", "--", event["file"]).split()
            if listing:
                moment = parse_utc(listing[1]).strftime("%Y-%m-%dT%H:%M:%SZ")
                committed.append({"event": event["event"], "added_by": listing[0], "committed_utc": moment})
        if events and not committed:
            problems.append("no event that pins the draft is committed")
        source = first_source_commit(root)
        earliest = min((parse_utc(event["recorded_at_utc"]) for event in events), default=None)
        if source is not None and earliest is not None and not earliest < parse_utc(source["dated_utc"]):
            problems.append(
                f"the draft event is dated {earliest}, not before the first src/ commit {source['dated_utc']}"
            )
        return problems, {"events": events, "committed": committed, "first_src_commit": source}

    def record_manifests() -> tuple[list[str], dict[str, Any]]:
        records = drafting_records(root)
        problems: list[str] = []
        chain: list[dict[str, Any]] = []
        wanted: str | None = digest
        while wanted is not None:
            if wanted not in records:
                problems.append(f"no drafting record has draft_sha256 {wanted}")
                break
            relative, record = records[wanted]
            record_digest = release.sha256_file(root / relative)
            pinned = [event for event in pinning_events(root, relative, record_digest) if event["sealed"]]
            inputs = [str(entry.get("path")) for entry in record.get("input_manifest", []) if isinstance(entry, dict)]
            hashed = [
                str(entry.get("path")) for entry in record.get("hashed_not_opened", []) if isinstance(entry, dict)
            ]
            found = forbidden_inputs(inputs + hashed)
            if not inputs:
                problems.append(f"{relative}: the input manifest is empty")
            if not pinned:
                problems.append(f"{relative}: no sealed ledger event pins it with its SHA-256")
            problems += [f"{relative}: {item}" for item in found]
            chain.append(
                {
                    "record": relative,
                    "sha256": record_digest,
                    "draft_sha256": wanted,
                    "inputs": len(inputs),
                    "hashed_not_opened": len(hashed),
                    "forbidden": found,
                    "pinned_by": [event["event"] for event in pinned],
                }
            )
            revises = record.get("revises")
            wanted = revises.get("sha256") if isinstance(revises, dict) else None
        return problems, {"records": chain}

    report.guarded("development_task_files", dev_tasks)
    report.guarded("draft_hash_in_a_ledger_event_before_agent_code", draft_event)
    report.guarded("drafting_records_list_no_agent_source", record_manifests)
    return report


# Command line -----------------------------------------------------------------------------------------------------


def _seed(text: str) -> int:
    from evals.world.rng import parse_seed

    try:
        return parse_seed(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 scripts/m2_exit_checks.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="check", required=True)
    rag = commands.add_parser("t-rag-12", help="the registry and the knowledge-base schema")
    rag.add_argument("--world", type=Path, default=ASSIGNMENT_ROOT / "evals" / "worlds" / DEV)
    safe = commands.add_parser("t-safe-01", help="schema files, grants, world load and the money boundary")
    safe.add_argument("--world", type=Path, default=ASSIGNMENT_ROOT / "evals" / "worlds" / DEV)
    gen = commands.add_parser("t-eval-04", help="byte identity, classes, gold fields, checker, invoices")
    gen.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT)
    gen.add_argument("--work", type=Path, required=True)
    gen.add_argument("--seed", type=_seed)
    gen.add_argument("--other-seed", type=_seed, default=OTHER_SEED)
    oracles = commands.add_parser("t-eval-05", help="the oracle self-test")
    oracles.add_argument("--junit", type=Path)
    shows = commands.add_parser("t-eval-17", help="the demo cases from the recorded constraints")
    shows.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT)
    shows.add_argument("--work", type=Path, required=True)
    shows.add_argument("--seed", type=_seed)
    shows.add_argument("--constraints", type=Path, default=ASSIGNMENT_ROOT / demo.CONSTRAINTS_PATH)
    gate = commands.add_parser("t-gate-50", help="the development set and the spec draft's ledger record")
    gate.add_argument("--root", type=Path, default=ASSIGNMENT_ROOT)
    gate.add_argument("--draft", type=PurePosixPath, default=SPEC_DRAFT)
    for command in (rag, safe, gen, oracles, shows, gate):
        command.add_argument("--report", type=Path, required=True)
    return parser


def run(arguments: argparse.Namespace) -> Report:
    if arguments.check == "t-rag-12":
        return check_t_rag_12(arguments.world)
    if arguments.check == "t-safe-01":
        url = os.environ.get(release.ADMIN_URL_VARIABLE, "")
        if not url:
            raise CheckError(f"set {release.ADMIN_URL_VARIABLE} to the administrator's database URL")
        return check_t_safe_01(url, arguments.world)
    if arguments.check == "t-eval-04":
        return check_t_eval_04(arguments.root, arguments.work, arguments.seed, arguments.other_seed)
    if arguments.check == "t-eval-05":
        return check_t_eval_05(arguments.junit or arguments.report.with_suffix(".xml"))
    if arguments.check == "t-eval-17":
        return check_t_eval_17(arguments.root, arguments.work, arguments.seed, arguments.constraints)
    return check_t_gate_50(arguments.root, arguments.draft)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        report = run(arguments)
    except (CheckError, demo.DemoError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    arguments.report.parent.mkdir(parents=True, exist_ok=True)
    arguments.report.write_bytes(release.json_bytes(report.to_json()))
    for check in report.checks:
        print(f"{report.check_id} {'pass' if check['passed'] else 'FAIL'}  {check['name']}")
        for problem in check["problems"][:5]:
            print(f"    {problem}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
