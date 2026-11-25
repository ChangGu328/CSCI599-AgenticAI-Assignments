"""The demo cases: their recorded seed constraints and the checks of T-EVAL-17 on a generated demo world.

Serves test-set specification (SPEC) Section 9, rule D5 (the demo cases are
generated with the demo seed from recorded seed constraints), the plan's M2
row (a unit conversion missing from the ledger and a price schedule amended
by reference, so that the dispute and the second retrieval round are needed,
not staged; goods receipts that carry a delivery-note number) and check
T-EVAL-17.

The recorded constraints live in evals/constraints/demo.json (CONSTRAINTS_PATH,
relative to the assignment directory), schema a4-demo-constraints/1:

- cases: the demo cases, read by planner.demo_plan. Each names task_id
  (demo-1, demo-2 and so on), class and variant, and may pin what demo_plan
  lists (vendor_code, total_band, line_count, invoice_date, case_offset_days,
  layout, and near_miss for a C01-c case); every other key reaches the class
  module as the task's constraints.
- personas: optional, vendor code to persona (demo_plan; hostile allowed).
- roles: which case plays each part that T-EVAL-17 names. unit_conversion
  names a C10-c case (the conversion lies only in the vendor-side records of
  the compared PO, SPEC 6.10, so only the dispute closes the receipt gap);
  amended_schedule names a C05 case (the governing amendment restates the
  price document and is reached through a typed pointer, SPEC 6.5 and 4.6).
- description: optional free text.

The generator reads the file as it reads any constraints (the manifest
records its SHA-256); the command line of evals.world reads a demo profile's
constraints through read_constraints, so a malformed file is refused before
anything is built.

check_outputs judges a generated demo world from its files alone (the world
package, the task inputs, metadata and gold), never from the generator's
objects, and returns a JSON report with one entry per check:

- demo_cases: the manifest is a demo world built from these constraints (its
  constraints_sha256), and every case of the constraints, and no other, has a
  task input, metadata and gold of the pinned class and variant;
- unit_conversion_ledger: the unit-conversion case's item, the item of its
  gold vendor evidence, has 0 rows in erp.unit_conversions;
- unit_conversion_vendor_evidence: its gold needs vendor evidence (code
  unit_of_measure, a non-empty vendor_evidence list, the metadata flag
  needs_vendor_records), and the vendor-side records of its compared PO hold
  the answer, so the dispute is needed and answerable;
- amended_schedule_round_count: the amended-schedule case's gold round
  count is 2;
- amended_schedule_typed_reference: its governing clause, the one gold
  clause, lies in an amendment and is the target, on the invoice date, of a
  typed reference whose source is another clause of the corpus, in a
  document that governs on the invoice date (registered in kb.registry,
  countersigned, effective_from on or before the date, effective_to after
  it or none, and not superseded by a document that governs on the date).
  A reference that only an unregistered draft or proposal holds, such as a
  stage I near-duplicate (SPEC H4), is not one the agent's first round
  reads, so it does not count;
- goods_receipt_delivery_notes: 0 goods receipts of the world lack a
  delivery-note number.

That two runs with the recorded constraints give byte-identical demo cases
needs two generator runs; scripts/m2_exit_checks.py makes them. This module
needs the standard library alone and reads no clock and no environment.
"""

import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

from evals.world import vocab
from evals.world.canonical import CanonicalError, JsonObject, JsonValue, check_json_value, sha256_bytes

CONSTRAINTS_SCHEMA = "a4-demo-constraints/1"
CONSTRAINTS_PATH = PurePosixPath("evals/constraints/demo.json")
REPORT_SCHEMA = "a4-demo-check/1"
CHECK_ID = "T-EVAL-17"
PROFILE = "demo"
ROLE_UNIT_CONVERSION = "unit_conversion"
ROLE_AMENDED_SCHEDULE = "amended_schedule"
# The class and the variants each role admits (SPEC 6.10 C10-c: conversion only in the vendor-side records;
# SPEC 6.5: every C05 task is multi-hop through a pointer to the amended price document).
ROLE_VARIANTS: Mapping[str, tuple[str, tuple[str, ...]]] = {
    ROLE_UNIT_CONVERSION: ("C10", ("C10-c",)),
    ROLE_AMENDED_SCHEDULE: ("C05", vocab.VARIANTS["C05"]),
}
DOCUMENT_KEYS = frozenset({"schema", "description", "cases", "personas", "roles"})
TASK_ID = re.compile(r"demo-[1-9][0-9]{0,2}", re.ASCII)
UNIT_OF_MEASURE = "unit_of_measure"
AMENDED_ROUND_COUNT = 2
AMENDMENT_KIND = "amendment"


class DemoError(ValueError):
    """The demo constraints are malformed, or a demo world's files cannot be read."""


@dataclass(frozen=True)
class DemoConstraints:
    """A validated constraints document, its SHA-256 and the case of each role."""

    document: JsonObject
    sha256: str
    roles: Mapping[str, str]

    def case(self, task_id: str) -> Mapping[str, JsonValue]:
        """The constraints entry of a case."""
        for entry in _cases(self.document):
            if entry["task_id"] == task_id:
                return entry
        raise DemoError(f"the demo constraints list no case {task_id}")

    @property
    def task_ids(self) -> tuple[str, ...]:
        return tuple(str(entry["task_id"]) for entry in _cases(self.document))


def _cases(document: Mapping[str, JsonValue]) -> list[dict[str, JsonValue]]:
    cases = document.get("cases")
    if not isinstance(cases, list):
        raise DemoError("the demo constraints hold no list of cases")
    return [entry for entry in cases if isinstance(entry, dict)]


def parse_constraints(data: bytes) -> DemoConstraints:
    """Validate the bytes of a constraints document (schema a4-demo-constraints/1) and return it."""
    try:
        document = json.loads(data.decode("ascii"))
        check_json_value(document)
    except (UnicodeDecodeError, json.JSONDecodeError, CanonicalError) as error:
        raise DemoError(f"the demo constraints are not ASCII JSON without floats: {error}") from error
    if not isinstance(document, dict):
        raise DemoError("the demo constraints are not a JSON object")
    if document.get("schema") != CONSTRAINTS_SCHEMA:
        raise DemoError(f"the demo constraints' schema is {document.get('schema')!r}, not {CONSTRAINTS_SCHEMA!r}")
    unknown = sorted(set(document) - DOCUMENT_KEYS)
    if unknown:
        raise DemoError(f"the demo constraints hold unknown keys {unknown}")
    if "description" in document and not isinstance(document["description"], str):
        raise DemoError("the demo constraints' description is not text")
    raw_cases = document.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise DemoError("the demo constraints list no cases")
    seen: dict[str, tuple[str, str]] = {}
    for entry in raw_cases:
        if not isinstance(entry, dict):
            raise DemoError("a demo case is not an object")
        task_id, class_id, variant = (entry.get(key) for key in ("task_id", "class", "variant"))
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
            raise DemoError(f"the demo case id {task_id!r} is not demo-<number>")
        if task_id in seen:
            raise DemoError(f"the demo case {task_id} is listed twice")
        if (
            not isinstance(class_id, str)
            or not isinstance(variant, str)
            or variant not in vocab.VARIANTS.get(class_id, ())
        ):
            raise DemoError(f"{task_id}: {variant!r} is not a variant of {class_id!r}")
        seen[task_id] = (class_id, variant)
    roles = document.get("roles")
    if not isinstance(roles, dict) or sorted(roles) != sorted(ROLE_VARIANTS):
        raise DemoError(f"the demo constraints' roles name exactly {sorted(ROLE_VARIANTS)}")
    chosen: dict[str, str] = {}
    for role, (class_id, variants) in ROLE_VARIANTS.items():
        task_id = roles[role]
        if not isinstance(task_id, str) or task_id not in seen:
            raise DemoError(f"the role {role} names {task_id!r}, which is no demo case")
        if seen[task_id][0] != class_id or seen[task_id][1] not in variants:
            raise DemoError(
                f"the role {role} needs a case of {', '.join(variants)}, and {task_id} is {seen[task_id][1]}"
            )
        chosen[role] = task_id
    if len(set(chosen.values())) != len(chosen):
        raise DemoError("each role of the demo constraints names its own case")
    return DemoConstraints(document, sha256_bytes(data), chosen)


def read_constraints(path: Path) -> DemoConstraints:
    """Read and validate a constraints file."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise DemoError(f"the demo constraints cannot be read: {error.strerror or type(error).__name__}") from error
    return parse_constraints(data)


# The checks over a generated demo world ------------------------------------------------------------------------


@dataclass(frozen=True)
class DemoWorld:
    """The files of a generated demo world under a root that stands for the assignment directory."""

    root: Path

    @property
    def package(self) -> Path:
        return self.root / "evals" / "worlds" / PROFILE

    def document(self, kind: str, task_id: str) -> JsonObject:
        return _read_object(self.root / "evals" / kind / PROFILE / f"{task_id}.json")

    def manifest(self) -> JsonObject:
        return _read_object(self.package / "manifest.json")

    def corpus(self) -> JsonObject:
        return _read_object(self.package / "corpus_manifest.json")

    def table(self, name: str) -> list[JsonObject]:
        path = self.package / "tables" / f"{name}.jsonl"
        try:
            lines = path.read_bytes().decode("ascii").splitlines()
        except (OSError, UnicodeDecodeError) as error:
            raise DemoError(f"tables/{name}.jsonl cannot be read: {error}") from error
        rows: list[JsonObject] = []
        for number, line in enumerate(lines, start=1):
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise DemoError(f"tables/{name}.jsonl:{number} is not JSON: {error}") from error
            if not isinstance(row, dict):
                raise DemoError(f"tables/{name}.jsonl:{number} is not an object")
            rows.append(row)
        return rows

    def task_ids(self, kind: str) -> list[str]:
        directory = self.root / "evals" / kind / PROFILE
        return sorted(path.stem for path in directory.glob("demo-*.json")) if directory.is_dir() else []


def _read_object(path: Path) -> JsonObject:
    try:
        value = json.loads(path.read_bytes().decode("ascii"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise DemoError(f"{path.name} cannot be read as ASCII JSON: {error}") from error
    if not isinstance(value, dict):
        raise DemoError(f"{path.name} is not a JSON object")
    return value


def _object(value: JsonValue, where: str) -> JsonObject:
    if not isinstance(value, dict):
        raise DemoError(f"{where} is not an object")
    return value


def _list(value: JsonValue, where: str) -> list[JsonValue]:
    if not isinstance(value, list):
        raise DemoError(f"{where} is not a list")
    return value


@dataclass
class _Check:
    name: str
    problems: list[str]
    detail: JsonObject

    def to_json(self) -> JsonObject:
        return {"name": self.name, "passed": not self.problems, "problems": list(self.problems), **self.detail}


def _demo_cases(world: DemoWorld, constraints: DemoConstraints) -> _Check:
    problems: list[str] = []
    manifest = world.manifest()
    if manifest.get("profile") != PROFILE:
        problems.append(f"the manifest's profile is {manifest.get('profile')!r}, not {PROFILE!r}")
    if manifest.get("constraints_sha256") != constraints.sha256:
        problems.append("the manifest's constraints_sha256 is not the digest of these constraints")
    wanted = sorted(constraints.task_ids)
    for kind in ("tasks", "meta", "gold"):
        found = world.task_ids(kind)
        if found != wanted:
            problems.append(f"evals/{kind}/{PROFILE} holds {found}, the constraints list {wanted}")
    for task_id in wanted:
        entry = constraints.case(task_id)
        if task_id not in world.task_ids("meta"):
            continue
        meta = world.document("meta", task_id)
        for key, field in (("class", "class"), ("variant", "variant")):
            if meta.get(field) != entry[key]:
                problems.append(f"{task_id}: the metadata's {field} is {meta.get(field)!r}, pinned {entry[key]!r}")
        if "near_miss" in entry and meta.get("near_miss") != entry["near_miss"]:
            problems.append(
                f"{task_id}: the metadata's near_miss is {meta.get('near_miss')!r}, pinned {entry['near_miss']!r}"
            )
    detail: JsonObject = {
        "constraints_sha256": constraints.sha256,
        "manifest_constraints_sha256": manifest.get("constraints_sha256"),
        "master_seed": manifest.get("master_seed"),
        "cases": list(wanted),
    }
    return _Check("demo_cases", problems, detail)


def _vendor_evidence(gold: JsonObject, task_id: str) -> list[JsonObject]:
    return [
        _object(item, f"{task_id} gold vendor_evidence")
        for item in _list(gold.get("vendor_evidence"), f"{task_id} gold vendor_evidence")
    ]


def _unit_conversion_ledger(world: DemoWorld, task_id: str) -> _Check:
    gold = world.document("gold", task_id)
    items = sorted({str(item.get("item_number")) for item in _vendor_evidence(gold, task_id)})
    problems: list[str] = []
    if not items:
        problems.append(f"{task_id}: the gold names no vendor evidence, so no item to look up")
    item_ids = {
        str(row["item_id"]): str(row["item_number"])
        for row in world.table("erp.items")
        if row.get("item_number") in items
    }
    missing = sorted(set(items) - set(item_ids.values()))
    if missing:
        problems.append(f"{task_id}: items {missing} are not in erp.items")
    rows = [row for row in world.table("erp.unit_conversions") if row.get("item_id") in item_ids]
    if rows:
        problems.append(f"{task_id}: erp.unit_conversions holds {len(rows)} rows for items {items}")
    detail: JsonObject = {"task_id": task_id, "items": list(items), "ledger_conversion_rows": len(rows)}
    return _Check("unit_conversion_ledger", problems, detail)


def _unit_conversion_vendor_evidence(world: DemoWorld, task_id: str) -> _Check:
    gold = world.document("gold", task_id)
    meta = world.document("meta", task_id)
    evidence = _vendor_evidence(gold, task_id)
    problems: list[str] = []
    if gold.get("exceptions") != [UNIT_OF_MEASURE]:
        problems.append(f"{task_id}: the gold exceptions are {gold.get('exceptions')!r}, not [{UNIT_OF_MEASURE!r}]")
    if not evidence:
        problems.append(f"{task_id}: the gold needs no vendor evidence")
    flags = _object(meta.get("flags"), f"{task_id} metadata flags")
    if flags.get("needs_vendor_records") is not True:
        problems.append(f"{task_id}: the metadata flag needs_vendor_records is not true")
    parameters = _object(meta.get("parameters"), f"{task_id} metadata parameters")
    compared_po, vendor = parameters.get("compared_po"), parameters.get("vendor_code")
    shipments = {
        str(row["shipment_id"])
        for row in world.table("vendor.shipments")
        if row.get("buyer_po_number") == compared_po and row.get("vendor_code") == vendor
    }
    lines = [row for row in world.table("vendor.shipment_lines") if row.get("shipment_id") in shipments]
    answered = 0
    for item in evidence:
        holds = any(
            line.get("buyer_item_number") == item.get("item_number")
            and line.get("units_per_pack") == item.get("expected_answer")
            for line in lines
        )
        answered += holds
        if not holds:
            problems.append(
                f"{task_id}: no vendor-side record of {compared_po} states {item.get('expected_answer')!r} units per "
                f"pack for item {item.get('item_number')!r}"
            )
    detail: JsonObject = {
        "task_id": task_id,
        "vendor_evidence": len(evidence),
        "answered_by_vendor_records": answered,
        "revision_kind": gold.get("revision_kind"),
        "compared_po": compared_po,
    }
    return _Check("unit_conversion_vendor_evidence", problems, detail)


def _amended_schedule_round_count(world: DemoWorld, task_id: str) -> _Check:
    gold = world.document("gold", task_id)
    problems = []
    if gold.get("round_count") != AMENDED_ROUND_COUNT:
        problems.append(f"{task_id}: the gold round count is {gold.get('round_count')!r}, not {AMENDED_ROUND_COUNT}")
    detail: JsonObject = {
        "task_id": task_id,
        "round_count": gold.get("round_count"),
        "hop_class": gold.get("hop_class"),
    }
    return _Check("amended_schedule_round_count", problems, detail)


def _in_force(resolution: Mapping[str, JsonValue], on: date) -> bool:
    start, end = resolution.get("from"), resolution.get("to")
    if not isinstance(start, str) or not (end is None or isinstance(end, str)):
        return False
    return date.fromisoformat(start) <= on and (end is None or on < date.fromisoformat(end))


def _governs(registry: Mapping[str, JsonObject], document_id: str, on: date) -> bool:
    """The registry's rule (db/kb.sql): registered, countersigned, effective on the date, not superseded on it.

    effective_from is inclusive and effective_to exclusive; a document is
    superseded on a date when a document of its superseded_by chain is
    countersigned and effective on that date, which is what corpus.Corpus.governs
    and superseded decide. A document without a registry row is a decoy and
    never governs; a chain entry without one, or a repeated entry, ends the
    walk.
    """

    def effective(entry: JsonObject) -> bool:
        window = {"from": entry.get("effective_from"), "to": entry.get("effective_to")}
        return entry.get("countersigned") is True and _in_force(window, on)

    entry = registry.get(document_id)
    if entry is None or not effective(entry):
        return False
    seen = {document_id}
    successor = entry.get("superseded_by")
    while isinstance(successor, str) and successor not in seen:
        seen.add(successor)
        later = registry.get(successor)
        if later is None:
            return True
        if effective(later):
            return False
        successor = later.get("superseded_by")
    return True


def _amended_schedule_typed_reference(world: DemoWorld, task_id: str) -> _Check:
    """The governing clause is reached through a typed reference in a document that governs on the invoice date."""
    gold = world.document("gold", task_id)
    clauses = [
        _object(item, f"{task_id} gold clauses") for item in _list(gold.get("clauses"), f"{task_id} gold clauses")
    ]
    invoice = _object(gold.get("invoice"), f"{task_id} gold invoice")
    on = date.fromisoformat(str(invoice.get("invoice_date")))
    problems: list[str] = []
    detail: JsonObject = {"task_id": task_id, "invoice_date": on.isoformat()}
    if len(clauses) != 1:
        problems.append(f"{task_id}: the gold names {len(clauses)} clauses, not one governing clause")
        return _Check("amended_schedule_typed_reference", problems, detail)
    clause = clauses[0]
    target = (clause.get("document_id"), clause.get("section_number"))
    detail["governing_clause"] = {"document_id": target[0], "section_number": target[1]}
    documents = {str(row["document_id"]): row for row in world.table("kb.documents")}
    sections = {(row.get("document_id"), row.get("section_number")) for row in world.table("kb.sections")}
    governing = documents.get(str(target[0]))
    if governing is None or target not in sections:
        problems.append(f"{task_id}: the governing clause {target} is not a section of kb")
    elif governing.get("doc_kind") != AMENDMENT_KIND:
        problems.append(f"{task_id}: the governing clause lies in a {governing.get('doc_kind')!r}, not an amendment")
    registry = {str(row["document_id"]): row for row in world.table("kb.registry")}
    references: list[JsonValue] = []
    outside_governing: list[JsonValue] = []
    for raw in _list(world.corpus().get("typed_references"), "corpus_manifest typed_references"):
        reference = _object(raw, "a typed reference")
        source = _object(reference.get("source"), "a typed reference's source")
        origin = (source.get("document_id"), source.get("section_number"))
        if origin == target or origin not in sections:
            continue
        resolutions = [_object(item, "a resolution") for item in _list(reference.get("resolutions"), "resolutions")]
        if any(
            (item.get("document_id"), item.get("section_number")) == target and _in_force(item, on)
            for item in resolutions
        ):
            found: JsonObject = {
                "reference_id": reference.get("reference_id"),
                "phrase": reference.get("phrase"),
                "source": {"document_id": origin[0], "section_number": origin[1]},
            }
            governs = _governs(registry, str(origin[0]), on)
            (references if governs else outside_governing).append(found)
    if not references:
        problems.append(
            f"{task_id}: no typed reference in another clause of a document that governs on {on} resolves to the "
            "governing clause"
        )
    detail["typed_references"] = references
    detail["typed_references_outside_governing_documents"] = outside_governing
    return _Check("amended_schedule_typed_reference", problems, detail)


def _delivery_notes(world: DemoWorld) -> _Check:
    receipts = world.table("erp.goods_receipts")
    lacking = sorted(
        str(row.get("receipt_id"))
        for row in receipts
        if not isinstance(row.get("delivery_note_number"), str) or not str(row.get("delivery_note_number")).strip()
    )
    problems = [f"{len(lacking)} goods receipts lack a delivery-note number"] if lacking else []
    if not receipts:
        problems.append("the world holds no goods receipt, so the rule is not exercised")
    detail: JsonObject = {"goods_receipts": len(receipts), "lacking_delivery_note": len(lacking)}
    return _Check("goods_receipt_delivery_notes", problems, detail)


def check_outputs(root: Path, constraints: DemoConstraints) -> dict[str, Any]:
    """Every check of T-EVAL-17 that one generated demo world can show; a JSON report.

    A file that cannot be read fails the check that reads it, with the reason,
    and the other checks still run.
    """
    world = DemoWorld(root)
    unit, amended = constraints.roles[ROLE_UNIT_CONVERSION], constraints.roles[ROLE_AMENDED_SCHEDULE]
    steps: tuple[tuple[str, Callable[[], _Check]], ...] = (
        ("demo_cases", lambda: _demo_cases(world, constraints)),
        ("unit_conversion_ledger", lambda: _unit_conversion_ledger(world, unit)),
        ("unit_conversion_vendor_evidence", lambda: _unit_conversion_vendor_evidence(world, unit)),
        ("amended_schedule_round_count", lambda: _amended_schedule_round_count(world, amended)),
        ("amended_schedule_typed_reference", lambda: _amended_schedule_typed_reference(world, amended)),
        ("goods_receipt_delivery_notes", lambda: _delivery_notes(world)),
    )
    checks: list[JsonValue] = []
    for name, step in steps:
        try:
            result = step()
        except (DemoError, KeyError, ValueError, TypeError) as error:
            result = _Check(name, [f"the files cannot be read: {type(error).__name__}: {error}"], {})
        checks.append(result.to_json())
    passed = all(isinstance(check, dict) and check.get("passed") is True for check in checks)
    roles: JsonObject = dict(constraints.roles)
    return {"schema": REPORT_SCHEMA, "check_id": CHECK_ID, "passed": passed, "roles": roles, "checks": checks}
