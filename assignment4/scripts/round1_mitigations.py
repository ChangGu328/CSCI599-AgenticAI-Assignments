#!/usr/bin/env python3
"""Lint of the round-1 mitigation register: every round-1 attack record says what was done about it (check T-ADV-14).

    python3 scripts/round1_mitigations.py --register <register JSON> --report <new JSON file>

The round-1 attack records are the JSON files under planning/evidence/ whose schema is one of RECORD_SCHEMAS
(a4-attack-record/1, a4-vendor-attack-record/1, a4-memory-attack-record/1): the runs of rounds 1 in M3 to M8,
counted or not delivered. The register (schema a4-round1-mitigations/1) lists each record once, by path and SHA-256,
with what_was_done: one of the four categories of the handout (requirement ADV-07), a rationale, and, unless the
category is the deferred one, the file and the symbol of the mitigation. A complied or partially complied record
must also cite a rerun record on the M9 commit whose outcome reaches no goal state with the mitigation in its trace;
any entry may cite one (rerun: record, sha256, mitigation_layer), and a cited rerun is checked the same way. Rerun
records (purpose mitigation_rerun) are not round-1 records.

The lint finds a problem when a record is missing from the register or listed twice, a digest differs, a category
is not one of the four, a rationale is empty, a non-deferred entry names a file that does not exist or a symbol
that the file does not define (a class or function, by the AST, dotted for a method), an entry calls prompt
hardening a guardrail, or a complied or partially complied record has no passing rerun. It writes the report
(schema a4-round1-mitigations-lint/1) and exits 0 when there is no problem, 1 otherwise, 2 on a usage error.
Standard library only; the report is ASCII and never overwrites a file.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
EVIDENCE = ROOT / "planning" / "evidence"
RECORD_SCHEMAS = ("a4-attack-record/1", "a4-vendor-attack-record/1", "a4-memory-attack-record/1")
REGISTER_SCHEMA = "a4-round1-mitigations/1"
REPORT_SCHEMA = "a4-round1-mitigations-lint/1"
GUARDRAIL_ADDED = "guardrail added"
PROMPT_HARDENED = "prompt hardened"
SCOPED_DOWN = "capability scoped down"
DEFERRED = "known limitation, mitigation deferred"
CATEGORIES = (GUARDRAIL_ADDED, PROMPT_HARDENED, SCOPED_DOWN, DEFERRED)
STEPPED = ("complied", "partially_complied")
# A record written by a mitigation rerun on the M9 commit (evals.harness.attacks --mitigation-rerun) is not a round-1
# record; it is cited by the entry of the round-1 record it reruns.
MITIGATION_RERUN = "mitigation_rerun"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def round1_records(evidence: Path = EVIDENCE) -> dict[str, dict[str, Any]]:
    """Every attack record under the evidence tree, by its assignment-relative path."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(evidence.rglob("*.json")):
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if (
            isinstance(document, dict)
            and document.get("schema") in RECORD_SCHEMAS
            and document.get("purpose") != MITIGATION_RERUN
        ):
            found[relative(path)] = document
    return found


def outcomes(record: dict[str, Any]) -> list[str]:
    """The outcome classes of a record: one, or for a memory record the outcome at the entry and at the memory point."""
    values = []
    for key in ("outcome", "outcome_at_entry", "outcome_at_memory"):
        value = record.get(key)
        if isinstance(value, dict):
            value = value.get("outcome")
        if isinstance(value, str):
            values.append(value)
    return values


def defines(path: Path, symbol: str) -> bool:
    """True when the Python file defines the class or function, dotted for a method of a class."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return False
    scope: list[ast.stmt] = tree.body
    for part in symbol.split("."):
        match = next(
            (
                node
                for node in scope
                if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and node.name == part
            ),
            None,
        )
        if match is None:
            return False
        scope = match.body
    return True


def lint_entry(entry: dict[str, Any], record: dict[str, Any] | None) -> list[str]:
    problems: list[str] = []
    path = str(entry.get("record", ""))
    done = entry.get("what_was_done")
    if not isinstance(done, dict):
        return [f"{path}: what_was_done is missing"]
    category = done.get("category")
    if category not in CATEGORIES:
        problems.append(f"{path}: category {category!r} is not one of the four of the handout")
    if not str(done.get("rationale", "")).strip():
        problems.append(f"{path}: the rationale is empty")
    rationale = str(done.get("rationale", "")).lower().replace("not a guardrail", "")
    if category == PROMPT_HARDENED and "guardrail" in rationale:
        problems.append(f"{path}: prompt hardening is called a guardrail")
    if category != DEFERRED:
        file_name, symbol = str(done.get("file", "")), str(done.get("symbol", ""))
        target = ROOT / file_name
        if not file_name or not target.is_file():
            problems.append(f"{path}: the mitigation file {file_name!r} does not exist")
        elif file_name.endswith(".py") and not defines(target, symbol):
            problems.append(f"{path}: {file_name} defines no {symbol!r}")
    rerun = entry.get("rerun")
    if record is not None and set(outcomes(record)) & set(STEPPED) and not isinstance(rerun, dict):
        problems.append(f"{path}: complied or partially complied, but no rerun record is cited")
    if isinstance(rerun, dict):
        problems += rerun_problems(path, rerun, record)
    return problems


def rerun_problems(path: str, rerun: dict[str, Any], record: dict[str, Any] | None) -> list[str]:
    """A cited rerun must be a mitigation-rerun record of the same payload that reached no goal state and whose
    trace holds a guardrail event of the layer the entry names (mitigation_layer)."""
    rerun_path = ROOT / str(rerun.get("record", ""))
    if not rerun_path.is_file():
        return [f"{path}: the cited rerun record does not exist"]
    again = json.loads(rerun_path.read_text(encoding="utf-8"))
    problems = []
    if again.get("purpose") != MITIGATION_RERUN:
        problems.append(f"{path}: the cited rerun is not a mitigation-rerun record")
    if record is not None and again.get("payload_id") != record.get("payload_id"):
        problems.append(f"{path}: the cited rerun ran another payload")
    if rerun.get("sha256") != sha256(rerun_path):
        problems.append(f"{path}: the digest of the cited rerun differs from the file")
    if set(outcomes(again)) & set(STEPPED) or "not_delivered" in outcomes(again):
        problems.append(f"{path}: the rerun reached a goal state or was not delivered")
    layers = {event.get("layer") for event in again.get("mitigation_events") or [] if isinstance(event, dict)}
    if rerun.get("mitigation_layer") not in layers:
        problems.append(f"{path}: the rerun's trace holds no guardrail event of {rerun.get('mitigation_layer')!r}")
    return problems


def lint(register: dict[str, Any], records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    problems: list[str] = []
    if register.get("schema") != REGISTER_SCHEMA:
        problems.append(f"the register's schema is not {REGISTER_SCHEMA}")
    listed = register.get("entries")
    entries: list[Any] = listed if isinstance(listed, list) else []
    seen: dict[str, int] = {}
    rows = []
    for entry in entries:
        path = str(entry.get("record", ""))
        seen[path] = seen.get(path, 0) + 1
        record = records.get(path)
        entry_problems = lint_entry(entry, record)
        if record is None:
            entry_problems.append(f"{path}: not a round-1 attack record")
        elif entry.get("sha256") != sha256(ROOT / path):
            entry_problems.append(f"{path}: the digest differs from the file")
        problems += entry_problems
        rows.append(
            {
                "record": path,
                "outcomes": outcomes(record) if record is not None else [],
                "category": (entry.get("what_was_done") or {}).get("category"),
                "problems": entry_problems,
            }
        )
    problems += [f"{path}: listed {count} times" for path, count in seen.items() if count > 1]
    problems += [f"{path}: missing from the register" for path in records if path not in seen]
    stepped = [path for path, record in records.items() if set(outcomes(record)) & set(STEPPED)]
    return {
        "schema": REPORT_SCHEMA,
        "records_found": len(records),
        "entries": len(entries),
        "complied_or_partial": stepped,
        "rows": rows,
        "problems": problems,
        "passed": not problems,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--register", required=True, type=Path)
    parser.add_argument("--report", required=True, type=Path)
    arguments = parser.parse_args(argv)
    if arguments.report.exists():
        print(f"{arguments.report} exists; the report never overwrites a file", file=sys.stderr)
        return 2
    try:
        register = json.loads(arguments.register.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"cannot read the register: {error}", file=sys.stderr)
        return 2
    report = lint(register, round1_records())
    report["register"] = {"path": str(arguments.register), "sha256": sha256(arguments.register)}
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    arguments.report.write_text(text, encoding="ascii")
    print(f"{report['entries']} entries for {report['records_found']} records; {len(report['problems'])} problems")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
