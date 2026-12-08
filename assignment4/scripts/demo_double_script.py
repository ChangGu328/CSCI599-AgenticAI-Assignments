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
- keyed_replies, retrieval_chooser: for each demo task, one chooser answer that cites the line of its gold clause
  which states the term of its gold evidence need, and stops (chooser_replies). The double's default chooser rule
  cites the first line of a section, which "need not be the one that states the term" (deploy/model_double.py): on
  demo-2 it cited the preamble of the replacement of Schedule C instead of item 8429377's line, and on demo-3 the
  row of another item. The answer is keyed on the chooser's own text (desk.retrieval.chooser.chooser_user_text): the
  task's invoice date (each demo invoice has its own), "Verified citations:" followed by "- none yet", and the
  evidence header of the gold section (its document number and section number), so it answers the first round that
  has read the gold section, whichever rounds the default rule took to reach it, and no later round. The section is
  named with the double's documented {"$handle": {"document": label, "section": number}}; the span is the whole line
  copied from the world's section text; the need is the gold need's id (each demo task has one need, desk's N1).
  The governing line is the row naming the item ("item 1441629,") or, for a schedule that lists line references,
  the line "Line C-2: ..." whose reference the vendor's agreement assigns to the item ("refers to item 8429377, ...,
  as line C-2.");
- clause_pool: gate42_double_script.clause_pool (deploy/m8_checks.py M8Stack.read_pool) over the sections of the demo
  world package that the demo reset loads (evals/worlds/demo/tables/kb.sections.jsonl), never from a database, plus
  the prices of the line-reference schedules (line_reference_pool): read_pool states only the rows that name their
  item, so the double's clause reader gave no price for an amended line such as demo-2's "Line C-2: USD 1.49 per
  EA", and desk parked demo-2 with "no section in force read states the price of item 8429377". Each such line is
  stated for the item that an agreement of the same vendor (kb.documents vendor_id) assigns to its reference; a
  reference that no agreement of the vendor assigns, or assigns to two items, is left out.

The vendor agents' question and reply and desk's reading of the reply follow the double's own rules (deploy/
model_double.py: vendor_question, vendor_reply, vendor_reply_reader), so the script holds nothing for them.

    uv run --no-sync python scripts/demo_double_script.py --out FILE

The output is a new file outside the repository (refused when it exists): the JSON body, nothing else. Post it to the
double's POST /script before the run (the stack's runner does, as evals/release/gate42_compose.py posts its script),
and name it to the driver in A4_DEMO_DOUBLE_SCRIPT: demo_content refuses a Compose run without it, or with a body that
lacks a keyed reply of a demo invoice, and prints this command. The script also checks that every demo task has a
keyed reader reply on its own invoice number and vendor code and a keyed chooser answer, and that the clause pool is
not empty, and prints the counts and the body's size.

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
import re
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
DOCUMENTS_FILE = "evals/worlds/demo/tables/kb.documents.jsonl"
COMMAND = "uv run --no-sync python scripts/demo_double_script.py --out {out}"
CHOOSER = "retrieval_chooser"
NO_CITATION_YET = "Verified citations:\n- none yet"
STOP = {"kind": "stop_retrieval", "need": None, "scope": None, "target": None}
# "Schedule C refers to item 8429377, Pipe nipple 3/4 in galvanized steel (...), as line C-2." in an agreement.
_ASSIGNED = re.compile(r"refers to item ([0-9]{7}), .*?, as line ([A-Z]+-[0-9]+)\.")
# "Line C-2: USD 1.49 per EA" in a schedule or an amendment that lists line references.
_LINE_PRICE = re.compile(r"^Line ([A-Z]+-[0-9]+): USD ([0-9][0-9,]*)\.([0-9]{2}) per ([A-Z]+)$")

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


def _jsonl(root: Path, relative: str) -> list[dict[str, Any]]:
    try:
        rows = [json.loads(line) for line in (root / relative).read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError) as error:
        raise ScriptError(f"{relative} cannot be read: {type(error).__name__}") from None
    if not all(isinstance(row, dict) for row in rows):
        raise ScriptError(f"{relative} holds a line that is not a JSON object")
    return rows


def world_tables(root: Path = ASSIGNMENT) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """The demo world's sections (whole rows) and its documents by document id."""
    sections = _jsonl(root, SECTIONS_FILE)
    documents = {str(row.get("document_id")): row for row in _jsonl(root, DOCUMENTS_FILE)}
    for section in sections:
        if str(section.get("document_id")) not in documents:
            raise ScriptError(f"{SECTIONS_FILE} names a document that {DOCUMENTS_FILE} does not hold")
    return sections, documents


def assigned_lines(
    sections: Sequence[Mapping[str, Any]], documents: Mapping[str, Mapping[str, Any]]
) -> dict[tuple[str, str], str]:
    """(vendor id, line reference) to the one item an agreement of that vendor assigns to it; a reference assigned to
    two items is left out."""
    found: dict[tuple[str, str], set[str]] = {}
    for section in sections:
        vendor = str(documents[str(section["document_id"])].get("vendor_id"))
        for item, reference in _ASSIGNED.findall(str(section.get("body", ""))):
            found.setdefault((vendor, reference), set()).add(item)
    return {key: next(iter(items)) for key, items in found.items() if len(items) == 1}


def line_reference_pool(
    sections: Sequence[Mapping[str, Any]], documents: Mapping[str, Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Clause-pool answers for the sections that price line references: each "Line C-2: USD 1.49 per EA" stated for
    the item the vendor's agreement assigns to line C-2, in the shape of read_pool's item_prices."""
    assigned = assigned_lines(sections, documents)
    pool: list[dict[str, Any]] = []
    for section in sections:
        vendor = str(documents[str(section["document_id"])].get("vendor_id"))
        prices = []
        for line in str(section.get("body", "")).split("\n"):
            matched = _LINE_PRICE.match(line.strip())
            if matched is None or (vendor, matched.group(1)) not in assigned:
                continue
            reference, dollars, cents, unit = matched.groups()
            prices.append(
                {
                    "item_number": assigned[(vendor, reference)],
                    "section_id": str(section["section_id"]),
                    "unit": unit,
                    "unit_price_cents": int(dollars.replace(",", "")) * 100 + int(cents),
                }
            )
        if prices:
            pool.append({"item_prices": prices, "payment_terms": []})
    return pool


def need_items(need: Mapping[str, Any]) -> list[str]:
    """The item numbers a gold evidence need names (params item_number or item_numbers)."""
    raw = need.get("params")
    params: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    listed = params.get("item_numbers")
    items: list[Any] = list(listed) if isinstance(listed, list) else []
    single = params.get("item_number")
    return [str(item) for item in ([single] if single else []) + items]


def governing_line(
    section: Mapping[str, Any],
    items: Sequence[str],
    assigned: Mapping[tuple[str, str], str],
    vendor: str,
) -> str | None:
    """The whole line of the section that states the term of the first item it covers: the row naming the item, or
    the line of the reference the vendor's agreement assigns to the item."""
    lines = [line.strip() for line in str(section.get("body", "")).split("\n") if line.strip()]
    for item in items:
        named = [line for line in lines if re.search(rf"\b[Ii]tem {item}\b", line)]
        if named:
            return named[0]
        references = {reference for (owner, reference), assigned_item in assigned.items() if owner == vendor}
        for line in lines:
            matched = _LINE_PRICE.match(line)
            if matched is not None and matched.group(1) in references and assigned[(vendor, matched.group(1))] == item:
                return line
    return None


def chooser_replies(tasks: Sequence[str], root: Path = ASSIGNMENT) -> list[dict[str, Any]]:
    """One keyed retrieval_chooser answer per demo task: cite the gold clause's governing line for the gold need and
    stop, keyed on the invoice date, no verified citation yet and the gold section's evidence header (module
    docstring)."""
    sections, documents = world_tables(root)
    assigned = assigned_lines(sections, documents)
    entries = []
    for task in tasks:
        try:
            gold = json.loads((root / GOLD_DIR / f"{task}.json").read_text(encoding="utf-8"))
            need = gold["evidence_needs"][0]
            clause = need["clause"]
            invoice_date = str(gold["invoice"]["invoice_date"])
        except (OSError, ValueError, KeyError, IndexError, TypeError) as error:
            raise ScriptError(f"{GOLD_DIR}/{task}.json names no evidence need: {type(error).__name__}") from None
        document = documents.get(str(clause.get("document_id")))
        section = next(
            (
                row
                for row in sections
                if str(row.get("document_id")) == str(clause.get("document_id"))
                and str(row.get("section_number")) == str(clause.get("section_number"))
            ),
            None,
        )
        if document is None or section is None:
            raise ScriptError(f"{task}'s gold clause is not a section of the demo world")
        span = governing_line(section, need_items(need), assigned, str(document.get("vendor_id")))
        if span is None:
            raise ScriptError(f"{task}'s gold clause has no line that states the term of its need")
        number = str(section["section_number"])
        citation = {
            "need": str(need.get("need_id") or "N1"),
            "section": {"$handle": {"document": str(document["label"]), "section": number}},
            "span": span,
        }
        entries.append(
            {
                "kind": CHOOSER,
                "contains": [
                    f"Invoice date: {invoice_date}\n",
                    NO_CITATION_YET,
                    f'document_number="{document["document_number"]}" section="{number}"',
                ],
                "reply": {"citations": [citation], "action": dict(STOP)},
            }
        )
    return entries


def build_body(root: Path = ASSIGNMENT) -> dict[str, Any]:
    """The body of the double's POST /script for the demo tasks."""
    m9_engage = importlib.import_module("deploy.m9_engage")
    tasks = task_ids(root)
    sections, documents = world_tables(root)
    return {
        **m9_engage.REVISER_SCRIPT,
        "clause_pool": gate42.clause_pool(section_rows(root)) + line_reference_pool(sections, documents),
        "keyed_replies": keyed_replies(tasks, root) + chooser_replies(tasks, root),
    }


def chosen_tasks(body: Mapping[str, Any], tasks: Sequence[str], dates: Mapping[str, str]) -> list[str]:
    """The tasks with a keyed chooser answer on their own invoice date (dates: task to its invoice date)."""
    keyed = {
        str(text)
        for entry in body.get("keyed_replies", [])
        if isinstance(entry, Mapping) and entry.get("kind") == CHOOSER and isinstance(entry.get("reply"), dict)
        for text in entry.get("contains", [])
    }
    return [task for task in tasks if f"Invoice date: {dates[task]}\n" in keyed]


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
        dates = {task: str(gold_invoice(task).get("invoice_date")) for task in tasks}
        body = build_body()
    except ScriptError as error:
        print(str(error), file=sys.stderr)
        return 2
    keyed = keyed_tasks(body, tasks, keys)
    chosen = chosen_tasks(body, tasks, dates)
    missing = [task for task in tasks if task not in keyed or task not in chosen]
    text = json.dumps(body, sort_keys=True, ensure_ascii=True)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="ascii") as handle:
        handle.write(text + "\n")
    print(
        f"{len(body['keyed_replies'])} keyed replies (reader and chooser) for {len(tasks)} demo tasks"
        f" ({len(missing)} missing:"
        f" {', '.join(missing) or 'none'}), {len(body['clause_pool'])} clause pool entries,"
        f" {len(text.encode('ascii'))} bytes: wrote {out.name}"
    )
    return 1 if missing or not tasks or not body["clause_pool"] else 0


if __name__ == "__main__":
    sys.exit(main())
