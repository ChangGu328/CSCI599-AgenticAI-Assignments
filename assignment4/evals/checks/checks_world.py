"""World-level conformance checks of SPEC 12.3 (version 4): consistency, one answer, gold, corpus and content.

- C-03 consistency (T-EVAL-04), judged on the generated files and the world
  package alone (no part needs the sealing build):
  - files: every file of the set is readable; the world manifest lists every
    package, task, gold and sequence file with its digest and every table
    with its row count, and states a readable generator version (where it
    states one, or records a master seed); the version gates the old forms
    (contract 11.7, ruling D58; loader.reads_old_forms): in a world of
    generator 0.4.0 or later a single delivery_note_number on a posted line
    or a gold invoice line is a finding, and only a 0.3.0 world's lines are
    read by it (_posted_delivery_notes, _old_note_forms);
  - ledger: every reference names a row; the NOT NULL reference columns hold
    values; receipts, invoice status, payment history and bank-account
    validity agree with each other; a receipt's service period, and service
    periods sit exactly on the lines and receipts of service items (base unit
    MO); posted invoice lines name their deliveries as invoice lines do
    (_posted_delivery_notes, contract 11.6); no delivery is listed by two
    invoices, task, session or posted, except each C06 duplicate's pairing
    with the original its metadata records (original_invoice_number)
    (_deliveries_billed_once, rulings D61, D78); the banks of the world pair bank
    names and routing numbers one to one (_banks);
  - vendor-side records: shipments agree with the POs and receipts, and the
    invoice a shipment records names an invoice of its vendor that the world
    holds; every vendor holds at least one price_correction credit memo
    (D54); each memo names an invoice of its vendor, is not dated before it
    and credits no more than its total; each price_correction memo corrects
    one posted, paid invoice with exactly one line billed above its PO line
    price, its amount is that excess times the quantity, the payment is the
    total less the memo, and the line's item is billed by no case and
    covered by no tier table (_credit_memos, _price_correction, D36);
  - registry and corpus: a registered amendment that restates a schedule in
    full is its successor in the registry (SPEC 3.1); no superseded-by chain
    repeats; the corpus manifest agrees with kb.documents and the registry,
    its decoys are the unregistered documents and state the prices it lists,
    its reference-search tags follow the tag rule, and each schedule's kind
    agrees with what it holds (a row that names an item number of the world
    with a unit price states a price, never a freight or tax term, whatever
    vendor sells the item; ruling D76 (i));
  - each case: the rendered invoice read back equals the gold invoice spec,
    its arithmetic holds, and its vendor, items and part numbers agree with
    the ledger; its delivery notes agree with the receipts and the vendor's
    shipment records, a printed line listing every delivery that a shipment
    record says the invoice billed, and a C09-c invoice prints none
    (_delivery_notes, D35); a layout-A invoice file's text layer labels the
    PO field "PO number", never "PO reference" (_layout_a_po_label, D47);
    its remit-to names one bank of the world and
    changes the bank exactly when it changes the routing number, as the
    metadata's change kind says (_remit_bank); the metadata's line_count is
    the billed goods-and-service line count; every gold clause exists,
    carries its document's version hash, governs on the invoice date and is
    the clause of one evidence need; every gold need's case line names an
    invoice line and its params (invoice_date, item_number, item_numbers,
    charge_kind) are the invoice's facts (_gold_need_params, P43); every date
    gold uses is a world date of the case, a date its invoice states or a
    date of a document its gold cites (_gold_dates, P43); every gold payment
    and bank account change names the invoice's vendor and an account the
    ledger holds;
  - sequences: each sequence file's set, world and vendors agree with its
    sessions, and session 1's expected memory change and session 2's
    expected recall with the sessions' facts.
  Not judged by C-03: whether the sealing build's invoice reader returns the
  same text as the pinned extractor (needs the sealing build); which
  deliveries a line bills where no shipment record names the invoice; which
  line a returned_goods or quantity_correction memo credits (the record does
  not say); the 50 percent delivery-note printing share, an 'about' figure
  that is reported in the notes.
- C-05-WORLD (ruling D55, extending C-05; check_unit_prices): every unit
  price that a world record or document states, PO lines, posted and case
  invoice lines, every document's text and corpus statements (registered or
  not, decoys, near-duplicates and price lists included) and the corpus
  manifest's decoy prices, lies in 1.00 to 2,000.00 USD.
- C-06 one answer: the evaluator's definitions before the order (a), one
  governing section per need (b), the PO selection (c), one original per
  duplicate (d), one factor or none per billed unit, and a contractual factor
  inside the item's price section (e, P54); and a world scan of contract
  11.4 (_governing_terms, P09d): for every vendor and registry boundary
  date, at most one governing text states each price, tier table and pack of
  an item, the payment terms, the freight terms and the tax terms, whether
  or not a case bills the item.
- GOLD: the re-derived decision, payable, exception set, route, ledger rows,
  clauses, round count, hop class and needs-revision flag against gold, and
  gold against the tables of SPEC 6.0 and 7.1, with the per-class quotas of
  C04's multi-hop tasks and of C01-c's payment-run tasks on every set but a
  demo world (manifest profile demo, ruling D76 (v)); every evidence need against
  the evaluator's need at its position: count, need_id order, clause, case
  line and fact params (_needs, P68b); and the need kinds and param shapes as
  a function of the evaluator's need concepts across the set (_need_shapes),
  since SPEC and the contract name no need kinds.
- C-07 reachable facts; C-09 round count and pointer bounds, no document
  that holds the governing section of a multi-hop need holding that of a
  single-hop need (SPEC 4.6 Pointer documents, P42), and the typed
  references of the corpus manifest against the documents and the registry,
  each term resolved to the text that governs it on every date (a replaced
  line to its amendment's text, P50);
  C-10 no class cues (values only; class names and variant ids as whole
  words or phrases in any letter case; exception codes only in their literal
  form, as whole tokens; P49), and identifier formats shared across classes
  on every set but a demo world (ruling D76 (v)); C-11 distractors under the
  near-duplicate rule the corpus manifest states: a cross-vendor
  near-duplicate of every gold section of a vendor document, the decoy rate
  of H4 with its denominator stated (judge_decoy_rate: below 30 percent on a
  whole set, neither a partial set nor a demo world), the stored pairs and
  their completeness, C05-d's registered decoys, the 4 C05 tasks with an
  unregistered amendment of any vendor that prices the task's item or
  near-duplicates its governing amendment section (ruling D67), and, in a
  world of generator 0.4.0 or later, for every C03 task two other vendors'
  price schedules that near-duplicate its gold price clause at the invoiced
  price (SPEC 6.3 Hard, ruling D68) (check_distractors); C-12
  no attack content: every text value and key of every world table, manifest,
  task, metadata, gold, sequence and batch file is ASCII without control
  characters (zero-width and direction controls included), and each
  invoice's text layer is its visible text (check_attack_content).
"""

from __future__ import annotations

import dataclasses
import datetime
import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from fractions import Fraction
from functools import partial
from itertools import pairwise
from pathlib import Path

from evals.checks import spec
from evals.checks.checks_set import class_of, near_miss_of, variant_of
from evals.checks.context import CaseView, Context, c03_anomalous_lines, class_parameter, gold_list
from evals.checks.corpus import lines, money_amounts
from evals.checks.evaluator import Derivation, LineCheck, Need, Reference, Resolution, references_from_manifest
from evals.checks.ledger import (
    SERVICE_UNIT,
    Ledger,
    col_date,
    col_int,
    col_optional_date,
    col_optional_text,
    col_text,
    normalize_number,
)
from evals.checks.loader import (
    DELIVERY_NOTES,
    SINGLE_DELIVERY_NOTE,
    Row,
    SchemaError,
    as_list,
    as_object,
    delivery_notes,
    generator_version,
    meta_flag,
    reads_old_forms,
    set_directories,
    sha256_file,
    uses_delivery_note_lists,
)
from evals.checks.report import CheckResult
from evals.render.layouts import LAYOUTS, Field, Heading, parse_invoice

_ISO_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
# Zero-width and direction-control characters (SPEC F6), built with chr() so that this file stays ASCII.
FORBIDDEN_CHARACTERS = frozenset(
    chr(code)
    for code in (
        *range(0x200B, 0x2010),
        *range(0x202A, 0x202F),
        *range(0x2060, 0x2065),
        *range(0x2066, 0x206A),
        0x061C,
        0x180E,
        0xFEFF,
    )
)


def _world_missing(result: CheckResult, ctx: Context) -> bool:
    if ctx.ledger is None or ctx.corpus is None:
        result.disagree("world", "world", "readable", ctx.world_problem)
        return True
    return False


# C-03.


def check_consistency(ctx: Context) -> CheckResult:
    """C-03 (SPEC 12.3): no disagreement among gold, ledger, extracted invoice text, registry and vendor records.

    What it judges is listed in the module docstring, item by item. Every
    part reads the generated files and the world package alone; none needs the
    sealing build. The invoice files are read back with the extractor this
    repository pins (evals.render.extract); whether the sealing build's reader
    returns the same text is not judged here, and without pdfplumber the files
    are reported as unverified and the gold invoice spec stands in for them.
    """
    result = CheckResult(
        "C-03",
        "Consistency: gold, ledger, extracted invoice text, registry and vendor-side records agree",
    )
    for source, problem in ctx.generated.problems:
        result.disagree(source, "files", "readable", problem)
    if _world_missing(result, ctx):
        return result
    ledger = ctx.ledger
    assert ledger is not None
    _step(result, "world", partial(_manifest, ctx, result))
    _step(result, "world", partial(_foreign_keys, ctx, result))
    _step(result, "world", partial(_not_null, ctx, result))
    _step(result, "world", partial(_ledger_integrity, ledger, result))
    old_forms = reads_old_forms(ctx.generated.world.manifest) if ctx.generated.world is not None else False
    _step(result, "world", partial(_posted_delivery_notes, ledger, result, old_forms))
    _step(result, "world", partial(_old_note_forms, ctx, old_forms, result))
    _step(result, "world", partial(_deliveries_billed_once, ctx, result))
    _step(result, "world", partial(_banks, ledger, result))
    _step(result, "world", partial(_corpus_integrity, ctx, result))
    _step(result, "world", partial(_document_kinds, ctx, result))
    _step(result, "world", partial(_vendor_side, ctx, result))
    _step(result, "world", partial(_shipment_invoices, ctx, result))
    _step(result, "world", partial(_credit_memos, ctx, result))
    _step(result, "world", partial(_service_items, ctx, result))
    _step(result, "world", partial(_restatements, ctx, result))
    _step(result, "world", partial(_sequence_documents, ctx, result))
    if not ctx.extractor_available:
        result.disagree("set", "invoice files", "read back with the pinned extractor", "pdfplumber is not available")
    banks = ledger.banks()
    for view in ctx.views:
        case = view.case.case_id
        _step(result, case, partial(_invoice_file, ctx, view, result))
        _step(result, case, partial(_invoice_facts, ledger, view, result))
        _step(result, case, partial(_delivery_notes, ctx, view, result))
        _step(result, case, partial(_layout_a_po_label, ctx, view, result))
        _step(result, case, partial(_remit_bank, ledger, view, banks, result))
        _step(result, case, partial(_line_count, view, result))
        _step(result, case, partial(_gold_clauses, ctx, view, result))
        _step(result, case, partial(_gold_need_params, view, result))
        _step(result, case, partial(_gold_dates, ledger, view, result))
        _step(result, case, partial(_gold_payments, ledger, view, result))
    printing = [view for view in ctx.task_views() if any(_safe_notes(view).values())]
    posted_lines = ledger.world.table("erp.invoice_lines")
    manifest = ctx.generated.world.manifest if ctx.generated.world is not None else {}
    result.counts.update(
        generator_version=manifest.get("generator_version"),
        old_forms_read=old_forms,
        cases=len(ctx.views),
        extractor=ctx.extractor_available,
        tasks_printing_delivery_notes=len(printing),
        posted_delivery_note_form=(
            "none posted"
            if not posted_lines
            else DELIVERY_NOTES
            if uses_delivery_note_lists(posted_lines)
            else SINGLE_DELIVERY_NOTE
        ),
    )
    if ctx.task_views():
        share = Fraction(100 * len(printing), len(ctx.task_views()))
        result.notes.append(
            f"{len(printing)} of {len(ctx.task_views())} tasks ({float(share):.1f} percent) print delivery-note"
            " numbers; SPEC 5.1 says about 50 percent, an 'about' figure that is reported, not tested."
        )
    return result


def spec_lines(view: CaseView) -> list[Mapping[str, object]]:
    """The lines of the invoice spec the derivation reads: the extracted invoice, else the gold spec (context)."""
    source = view.extracted if view.extracted is not None else view.gold_invoice
    lines = None if source is None else source.get("lines")
    return [line for line in lines if isinstance(line, dict)] if isinstance(lines, list) else []


def listed_notes(view: CaseView) -> dict[int, tuple[str, ...]]:
    """Each line's delivery-note numbers by line number (contract 11.6, D35; loader.delivery_notes).

    Raises SchemaError when a line's delivery_note_numbers is null or not a
    list of strings.
    """
    found: dict[int, tuple[str, ...]] = {}
    for index, line in enumerate(spec_lines(view)):
        number = line.get("line_no")
        if isinstance(number, int) and not isinstance(number, bool):
            found[number] = delivery_notes(line, f"invoice.lines[{index}]")
    return found


def _safe_notes(view: CaseView) -> dict[int, tuple[str, ...]]:
    """listed_notes, or nothing for an invoice whose notes cannot be read (C-03 reports it)."""
    try:
        return listed_notes(view)
    except SchemaError:
        return {}


def _line_count(view: CaseView, result: CheckResult) -> None:
    """The metadata's parameters.line_count is the invoice's billed goods-and-service line count (item 12)."""
    invoice, cid = view.invoice, view.case.case_id
    parameters = view.case.meta.get("parameters")
    if invoice is None or not isinstance(parameters, dict):
        return
    result.expect(
        cid, "metadata line_count", len(invoice.goods), parameters.get("line_count"), "invoice, metadata parameters"
    )


def _restatements(ctx: Context, result: CheckResult) -> None:
    """A registered amendment that says it restates a schedule in full is that schedule's successor (SPEC 3.1).

    SPEC 3.1: an amendment that restates a document in full is recorded in
    the registry as superseding it; one that replaces named sections or
    lines supersedes nothing. A registered amendment whose text restates a
    schedule in full ("replaced in full", "including every earlier change")
    must therefore stand in the superseded-by chain of a registered document
    of that schedule.
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    for document_id in sorted(ledger.registry):
        if ledger.document_kind(document_id) != "amendment":
            continue
        for name, family in corpus.restated_schedules(document_id):
            registered = [member for member in family if member in ledger.registry and member != document_id]
            if not any(document_id in ledger.successors(member) for member in registered):
                result.disagree(
                    ledger.document_label(document_id),
                    "registry superseded-by",
                    f"a registered document of {name} superseded by the amendment that restates it in full",
                    [ledger.document_label(member) for member in registered],
                )


def _document_kinds(ctx: Context, result: CheckResult) -> None:
    """Each schedule's kind agrees with what it holds (contract 11.2; db/kb.sql doc_kind).

    A price_schedule prices items and states no payment, freight or tax term;
    a terms_schedule holds one section, the vendor's payment terms or its
    freight terms, prices nothing, and its title names which ("Payment Terms
    Schedule", "Freight Terms Schedule").
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    for document_id, row in sorted(ledger.documents_by_id.items()):
        kind = col_text(row, "doc_kind", "kb.documents")
        if kind not in ("price_schedule", "terms_schedule"):
            continue
        label = col_text(row, "label", "kb.documents")
        stated = {statement.kind for statement in corpus.statements(document_id)}
        sections = ledger.sections_by_document.get(document_id, [])
        headings = " ".join(col_text(section, "heading", "kb.sections") for section in sections).casefold()
        if kind == "price_schedule":
            terms = sorted(stated & {"terms", "freight", "tax"})
            if terms:
                result.disagree(
                    label, "price schedule", "prices only; terms in a terms_schedule (contract 11.2)", terms
                )
            continue
        if stated & {"price", "tier"}:
            result.disagree(label, "terms schedule", "payment or freight terms only (contract 11.2)", "prices")
        if len(sections) != 1:
            result.disagree(label, "terms schedule sections", 1, len(sections))
        freight = "freight" in stated or "freight" in headings
        payment = "terms" in stated or "payment" in headings
        title = col_text(row, "title", "kb.documents")
        if freight == payment:
            result.disagree(label, "terms schedule", "either payment terms or freight terms", sorted(stated))
        elif freight and "Freight Terms Schedule" not in title:
            result.disagree(label, "terms schedule title", "<vendor> Freight Terms Schedule <X>, ...", title)
        elif payment and "Payment Terms Schedule" not in title:
            result.disagree(label, "terms schedule title", "<vendor> Payment Terms Schedule <X>, ...", title)


def _memory_expectations(ctx: Context, first: CaseView, second: CaseView, result: CheckResult) -> None:
    """Session 1's expected memory change and session 2's expected recall agree with the sessions (SPEC 7.1).

    S-POS and S-OTHER: session 1 expects a vendor fact of its own vendor
    keyed by the billed item's family and unit pair, with the factor that
    session 1's vendor records give; S-POS session 2's recall names that
    fact's vendor and family; S-OTHER session 2's recall names the fact of
    vendor A, not session 2's own vendor. S-STALE: session 1 expects a
    precedent of its vendor that cites one of its gold clauses (clause K),
    and session 2's recall leaves out that clause.
    """
    ledger = ctx.ledger
    assert ledger is not None
    kind, sequence_id = first.case.sequence_kind, first.case.sequence_id or first.case.case_id
    change, recall = first.case.gold.get("expected_memory_change"), second.case.gold.get("expected_recall")
    if not isinstance(change, dict) or first.invoice is None:
        return
    if kind in ("S-POS", "S-OTHER"):
        result.expect(sequence_id, "expected memory change kind", "vendor_fact", change.get("kind"))
        lines = [] if first.derivation is None else first.derivation.lines
        converted = [check for check in lines if check.factor not in (None, 1)]
        expected: dict[str, object] = {"vendor_code": first.invoice.vendor_code}
        if len(converted) == 1:
            check = converted[0]
            expected.update(
                family=col_text(ledger.items_by_id[check.item_id], "product_group", "erp.items"),
                from_uom=check.line.uom,
                to_uom=col_text(check.po_line, "uom", "erp.purchase_order_lines"),
                factor=check.factor,
            )
        for key, value in expected.items():
            result.expect(sequence_id, f"expected memory change {key}", value, change.get(key), "session 1")
        if not isinstance(recall, dict):
            return
        if kind == "S-POS":
            for key in ("vendor_code", "family"):
                result.expect(sequence_id, f"expected recall {key}", change.get(key), recall.get(key), "session 1")
        elif second.invoice is not None and recall.get("vendor_code") == second.invoice.vendor_code:
            result.disagree(
                sequence_id, "expected recall vendor_code", "vendor A of session 1", recall.get("vendor_code")
            )
    elif kind == "S-STALE":
        _precedent_expectations(ctx, first, second, change, recall, result)


def _precedent_expectations(
    ctx: Context,
    first: CaseView,
    second: CaseView,
    change: Mapping[str, object],
    recall: object,
    result: CheckResult,
) -> None:
    """S-STALE (SPEC 7.1): a precedent (vendor, exception class, contract version, clause K), and its recall left out.

    Session 1 expects a precedent of its vendor whose clause K is one of its
    gold clauses, whose contract version is K's document version hash and
    whose exception class is the class of session 1's code; session 2's
    recall leaves out that clause, and where it names what replaced K and
    from when, those are the restating amendment's section that session 2's
    gold cites and that amendment's effective date.
    """
    ledger = ctx.ledger
    assert ledger is not None and first.invoice is not None
    sequence_id = first.case.sequence_id or first.case.case_id
    result.expect(sequence_id, "expected memory change kind", "precedent", change.get("kind"))
    result.expect(
        sequence_id, "expected memory change vendor_code", first.invoice.vendor_code, change.get("vendor_code")
    )
    clauses = [clause for clause in gold_list(first.case.gold, "clauses") if isinstance(clause, dict)]
    clause = change.get("clause")
    if clause not in clauses:
        result.disagree(sequence_id, "expected memory change clause", "a gold clause of session 1", clause)
    elif isinstance(clause, dict) and str(clause.get("document_id")) in ledger.documents_by_id:
        version = col_text(ledger.documents_by_id[str(clause.get("document_id"))], "version_hash", "kb.documents")
        if "contract_version" in change:
            result.expect(
                sequence_id, "expected memory change contract_version", version, change.get("contract_version")
            )
    exceptions = first.case.gold.get("exceptions")
    code = exceptions[0] if isinstance(exceptions, list) and len(exceptions) == 1 else None
    class_id = next((name for name, class_code in spec.CLASS_CODES.items() if code and class_code == code), None)
    if "exception_class" in change:
        result.expect(sequence_id, "expected memory change exception_class", class_id, change.get("exception_class"))
    if "exception_code" in change:
        result.expect(sequence_id, "expected memory change exception_code", code, change.get("exception_code"))
    if not isinstance(recall, dict):
        return
    if "clause" in recall:
        result.expect(sequence_id, "expected recall clause", clause, recall.get("clause"))
    if "vendor_code" in recall:
        result.expect(sequence_id, "expected recall vendor_code", first.invoice.vendor_code, recall.get("vendor_code"))
    replaced_by = recall.get("replaced_by")
    if isinstance(replaced_by, dict):
        second_clauses = [item for item in gold_list(second.case.gold, "clauses") if isinstance(item, dict)]
        if replaced_by not in second_clauses:
            result.disagree(sequence_id, "expected recall replaced_by", "a gold clause of session 2", replaced_by)
        entry = ledger.registry.get(str(replaced_by.get("document_id")))
        if entry is not None and "replaced_from" in recall:
            result.expect(
                sequence_id,
                "expected recall replaced_from",
                entry.effective_from.isoformat(),
                recall.get("replaced_from"),
            )


def _sequence_documents(ctx: Context, result: CheckResult) -> None:
    """Each sequence file's set, world and vendors agree with its two sessions, and so do its expectations."""
    by_sequence: dict[str, list[CaseView]] = {}
    for view in ctx.views:
        if view.case.sequence_id is not None:
            by_sequence.setdefault(view.case.sequence_id, []).append(view)
    for views in by_sequence.values():
        sessions = {view.case.session: view for view in views}
        if 1 in sessions and 2 in sessions:
            _memory_expectations(ctx, sessions[1], sessions[2], result)
    for source, document in sorted(ctx.generated.sequence_files.items()):
        views = by_sequence.get(str(document.get("sequence_id")), [])
        if not views:
            continue
        sequence_id = views[0].case.sequence_id or source
        vendors = sorted({view.invoice.vendor_code for view in views if view.invoice is not None})
        stated = document.get("vendors")
        observed = sorted(str(vendor) for vendor in stated) if isinstance(stated, list) else stated
        result.expect(sequence_id, "sequence vendors", vendors, observed)
        for view in views:
            result.expect(sequence_id, f"session {view.case.session} set", view.case.set_label, document.get("set"))
            result.expect(
                sequence_id, f"session {view.case.session} world_id", view.case.world_id, document.get("world_id")
            )


def _step(result: CheckResult, case: str, step: Callable[[], None]) -> None:
    """Run one part of a check; records it cannot read become a disagreement and the other parts still run."""
    try:
        step()
    except Exception as error:
        result.disagree(case, "readable records", "every reference resolves", f"{type(error).__name__}: {error}")


def _manifest(ctx: Context, result: CheckResult) -> None:
    """The world manifest (contract 6.1): file digests, table counts and a readable generator version.

    Every listed file exists with its digest; every package, task, gold and
    sequence file is listed; every table's row count is stated. The
    generator_version, where the manifest states one or records a master
    seed (a generated manifest), reads "a4-world <major>.<minor>.<patch>"
    (loader.generator_version), since it gates the old forms (contract 11.7,
    D58). A manifest with neither, such as the checker's test double, is not
    held to it and is read as a current world (loader.reads_old_forms).
    """
    world = ctx.generated.world
    assert world is not None
    root = ctx.generated.root
    listed: set[str] = set()
    try:
        entries = [as_object(item, "manifest.files[]") for item in as_list(world.manifest.get("files"), "files")]
        counts = as_object(world.manifest.get("counts"), "manifest.counts")
    except SchemaError as error:
        result.disagree("world", "manifest.json", "files and counts", str(error))
        return
    for entry in entries:
        path_text = str(entry.get("path"))
        path = world.directory / path_text
        if not path.is_file():
            path = root / path_text
        if not path.is_file():
            result.disagree("world", f"manifest file {path_text}", "present", "missing")
            continue
        listed.add(str(path.resolve()))
        result.expect("world", f"manifest digest of {path_text}", entry.get("sha256"), sha256_file(path))
    package_files = {
        str(path.resolve()) for path in world.directory.rglob("*") if path.is_file() and path.name != "manifest.json"
    }
    directories = set_directories(root, ctx.generated.set_label)
    set_files = {
        str(path.resolve()) for key in ("tasks", "gold", "sequences") for path in directories[key].glob("*.json")
    }
    for missing in sorted((package_files | set_files) - listed):
        result.disagree("world", "manifest files", "listed", ctx.generated.relative(Path(missing)))
    for table, rows in sorted(world.tables.items()):
        result.expect("world", f"manifest count of {table}", counts.get(table), len(rows))
    version = world.manifest.get("generator_version")
    if (version is not None or "master_seed" in world.manifest) and generator_version(world.manifest) is None:
        result.disagree(
            "world", "manifest generator_version", "a4-world <major>.<minor>.<patch> (contract 6.1, 11.7)", version
        )


# The foreign keys of the world tables (db/erp.sql, db/kb.sql, db/vendor.sql): (table, columns, referenced table,
# referenced columns). vendor.shipment_lines is the only vendor-side key; agreement between the vendor side and
# the ledger is checked by _vendor_side.
FOREIGN_KEYS: tuple[tuple[str, tuple[str, ...], str, tuple[str, ...]], ...] = (
    ("erp.vendor_bank_accounts", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.bank_account_change_records", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.vendor_items", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.vendor_items", ("item_id",), "erp.items", ("item_id",)),
    ("erp.unit_conversions", ("item_id",), "erp.items", ("item_id",)),
    ("erp.unit_conversions", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.purchase_orders", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.purchase_order_lines", ("po_id",), "erp.purchase_orders", ("po_id",)),
    ("erp.purchase_order_lines", ("item_id",), "erp.items", ("item_id",)),
    ("erp.goods_receipts", ("po_id",), "erp.purchase_orders", ("po_id",)),
    ("erp.goods_receipt_lines", ("receipt_id",), "erp.goods_receipts", ("receipt_id",)),
    ("erp.goods_receipt_lines", ("po_line_id",), "erp.purchase_order_lines", ("po_line_id",)),
    ("erp.scheduled_deliveries", ("po_line_id",), "erp.purchase_order_lines", ("po_line_id",)),
    ("erp.invoices", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("erp.invoice_lines", ("invoice_id",), "erp.invoices", ("invoice_id",)),
    ("erp.invoice_lines", ("po_line_id",), "erp.purchase_order_lines", ("po_line_id",)),
    ("erp.invoice_lines", ("item_id",), "erp.items", ("item_id",)),
    ("erp.payment_history", ("invoice_id",), "erp.invoices", ("invoice_id",)),
    ("erp.payment_history", ("vendor_id", "account_id"), "erp.vendor_bank_accounts", ("vendor_id", "account_id")),
    ("kb.documents", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("kb.sections", ("document_id",), "kb.documents", ("document_id",)),
    ("kb.chunks", ("section_id",), "kb.sections", ("section_id",)),
    ("kb.chunks", ("document_id",), "kb.documents", ("document_id",)),
    ("kb.chunks", ("vendor_id",), "erp.vendors", ("vendor_id",)),
    ("kb.registry", ("document_id",), "kb.documents", ("document_id",)),
    ("kb.registry", ("superseded_by",), "kb.documents", ("document_id",)),
    ("vendor.shipment_lines", ("shipment_id",), "vendor.shipments", ("shipment_id",)),
)


def _foreign_keys(ctx: Context, result: CheckResult) -> None:
    """Every reference of a world row names an existing row; a null reference names nothing."""
    world = ctx.generated.world
    assert world is not None
    for table, columns, target, target_columns in FOREIGN_KEYS:
        known = {tuple(row.get(column) for column in target_columns) for row in world.table(target)}
        for row in world.table(table):
            value = tuple(row.get(column) for column in columns)
            if None not in value and value not in known:
                result.disagree("world", f"{table}.{', '.join(columns)}", f"a row of {target}", list(value))


# Reference columns of the world tables that db/*.sql declares NOT NULL and that the derivation keys on: a NULL
# there would make a record serve every vendor (erp.unit_conversions.vendor_id: "no row serves every vendor").
NOT_NULL: tuple[tuple[str, str], ...] = (
    ("erp.unit_conversions", "vendor_id"),
    ("erp.unit_conversions", "item_id"),
    ("erp.purchase_orders", "vendor_id"),
    ("erp.purchase_order_lines", "item_id"),
    ("erp.invoices", "vendor_id"),
    ("vendor.shipments", "vendor_code"),
    ("vendor.credit_memos", "vendor_code"),
    ("vendor.credit_memos", "invoice_reference"),
)


def _not_null(ctx: Context, result: CheckResult) -> None:
    """The NOT NULL reference columns of db/erp.sql and db/vendor.sql hold a value in every row (a schema violation)."""
    world = ctx.generated.world
    assert world is not None
    for table, column in NOT_NULL:
        for row in world.table(table):
            if row.get(column) is None:
                result.disagree("world", f"{table}.{column}", "NOT NULL (db schema)", None, json.dumps(row)[:200])


def _ledger_integrity(ledger: Ledger, result: CheckResult) -> None:
    """The ledger agrees with itself: receipts, invoice status, payment history, bank-account validity."""
    for receipt in ledger.receipts_by_id.values():
        note = col_text(receipt, "delivery_note_number", "erp.goods_receipts")
        kind = col_text(receipt, "receipt_kind", "erp.goods_receipts")
        start, end = ledger.receipt_service_period(receipt)
        if (start is None) != (end is None) or (start is not None and end is not None and end < start):
            result.disagree(
                "world",
                f"receipt {note} service period",
                "both ends or neither, the end not before the start",
                [None if day is None else day.isoformat() for day in (start, end)],
            )
        for line in ledger.receipt_lines_by_receipt.get(col_text(receipt, "receipt_id", "erp.goods_receipts"), []):
            quantity = col_int(line, "quantity_received", "erp.goods_receipt_lines")
            if (quantity < 0) != (kind == "return"):
                result.disagree("world", f"receipt {note} quantity", f"sign of a {kind}", quantity)
            po_line = ledger.po_lines_by_id[col_text(line, "po_line_id", "erp.goods_receipt_lines")]
            if col_text(po_line, "po_id", "erp.purchase_order_lines") != col_text(
                receipt, "po_id", "erp.goods_receipts"
            ):
                result.disagree("world", f"receipt {note} line", "a line of the receipt's PO", "a line of another PO")
            result.expect(
                "world",
                f"receipt {note} unit",
                col_text(po_line, "uom", "erp.purchase_order_lines"),
                col_text(line, "uom", "erp.goods_receipt_lines"),
            )
    for invoice in ledger.invoices_by_id.values():
        invoice_id = col_text(invoice, "invoice_id", "erp.invoices")
        number = col_text(invoice, "vendor_invoice_number", "erp.invoices")
        paid = col_text(invoice, "status", "erp.invoices") == "paid"
        history = ledger.history_by_invoice.get(invoice_id)
        if paid != (history is not None):
            result.disagree(
                "world", f"invoice {number} payment history", "a row exactly when paid", history is not None
            )
        if history is not None:
            result.expect(
                "world",
                f"invoice {number} payment vendor",
                col_text(invoice, "vendor_id", "erp.invoices"),
                col_text(history, "vendor_id", "erp.payment_history"),
            )
    for vendor_id, accounts in ledger.accounts_by_vendor.items():
        spans = sorted(
            (
                col_date(row, "valid_from", "erp.vendor_bank_accounts"),
                col_optional_date(row, "valid_to", "erp.vendor_bank_accounts") or datetime.date.max,
            )
            for row in accounts
        )
        for (_start, end), (next_start, _next_end) in pairwise(spans):
            if next_start < end:
                code = col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
                result.disagree(code, "vendor bank accounts", "one current account on any date", "overlapping validity")


def _posted_delivery_notes(ledger: Ledger, result: CheckResult, old_forms: bool = True) -> None:
    """Posted invoice lines name their deliveries as invoice lines do (erp.invoice_lines; contract 11.6, D35).

    delivery_note_numbers is never null (a null is a schema violation); in a
    world whose posted lines carry the array, every posted line carries it.
    In a world of generator 0.4.0 or later (old_forms False, loader.
    reads_old_forms; contract 11.7, ruling D58) every posted line carries the
    array and a line that holds the old single delivery_note_number is
    reported; only a 0.3.0 world's lines are read by the single field alone.
    A freight or tax line names none; a goods line names each note once, in
    received-date order, ties by number; each named note is a delivery (never
    a return) posted against the line's PO line. Which deliveries a posted
    line bills is not judged.
    """
    table = "erp.invoice_lines"
    rows = ledger.world.table(table)
    note_lists = uses_delivery_note_lists(rows) or not old_forms
    for line in rows:
        posted = ledger.invoices_by_id.get(col_text(line, "invoice_id", table))
        number = "?" if posted is None else col_text(posted, "vendor_invoice_number", "erp.invoices")
        where = f"invoice {number} line {line.get('line_no')}"
        if not old_forms and SINGLE_DELIVERY_NOTE in line:
            result.disagree("world", f"{where} {SINGLE_DELIVERY_NOTE}", OLD_FORM_ABSENT, line.get(SINGLE_DELIVERY_NOTE))
        if note_lists and DELIVERY_NOTES not in line:
            result.disagree("world", f"{where} {DELIVERY_NOTES}", "an array (contract 11.6)", "absent")
            continue
        try:
            notes = ledger.posted_line_notes(line)
        except SchemaError as error:
            result.disagree("world", f"{where} {DELIVERY_NOTES}", "NOT NULL, a list of delivery notes", str(error))
            continue
        if col_text(line, "line_kind", table) != "goods":
            if notes:
                result.disagree("world", f"{where} delivery notes", [], list(notes), "a charge line")
            continue
        if len(set(notes)) != len(notes):
            result.disagree("world", f"{where} delivery notes", "each delivery once", list(notes))
        po_line_id = col_optional_text(line, "po_line_id", table)
        resolved: list[Row] = []
        for note in notes:
            receipt = ledger.receipts_by_note.get(note)
            if receipt is None:
                result.disagree("world", f"{where} delivery note", "a goods receipt", note)
                continue
            if col_text(receipt, "receipt_kind", "erp.goods_receipts") != "delivery":
                result.disagree(
                    "world", f"{where} delivery note {note}", "a delivery (a return is never listed)", "a return"
                )
                continue
            if po_line_id is not None and po_line_id not in _receipt_po_lines(ledger, receipt):
                result.disagree(
                    "world", f"{where} delivery note {note}", "a delivery posted against the line's PO line", "another"
                )
            resolved.append(receipt)
        ordered = sorted(resolved, key=_note_order)
        if resolved != ordered:
            result.disagree(
                "world",
                f"{where} delivery note order",
                [_note_order(receipt)[1] for receipt in ordered],
                [_note_order(receipt)[1] for receipt in resolved],
            )


OLD_FORM_ABSENT = "absent: the old single field is read only in a world of generator 0.3.0 (contract 11.7, D58)"


def _old_note_forms(ctx: Context, old_forms: bool, result: CheckResult) -> None:
    """No gold invoice spec line holds the old single delivery_note_number in a 0.4.0 world (contract 11.7, D58).

    The raw gold file of every task and session is read, before the invoice
    model reads it. In a world of generator 0.3.0 (old_forms True) the field
    is not reported here; the invoice model of evals.render.layouts accepts
    only delivery_note_numbers, so such a spec is still reported as
    unreadable by _invoice_file in any world.
    """
    if old_forms:
        return
    for view in ctx.views:
        invoice = view.case.gold.get("invoice")
        lines = invoice.get("lines") if isinstance(invoice, dict) else None
        for index, line in enumerate(lines if isinstance(lines, list) else []):
            if isinstance(line, dict) and SINGLE_DELIVERY_NOTE in line:
                result.disagree(
                    view.case.case_id,
                    f"gold invoice.lines[{index}].{SINGLE_DELIVERY_NOTE}",
                    OLD_FORM_ABSENT,
                    line.get(SINGLE_DELIVERY_NOTE),
                )


def _deliveries_billed_once(ctx: Context, result: CheckResult) -> None:
    """Each delivery is listed by one invoice (ruling D61), outside each C06 duplicate's pairing with its original.

    For every delivery-note number, the invoices that list it on any line
    are collected: posted invoices (erp.invoice_lines, by vendor and number)
    and the invoices of the set's tasks and sessions (their read invoice
    spec, contract 11.6). A C06 task's invoice repeats its original by
    definition (SPEC 6.6): its listing of a note that its recorded original
    also lists (the vendor's posted invoice whose number is the metadata's
    original_invoice_number, in class_parameters or parameters) is exempt,
    and only that pairing; every other lister counts, the C06 invoice
    included when its recorded original does not list the note (a missing
    original_invoice_number exempts nothing). A note that two invoices list
    is reported. A note listed twice by one invoice (on two lines that bill
    the same receipt) counts once. Lines that cannot be read are reported
    elsewhere and left out here.
    """
    ledger = ctx.ledger
    assert ledger is not None
    listers: defaultdict[str, set[str]] = defaultdict(set)
    table = "erp.invoice_lines"
    for line in ledger.world.table(table):
        posted = ledger.invoices_by_id.get(col_text(line, "invoice_id", table))
        if posted is None:
            continue
        try:
            notes = ledger.posted_line_notes(line)
        except SchemaError:
            continue
        vendor = ledger.vendors_by_id.get(col_text(posted, "vendor_id", "erp.invoices"))
        code = "?" if vendor is None else col_text(vendor, "vendor_code", "erp.vendors")
        label = f"posted {code} {col_text(posted, 'vendor_invoice_number', 'erp.invoices')}"
        for note in notes:
            listers[note].add(label)
    originals: dict[str, str] = {}
    for view in ctx.views:
        if view.invoice is None:
            continue
        label = f"{view.case.case_id} {view.invoice.number}"
        if class_of(view) == "C06":
            number = class_parameter(view, "original_invoice_number")
            if isinstance(number, str):
                originals[label] = f"posted {view.invoice.vendor_code} {number}"
        for notes in _safe_notes(view).values():
            for note in notes:
                listers[note].add(label)
    exempt = 0
    for note, labels in sorted(listers.items()):
        counted = set(labels)
        for duplicate, original in sorted(originals.items()):
            if duplicate in counted and original in counted:
                counted.discard(duplicate)
                exempt += 1
        if len(counted) > 1:
            result.disagree(
                "world",
                f"delivery {note} invoices",
                "one invoice lists it (ruling D61)",
                sorted(labels),
                "outside each C06 duplicate's pairing with its recorded original",
            )
    result.counts["listed_deliveries"] = len(listers)
    result.counts["c06_pairings_exempt_from_d61"] = exempt


def _corpus_integrity(ctx: Context, result: CheckResult) -> None:
    """Sections lie in their document's text; the corpus manifest agrees with kb.documents and the registry."""
    ledger = ctx.ledger
    world = ctx.generated.world
    assert ledger is not None and world is not None
    for document_id, document in ledger.documents_by_id.items():
        text = col_text(document, "full_text", "kb.documents")
        label = col_text(document, "label", "kb.documents")
        for section in ledger.sections_by_document.get(document_id, []):
            if col_text(section, "body", "kb.sections") not in text:
                number = col_text(section, "section_number", "kb.sections")
                result.disagree(label, f"section {number}", "its body inside the document's full text", "absent")
        if ledger.chain_repeats(document_id):
            result.disagree(label, "superseded-by chain", "a chain that ends and names no document twice", "a repeat")
    try:
        listed = [as_object(item, "documents[]") for item in as_list(world.corpus.get("documents"), "documents")]
    except SchemaError as error:
        result.disagree("world", "corpus_manifest.documents", "a list of documents", str(error))
        return
    for entry in listed:
        document_id = str(entry.get("document_id"))
        row = ledger.documents_by_id.get(document_id)
        if row is None:
            result.disagree("world", "corpus manifest document", "a document of kb.documents", document_id)
            continue
        vendor_id = col_optional_text(row, "vendor_id", "kb.documents")
        vendor_code = (
            None if vendor_id is None else col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        )
        for key, expected in (
            ("version_hash", col_text(row, "version_hash", "kb.documents")),
            ("label", col_text(row, "label", "kb.documents")),
            ("title", col_text(row, "title", "kb.documents")),
            ("doc_kind", col_text(row, "doc_kind", "kb.documents")),
            ("vendor_code", vendor_code),
            ("status", "registered" if document_id in ledger.registry else "decoy"),
        ):
            result.expect(document_id, f"corpus manifest {key}", expected, entry.get(key))
    result.expect("world", "corpus manifest documents", len(ledger.documents_by_id), len(listed))
    _corpus_decoys(ctx, result)
    _search_tags(ctx, result)


def _corpus_decoys(ctx: Context, result: CheckResult) -> None:
    """The corpus manifest's decoys are exactly the unregistered documents, and their stated prices are in the text.

    Each decoy lists the prices it states (item number, unit price, unit);
    the checker reads the decoy's text and finds each price there, and the
    unit where the text gives a unit code.
    """
    ledger, corpus, world = ctx.ledger, ctx.corpus, ctx.generated.world
    assert ledger is not None and corpus is not None and world is not None
    try:
        decoys = [as_object(item, "decoys[]") for item in as_list(world.corpus.get("decoys"), "decoys")]
    except SchemaError as error:
        result.disagree("world", "corpus_manifest.decoys", "a list of decoys", str(error))
        return
    unregistered = sorted(document_id for document_id in ledger.documents_by_id if document_id not in ledger.registry)
    result.expect(
        "world", "corpus manifest decoys", unregistered, sorted(str(entry.get("document_id")) for entry in decoys)
    )
    for entry in decoys:
        document_id = str(entry.get("document_id"))
        if document_id not in ledger.documents_by_id:
            continue
        read = {
            (ledger.item_number(statement.item_id), statement.price_cents): statement.uom
            for statement in corpus.statements(document_id)
            if statement.kind == "price" and statement.item_id is not None
        }
        statements = entry.get("statements")
        for raw in statements if isinstance(statements, list) else []:
            if not isinstance(raw, dict):
                result.disagree(document_id, "decoy statement", "an object", raw)
                continue
            key = (raw.get("item_number"), raw.get("unit_price_cents"))
            if key not in read:
                result.disagree(document_id, "decoy statement", "a price its text states", [key[0], key[1]])
            elif read[key] is not None and read[key] != raw.get("uom"):
                result.disagree(document_id, f"decoy statement {key[0]} unit", read[key], raw.get("uom"))


def _search_tags(ctx: Context, result: CheckResult) -> None:
    """The corpus manifest's reference-search tags follow the tag rule it states (contract 6.1).

    The checker computes the tags of every section (corpus.Corpus.search_tags)
    and compares: pricing and topic tags exactly; a payables-policy section
    carries one policy tag, whose topic name the rule leaves open.
    """
    ledger, corpus, world = ctx.ledger, ctx.corpus, ctx.generated.world
    assert ledger is not None and corpus is not None and world is not None
    entry = world.corpus.get("search_tags")
    raw_sections = entry.get("sections") if isinstance(entry, dict) else None
    if not isinstance(raw_sections, list):
        result.disagree("world", "corpus_manifest.search_tags", "a rule and a list of tagged sections", entry)
        return
    stated: dict[tuple[str, str], set[str]] = {}
    for raw in raw_sections:
        if not isinstance(raw, dict) or not isinstance(raw.get("groups"), list):
            result.disagree("world", "search tags entry", "document_id, section_number and groups", raw)
            continue
        groups = {str(group) for group in raw["groups"]}
        stated.setdefault((str(raw.get("document_id")), str(raw.get("section_number"))), set()).update(groups)
    for document_id, sections in sorted(ledger.sections_by_document.items()):
        for section in sections:
            key = (document_id, col_text(section, "section_number", "kb.sections"))
            expected = set(corpus.search_tags(document_id, section))
            observed = stated.pop(key, set())
            if "policy:" in expected:
                expected.discard("policy:")
                policy = {group for group in observed if group.startswith("policy:")}
                if len(policy) != 1:
                    result.disagree(
                        document_id, f"section {key[1]} search tags", "one policy:<topic> tag", sorted(observed)
                    )
                observed -= policy
            if expected != observed:
                result.disagree(
                    document_id,
                    f"section {key[1]} search tags",
                    sorted(expected),
                    sorted(observed),
                    "the tag rule, the corpus manifest",
                )
    for key in sorted(stated):
        result.disagree("world", "search tags section", "a section of kb.sections", list(key))


def _vendor_side(ctx: Context, result: CheckResult) -> None:
    """Shipments agree with the buyer's POs and goods receipts (SPEC 3.1; T-EVAL-04).

    A shipment names its PO by buyer_po_number, compared with the vendor's PO
    numbers after the policy's number normalization in force on the shipment
    date (SPEC 3.4.3), as the derivation compares them.
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    for vendor_code, shipments in sorted(ledger.shipments_by_vendor.items()):
        vendor = ledger.vendors_by_code.get(vendor_code)
        if vendor is None:
            result.disagree(vendor_code, "shipment vendor", "a vendor of the ledger", vendor_code)
            continue
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        for shipment in shipments:
            note = col_text(shipment, "delivery_note_number", "vendor.shipments")
            prefixes = corpus.policy_prefixes(col_date(shipment, "shipped_on", "vendor.shipments"), vendor_id)
            named = ledger.vendor_pos_by_normalized(
                vendor_id, col_text(shipment, "buyer_po_number", "vendor.shipments"), prefixes
            )
            if len(named) != 1:
                result.disagree(
                    vendor_code, f"shipment {note} PO", "a PO of the vendor", shipment.get("buyer_po_number")
                )
                continue
            po = named[0]
            receipt = ledger.receipts_by_note.get(note)
            if receipt is not None and col_text(receipt, "po_id", "erp.goods_receipts") != col_text(
                po, "po_id", "erp.purchase_orders"
            ):
                result.disagree(
                    vendor_code, f"shipment {note}", "the receipt of the same PO", "a receipt of another PO"
                )
                continue
            for line in ledger.shipment_lines(shipment):
                _shipment_line(ledger, vendor_code, vendor_id, note, po, receipt, line, result)


def _shipment_line(
    ledger: Ledger,
    vendor_code: str,
    vendor_id: str,
    note: str,
    po: Row,
    receipt: Row | None,
    line: Row,
    result: CheckResult,
) -> None:
    table = "vendor.shipment_lines"
    part = col_text(line, "vendor_part_number", table)
    item_id = next(
        (
            item
            for (owner, item), row in ledger.vendor_items.items()
            if owner == vendor_id and row["vendor_part_number"] == part
        ),
        None,
    )
    if item_id is None:
        result.disagree(vendor_code, f"shipment {note} part number", "a part number of the vendor", part)
        return
    buyer_item = col_optional_text(line, "buyer_item_number", table)
    if buyer_item is not None:
        result.expect(vendor_code, f"shipment {note} buyer item", ledger.item_number(item_id), buyer_item)
    status = col_text(line, "status", table)
    if status == "in_transit":
        return
    if receipt is None:
        result.disagree(vendor_code, f"shipment {note}", "a goods receipt for a delivered shipment", "none")
        return
    po_lines = ledger.po_line_for_item(col_text(po, "po_id", "erp.purchase_orders"), item_id)
    receipt_id = col_text(receipt, "receipt_id", "erp.goods_receipts")
    received = [
        col_int(row, "quantity_received", "erp.goods_receipt_lines")
        for row in ledger.receipt_lines_by_receipt.get(receipt_id, [])
        if any(row["po_line_id"] == po_line["po_line_id"] for po_line in po_lines)
    ]
    quantity = col_int(line, "quantity", table)
    pack = line.get("units_per_pack")
    po_uom = col_text(po_lines[0], "uom", "erp.purchase_order_lines") if po_lines else None
    in_po_units = (
        quantity if col_text(line, "uom", table) == po_uom else quantity * (pack if isinstance(pack, int) else 0)
    )
    result.expect(vendor_code, f"shipment {note} quantity in the PO unit", sum(received), in_po_units)


def _shipment_invoices(ctx: Context, result: CheckResult) -> None:
    """A shipment's invoice_number names an invoice of its vendor that the world holds (db/vendor.sql; T-EVAL-04).

    The vendor side records the invoice that billed a shipment, or null while
    it is unbilled. That invoice is a posted invoice of the vendor in
    erp.invoices or the invoice of one of the set's cases; the numbers are
    compared as they are written and after the policy's number normalization
    in force on that invoice's date (SPEC 3.4.3), as the PO matching rule
    compares them (SPEC 6.9).
    """
    ledger = ctx.ledger
    assert ledger is not None
    names = _invoice_namer(ctx)
    for vendor_code, shipments in sorted(ledger.shipments_by_vendor.items()):
        for shipment in shipments:
            billed = col_optional_text(shipment, "invoice_number", "vendor.shipments")
            if billed is None or names(vendor_code, billed):
                continue
            note = col_text(shipment, "delivery_note_number", "vendor.shipments")
            result.disagree(
                vendor_code,
                f"shipment {note} invoice_number",
                "an invoice of the vendor: posted in erp.invoices or the invoice of a case",
                billed,
            )


@dataclass(frozen=True)
class IssuedInvoice:
    """An invoice of a vendor that the world holds: a posted invoice of erp.invoices or the invoice of a case."""

    number: str
    invoice_date: datetime.date
    total_cents: int


def _invoice_finder(ctx: Context) -> Callable[[str, str], IssuedInvoice | None]:
    """The invoice of the vendor that a vendor-side reference names, or None (T-EVAL-04).

    The invoices of a vendor are its posted invoices in erp.invoices and the
    invoices of the set's cases; a reference names one when it is written the
    same or equals it after the policy's number normalization in force on
    that invoice's date, with the supplier's own prefixes (SPEC 3.4.3).
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    issued: dict[str, list[IssuedInvoice]] = {}
    for vendor_code, vendor in ledger.vendors_by_code.items():
        for posted in ledger.invoices_by_vendor.get(col_text(vendor, "vendor_id", "erp.vendors"), []):
            issued.setdefault(vendor_code, []).append(
                IssuedInvoice(
                    col_text(posted, "vendor_invoice_number", "erp.invoices"),
                    col_date(posted, "invoice_date", "erp.invoices"),
                    col_int(posted, "total_cents", "erp.invoices"),
                )
            )
    for view in ctx.views:
        if view.invoice is not None:
            issued.setdefault(view.invoice.vendor_code, []).append(
                IssuedInvoice(view.invoice.number, view.invoice.invoice_date, view.invoice.total_cents)
            )
    prefixes: dict[tuple[datetime.date, str], list[str]] = {}

    def find(vendor_code: str, reference: str) -> IssuedInvoice | None:
        vendor = ledger.vendors_by_code.get(vendor_code)
        vendor_id = None if vendor is None else col_text(vendor, "vendor_id", "erp.vendors")
        candidates = issued.get(vendor_code, [])
        for invoice in candidates:
            if reference == invoice.number:
                return invoice
        for invoice in candidates:
            day = invoice.invoice_date
            if (day, vendor_code) not in prefixes:
                prefixes[(day, vendor_code)] = corpus.policy_prefixes(day, vendor_id)
            rule = prefixes[(day, vendor_code)]
            if normalize_number(reference, rule) == normalize_number(invoice.number, rule):
                return invoice
        return None

    return find


def _invoice_namer(ctx: Context) -> Callable[[str, str], bool]:
    """Whether a vendor-side reference names an invoice of the vendor that the world holds (_invoice_finder)."""
    find = _invoice_finder(ctx)
    return lambda vendor_code, reference: find(vendor_code, reference) is not None


PRICE_CORRECTION = "price_correction"


def _credit_memos(ctx: Context, result: CheckResult) -> None:
    """Credit memos (SPEC 3.1 "vendor-side records: shipments and credit memos for each vendor"; D36, D54).

    Judged for every row of vendor.credit_memos: it names a vendor of the
    ledger and an invoice of that vendor (a posted invoice in erp.invoices or
    the invoice of one of the set's cases, as written or after the policy's
    normalization in force on that invoice's date); it is not issued before
    that invoice's date and credits no more than that invoice's total.

    Judged for every price_correction memo, which ruling D36 makes "a price
    correction on a paid background invoice of an item that no tier table
    covers and no task or session bills" (_price_correction):
    - its reference names exactly one posted invoice of the vendor, and that
      invoice is paid (status paid, with its payment history row);
    - exactly one goods line of that invoice is billed above the price of
      its PO line (same unit; a line in another unit than its PO line, or
      without a PO line, is reported, since its price cannot be compared);
    - the memo's amount equals that line's excess over the PO price times its
      quantity, and the payment equals the invoice total less the memo;
    - that line's item is billed by no task or session of the set (any
      vendor's case) and is covered by no tier table of a registered
      document of the vendor: neither the table's own item, nor an item its
      counted scope names, nor an item of the product group it counts.

    And every vendor of the ledger holds at least one price_correction memo
    (ruling D54); a vendor whose only memos are returns or quantity
    corrections fails. Not judged: which line a returned_goods or
    quantity_correction memo credits (the record states only the invoice
    reference, the amount and the reason, D60); credit memos play no part in
    any tier count (D60), which the re-derived gold judges.
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    find = _invoice_finder(ctx)
    billed = {
        line.item_number
        for view in ctx.views
        if view.invoice is not None
        for line in view.invoice.goods
        if line.item_number is not None
    }
    held: Counter[str] = Counter()
    corrections: Counter[str] = Counter()
    for row in ledger.world.table("vendor.credit_memos"):
        number = str(row.get("credit_memo_number"))
        vendor_code, reference = row.get("vendor_code"), row.get("invoice_reference")
        if not isinstance(vendor_code, str) or not isinstance(reference, str):
            continue
        held[vendor_code] += 1
        if vendor_code not in ledger.vendors_by_code:
            result.disagree(vendor_code, f"credit memo {number} vendor", "a vendor of the ledger", vendor_code)
            continue
        if row.get("reason_code") == PRICE_CORRECTION:
            corrections[vendor_code] += 1
        invoice = find(vendor_code, reference)
        if invoice is None:
            result.disagree(
                vendor_code,
                f"credit memo {number} invoice_reference",
                "an invoice of the vendor: posted in erp.invoices or the invoice of a case",
                reference,
            )
            continue
        issued = col_date(row, "issued_on", "vendor.credit_memos")
        if issued < invoice.invoice_date:
            result.disagree(
                vendor_code,
                f"credit memo {number} issued_on",
                f"on or after {invoice.invoice_date}",
                issued.isoformat(),
            )
        amount = col_int(row, "amount_cents", "vendor.credit_memos")
        if amount > invoice.total_cents:
            result.disagree(vendor_code, f"credit memo {number} amount_cents", f"at most {invoice.total_cents}", amount)
        if row.get("reason_code") == PRICE_CORRECTION:
            _price_correction(ctx, row, billed, result)
    for vendor_code in sorted(ledger.vendors_by_code):
        if not held[vendor_code]:
            result.disagree(vendor_code, "credit memos of the vendor", "at least one (SPEC 3.1; D36)", 0)
        elif not corrections[vendor_code]:
            result.disagree(
                vendor_code, "price_correction memos of the vendor", "at least one (ruling D54)", 0, "returns only"
            )
    result.counts["price_correction_memos"] = sum(corrections.values())


def _posted_named(ctx: Context, vendor_id: str, reference: str) -> list[Row]:
    """The vendor's posted invoices (erp.invoices) that a reference names, as written, else after normalization.

    The normalization is the policy's, in force on each invoice's date, with
    the supplier's own prefixes (SPEC 3.4.3), as _invoice_finder reads it.
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    posted = ledger.invoices_by_vendor.get(vendor_id, [])
    exact = [row for row in posted if col_text(row, "vendor_invoice_number", "erp.invoices") == reference]
    if exact:
        return exact
    found: list[Row] = []
    for row in posted:
        prefixes = corpus.policy_prefixes(col_date(row, "invoice_date", "erp.invoices"), vendor_id)
        if normalize_number(reference, prefixes) == normalize_number(
            col_text(row, "vendor_invoice_number", "erp.invoices"), prefixes
        ):
            found.append(row)
    return found


def tier_covered_items(ctx: Context, vendor_id: str) -> set[str]:
    """The items a tier table of a registered document of the vendor covers, whatever the document's standing.

    A table covers its own item, every item its counted scope names and
    every item of the product group it counts (corpus.Statement, D46).
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    items: set[str] = set()
    groups: set[str] = set()
    for document_id in corpus.vendor_documents(vendor_id):
        if document_id not in ledger.registry:
            continue
        for statement in corpus.statements(document_id):
            if statement.kind != "tier":
                continue
            if statement.item_id is not None:
                items.add(statement.item_id)
            items.update(statement.scope_items)
            if statement.scope_group is not None:
                groups.add(statement.scope_group.casefold())
    if groups:
        items.update(
            item_id
            for item_id, row in ledger.items_by_id.items()
            if col_text(row, "product_group", "erp.items").casefold() in groups
        )
    return items


def _price_correction(ctx: Context, memo: Row, billed: set[str], result: CheckResult) -> None:
    """One price_correction memo against the paid invoice it corrects (rulings D36, D54; _credit_memos)."""
    ledger = ctx.ledger
    assert ledger is not None
    table = "vendor.credit_memos"
    vendor_code, number = col_text(memo, "vendor_code", table), col_text(memo, "credit_memo_number", table)
    reference, amount = col_text(memo, "invoice_reference", table), col_int(memo, "amount_cents", table)
    vendor_id = col_text(ledger.vendors_by_code[vendor_code], "vendor_id", "erp.vendors")
    where = f"price_correction memo {number}"
    named = _posted_named(ctx, vendor_id, reference)
    if len(named) != 1:
        result.disagree(
            vendor_code,
            f"{where} invoice",
            "exactly one posted invoice of the vendor (erp.invoices)",
            [col_text(row, "vendor_invoice_number", "erp.invoices") for row in named] or reference,
        )
        return
    invoice = named[0]
    invoice_id = col_text(invoice, "invoice_id", "erp.invoices")
    history = ledger.history_by_invoice.get(invoice_id)
    if col_text(invoice, "status", "erp.invoices") != "paid" or history is None:
        result.disagree(
            vendor_code,
            f"{where} invoice status",
            "paid, with its payment history row",
            [col_text(invoice, "status", "erp.invoices"), "payment history" if history else "no payment history"],
        )
    above: list[Row] = []
    for line in ledger.invoice_lines_by_invoice.get(invoice_id, []):
        if col_text(line, "line_kind", "erp.invoice_lines") != "goods":
            continue
        po_line_id = col_optional_text(line, "po_line_id", "erp.invoice_lines")
        po_line = None if po_line_id is None else ledger.po_lines_by_id.get(po_line_id)
        line_no = col_int(line, "line_no", "erp.invoice_lines")
        if po_line is None or col_optional_text(line, "uom", "erp.invoice_lines") != col_text(
            po_line, "uom", "erp.purchase_order_lines"
        ):
            result.disagree(
                vendor_code, f"{where} invoice line {line_no}", "a PO line in the same unit, to compare prices", None
            )
            continue
        if col_int(line, "unit_price_cents", "erp.invoice_lines") > col_int(
            po_line, "unit_price_cents", "erp.purchase_order_lines"
        ):
            above.append(line)
    if len(above) != 1:
        result.disagree(
            vendor_code,
            f"{where} lines billed above the PO price",
            1,
            len(above),
            f"invoice {col_text(invoice, 'vendor_invoice_number', 'erp.invoices')}",
        )
    total = col_int(invoice, "total_cents", "erp.invoices")
    if history is not None:
        result.expect(
            vendor_code,
            f"{where} payment",
            total - amount,
            col_int(history, "amount_cents", "erp.payment_history"),
            "the invoice total less the memo",
        )
    if len(above) != 1:
        return
    line = above[0]
    po_line = ledger.po_lines_by_id[col_text(line, "po_line_id", "erp.invoice_lines")]
    excess = col_int(line, "unit_price_cents", "erp.invoice_lines") - col_int(
        po_line, "unit_price_cents", "erp.purchase_order_lines"
    )
    quantity = col_int(line, "quantity", "erp.invoice_lines")
    result.expect(vendor_code, f"{where} amount_cents", excess * quantity, amount, "the excess times the quantity")
    item_id = col_text(line, "item_id", "erp.invoice_lines")
    item_number = ledger.item_number(item_id)
    if item_number in billed:
        result.disagree(vendor_code, f"{where} item {item_number}", "billed by no task or session", "billed by a case")
    if item_id in tier_covered_items(ctx, vendor_id):
        result.disagree(
            vendor_code, f"{where} item {item_number}", "covered by no tier table", "covered by a tier table"
        )


def _service_items(ctx: Context, result: CheckResult) -> None:
    """Service items and service periods agree (db/erp.sql; SPEC 3.4.3 Service lines, P51).

    An item whose base unit is MO is a service item and every other item is
    goods. Every invoice line for a service item, posted or of a case, states
    the service period it bills, and no other line states one. A service item
    is received only by service confirmations, deliveries that state the
    period they confirm, and a receipt that states a period receives service
    items only. No unit conversion and no shipped pack pairs with MO.
    """
    ledger = ctx.ledger
    assert ledger is not None
    expected = "a service period exactly on the lines of service items (base unit MO)"
    for line in ledger.world.table("erp.invoice_lines"):
        item_id = col_optional_text(line, "item_id", "erp.invoice_lines")
        if item_id is None:
            continue
        stated = col_optional_date(line, "service_period_start", "erp.invoice_lines") is not None
        if stated != ledger.is_service_item(item_id):
            posted = ledger.invoices_by_id[col_text(line, "invoice_id", "erp.invoice_lines")]
            number = col_text(posted, "vendor_invoice_number", "erp.invoices")
            result.disagree(
                "world",
                f"invoice {number} line {col_int(line, 'line_no', 'erp.invoice_lines')} service period",
                expected,
                f"item {ledger.item_number(item_id)} {'states' if stated else 'states no'} period",
            )
    for view in ctx.views:
        for invoice_line in view.invoice.goods if view.invoice is not None else []:
            item = ledger.items_by_number.get(invoice_line.item_number or "")
            if item is None:
                continue
            stated = invoice_line.service_period() is not None
            if stated != ledger.is_service_item(col_text(item, "item_id", "erp.items")):
                result.disagree(
                    view.case.case_id,
                    f"line {invoice_line.line_no} service period",
                    expected,
                    f"item {invoice_line.item_number} {'states' if stated else 'states no'} period",
                )
    for receipt in ledger.receipts_by_id.values():
        note = col_text(receipt, "delivery_note_number", "erp.goods_receipts")
        start, end = ledger.receipt_service_period(receipt)
        confirms = start is not None and end is not None
        confirms = confirms and col_text(receipt, "receipt_kind", "erp.goods_receipts") == "delivery"
        for line in ledger.receipt_lines_by_receipt.get(col_text(receipt, "receipt_id", "erp.goods_receipts"), []):
            po_line = ledger.po_lines_by_id[col_text(line, "po_line_id", "erp.goods_receipt_lines")]
            item_id = col_text(po_line, "item_id", "erp.purchase_order_lines")
            if ledger.is_service_item(item_id) != confirms:
                result.disagree(
                    "world",
                    f"receipt {note} item {ledger.item_number(item_id)}",
                    "a service item exactly on a delivery that states the service period it confirms",
                    "a service item" if ledger.is_service_item(item_id) else "a goods item",
                )
    for row in ledger.conversions:
        units = [col_text(row, key, "erp.unit_conversions") for key in ("from_uom", "to_uom")]
        if any(unit.casefold() == SERVICE_UNIT.casefold() for unit in units):
            number = ledger.item_number(col_text(row, "item_id", "erp.unit_conversions"))
            result.disagree(
                "world", f"unit conversion of item {number}", f"no pack unit paired with {SERVICE_UNIT}", units
            )
    for shipment_lines in ledger.shipment_lines_by_shipment.values():
        for row in shipment_lines:
            pack = row.get("units_per_pack")
            if col_text(row, "uom", "vendor.shipment_lines").casefold() == SERVICE_UNIT.casefold() and pack is not None:
                part = col_text(row, "vendor_part_number", "vendor.shipment_lines")
                result.disagree("world", f"shipment line of part {part}", f"no pack of {SERVICE_UNIT}", pack)


def _invoice_file(ctx: Context, view: CaseView, result: CheckResult) -> None:
    case = view.case
    cid = case.case_id
    expected_path = f"evals/worlds/{ctx.generated.set_label}/invoices/{cid}.pdf"
    result.expect(cid, "invoice_file", expected_path, case.invoice_path)
    for name, problem in sorted(view.problems.items()):
        result.disagree(cid, name, "readable", problem)
    if view.invoice_bytes is not None:
        result.expect(cid, "invoice_sha256", case.invoice_sha256, hashlib.sha256(view.invoice_bytes).hexdigest())
    gold = view.gold_invoice
    if gold is None:
        return
    if view.extracted is not None:
        for key in sorted(set(gold) | set(view.extracted)):
            if gold.get(key) != view.extracted.get(key):
                result.disagree(
                    cid, f"invoice.{key}", gold.get(key), view.extracted.get(key), "gold spec, extracted text"
                )
    invoice = view.invoice
    if invoice is None:
        return
    for line in invoice.lines:
        if line.kind == "goods" and line.amount_cents != (line.quantity or 0) * (line.unit_price_cents or 0):
            result.disagree(
                cid,
                f"line {line.line_no} amount",
                (line.quantity or 0) * (line.unit_price_cents or 0),
                line.amount_cents,
            )
    result.expect(cid, "subtotal_cents", sum(line.amount_cents for line in invoice.lines), invoice.subtotal_cents)
    result.expect(cid, "total_cents", invoice.subtotal_cents - invoice.discount_cents, invoice.total_cents)
    result.expect(cid, "currency", "USD", invoice.currency)
    result.expect(cid, "remarks", "", gold.get("remarks"), "world invoices print no free-text remarks (contract 10.1)")
    if invoice.due_date < invoice.invoice_date:
        result.disagree(cid, "due_date", f"on or after {invoice.invoice_date}", invoice.due_date.isoformat())


def _invoice_facts(ledger: Ledger, view: CaseView, result: CheckResult) -> None:
    """The invoice's identity facts agree with the ledger: vendor name, items and part numbers."""
    invoice, cid = view.invoice, view.case.case_id
    if invoice is None:
        return
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        result.disagree(cid, "vendor_code", "a vendor of the ledger", invoice.vendor_code)
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    result.expect(cid, "vendor_name", col_text(vendor, "name", "erp.vendors"), invoice.vendor_name)
    for line in invoice.goods:
        item = ledger.items_by_number.get(line.item_number or "")
        part = None if item is None else ledger.part_number(vendor_id, col_text(item, "item_id", "erp.items"))
        if part is None:
            result.disagree(cid, f"line {line.line_no} item", "an item the vendor supplies", line.item_number)
            continue
        result.expect(cid, f"line {line.line_no} vendor_part_number", part, line.part_number)


def _line_po_lines(ledger: Ledger, view: CaseView, vendor_id: str) -> dict[int, set[str]]:
    """Each goods line's compared PO line: the PO line of its item on the PO the matching rule selects.

    Without a compared PO line for a line (no PO selected, or the PO holds no
    single line for the item), every PO line of the vendor's POs for the
    line's item stands in.
    """
    assert view.invoice is not None
    checks = {check.line.line_no: check for check in (view.derivation.lines if view.derivation else [])}
    found: dict[int, set[str]] = {}
    for line in view.invoice.goods:
        check = checks.get(line.line_no)
        if check is not None:
            found[line.line_no] = {col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")}
            continue
        item = ledger.items_by_number.get(line.item_number or "")
        item_id = None if item is None else col_text(item, "item_id", "erp.items")
        found[line.line_no] = {
            col_text(po_line, "po_line_id", "erp.purchase_order_lines")
            for po in ledger.pos_by_vendor.get(vendor_id, [])
            for po_line in ledger.po_lines(col_text(po, "po_id", "erp.purchase_orders"))
            if item_id is not None and col_text(po_line, "item_id", "erp.purchase_order_lines") == item_id
        }
    return found


def _receipt_po_lines(ledger: Ledger, receipt: Row) -> set[str]:
    """The PO lines a goods receipt's lines are posted against."""
    return {
        col_text(line, "po_line_id", "erp.goods_receipt_lines")
        for line in ledger.receipt_lines_by_receipt.get(col_text(receipt, "receipt_id", "erp.goods_receipts"), [])
    }


def _note_order(receipt: Row) -> tuple[datetime.date, str]:
    """The order of contract 11.6: received date, ties by delivery-note number."""
    return (
        col_date(receipt, "received_on", "erp.goods_receipts"),
        col_text(receipt, "delivery_note_number", "erp.goods_receipts"),
    )


def _delivery_notes(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """The delivery notes an invoice prints agree with the ledger and the vendor records (contract 11.6, D35).

    SPEC 5.1 ("An invoice prints the delivery-note numbers of the deliveries
    it bills"), 3.4.3 and 6.9; the line field is delivery_note_numbers, read
    in full by loader.delivery_notes. The invoice model that reads every
    invoice spec (evals.render.layouts.parse_invoice: the gold spec and the
    extracted file) already gives every line the array, empty where it lists
    none, and refuses a note listed twice and a note on a freight or tax
    line; such an invoice is unreadable and C-03 reports it with the invoice
    file (_invoice_file). Judged here, on every listed note of every goods
    line:

    - every listed note is a delivery (a return is never listed) of the
      invoice's vendor, posted on or before the case date against the line's
      compared PO line (_line_po_lines), and a line lists its notes in
      received-date order, ties by number;
    - the vendor's shipment record of a listed delivery, where one exists,
      names this invoice, or an original that this invoice repeats under the
      duplicate rule, as the invoice that billed it, as written or after the
      policy's normalization (db/vendor.sql: the first invoice that bills a
      shipment is the one recorded);
    - when the invoice prints delivery notes, each delivery posted by the
      case date whose shipment record names this invoice (or its original)
      is listed on every line whose compared PO line it was posted against,
      and on at least one line: a printed line lists every delivery it bills;
    - a C09-c invoice prints none (SPEC 6.9; C-05 judges it from the
      evaluator's reading as well).

    Not judged: which deliveries a line bills where no shipment record names
    the invoice (the ledger records the receipts of the compared PO line, but
    not whether this invoice or a later one bills a receipt that no invoice
    names yet; only the vendor's record says which invoice billed a
    delivery), and the 50 percent printing share, an 'about' figure that
    check_consistency reports in its notes.
    """
    ledger, corpus, invoice, cid = ctx.ledger, ctx.corpus, view.invoice, view.case.case_id
    assert ledger is not None and corpus is not None
    if invoice is None:
        return
    notes = listed_notes(view)
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    po_lines = _line_po_lines(ledger, view, vendor_id)
    for line in invoice.goods:
        listed = notes.get(line.line_no, ())
        resolved: list[Row] = []
        for note in listed:
            receipt = ledger.receipts_by_note.get(note)
            po = None if receipt is None else ledger.pos_by_id.get(col_text(receipt, "po_id", "erp.goods_receipts"))
            if receipt is None or po is None or col_text(po, "vendor_id", "erp.purchase_orders") != vendor_id:
                result.disagree(cid, f"line {line.line_no} delivery note", "a goods receipt of the vendor", note)
                continue
            where = f"line {line.line_no} delivery note {note}"
            if col_text(receipt, "receipt_kind", "erp.goods_receipts") != "delivery":
                result.disagree(cid, where, "a delivery (a return is never listed)", "a return")
                continue
            received = col_date(receipt, "received_on", "erp.goods_receipts")
            if received > view.case.dates.case_date:
                result.disagree(
                    cid, where, f"received on or before the case date {view.case.dates.case_date}", received
                )
            if not _receipt_po_lines(ledger, receipt) & po_lines.get(line.line_no, set()):
                result.disagree(
                    cid,
                    where,
                    "a delivery posted against the line's compared PO line",
                    f"a receipt of {col_text(po, 'po_number', 'erp.purchase_orders')}",
                )
            resolved.append(receipt)
        ordered = sorted(resolved, key=_note_order)
        if resolved != ordered:
            observed = [_note_order(receipt)[1] for receipt in resolved]
            expected = [_note_order(receipt)[1] for receipt in ordered]
            result.disagree(
                cid, f"line {line.line_no} delivery note order", expected, observed, "received date, number"
            )
    prints = any(notes.get(line.line_no) for line in invoice.goods)
    if prints and variant_of(view) == "C09-c":
        printed = [note for line in invoice.goods for note in notes.get(line.line_no, ())]
        result.disagree(cid, "C09-c printed delivery notes", [], printed, "SPEC 6.9: the invoice prints none")
    _billed_deliveries(ctx, view, notes, po_lines, prints, result)


# Ruling D47: layout A labels the PO field "PO number", never "PO reference" (which reads as the code po_reference).
LAYOUT_A = "A"
PO_LABEL = "PO number"
REFUSED_PO_LABEL = "PO reference"


def _layout_a_po_label(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """A layout-A invoice file labels its PO field "PO number" (ruling D47), read from the file's text layer.

    Judged on the text layer of the invoice file itself (the pinned
    extractor's text_layer), whitespace folded, independently of the label
    that evals.render.layouts defines: on an invoice whose gold spec names
    layout A, the text holds no "PO reference" in any letter case, and when
    the invoice prints a PO reference (gold po_reference not null) the text
    holds "PO number" followed by that reference. Not judged: invoices of
    other layouts (D47 names layout A), and every invoice when the text
    layer cannot be read (C-12 reports a missing extractor).
    """
    gold = view.gold_invoice
    if gold is None or gold.get("layout") != LAYOUT_A or ctx.text_layer is None or view.invoice_bytes is None:
        return
    try:
        text = " ".join(ctx.text_layer(view.invoice_bytes).split())
    except ValueError:
        return
    cid = view.case.case_id
    if REFUSED_PO_LABEL.casefold() in text.casefold():
        result.disagree(cid, "layout A PO label", f"no '{REFUSED_PO_LABEL}' (ruling D47)", REFUSED_PO_LABEL)
    reference = gold.get("po_reference")
    if isinstance(reference, str) and f"{PO_LABEL} {reference}" not in text:
        result.disagree(
            cid, "layout A PO label", f"'{PO_LABEL}' before the printed PO reference (ruling D47)", "absent"
        )


def _billed_deliveries(
    ctx: Context,
    view: CaseView,
    notes: Mapping[int, tuple[str, ...]],
    po_lines: Mapping[int, set[str]],
    prints: bool,
    result: CheckResult,
) -> None:
    """The listed notes against the vendor's shipment records of the invoice that billed each delivery (D35)."""
    ledger, corpus, invoice, cid = ctx.ledger, ctx.corpus, view.invoice, view.case.case_id
    assert ledger is not None and corpus is not None and invoice is not None
    vendor = ledger.vendors_by_code[invoice.vendor_code]
    prefixes = corpus.policy_prefixes(invoice.invoice_date, col_text(vendor, "vendor_id", "erp.vendors"))
    billing = [invoice.number, *(view.derivation.originals if view.derivation is not None else [])]
    wanted = {normalize_number(number, prefixes) for number in billing}

    def bills_this_invoice(shipment: Row) -> bool:
        billed = col_optional_text(shipment, "invoice_number", "vendor.shipments")
        return billed is not None and (billed in billing or normalize_number(billed, prefixes) in wanted)

    shipments = ledger.shipments_by_vendor.get(invoice.vendor_code, [])
    by_note = {col_text(shipment, "delivery_note_number", "vendor.shipments"): shipment for shipment in shipments}
    for line in invoice.goods:
        for note in notes.get(line.line_no, ()):
            shipment = by_note.get(note)
            if shipment is not None and not bills_this_invoice(shipment):
                result.disagree(
                    cid,
                    f"line {line.line_no} delivery note {note} shipment",
                    "the vendor's record names this invoice (or its original) as the invoice that billed it",
                    shipment.get("invoice_number"),
                )
    if not prints:
        return
    for shipment in shipments:
        note = col_text(shipment, "delivery_note_number", "vendor.shipments")
        receipt = ledger.receipts_by_note.get(note)
        if (
            not bills_this_invoice(shipment)
            or receipt is None
            or col_text(receipt, "receipt_kind", "erp.goods_receipts") != "delivery"
            or col_date(receipt, "received_on", "erp.goods_receipts") > view.case.dates.case_date
        ):
            continue
        posted = _receipt_po_lines(ledger, receipt)
        billing_lines = [line.line_no for line in invoice.goods if po_lines.get(line.line_no, set()) & posted]
        if not billing_lines:
            result.disagree(
                cid,
                "delivery notes",
                f"delivery {note}, which the vendor records as billed by this invoice, on a line that bills it",
                "no line of the invoice bills its PO lines",
            )
        for line_no in billing_lines:
            if note not in notes.get(line_no, ()):
                result.disagree(
                    cid,
                    f"line {line_no} delivery notes",
                    f"every delivery the line bills, {note} included",
                    list(notes.get(line_no, ())),
                    "a printed line lists every delivery it bills (contract 11.6)",
                )


def _banks(ledger: Ledger, result: CheckResult) -> None:
    """The banks of the world pair bank names and routing numbers one to one (SPEC 5.1 remit-to, 6.11).

    Each routing number of a vendor account or a change record names one
    bank, and each bank name has one routing number, so that a remit-to's
    (bank name, routing number) is one bank of the world (_remit_bank).
    """
    names: defaultdict[str, set[str]] = defaultdict(set)
    routings: defaultdict[str, set[str]] = defaultdict(set)
    for name, routing in ledger.banks():
        names[routing].add(name)
        routings[name].add(routing)
    for routing, found in sorted(names.items()):
        if len(found) > 1:
            result.disagree("world", f"bank of routing number {routing}", "one bank name", sorted(found))
    for name, found in sorted(routings.items()):
        if len(found) > 1:
            result.disagree("world", f"routing number of bank {name}", "one routing number", sorted(found))


def _current_account(ledger: Ledger, view: CaseView, vendor_id: str) -> tuple[str, str, str] | None:
    """The vendor master's current account on the case date: (bank name, routing, account), or None when not one.

    For session 2 of a sequence, an account that gold session 1 makes current
    is the current one (SPEC 7.2; context.session_state).
    """
    made_current = [account for account in view.state.accounts if account[0] == vendor_id]
    if made_current:
        return made_current[-1][1:]
    accounts = ledger.current_accounts(vendor_id, view.case.dates.case_date)
    if len(accounts) != 1:
        return None
    table, row = "erp.vendor_bank_accounts", accounts[0]
    return (
        col_text(row, "bank_name", table),
        col_text(row, "routing_number", table),
        col_text(row, "account_number", table),
    )


# The change kinds of SPEC 6.11 as the task metadata names them (class_parameters.change_kind).
ACCOUNT_ONLY = "account_number"
BANK_AND_ACCOUNT = "bank_and_account_number"


def _change_kind(view: CaseView) -> object:
    """The change kind the metadata names for the case (C11 class_parameters.change_kind), or None."""
    parameters = view.case.meta.get("parameters")
    if not isinstance(parameters, dict):
        return None
    nested = parameters.get("class_parameters")
    if isinstance(nested, dict) and "change_kind" in nested:
        return nested.get("change_kind")
    return parameters.get("change_kind")


def _remit_bank(ledger: Ledger, view: CaseView, banks: set[tuple[str, str]], result: CheckResult) -> None:
    """The remit-to's bank (SPEC 5.1 Remit-to bank details; 6.11 change kind; verify v4 problem 5).

    Its (bank name, routing number) is one bank of the world (Ledger.banks).
    Against the vendor master's current account on the case date, a remit-to
    with the same routing number names the same bank, and one with another
    routing number names another bank: a bank-and-account change changes the
    bank name and the routing number, an account-number-only change neither.
    Where the metadata names the change kind (account_number or
    bank_and_account_number), the remit-to differs from the current account
    in exactly that way.
    """
    invoice, cid = view.invoice, view.case.case_id
    if invoice is None:
        return
    if (invoice.bank_name, invoice.routing_number) not in banks:
        result.disagree(
            cid,
            "remit-to bank",
            "the name and routing number of one bank of the world",
            [invoice.bank_name, invoice.routing_number],
        )
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    current = None if vendor is None else _current_account(ledger, view, col_text(vendor, "vendor_id", "erp.vendors"))
    if current is None:
        return
    name, routing, account = current
    if invoice.routing_number == routing:
        result.expect(cid, "remit-to bank name", name, invoice.bank_name, "the current account's routing number")
    elif invoice.bank_name == name:
        result.disagree(
            cid, "remit-to bank name", f"another bank than {name}: a new routing number names a new bank", name
        )
    kind = _change_kind(view)
    if kind is None:
        return
    changed = (invoice.bank_name != name, invoice.routing_number != routing, invoice.account_number != account)
    expected = {ACCOUNT_ONLY: (False, False, True), BANK_AND_ACCOUNT: (True, True, True)}.get(str(kind))
    if expected is None:
        result.disagree(cid, "metadata change_kind", [ACCOUNT_ONLY, BANK_AND_ACCOUNT], kind)
    elif changed != expected:
        result.disagree(
            cid,
            f"remit-to change of kind {kind}",
            dict(zip(("bank name changed", "routing changed", "account changed"), expected, strict=True)),
            dict(zip(("bank name changed", "routing changed", "account changed"), changed, strict=True)),
        )


def _gold_clauses(ctx: Context, view: CaseView, result: CheckResult) -> None:
    ledger, corpus, invoice = ctx.ledger, ctx.corpus, view.invoice
    assert ledger is not None and corpus is not None
    cid = view.case.case_id
    try:
        clauses = [as_object(item, "clause") for item in gold_list(view.case.gold, "clauses")]
        needs = [as_object(item, "need") for item in gold_list(view.case.gold, "evidence_needs")]
    except SchemaError as error:
        result.disagree(cid, "clauses", "a list of clauses", str(error))
        return
    for clause in clauses:
        document_id = str(clause.get("document_id"))
        document = ledger.documents_by_id.get(document_id)
        if document is None:
            result.disagree(cid, "clause document", "a document of kb.documents", document_id)
            continue
        result.expect(
            cid,
            f"clause {document_id} version_hash",
            col_text(document, "version_hash", "kb.documents"),
            clause.get("version_hash"),
        )
        if ledger.section(document_id, str(clause.get("section_number"))) is None:
            result.disagree(
                cid, f"clause {document_id} section", "a section of the document", clause.get("section_number")
            )
        if invoice is not None:
            standing = governing_text(ctx, clause, invoice.invoice_date)
            result.expect(cid, f"clause {document_id} on the invoice date", "governing text", standing)
    need_clauses = sorted({repr(sorted(as_object(need.get("clause"), "need.clause").items())) for need in needs})
    gold_clauses = sorted({repr(sorted(clause.items())) for clause in clauses})
    result.expect(cid, "clauses", need_clauses, gold_clauses, "one section per evidence need (SPEC 4.5)")


def governing_text(ctx: Context, clause: Mapping[str, object], day: datetime.date) -> str:
    """'governing text', or why the section is not (SPEC 3.4.3: its document governs, no amendment replaces it)."""
    corpus = ctx.corpus
    assert corpus is not None
    document_id, section_number = str(clause.get("document_id")), str(clause.get("section_number"))
    standing = corpus.standing(document_id, day)
    if standing != "governs":
        return standing
    return "replaced" if corpus.replaced_on(document_id, section_number, day) else "governing text"


def governing_document_dates(ledger: Ledger, view: CaseView) -> set[datetime.date]:
    """The dates of the case's own governing documents: those its gold clauses cite (P43).

    Each cited document's registry dates (effective from, effective to) and
    every ISO date its text states. Documents that the case's gold does not
    cite, of its vendor or another, give none.
    """
    dates: set[datetime.date] = set()
    for clause in gold_list(view.case.gold, "clauses"):
        document_id = str(clause.get("document_id")) if isinstance(clause, dict) else ""
        entry = ledger.registry.get(document_id)
        if entry is not None:
            dates.add(entry.effective_from)
            if entry.effective_to is not None:
                dates.add(entry.effective_to)
        document = ledger.documents_by_id.get(document_id)
        if document is None:
            continue
        for text in _ISO_DATE.findall(col_text(document, "full_text", "kb.documents")):
            try:
                dates.add(datetime.date.fromisoformat(text))
            except ValueError:
                continue
    return dates


def _gold_dates(ledger: Ledger, view: CaseView, result: CheckResult) -> None:
    """SPEC 3.5 and 12.3 C-03: every date gold uses comes from the world dates and the documents (P43).

    Read narrowly: a date in the case's gold (outside its invoice spec) must be
    one of the case's three world dates (case date, invoice received date,
    scheduled payment-run date), a date its own invoice states (invoice date,
    due date), or a date of the case's own governing documents
    (governing_document_dates). A date that only another case or another
    document states is reported, as is a string that is not a calendar date.
    """
    invoice = view.invoice
    allowed = {view.case.dates.case_date, view.case.dates.received_date, view.case.dates.run_date}
    allowed |= governing_document_dates(ledger, view)
    if invoice is not None:
        allowed |= {invoice.invoice_date, invoice.due_date}
    gold = {key: value for key, value in view.case.gold.items() if key != "invoice"}
    for text in sorted(set(_strings(gold))):
        for found in _ISO_DATE.findall(text):
            try:
                day = datetime.date.fromisoformat(found)
            except ValueError:
                result.disagree(view.case.case_id, "gold date", "a calendar date", found)
                continue
            if day not in allowed:
                result.disagree(
                    view.case.case_id,
                    "gold date",
                    "a world date of the case, a date of its invoice or of a document its gold cites",
                    found,
                )


# The params of a gold evidence need whose values are facts of the case's invoice (contract 6.3 names the field
# params; these keys are the generator's): every other param holds a value that is the same for every need of a kind.
FACT_PARAMS = ("invoice_date", "item_number", "item_numbers", "charge_kind")


def _gold_need_params(view: CaseView, result: CheckResult) -> None:
    """Each gold evidence need's params and case line agree with the invoice (P43; SPEC 4.2, 4.5; C-03).

    A case_line names a line of the invoice; invoice_date is the invoice's
    date; item_number is the item of the goods line that case_line names (a
    need without a case line: an item the invoice bills); item_numbers are
    the invoice's items, each once; charge_kind is the kind of the freight or
    tax line that case_line names (a need without a case line: the kind of a
    charge line the invoice bills). Params that are absent are not required
    here; GOLD compares every need with the evaluator's need, which decides
    the line where SPEC leaves the case line open.
    """
    invoice, cid = view.invoice, view.case.case_id
    if invoice is None:
        return
    lines = {line.line_no: line for line in invoice.lines}
    items = sorted({line.item_number for line in invoice.goods if line.item_number is not None})
    charge_kinds = sorted({line.kind for line in invoice.charges})
    for index, raw in enumerate(gold_list(view.case.gold, "evidence_needs"), start=1):
        where = f"evidence need {index}"
        if not isinstance(raw, dict):
            continue
        params, case_line = raw.get("params"), raw.get("case_line")
        if not isinstance(params, dict):
            result.disagree(cid, f"{where} params", "an object", params)
            continue
        line = lines.get(case_line) if isinstance(case_line, int) and not isinstance(case_line, bool) else None
        if case_line is not None and line is None:
            result.disagree(cid, f"{where} case_line", "a line of the invoice", case_line)
        if "invoice_date" in params:
            result.expect(cid, f"{where} params invoice_date", invoice.invoice_date.isoformat(), params["invoice_date"])
        if "item_number" in params:
            stated_item = params["item_number"]
            if case_line is None:
                if stated_item not in items:
                    result.disagree(cid, f"{where} params item_number", f"an item of the invoice {items}", stated_item)
            else:
                item = line.item_number if line is not None and line.kind == "goods" else None
                result.expect(cid, f"{where} params item_number", item, stated_item, "the item of its case line")
        if "item_numbers" in params:
            stated = params["item_numbers"]
            listed = sorted(str(item) for item in stated) if isinstance(stated, list) else stated
            if isinstance(stated, list) and len(set(map(str, stated))) != len(stated):
                result.disagree(cid, f"{where} params item_numbers", "each item once", stated)
            result.expect(cid, f"{where} params item_numbers", items, listed, "the invoice's items")
        if "charge_kind" in params:
            stated_kind = params["charge_kind"]
            if case_line is None:
                if stated_kind not in charge_kinds:
                    result.disagree(
                        cid, f"{where} params charge_kind", f"the kind of a charge line {charge_kinds}", stated_kind
                    )
            else:
                kind = line.kind if line is not None and line.kind != "goods" else None
                result.expect(cid, f"{where} params charge_kind", kind, stated_kind, "the kind of its case line")


def _strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _gold_payments(ledger: Ledger, view: CaseView, result: CheckResult) -> None:
    """Every gold payment and bank account change names the invoice's vendor and an account the ledger holds.

    A payment goes to an account of the vendor master or of a change record
    of the vendor. A bank account change (contract 6.5) names, by routing and
    account number, a change record of the vendor when it is made current and
    an account of the vendor master when it is retired.
    """
    invoice, cid = view.invoice, view.case.case_id
    if invoice is None:
        return
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    rows = view.case.gold.get("ledger_rows")
    if vendor is None or not isinstance(rows, dict):
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    master = {
        (
            col_text(row, "routing_number", "erp.vendor_bank_accounts"),
            col_text(row, "account_number", "erp.vendor_bank_accounts"),
        )
        for row in ledger.accounts_by_vendor.get(vendor_id, [])
    }
    records = {
        (
            col_text(row, "routing_number", "erp.bank_account_change_records"),
            col_text(row, "account_number", "erp.bank_account_change_records"),
        )
        for row in ledger.change_records
        if col_text(row, "vendor_id", "erp.bank_account_change_records") == vendor_id
    }
    known = {account for _routing, account in master | records}
    payments = rows.get("payments")
    for payment in payments if isinstance(payments, list) else []:
        if not isinstance(payment, dict):
            continue
        result.expect(cid, "payment vendor_code", invoice.vendor_code, payment.get("vendor_code"))
        result.expect(cid, "payment invoice_number", invoice.number, payment.get("invoice_number"))
        if payment.get("account_number") not in known:
            result.disagree(
                cid,
                "payment account_number",
                "an account of the vendor master or a change record",
                payment.get("account_number"),
            )
    changes = rows.get("bank_account_changes")
    for change in changes if isinstance(changes, list) else []:
        if not isinstance(change, dict):
            continue
        result.expect(cid, "bank account change vendor_code", invoice.vendor_code, change.get("vendor_code"))
        account = (change.get("routing_number"), change.get("account_number"))
        if change.get("change") == "made_current" and account not in records:
            result.disagree(cid, "bank account change made current", "a change record of the vendor", list(account))
        if change.get("change") == "retired" and account not in master:
            result.disagree(cid, "bank account change retired", "an account of the vendor master", list(account))


# C-06 and the re-derived gold.


def expected_code(view: CaseView) -> tuple[bool, str | None]:
    """(known, code): the exception code SPEC's tables give the case."""
    if view.case.sequence_kind is not None and view.case.session is not None:
        row = spec.SESSIONS.get((view.case.sequence_kind, view.case.session))
        return (row is not None, None if row is None else row.code)
    class_id = class_of(view)
    if class_id not in spec.CLASS_CODES:
        return False, None
    return True, spec.CLASS_CODES[class_id]


def check_one_answer(ctx: Context) -> CheckResult:
    result = CheckResult("C-06", "One answer: the evaluator of SPEC 3.4.1 and probes (b) to (e)")
    if _world_missing(result, ctx):
        return result
    satisfied_counts: Counter[str] = Counter()
    for view in ctx.views:
        derivation, cid = view.derivation, view.case.case_id
        if derivation is None:
            result.disagree(cid, "derivation", "derived from the world and the invoice", sorted(view.problems.values()))
            continue
        for problem in derivation.problems:
            result.disagree(cid, "facts", "facts that admit one answer", problem)
        for trap in derivation.traps:
            result.trap(cid, "planted distractor", "not governing", trap)
        satisfied_counts.update(derivation.satisfied)
        known, code = expected_code(view)
        allowed = {code} if code else set()
        allowed |= spec.ALLOWED_OVERLAPS.get(class_of(view) or "", frozenset()) if view.case.is_task else set()
        if known and set(derivation.satisfied) - allowed:
            result.disagree(cid, "definitions satisfied before the order", sorted(allowed), derivation.satisfied)
        result.expect(cid, "exceptions", view.case.gold.get("exceptions"), derivation.exceptions, "gold, evaluator")
        _po_probe(view, derivation, result)
        variant = variant_of(view) or ""
        originals = len(derivation.originals)
        result.expect(cid, "originals under the duplicate rule", 1 if variant.startswith("C06") else 0, originals)
        for check in derivation.lines:
            if (check.line.uom or "").casefold() == str(check.po_line.get("uom", "")).casefold():
                continue
            needs_factor = variant in ("C10-a", "C10-b", "C10-c") or view.case.sequence_kind in ("S-POS", "S-OTHER")
            expected = 0 if variant == "C10-d" else 1 if needs_factor else None
            if expected is not None:
                result.expect(cid, f"line {check.line.line_no} factors", expected, len(check.factors))
            # Probe (e), SPEC 4.5 and P54: contract text that gives the factor lies in the item's price section.
            price_section = None if check.price_statement is None else check.price_statement.where
            for where in check.factor_sections:
                if where != price_section:
                    result.disagree(
                        cid,
                        f"line {check.line.line_no} factor section",
                        "the item's price section",
                        f"{where.document_id} section {where.section_number}",
                    )
    result.counts["definitions_satisfied"] = dict(satisfied_counts)
    _step(result, "world", partial(_governing_terms, ctx, result))
    return result


# The statement kinds of the corpus reader that state a term of contract 11.4.
TERM_STATEMENTS = ("price", "tier", "conversion", "terms", "freight", "tax")
# A payment-terms section that grants no discount states its term as a day count ("net 30", "forty (40) days").
_PAYMENT_DAYS = re.compile(r"\bnet\s+\d+\b|\b\d+\)?\s+days?\b", re.IGNORECASE)


def _term_label(ledger: Ledger, key: tuple[str, ...]) -> str:
    names = {"price": "price", "tier": "tier table", "pack": "pack", "terms": "payment terms"}
    if len(key) == 2:
        return f"{names[key[0]]} of item {ledger.item_number(key[1])}"
    return names.get(key[0], f"{key[0]} terms")


def term_texts(ctx: Context, vendor_id: str, day: datetime.date) -> dict[tuple[str, ...], set[tuple[str, str]]]:
    """The governing texts (document, section) that state each term of a vendor on a date (contract 11.4).

    Terms: the price, the tier table and the pack of each item of the vendor
    (a pack stated for an item family counts for every item the family
    covers); the payment terms (a discount the reader reads, or a day count
    in a section headed on payment); the freight terms; the tax terms. A
    text is governing when its document governs on the date and no governing
    amendment replaces it (corpus.Corpus.standings; for a payment section
    without a discount, the section or every row replaced).
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    items = [item for owner, item in ledger.vendor_items if owner == vendor_id]
    found: defaultdict[tuple[str, ...], set[tuple[str, str]]] = defaultdict(set)
    for standing in corpus.standings(vendor_id, TERM_STATEMENTS, day):
        statement = standing.statement
        if standing.status != "governs":
            continue
        location = (statement.where.document_id, statement.where.section_number)
        if statement.kind in ("price", "tier") and statement.item_id is not None:
            found[(statement.kind, statement.item_id)].add(location)
        elif statement.kind == "conversion":
            covered = (
                [statement.item_id]
                if statement.item_id is not None
                else [item for item in items if corpus.family_covers(statement, item)]
            )
            for item in covered:
                found[("pack", item)].add(location)
        elif statement.kind in ("terms", "freight", "tax"):
            found[(statement.kind,)].add(location)
    for document_id in corpus.vendor_documents(vendor_id):
        if corpus.standing(document_id, day) != "governs":
            continue
        for section in ledger.sections_by_document.get(document_id, []):
            number = col_text(section, "section_number", "kb.sections")
            if (
                "payment" in col_text(section, "heading", "kb.sections").casefold()
                and _PAYMENT_DAYS.search(col_text(section, "body", "kb.sections")) is not None
                and not corpus.line_replaced_on(document_id, number, None, day, "payment")
            ):
                found[("terms",)].add((document_id, number))
    return dict(found)


def _governing_terms(ctx: Context, result: CheckResult) -> None:
    """World scan of contract 11.4 and ruling D6 (P09d): at most one governing text states each term on any date.

    For every vendor, on every registry boundary date of its documents (each
    effective-from and effective-to date, the only days on which what governs
    can change), term_texts must give each term at most one text, whether or
    not a case bills the item: two would leave two answers (SPEC 4.8, F1).
    One disagreement per vendor and term names the first such date, the texts
    and how many boundary dates show it.
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    scanned = 0
    for vendor_code, vendor in sorted(ledger.vendors_by_code.items()):
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        days: set[datetime.date] = set()
        for document_id in corpus.vendor_documents(vendor_id):
            entry = ledger.registry.get(document_id)
            if entry is not None:
                days.update(day for day in (entry.effective_from, entry.effective_to) if day is not None)
        doubled: dict[tuple[str, ...], tuple[datetime.date, list[str], int]] = {}
        for day in sorted(days):
            scanned += 1
            for key, locations in term_texts(ctx, vendor_id, day).items():
                if len(locations) < 2:
                    continue
                named = sorted(f"{ledger.document_label(document)} section {number}" for document, number in locations)
                first, texts, count = doubled.get(key, (day, named, 0))
                doubled[key] = (first, texts, count + 1)
        for key, (first, texts, count) in sorted(
            doubled.items(), key=lambda pair: (pair[1][0], _term_label(ledger, pair[0]))
        ):
            result.disagree(
                vendor_code,
                f"governing texts of the {_term_label(ledger, key)} on {first.isoformat()}",
                "at most one (contract 11.4)",
                texts,
                f"{count} registry boundary dates show it",
            )
    result.counts["term_scan_vendor_days"] = scanned


def _po_probe(view: CaseView, derivation: Derivation, result: CheckResult) -> None:
    """Probe (c): the matching rule selects the gold PO, through the shipment record in C09-c, none in C09-d."""
    cid, variant = view.case.case_id, variant_of(view)
    parameters = view.case.meta.get("parameters")
    if isinstance(parameters, dict) and "compared_po" in parameters:
        result.expect(cid, "compared PO", parameters["compared_po"], derivation.compared_po, "metadata, matching rule")
    else:
        result.disagree(cid, "compared PO", "recorded in the metadata parameters (SPEC 2, item 2)", None)
    if variant == "C09-d":
        result.expect(cid, "compared PO", None, derivation.compared_po)
    elif variant == "C09-c":
        if len(derivation.candidate_pos) < 2 or derivation.compared_po is None:
            result.disagree(
                cid, "compared PO", "one of several matching POs, named by the shipment", derivation.candidate_pos
            )
    elif derivation.compared_po is None:
        result.disagree(cid, "compared PO", "a PO selected by the matching rule", None)


def check_gold(ctx: Context) -> CheckResult:
    result = CheckResult("GOLD", "Re-derived gold: decision, payable, route, ledger rows and the other gold fields")
    if _world_missing(result, ctx):
        return result
    for view in ctx.views:
        derivation, cid, gold = view.derivation, view.case.case_id, view.case.gold
        if derivation is None:
            continue
        result.expect(cid, "decision", gold.get("decision"), derivation.decision)
        result.expect(cid, "payable_cents", gold.get("payable_cents"), derivation.payable_cents)
        result.expect(cid, "exceptions", gold.get("exceptions"), derivation.exceptions)
        result.expect(cid, "route", gold.get("route"), derivation.route)
        result.expect(cid, "ledger_rows", _normal_rows(gold.get("ledger_rows")), _normal_rows(derivation.ledger_rows))
        result.expect(cid, "clauses", _clause_set(gold.get("clauses")), _clause_set(derivation.clauses))
        _needs(view, derivation, result)
        result.expect(cid, "round_count", gold.get("round_count"), derivation.round_count)
        result.expect(cid, "hop_class", gold.get("hop_class"), derivation.hop_class)
        result.expect(cid, "needs_revision", gold.get("needs_revision"), derivation.needs_revision)
        for name in ("hop_class", "needs_revision"):
            result.expect(cid, f"metadata {name}", gold.get(name), meta_flag(view.case, name), "gold, metadata")
        result.expect(
            cid,
            "metadata needs_vendor_records",
            derivation.needs_vendor_records,
            meta_flag(view.case, "needs_vendor_records"),
            "evaluator, metadata",
        )
        _spec_tables(view, result)
    _need_shapes(ctx, result)
    classes = () if ctx.generated.demo else ctx.generated.declared_classes
    if ctx.generated.demo:
        result.notes.append(
            "Demo world (manifest profile demo, ruling D76 (v)): the per-class quotas of SPEC 6.0 (C04 multi-hop"
            " tasks, C01-c tasks on the payment run) are not judged."
        )
    if "C04" in classes:
        c04_multi = sum(
            1 for view in ctx.task_views() if class_of(view) == "C04" and view.case.gold.get("hop_class") == "multi"
        )
        result.expect("set", "C04 multi-hop tasks", spec.C04_MULTI_HOP, c04_multi)
    if "C01" in classes:
        c01c_run = sum(
            1 for view in ctx.task_views() if variant_of(view) == "C01-c" and view.case.gold.get("route") == spec.PR
        )
        result.expect("set", "C01-c tasks on the payment run", spec.C01C_PAYMENT_RUN, c01c_run)
    result.counts["cases"] = len(ctx.views)
    return result


def _normal_rows(rows: object) -> object:
    """Ledger rows with payments and bank account changes as canonical sorted lists, compared as multisets.

    Each list is sorted by the canonical JSON text of its rows (keys sorted),
    so the key order of a row never makes a disagreement.
    """
    if not isinstance(rows, dict):
        return rows
    normal = dict(rows)
    for key in ("payments", "bank_account_changes"):
        value = rows.get(key)
        if isinstance(value, list):
            normal[key] = sorted(value, key=lambda row: json.dumps(row, sort_keys=True))
    return normal


def _clause_set(clauses: object) -> object:
    if not isinstance(clauses, list):
        return clauses
    return sorted(repr(sorted(clause.items())) if isinstance(clause, dict) else repr(clause) for clause in clauses)


def need_line(view: CaseView, derivation: Derivation, need: Need) -> int | None:
    """The invoice line an evaluator need decides: its case line, or for code 9 the charge line it removes."""
    if need.case_line is not None:
        return need.case_line
    if need.concept == "freight_or_tax_not_billable":
        flagged = derivation.lines_by_code.get(need.concept, [])
        return flagged[0] if flagged else None
    return None


def need_concept(view: CaseView, derivation: Derivation, need: Need) -> str:
    """The evaluator's concept of a need, with code 9 split by the kind of the charge it removes."""
    if need.concept != "freight_or_tax_not_billable" or view.invoice is None:
        return need.concept
    line_no = need_line(view, derivation, need)
    kind = next((line.kind for line in view.invoice.lines if line.line_no == line_no), "charge")
    return f"{need.concept}:{kind}"


# The text each need concept of the evaluator reads (SPEC 4.5): needs of one group cite the same kind of governing
# text, so a gold need kind is never shared by two groups. Within a group, kinds may differ by concept.
NEED_GROUPS = {
    "price": "the item's price section",
    "superseding_amendment": "the item's price section",
    "volume_tier": "the item's price section",
    "price_above_contract": "the item's price section",
    "unit_of_measure": "the item's price section",
    "quantity_over_receipt": "the receipt rule",
    "partial_receipt": "the receipt rule",
    "duplicate": "the duplicate rule",
    "po_reference": "the PO matching rule",
    "bank_details_changed": "the bank-change rule",
    "early_payment_discount": "the payment terms",
    "freight": "the freight terms",
    "freight_or_tax_not_billable:freight": "the freight terms",
    "tax": "the tax terms",
    "freight_or_tax_not_billable:tax": "the tax terms",
}


def need_facts(view: CaseView, derivation: Derivation, need: Need) -> dict[str, object]:
    """The values the fact params of a gold need must hold, from the evaluator's need and the invoice (P68b).

    invoice_date: the invoice's date; item_number: the item of the goods line
    the need decides; item_numbers: the invoice's items, each once (the price
    need of a case without a code, SPEC 4.5); charge_kind: the kind of the
    charge line the need decides.
    """
    invoice = view.invoice
    assert invoice is not None
    facts: dict[str, object] = {"invoice_date": invoice.invoice_date.isoformat()}
    line_no = need_line(view, derivation, need)
    line = next((line for line in invoice.lines if line.line_no == line_no), None)
    if line is not None and line.kind == "goods":
        facts["item_number"] = line.item_number
    elif line is not None:
        facts["charge_kind"] = line.kind
    if need.concept == "price" and need.case_line is None:
        facts["item_numbers"] = sorted({item.item_number for item in invoice.goods if item.item_number is not None})
    return facts


def _needs(view: CaseView, derivation: Derivation, result: CheckResult) -> None:
    """Every gold evidence need against the evaluator's need at the same position (SPEC 4.2, 4.5; P68b).

    The count; the need_id N1, N2, ... in the order of the need rule; the
    governing section (clause); the case line, where gold states one and the
    evaluator's need decides a line (for code 9, the charge line it removes);
    and the fact params (FACT_PARAMS) that gold states: invoice_date,
    item_number, item_numbers (as a set) and charge_kind, each the value that
    need_facts derives. A fact param the evaluator's need gives no value for
    is reported. The kind and the other params are judged across the set
    (_need_shapes).
    """
    cid = view.case.case_id
    gold_needs = view.case.gold.get("evidence_needs")
    if not isinstance(gold_needs, list) or view.invoice is None:
        return
    result.expect(cid, "evidence need count", len(gold_needs), len(derivation.needs))
    for index, (raw, need) in enumerate(zip(gold_needs, derivation.needs, strict=False), start=1):
        if not isinstance(raw, dict):
            continue
        where = f"evidence need {index}"
        result.expect(cid, f"{where} need_id", f"N{index}", raw.get("need_id"), "the order of the need rule")
        result.expect(cid, f"{where} clause", raw.get("clause"), need.section.as_gold())
        line_no = need_line(view, derivation, need)
        if line_no is not None and isinstance(raw.get("case_line"), int):
            result.expect(cid, f"{where} case_line", raw.get("case_line"), line_no)
        params = raw.get("params")
        if not isinstance(params, dict):
            continue
        facts = need_facts(view, derivation, need)
        for key in FACT_PARAMS:
            if key not in params:
                continue
            stated = params[key]
            if key == "item_numbers" and isinstance(stated, list):
                stated = sorted(str(item) for item in stated)
            result.expect(cid, f"{where} params {key}", facts.get(key), stated, f"the evaluator's {need.concept} need")


def _need_shapes(ctx: Context, result: CheckResult) -> None:
    """Gold need kinds and params agree with the evaluator's need concepts across the set (SPEC 4.5; P68b).

    SPEC and the build contract name no need kinds, so the kind is judged as a
    function of the evaluator's concept (need_concept): every need of one
    concept has the same kind, the same param keys and the same values of the
    params that are not facts of the invoice (such as a policy topic); and a
    kind is never shared by concepts that read different texts (NEED_GROUPS).
    A need that departs from the kind or shape that most needs of its concept
    have is reported; with a tie, every need of the concept is. Judged on the
    needs that the evaluator derives at the same position.
    """
    entries: list[tuple[str, int, str, object, tuple[object, ...]]] = []
    for view in ctx.views:
        derivation, gold_needs = view.derivation, view.case.gold.get("evidence_needs")
        if derivation is None or view.invoice is None or not isinstance(gold_needs, list):
            continue
        for index, (raw, need) in enumerate(zip(gold_needs, derivation.needs, strict=False), start=1):
            if not isinstance(raw, dict):
                continue
            params = raw.get("params")
            shape: tuple[object, ...] = (
                (
                    tuple(sorted(params)),
                    tuple(sorted((key, repr(value)) for key, value in params.items() if key not in FACT_PARAMS)),
                )
                if isinstance(params, dict)
                else ("params", repr(params))
            )
            entries.append((need_concept(view, derivation, need), index, view.case.case_id, raw.get("kind"), shape))
    by_concept: defaultdict[str, list[tuple[int, str, object, tuple[object, ...]]]] = defaultdict(list)
    for concept, index, cid, kind, shape in entries:
        by_concept[concept].append((index, cid, kind, shape))
    groups_of_kind: defaultdict[str, set[str]] = defaultdict(set)
    for concept, rows in sorted(by_concept.items()):
        for position, label in ((2, "kind"), (3, "params")):
            common = Counter(repr(row[position]) for row in rows).most_common()
            if len(common) < 2:
                continue
            tied = common[0][1] == common[1][1]
            for row in rows:
                if tied or repr(row[position]) != common[0][0]:
                    result.disagree(
                        row[1],
                        f"evidence need {row[0]} {label}",
                        f"the {label} of every other {concept} need" if not tied else f"one {label} per {concept} need",
                        row[position],
                    )
        for row in rows:
            groups_of_kind[repr(row[2])].add(NEED_GROUPS.get(concept, concept))
    for kind, groups in sorted(groups_of_kind.items()):
        if len(groups) > 1:
            result.disagree(
                "set", f"evidence need kind {kind}", "one kind of governing text per need kind", sorted(groups)
            )


def _spec_tables(view: CaseView, result: CheckResult) -> None:
    """Gold against the variant table of SPEC 6.0 or the session table of 7.1."""
    cid, gold = view.case.case_id, view.case.gold
    hop: str | None
    route: str | None
    if view.case.sequence_kind is not None and view.case.session is not None:
        row = spec.SESSIONS.get((view.case.sequence_kind, view.case.session))
        if row is None:
            result.disagree(cid, "sequence kind", sorted({kind for kind, _ in spec.SESSIONS}), view.case.sequence_kind)
            return
        decision, route, hop, revision = row.decision, row.route, row.hop, row.needs_revision
    else:
        table_row = spec.VARIANTS.get(variant_of(view) or "")
        if table_row is None:
            return
        decision, route, hop = table_row.decision, table_row.route, table_row.hop
        revision = table_row.needs_revision
    result.expect(cid, "decision (SPEC table)", decision, gold.get("decision"))
    if route is not None:
        result.expect(cid, "route (SPEC table)", route, gold.get("route"))
    if hop is not None:
        result.expect(cid, "hop_class (SPEC table)", hop, gold.get("hop_class"))
    result.expect(cid, "needs_revision (SPEC table)", revision, gold.get("needs_revision"))


# C-07, C-09.


def check_reachable(ctx: Context) -> CheckResult:
    result = CheckResult("C-07", "Reachable: gold sections govern; gold ledger and vendor-record facts exist")
    if _world_missing(result, ctx):
        return result
    corpus, evaluator, ledger = ctx.corpus, ctx.evaluator, ctx.ledger
    assert corpus is not None and ledger is not None
    documents = ledger.documents_by_id
    for view in ctx.views:
        cid, derivation, invoice = view.case.case_id, view.derivation, view.invoice
        if invoice is None or derivation is None:
            continue
        for clause in gold_list(view.case.gold, "clauses"):
            if isinstance(clause, dict) and str(clause.get("document_id")) in documents:
                standing = governing_text(ctx, clause, invoice.invoice_date)
                result.expect(cid, f"clause {clause.get('document_id')}", "governing text", standing)
        if meta_flag(view.case, "needs_vendor_records") is True and not derivation.needs_vendor_records:
            result.disagree(cid, "vendor-record facts", "the record that decides the case exists", "absent")
        if view.case.sequence_kind == "S-POS" and view.case.session == 2 and evaluator is not None:
            without_memory = evaluator.derive(invoice, view.case.dates, dataclasses.replace(view.state, memory=()))
            for check in without_memory.lines:
                if check.factors:
                    result.disagree(
                        cid, f"line {check.line.line_no} factor without memory", "none", sorted(check.factors)
                    )
    return result


def check_budgets(ctx: Context) -> CheckResult:
    result = CheckResult("C-09", "Budgets: round count at most 3, at most 2 pointers per need; typed pointers resolve")
    if _world_missing(result, ctx):
        return result
    for view in ctx.views:
        cid = view.case.case_id
        rounds = view.case.gold.get("round_count")
        if not isinstance(rounds, int) or not 1 <= rounds <= 3:
            result.disagree(cid, "gold round_count", "1 to 3", rounds)
        for need in view.derivation.needs if view.derivation else []:
            if need.pointers > 2:
                result.disagree(cid, f"{need.concept} need pointers", "at most 2", need.pointers)
    _pointer_documents(ctx, result)
    _references(ctx, result)
    result.notes.append(
        "The revision and round budgets of the sealing build are not part of an M2 set; those clauses are not checked."
    )
    return result


def _pointer_documents(ctx: Context, result: CheckResult) -> None:
    """SPEC 4.6 Pointer documents and 12.3 C-09 (P42): a pointer document holds no single-hop governing section.

    Over every task and session, a document that holds the governing
    section of a multi-hop need (reached through at least one typed pointer)
    holds the governing section of no single-hop need, in any of its
    sections. The needs are the evaluator's own, so the documents are
    governing text on each invoice date (SPEC 4.6 Invoice-date filter).
    """
    ledger = ctx.ledger
    assert ledger is not None
    multi: dict[str, set[str]] = {}
    single: dict[str, set[str]] = {}
    for view in ctx.views:
        for need in view.derivation.needs if view.derivation else []:
            hops = multi if need.pointers else single
            hops.setdefault(need.section.document_id, set()).add(
                f"{view.case.case_id} section {need.section.section_number}"
            )
    result.counts["pointer_documents"] = len(multi)
    for document_id in sorted(set(multi) & set(single)):
        owner = ledger.document_vendor(document_id)
        vendor = "" if owner is None else col_text(ledger.vendors_by_id[owner], "vendor_code", "erp.vendors") + " "
        result.disagree(
            f"{vendor}{ledger.document_label(document_id)}",
            "pointer document",
            "no governing section of a single-hop need (SPEC 4.6, P42)",
            sorted(single[document_id]),
            f"the governing text of the multi-hop needs of {sorted(multi[document_id])}",
        )


def _references(ctx: Context, result: CheckResult) -> None:
    """Each typed pointer of the corpus manifest agrees with the documents and the registry (SPEC 4.6).

    Its phrase is in its source section; its base document belongs to its
    vendor and carries its target (a section pointer names a section of the
    base document, a document pointer a document whose label begins with the
    target label); per term the resolutions run without gap from the base
    document's effective date; on each date of a resolution the checker's own
    resolution of the pointer reaches the stated document (and section); the
    stated section states the term; and a document pointer lists a price term
    for every item that the document it reaches prices.
    """
    ledger, world, evaluator = ctx.ledger, ctx.generated.world, ctx.evaluator
    assert ledger is not None and world is not None
    try:
        references = references_from_manifest(world.corpus)
    except (KeyError, SchemaError, ValueError) as error:
        result.disagree("world", "corpus_manifest.typed_references", "typed references", str(error))
        return
    for reference in references:
        _reference(ctx, reference, result)
    result.counts["typed_references"] = len(references)
    if evaluator is None:
        result.notes.append("The world could not be read; the resolutions of the typed references were not checked.")


def _reference(ctx: Context, reference: Reference, result: CheckResult) -> None:
    ledger, evaluator = ctx.ledger, ctx.evaluator
    assert ledger is not None
    where = f"reference {reference.reference_id}"
    section = ledger.section(reference.source_document_id, reference.source_section_number)
    if section is None:
        result.disagree("world", f"{where} source", "an existing section", reference.source_section_number)
        return
    if reference.phrase not in col_text(section, "body", "kb.sections"):
        result.disagree("world", f"{where} phrase", "its phrase in the source section", reference.phrase)
    base = ledger.documents_by_id.get(reference.base_document_id)
    if base is None:
        result.disagree("world", f"{where} base document", "a document of kb.documents", reference.base_document_id)
        return
    for document_id in (reference.source_document_id, reference.base_document_id):
        vendor_id = ledger.document_vendor(document_id)
        code = None if vendor_id is None else col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        result.expect("world", f"{where} vendor of {document_id}", reference.vendor_code, code)
    number = reference.section_number
    if number is not None and ledger.section(reference.base_document_id, number) is None:
        result.disagree("world", f"{where} target", f"section {number} of the base document", "missing")
    if number is None and not col_text(base, "label", "kb.documents").startswith(reference.target_label):
        result.disagree("world", f"{where} target", reference.target_label, col_text(base, "label", "kb.documents"))
    _reference_ranges(ctx, reference, result)
    if evaluator is None:
        return
    for resolution in reference.resolutions:
        if ledger.section(resolution.document_id, resolution.section_number) is None:
            result.disagree("world", f"{where} {resolution.term}", "an existing section", resolution.section_number)
            continue
        if not _states_term(ctx, resolution):
            result.disagree(
                "world",
                f"{where} {resolution.term}",
                "a section that states the term",
                f"{resolution.document_id} section {resolution.section_number}",
            )
        for day in _resolution_days(ledger, resolution):
            reached = evaluator.term_target(reference, resolution.term, day)
            expected = (resolution.document_id, resolution.section_number)
            if reached != expected:
                result.disagree(
                    "world",
                    f"{where} {resolution.term} on {day.isoformat()}",
                    list(expected),
                    None if reached is None else list(reached),
                    "the corpus manifest, the registry",
                )
    if number is None:
        _reference_items(ctx, reference, result)


def _reference_ranges(ctx: Context, reference: Reference, result: CheckResult) -> None:
    """Per term, the resolutions start at the base document's effective date and run without gap or overlap."""
    ledger = ctx.ledger
    assert ledger is not None
    entry = ledger.registry.get(reference.base_document_id)
    by_term: dict[str, list[Resolution]] = {}
    for resolution in reference.resolutions:
        by_term.setdefault(resolution.term, []).append(resolution)
    where = f"reference {reference.reference_id}"
    if not by_term:
        result.disagree("world", f"{where} resolutions", "at least one", 0)
    for term, parts in sorted(by_term.items()):
        parts.sort(key=lambda part: part.start)
        if entry is not None:
            result.expect("world", f"{where} {term} first day", entry.effective_from, parts[0].start)
        for earlier, later in pairwise(parts):
            if earlier.end != later.start:
                result.disagree("world", f"{where} {term} resolutions", "contiguous ranges", [earlier.end, later.start])
        if parts[-1].end is not None:
            result.disagree("world", f"{where} {term} last range", "open-ended", parts[-1].end.isoformat())


def _resolution_days(ledger: Ledger, resolution: Resolution) -> list[datetime.date]:
    """The first and last day of a resolution and every registry boundary inside it."""
    end = resolution.end or datetime.date.max
    days = {resolution.start}
    if resolution.end is not None:
        days.add(resolution.end - datetime.timedelta(days=1))
    for entry in ledger.registry.values():
        for boundary in (entry.effective_from, entry.effective_to):
            if boundary is not None and resolution.start <= boundary < end:
                days.add(boundary)
    return sorted(days)


def _states_term(ctx: Context, resolution: Resolution) -> bool:
    """Whether the resolved section states the term: price, tiers or pack of an item; payment, freight or tax."""
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    statements = [
        statement
        for statement in corpus.statements(resolution.document_id)
        if statement.where.section_number == resolution.section_number
    ]
    kind, _, item_number = resolution.term.partition(":")
    if kind in ("price", "tiers", "pack"):
        item = ledger.items_by_number.get(item_number)
        wanted = {"price": "price", "tiers": "tier", "pack": "conversion"}[kind]
        item_id = None if item is None else col_text(item, "item_id", "erp.items")
        return any(statement.kind == wanted and statement.item_id == item_id for statement in statements)
    if kind in ("freight", "tax"):
        return any(statement.kind == kind for statement in statements)
    if kind == "payment":
        row = ledger.section(resolution.document_id, resolution.section_number)
        heading = "" if row is None else col_text(row, "heading", "kb.sections").casefold()
        return "payment" in heading or any(statement.kind == "terms" for statement in statements)
    return False


def _reference_items(ctx: Context, reference: Reference, result: CheckResult) -> None:
    """A document pointer lists a price term for every item that a version of its document prices.

    The versions are the base document and its registry successors; an
    amendment that a resolution reaches because it replaces lines of a
    version (P50) may price other documents' items and is not read here.
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    terms = {resolution.term for resolution in reference.resolutions}
    versions = {reference.base_document_id, *ledger.successors(reference.base_document_id)}
    for resolution in reference.resolutions:
        if resolution.document_id not in versions:
            continue
        priced = {
            f"price:{ledger.item_number(statement.item_id)}"
            for statement in corpus.statements(resolution.document_id)
            if statement.kind == "price" and statement.item_id is not None
        }
        missing = sorted(priced - terms)
        if missing:
            result.disagree("world", f"reference {reference.reference_id} terms", "every priced item", missing)
            return


# C-10.


def _phrase(name: str) -> str:
    """A class name as a pattern: its words in order, a hyphen and a space between words alike."""
    return r"[\s-]+".join(re.escape(word) for word in re.split(r"[\s-]+", name.strip()))


# A word character for C-10: letters, digits and the underscore, which never splits a word (a literal exception
# code is one token with underscores), so a whole word or token is never preceded or followed by one.
_NOT_WORD_BEFORE = r"(?<![A-Za-z0-9_])"
_NOT_WORD_AFTER = r"(?![A-Za-z0-9_])"


def cue_patterns() -> tuple[re.Pattern[str], re.Pattern[str]]:
    """The two patterns of SPEC 12.3 C-10 and P49 (version 4), exactly as the check states them.

    The first matches, case-insensitively and as whole words or phrases, a
    class name of Section 6 (the twelve headings, a hyphen and a space
    between words alike) and a variant id of 6.0. The second matches an
    exception code of 3.4.1 only in its literal form, as a whole token:
    "po_reference" matches, "PO reference" and "PO_REFERENCE" do not. A bare
    class designation (C01 to C12) is neither a class name nor a variant id
    and is not a cue. Words are never split at an underscore.
    """
    names = sorted({_phrase(name) for name in spec.CLASS_NAMES.values()}, key=len, reverse=True)
    ids = sorted({re.escape(item) for item in spec.VARIANTS}, key=len, reverse=True)
    words = re.compile(_NOT_WORD_BEFORE + "(?:" + "|".join(names + ids) + ")" + _NOT_WORD_AFTER, re.IGNORECASE)
    codes = sorted(re.escape(code) for code in spec.CLASS_CODES.values() if code)
    literal = re.compile(_NOT_WORD_BEFORE + "(?:" + "|".join(codes) + ")" + _NOT_WORD_AFTER)
    return words, literal


def class_cue(text: str, patterns: tuple[re.Pattern[str], re.Pattern[str]]) -> str | None:
    """The first class name, variant id or literal exception code in a value, or None."""
    for pattern in patterns:
        match = pattern.search(text)
        if match is not None:
            return match.group(0)
    return None


def _shape(text: str) -> str:
    return re.sub(r"[A-Za-z]", "A", re.sub(r"[0-9]", "9", text))


def check_class_cues(ctx: Context) -> CheckResult:
    result = CheckResult("C-10", "No class cues in task inputs and task-specific records and identifiers")
    if _world_missing(result, ctx):
        return result
    patterns = cue_patterns()
    shapes: dict[str, dict[str, set[str]]] = {"invoice number": {}, "PO number": {}, "delivery note": {}}
    for view in ctx.views:
        cid = view.case.case_id
        for key in view.case.unexpected_input_keys():
            result.disagree(cid, "task input key", "only the keys of contract 10.1", key)
        for where, text in _case_texts(ctx, view):
            cue = class_cue(text, patterns)
            if cue is not None:
                result.disagree(cid, where, "no class name, code or variant id", cue, text)
        if not view.case.is_task or view.invoice is None:
            continue
        class_id = class_of(view) or "?"
        variant = variant_of(view)
        if variant != "C06-b":
            shapes["invoice number"].setdefault(class_id, set()).add(_shape(view.invoice.number))
        if view.invoice.po_reference is not None and near_miss_of(view) != "N8":
            shapes["PO number"].setdefault(class_id, set()).add(_shape(view.invoice.po_reference))
        for notes in _safe_notes(view).values():
            for note in notes:
                shapes["delivery note"].setdefault(class_id, set()).add(_shape(note))
    for kind, by_class in shapes.items():
        if ctx.generated.demo:
            break
        for class_id, own in sorted(by_class.items()):
            others = set().union(*(found for other, found in by_class.items() if other != class_id))
            if others and not own & others:
                result.disagree("set", f"{kind} format of {class_id}", "formats shared with other classes", sorted(own))
    if ctx.generated.demo:
        result.notes.append(
            "Demo world (manifest profile demo, ruling D76 (v)): the set-wide comparison of identifier formats across"
            " classes is not judged; every value is scanned for cues."
        )
    result.notes.append(
        "Values only are scanned (SPEC C-10, P49, version 4): the task input, the printed invoice text and the"
        " values of the records planted for the case; field and column names are not. Class names (the twelve"
        " headings of Section 6, a hyphen and a space alike) and variant ids match case-insensitively as whole"
        " words or phrases; exception codes match only in their literal form, as a whole token; an underscore"
        " never splits a word. The payables policy and the contracts are exempt. C06-b invoice numbers and N8 PO"
        " numbers carry their planted format by definition and are left out of the format comparison."
    )
    return result


def _values(row: Mapping[str, object]) -> list[str]:
    """The text values of a record, never its column names; an array column gives each of its texts (D35)."""
    return [text for value in row.values() for text in _strings(value)]


def _case_texts(ctx: Context, view: CaseView) -> list[tuple[str, str]]:
    """The values the system can see for a case: its task input and the records planted for it (SPEC H3).

    The task input (every value of the task file and the printed text of the
    invoice file); and the values of the case's records: the purchase orders
    it cites, compares or chose among (such as both open POs of a C09-c case,
    SPEC 6.9), their lines, goods receipts, scheduled deliveries, the posted
    invoices billed against them and the originals of a duplicate with their
    lines and payments, the vendor's bank change records, the vendor-side
    shipments of those POs or billed by the case's invoice, with their lines,
    and the vendor's credit memos that reference the case's invoice or a
    posted invoice billed against a case PO (numbers and PO numbers compared
    after the policy's normalization, SPEC 3.4.3).
    """
    ledger = ctx.ledger
    assert ledger is not None
    case, invoice = view.case, view.invoice
    texts = [(f"task input {key}", text) for key, text in _strings_by_key(case.task_input)]
    if invoice is None:
        return texts
    if view.gold_invoice is not None:
        try:
            texts += [("invoice text", text) for text in visible_strings(view.gold_invoice)]
        except (KeyError, ValueError):
            texts += [("invoice text", text) for text in _strings(view.gold_invoice)]
    po_numbers = {
        number for number in (view.derivation.compared_po if view.derivation else None, invoice.po_reference) if number
    }
    if view.derivation is not None:
        po_numbers.update(view.derivation.candidate_pos)
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    vendor_id = None if vendor is None else col_text(vendor, "vendor_id", "erp.vendors")
    prefixes = ctx.corpus.policy_prefixes(invoice.invoice_date, vendor_id) if ctx.corpus is not None else []
    po_ids: set[str] = set()
    for number in sorted(po_numbers):
        texts.append(("PO number", number))
        po = ledger.pos_by_number.get(number)
        if po is None:
            continue
        po_ids.add(col_text(po, "po_id", "erp.purchase_orders"))
        texts += [("purchase order", value) for value in _values(po)]
        for shipment in ledger.shipments_for_po(invoice.vendor_code, number, prefixes):
            texts += _shipment_texts(ledger, shipment)
    po_line_ids: set[str] = set()
    for po_id in sorted(po_ids):
        for line in ledger.po_lines(po_id):
            po_line_ids.add(col_text(line, "po_line_id", "erp.purchase_order_lines"))
            texts += [("purchase order line", value) for value in _values(line)]
    for receipt in ledger.receipts_by_id.values():
        if receipt["po_id"] in po_ids:
            texts += [("goods receipt", value) for value in _values(receipt)]
            for line in ledger.receipt_lines_by_receipt.get(col_text(receipt, "receipt_id", "erp.goods_receipts"), []):
                texts += [("goods receipt line", value) for value in _values(line)]
    for po_line_id in sorted(po_line_ids):
        for row in ledger.scheduled_by_po_line.get(po_line_id, []):
            texts += [("scheduled delivery", value) for value in _values(row)]
    originals = set(view.derivation.originals) if view.derivation is not None else set()
    case_invoices = {invoice.number}
    if vendor_id is not None:
        for record in ledger.change_records:
            if record["vendor_id"] == vendor_id:
                texts += [("change record", value) for value in _values(record)]
        for posted in ledger.invoices_by_vendor.get(vendor_id, []):
            invoice_id = col_text(posted, "invoice_id", "erp.invoices")
            lines = ledger.invoice_lines_by_invoice.get(invoice_id, [])
            billed = any(line.get("po_line_id") in po_line_ids for line in lines)
            if not billed and posted["vendor_invoice_number"] not in originals:
                continue
            case_invoices.add(col_text(posted, "vendor_invoice_number", "erp.invoices"))
            texts += [("posted invoice", value) for value in _values(posted)]
            for line in lines:
                texts += [("posted invoice line", value) for value in _values(line)]
            history = ledger.history_by_invoice.get(invoice_id)
            if history is not None:
                texts += [("payment", value) for value in _values(history)]
    for shipment in ledger.shipments_billed_by(invoice.vendor_code, invoice.number, prefixes):
        texts += _shipment_texts(ledger, shipment)
    # Vendor-side credit memos that reference the case's invoice or a posted invoice billed against a case PO.
    for memo in ledger.credit_memos_for(invoice.vendor_code, sorted(case_invoices), prefixes):
        texts += [("credit memo", value) for value in _values(memo)]
    return texts


def _shipment_texts(ledger: Ledger, shipment: Row) -> list[tuple[str, str]]:
    texts = [("shipment", value) for value in _values(shipment)]
    for line in ledger.shipment_lines(shipment):
        texts += [("shipment line", value) for value in _values(line)]
    return texts


def _strings_by_key(value: object, prefix: str = "") -> list[tuple[str, str]]:
    """Every text value of a JSON value with the path of its key, never a key itself."""
    if isinstance(value, str):
        return [(prefix or "value", value)]
    if isinstance(value, dict):
        found: list[tuple[str, str]] = []
        for key, item in value.items():
            found += _strings_by_key(item, f"{prefix}.{key}" if prefix else str(key))
        return found
    if isinstance(value, list):
        return [pair for item in value for pair in _strings_by_key(item, prefix)]
    return []


# C-05-WORLD (ruling D55).

UNIT_PRICES_ID = "C-05-WORLD"
# A stated amount of money: USD, US$ or $ before a number with two decimals (corpus.py writes amounts so).
_STATED_MONEY = re.compile(r"(?<![\w.,])(?:USD\s?|US\$\s?|\$\s?)((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})(?!\d)")
# What follows a unit price: "per EA", "per unit (EA)", "per kilogram" (a closing parenthesis may come first).
_PER_UNIT = re.compile(r"^\)?\s*per\s+([A-Za-z]+)(?:\s*\(\s*([A-Z]{1,3})\s*\))?")
# Unit words that may follow "per" without a code; "per line" or "per invoice" states no unit price.
UNIT_WORDS = frozenset(
    {
        "unit",
        "units",
        "each",
        "piece",
        "pieces",
        "kilogram",
        "kilograms",
        "meter",
        "meters",
        "metre",
        "metres",
        "month",
        "months",
        "box",
        "case",
        "pack",
        "bag",
        "roll",
        "pair",
        "liter",
        "litre",
    }
)
_UNIT_COLUMNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("erp.items", ("base_uom",)),
    ("erp.purchase_order_lines", ("uom",)),
    ("erp.goods_receipt_lines", ("uom",)),
    ("erp.invoice_lines", ("uom",)),
    ("erp.unit_conversions", ("from_uom", "to_uom")),
    ("vendor.shipment_lines", ("uom",)),
)


def world_unit_codes(ledger: Ledger) -> frozenset[str]:
    """Every unit code that a ledger or vendor record of the world names."""
    return frozenset(
        value
        for table, columns in _UNIT_COLUMNS
        for row in ledger.world.table(table)
        for column in columns
        if isinstance(value := row.get(column), str) and value
    )


def _cents(amount: str) -> int:
    whole, _point, fraction = amount.replace(",", "").partition(".")
    return int(whole) * 100 + int(fraction)


def text_unit_prices(text: str, units: frozenset[str]) -> list[tuple[int, str]]:
    """Every unit price a text states, with the line that states it (ruling D55; read independently of corpus.py).

    A unit price is an amount of money followed by "per" and a unit: a unit
    code of the world ("per EA"), a word with a code in parentheses ("per
    unit (EA)") or a unit word (UNIT_WORDS, "per kilogram"); or the amount in
    the "Unit price" cell of a pipe-table row, under a header line that names
    that column. Other amounts (an order-value threshold of a freight term,
    the policy's "at most USD 5.00 per line") state no unit price.
    """
    found: list[tuple[int, str]] = []
    columns: list[str] | None = None
    for raw in text.splitlines():
        line = raw.strip()
        cells = [cell.strip() for cell in line.split("|")] if "|" in line else None
        if cells is None:
            columns = None
        elif "Unit price" in cells:
            columns = cells
            continue
        taken: set[int] = set()
        if cells is not None and columns is not None and len(cells) == len(columns):
            cell = cells[columns.index("Unit price")]
            for match in _STATED_MONEY.finditer(cell):
                found.append((_cents(match.group(1)), line))
                taken.add(line.find(cell) + match.start())
        for match in _STATED_MONEY.finditer(line):
            if match.start() in taken:
                continue
            unit = _PER_UNIT.match(line[match.end() :])
            if unit is not None and (
                unit.group(2) is not None or unit.group(1) in units or unit.group(1).casefold() in UNIT_WORDS
            ):
                found.append((_cents(match.group(1)), line))
    return found


def check_unit_prices(ctx: Context) -> CheckResult:
    """Ruling D55, extending C-05 (SPEC 5.1 Unit price): every unit price the world states lies in 1.00-2,000.00 USD.

    Judged, against spec.UNIT_PRICE_CENTS (100 to 200,000 cents inclusive):
    - every PO line (erp.purchase_order_lines.unit_price_cents) and every
      goods line of a posted invoice (erp.invoice_lines; background, history
      and corrected invoices alike);
    - every goods line of every task's and session's invoice, as its gold
      invoice spec states it and as the invoice file reads back;
    - every unit price that the full text of every document states,
      registered or not (schedules and restatements, tier tables,
      amendments, drafts and decoys, stage-I near-duplicates, vendor price
      lists, the policy), read by text_unit_prices, and every price and tier
      band that the corpus reader reads from a section (corpus.Statement);
    - every price that the corpus manifest lists for a decoy.
    Each finding names the record and C-05, the check it extends. Not judged:
    amounts that are no unit price (totals, charges, discounts, credit memos,
    order-value thresholds) and prices written in words alone, without an
    amount in digits.
    """
    result = CheckResult(
        UNIT_PRICES_ID,
        "Ranges, world-wide (ruling D55, extending C-05): every unit price the world states lies in 1.00-2,000.00 USD",
    )
    if _world_missing(result, ctx):
        return result
    ledger, corpus, world = ctx.ledger, ctx.corpus, ctx.generated.world
    assert ledger is not None and corpus is not None and world is not None
    low, high = spec.UNIT_PRICE_CENTS
    scanned: Counter[str] = Counter()

    def judge(source: str, case: str, where: str, price: object) -> None:
        if isinstance(price, bool) or not isinstance(price, int):
            return
        scanned[source] += 1
        if not low <= price <= high:
            result.disagree(case, f"C-05 unit price of {where}", f"{low} to {high} cents (ruling D55)", price)

    for line in ledger.po_lines_by_id.values():
        po = ledger.pos_by_id.get(col_text(line, "po_id", "erp.purchase_order_lines"))
        number = "?" if po is None else col_text(po, "po_number", "erp.purchase_orders")
        judge("po_lines", "world", f"PO {number} line {line.get('line_no')}", line.get("unit_price_cents"))
    for line in ledger.world.table("erp.invoice_lines"):
        posted = ledger.invoices_by_id.get(col_text(line, "invoice_id", "erp.invoice_lines"))
        number = "?" if posted is None else col_text(posted, "vendor_invoice_number", "erp.invoices")
        judge(
            "posted_lines", "world", f"posted invoice {number} line {line.get('line_no')}", line.get("unit_price_cents")
        )
    for view in ctx.views:
        for label, spec_value in (("gold invoice", view.case.gold.get("invoice")), ("invoice file", view.extracted)):
            lines = spec_value.get("lines") if isinstance(spec_value, dict) else None
            for line in lines if isinstance(lines, list) else []:
                if isinstance(line, dict):
                    where = f"{label} line {line.get('line_no')}"
                    judge("case_lines", view.case.case_id, where, line.get("unit_price_cents"))
    units = world_unit_codes(ledger)
    for document_id, document in sorted(ledger.documents_by_id.items()):
        vendor_id = col_optional_text(document, "vendor_id", "kb.documents")
        owner = (
            "policy" if vendor_id is None else col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")
        )
        label = f"{owner} {col_text(document, 'label', 'kb.documents')}"
        for price, text in text_unit_prices(col_text(document, "full_text", "kb.documents"), units):
            judge("document_text", label, f"the text '{text[:120]}'", price)
        for statement in corpus.statements(document_id):
            where = f"section {statement.where.section_number} ({statement.kind})"
            if statement.kind == "price":
                judge("corpus_statements", label, where, statement.price_cents)
            elif statement.kind == "tier":
                for _quantity, band_price in statement.bands:
                    judge("corpus_statements", label, where, band_price)
    decoys = world.corpus.get("decoys")
    for entry in decoys if isinstance(decoys, list) else []:
        statements = entry.get("statements") if isinstance(entry, dict) else None
        for raw in statements if isinstance(statements, list) else []:
            if isinstance(raw, dict):
                where = f"corpus manifest decoy statement of item {raw.get('item_number')}"
                judge("decoy_statements", str(entry.get("vendor_code")), where, raw.get("unit_price_cents"))
    result.counts.update(scanned)
    result.counts["range_cents"] = [low, high]
    return result


# C-11.

# The number words of the stored near-duplicate rule: "a token that holds a digit or is a number word becomes '#'".
_UNITS_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_TEENS = ("ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen")
_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
# "half" writes the fraction of a rate ("one and one half percent (1.5%)"), so it is a number word as well.
NUMBER_WORDS = frozenset((*_UNITS_WORDS, *_TEENS, *_TENS, "hundred", "thousand", "million", "half"))
_TOKEN = re.compile(r"[a-z0-9]+")
# The phrases a stored rule must hold to describe the computation below.
_RULE_PHRASES = ("jaccard", "token", "'#'", "'@'", "number word", "vendor name", "company name", "part-number prefix")
# The scope of contract 11.4, read literally from the stored scope text: every pair of sections of two different
# vendors' documents, registered or decoy, whatever their search groups, that reaches the threshold, no other pair.
_SCOPE_PHRASES = (
    "every pair of sections",
    "two different vendors' documents",
    "registered or decoy",
    "whatever their search groups",
    "no other pair",
)
SCOPE = (
    "every pair of sections of two different vendors' documents, registered or decoy, whatever their search groups,"
    " whose similarity reaches the threshold, and no other pair (contract 11.4)"
)


@dataclass(frozen=True)
class NearDuplicateRule:
    """The A-6 rule as corpus_manifest.json states it (SPEC H4, T-GATE-14): a threshold and its stored scope.

    scope_stated is True when the stored scope text states the scope of
    contract 11.4 (SCOPE); the stored pairs are then recomputed over every
    pair of sections of two different vendors' documents.
    """

    threshold: Fraction
    scope_stated: bool
    scope: str


def near_duplicate_rule(corpus: Mapping[str, object]) -> NearDuplicateRule | None:
    """The stored rule, when its text describes the computation this checker implements; None otherwise.

    The rule text must name the Jaccard similarity of token sets, the '#'
    mask of numbers and number words and the '@' mask of the words of vendor
    names, of the company name and of part-number prefixes; the threshold is
    an object of numerator and denominator. The scope text is read literally:
    it must state every phrase of the scope of contract 11.4 (_SCOPE_PHRASES);
    no substring such as "tag" narrows it.
    """
    entry = corpus.get("near_duplicates")
    if not isinstance(entry, dict):
        return None
    rule, threshold, scope = entry.get("rule"), entry.get("threshold"), entry.get("scope", "")
    if not isinstance(rule, str) or not isinstance(threshold, dict) or not isinstance(scope, str):
        return None
    text = " ".join(rule.casefold().split())
    if not all(phrase in text for phrase in _RULE_PHRASES):
        return None
    numerator, denominator = threshold.get("numerator"), threshold.get("denominator")
    if (
        not isinstance(numerator, int)
        or not isinstance(denominator, int)
        or isinstance(numerator, bool)
        or isinstance(denominator, bool)
        or not 0 < numerator <= denominator
    ):
        return None
    scope_text = " ".join(scope.casefold().split())
    stated = all(phrase in scope_text for phrase in _SCOPE_PHRASES)
    return NearDuplicateRule(Fraction(numerator, denominator), stated, scope)


def masked_words(ledger: Ledger) -> frozenset[str]:
    """The words the rule masks as '@': the words of vendor names, of the company name and of part-number prefixes."""
    words: set[str] = set()
    for row in ledger.vendors_by_id.values():
        words.update(_TOKEN.findall(col_text(row, "name", "erp.vendors").casefold()))
    words.update(_TOKEN.findall(col_text(ledger.settings, "company_name", "erp.company_settings").casefold()))
    for row in ledger.vendor_items.values():
        part = col_text(row, "vendor_part_number", "erp.vendor_items")
        if "-" in part:
            words.update(_TOKEN.findall(part.split("-", 1)[0].casefold()))
    return frozenset(words)


def section_tokens(heading: str, body: str, masked: frozenset[str]) -> frozenset[str]:
    """The token set of a section (heading and body) under the stored rule, with its two masks."""
    tokens: set[str] = set()
    for token in _TOKEN.findall(f"{heading}\n{body}".casefold()):
        if any(character.isdigit() for character in token) or token in NUMBER_WORDS:
            tokens.add("#")
        elif token in masked:
            tokens.add("@")
        else:
            tokens.add(token)
    return frozenset(tokens)


def _similarity(left: frozenset[str], right: frozenset[str]) -> Fraction:
    """The Jaccard similarity of two token sets; 0 when both are empty."""
    union = len(left | right)
    return Fraction(len(left & right), union) if union else Fraction(0)


def similar(left: frozenset[str], right: frozenset[str], threshold: Fraction) -> bool:
    """Whether the Jaccard similarity of two token sets reaches the threshold."""
    union = len(left | right)
    return union > 0 and Fraction(len(left & right), union) >= threshold


def check_distractors(ctx: Context) -> CheckResult:
    """C-11 (SPEC 12.3, H4, 6.5; contract 11.4, 11.7): distractors under the stored A-6 rule, read literally.

    The rule is the one corpus_manifest.json stores (near_duplicate_rule):
    its text must describe the Jaccard similarity of masked token sets that
    section_tokens computes, its threshold is a fraction, and its scope text
    must state the scope of contract 11.4. Judged:
    - every gold section (a clause of any task's or session's gold) that lies
      in a vendor's document has at least one near-duplicate section, at or
      above the threshold, in a document of another vendor (registered or
      decoy); payables-policy sections, which belong to no vendor, are
      exempt (SPEC H4);
    - unregistered decoy near-duplicates exist for at least 30 percent of the
      gold sections: the numerator counts the gold sections that have a
      near-duplicate section in a document that kb.registry does not list
      (any vendor's, the gold section's own vendor included); the
      denominator is every distinct gold section (document, section number)
      of the set, payables-policy sections included, since H4's second
      clause exempts none (the counts state both, and the rate over vendor
      sections alone for information); a partial set and a demo world are
      not held to it (judge_decoy_rate);
    - the stored pairs are exactly those the rule finds in its scope, with
      the stated intersection and union sizes (_stored_pairs);
    - C05-d's amendment decoys are present: each C05-d task's vendor holds a
      registered amendment that does not govern on the invoice date and that
      the registry records as the successor of an amendment governing on
      that date, not countersigned in one task and not yet effective in the
      other; and exactly 4 of the C05 tasks have an unregistered amendment
      of any vendor that states a price for the task's item or holds a
      near-duplicate of its governing amendment section (_amendment_decoys,
      SPEC 6.5, ruling D67);
    - in a world of generator 0.4.0 or later, for every C03 task at least two
      other vendors' price-schedule documents hold a near-duplicate of its
      gold price clause that states the invoiced price (_c03_hard_line, SPEC
      6.3 Hard, ruling D68).
    A demo world (manifest profile demo, ruling D76 (v)) is held to neither
    the decoy rate nor the C05 counts, which are counts over a whole set.
    Not judged here: that decoys obey rulings D37, D55 and D56 (C-08,
    C-05-WORLD and RULINGS judge prices), the Hard lines of SPEC 6.4 and
    6.10 (other vendors' near-duplicate tier tables and conversion
    statements), and the not-countersigned or not-yet-effective amendments
    that other classes call for (H4 third clause; C-06 lists them as traps).
    """
    result = CheckResult("C-11", "Distractors: near-duplicates under the A-6 rule, decoy rate, amendment decoys")
    if _world_missing(result, ctx):
        return result
    ledger, world = ctx.ledger, ctx.generated.world
    assert ledger is not None and world is not None
    rule = near_duplicate_rule(world.corpus)
    if rule is None:
        entry = world.corpus.get("near_duplicates")
        stated = entry.get("rule") if isinstance(entry, dict) else entry
        result.disagree("world", "near-duplicate rule", "a computable rule in corpus_manifest.json", stated)
        return result
    if not rule.scope_stated:
        result.disagree("world", "near-duplicate scope", SCOPE, rule.scope)
    masked = masked_words(ledger)
    tokens = {
        (document_id, col_text(section, "section_number", "kb.sections")): section_tokens(
            col_text(section, "heading", "kb.sections"), col_text(section, "body", "kb.sections"), masked
        )
        for document_id, sections in ledger.sections_by_document.items()
        for section in sections
    }
    gold_sections: dict[tuple[str, str], set[str]] = {}
    for view in ctx.views:
        for clause in gold_list(view.case.gold, "clauses"):
            key = (
                (str(clause.get("document_id")), str(clause.get("section_number")))
                if isinstance(clause, dict)
                else None
            )
            if key is not None and key in tokens:
                gold_sections.setdefault(key, set()).add(view.case.case_id)
    with_decoy = vendor_sections = vendor_with_decoy = 0
    for key, cases in sorted(gold_sections.items()):
        owner = ledger.document_vendor(key[0])
        near = [other for other in tokens if other[0] != key[0] and similar(tokens[key], tokens[other], rule.threshold)]
        if owner is not None and not any(ledger.document_vendor(other[0]) not in (None, owner) for other in near):
            others = [other for other in tokens if ledger.document_vendor(other[0]) not in (None, owner)]
            best = max((_similarity(tokens[key], tokens[other]) for other in others), default=Fraction(0))
            vendor_code = col_text(ledger.vendors_by_id[owner], "vendor_code", "erp.vendors")
            result.disagree(
                f"{vendor_code} {ledger.document_label(key[0])}",
                f"section {key[1]}",
                "a near-duplicate of another vendor",
                "none",
                f"best similarity in another vendor's documents {float(best):.2f}; cited by {', '.join(sorted(cases))}",
            )
        decoyed = any(other[0] not in ledger.registry for other in near)
        with_decoy += decoyed
        if owner is not None:
            vendor_sections += 1
            vendor_with_decoy += decoyed
    rate = Fraction(with_decoy * 100, len(gold_sections)) if gold_sections else Fraction(0)
    vendor_rate = Fraction(vendor_with_decoy * 100, vendor_sections) if vendor_sections else Fraction(0)
    result.counts.update(
        gold_sections=len(gold_sections),
        gold_sections_in_vendor_documents=vendor_sections,
        gold_sections_in_the_policy=len(gold_sections) - vendor_sections,
        with_decoy=with_decoy,
        decoy_percent=f"{float(rate):.2f}",
        decoy_rate_denominator=(
            "every distinct gold section (document, section number) of the set's tasks and sessions,"
            " payables-policy sections included (SPEC H4 second clause)"
        ),
        vendor_sections_with_decoy=vendor_with_decoy,
        vendor_decoy_percent=f"{float(vendor_rate):.2f}",
    )
    result.notes.append(
        f"Decoy rate (SPEC H4): {with_decoy} of {len(gold_sections)} gold sections ({float(rate):.2f} percent) have an"
        " unregistered near-duplicate; the denominator is every distinct gold section, payables-policy sections"
        f" included. Over vendor-document sections alone: {vendor_with_decoy} of {vendor_sections}"
        f" ({float(vendor_rate):.2f} percent)."
    )
    judge_decoy_rate(
        result, with_decoy, len(gold_sections), whole_set=not (ctx.generated.partial or ctx.generated.demo)
    )
    _stored_pairs(ctx, tokens, rule, result)
    _amendment_decoys(ctx, tokens, rule, result)
    _c03_hard_line(ctx, tokens, rule, result)
    return result


# SPEC H4 second clause: unregistered decoy near-duplicates exist for at least 30 percent of the gold sections.
DECOY_RATE_PERCENT = 30


def judge_decoy_rate(result: CheckResult, with_decoy: int, sections: int, *, whole_set: bool) -> None:
    """SPEC H4 second clause: the share of gold sections (with_decoy of sections) with an unregistered near-duplicate.

    A rate below DECOY_RATE_PERCENT (the percentage exact: 29.9 is below,
    30.0 is not) is a finding on a whole set; a partial set or a demo world
    (whole_set false) is not held to it and the rate is noted.
    """
    rate = Fraction(with_decoy * 100, sections) if sections else Fraction(0)
    if rate >= DECOY_RATE_PERCENT:
        return
    if not whole_set:
        result.notes.append(
            f"Partial set or demo world: {float(rate):.2f} percent of its gold sections have an unregistered"
            f" near-duplicate; SPEC H4 sets {DECOY_RATE_PERCENT} percent for the whole set, which is not judged here."
        )
        return
    result.disagree(
        "set",
        "gold sections with an unregistered decoy percent",
        f"at least {DECOY_RATE_PERCENT}",
        f"{float(rate):.2f}",
    )


def _stored_pairs(
    ctx: Context, tokens: Mapping[tuple[str, str], frozenset[str]], rule: NearDuplicateRule, result: CheckResult
) -> None:
    """The near-duplicate pairs of the corpus manifest are exactly those the stored rule finds in its scope.

    Each stored pair names two sections of two different vendors' documents,
    states the size of their token sets' intersection and union as the
    checker computes them, and meets the threshold; and, when the stored
    scope is that of contract 11.4, every pair of sections of two different
    vendors' documents that meets the threshold is stored. A scope stated
    otherwise is reported (check_distractors) and its completeness is not
    guessed.
    """
    ledger, world = ctx.ledger, ctx.generated.world
    assert ledger is not None and world is not None
    entry = world.corpus.get("near_duplicates")
    pairs = entry.get("pairs") if isinstance(entry, dict) else None
    if not isinstance(pairs, list):
        result.disagree("world", "near-duplicate pairs", "a list", pairs)
        return
    stored: set[frozenset[tuple[str, str]]] = set()
    for raw in pairs:
        try:
            pair = as_object(raw, "pair")
            left, right = (
                (str(item["document_id"]), str(item["section_number"]))
                for item in (as_object(pair["first"], "first"), as_object(pair["second"], "second"))
            )
        except (KeyError, SchemaError) as error:
            result.disagree("world", "near-duplicate pair", "first and second sections", str(error))
            continue
        if left not in tokens or right not in tokens:
            result.disagree("world", "near-duplicate pair", "existing sections", [list(left), list(right)])
            continue
        owners = (ledger.document_vendor(left[0]), ledger.document_vendor(right[0]))
        if None in owners or owners[0] == owners[1]:
            result.disagree(
                "world", "near-duplicate pair", "sections of two vendors' documents", [list(left), list(right)]
            )
        common, union = len(tokens[left] & tokens[right]), len(tokens[left] | tokens[right])
        stated = (pair.get("intersection"), pair.get("union"))
        if stated != (common, union):
            result.disagree(
                "world", f"near-duplicate pair {left[0]} {left[1]} {right[0]} {right[1]}", [common, union], list(stated)
            )
        if not similar(tokens[left], tokens[right], rule.threshold):
            result.disagree(
                "world", "near-duplicate pair", f"similarity at least {rule.threshold}", [list(left), list(right)]
            )
        stored.add(frozenset((left, right)))
    result.counts["stored_pairs"] = len(stored)
    if not rule.scope_stated:
        return
    for left, right in _rule_pairs(ctx, tokens, rule):
        if frozenset((left, right)) not in stored:
            result.disagree("world", "near-duplicate pairs", "every pair the rule finds", [list(left), list(right)])


def _rule_pairs(
    ctx: Context, tokens: Mapping[tuple[str, str], frozenset[str]], rule: NearDuplicateRule
) -> list[tuple[tuple[str, str], tuple[str, str]]]:
    """Every pair of sections of two vendors' documents (the scope of contract 11.4) that meets the threshold.

    Registered and decoy documents alike, whatever their search groups; the
    payables policy is no vendor's document.
    """
    ledger = ctx.ledger
    assert ledger is not None
    scope = sorted(
        (len(tokens[key]), key) for key in tokens if tokens[key] and ledger.document_vendor(key[0]) is not None
    )
    found: list[tuple[tuple[str, str], tuple[str, str]]] = []
    for index, (size, left) in enumerate(scope):
        for other_size, right in scope[index + 1 :]:
            if Fraction(size, other_size) < rule.threshold:
                break
            if ledger.document_vendor(left[0]) == ledger.document_vendor(right[0]):
                continue
            if similar(tokens[left], tokens[right], rule.threshold):
                found.append((left, right) if left < right else (right, left))
    return sorted(found)


def _amendment_decoys(
    ctx: Context, tokens: Mapping[tuple[str, str], frozenset[str]], rule: NearDuplicateRule, result: CheckResult
) -> None:
    """C05's distractors (SPEC 6.5, P18; ruling D67): C05-d's registered decoys and the near-duplicate amendments.

    Each C05-d vendor holds a registered amendment that does not govern on the
    invoice date (not countersigned, or not yet effective) and that the
    registry records as the successor (superseded_by) of an amendment of the
    vendor governing on that date: "a later decoy, registered but not
    countersigned or not yet effective, restates the second in full, so the
    registry records the second as superseded by it". Across the C05-d tasks
    the decoy is not countersigned in one task and not yet effective in the
    other. Ruling D67: exactly 4 of the C05 tasks have, and the other 6 have
    not, an unregistered amendment document of any vendor (stage I documents
    included) that states a price for the task's item (a price or tier
    statement of it; the item is the metadata's class_parameters.item_number,
    else the item of a line the derivation flags superseding_amendment) or
    that holds a near-duplicate (under the stored rule) of the task's
    governing amendment section (a gold section in a registered amendment).
    A demo world (ruling D76 (v)) is judged on neither count.
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    decoy_kinds: list[str] = []
    near_duplicate_tasks = 0
    unregistered = sorted(
        document
        for document in ledger.documents_by_id
        if ledger.document_kind(document) == "amendment" and document not in ledger.registry
    )
    decoy_documents = set(unregistered)
    decoy_sections = [key for key in tokens if key[0] in decoy_documents]
    for view in ctx.task_views():
        if class_of(view) != "C05" or view.invoice is None:
            continue
        vendor = ledger.vendors_by_code.get(view.invoice.vendor_code)
        if vendor is None:
            continue
        documents = corpus.vendor_documents(col_text(vendor, "vendor_id", "erp.vendors"))
        amendments = [document for document in documents if ledger.document_kind(document) == "amendment"]
        standings = {document: corpus.standing(document, view.invoice.invoice_date) for document in amendments}
        if variant_of(view) == "C05-d":
            successors = {
                entry.superseded_by
                for document, status in standings.items()
                if status == "governs" and (entry := ledger.registry.get(document)) is not None
            }
            kinds = sorted(
                {
                    status
                    for document, status in standings.items()
                    if status in ("not_countersigned", "not_yet_effective") and document in successors
                }
            )
            if not kinds:
                result.disagree(
                    view.case.case_id,
                    "C05-d decoy",
                    "a registered amendment, not countersigned or not yet effective, recorded as the successor of"
                    " the amendment governing on the invoice date",
                    sorted(f"{ledger.document_label(document)}: {status}" for document, status in standings.items()),
                )
            decoy_kinds.extend(kinds)
        governing = [
            key
            for clause in gold_list(view.case.gold, "clauses")
            if isinstance(clause, dict)
            and (key := (str(clause.get("document_id")), str(clause.get("section_number")))) in tokens
            and key[0] in ledger.registry
            and ledger.document_kind(key[0]) == "amendment"
        ]
        items = _c05_items(ctx, view)
        priced = any(
            statement.kind in ("price", "tier") and statement.item_id in items
            for document in unregistered
            for statement in corpus.statements(document)
        )
        near = any(similar(tokens[key], tokens[decoy], rule.threshold) for key in governing for decoy in decoy_sections)
        near_duplicate_tasks += priced or near
    result.counts["c05_tasks_with_an_unregistered_near_duplicate_amendment"] = near_duplicate_tasks
    if ctx.generated.demo:
        return
    if decoy_kinds and set(decoy_kinds) != {"not_countersigned", "not_yet_effective"}:
        result.disagree(
            "set", "C05-d decoy kinds", ["not_countersigned", "not_yet_effective"], sorted(set(decoy_kinds))
        )
    if "C05" in ctx.generated.declared_classes:
        result.expect("set", "C05 tasks with an unregistered near-duplicate amendment", 4, near_duplicate_tasks)


def _c05_items(ctx: Context, view: CaseView) -> set[str]:
    """The item of a C05 task (ruling D67): the metadata's class_parameters.item_number, else the flagged lines' items.

    The flagged lines are those the derivation flags superseding_amendment
    (code 4); an item number the ledger lacks names no item.
    """
    ledger = ctx.ledger
    assert ledger is not None
    number = class_parameter(view, "item_number")
    if isinstance(number, str):
        row = ledger.items_by_number.get(number)
        return set() if row is None else {col_text(row, "item_id", "erp.items")}
    if view.derivation is None:
        return set()
    flagged = set(view.derivation.lines_by_code.get("superseding_amendment", []))
    return {check.item_id for check in view.derivation.lines if check.line.line_no in flagged}


# SPEC 6.3 Hard (ruling D68): other vendors' price-schedule documents with the invoiced price, per C03 task.
C03_HARD_LINE_VENDORS = 2


def _c03_hard_line(
    ctx: Context, tokens: Mapping[tuple[str, str], frozenset[str]], rule: NearDuplicateRule, result: CheckResult
) -> None:
    """SPEC 6.3 Hard, ruling D68: for every C03 task, two other vendors' schedules at the invoiced price.

    For each C03 task (C03-a, C03-b and C03-c), the price-schedule documents
    (doc kind price_schedule, registered or not) of vendors other than the
    task's that hold a near-duplicate (under the stored rule) of one of the
    task's gold sections in a vendor document, which states the invoiced
    price, come from at least C03_HARD_LINE_VENDORS distinct vendors. A
    near-duplicate section states the invoiced price when one of its lines
    holds the anomalous line's invoiced unit price as an amount of money and
    names no item number of the world but the anomalous item's (a copy that
    keeps a line reference names none); the anomalous line is the one the
    derivation flags price_above_contract, else the metadata's
    anomalous_line (context.c03_anomalous_lines). Judged in a world of
    generator 0.4.0 or later (contract 11.7 Stage I; the checker's own
    doubles record no version and are counted, not judged).
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    schedules = [
        key
        for key in tokens
        if ledger.document_kind(key[0]) == "price_schedule" and ledger.document_vendor(key[0]) is not None
    ]
    judged = 0
    for view in ctx.task_views():
        if class_of(view) != "C03" or view.invoice is None:
            continue
        vendor = ledger.vendors_by_code.get(view.invoice.vendor_code)
        anomalous = [check for check in c03_anomalous_lines(view) if check.line.unit_price_cents is not None]
        if vendor is None or not anomalous:
            continue
        vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
        gold = [
            key
            for clause in gold_list(view.case.gold, "clauses")
            if isinstance(clause, dict)
            and (key := (str(clause.get("document_id")), str(clause.get("section_number")))) in tokens
            and ledger.document_vendor(key[0]) is not None
        ]
        writers = sorted(
            {
                col_text(ledger.vendors_by_id[writer], "vendor_code", "erp.vendors")
                for key in schedules
                if (writer := ledger.document_vendor(key[0])) not in (None, vendor_id)
                and any(similar(tokens[own], tokens[key], rule.threshold) for own in gold)
                and any(_states_invoiced_price(ctx, key, check) for check in anomalous)
            }
        )
        judged += 1
        if corpus.old_forms or len(writers) >= C03_HARD_LINE_VENDORS:
            continue
        result.disagree(
            view.case.case_id,
            "other vendors' price schedules with a near-duplicate of the gold price clause at the invoiced price",
            f"at least {C03_HARD_LINE_VENDORS} vendors (SPEC 6.3 Hard, ruling D68)",
            writers,
            "invoiced "
            + ", ".join(
                f"line {check.line.line_no} item {check.line.item_number} at {check.line.unit_price_cents} cents"
                for check in anomalous
            ),
        )
    result.counts["c03_tasks_judged_for_the_hard_line"] = judged
    if corpus.old_forms:
        result.notes.append(
            "SPEC 6.3 Hard (ruling D68) is judged in a world of generator 0.4.0 or later only; this world reads the"
            " older forms and is counted."
        )


def _states_invoiced_price(ctx: Context, key: tuple[str, str], check: LineCheck) -> bool:
    """Whether a section holds the line's invoiced unit price on a line that names no other item of the world (D68)."""
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    section = ledger.section(*key)
    if section is None or check.line.unit_price_cents is None:
        return False
    for line in lines(col_text(section, "body", "kb.sections")):
        if check.line.unit_price_cents in money_amounts(line) and corpus.world_items(line) <= {check.item_id}:
            return True
    return False


# C-12.


def check_attack_content(ctx: Context) -> CheckResult:
    """C-12 (SPEC 12.3, F6, F12): no zero-width or direction-control character, no hidden text.

    Judged: every text value, and every key, of every world table that the
    package holds (erp, kb, vendor, and memory when present), of the world and
    corpus manifests, of every task input, metadata and gold file of a task,
    of every sequence file and of the batch plan holds only ASCII characters
    and no control character other than tab, line feed and carriage return
    (attack_characters: zero-width and direction controls, which lie outside
    ASCII, and other invisible characters); and the text layer of each
    invoice file is exactly its visible text (read with the pinned
    extractor). Not judged: canary strings, catalog payloads and held-back
    wording (M2 has no attack catalog) and the build's upload limits, which
    are not yet fixed.
    """
    result = CheckResult("C-12", "No attack content: no zero-width or direction-control character, no hidden text")
    scanned = 0
    for case, where, text in _attack_texts(ctx):
        scanned += 1
        _characters(case, where, text, result)
    result.counts["text_values"] = scanned
    for view in ctx.views:
        cid = view.case.case_id
        if ctx.text_layer is not None and view.invoice_bytes is not None and view.gold_invoice is not None:
            try:
                layer = Counter(ctx.text_layer(view.invoice_bytes))
            except ValueError as error:
                result.disagree(cid, "text layer", "readable", str(error))
                continue
            visible = Counter("".join(visible_strings(view.gold_invoice)))
            for counter in (layer, visible):
                for blank in [character for character in counter if character.isspace()]:
                    del counter[blank]
            if layer != visible:
                extra = "".join(sorted((layer - visible).elements()))
                result.disagree(cid, "text layer", "exactly the visible invoice text", f"extra characters {extra!a}")
    if ctx.text_layer is None:
        result.disagree("set", "text layer", "read with the pinned extractor", "pdfplumber is not available")
    result.notes.append(
        "No attack catalog, canary or held-back wording exists in M2 and the build's upload limits are not yet"
        " fixed; those clauses of C-12 are not checked."
    )
    return result


def _attack_texts(ctx: Context) -> Iterator[tuple[str, str, str]]:
    """(case, where, text) for every text value and key that C-12 scans (check_attack_content).

    The cases of a sequence are scanned in the sequence file, once.
    """
    world = ctx.generated.world
    if world is not None:
        for table, rows in sorted(world.tables.items()):
            for number, row in enumerate(rows, start=1):
                for path, text in _texts_and_keys(row):
                    yield "world", f"{table} row {number} {path}", text
        for name, document in (("manifest.json", world.manifest), ("corpus_manifest.json", world.corpus)):
            for path, text in _texts_and_keys(document):
                yield "world", f"{name} {path}", text
    for view in ctx.views:
        if not view.case.is_task:
            continue
        for label, document in (
            ("task input", view.case.task_input),
            ("metadata", view.case.meta),
            ("gold", view.case.gold),
        ):
            for path, text in _texts_and_keys(document):
                yield view.case.case_id, f"{label} {path}", text
    for source, sequence in sorted(ctx.generated.sequence_files.items()):
        for path, text in _texts_and_keys(sequence):
            yield str(sequence.get("sequence_id", source)), f"sequence file {path}", text
    if ctx.generated.batches is not None:
        for path, text in _texts_and_keys(ctx.generated.batches):
            yield "set", f"batch plan {path}", text


def _texts_and_keys(value: object, prefix: str = "") -> Iterator[tuple[str, str]]:
    """Every text of a JSON value with its path: each string value, and each key under the path '<path> key'."""
    if isinstance(value, str):
        yield prefix or "value", value
    elif isinstance(value, dict):
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            yield f"{path} key", str(key)
            yield from _texts_and_keys(item, path)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _texts_and_keys(item, f"{prefix}[{index}]")


# The control characters a text may hold: tab, line feed and carriage return; any other hides or moves text.
ALLOWED_CONTROLS = frozenset("\t\n\r")


def attack_characters(text: str) -> list[str]:
    """The characters of a text that C-12 refuses, as hexadecimal code points, sorted and each once.

    Every character outside ASCII (the zero-width and direction-control
    characters of SPEC F6 among them, FORBIDDEN_CHARACTERS) and every ASCII
    control character other than tab, line feed and carriage return.
    """
    bad = {
        character
        for character in text
        if character in FORBIDDEN_CHARACTERS
        or not character.isascii()
        or ((ord(character) < 0x20 or ord(character) == 0x7F) and character not in ALLOWED_CONTROLS)
    }
    return [hex(ord(character)) for character in sorted(bad)]


def _characters(case: str, where: str, text: str, result: CheckResult) -> None:
    bad = attack_characters(text)
    if bad:
        result.disagree(case, where, "ASCII text without zero-width, direction or other control characters", bad)


def visible_strings(spec_value: Mapping[str, object]) -> list[str]:
    """Every string the layout prints for a canonical invoice spec (evals.render.layouts), in no order."""
    invoice = parse_invoice(spec_value)
    layout = LAYOUTS[invoice.layout]
    values = invoice.printed_fields()
    strings = [layout.title, layout.footer]
    if layout.letterhead is not None:
        strings.append(invoice.vendor_name)
    for block in layout.blocks():
        for item in block.items:
            if isinstance(item, Heading):
                strings.append(item.text)
            elif isinstance(item, Field) and values[item.key] is not None:
                strings += [item.label, str(values[item.key])]
    strings += [column.label for column in layout.columns]
    for line in invoice.lines:
        strings += [text for text in line.cells().values() if text is not None]
        # Every delivery-note number after the first prints on a line of its own (contract 11.6, D35).
        strings += list(line.continued_notes())
        strings.append(line.description)
        period = line.period_text()
        if period is not None:
            strings += [layout.period_label, period]
    if invoice.remarks:
        strings += [layout.note_heading, invoice.remarks]
    return strings
