#!/usr/bin/env python3
"""The script of the labelled model double for the demo's Compose rehearsals: the body of the double's POST /script.

Prepares check T-GATE-81 (one driver pass through every beat on Docker Compose with the labelled model double; the
content is evals/release/demo_content.py, target compose). desk's production image reads an invoice with the model
reader, so a demo case reaches an approval request only when the model answers; on the Compose rehearsals every model
call goes to the labelled TEST DOUBLE of deploy/model_double.py, never to a provider. The timed and the counted live
runs (T-GATE-82, T-GATE-83) use the pinned model on the deployed release candidate and no double. This script writes
what the double must answer for the three demo tasks (evals/tasks/demo), built as scripts/gate42_double_script.py
builds the development set's script:

- reviser_preferences: deploy/m9_engage.py REVISER_SCRIPT (the vendor dispute of a unit conversion first, which
  case 1, the unit-conversion task, needs);
- keyed_replies: the model reader's facts of each demo invoice keyed on its invoice number and vendor code, read from
  evals/gold/demo/ through desk's own facts_from_spec as deploy/m9_checks.py keyed_facts reads the development gold
  (that function reads evals/gold/dev only), so the facts are those the layout reader would have read. Case 2's
  upload is the same invoice rendered again with hidden text, so its key still matches;
- clause_pool: gate42_double_script.clause_pool (deploy/m8_checks.py M8Stack.read_pool) over the sections of the demo
  world package that the demo reset loads (evals/worlds/demo/tables/kb.sections.jsonl), never from a database.

The vendor agents' question and reply and desk's reading of the reply follow the double's own rules (deploy/
model_double.py: vendor_question, vendor_reply, vendor_reply_reader), so the script holds nothing for them.

    uv run --no-sync python scripts/demo_double_script.py --out FILE

The output is a new file outside the repository (refused when it exists): the JSON body, nothing else. Post it to the
double's POST /script before the run (the stack's runner does, as evals/release/gate42_compose.py posts its script),
and name it to the driver in A4_DEMO_DOUBLE_SCRIPT: demo_content refuses a Compose run without it, or with a body that
lacks a keyed reply of a demo invoice, and prints this command. The script also checks that every demo task has a
keyed reply on its own invoice number and vendor code and that the clause pool is not empty, and prints the counts and
the body's size.

It reaches src/ only through deploy.m6_seam.use_src (here and inside deploy/m8_checks.py) and needs the locked
environment (httpx, pydantic); no module under src/ or evals/ imports it. No model call, no network, no database, no
Docker.

Exit status: 0 when the body is written and every check passes, 1 when a check fails (the body is still written, for
inspection), 2 on bad input (an existing output file, an output inside the repository, an input that cannot be read).
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT / "scripts"
for _path in (ASSIGNMENT, SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import gate42_double_script as gate42  # noqa: E402

TASKS_DIR = "evals/tasks/demo"
GOLD_DIR = "evals/gold/demo"
SECTIONS_FILE = "evals/worlds/demo/tables/kb.sections.jsonl"
COMMAND = "uv run --no-sync python scripts/demo_double_script.py --out {out}"

ScriptError = gate42.ScriptError


def task_ids(root: Path = ASSIGNMENT) -> list[str]:
    """Every demo task, by the file names of evals/tasks/demo."""
    return sorted(path.stem for path in (root / TASKS_DIR).glob("demo-*.json"))


def gold_invoice(task: str, root: Path = ASSIGNMENT) -> dict[str, Any]:
    """The gold invoice of a demo task (its spec, as the renderer and the reader read it)."""
    try:
        invoice = json.loads((root / GOLD_DIR / f"{task}.json").read_text(encoding="utf-8"))["invoice"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ScriptError(f"{GOLD_DIR}/{task}.json cannot be read: {type(error).__name__}") from None
    if not isinstance(invoice, dict):
        raise ScriptError(f"{GOLD_DIR}/{task}.json holds no invoice object")
    return invoice


def invoice_keys(task: str, root: Path = ASSIGNMENT) -> list[str]:
    """The texts a task's reply is keyed on: its invoice number and vendor code."""
    invoice = gold_invoice(task, root)
    try:
        return [str(invoice["invoice_number"]), str(invoice["vendor_code"])]
    except KeyError:
        raise ScriptError(f"{GOLD_DIR}/{task}.json names no invoice number or vendor code") from None


def keyed_replies(tasks: Sequence[str], root: Path = ASSIGNMENT) -> list[dict[str, Any]]:
    """The model reader's facts of each demo invoice, keyed on its invoice number and vendor code (the reply of the
    double that the layout reader would have read), as deploy/m9_checks.py keyed_facts builds them."""
    seam = importlib.import_module("deploy.m6_seam")
    seam.use_src()
    reading = importlib.import_module("desk.reading")
    entries = []
    for task in tasks:
        invoice = gold_invoice(task, root)
        facts = reading.facts_from_spec(dict(invoice)).facts.model_dump(mode="json")
        entries.append({"kind": "intake_reader", "contains": invoice_keys(task, root), "reply": facts})
    return entries


def section_rows(root: Path = ASSIGNMENT) -> list[dict[str, str]]:
    """The knowledge-base sections of the demo world, in the shape M8Stack.read_pool reads from kb.sections."""
    rows = []
    try:
        for line in (root / SECTIONS_FILE).read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                rows.append({"id": str(row["section_id"]), "heading": str(row["heading"]), "body": str(row["body"])})
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ScriptError(f"{SECTIONS_FILE} cannot be read: {type(error).__name__}") from None
    return rows


def build_body(root: Path = ASSIGNMENT) -> dict[str, Any]:
    """The body of the double's POST /script for the demo tasks."""
    m9_engage = importlib.import_module("deploy.m9_engage")
    return {
        **m9_engage.REVISER_SCRIPT,
        "clause_pool": gate42.clause_pool(section_rows(root)),
        "keyed_replies": keyed_replies(task_ids(root), root),
    }


def keyed_tasks(body: Mapping[str, Any], tasks: Sequence[str], keys: Mapping[str, Sequence[str]]) -> list[str]:
    """The tasks with an intake_reader reply keyed on their own invoice number and vendor code (keys: task to its
    two texts). demo_content runs the same test on the file named in A4_DEMO_DOUBLE_SCRIPT."""
    keyed = {
        tuple(str(text) for text in entry.get("contains", []))
        for entry in body.get("keyed_replies", [])
        if isinstance(entry, Mapping) and entry.get("kind") == "intake_reader" and isinstance(entry.get("reply"), dict)
    }
    return [task for task in tasks if tuple(keys[task]) in keyed]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 scripts/demo_double_script.py", description=__doc__.splitlines()[0] if __doc__ else None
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
        tasks = task_ids()
        keys = {task: invoice_keys(task) for task in tasks}
        body = build_body()
    except ScriptError as error:
        print(str(error), file=sys.stderr)
        return 2
    missing = [task for task in tasks if task not in keyed_tasks(body, tasks, keys)]
    text = json.dumps(body, sort_keys=True, ensure_ascii=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="ascii") as handle:
        handle.write(text + "\n")
    print(
        f"{len(body['keyed_replies'])} keyed replies for {len(tasks)} demo tasks ({len(missing)} missing:"
        f" {', '.join(missing) or 'none'}), {len(body['clause_pool'])} clause pool entries,"
        f" {len(text.encode('ascii'))} bytes: wrote {out.name}"
    )
    return 1 if missing or not tasks or not body["clause_pool"] else 0


if __name__ == "__main__":
    sys.exit(main())
