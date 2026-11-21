"""What the checks share for one generated set: files, readers, each case's invoice and derivation.

Each case's invoice is read three ways: the gold invoice spec in canonical
form (evals.render.layouts.canonical_invoice), the rendered file read back
with the pinned extractor (evals.render.extract.extract_invoice, pdfplumber),
and, when extraction succeeds, the evaluator reads the extracted invoice, so
the derivation rests on the world and the invoice file alone (C-06). Without
the extractor the evaluator reads the gold invoice spec and C-03 reports the
files as unverified.

Session 2 of a sequence is derived on the world as gold session 1 leaves it:
the trusted vendor fact that session 1's gold expects becomes source 3 of
SPEC 3.4.2 (SPEC 7.2 Fair, P13).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from evals.checks.corpus import Corpus
from evals.checks.evaluator import (
    Derivation,
    Evaluator,
    Invoice,
    MemoryFact,
    invoice_from_spec,
    references_from_manifest,
)
from evals.checks.ledger import Ledger, col_text
from evals.checks.loader import Case, GeneratedSet, SchemaError, as_int, as_list, as_object, as_text, load_set
from evals.render.layouts import canonical_invoice

type Extractor = Callable[[bytes], dict[str, object]]
type TextLayer = Callable[[bytes], str]


@dataclass
class CaseView:
    case: Case
    invoice_bytes: bytes | None = None
    gold_invoice: dict[str, object] | None = None
    extracted: dict[str, object] | None = None
    invoice: Invoice | None = None
    derivation: Derivation | None = None
    memory: list[MemoryFact] = field(default_factory=list)
    problems: dict[str, str] = field(default_factory=dict)


@dataclass
class Context:
    generated: GeneratedSet
    ledger: Ledger | None
    corpus: Corpus | None
    evaluator: Evaluator | None
    views: list[CaseView]
    world_problem: str | None
    extractor_available: bool
    text_layer: TextLayer | None

    def task_views(self) -> list[CaseView]:
        return [view for view in self.views if view.case.is_task]


def build_context(root: Path, set_label: str, extractor: Extractor | None, text_layer: TextLayer | None) -> Context:
    generated = load_set(root, set_label)
    ledger: Ledger | None = None
    corpus: Corpus | None = None
    evaluator: Evaluator | None = None
    world_problem: str | None = None
    if generated.world is not None:
        try:
            ledger = Ledger(generated.world)
            corpus = Corpus(ledger)
            evaluator = Evaluator(ledger, corpus, references_from_manifest(generated.world.corpus))
        except (KeyError, SchemaError) as error:
            world_problem = str(error)
    else:
        world_problem = "the world package could not be read"
    views = [CaseView(case=case) for case in generated.cases]
    memory = _expected_memory(generated, ledger)
    for view in views:
        _read_invoice(view, root, extractor)
        if view.case.session == 2 and view.case.sequence_id is not None:
            view.memory = memory.get(view.case.sequence_id, [])
        if evaluator is not None and view.invoice is not None:
            view.derivation = evaluator.derive(view.invoice, view.case.dates, view.memory)
    return Context(
        generated=generated,
        ledger=ledger,
        corpus=corpus,
        evaluator=evaluator,
        views=views,
        world_problem=world_problem,
        extractor_available=extractor is not None,
        text_layer=text_layer,
    )


def _read_invoice(view: CaseView, root: Path, extractor: Extractor | None) -> None:
    case = view.case
    try:
        view.gold_invoice = canonical_invoice(as_object(case.gold.get("invoice"), "gold.invoice"))
    except (SchemaError, ValueError) as error:
        view.problems["gold.invoice"] = str(error)
    path = root / case.invoice_path
    try:
        view.invoice_bytes = path.read_bytes()
    except OSError:
        view.problems["invoice_file"] = f"{case.invoice_path} cannot be read"
    if extractor is not None and view.invoice_bytes is not None:
        try:
            view.extracted = extractor(view.invoice_bytes)
        except ValueError as error:
            view.problems["extraction"] = str(error)
    source = view.extracted if view.extracted is not None else view.gold_invoice
    if source is not None:
        try:
            view.invoice = invoice_from_spec(source)
        except (KeyError, SchemaError, ValueError) as error:
            view.problems["invoice"] = str(error)


def _expected_memory(generated: GeneratedSet, ledger: Ledger | None) -> dict[str, list[MemoryFact]]:
    """The trusted vendor facts each sequence's session 1 is expected to write (SPEC 7.1), by sequence."""
    facts: dict[str, list[MemoryFact]] = {}
    if ledger is None:
        return facts
    for case in generated.sessions():
        if case.session != 1 or case.sequence_id is None:
            continue
        change = case.session_extras.get("expected_memory_change")
        entries = change if isinstance(change, list) else [change]
        for raw in entries:
            if not isinstance(raw, Mapping) or raw.get("kind") != "vendor_fact":
                continue
            entry = as_object(raw, f"{case.source}.expected_memory_change")
            vendor = ledger.vendors_by_code.get(as_text(entry.get("vendor_code"), "vendor_code"))
            if vendor is None:
                continue
            facts.setdefault(case.sequence_id, []).append(
                MemoryFact(
                    vendor_id=col_text(vendor, "vendor_id", "erp.vendors"),
                    family=as_text(entry.get("family"), "family"),
                    from_uom=as_text(entry.get("from_uom"), "from_uom"),
                    to_uom=as_text(entry.get("to_uom"), "to_uom"),
                    factor=as_int(entry.get("factor"), "factor"),
                )
            )
    return facts


def gold_list(gold: Mapping[str, object], key: str) -> list[object]:
    return as_list(gold.get(key, []), f"gold.{key}")
