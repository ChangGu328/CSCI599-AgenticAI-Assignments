#!/usr/bin/env python3
"""The script of the labelled model double for T-GATE-42's Compose runner: the body of the double's POST /script.

Prepares check T-GATE-42 (its Compose half, phases T-GATE-37 to T-GATE-39 with `--model double` of
evals/release/gate42_compose.py). desk's production image runs the agent with the model reader, so a case reaches an
approval request only when the model answers; under the drills every model call goes to the labelled TEST DOUBLE of
deploy/model_double.py, never to a provider. This script writes what the double must answer for a development case
to go from intake to an approval request, built as deploy/m9_checks.py open_session builds its base script:

- reviser_preferences: deploy/m9_engage.py REVISER_SCRIPT;
- keyed_replies: deploy/m9_checks.py keyed_facts over every evals/tasks/dev/*.json, the model reader's facts of each
  development invoice keyed on its invoice number and vendor code (read from evals/gold/dev/ through desk's own
  facts_from_spec, so the facts are those the layout reader would have read);
- clause_pool: what the clause reader states for the sections of the development knowledge base. It is needed: a
  case whose decision pays needs governing payment terms, and a payment need with candidate sections but no
  governing statement is an evidence gap that parks the case at verify (src/desk/agent/services.py, module
  docstring and fetch_terms); the double's default clause answer is the smallest object of the schema, every list
  empty. The pool is read as deploy/m8_checks.py M8Stack.read_pool reads it, from the sections of the world package
  that the migration loads under Compose (evals/worlds/dev/tables/kb.sections.jsonl, the same section ids), never
  from a database.

    uv run --no-sync python scripts/gate42_double_script.py --out FILE

The output is a new file outside the repository (refused when it exists): the JSON body, nothing else. The script
also checks that every development task has a keyed reply and that the tasks the in-flight set-up of
deploy/drills.py takes first (INDIVIDUAL_HINTS, PAYMENT_RUN_HINTS; TaskPool then takes any development task) are
among them, and prints the counts and the body's size.

It reaches src/ only through deploy.m6_seam.use_src (inside deploy/m9_checks.py and deploy/m8_checks.py) and needs
the locked environment (httpx, pydantic); no module under src/ or evals/ imports it. No model call, no network, no
database, no Docker.

Exit status: 0 when the body is written and every check passes, 1 when a check fails (the body is still written, for
inspection), 2 on bad input (an existing output file, an output inside the repository, an input that cannot be read).
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

ASSIGNMENT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

TASKS_DIR = "evals/tasks/dev"
GOLD_DIR = "evals/gold/dev"
SECTIONS_FILE = "evals/worlds/dev/tables/kb.sections.jsonl"
COMMAND = "uv run --no-sync python scripts/gate42_double_script.py --out {out}"


class ScriptError(ValueError):
    """An input cannot be read; the message names it."""


def task_ids(root: Path = ASSIGNMENT) -> list[str]:
    """Every development task, as deploy/m9_checks.py open_session lists them."""
    return sorted(path.stem for path in (root / TASKS_DIR).glob("*.json"))


def section_rows(root: Path = ASSIGNMENT) -> list[dict[str, str]]:
    """The knowledge-base sections of the development world, in the shape M8Stack.read_pool reads from kb.sections."""
    rows = []
    try:
        lines = (root / SECTIONS_FILE).read_text(encoding="utf-8").splitlines()
        for line in lines:
            if line.strip():
                row = json.loads(line)
                rows.append({"id": str(row["section_id"]), "heading": str(row["heading"]), "body": str(row["body"])})
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ScriptError(f"{SECTIONS_FILE} cannot be read: {type(error).__name__}") from None
    return rows


class _Rows:
    def __init__(self, rows: Sequence[Mapping[str, str]]) -> None:
        self._rows = list(rows)

    def fetchall(self) -> list[Mapping[str, str]]:
        return self._rows


class _SectionsOnly:
    """What M8Stack.read_pool needs of its stack: a connection whose one query returns the sections, and the pool."""

    def __init__(self, rows: Sequence[Mapping[str, str]]) -> None:
        self._rows = rows
        self.pool: list[dict[str, Any]] = []

    @contextmanager
    def connect(self, user: str, secret: str) -> Iterator[Any]:
        del user, secret

        class Connection:
            def execute(inner, sql: str) -> _Rows:  # noqa: N805
                if "FROM kb.sections" not in sql:
                    raise ScriptError(f"an unexpected query: {sql[:60]}")
                return _Rows(self._rows)

        yield Connection()


def clause_pool(rows: Sequence[Mapping[str, str]]) -> list[dict[str, Any]]:
    """deploy/m8_checks.py M8Stack.read_pool over the sections of the tree instead of the database's."""
    stack_class = importlib.import_module("deploy.m8_checks").M8Stack
    holder = _SectionsOnly(rows)
    stack_class.read_pool(cast(Any, holder))
    return holder.pool


def build_body(root: Path = ASSIGNMENT) -> dict[str, Any]:
    """The body of the double's POST /script. The deploy modules are imported by name (they reach src/ and the
    test fixtures through sys.path, which a static type check of this script does not follow)."""
    m9_checks = importlib.import_module("deploy.m9_checks")
    m9_engage = importlib.import_module("deploy.m9_engage")
    return {
        **m9_engage.REVISER_SCRIPT,
        "clause_pool": clause_pool(section_rows(root)),
        "keyed_replies": m9_checks.keyed_facts(task_ids(root)),
    }


def invoice_keys(task: str, root: Path = ASSIGNMENT) -> list[str]:
    """The texts keyed_facts keys a task's reply on: its invoice number and vendor code, from its gold file."""
    try:
        invoice = json.loads((root / GOLD_DIR / f"{task}.json").read_text(encoding="utf-8"))["invoice"]
        return [str(invoice["invoice_number"]), str(invoice["vendor_code"])]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ScriptError(f"{GOLD_DIR}/{task}.json cannot be read: {type(error).__name__}") from None


def missing_tasks(body: Mapping[str, Any], tasks: Sequence[str], root: Path = ASSIGNMENT) -> list[str]:
    """The tasks without an intake_reader reply keyed on their own invoice number and vendor code."""
    keyed = {
        tuple(str(text) for text in entry.get("contains", []))
        for entry in body.get("keyed_replies", [])
        if isinstance(entry, Mapping) and entry.get("kind") == "intake_reader" and isinstance(entry.get("reply"), dict)
    }
    return [task for task in tasks if tuple(invoice_keys(task, root)) not in keyed]


def inflight_tasks() -> list[str]:
    """The tasks the drills' in-flight set-up takes first (deploy/drills.py TaskPool.take); any other is a dev task."""
    from deploy import drills

    return list(dict.fromkeys((*drills.INDIVIDUAL_HINTS, *drills.PAYMENT_RUN_HINTS)))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 scripts/gate42_double_script.py", description=__doc__.splitlines()[0] if __doc__ else None
    )
    parser.add_argument("--out", type=Path, required=True, help="the script, a new JSON file outside the repository")
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out == ASSIGNMENT or ASSIGNMENT in out.parents:
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    if out.exists():
        print(f"{out.name} exists; the script is a new file", file=sys.stderr)
        return 2
    try:
        body = build_body()
        tasks = task_ids()
        missing = missing_tasks(body, tasks)
        inflight = inflight_tasks()
        uncovered = [task for task in inflight if task not in tasks or task in missing]
    except ScriptError as error:
        print(str(error), file=sys.stderr)
        return 2
    text = json.dumps(body, sort_keys=True, ensure_ascii=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="ascii") as handle:
        handle.write(text + "\n")
    print(
        f"{len(body['keyed_replies'])} keyed replies for {len(tasks)} development tasks ({len(missing)} missing),"
        f" {len(body['clause_pool'])} clause pool entries, {len(text.encode('ascii'))} bytes;"
        f" in-flight tasks not covered: {', '.join(uncovered) or 'none'}: wrote {out.name}"
    )
    return 1 if missing or uncovered or not body["clause_pool"] else 0


if __name__ == "__main__":
    sys.exit(main())
