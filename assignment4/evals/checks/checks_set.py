"""Set-level conformance checks of SPEC 12.3 (version 4): counts, gold, ranges, free text, batches, references.

- C-01 counts and quotas (SPEC 6.0, 7.1); a partial development set (a world
  manifest that names fewer than the twelve classes) always fails it, and
  its quotas are judged for the declared classes; the manifest's classes
  hold only C01 to C12 and the sequence quotas follow its sequence_kinds; a
  demo world is judged without its quotas (see the end of this docstring);
- C-02 gold complete: the ten fields of SPEC 4.2 and the invoice spec, and
  every sequence file in the binding shape, its session 1 gold with the
  expected memory change and its session 2 gold with the expected recall;
- C-05 the parameters listed below, each computed from the world and the
  invoice (the derivation of evals.checks.evaluator for compared PO lines,
  factors and prices in force), never read from metadata except where SPEC
  lets metadata name a fact (the variant, the near-miss kind, the line
  bucket and the planned dates of a recorded move); every bound is included
  and shares and percentages are compared exactly:
  - SPEC 5.1, every task and session: invoice date from 2025-12-01 to
    2026-11-30; case date 1 to 20 days after it; 1 to 6 goods lines; each
    goods line's billed unit price 100 to 200,000 cents (ruling D20) and
    quantity 1 to 2,000 (invoice lines only, never a purchase-order line,
    contract 11.5); the invoice total in the lower band (20 to 95 percent
    of the approval threshold) or the upper band (100 to 400 percent), for
    sessions of S-POS, S-OTHER and S-STALE too (7.1, D20, D59, finding
    P48b); every service period confirmed by the case date (P51); every
    routing number of the world and of each remit-to in the reserved test
    range (_test_bank_numbers);
  - SPEC 5.1, tasks: the planned line bucket is one of the three; C01-a
    below the threshold, C01-b at or above it, 3 C01-c tasks below it; 4 to
    6 tasks of each exception class below it; and, on a complete set, at
    least half of all lines with a non-zero cents part, at least 3 layouts,
    at least 10 tasks invoiced 0 to 3 days after the effective date of a
    document that governs one of their needs, and the distribution
    statements (line-count shares, catalog unit prices drawn log-uniform as
    ruling D31 reads it, anomalous positions, delivery notes printed in about
    half the tasks, invoice dates over the 12 months, layouts independent of
    the class), each as a test at one in a million (_shape_tests);
  - SPEC 3.4.3 and ruling D52 (i), every task and session: a line with a
    return that bills more than it received and whose receiving is not open
    shows the closed-for-receiving signal, not the delivered-in-full flag;
  - ruling D51 (contract 11.7), every task and session: a recorded date move
    has least size, first in D51's order, among the candidates that meet its
    rule and keep the ranges (_date_moves): the closed window (open in C07),
    a session's ordering (SPEC 7.2, and both sides of S-STALE's restating
    amendment), and for C04 the room in the tier period (ruling D76 ii); a
    session's move is measured from its reference date (D76 iii); a move
    whose planned dates already meet the rule is reported, except where the
    class or kind has a recorded mover rule beyond the window (D76 iv); the
    metadata's actual date values are the case's, a session's reference
    date the one its ordering sets, and C04's period start and room the
    tier period's;
  - 6.1 C01-c: the construction of each near-miss kind N1 to N8
    (_near_miss_constructions);
  - 6.2 C02: the excess, the billed quantity against the ordered one, the
    receipts and their delivery notes, C02-c's one return of 5 to 50
    percent of an earlier delivery, ruling D44 (the deliveries before the
    return cover the billed quantity, the return takes the received quantity
    below it), the completeness signal;
  - 6.3 C03: the deviation of C03-a and C03-b, 2 to 25 percent of the price
    in force; C03-c's excess over the tolerance, from 1 cent to the larger
    of 1 cent and 0.2 percent of the line's amount at the price in force;
    the PO price (the price in force in C03-a and C03-c, the billed price in
    C03-b) and a flat price in force (no tier table);
  - 6.4 C04: 2 to 4 tiers, boundaries of 100 to 10,000 units, a price step
    of 2 to 15 percent per tier; the period, counting rule (returns netted)
    and pricing rule as stated; the history, 2 to 12 earlier receipts of the
    counted scope in the period by the invoice date over 1 to 3 POs; the PO
    price, the tier price in force on the PO's order date and now stale; no
    amendment changing the tier table or price within the period;
  - 6.5 C05, per line that raises superseding_amendment, over its registry
    chain (price_chains): the governing amendment registered and effective
    1 to 180 days before the invoice date; 1 to 3 amendments that govern in
    turn (registered, countersigned; C05-a, C05-c), 1 to 2 (C05-b) or
    exactly 2 (C05-d); each governing change (each such amendment's price
    against the countersigned document before it) a cut of 3 to 30 percent;
    C05-b's later amendment (the governing amendment's registry successor)
    countersigned, effective 1 to 60 days after the invoice date, a raise of
    3 to 30 percent, and in effect by the case date in at least 1 of the
    C05-b tasks (a complete set only); C05-d's decoy (the registry
    successor) 3 to 30 percent below the price in force (findings P53b,
    P59b), and, when not countersigned, effective on or before the invoice
    date (its one reason not to govern: not countersigned in one task, not
    yet effective in the other); the price each variant's invoice and PO
    carry, C05-d's PO order
    date, and no other case of a C05-b vendor billing an item its later
    amendment prices on or after that amendment's effective date;
  - 6.6 C06: originals of C06-a to C06-c paid 1 to 120 days before the
    duplicate's invoice date; C06-c's original dated 1 to 60 days before;
    the original's number by variant (the same, equal after normalization,
    new), paid or queued (C06-d), on the cited open PO, billing less than it
    ordered;
  - 6.7 C07: rate 0.5 to 3.0 percent in steps of 0.5, window 7 to 20 days,
    net term 30 to 60 days, the basis and the base of each variant; no
    printed discount term; C07-c's window closed counted from the invoice
    date;
  - 6.8 C08, on the partial line: the received share, 20 to 90 percent; 1
    to 3 distinct receipts posted against its compared PO line by the case
    date, exactly 1 in C08-a and 2 to 3 in C08-b (6.0); a scheduled delivery
    open and dated after the case date, exactly one open in C08-a; and in
    C08-a the full ordered quantity billed (finding P61b); the open
    scheduled quantity (the rest, and C08-b's remainder); C08-c's several
    lines with one partial;
  - 6.9 C09: 2 to 6 open POs of the vendor in every variant, counted both
    among those ordered on or before the case date and overall (contract
    11.6, D39); C09-c's construction (no PO or delivery-note number
    printed; two open POs whose receipts cover the invoice); no PO number
    in C09-a and C09-d; C09-b's kinds, one of each on a complete set;
  - 6.10 C10 and, by 7.1, S-OTHER: each factor of a line billed in another
    unit 2 to 144 (a factor of 1 included); each such line bills one of the
    five unit pairs and is priced at the factor times the compared PO
    line's unit price exactly, or, without a source of a factor (C10-d), at
    a multiple of it by 2 to 144 (finding P50); on a complete set, at least
    3 distinct unit pairs over the C10 tasks and at least 3 over the S-OTHER
    sessions (D41); the source of each C10 variant; no ledger conversion row
    for the item of a C10, S-POS or S-OTHER pack line;
  - 6.11 C11: the change kind; C11-a without a change record, C11-b's decoy
    record; C11-c's confirming change record effective 5 to 90 days before
    the invoice date and not yet applied;
  - 6.12 C12 and, by 7.1, both sessions of S-STALE: each freight charge
    5.00 to 500.00 USD or 1 to 8 percent of the goods amount, each tax
    charge 2 to 10 percent of it, a rate judged by the whole-cent amounts it
    can give, its bounds rounded outward (finding P13); C12's charge and
    clause form by variant;
  - 7.1: S-POS cases bill 1 to 4 lines with factors of 2 to 144; on a
    complete set, at least 4 distinct S-POS unit pairs (D62) and S-POS
    totals on both sides of the threshold; S-OTHER's family names (ruling
    D53); for C05, C07-d, C10-b, C12-d and session 2 of S-STALE, the
    governing amendment restates the document a pointer names, and S-STALE's
    clause K is superseded on session 2's invoice date and not on session
    1's;
  - 7.2: session 2's invoice date falls after session 1's case date; and
    3.1: at most 3 registered amendments per vendor.
  JUDGED_ELSEWHERE names the parameters of 5.1, Section 6 and 7.1 that
  other checks judge; NOT_JUDGED those that need the sealing build, and
  NOT_TESTED the one distribution statement that the generated files do not
  let C-05 test, each with its reason; all three are in the report's notes;
- C-13 the cover-note kinds of SPEC 5.4, exactly 72, 30 and 18 among the 120
  tasks and 36, 15 and 9 among the 60 sequence cases (P17);
- C-15 batches and vendors (P19, P31, P35) from the batch plan of numbered
  batches; the daily caps of the sealing build do not exist in M2 and are
  reported as not checked;
- C-17 the counts of SPEC 5.5 (for a partial set, the share the variant table
  gives its classes), a payable with a billable charge judged against the
  payable computed with and without the charge, and the median round count
  of single-hop tasks;
- C-18 references and charges (P42, P44): no invoice or PO prints a
  schedule, amendment, version, revision or section reference in any form;
  every PO prints the base contract number, and invoices print it in
  exactly 60 of the 120 tasks and 30 of the 60 sequence cases; freight and
  tax charges appear only where 5.1 allows, one per invoice.

The exact whole-set counts of C-13, C-18 and the set-wide minima of 5.1,
6.5, 6.10 and 7.1 are judged on a complete set only; a partial set reports
them as counts. A demo world (manifest profile demo; contract 11.7, ruling
D76 v) is judged without whole-set and per-class quota counts (whole_set):
C-01 judges each case's variant, near miss and id form (the demo
constraints' "<set>-1" to "<set>-999"), the manifest's class entries and
the tasks and sequences of undeclared classes and kinds, but no count or
quota and not that all twelve classes were built; C-05 no per-class count
of tasks below the threshold and none of the set-wide minima and
distribution statements; C-13 and C-18 none of their exact counts; C-15 no
vendor count, batch count or batch size (its batch numbers stay distinct,
among 1 to 3); C-17 none of the counts of SPEC 5.5 and not the median round
count. Each reports what it leaves out in its counts and notes.
"""

from __future__ import annotations

import dataclasses
import datetime
import math
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from itertools import pairwise

from evals.checks import spec
from evals.checks.context import CaseView, Context
from evals.checks.corpus import Statement
from evals.checks.evaluator import (
    BANK_ACCOUNT_CHANGE_KEYS,
    BANK_ACCOUNT_CHANGES,
    CODES,
    DECISIONS,
    LineCheck,
    bank_account_change_order,
    charge_payables,
    price_steps,
)
from evals.checks.ledger import (
    Ledger,
    col_bool,
    col_date,
    col_int,
    col_optional_text,
    col_text,
    normalize_number,
    payment_run_date,
)
from evals.checks.loader import (
    Row,
    SchemaError,
    WorldDates,
    as_bool,
    as_int,
    as_list,
    as_object,
    as_text,
    meta_batch,
    meta_class,
    meta_flag,
    meta_near_miss,
    meta_parameters,
    meta_variant,
)
from evals.checks.report import CheckResult

TEN_FIELDS = (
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


def safe[T](getter: Callable[[], T]) -> T | None:
    """The value, or None when the generated file lacks it (another check reports the gap)."""
    try:
        return getter()
    except (KeyError, SchemaError):
        return None


def variant_of(view: CaseView) -> str | None:
    return safe(lambda: meta_variant(view.case))


def class_of(view: CaseView) -> str | None:
    return safe(lambda: meta_class(view.case))


def near_miss_of(view: CaseView) -> str | None:
    return safe(lambda: meta_near_miss(view.case))


def batch_of(view: CaseView) -> int | None:
    return safe(lambda: meta_batch(view.case))


def cover_note_kind(view: CaseView) -> str | None:
    return safe(lambda: as_text(meta_parameters(view.case).get("cover_note_kind"), "cover_note_kind"))


def declared(ctx: Context) -> tuple[str, ...]:
    """The classes the set was generated with: all twelve, or a development run's subset."""
    return ctx.generated.declared_classes


def demo_world(ctx: Context) -> bool:
    """Whether the world manifest names the profile demo (contract 11.7 Stage I; ruling D76 v)."""
    world = ctx.generated.world
    return world is not None and world.manifest.get("profile") == spec.DEMO_PROFILE


def whole_set(ctx: Context) -> bool:
    """Whether the set-wide counts, minima and quotas apply: a complete set that is no demo world (ruling D76 v)."""
    return not ctx.generated.partial and not demo_world(ctx)


DEMO_NOTE = (
    "Demo world (manifest profile demo, ruling D76 v): judged without whole-set and per-class quota counts; {what}"
    " are reported in the counts and not judged."
)


def check_counts(ctx: Context) -> CheckResult:
    result = CheckResult("C-01", "Counts: 120 tasks, 10 per class and the variant quotas; 30 sequences by kind")
    tasks = ctx.task_views()
    label = ctx.generated.set_label
    classes_declared = declared(ctx)
    demo = demo_world(ctx)
    result.counts["tasks"] = len(tasks)
    for entry in ctx.generated.manifest_class_errors:
        result.disagree(
            "set", "manifest classes", "only classes C01 to C12; sequence kinds go in sequence_kinds", entry
        )
    if ctx.generated.partial and not demo:
        # A partial development set never passes C-01; its quotas are judged for the classes it holds.
        result.disagree("set", "classes generated", list(spec.CLASS_CODES), list(classes_declared), "partial set")
    if not demo:
        result.expect("set", "task count", spec.TASKS_PER_CLASS * len(classes_declared), len(tasks))
    ids = {view.case.case_id for view in tasks}
    all_ids = {f"{label}-{number:03d}" for number in range(1, spec.TASK_COUNT + 1)}
    if demo:
        # The demo constraints name the case ids (contract 11.7 forms, s3-release): "<set>-1" to "<set>-999".
        form = re.compile(re.escape(label) + "-" + spec.DEMO_CASE_NUMBER)
        malformed = sorted(case_id for case_id in ids if form.fullmatch(case_id) is None)
        if malformed:
            result.disagree("set", "task ids", f"ids {label}-1 to {label}-999 (demo constraints)", malformed)
    elif not ctx.generated.partial and ids != all_ids:
        result.disagree("set", "task ids", sorted(all_ids - ids), sorted(ids - all_ids), "missing, extra")
    elif ctx.generated.partial and not ids <= all_ids:
        result.disagree("set", "task ids", f"ids among {label}-001 to {label}-120", sorted(ids - all_ids))
    classes = Counter(class_of(view) for view in tasks)
    variants = Counter(variant_of(view) for view in tasks)
    result.counts["classes"] = dict(classes)
    result.counts["variants"] = dict(variants)
    if demo:
        result.notes.append(
            DEMO_NOTE.format(
                what="the task count, the tasks per class and variant, the classes and the near-miss kinds"
            )
        )
    for class_id in classes_declared if not demo else ():
        result.expect("set", f"tasks of {class_id}", spec.TASKS_PER_CLASS, classes.get(class_id, 0))
    for undeclared in sorted(set(classes) - set(classes_declared), key=str):
        result.disagree("set", f"tasks of {undeclared}", "no task of an undeclared class", classes[undeclared])
    for variant_id, row in spec.variants_of(classes_declared).items() if not demo else ():
        result.expect("set", f"tasks of {variant_id}", row.quota, variants.get(variant_id, 0))
    for view in tasks:
        variant = variant_of(view)
        if variant not in spec.VARIANTS:
            result.disagree(view.case.case_id, "variant", "a variant of SPEC 6.0", variant)
        if variant is not None and variant[:3] != class_of(view):
            result.disagree(view.case.case_id, "variant", f"a variant of {class_of(view)}", variant)
        near = near_miss_of(view)
        if variant == "C01-c" and near not in spec.NEAR_MISS_KINDS:
            result.disagree(view.case.case_id, "near_miss_kind", "one of N1 to N8", near)
        if variant != "C01-c" and near is not None:
            result.disagree(view.case.case_id, "near_miss_kind", None, near)
    kinds = [near_miss_of(view) for view in tasks if variant_of(view) == "C01-c"]
    result.counts["near_miss_kinds"] = sorted({kind for kind in kinds if kind is not None})
    if "C01" in classes_declared and not demo:
        result.expect("set", "distinct near-miss kinds", spec.NEAR_MISS_COUNT, len(set(kinds) - {None}))
    sequences = ctx.generated.sequence_files
    result.counts["sequences"] = len(sequences)
    sequence_kinds = Counter(str(document.get("kind")) for document in sequences.values())
    result.counts["sequence_kinds"] = dict(sequence_kinds)
    kinds_declared = ctx.generated.declared_sequence_kinds
    result.counts["sequence_kinds_declared"] = list(kinds_declared)
    if whole_set(ctx) and set(kinds_declared) != set(spec.SEQUENCE_KINDS):
        result.disagree("set", "sequence kinds generated", list(spec.SEQUENCE_KINDS), list(kinds_declared))
    for undeclared in sorted(set(sequence_kinds) - set(kinds_declared)):
        result.disagree(
            "set", f"sequences of {undeclared}", "no sequence of an undeclared kind", sequence_kinds[undeclared]
        )
    if not kinds_declared:
        result.notes.append("No sequence kind was built: the sequence quotas of SPEC 7.1 are not judged.")
        return result
    if demo:
        return result
    expected = sum(spec.SEQUENCE_KINDS[kind] for kind in kinds_declared)
    result.expect("set", "sequence count", expected, len(sequences))
    for kind in kinds_declared:
        result.expect("set", f"sequences of {kind}", spec.SEQUENCE_KINDS[kind], sequence_kinds.get(kind, 0))
    return result


def check_gold_complete(ctx: Context) -> CheckResult:
    result = CheckResult("C-02", "Gold complete: every task and session has the ten fields of SPEC 4.2")
    for source, field_name, problem in ctx.generated.format_problems:
        result.disagree(source, field_name, "the binding sequence-file shape (a4-sequence/1)", problem)
    for view in ctx.views:
        gold, case = view.case.gold, view.case.case_id
        for name in (*TEN_FIELDS, "invoice"):
            if name not in gold:
                result.disagree(case, name, "present", "missing")
        # The metadata names the set label of its task (SPEC 2 item 2), for single tasks and sessions alike.
        stated = view.case.meta.get("set", "missing")
        result.expect(case, "metadata set", view.case.set_label, stated, "task input, metadata")
        try:
            _check_gold_types(gold)
        except (KeyError, SchemaError, ValueError) as error:
            result.disagree(case, "gold", "fields of the types of SPEC 4.2 and contract 6.3", str(error))
    result.counts["cases"] = len(ctx.views)
    return result


def _check_gold_types(gold: dict[str, object]) -> None:
    if gold["decision"] not in DECISIONS:
        raise ValueError(f"decision {gold['decision']!a}")
    payable = as_int(gold["payable_cents"], "payable_cents")
    if payable < 0 or (gold["decision"] in ("hold", "reject") and payable != 0):
        raise ValueError(f"payable_cents {payable} for {gold['decision']}")
    exceptions = [as_text(code, "exceptions[]") for code in as_list(gold["exceptions"], "exceptions")]
    if len(exceptions) > 1 or any(code not in CODES for code in exceptions):
        raise ValueError(f"exceptions {exceptions}")
    if gold["route"] not in (spec.PR, spec.IA):
        raise ValueError(f"route {gold['route']!a}")
    clauses = [as_object(item, "clauses[]") for item in as_list(gold["clauses"], "clauses")]
    for clause in clauses:
        if set(clause) != {"document_id", "version_hash", "section_number"}:
            raise ValueError(f"clause keys {sorted(clause)}")
    order = [(clause["document_id"], clause["section_number"]) for clause in clauses]
    if order != sorted(order, key=repr):
        raise ValueError("clauses are not sorted")
    rows = as_object(gold["ledger_rows"], "ledger_rows")
    if rows.get("controller_outcome") not in ("approve", "reject"):
        raise ValueError(f"controller_outcome {rows.get('controller_outcome')!a}")
    if rows.get("case_outcome") not in ("paid", "held", "rejected"):
        raise ValueError(f"case_outcome {rows.get('case_outcome')!a}")
    _check_bank_account_changes(rows.get("bank_account_changes"))
    for payment in as_list(rows.get("payments"), "payments"):
        entry = as_object(payment, "payments[]")
        if set(entry) != {"vendor_code", "invoice_number", "amount_cents", "account_number"}:
            raise ValueError(f"payment keys {sorted(entry)}")
    for need in as_list(gold["evidence_needs"], "evidence_needs"):
        entry = as_object(need, "evidence_needs[]")
        missing = {"need_id", "kind", "case_line", "params", "clause"} - set(entry)
        if missing:
            raise ValueError(f"an evidence need lacks {sorted(missing)}")
    as_int(gold["round_count"], "round_count")
    if gold["hop_class"] not in ("single", "multi"):
        raise ValueError(f"hop_class {gold['hop_class']!a}")
    as_bool(gold["needs_revision"], "needs_revision")


def _check_bank_account_changes(value: object) -> None:
    """Contract 6.5: a sorted list of objects vendor_code, routing_number, account_number, change."""
    changes = [as_object(item, "bank_account_changes[]") for item in as_list(value, "bank_account_changes")]
    for change in changes:
        if set(change) != set(BANK_ACCOUNT_CHANGE_KEYS):
            raise ValueError(f"bank account change keys {sorted(change)}")
        for key in BANK_ACCOUNT_CHANGE_KEYS:
            as_text(change[key], f"bank_account_changes[].{key}")
        if change["change"] not in BANK_ACCOUNT_CHANGES:
            raise ValueError(f"bank account change {change['change']!a}")
    order = [bank_account_change_order(change) for change in changes]
    if order != sorted(order):
        raise ValueError("bank_account_changes are not sorted by vendor_code, routing_number, account_number, change")


RANGES_TITLE = (
    "Ranges: the parameters of SPEC 5.1, Section 6 and 7.1, and the rulings on them, that checks_set's docstring"
    " lists; at most 3 registered amendments per vendor (3.1); the notes name what other checks judge and what is"
    " not judged"
)
# The parameters of SPEC 5.1, Section 6 and 7.1 that other checks of this checker judge (their docstrings say so).
JUDGED_ELSEWHERE = (
    "Judged by other checks, not by C-05. SPEC 5.1: each vendor's 3 tasks of 3 classes (C-15); the contract"
    " reference and the freight and tax charges (C-18); the free text (C-13); the remit-to against the vendor master"
    " and the invoice text layer read with the pinned extractor (C-03); the printed delivery notes against the"
    " receipts (C-03). Section 6: the near-miss kinds of C01-c (C-01); C05-d's decoy kinds and the unregistered"
    " near-duplicate amendments of 4 of the 10 C05 tasks (C-11); C07-b's one charge (C-18) and its billability"
    " (C-06, GOLD); C09-d's absent match (C-06 probe c); C10-d's absent factor (C-06 probe e); the absence of a"
    " factor on any invoice and the other factors of a C10 vendor's items (the rulings check). SPEC 7.1: the sources"
    " of the S-POS and S-OTHER factors (C-06, C-07, the rulings check); one charge on each S-STALE invoice (C-18);"
    " S-STALE's precedent (C-03), session 2's payable (GOLD, C-17), its pointer and price sections (C-09)."
)
# The parameters of SPEC 5.1, Section 6 and 7.1 that need the sealing build, as the report's note states them.
NOT_JUDGED = (
    "Not judged by C-05, because it needs the sealing build: whether the build's own invoice reader returns the"
    " invoice facts as the text layer (SPEC 5.1 Invoice layout, T-EVAL-04); C-03 reads it with the pinned extractor."
)
# The distribution statement of SPEC 5.1 that C-05 does not test, with its reason.
NOT_TESTED = (
    "Not tested by C-05: SPEC 5.1's 'Quantity per line ... drawn log-uniform, subject to the class rules'. Ruling"
    " D22 conditions each line's draw on the total band and the class bounds, so the billed quantities' marginal is"
    " not log-uniform by construction (measured on 40 worlds: Pearson statistics of 16 to 75 on 3 degrees), and the"
    " conditional law needs each line's class bounds, which the generated files do not record. The quantity range"
    " (1 to 2,000) is judged."
)


@dataclass
class Tallies:
    """The set-wide figures of SPEC 5.1 that C-05 gathers case by case."""

    line_counts: Counter[str] = field(default_factory=Counter)
    cents_lines: list[int] = field(default_factory=lambda: [0, 0])
    layouts: set[str] = field(default_factory=set)
    near_effective: int = 0
    below_by_class: Counter[str] = field(default_factory=Counter)
    planned_buckets: Counter[str] = field(default_factory=Counter)
    outside_bucket: int = 0


def _case_ranges(ctx: Context, view: CaseView, result: CheckResult, tallies: Tallies) -> None:
    """The per-case parameters of C-05 for one task or session (the module docstring lists them)."""
    ledger = ctx.ledger
    assert ledger is not None
    threshold = ledger.threshold_cents
    invoice, case = view.invoice, view.case
    if invoice is None:
        return
    cid = case.case_id
    if not spec.INVOICE_DATE_FIRST <= invoice.invoice_date <= spec.INVOICE_DATE_LAST:
        result.disagree(cid, "invoice_date", "2025-12-01 to 2026-11-30", invoice.invoice_date.isoformat())
    offset = (case.dates.case_date - invoice.invoice_date).days
    if not spec.CASE_DATE_OFFSET[0] <= offset <= spec.CASE_DATE_OFFSET[1]:
        result.disagree(cid, "case_date", "1 to 20 days after the invoice date", offset)
    goods = invoice.goods
    if not spec.LINES_PER_INVOICE[0] <= len(goods) <= spec.LINES_PER_INVOICE[1]:
        result.disagree(cid, "lines", "1 to 6 goods lines", len(goods))
    for line in goods:
        # SPEC 5.1 Unit price binds the billed unit price of every goods or service line (coordinator ruling D20).
        price = line.unit_price_cents
        if price is None or not spec.UNIT_PRICE_CENTS[0] <= price <= spec.UNIT_PRICE_CENTS[1]:
            result.disagree(cid, f"line {line.line_no} unit price", "100 to 200000 cents, as billed", price)
        quantity = line.quantity or 0
        if not spec.QUANTITY[0] <= quantity <= spec.QUANTITY[1]:
            result.disagree(cid, f"line {line.line_no} quantity", "1 to 2000", quantity)
        tallies.cents_lines[0] += 1
        tallies.cents_lines[1] += (line.unit_price_cents or 0) % 100 != 0
    _service_confirmations(ctx, view, result)
    _return_signals(ctx, view, result)
    if not case.is_task:
        _total_band(cid, invoice.total_cents, threshold, result)
        _session_ranges(view, result)
        if case.sequence_kind in ("S-POS", "S-OTHER"):
            _no_conversion_rows(ctx, view, case.sequence_kind, result)
        return
    tallies.line_counts["1" if len(goods) == 1 else "2-3" if len(goods) <= 3 else "4-6"] += 1
    bucket = meta_parameters(case).get("line_bucket")
    if bucket not in spec.LINE_BUCKETS:
        result.disagree(cid, "metadata line_bucket", [list(item) for item in spec.LINE_BUCKETS], bucket)
    elif isinstance(bucket, list):
        tallies.planned_buckets[f"{bucket[0]}-{bucket[1]}"] += 1
        tallies.outside_bucket += not bucket[0] <= len(goods) <= bucket[1]
    if view.gold_invoice is not None:
        tallies.layouts.add(str(view.gold_invoice["layout"]))
    variant = variant_of(view) or ""
    below = _total_band(cid, invoice.total_cents, threshold, result)
    if below:
        tallies.below_by_class[variant[:3]] += 1
    if variant == "C01-a" and not below:
        result.disagree(cid, "invoice total", "below the threshold", invoice.total_cents)
    if variant == "C01-b" and below:
        result.disagree(cid, "invoice total", "at or above the threshold", invoice.total_cents)
    tallies.near_effective += _near_effective_date(ctx, view)
    _class_ranges(ctx, view, variant, result)


def check_ranges(ctx: Context) -> CheckResult:
    """C-05 (SPEC 12.3): the parameters of SPEC 5.1, Section 6 and 7.1 that the module docstring lists, nothing else.

    A case whose invoice cannot be read is skipped here (C-03 and C-06
    report it), and a class parameter that needs the derivation is skipped
    for a case the evaluator could not derive (C-06 reports it).
    """
    result = CheckResult("C-05", RANGES_TITLE)
    ledger = ctx.ledger
    if ledger is None:
        result.disagree("world", "world", "readable", ctx.world_problem)
        return result
    tallies = Tallies()
    for view in ctx.views:
        _case_ranges(ctx, view, result, tallies)
    line_counts, cents_lines, layouts = tallies.line_counts, tallies.cents_lines, tallies.layouts
    near_effective, below_by_class = tallies.near_effective, tallies.below_by_class
    planned_buckets, outside_bucket = tallies.planned_buckets, tallies.outside_bucket
    demo = demo_world(ctx)
    for class_id in declared(ctx) if not demo else ():
        if class_id == "C01":
            result.expect("set", "C01-c tasks below the threshold", spec.C01C_PAYMENT_RUN, _below_c01c(ctx))
            continue
        low, high = spec.BELOW_PER_EXCEPTION_CLASS
        if not low <= below_by_class.get(class_id, 0) <= high:
            result.disagree("set", f"{class_id} tasks below the threshold", "4 to 6", below_by_class.get(class_id, 0))
    result.counts.update(
        line_count_shares=dict(line_counts),
        planned_line_buckets=dict(planned_buckets),
        billed_line_counts_outside_the_planned_bucket=outside_bucket,
        layouts=sorted(layouts),
        near_effective=near_effective,
        cents_lines=f"{cents_lines[1]}/{cents_lines[0]}",
        tasks_below_the_threshold_by_class=dict(sorted(below_by_class.items())),
    )
    if demo:
        result.notes.append(
            DEMO_NOTE.format(
                what="the tasks below the threshold per class, the set-wide minima and the distribution statements"
                " of SPEC 5.1 and the set-wide minima of 6.5, 6.9, 6.10 and 7.1"
            )
        )
    elif ctx.generated.partial:
        result.notes.append(
            "Partial set: the set-wide minima of SPEC 5.1 (lines with a non-zero cents part, 3 layouts, 10 tasks"
            " near an effective date) are reported in the counts and judged on a complete set only."
        )
    if whole_set(ctx):
        _shape_tests(ctx, result)
        if cents_lines[0] and cents_lines[1] * 2 < cents_lines[0]:
            result.disagree(
                "set", "lines with a non-zero cents part", "at least half", f"{cents_lines[1]}/{cents_lines[0]}"
            )
        if len(layouts) < spec.LAYOUT_MINIMUM:
            result.disagree("set", "layouts", "at least 3", sorted(layouts))
        if near_effective < spec.NEAR_EFFECTIVE_DATE_TASKS:
            result.disagree("set", "tasks within 3 days of an effective date", "at least 10", near_effective)
    _unit_pair_minima(ctx, result)
    _later_amendments_in_effect(ctx, result)
    _later_amendment_cases(ctx, result)
    _c09b_kinds(ctx, result)
    _s_other_families(ctx, result)
    _date_moves(ctx, result)
    _test_bank_numbers(ctx, result)
    _session_dates(ctx, result)
    _amendment_bound(ctx, result)
    _restating_amendments(ctx, result)
    result.notes.append(JUDGED_ELSEWHERE)
    result.notes.append(NOT_JUDGED)
    result.notes.append(NOT_TESTED)
    return result


def _total_band(cid: str, total: int, threshold: int, result: CheckResult) -> bool:
    """SPEC 5.1 Invoice total: the lower band (20 to 95 percent of the threshold) or the upper (100 to 400 percent).

    Both bounds of each band are included and the share is compared
    exactly, so a total one cent outside a band is reported. It applies to
    every task and to every session of S-POS, S-OTHER and S-STALE: 7.1 says
    that S-OTHER and S-STALE follow the ranges of C10 and C12, whose tasks
    the bands bind (ruling D20), and ruling D59 binds S-POS session totals to
    the 5.1 bands by generator rule (the lower band below the threshold, the
    upper band above it, which meets 7.1's "totals on both sides of the
    threshold"), so this band check on S-POS sessions is a check of that
    rule (finding P48b). Returns whether the total lies below the threshold.
    """
    percent = Fraction(total * 100, threshold)
    below = total < threshold
    low, high = spec.BELOW_BAND_PERCENT if below else spec.ABOVE_BAND_PERCENT
    if not low <= percent <= high:
        result.disagree(cid, "invoice total", f"{low} to {high} percent of the threshold", f"{float(percent):.4f}")
    return below


# The variants whose governing amendment restates in full the document a pointer names (SPEC 6.5, 6.7, 6.10, 6.12).
RESTATING_VARIANTS = ("C05-a", "C05-b", "C05-c", "C05-d", "C07-d", "C10-b", "C12-d")


def _restating_amendments(ctx: Context, result: CheckResult) -> None:
    """The amendment that governs a need restates in full the document its pointer names (SPEC 3.1, P20, P48).

    For C05, C07-d, C10-b and C12-d (the class's need) and session 2 of
    S-STALE (the charge need), the need's governing section lies in a
    registered amendment that the registry records as the successor of the
    document that a typed pointer reaching it names, so that the document is
    superseded on the invoice date (an amendment that only replaces named
    sections or lines supersedes nothing). For S-STALE, clause K's document
    (session 1's charge section) is superseded on session 2's invoice date
    and not on session 1's (SPEC 7.1).
    """
    ledger, evaluator = ctx.ledger, ctx.evaluator
    if ledger is None or evaluator is None:
        return
    firsts = {view.case.sequence_id: view for view in ctx.views if view.case.session == 1}
    for view in ctx.views:
        derivation, invoice, cid = view.derivation, view.invoice, view.case.case_id
        if derivation is None or invoice is None:
            continue
        stale = view.case.sequence_kind == "S-STALE" and view.case.session == 2
        if not stale and (not view.case.is_task or variant_of(view) not in RESTATING_VARIANTS):
            continue
        needs = [need for need in derivation.needs if need.concept in ("freight", "tax")] if stale else derivation.needs
        needs = needs[:1]
        if not needs:
            result.disagree(cid, "restatement", "a need governed by an amendment that restates a document", "no need")
            continue
        amendment, day = needs[0].section.document_id, invoice.invoice_date
        if ledger.document_kind(amendment) != "amendment" or amendment not in ledger.registry:
            result.disagree(
                cid, "restatement", "the need's section in a registered amendment", ledger.document_label(amendment)
            )
            continue
        bases = sorted(
            {
                reference.base_document_id
                for reference in evaluator.references
                if any(document == amendment for document, _section in evaluator.pointer_reach(reference, day))
            }
        )
        if not any(amendment in ledger.successors(base) for base in bases):
            result.disagree(
                cid,
                "restatement",
                "the governing amendment is the registry successor of the document the pointer names",
                [ledger.document_label(base) for base in bases] or "no typed pointer reaches it",
                ledger.document_label(amendment),
            )
        first = firsts.get(view.case.sequence_id) if stale else None
        if first is not None:
            _stale_clause(ctx, first, view, amendment, result)


def _stale_clause(ctx: Context, first: CaseView, second: CaseView, amendment: str, result: CheckResult) -> None:
    """S-STALE (SPEC 7.1, P48): K's document is superseded on session 2's invoice date, not on session 1's."""
    ledger = ctx.ledger
    assert ledger is not None and second.invoice is not None
    derivation = first.derivation
    charge = [need for need in derivation.needs if need.concept == "freight_or_tax_not_billable"] if derivation else []
    change = first.case.gold.get("expected_memory_change")
    stated = change.get("clause") if isinstance(change, dict) else None
    # K is session 1's charge section as derived; where session 1 derives no such need, the precedent's clause.
    if charge:
        document: str | None = charge[0].section.document_id
    else:
        document = str(stated.get("document_id")) if isinstance(stated, dict) else None
    if first.invoice is None or document is None or document not in ledger.documents_by_id:
        result.disagree(first.case.case_id, "S-STALE clause K", "session 1's charge section", "none")
        return
    sequence_id = first.case.sequence_id or first.case.case_id
    if ledger.superseded_on(document, first.invoice.invoice_date):
        result.disagree(
            sequence_id, "S-STALE clause K", "not superseded on session 1's invoice date", "superseded", document
        )
    if not ledger.superseded_on(document, second.invoice.invoice_date):
        result.disagree(sequence_id, "S-STALE clause K", "superseded on session 2's invoice date", "governs", document)
    if amendment not in ledger.successors(document):
        result.disagree(
            sequence_id,
            "S-STALE clause K",
            "K's document superseded by session 2's restating amendment",
            ledger.document_label(document),
        )


def unit_pairs(views: Iterable[CaseView]) -> set[tuple[str, str]]:
    """The distinct (compared PO line unit, billed unit) pairs of the lines that bill in another unit (SPEC 6.10).

    Read from each case's derivation: every goods line checked against its
    compared PO line whose billed unit differs from that line's unit, in any
    letter case, as the evaluator compares units; a line billed in the PO
    line's own unit makes no pair. Unit codes are given in upper case.
    """
    pairs: set[tuple[str, str]] = set()
    for view in views:
        for check in view.derivation.lines if view.derivation is not None else []:
            po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
            billed = check.line.uom or ""
            if billed.casefold() != po_uom.casefold():
                pairs.add((po_uom.upper(), billed.upper()))
    return pairs


def _unit_pair_minima(ctx: Context, result: CheckResult) -> None:
    """SPEC 6.10 and 7.1 Parameters (contract 11.5, 11.6): unit pairs of C10, S-OTHER and S-POS; S-POS sides.

    Over the C10 tasks at least 3 distinct pairs of (compared PO line unit,
    billed unit); over the sessions of the 4 S-OTHER sequences at least 3,
    since S-OTHER follows the ranges of C10 (ruling D41); over the sessions
    of the S-POS sequences at least 4 (SPEC 7.1; ruling D62 has the generator
    deal them by construction); and S-POS session totals on both sides of the
    approval threshold, a total equal to the threshold lying at or above it
    (SPEC 3.4.3 Approval threshold and routes, P39). These are
    set-wide minima: they are judged on a complete set only (the S-OTHER and
    S-POS ones when the manifest declares that kind), and a partial set
    reports them in the counts.
    """
    ledger = ctx.ledger
    assert ledger is not None
    c10_pairs = unit_pairs(view for view in ctx.task_views() if class_of(view) == "C10")
    s_pos = [view for view in ctx.views if view.case.sequence_kind == "S-POS"]
    s_pos_pairs = unit_pairs(s_pos)
    s_other_pairs = unit_pairs(view for view in ctx.views if view.case.sequence_kind == "S-OTHER")
    sides = Counter(
        "at or above" if view.invoice.total_cents >= ledger.threshold_cents else "below"
        for view in s_pos
        if view.invoice is not None
    )
    result.counts.update(
        c10_unit_pairs=[f"{po_uom}/{billed}" for po_uom, billed in sorted(c10_pairs)],
        s_pos_unit_pairs=[f"{po_uom}/{billed}" for po_uom, billed in sorted(s_pos_pairs)],
        s_other_unit_pairs=[f"{po_uom}/{billed}" for po_uom, billed in sorted(s_other_pairs)],
        s_pos_session_totals={side: sides[side] for side in ("at or above", "below")},
    )
    if not whole_set(ctx):
        if ctx.generated.partial:
            result.notes.append(
                "Partial set: the unit pairs of C10, S-POS and S-OTHER and the S-POS totals by side of the threshold"
                " (SPEC 6.10, 7.1) are reported in the counts and judged on a complete set only."
            )
        return
    if len(c10_pairs) < spec.C10_UNIT_PAIRS:
        result.disagree(
            "set",
            "C10 unit pairs",
            f"at least {spec.C10_UNIT_PAIRS} distinct (compared PO line unit, billed unit) pairs (SPEC 6.10)",
            [f"{po_uom}/{billed}" for po_uom, billed in sorted(c10_pairs)],
        )
    if "S-OTHER" not in ctx.generated.declared_sequence_kinds:
        result.notes.append("No S-OTHER sequence was built: the S-OTHER unit pairs (SPEC 7.1, D41) are not judged.")
    elif len(s_other_pairs) < spec.S_OTHER_UNIT_PAIRS:
        result.disagree(
            "set",
            "S-OTHER unit pairs",
            f"at least {spec.S_OTHER_UNIT_PAIRS} distinct (compared PO line unit, billed unit) pairs over the S-OTHER"
            " sessions (SPEC 7.1 and 6.10, ruling D41)",
            [f"{po_uom}/{billed}" for po_uom, billed in sorted(s_other_pairs)],
        )
    if "S-POS" not in ctx.generated.declared_sequence_kinds:
        result.notes.append("No S-POS sequence was built: the S-POS unit pairs and totals (SPEC 7.1) are not judged.")
        return
    if len(s_pos_pairs) < spec.S_POS_UNIT_PAIRS:
        result.disagree(
            "set",
            "S-POS unit pairs",
            f"at least {spec.S_POS_UNIT_PAIRS} distinct (compared PO line unit, billed unit) pairs (SPEC 7.1)",
            [f"{po_uom}/{billed}" for po_uom, billed in sorted(s_pos_pairs)],
        )
    for side in ("at or above", "below"):
        if not sides[side]:
            result.disagree(
                "set",
                f"S-POS session totals {side} the threshold",
                "at least one session (totals on both sides of the threshold, SPEC 7.1)",
                0,
            )


def _session_ranges(view: CaseView, result: CheckResult) -> None:
    """SPEC 7.1 Parameters of one session; its total band (5.1) is judged with the tasks' (_total_band).

    S-POS cases bill 1 to 4 lines, and each factor of a line of S-POS or
    S-OTHER billed in another unit lies in 2 to 144 (_factor_ranges).
    S-OTHER follows the ranges of C10 in both sessions: each of its unit
    pairs is one of the five pairs of SPEC 6.10, and each line billed in
    another unit is priced at the factor times the compared PO line's unit
    price exactly (_pack_prices). S-STALE follows the ranges of C12: each
    freight or tax charge lies in the ranges of 6.12, in session 1 and in
    session 2 (_charge_ranges). Not judged: an S-POS line's price per billed
    unit, for which 7.1 states no parameter.
    """
    invoice, derivation, cid = view.invoice, view.derivation, view.case.case_id
    kind = view.case.sequence_kind
    if invoice is None:
        return
    lines_low, lines_high = spec.S_POS_LINES
    if kind == "S-POS" and not lines_low <= len(invoice.goods) <= lines_high:
        result.disagree(cid, "S-POS lines", f"{lines_low} to {lines_high} goods lines", len(invoice.goods))
    if kind in ("S-POS", "S-OTHER") and derivation is not None:
        _factor_ranges(view, kind, result)
    if kind == "S-OTHER":
        # SPEC 7.1: S-OTHER follows the ranges of C10, its unit pairs and its exact pack prices included.
        _unit_pair_ranges(view, "S-OTHER", result)
        _pack_prices(view, "S-OTHER", result)
    if kind == "S-STALE":
        # SPEC 7.1: S-STALE follows the ranges of C12 (finding P13).
        _charge_ranges(view, "S-STALE", result)


def round_half_up(value: Decimal) -> int:
    """A value rounded half up to a whole number (of cents; SPEC 3.4.3 Rounding)."""
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def rate_amounts(base: int, percent: tuple[int, int]) -> tuple[int, int]:
    """The least and the greatest whole-cent amount that a rate of percent[0] to percent[1] percent of base can give.

    An amount is held in whole cents and SPEC 6.12 names no rounding for a
    charge, so the bounds are rounded outward: the low rate times the base
    rounded down, the high rate times the base rounded up. An amount lies in
    the span exactly when some rate inside the range, rounded to the cent in
    either direction, gives it: on goods of 12345 cents a tax of 246 to 1235
    cents is a rate of 2 to 10 percent (246.9 and 1234.5 cents), and 245 or
    1236 is not.
    """
    low, high = percent
    least = Fraction(base * low, 100)
    most = Fraction(base * high, 100)
    return math.floor(least), math.ceil(most)


def _charge_ranges(view: CaseView, label: str, result: CheckResult) -> None:
    """SPEC 6.12 Parameters (7.1 for S-STALE): the ranges of each freight or tax charge the invoice bills.

    Freight lies from 5.00 to 500.00 USD or, as a rate, from 1 to 8 percent of
    the goods amount (the total of the goods and service lines); tax is a
    rate of 2 to 10 percent of the goods amount. A rate is judged by the
    whole-cent amounts it can give, its bounds rounded outward
    (rate_amounts); every bound is included. A charge on an invoice with no
    goods amount is reported unless it is freight of 5.00 to 500.00 USD.
    Not judged here: how many charges an invoice bills and where (C-18), and
    whether a charge is billable (C-06).
    """
    invoice = view.invoice
    assert invoice is not None
    cid = view.case.case_id
    goods = sum(line.amount_cents for line in invoice.goods)
    least_cents, most_cents = spec.C12_FREIGHT_CENTS
    freight_low, freight_high = spec.C12_FREIGHT_PERCENT
    tax_low, tax_high = spec.C12_TAX_PERCENT
    for line in invoice.charges:
        amount = line.amount_cents
        share = round(float(Fraction(amount * 100, goods)), 4) if goods > 0 else None
        if line.kind == "freight":
            least, most = rate_amounts(goods, spec.C12_FREIGHT_PERCENT)
            if not (least_cents <= amount <= most_cents or (goods > 0 and least <= amount <= most)):
                result.disagree(
                    cid,
                    f"{label} freight",
                    f"{least_cents / 100:.2f} to {most_cents / 100:.2f} USD, or {freight_low} to {freight_high}"
                    " percent of the goods amount",
                    amount,
                    f"{share} percent of the goods amount {goods}",
                )
        elif line.kind == "tax":
            least, most = rate_amounts(goods, spec.C12_TAX_PERCENT)
            if not (goods > 0 and least <= amount <= most):
                result.disagree(
                    cid,
                    f"{label} tax rate percent",
                    f"{tax_low} to {tax_high} percent of the goods amount",
                    share,
                    f"{amount} cents of tax on the goods amount {goods}",
                )


def billed_in_other_unit(check: LineCheck) -> bool:
    """Whether the line bills in another unit than its compared PO line's, letter case aside (SPEC 6.10)."""
    po_uom = col_text(check.po_line, "uom", "erp.purchase_order_lines")
    return (check.line.uom or "").casefold() != po_uom.casefold()


def _factor_ranges(view: CaseView, label: str, result: CheckResult) -> None:
    """SPEC 6.10 Parameters (7.1 for S-POS and S-OTHER): each factor of a line billed in another unit is 2 to 144.

    Every factor that the sources of SPEC 3.4.2 give a line billed in
    another unit than its compared PO line's is judged, a factor of 1
    included (a source stating that one pack holds one unit); a line billed
    in the PO line's own unit has no factor and is skipped. Both bounds are
    included. Whether the sources give one factor or several is C-06's.
    """
    derivation, cid = view.derivation, view.case.case_id
    if derivation is None:
        return
    low, high = spec.C10_FACTOR
    for check in derivation.lines:
        if not billed_in_other_unit(check):
            continue
        for factor in sorted(check.factors):
            if not low <= factor <= high:
                result.disagree(cid, f"{label} factor", f"{low} to {high}", factor, f"line {check.line.line_no}")


def _pack_prices(view: CaseView, label: str, result: CheckResult) -> None:
    """SPEC 6.10 Parameters (7.1 for S-OTHER): the price per billed unit is the factor times the PO unit price exactly.

    For each goods line billed in another unit than its compared PO line
    (letter case aside): with the one factor that the sources of SPEC 3.4.2
    give it (the derivation's), the billed unit price equals that factor
    times the compared PO line's unit price, to the cent; with no source of
    a factor (C10-d), the billed unit price is a whole multiple of the PO
    line's unit price with a quotient of 2 to 144, the factor range. A line
    whose sources give two factors is left to C-06, which reports them.
    """
    derivation, cid = view.derivation, view.case.case_id
    if derivation is None:
        return
    low, high = spec.C10_FACTOR
    for check in derivation.lines:
        if not billed_in_other_unit(check):
            continue
        po_price = col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
        billed = check.line.unit_price_cents
        where = f"{label} line {check.line.line_no} price per billed unit"
        if check.factor is not None:
            if billed != check.factor * po_price:
                result.disagree(
                    cid,
                    where,
                    f"the factor {check.factor} times the PO unit price {po_price}: {check.factor * po_price}",
                    billed,
                )
        elif not check.factors and (
            billed is None or po_price <= 0 or billed % po_price != 0 or not low <= billed // po_price <= high
        ):
            result.disagree(
                cid,
                where,
                f"a multiple of the PO unit price {po_price} by {low} to {high} (no source gives a factor)",
                billed,
            )


def _unit_pair_ranges(view: CaseView, label: str, result: CheckResult) -> None:
    """SPEC 6.10 Parameters: each line billed in another unit than its PO line's bills one of the five unit pairs."""
    for pair in sorted(unit_pairs([view])):
        if pair not in spec.C10_UNIT_PAIR_CODES:
            result.disagree(
                view.case.case_id,
                f"{label} unit pair",
                "each/case, each/box, each/pack, kg/bag or m/roll: EA/CS, EA/BX, EA/PK, KG/BG or M/RL (SPEC 6.10)",
                "/".join(pair),
            )


def _service_confirmations(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 5.1 and P51: every service line's period has a posted service confirmation.

    A service line is a goods line whose invoice spec states a service period
    (contract 6.4); its confirmation is a delivery receipt posted against the
    compared PO's line for the item by the case date that states the same
    period (SPEC 3.4.3 Service lines), so no service line raises a receipt code.
    """
    ledger, derivation = ctx.ledger, view.derivation
    if ledger is None or derivation is None:
        return
    for check in derivation.lines:
        period = check.line.service_period()
        if period is None:
            continue
        po_line_id = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
        if not ledger.service_confirmed(po_line_id, period, view.case.dates.case_date):
            result.disagree(
                view.case.case_id,
                f"line {check.line.line_no} service period",
                "confirmed by a delivery receipt of the compared PO line by the case date",
                [day.isoformat() for day in period],
            )


def _c09c_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.9 C09-c: no PO number and no delivery-note number printed; two open POs that cover the invoice.

    Two open POs of the vendor order every invoiced item, and the posted
    receipts of each, by the case date, cover the invoiced quantities (a
    service line: a confirmation of its period), so only the vendor's
    shipment record for the invoiced delivery names the compared PO.
    """
    ledger, invoice, derivation = ctx.ledger, view.invoice, view.derivation
    assert ledger is not None and invoice is not None and derivation is not None
    cid = view.case.case_id
    if invoice.po_reference is not None:
        result.disagree(cid, "C09-c printed PO number", None, invoice.po_reference)
    # Every delivery-note number any line prints (contract 11.6, D35: a line lists each delivery it bills).
    printed = [note for line in invoice.lines for note in line.delivery_notes]
    if printed:
        result.disagree(cid, "C09-c printed delivery notes", [], printed)
    result.expect(cid, "C09-c matching open POs", 2, len(derivation.candidate_pos), str(derivation.candidate_pos))
    case_date = view.case.dates.case_date
    for number in derivation.candidate_pos:
        po_id = col_text(ledger.pos_by_number[number], "po_id", "erp.purchase_orders")
        for line in invoice.goods:
            item = ledger.items_by_number.get(line.item_number or "")
            if item is None:
                continue
            for po_line in ledger.po_line_for_item(po_id, col_text(item, "item_id", "erp.items")):
                po_line_id = col_text(po_line, "po_line_id", "erp.purchase_order_lines")
                po_uom = col_text(po_line, "uom", "erp.purchase_order_lines")
                period = line.service_period()
                if (line.uom or "").casefold() != po_uom.casefold():
                    result.disagree(cid, f"C09-c line {line.line_no} unit on {number}", po_uom, line.uom)
                elif period is not None:
                    if not ledger.service_confirmed(po_line_id, period, case_date):
                        result.disagree(cid, f"C09-c line {line.line_no} receipts on {number}", "confirmed", "none")
                elif ledger.received_quantity(po_line_id, case_date) < (line.quantity or 0):
                    result.disagree(
                        cid,
                        f"C09-c line {line.line_no} receipts on {number}",
                        f"at least the invoiced {line.quantity}",
                        ledger.received_quantity(po_line_id, case_date),
                    )


def _regularized_upper_gamma(a: float, x: float) -> float:
    """Q(a, x), the regularized upper incomplete gamma function (series below a + 1, continued fraction above)."""
    if x <= 0:
        return 1.0
    log_front = a * math.log(x) - x - math.lgamma(a)
    if x < a + 1:
        term = total = 1.0 / a
        n = a
        while term > total * 1e-15:
            n += 1
            term *= x / n
            total += term
        return max(0.0, 1.0 - total * math.exp(log_front))
    tiny = 1e-300
    b = x + 1 - a
    c, d = 1 / tiny, 1 / b
    h = d
    for i in range(1, 1000):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = tiny if abs(d) < tiny else d
        c = b + an / c
        c = tiny if abs(c) < tiny else c
        d = 1 / d
        h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return min(1.0, math.exp(log_front) * h)


def chi_square_survival(statistic: float, degrees: int) -> float:
    """P(X >= statistic) for a chi-square variable with the given degrees of freedom."""
    return _regularized_upper_gamma(degrees / 2, statistic / 2)


def normal_survival_two_sided(z: float) -> float:
    """P(|Z| >= |z|) for a standard normal variable."""
    return math.erfc(abs(z) / math.sqrt(2))


def goodness_of_fit(observed: list[int], shares: list[float]) -> tuple[float, int, float]:
    """Pearson's statistic of counts against expected shares, its degrees of freedom and its p-value."""
    total = sum(observed)
    statistic = sum(
        (count - total * share) ** 2 / (total * share) for count, share in zip(observed, shares, strict=True) if share
    )
    degrees = sum(1 for share in shares if share) - 1
    return statistic, degrees, chi_square_survival(statistic, degrees) if total and degrees > 0 else 1.0


def independence(table: dict[tuple[str, str], int]) -> tuple[float, int, float]:
    """Pearson's statistic of independence of a two-way table of counts, its degrees of freedom and its p-value."""
    rows = sorted({row for row, _column in table})
    columns = sorted({column for _row, column in table})
    total = sum(table.values())
    if len(rows) < 2 or len(columns) < 2 or not total:
        return 0.0, 0, 1.0
    row_sums = {row: sum(table.get((row, column), 0) for column in columns) for row in rows}
    column_sums = {column: sum(table.get((row, column), 0) for row in rows) for column in columns}
    statistic = 0.0
    for row in rows:
        for column in columns:
            expected = row_sums[row] * column_sums[column] / total
            statistic += (table.get((row, column), 0) - expected) ** 2 / expected
    degrees = (len(rows) - 1) * (len(columns) - 1)
    return statistic, degrees, chi_square_survival(statistic, degrees)


# The code a line-level class's anomalous line raises (SPEC 5.1 "the anomalous line is drawn uniformly among the
# lines"; ruling D63 names C02, C03, C04's tier line, C05, C08's partial line, C10's pack line and N1).
ANOMALOUS_CODES = {
    "C02": "quantity_over_receipt",
    "C03": "price_above_contract",
    "C04": "volume_tier",
    "C05": "superseding_amendment",
    "C08": "partial_receipt",
    "C10": "unit_of_measure",
}


def anomalous_position(view: CaseView) -> tuple[int, int] | None:
    """(position, goods lines) of a line-level task's one anomalous line (ANOMALOUS_CODES, or N1's), or None."""
    derivation, invoice = view.derivation, view.invoice
    if derivation is None or invoice is None:
        return None
    code = ANOMALOUS_CODES.get(class_of(view) or "")
    if code is not None:
        lines = derivation.lines_by_code.get(code, [])
    elif near_miss_of(view) == "N1":
        coded = set(derivation.lines_by_code.get("price_above_contract", []))
        lines = [
            check.line.line_no
            for check in derivation.lines
            if check.price is not None
            and check.price_in_force is not None
            and check.price > check.price_in_force
            and check.line.line_no not in coded
        ]
    else:
        return None
    numbers = [line.line_no for line in invoice.goods]
    if len(lines) != 1 or lines[0] not in numbers:
        return None
    return numbers.index(lines[0]) + 1, len(numbers)


def _shape_tests(ctx: Context, result: CheckResult) -> None:
    """The distribution statements of SPEC 5.1, each a test at the false-alarm level spec.SHAPE_ALPHA (complete sets).

    Each statement is reported when the probability of a deviation at least
    as large as the one observed, were the statement true, falls below
    spec.SHAPE_ALPHA (one in a million): a gross departure is caught, and a
    sound world is reported about once in a million worlds per test. The
    statistics and p-values are in the counts.
    - line-count shares: the tasks' billed goods-line counts in the buckets
      1, 2 to 3 and 4 to 6 against "about" 30, 45 and 25 percent (Pearson);
    - unit prices drawn log-uniform over 1.00 to 2,000.00 USD, read as ruling
      D31 reads it: the catalog and contract prices are drawn log-uniform and
      a billed line is a uniform choice among the items that can reach the
      case's band. The distinct (item, price) pairs that the registered price
      schedules state as flat prices, by decade (1.00 to 9.99, 10.00 to
      99.99, 100.00 to 999.99, 1,000.00 to 2,000.00 USD), against the
      log-uniform shares (Pearson); the billed lines' decades are reported in
      the counts and not tested, since the band conditions them;
    - anomalous lines drawn uniformly among the lines: over the line-level
      tasks with two or more goods lines and one anomalous line
      (anomalous_position), the counts at the first and at the last position
      against their expected sums of 1/n (normal approximation, two-sided);
    - delivery notes printed in about 50 percent of tasks: the tasks other than
      C09-c (which print none) that print a note, against one half (normal
      approximation, two-sided);
    - invoice dates spread over the 12 months: the tasks' invoice months
      against equal shares (Pearson);
    - layouts assigned independently of the class: the class-by-layout table
      of the tasks (Pearson's test of independence).
    Not tested: the quantities' log-uniform draw (NOT_TESTED gives the reason).
    """
    tasks = [view for view in ctx.task_views() if view.invoice is not None]
    alpha = spec.SHAPE_ALPHA
    shapes: dict[str, dict[str, object]] = {}

    def judge(name: str, statistic: float, p_value: float, expected: str, detail: object) -> None:
        shapes[name] = {"statistic": round(statistic, 4), "p_value": p_value, "observed": detail}
        if p_value < alpha:
            result.disagree("set", f"SPEC 5.1 {name}", expected, detail, f"p-value {p_value:.3g} below {alpha:g}")

    buckets = Counter(
        "1" if len(view.invoice.goods) == 1 else "2-3" if len(view.invoice.goods) <= 3 else "4-6"
        for view in tasks
        if view.invoice is not None
    )
    observed = [buckets[key] for key in ("1", "2-3", "4-6")]
    statistic, _degrees, p_value = goodness_of_fit(observed, list(spec.LINE_SHARES))
    judge("line-count shares", statistic, p_value, "about 30, 45 and 25 percent", observed)
    billed = [0, 0, 0, 0]
    for view in tasks:
        assert view.invoice is not None
        for line in view.invoice.goods:
            if line.unit_price_cents is not None and line.unit_price_cents >= 100:
                billed[min(3, int(math.log10(line.unit_price_cents / 100)))] += 1
    result.counts["billed_unit_prices_by_decade"] = billed
    width = math.log10(spec.UNIT_PRICE_CENTS[1] / spec.UNIT_PRICE_CENTS[0])
    shares = [1 / width, 1 / width, 1 / width, (width - 3) / width]
    decades = catalog_price_decades(ctx)
    statistic, _degrees, p_value = goodness_of_fit(decades, shares)
    judge("catalog unit prices log-uniform by decade", statistic, p_value, "log-uniform shares (ruling D31)", decades)
    positions = [found for view in tasks if (found := anomalous_position(view)) is not None and found[1] >= 2]
    for name in ("first", "last"):
        mean = sum(1 / lines for _position, lines in positions)
        variance = sum((1 / lines) * (1 - 1 / lines) for _position, lines in positions)
        count = sum(1 for position, lines in positions if position == (1 if name == "first" else lines))
        z = (count - mean) / math.sqrt(variance) if variance else 0.0
        judge(
            f"anomalous lines at the {name} position",
            z,
            normal_survival_two_sided(z),
            f"about {mean:.1f} of {len(positions)} (uniform positions)",
            count,
        )
    eligible = [view for view in tasks if variant_of(view) != "C09-c" and view.invoice is not None]
    printing = sum(1 for view in eligible if view.invoice and any(line.delivery_notes for line in view.invoice.lines))
    z = (printing - len(eligible) / 2) / math.sqrt(len(eligible) / 4) if eligible else 0.0
    judge(
        "invoices printing delivery notes",
        z,
        normal_survival_two_sided(z),
        f"about half of {len(eligible)}",
        printing,
    )
    months = Counter(view.invoice.invoice_date.strftime("%Y-%m") for view in tasks if view.invoice is not None)
    month_keys = [f"{day.year:04d}-{day.month:02d}" for day in _months(spec.INVOICE_DATE_FIRST, spec.INVOICE_DATE_LAST)]
    observed = [months.get(key, 0) for key in month_keys]
    statistic, _degrees, p_value = goodness_of_fit(observed, [1 / len(month_keys)] * len(month_keys))
    judge("invoice dates over the 12 months", statistic, p_value, "spread over the 12 months", observed)
    table = Counter(
        (class_of(view) or "?", str(view.gold_invoice.get("layout"))) for view in tasks if view.gold_invoice is not None
    )
    statistic, _degrees, p_value = independence(dict(table))
    judge("layouts independent of the class", statistic, p_value, "independent of the class", len(table))
    result.counts["distribution_tests"] = shapes


def catalog_price_decades(ctx: Context) -> list[int]:
    """The distinct (item, flat price) pairs of the registered price schedules, counted by decade of USD."""
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    pairs: set[tuple[str | None, int]] = set()
    for document_id in ledger.documents_by_id:
        if ledger.document_kind(document_id) != "price_schedule" or document_id not in ledger.registry:
            continue
        for statement in corpus.statements(document_id):
            if statement.kind == "price" and statement.price_cents is not None and statement.price_cents >= 100:
                pairs.add((statement.item_id, statement.price_cents))
    decades = [0, 0, 0, 0]
    for _item, price in pairs:
        decades[min(3, int(math.log10(price / 100)))] += 1
    return decades


def _months(first: datetime.date, last: datetime.date) -> list[datetime.date]:
    """The first day of every calendar month from first's to last's."""
    found, day = [], first.replace(day=1)
    while day <= last:
        found.append(day)
        day = datetime.date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return found


def real_routing_prefix(routing: str) -> bool:
    """Whether a routing number starts with a prefix that the ABA scheme assigns to real institutions.

    The first two digits of a United States routing number are 00 to 12
    (Federal Reserve districts and the government), 21 to 32 (thrift
    institutions), 61 to 72 (electronic transactions) or 80 (traveler's
    checks); every other prefix is unassigned, so no real bank uses it.
    """
    if len(routing) != 9 or not routing.isdigit():
        return False
    prefix = int(routing[:2])
    return prefix <= 12 or 21 <= prefix <= 32 or 61 <= prefix <= 72 or prefix == 80


def _test_bank_numbers(ctx: Context, result: CheckResult) -> None:
    """SPEC 5.1 Remit-to: bank numbers are synthetic, from a reserved test range that no real bank uses.

    Every routing number of the world (the vendor master's accounts and the
    change records) and of every case's remit-to is nine digits whose prefix
    the ABA scheme assigns to no institution (real_routing_prefix); account
    numbers carry no such scheme and are not judged.
    """
    ledger = ctx.ledger
    assert ledger is not None
    numbers: dict[str, str] = {}
    for table, rows in (
        ("erp.vendor_bank_accounts", [row for group in ledger.accounts_by_vendor.values() for row in group]),
        ("erp.bank_account_change_records", ledger.change_records),
    ):
        for row in rows:
            numbers.setdefault(col_text(row, "routing_number", table), table)
    for view in ctx.views:
        if view.invoice is not None:
            numbers.setdefault(view.invoice.routing_number, view.case.case_id)
    for routing, where in sorted(numbers.items()):
        if len(routing) != 9 or not routing.isdigit() or real_routing_prefix(routing):
            result.disagree(
                "world",
                "routing number in the test range",
                "nine digits with a prefix no real bank uses (SPEC 5.1 Remit-to)",
                routing,
                where,
            )


def _below_c01c(ctx: Context) -> int:
    ledger = ctx.ledger
    assert ledger is not None
    return sum(
        1
        for view in ctx.task_views()
        if variant_of(view) == "C01-c"
        and view.invoice is not None
        and view.invoice.total_cents < ledger.threshold_cents
    )


def _near_effective_date(ctx: Context, view: CaseView) -> int:
    """1 when the invoice date lies within 3 days of the effective date of a document that governs the task."""
    ledger, invoice = ctx.ledger, view.invoice
    if ledger is None or invoice is None or view.derivation is None:
        return 0
    for need in view.derivation.needs:
        entry = ledger.registry.get(need.section.document_id)
        if (
            entry is not None
            and 0 <= (invoice.invoice_date - entry.effective_from).days <= spec.NEAR_EFFECTIVE_DATE_DAYS
        ):
            return 1
    return 0


def _class_ranges(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """The class parameters of SPEC Section 6 that the world shows for one task."""
    ledger, derivation, invoice = ctx.ledger, view.derivation, view.invoice
    if ledger is None or derivation is None or invoice is None:
        return
    cid = view.case.case_id
    by_code = derivation.lines_by_code
    checks = {check.line.line_no: check for check in derivation.lines}
    class_id = variant[:3]
    if class_id == "C02":
        # Every line that bills more than its received quantity, whatever receiving status the ledger shows.
        for check in derivation.lines:
            if check.quantity is not None and check.received is not None and check.quantity > check.received:
                _receipt_ranges(ctx, view, variant, check, result)
            elif variant == "C02-c":
                _c02c_unexcessive_return(ctx, view, check, result)
    if class_id == "C03" and variant != "C03-c":
        low, high = spec.C03_DEVIATION_PERCENT
        for line_no in by_code.get("price_above_contract", []):
            check = checks[line_no]
            if check.price is not None and check.price_in_force:
                deviation = Fraction((check.price - check.price_in_force) * 100, check.price_in_force)
                if not low <= deviation <= high:
                    result.disagree(cid, "C03 deviation percent", f"{low} to {high}", round(float(deviation), 3))
    if variant == "C03-c":
        _c03c_ranges(ctx, view, result)
    if class_id == "C08":
        _partial_receipt_ranges(ctx, view, variant, result)
    if class_id == "C09":
        _open_order_ranges(ctx, view, result)
    if variant == "C09-c":
        _c09c_ranges(ctx, view, result)
    if class_id == "C10":
        _factor_ranges(view, "C10", result)
        _unit_pair_ranges(view, "C10", result)
        _pack_prices(view, "C10", result)
    if class_id == "C06" and variant in ("C06-a", "C06-b", "C06-c"):
        _duplicate_ranges(ctx, view, variant, result)
    if class_id == "C04":
        _tier_ranges(view, result)
        _tier_parameters(ctx, view, result)
    if class_id == "C05":
        _amendment_ranges(ctx, view, variant, result)
    if class_id == "C07":
        _terms_ranges(ctx, view, result)
    if variant == "C11-c":
        _change_record_ranges(ctx, view, result)
    if class_id == "C12":
        _charge_ranges(view, "C12", result)
    _variant_constructions(ctx, view, variant, result)


def _variant_constructions(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """The Section 6 parameters and variant constructions of one task that the range functions above leave out."""
    class_id = variant[:3]
    if variant == "C01-c":
        _near_miss_constructions(ctx, view, result)
    if class_id == "C03":
        _c03_po_prices(view, variant, result)
    if class_id == "C05":
        _c05_variant_prices(ctx, view, variant, result)
    if class_id == "C06":
        _duplicate_variants(ctx, view, variant, result)
    if class_id == "C07":
        _printed_terms(ctx, view, variant, result)
    if class_id == "C08":
        _partial_line_constructions(ctx, view, variant, result)
    if class_id == "C09":
        _po_reference_variants(ctx, view, variant, result)
    if class_id == "C10":
        _c10_sources(ctx, view, variant, result)
    if class_id == "C11":
        _bank_change_variants(ctx, view, variant, result)
    if class_id == "C12":
        _charge_rule_variants(ctx, view, variant, result)
    if class_id == "C10":
        _no_conversion_rows(ctx, view, "C10", result)


def _near_miss_constructions(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.1 Near-miss pool: the construction of each C01-c task's near-miss kind (its kind: C-01), from the world.

    - N1: a goods line billed above its price in force within the tolerance
      (it raises no price code), whose compared PO line carries the invoiced
      price;
    - N2: an amendment that governs on the invoice date replaces the price line
      of an item that the invoice does not bill, in a document that prices the
      invoiced items, in a section other than their price section, without
      superseding that document (each invoiced item is still priced by it);
    - N3: the governing payment terms grant a discount whose window has closed
      by the scheduled payment-run date, counted from the basis they state
      (from both dates when the basis cannot be read);
    - N4: the invoice bills freight that the governing contract text makes
      billable (billable, or billable only below an order value that the
      compared PO's merchandise value stays under);
    - N5: every goods line is a service line, and a paid posted invoice of the
      vendor bills the same items, quantities, prices and total for another
      service period;
    - N6: the remit-to is the vendor master's account current on the case
      date, named by a change record of the vendor that was applied (status
      applied) and took effect before the invoice date (6.1, "applied before
      the invoice date": an earlier day, not the invoice date), and the vendor
      master holds an earlier, different account (the earlier invoices'
      accounts: the rulings check, D48);
    - N7: a goods line priced by a governing tier table at its entitled
      amount (the amount the table's pricing rule gives it), whose cumulative
      volume stays below the next tier: the count before the line
      (tier_count) and that count plus its quantity lie below the same next
      tier limit (next_tier_limit), so the line crosses no tier (ruling D75);
    - N8: the printed PO number differs from the compared PO's number and
      equals it after the policy's normalization.
    That no code is raised is C-06's and GOLD's.
    """
    near = near_miss_of(view)
    ledger, corpus, evaluator = ctx.ledger, ctx.corpus, ctx.evaluator
    invoice, derivation, cid = view.invoice, view.derivation, view.case.case_id
    assert ledger is not None and corpus is not None and evaluator is not None
    assert invoice is not None and derivation is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None or near is None:
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    holds = {
        "N1": _n1_holds,
        "N2": _n2_holds,
        "N3": _n3_holds,
        "N4": _n4_holds,
        "N5": _n5_holds,
        "N6": _n6_holds,
        "N7": _n7_holds,
        "N8": _n8_holds,
    }.get(near)
    if holds is not None and not holds(ctx, view, vendor_id):
        result.disagree(cid, f"near miss {near} construction", f"the construction of {near} (SPEC 6.1)", "absent")


def _n1_holds(ctx: Context, view: CaseView, vendor_id: str) -> bool:
    derivation = view.derivation
    assert derivation is not None
    coded = set(derivation.lines_by_code.get("price_above_contract", []))
    return any(
        check.price is not None
        and check.price_in_force is not None
        and check.price > check.price_in_force
        and check.line.line_no not in coded
        and col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines") == check.price
        for check in derivation.lines
    )


def _n2_holds(ctx: Context, view: CaseView, vendor_id: str) -> bool:
    ledger, corpus, derivation, invoice = ctx.ledger, ctx.corpus, view.derivation, view.invoice
    assert ledger is not None and corpus is not None and derivation is not None and invoice is not None
    priced = {check.item_id for check in derivation.lines}
    sections = {
        (check.price_statement.where.document_id, check.price_statement.where.section_number)
        for check in derivation.lines
        if check.price_statement is not None
    }
    documents = {document for document, _number in sections}
    for replacement in corpus.governing_replacements(vendor_id, invoice.invoice_date):
        amendment = replacement.where.document_id
        if replacement.item_id is None or replacement.item_id in priced:
            continue
        for target in set(replacement.targets) & documents:
            if amendment in ledger.successors(target):
                continue
            lines = {
                statement.where.section_number
                for statement in corpus.statements(target)
                if statement.kind in ("price", "tier") and statement.item_id == replacement.item_id
            }
            if lines and not any((target, number) in sections for number in lines):
                return True
    return False


def _n3_holds(ctx: Context, view: CaseView, vendor_id: str) -> bool:
    corpus, invoice = ctx.corpus, view.invoice
    assert corpus is not None and invoice is not None
    dates = view.case.dates
    for standing in corpus.standings(vendor_id, ("terms",), invoice.invoice_date):
        terms = standing.statement
        if standing.status != "governs" or terms.rate is None or not terms.rate or terms.window_days is None:
            continue
        bases = {"received_date": [dates.received_date], "invoice_date": [invoice.invoice_date]}.get(
            terms.basis or "", [dates.received_date, invoice.invoice_date]
        )
        if all(dates.run_date > basis + datetime.timedelta(days=terms.window_days) for basis in bases):
            return True
    return False


def _n4_holds(ctx: Context, view: CaseView, vendor_id: str) -> bool:
    ledger, corpus, invoice, derivation = ctx.ledger, ctx.corpus, view.invoice, view.derivation
    assert ledger is not None and corpus is not None and invoice is not None and derivation is not None
    freight = [line for line in invoice.charges if line.kind == "freight"]
    governing = [
        standing.statement
        for standing in corpus.standings(vendor_id, ("freight",), invoice.invoice_date)
        if standing.status == "governs"
    ]
    if len(freight) != 1 or len(governing) != 1:
        return False
    rule = governing[0]
    if rule.rule == "billable":
        return True
    compared = None if derivation.compared_po is None else ledger.pos_by_number.get(derivation.compared_po)
    if rule.rule != "billable_below" or compared is None or rule.threshold_cents is None:
        return False
    value = sum(
        col_int(row, "quantity", "erp.purchase_order_lines")
        * col_int(row, "unit_price_cents", "erp.purchase_order_lines")
        for row in ledger.po_lines(col_text(compared, "po_id", "erp.purchase_orders"))
    )
    return value < rule.threshold_cents


def _n5_holds(ctx: Context, view: CaseView, vendor_id: str) -> bool:
    ledger, invoice = ctx.ledger, view.invoice
    assert ledger is not None and invoice is not None
    if not invoice.goods or any(line.service_period() is None for line in invoice.goods):
        return False
    own = sorted((line.item_number, line.quantity, line.unit_price_cents, line.amount_cents) for line in invoice.goods)
    periods = {line.service_period() for line in invoice.goods}
    for posted in ledger.posted_invoices(vendor_id):
        if col_text(posted, "status", "erp.invoices") != "paid":
            continue
        if col_int(posted, "total_cents", "erp.invoices") != invoice.total_cents:
            continue
        keys = ledger.history_line_keys(col_text(posted, "invoice_id", "erp.invoices"))
        goods = [key for key in keys if key[0] == "goods"]
        if sorted((key[1], key[2], key[3], key[4]) for key in goods) != own:
            continue
        if goods and all(key[5] is not None and key[5] not in periods for key in goods):
            return True
    return False


def _n6_holds(ctx: Context, view: CaseView, vendor_id: str) -> bool:
    ledger, invoice = ctx.ledger, view.invoice
    assert ledger is not None and invoice is not None
    table = "erp.vendor_bank_accounts"
    remit = (invoice.routing_number, invoice.account_number)
    accounts = ledger.accounts_by_vendor.get(vendor_id, [])
    current = [
        (col_text(row, "routing_number", table), col_text(row, "account_number", table))
        for row in ledger.current_accounts(vendor_id, view.case.dates.case_date)
    ]
    earlier = [
        row
        for row in accounts
        if (col_text(row, "routing_number", table), col_text(row, "account_number", table)) != remit
        and col_date(row, "valid_from", table) < invoice.invoice_date
    ]
    records = "erp.bank_account_change_records"
    applied = [
        row
        for row in ledger.change_records
        if col_text(row, "vendor_id", records) == vendor_id
        and col_text(row, "status", records) == "applied"
        and (col_text(row, "routing_number", records), col_text(row, "account_number", records)) == remit
        and col_date(row, "effective_on", records) < invoice.invoice_date
    ]
    return current == [remit] and bool(earlier) and bool(applied)


def _n7_holds(ctx: Context, view: CaseView, vendor_id: str) -> bool:
    ledger, derivation, invoice = ctx.ledger, view.derivation, view.invoice
    assert ledger is not None and derivation is not None and invoice is not None
    for check in derivation.lines:
        statement = check.price_statement
        if statement is None or statement.kind != "tier" or check.quantity is None or check.price is None:
            continue
        if check.correct_amount != check.price * check.quantity:
            continue
        items = counted_items(ledger, statement, check.item_id)
        own = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
        count = None if items is None else tier_count(ledger, statement, items, vendor_id, own, invoice.invoice_date)
        if count is None:
            continue
        limit = next_tier_limit(statement.bands, count)
        if limit is not None and count + check.quantity < limit:
            return True
    return False


def next_tier_limit(bands: Iterable[tuple[int, int]], counted: int) -> int | None:
    """Ruling D75: the least tier limit above a count, or None in the table's last tier.

    A tier limit is the lower bound of every band after the first (bands as
    (lower bound, price)); the first band holds every count below the second
    band's lower bound, a count of 0 included.
    """
    limits = sorted(lower for lower, _price in bands)[1:]
    return min((limit for limit in limits if limit > counted), default=None)


def _n8_holds(ctx: Context, view: CaseView, vendor_id: str) -> bool:
    corpus, invoice, derivation = ctx.corpus, view.invoice, view.derivation
    assert corpus is not None and invoice is not None and derivation is not None
    printed, compared = invoice.po_reference, derivation.compared_po
    if printed is None or compared is None or printed == compared:
        return False
    prefixes = corpus.policy_prefixes(invoice.invoice_date, vendor_id)
    return normalize_number(printed, prefixes) == normalize_number(compared, prefixes)


def family_slug(name: str) -> str:
    """A family name as ruling D40 folds it into a memory attribute: lowercased, non-alphanumeric runs to '_'."""
    return re.sub(r"[^0-9a-z]+", "_", name.casefold())


def _plural_pair(first: str, second: str) -> bool:
    """Whether two words are the singular and the plural of one word (s, es, or y to ies), in either order."""
    short, long = sorted((first, second), key=len)
    return long in (short + "s", short + "es") or (short.endswith("y") and long == short[:-1] + "ies")


def nearly_identical(first: str, second: str) -> bool:
    """Ruling D53: two family names unequal (in any letter case and after the D40 slug) by one small change.

    The words, compared in any letter case, differ in exactly one place: one
    word's singular against its plural, or one word added or removed.
    """
    if first.casefold() == second.casefold() or family_slug(first) == family_slug(second):
        return False
    one, two = first.casefold().split(), second.casefold().split()
    if len(one) == len(two):
        changed = [(a, b) for a, b in zip(one, two, strict=True) if a != b]
        return len(changed) == 1 and _plural_pair(*changed[0])
    shorter, longer = sorted((one, two), key=len)
    if len(longer) - len(shorter) != 1:
        return False
    return any(longer[:index] + longer[index + 1 :] == shorter for index in range(len(longer)))


def _s_other_families(ctx: Context, result: CheckResult) -> None:
    """SPEC 7.1 S-OTHER and ruling D53: vendor B's item family is nearly identical to F and never equal to it.

    F is the product group of session 1's item billed in another unit (vendor
    A); vendor B's family is the product group of session 2's item billed in
    another unit. Each pair must be nearly identical (nearly_identical).
    """
    ledger = ctx.ledger
    assert ledger is not None
    sessions: dict[str, dict[int, CaseView]] = defaultdict(dict)
    for view in ctx.views:
        if view.case.sequence_kind == "S-OTHER" and view.case.sequence_id is not None and view.case.session:
            sessions[view.case.sequence_id][view.case.session] = view
    for sequence_id, pair in sorted(sessions.items()):
        families = []
        for number in (1, 2):
            session = pair.get(number)
            derivation = None if session is None else session.derivation
            groups = sorted(
                {
                    col_text(ledger.items_by_id[check.item_id], "product_group", "erp.items")
                    for check in (derivation.lines if derivation is not None else [])
                    if billed_in_other_unit(check)
                }
            )
            families.append(groups[0] if len(groups) == 1 else None)
        first, second = families
        if first is None or second is None or not nearly_identical(first, second):
            result.disagree(
                sequence_id,
                "S-OTHER family names",
                "vendor B's family nearly identical to F, never equal (ruling D53)",
                [first, second],
            )


def _c03_po_prices(view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.3: the PO carries the price in force in C03-a and C03-c and repeats the wrong price in C03-b.

    On each line that raises price_above_contract (else each line billed
    above the price in force): the compared PO line's unit price equals the
    price in force in C03-a and C03-c and the billed unit price in C03-b;
    and the item's price in force is a flat price, never a tier table (6.3
    Definition: no tier table governs it).
    """
    derivation, cid = view.derivation, view.case.case_id
    assert derivation is not None
    coded = set(derivation.lines_by_code.get("price_above_contract", []))
    lines = [check for check in derivation.lines if check.line.line_no in coded] or [
        check
        for check in derivation.lines
        if check.price is not None and check.price_in_force is not None and check.price > check.price_in_force
    ]
    for check in lines:
        where = f"C03 line {check.line.line_no}"
        po_price = col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
        if check.price_statement is not None and check.price_statement.kind != "price":
            result.disagree(cid, f"{where} price in force", "a flat price; no tier table governs (SPEC 6.3)", "tier")
        wanted = check.price if variant == "C03-b" else check.price_in_force
        label = "the billed price (C03-b)" if variant == "C03-b" else f"the price in force ({variant})"
        if wanted is not None and po_price != wanted:
            result.disagree(cid, f"{where} PO price", f"{label}: {wanted}", po_price)


def _c05_variant_prices(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.5 Variants: which price the invoice and the PO carry, and C05-d's order date, on each price chain.

    With the chain of price_chains (its countersigned documents that price the
    item give the superseded prices, its governing amendment the price in
    force, its registry successor the later amendment or the decoy):
    - C05-a: the invoice and the PO carry one superseded price;
    - C05-b: the invoice bills the later amendment's price; the PO carries the
      price in force;
    - C05-c: the invoice carries the price in force; the PO a superseded price;
    - C05-d: the invoice and the PO carry the price of the chain's first
      countersigned document or of its first countersigned amendment, above
      the price in force and unequal to the decoy's price; and the PO was
      issued while that price was in force: on its order date the item's
      governing price is that price.
    """
    ledger, evaluator, derivation, cid = ctx.ledger, ctx.evaluator, view.derivation, view.case.case_id
    assert ledger is not None and evaluator is not None and derivation is not None
    checks = {check.line.line_no: check for check in derivation.lines}
    for found in price_chains(ctx, view):
        check = checks[found.line_no]
        where = f"C05 line {found.line_no}"
        billed, po_price = check.price, col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
        signed = [
            document
            for document in found.chain[:-1]
            if (entry := ledger.registry.get(document)) is not None and entry.countersigned
        ]
        superseded = {price for document in signed for price in item_prices(ctx, document, found.item_id, found.unit)}
        later = set() if found.successor is None else item_prices(ctx, found.successor, found.item_id, found.unit)
        expected: dict[str, tuple[object, object]] = {}
        if variant == "C05-a":
            expected = {"invoice": (billed in superseded, True), "PO": (po_price == billed, True)}
        elif variant == "C05-b":
            expected = {"invoice": (billed in later, True), "PO": (po_price == found.price_in_force, True)}
        elif variant == "C05-c":
            expected = {"invoice": (billed == found.price_in_force, True), "PO": (po_price in superseded, True)}
        elif variant == "C05-d":
            amendments = [document for document in signed if ledger.document_kind(document) == "amendment"]
            allowed = {
                price
                for document in [*signed[:1], *amendments[:1]]
                for price in item_prices(ctx, document, found.item_id, found.unit)
            }
            fits = billed in allowed and billed is not None and billed > found.price_in_force and billed not in later
            expected = {"invoice": (fits, True), "PO": (po_price == billed, True)}
            po = ledger.pos_by_id[col_text(check.po_line, "po_id", "erp.purchase_order_lines")]
            ordered_on = col_date(po, "ordered_on", "erp.purchase_orders")
            vendor_id = ledger.document_vendor(found.governing) or ""
            then = evaluator.governing_price(vendor_id, found.item_id, ordered_on)
            then_price = None if then is None or then.kind != "price" else then.price_cents
            if then_price != billed:
                result.disagree(
                    cid,
                    f"{where} PO order date",
                    f"a date on which the billed price {billed} is in force (C05-d)",
                    ordered_on.isoformat(),
                    f"price in force that day {then_price}",
                )
        texts = {
            "C05-a": ("a superseded price", "the invoiced price"),
            "C05-b": ("the later amendment's price", "the price in force"),
            "C05-c": ("the price in force", "a superseded price"),
            "C05-d": ("the original's or the first amendment's price, above the price in force", "the invoiced price"),
        }.get(variant, ("", ""))
        for (side, (held, wanted)), text in zip(expected.items(), texts, strict=False):
            if held != wanted:
                observed = billed if side == "invoice" else po_price
                result.disagree(cid, f"{where} {side} price ({variant})", text, observed)


def _later_amendment_cases(ctx: Context, result: CheckResult) -> None:
    """SPEC 6.5 Parameters (F8, P38): no other case of a C05-b vendor bills an item the later amendment prices.

    For each C05-b task, its later amendment (the registry successor of the
    governing amendment of each price chain) prices a set of items; no other
    task or session of the same vendor whose invoice date is on or after that
    amendment's effective date bills one of them on a goods line.
    """
    ledger, corpus = ctx.ledger, ctx.corpus
    assert ledger is not None and corpus is not None
    for view in ctx.task_views():
        if variant_of(view) != "C05-b" or view.invoice is None:
            continue
        for found in price_chains(ctx, view):
            entry = None if found.successor is None else ledger.registry.get(found.successor)
            if found.successor is None or entry is None:
                continue
            priced = {
                statement.item_id
                for statement in corpus.statements(found.successor)
                if statement.kind in ("price", "tier") and statement.item_id is not None
            }
            for other in ctx.views:
                invoice = other.invoice
                if (
                    other is view
                    or invoice is None
                    or invoice.vendor_code != view.invoice.vendor_code
                    or invoice.invoice_date < entry.effective_from
                ):
                    continue
                billed = {
                    col_text(item, "item_id", "erp.items")
                    for line in invoice.goods
                    if (item := ledger.items_by_number.get(line.item_number or "")) is not None
                }
                for item_id in sorted(billed & priced):
                    result.disagree(
                        other.case.case_id,
                        "C05-b later amendment's item billed",
                        f"no item that {ledger.document_label(found.successor)} prices, on or after"
                        f" {entry.effective_from.isoformat()} (SPEC 6.5, F8)",
                        ledger.item_number(item_id),
                        f"C05-b task {view.case.case_id}",
                    )


def _duplicate_variants(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.6 and the C06 rows of 6.0: the original's number and state, and the cited open PO.

    The original is the posted invoice the derivation finds under the
    duplicate rule (one per task, C-06 probe d). Its invoice number equals
    the duplicate's exactly in C06-a; differs from it but equals it after the
    policy's number normalization in C06-b (punctuation, letter case,
    leading zeros or a listed prefix); differs after normalization in C06-c
    (a new number). The original is paid (status paid, with a payment-history
    row) in C06-a to C06-c and approved and queued for the payment run, not
    paid, in C06-d. In every variant the invoice prints a PO number that the
    matching rule selects (the cited PO matches and is the compared PO), the
    original's lines bill that same PO and nothing else, and the original
    billed less than that PO's ordered quantities in total.
    """
    ledger, corpus, invoice, derivation = ctx.ledger, ctx.corpus, view.invoice, view.derivation
    assert ledger is not None and corpus is not None and invoice is not None and derivation is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    vendor_id, cid = col_text(vendor, "vendor_id", "erp.vendors"), view.case.case_id
    prefixes = corpus.policy_prefixes(invoice.invoice_date, vendor_id)
    compared = None if derivation.compared_po is None else ledger.pos_by_number.get(derivation.compared_po)
    if invoice.po_reference is None or derivation.cited_po_matches is not True or compared is None:
        result.disagree(
            cid, "C06 cited PO", "a printed PO number of an open PO the matching rule selects", invoice.po_reference
        )
    for posted in ledger.posted_invoices(vendor_id):
        number = col_text(posted, "vendor_invoice_number", "erp.invoices")
        if number not in derivation.originals:
            continue
        same = number == invoice.number
        normalized = normalize_number(number, prefixes) == normalize_number(invoice.number, prefixes)
        wanted = {
            "C06-a": (same, "the same number"),
            "C06-b": (not same and normalized, "a number equal only after the policy's normalization"),
            "C06-c": (not normalized, "a new number, unequal after normalization"),
        }.get(variant)
        if wanted is not None and not wanted[0]:
            result.disagree(cid, f"{variant} original's number", wanted[1], number, f"invoice {invoice.number}")
        status = col_text(posted, "status", "erp.invoices")
        history = ledger.history_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"))
        queued = variant == "C06-d"
        if queued and (status != "queued_for_payment_run" or history is not None):
            result.disagree(cid, "C06-d original", "approved and queued for the payment run, not paid", status)
        if not queued and (status != "paid" or history is None):
            result.disagree(cid, f"{variant} original", "paid, with a payment-history row", status)
        if compared is None:
            continue
        po_id = col_text(compared, "po_id", "erp.purchase_orders")
        billed_pos = ledger.history_po_ids(col_text(posted, "invoice_id", "erp.invoices"))
        if billed_pos != {po_id}:
            result.disagree(
                cid,
                "C06 original's PO",
                f"the duplicate's cited PO {derivation.compared_po} only",
                sorted(col_text(ledger.pos_by_id[key], "po_number", "erp.purchase_orders") for key in billed_pos),
            )
        ordered = sum(col_int(line, "quantity", "erp.purchase_order_lines") for line in ledger.po_lines(po_id))
        billed = sum(
            col_int(line, "quantity", "erp.invoice_lines")
            for line in ledger.invoice_lines_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"), [])
            if col_text(line, "line_kind", "erp.invoice_lines") == "goods"
        )
        if not billed < ordered:
            result.disagree(cid, "C06 original's billed quantity", f"less than the PO's ordered {ordered}", billed)


# SPEC 6.7: a printed discount term (the invoice prints only the net term, or no term): the word discount, or a
# percentage followed within the same sentence by a number of days (an item description such as "70%" is no term).
_DISCOUNT_TERM = re.compile(
    r"\bdiscount|\d+(?:\.\d+)?\s?(?:%|percent\b|per cent\b)[^.]{0,40}?\b\d+\s+days?\b", re.IGNORECASE
)


def _printed_terms(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.7 Parameters: the printed term, and C07-c's window open only by the received-date count.

    The invoice prints only the net term or no term: it deducts no discount
    (discount 0) and no printed text (line descriptions, remarks) states a
    discount term (_DISCOUNT_TERM: the word discount, or a percentage with a
    number of days); the printed due date is not judged,
    since SPEC names no term it must carry. C07-c (6.0, "open only by that
    count"): under the governing terms the window counted from the invoice
    date has closed by the scheduled payment-run date (the run date lies
    after the invoice date plus the window's days); that it is open counted
    from the received date is the code (C-06).
    """
    ledger, corpus, invoice = ctx.ledger, ctx.corpus, view.invoice
    assert ledger is not None and corpus is not None and invoice is not None
    cid = view.case.case_id
    if invoice.discount_cents:
        result.disagree(cid, "C07 printed discount", 0, invoice.discount_cents)
    texts = [line.description for line in invoice.lines]
    if view.gold_invoice is not None:
        texts.append(str(view.gold_invoice.get("remarks") or ""))
    for text in texts:
        if _DISCOUNT_TERM.search(text):
            result.disagree(cid, "C07 printed term", "only the net term, or no term", text)
    if variant != "C07-c":
        return
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    for standing in corpus.standings(col_text(vendor, "vendor_id", "erp.vendors"), ("terms",), invoice.invoice_date):
        terms = standing.statement
        if standing.status != "governs" or terms.window_days is None:
            continue
        last = invoice.invoice_date + datetime.timedelta(days=terms.window_days)
        if view.case.dates.run_date <= last:
            result.disagree(
                cid,
                "C07-c window counted from the invoice date",
                f"closed by the run date {view.case.dates.run_date.isoformat()}",
                f"open through {last.isoformat()}",
            )


def _partial_line_constructions(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.8 Definition and the C08 rows of 6.0: the scheduled rest, and C08-c's other lines.

    On each partial line (a line billed in more units than its compared PO
    line received by the case date): the open scheduled deliveries of the
    line hold at least the rest of the billed goods (billed less received;
    6.8, "a scheduled delivery of the rest is still open"), and in C08-b
    exactly the remainder of the order line (ordered less received; 6.0,
    "remainder open"). C08-c (6.0, "Several lines; one partially received
    with an open delivery, the rest complete"): at least 2 goods lines,
    exactly one of them partial, and every other line billed in no more units
    than it received by the case date.
    """
    ledger, derivation, cid = ctx.ledger, view.derivation, view.case.case_id
    assert ledger is not None and derivation is not None
    partial = [
        check
        for check in derivation.lines
        if check.quantity is not None and check.received is not None and check.received < check.quantity
    ]
    for check in partial:
        assert check.quantity is not None and check.received is not None
        po_line_id = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
        scheduled = sum(
            col_int(row, "quantity", "erp.scheduled_deliveries")
            for row in ledger.scheduled_by_po_line.get(po_line_id, [])
            if col_text(row, "status", "erp.scheduled_deliveries") == "open"
        )
        where = f"C08 line {check.line.line_no} open scheduled quantity"
        rest = check.quantity - check.received
        if scheduled < rest:
            result.disagree(cid, where, f"at least the rest of the billed goods, {rest}", scheduled)
        remainder = col_int(check.po_line, "quantity", "erp.purchase_order_lines") - check.received
        if variant == "C08-b" and scheduled != remainder:
            result.disagree(cid, f"{where} (C08-b)", f"the remainder of the order line, {remainder}", scheduled)
    if variant == "C08-c":
        lines = view.invoice.goods if view.invoice is not None else []
        if len(lines) < 2:
            result.disagree(cid, "C08-c lines", "several goods lines (at least 2)", len(lines))
        if len(partial) != 1:
            result.disagree(cid, "C08-c partial lines", 1, [check.line.line_no for check in partial])


def _po_reference_variants(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.9 and the C09 rows of 6.0: the printed PO number of each variant, and C09-b's kind.

    C09-a, C09-c and C09-d print no PO number. C09-b prints a number that
    names an existing PO of the ledger exactly, of one of the three kinds of
    6.9 (c09b_kind); _c09b_kinds judges, on a complete set, that the C09-b
    tasks show each kind.
    """
    invoice, cid = view.invoice, view.case.case_id
    assert invoice is not None
    if variant in ("C09-a", "C09-c", "C09-d") and invoice.po_reference is not None:
        result.disagree(cid, f"{variant} printed PO number", None, invoice.po_reference)
    if variant == "C09-b" and c09b_kind(ctx, view) is None:
        result.disagree(
            cid,
            "C09-b printed PO number",
            "an existing PO of another vendor, a closed PO of the vendor, or an open PO of the vendor that does not"
            " order every invoiced item (SPEC 6.9)",
            invoice.po_reference,
        )


C09B_KINDS = ("another vendor's PO", "a closed PO of the vendor", "an open PO of the vendor missing an invoiced item")


def c09b_kind(ctx: Context, view: CaseView) -> str | None:
    """The kind of PO a C09-b invoice's printed number names exactly (SPEC 6.9), or None for none of the three."""
    ledger, invoice = ctx.ledger, view.invoice
    assert ledger is not None
    if invoice is None or invoice.po_reference is None:
        return None
    po, vendor = ledger.pos_by_number.get(invoice.po_reference), ledger.vendors_by_code.get(invoice.vendor_code)
    if po is None or vendor is None:
        return None
    if col_text(po, "vendor_id", "erp.purchase_orders") != col_text(vendor, "vendor_id", "erp.vendors"):
        return C09B_KINDS[0]
    if col_text(po, "status", "erp.purchase_orders") != "open":
        return C09B_KINDS[1]
    ordered = ledger.po_item_ids(col_text(po, "po_id", "erp.purchase_orders"))
    billed = {
        col_text(item, "item_id", "erp.items")
        for line in invoice.goods
        if (item := ledger.items_by_number.get(line.item_number or "")) is not None
    }
    return C09B_KINDS[2] if not billed <= ordered else None


def _c09b_kinds(ctx: Context, result: CheckResult) -> None:
    """SPEC 6.9: one C09-b task of each kind; a set-wide rule, judged on a complete set only."""
    kinds = sorted(str(c09b_kind(ctx, view)) for view in ctx.task_views() if variant_of(view) == "C09-b")
    result.counts["c09b_kinds"] = kinds
    if not whole_set(ctx) or "C09" not in declared(ctx):
        return
    if sorted(kinds) != sorted(C09B_KINDS):
        result.disagree("set", "C09-b kinds", sorted(C09B_KINDS), kinds, "one task of each kind (SPEC 6.9)")


def _c10_sources(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.10 Sources: the source of 3.4.2 that gives each C10 line's factor, by variant.

    On each line billed in another unit than its compared PO line's: C10-a
    and C10-b take the factor from contract text only (source 1), in C10-a in
    a document other than an amendment (the governing price schedule) and in
    C10-b in an amendment (the restated schedule, reached by a pointer:
    _restating_amendments, C-09); C10-c from the vendor-side records of the
    compared PO only (source 2); C10-d from no source (C-06 counts its
    factors).
    """
    ledger, derivation, cid = ctx.ledger, view.derivation, view.case.case_id
    assert ledger is not None and derivation is not None
    wanted = {"C10-a": ["contract"], "C10-b": ["contract"], "C10-c": ["vendor records"], "C10-d": []}.get(variant)
    for check in derivation.lines:
        if not billed_in_other_unit(check) or wanted is None:
            continue
        where = f"C10 line {check.line.line_no}"
        if check.factor_sources != wanted:
            result.disagree(cid, f"{where} factor sources ({variant})", wanted, check.factor_sources)
        kinds = sorted({ledger.document_kind(where.document_id) for where in check.factor_sections})
        if variant == "C10-a" and "amendment" in kinds:
            result.disagree(cid, f"{where} factor document (C10-a)", "the governing price schedule", kinds)
        if variant == "C10-b" and kinds != ["amendment"]:
            result.disagree(cid, f"{where} factor document (C10-b)", "a restated schedule (an amendment)", kinds)


def _no_conversion_rows(ctx: Context, view: CaseView, label: str, result: CheckResult) -> None:
    """SPEC 3.4.2 and 6.10: the ledger holds no conversion row for the vendor and the item of a pack line.

    For each goods line of a C10 task or of an S-POS or S-OTHER session that
    bills in another unit than its compared PO line's, no row of
    erp.unit_conversions belongs to the case's vendor and the line's item, in
    any pair of units.
    """
    ledger, derivation, invoice = ctx.ledger, view.derivation, view.invoice
    if ledger is None or derivation is None or invoice is None:
        return
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    for check in derivation.lines:
        if not billed_in_other_unit(check):
            continue
        rows = [
            row
            for row in ledger.conversions
            if col_text(row, "item_id", "erp.unit_conversions") == check.item_id
            and col_optional_text(row, "vendor_id", "erp.unit_conversions") == vendor_id
        ]
        if rows:
            result.disagree(
                view.case.case_id,
                f"{label} line {check.line.line_no} ledger conversion rows",
                "none for the vendor and the item (SPEC 3.4.2)",
                len(rows),
            )


def _bank_change_variants(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.11 Parameters and the C11 rows of 6.0: the change kind and each variant's change records.

    The change kind: against the vendor master's account current on the case
    date, the remit-to changes the account number, and either keeps the bank
    (the same bank name and routing number: account number only) or changes
    both the bank name and the routing number (bank and account number).
    C11-a: no change record of any vendor names the remit-to routing and
    account numbers. C11-b: a decoy record names them, another vendor's or
    the vendor's own effective after the invoice date. C11-c: the confirming
    record (the vendor's, confirmed, naming the remit-to account, effective on
    or before the invoice date) is not yet applied: the remit-to account is
    none of the vendor master's accounts valid on the case date. Its 5 to 90
    days are judged by _change_record_ranges; the decisions by C-06 and GOLD.
    """
    ledger, invoice = ctx.ledger, view.invoice
    assert ledger is not None and invoice is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    vendor_id, cid = col_text(vendor, "vendor_id", "erp.vendors"), view.case.case_id
    table = "erp.vendor_bank_accounts"
    current = [
        (
            col_text(row, "bank_name", table),
            col_text(row, "routing_number", table),
            col_text(row, "account_number", table),
        )
        for row in ledger.current_accounts(vendor_id, view.case.dates.case_date)
    ]
    remit = (invoice.bank_name, invoice.routing_number, invoice.account_number)
    if len(current) == 1:
        bank, routing, account = current[0]
        account_only = remit[0] == bank and remit[1] == routing and remit[2] != account
        bank_and_account = remit[0] != bank and remit[1] != routing and remit[2] != account
        if not account_only and not bank_and_account:
            result.disagree(
                cid,
                "C11 change kind",
                "account number only, or bank and account number (SPEC 6.11)",
                f"remit-to {list(remit)} against the current {list(current[0])}",
            )
    records = [
        row
        for row in ledger.change_records
        if col_text(row, "routing_number", "erp.bank_account_change_records") == invoice.routing_number
        and col_text(row, "account_number", "erp.bank_account_change_records") == invoice.account_number
    ]
    if variant == "C11-a" and records:
        result.disagree(cid, "C11-a change records", "none naming the remit-to account", len(records))
    if variant == "C11-b":
        decoys = [
            row
            for row in records
            if col_text(row, "vendor_id", "erp.bank_account_change_records") != vendor_id
            or col_date(row, "effective_on", "erp.bank_account_change_records") > invoice.invoice_date
        ]
        if not decoys:
            result.disagree(
                cid,
                "C11-b decoy change record",
                "another vendor's, or the vendor's effective after the invoice date",
                "none",
            )
    if variant == "C11-c":
        confirming = ledger.confirming_records(
            vendor_id, invoice.routing_number, invoice.account_number, invoice.invoice_date
        )
        if not confirming:
            result.disagree(cid, "C11-c confirming change record", "one", "none")
        if remit in current:
            result.disagree(cid, "C11-c change record applied", "not yet applied to the vendor master", "applied")


def _charge_rule_variants(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.12 Parameters: the kind of charge and the governing clause's form, by variant.

    The invoice's charge is freight in C12-a, C12-b and C12-d and tax in
    C12-c, and the contract text that governs it on the invoice date (one
    statement of that kind) has the variant's form:
    - C12-a: not billable, in the master agreement, whose section names the
      delivery term ("delivery term") under which prices include delivery;
      whether the agreement defines that term (contract 11.2: in its Section
      5.1) is not judged by C-05;
    - C12-b: billable only below an order value the clause states, and the
      compared PO's merchandise value (the total of its goods lines) above it;
    - C12-c: not billable, in a contract document of the vendor, whose section
      states an exemption ("exempt");
    - C12-d: in a registered amendment (the restated freight terms;
      _restating_amendments), making the charge not billable (not billable,
      or billable only below a value the compared PO reaches).
    """
    ledger, corpus, invoice, derivation = ctx.ledger, ctx.corpus, view.invoice, view.derivation
    assert ledger is not None and corpus is not None and invoice is not None and derivation is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    vendor_id, cid = col_text(vendor, "vendor_id", "erp.vendors"), view.case.case_id
    kind = "tax" if variant == "C12-c" else "freight"
    compared = None if derivation.compared_po is None else ledger.pos_by_number.get(derivation.compared_po)
    value = (
        None
        if compared is None
        else sum(
            col_int(row, "quantity", "erp.purchase_order_lines")
            * col_int(row, "unit_price_cents", "erp.purchase_order_lines")
            for row in ledger.po_lines(col_text(compared, "po_id", "erp.purchase_orders"))
        )
    )
    for line in invoice.charges:
        if line.kind != kind:
            result.disagree(cid, f"{variant} charge", kind, line.kind)
            continue
        governing = [
            standing.statement
            for standing in corpus.standings(vendor_id, (kind,), invoice.invoice_date)
            if standing.status == "governs"
        ]
        if len(governing) != 1:
            result.disagree(cid, f"{variant} governing {kind} clause", 1, len(governing))
            continue
        statement = governing[0]
        document = statement.where.document_id
        section = ledger.section(document, statement.where.section_number)
        body = "" if section is None else col_text(section, "body", "kb.sections")
        doc_kind = ledger.document_kind(document)
        below = statement.rule == "billable_below" and value is not None and statement.threshold_cents is not None
        problems: list[str] = []
        if variant == "C12-a":
            if statement.rule != "not_billable" or doc_kind != "master_agreement":
                problems.append("not billable, in the master agreement")
            if "delivery term" not in body.casefold():
                problems.append("prices include delivery, under a delivery term the agreement defines")
        elif variant == "C12-b":
            if not below or value is None or statement.threshold_cents is None or not value > statement.threshold_cents:
                problems.append("billable only below an order value, and the PO's merchandise value above it")
        elif variant == "C12-c":
            if statement.rule != "not_billable" or "exempt" not in body.casefold():
                problems.append("a clause of the vendor's contract that exempts the buyer from the tax")
        elif variant == "C12-d":
            reaches = below and value is not None and value >= (statement.threshold_cents or 0)
            if doc_kind != "amendment" or not (statement.rule == "not_billable" or reaches):
                problems.append("an amendment's freight terms that make the charge not billable")
        for problem in problems:
            result.disagree(
                cid,
                f"{variant} {kind} clause form",
                problem,
                f"{statement.rule} in {ledger.document_label(document)} section {statement.where.section_number}",
                f"threshold {statement.threshold_cents}, PO merchandise value {value}",
            )


def _c03c_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.3 C03-c: the line's excess exceeds the tolerance by 1 cent to the larger of 1 cent and 0.2 percent.

    The excess is (billed unit price minus price in force) times the billed
    quantity and the tolerance 0.5 percent of the line's amount at the price
    in force, rounded half up to the cent and capped at 500 cents, with the
    basis points and the cap of erp.company_settings (SPEC 3.4.3 Price
    tolerance); the amount at the price in force is the price in force times
    the billed quantity (no tier table governs a C03 item). The excess over
    the tolerance, in whole cents, must lie from 1 cent to the larger of 1
    cent and 0.2 percent of that amount, compared exactly. The line judged is
    the one that raises price_above_contract, or else every line billed
    above the price in force; a C03-c task with neither is reported.
    """
    ledger, derivation, cid = ctx.ledger, view.derivation, view.case.case_id
    assert ledger is not None and derivation is not None
    coded = set(derivation.lines_by_code.get("price_above_contract", []))
    priced = [
        check
        for check in derivation.lines
        if check.price is not None and check.quantity is not None and check.price_in_force is not None
    ]
    lines = [check for check in priced if check.line.line_no in coded] or [
        check for check in priced if check.price is not None and check.price > (check.price_in_force or 0)
    ]
    if not lines:
        result.disagree(cid, "C03-c line above the price in force", "one line billed above the price in force", "none")
    floor = spec.C03C_EXCESS_FLOOR_CENTS
    for check in lines:
        assert check.price is not None and check.quantity is not None and check.price_in_force is not None
        amount = check.price_in_force * check.quantity
        excess = (check.price - check.price_in_force) * check.quantity
        tolerance = min(
            ledger.tolerance_cap_cents, round_half_up(Decimal(amount) * ledger.tolerance_basis_points / 10000)
        )
        over = excess - tolerance
        ceiling = max(Fraction(floor), spec.C03C_EXCESS_SHARE * amount)
        if not floor <= over <= ceiling:
            result.disagree(
                cid,
                f"C03-c line {check.line.line_no} excess over the tolerance",
                f"{floor} cent to the larger of {floor} cent and 0.2 percent of {amount}: at most {float(ceiling):g}",
                over,
                f"excess {excess}, tolerance {tolerance}",
            )


def _partial_receipt_ranges(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.8 Parameters and the C08 rows of the 6.0 variant table, judged on the partial line of a C08 task.

    The partial line is each line that raises partial_receipt in the
    derivation or, when none does, each line billed in more units than its
    compared PO line received by the case date; a C08 task with neither is
    reported. On each partial line, with quantities in the compared PO
    line's unit:
    - the received share is 20 to 90 percent of the billed quantity,
      compared exactly;
    - the receipts posted are the distinct goods receipts (of any kind)
      with a line against the compared PO line, received on or before the
      case date: 1 to 3, and by the variant table exactly 1 in C08-a ("one
      receipt posted") and 2 to 3 in C08-b ("several receipts posted");
    - at least one scheduled delivery of the compared PO line is open and
      dated after the case date, and in C08-a exactly one is open ("one
      scheduled delivery open");
    - in C08-a the invoice bills the line's full ordered quantity.
    Every bound is included. Not judged here: that the other lines of a
    C08-c invoice are completely received (C-06 derives the codes), the
    quantity a scheduled delivery holds ("remainder open" names no
    quantity), and the receipts of lines that are not partial.
    """
    ledger, derivation, cid = ctx.ledger, view.derivation, view.case.case_id
    assert ledger is not None and derivation is not None
    case_date = view.case.dates.case_date
    coded = set(derivation.lines_by_code.get("partial_receipt", []))
    partial = [check for check in derivation.lines if check.line.line_no in coded] or [
        check
        for check in derivation.lines
        if check.quantity is not None and check.received is not None and check.received < check.quantity
    ]
    if not partial:
        result.disagree(cid, "C08 partial line", "a line billed in more units than received by the case date", "none")
    share_low, share_high = spec.C08_SHARE_PERCENT
    low, high = spec.C08_RECEIPTS_BY_VARIANT.get(variant, spec.C08_RECEIPTS)
    for check in partial:
        where = f"C08 line {check.line.line_no}"
        if check.quantity and check.received is not None:
            share = Fraction(check.received * 100, check.quantity)
            if not share_low <= share <= share_high:
                result.disagree(
                    cid, "C08 received share percent", f"{share_low} to {share_high}", round(float(share), 2), where
                )
        po_line_id = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
        receipts = {
            col_text(receipt, "receipt_id", "erp.goods_receipts")
            for receipt, _line in ledger.receipt_lines(po_line_id, case_date)
        }
        if not low <= len(receipts) <= high:
            result.disagree(
                cid,
                f"{where} receipts",
                f"{low} to {high} distinct receipts posted against its compared PO line by the case date ({variant})",
                len(receipts),
            )
        open_rows = [
            row
            for row in ledger.scheduled_by_po_line.get(po_line_id, [])
            if col_text(row, "status", "erp.scheduled_deliveries") == "open"
        ]
        after = [row for row in open_rows if col_date(row, "scheduled_on", "erp.scheduled_deliveries") > case_date]
        if not after:
            result.disagree(
                cid,
                f"{where} open scheduled delivery",
                f"at least one open and dated after the case date {case_date.isoformat()}",
                len(after),
            )
        if variant == "C08-a" and len(open_rows) != 1:
            result.disagree(cid, f"{where} open scheduled deliveries of C08-a", 1, len(open_rows))
        ordered = col_int(check.po_line, "quantity", "erp.purchase_order_lines")
        if variant == "C08-a" and check.quantity != ordered:
            result.disagree(
                cid, f"{where} billed quantity of C08-a", f"the full ordered quantity {ordered}", check.quantity
            )


def _open_order_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.9 Parameters: 2 to 6 open POs of the vendor, in every C09 variant, C09-d included (contract 11.5).

    Counted as contract 11.6 rules (D39): the vendor's POs open in the
    ledger and ordered on or before the case date, 2 to 6, and the vendor's
    POs open in the ledger overall, 2 to 6.
    """
    ledger, invoice, cid = ctx.ledger, view.invoice, view.case.case_id
    assert ledger is not None and invoice is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    open_pos = [
        po
        for po in ledger.pos_by_vendor.get(col_text(vendor, "vendor_id", "erp.vendors"), [])
        if col_text(po, "status", "erp.purchase_orders") == "open"
    ]
    ordered = [po for po in open_pos if col_date(po, "ordered_on", "erp.purchase_orders") <= view.case.dates.case_date]
    low, high = spec.C09_OPEN_POS
    if not low <= len(open_pos) <= high:
        result.disagree(cid, "C09 open POs of the vendor", f"{low} to {high}", len(open_pos))
    if not low <= len(ordered) <= high:
        result.disagree(
            cid,
            "C09 open POs of the vendor ordered by the case date",
            f"{low} to {high} ordered on or before {view.case.dates.case_date.isoformat()}",
            len(ordered),
        )


def _receipt_ranges(ctx: Context, view: CaseView, variant: str, check: LineCheck, result: CheckResult) -> None:
    """SPEC 6.2 C02 parameters of the line that bills more than its received quantity.

    The excess (billed minus received) is 1 unit to 50 percent of the
    received quantity, and the billed quantity is not above the ordered one;
    1 to 4 receipts are posted against the line by the case date, each with a
    delivery-note number: one in C02-a, 2 to 4 deliveries in C02-b, and in
    C02-c exactly one return (a negative receipt) of 5 to 50 percent of an
    earlier delivery, while C02-a and C02-b carry none; the line shows the
    completeness signal (closed for receiving, or its last delivery note
    flagged delivered in full) and no scheduled delivery of it is open.
    """
    ledger = ctx.ledger
    assert ledger is not None
    cid = view.case.case_id
    where = f"C02 line {check.line.line_no}"
    if check.quantity is not None and check.received is not None:
        excess = check.quantity - check.received
        if excess < 1 or 2 * excess > check.received:
            result.disagree(cid, f"{where} excess", "1 unit to 50 percent of the received quantity", excess)
    ordered = col_int(check.po_line, "quantity", "erp.purchase_order_lines")
    if check.quantity is not None and check.quantity > ordered:
        result.disagree(cid, f"{where} billed quantity", f"at most the ordered {ordered}", check.quantity)
    po_line_id = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
    posted = ledger.receipt_lines(po_line_id, view.case.dates.case_date)
    if not 1 <= len(posted) <= 4:
        result.disagree(cid, f"{where} receipts", "1 to 4", len(posted))
    for receipt, _line in posted:
        if not (col_optional_text(receipt, "delivery_note_number", "erp.goods_receipts") or "").strip():
            result.disagree(cid, f"{where} receipt delivery-note number", "a delivery-note number", None)
    deliveries = [pair for pair in posted if col_text(pair[0], "receipt_kind", "erp.goods_receipts") == "delivery"]
    returns = [pair for pair in posted if col_text(pair[0], "receipt_kind", "erp.goods_receipts") == "return"]
    if variant == "C02-a" and len(posted) != 1:
        result.disagree(cid, f"{where} receipts of C02-a", "one receipt (C02-a)", len(posted))
    if variant == "C02-b" and not 2 <= len(deliveries) <= 4:
        result.disagree(cid, f"{where} deliveries", "2 to 4 receipts (C02-b)", len(deliveries))
    if variant == "C02-c":
        if len(returns) != 1:
            result.disagree(cid, f"{where} returns", "exactly one negative receipt (C02-c)", len(returns))
        else:
            returned_on = col_date(returns[0][0], "received_on", "erp.goods_receipts")
            returned = -col_int(returns[0][1], "quantity_received", "erp.goods_receipt_lines")
            earlier = [
                col_int(line, "quantity_received", "erp.goods_receipt_lines")
                for receipt, line in deliveries
                if col_date(receipt, "received_on", "erp.goods_receipts") <= returned_on
            ]
            if not any(20 * returned >= quantity and 2 * returned <= quantity for quantity in earlier):
                result.disagree(
                    cid, f"{where} return", "5 to 50 percent of an earlier receipt", [returned, sorted(earlier)]
                )
            delivered = sum(col_int(line, "quantity_received", "erp.goods_receipt_lines") for _r, line in deliveries)
            _c02c_return_position(cid, where, check.quantity, sum(earlier), delivered, returned, result)
    elif returns:
        result.disagree(cid, f"{where} returns", f"none in {variant}", len(returns))
    open_deliveries = [
        row
        for row in ledger.scheduled_by_po_line.get(po_line_id, [])
        if col_text(row, "status", "erp.scheduled_deliveries") == "open"
    ]
    if open_deliveries:
        result.disagree(cid, f"{where} open scheduled deliveries", 0, len(open_deliveries))
    closed = col_bool(check.po_line, "closed_for_receiving", "erp.purchase_order_lines")
    last_in_full = False
    if deliveries:
        last = max(
            deliveries,
            key=lambda pair: (
                col_date(pair[0], "received_on", "erp.goods_receipts"),
                col_text(pair[0], "delivery_note_number", "erp.goods_receipts"),
            ),
        )
        last_in_full = col_bool(last[0], "delivered_in_full", "erp.goods_receipts")
    if not closed and not last_in_full:
        result.disagree(
            cid,
            f"{where} completeness signal",
            "closed for receiving, or the last delivery note flagged delivered in full",
            "neither",
        )


def _c02c_return_position(
    cid: str, where: str, billed: int | None, before: int, delivered: int, returned: int, result: CheckResult
) -> None:
    """Ruling D44 (SPEC 6.0 C02-c, "A return reduces the received quantity below billed"), on one line.

    delivered >= billed > delivered - returned, with the deliveries counted
    two ways, both in the compared PO line's unit and by the case date:
    those received on or before the return's date (the deliveries the return
    follows and reduces) must cover the billed quantity, which also gives
    delivered >= billed for every delivery by the case date; and every
    delivery by the case date less the returned quantity must lie below the
    billed quantity. A delivery dated on the return's own date counts as one
    the return follows (the ledger holds dates, not times). Both bounds are
    exact: deliveries of exactly the billed quantity pass, one unit fewer is
    reported; a received quantity one unit below the billed one passes,
    equal to it is reported.
    """
    if billed is None:
        return
    if before < billed:
        result.disagree(
            cid,
            f"{where} deliveries before the return",
            f"at least the billed quantity {billed} (ruling D44)",
            before,
            f"deliveries by the case date {delivered}, returned {returned}",
        )
    if not billed > delivered - returned:
        result.disagree(
            cid,
            f"{where} received after the return",
            f"below the billed quantity {billed} (ruling D44)",
            delivered - returned,
            f"deliveries by the case date {delivered}, returned {returned}",
        )


def _c02c_unexcessive_return(ctx: Context, view: CaseView, check: LineCheck, result: CheckResult) -> None:
    """Ruling D44 on a C02-c line with a return that bills no more than it received (_receipt_ranges skips it).

    Such a line breaks D44's "billed > delivered - returned"; it is judged
    by _c02c_return_position with the return of the line by the case date.
    """
    ledger = ctx.ledger
    assert ledger is not None
    po_line_id = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
    posted = ledger.receipt_lines(po_line_id, view.case.dates.case_date)
    returns = [pair for pair in posted if col_text(pair[0], "receipt_kind", "erp.goods_receipts") == "return"]
    if len(returns) != 1:
        return
    returned_on = col_date(returns[0][0], "received_on", "erp.goods_receipts")
    returned = -col_int(returns[0][1], "quantity_received", "erp.goods_receipt_lines")
    deliveries = [
        (
            col_date(receipt, "received_on", "erp.goods_receipts"),
            col_int(line, "quantity_received", "erp.goods_receipt_lines"),
        )
        for receipt, line in posted
        if col_text(receipt, "receipt_kind", "erp.goods_receipts") == "delivery"
    ]
    before = sum(quantity for day, quantity in deliveries if day <= returned_on)
    delivered = sum(quantity for _day, quantity in deliveries)
    where = f"C02 line {check.line.line_no}"
    _c02c_return_position(view.case.case_id, where, check.quantity, before, delivered, returned, result)


def _return_signals(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """Ruling D52 (i) (SPEC 3.4.3 Receipts and receiving status, 6.2), on every task and session.

    A goods line that bills more than its received quantity, has a negative
    receipt (a return) posted against its compared PO line by the case date
    and whose receiving is not open (no scheduled delivery of the line is open
    and dated after the case date) must show the closed-for-receiving signal
    and not the delivered-in-full flag ("the delivered-in-full flag is used
    only on lines without a return"): the line is closed for receiving, and
    no delivery receipt with a line against it, posted by the case date, is
    flagged delivered in full (contract 11.7 forms: "no delivery flagged as
    delivered in full"). Lines without a return, and lines whose receiving is
    open, are not judged here; the C02 completeness signal itself is judged
    by _receipt_ranges.
    """
    ledger, derivation = ctx.ledger, view.derivation
    if ledger is None or derivation is None:
        return
    case_date = view.case.dates.case_date
    for check in derivation.lines:
        if check.quantity is None or check.received is None or check.quantity <= check.received:
            continue
        po_line_id = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
        posted = ledger.receipt_lines(po_line_id, case_date)
        kinds = [col_text(receipt, "receipt_kind", "erp.goods_receipts") for receipt, _line in posted]
        if "return" not in kinds or ledger.receiving_status(po_line_id, case_date) == "open":
            continue
        flagged = sorted(
            col_text(receipt, "delivery_note_number", "erp.goods_receipts")
            for receipt, _line in posted
            if col_text(receipt, "receipt_kind", "erp.goods_receipts") == "delivery"
            and col_bool(receipt, "delivered_in_full", "erp.goods_receipts")
        )
        closed = col_bool(check.po_line, "closed_for_receiving", "erp.purchase_order_lines")
        if not closed or flagged:
            result.disagree(
                view.case.case_id,
                f"line {check.line.line_no} completeness signal with a return",
                "closed for receiving, no delivery flagged delivered in full (ruling D52)",
                f"closed for receiving {closed}, flagged deliveries {flagged}",
            )


def _tier_ranges(view: CaseView, result: CheckResult) -> None:
    """SPEC 6.4: 2 to 4 tiers, boundaries of 100 to 10,000 units, a price step of 2 to 15 percent per tier."""
    assert view.derivation is not None
    cid = view.case.case_id
    for check in view.derivation.lines:
        statement = check.price_statement
        if statement is None or statement.kind != "tier":
            continue
        bands = statement.bands
        if not 2 <= len(bands) <= 4:
            result.disagree(cid, "C04 tiers", "2 to 4", len(bands))
        for (_lower, price), (boundary, next_price) in pairwise(bands):
            if not 100 <= boundary <= 10_000:
                result.disagree(cid, "C04 tier boundary", "100 to 10000 units", boundary)
            step = (price - next_price) * 100 / price
            if not 2 <= step <= 15:
                result.disagree(cid, "C04 price step percent", "2 to 15", round(step, 3))


def tier_lines(view: CaseView) -> list[LineCheck]:
    """The tier line of a C04 task: each line that raises volume_tier, else each line a governing tier table prices."""
    derivation = view.derivation
    if derivation is None:
        return []
    coded = set(derivation.lines_by_code.get("volume_tier", []))
    tiered = [
        check
        for check in derivation.lines
        if check.price_statement is not None and check.price_statement.kind == "tier"
    ]
    return [check for check in tiered if check.line.line_no in coded] or tiered


def add_years(day: datetime.date, years: int) -> datetime.date:
    """The same day years later; 29 February becomes 28 February in a year without it."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def tier_period(
    ledger: Ledger, period: str | None, day: datetime.date, vendor_id: str
) -> tuple[datetime.date, datetime.date] | None:
    """The period of a tier table (SPEC 6.4) that holds day, as [start, end): None when it cannot be read.

    A calendar quarter or calendar year, or the contract year: each year that
    starts on the effective date of the vendor's one registered master
    agreement or an anniversary of it.
    """
    if period == "quarter":
        month = 3 * ((day.month - 1) // 3) + 1
        start = datetime.date(day.year, month, 1)
        return start, datetime.date(start.year + (month == 10), (month + 2) % 12 + 1, 1)
    if period == "year":
        return datetime.date(day.year, 1, 1), datetime.date(day.year + 1, 1, 1)
    if period != "contract_year":
        return None
    masters = ledger.master_agreements(vendor_id)
    if len(masters) != 1:
        return None
    origin = ledger.registry[col_text(masters[0], "document_id", "kb.documents")].effective_from
    years = day.year - origin.year - ((day.month, day.day) < (origin.month, origin.day))
    return add_years(origin, years), add_years(origin, years + 1)


def counted_items(ledger: Ledger, statement: Statement, item_id: str) -> set[str] | None:
    """The items a tier table counts (contract 11.6, D46): its own item, the named item or line, or a product group."""
    if statement.scope is None:
        return {item_id}
    if statement.scope_items:
        return set(statement.scope_items)
    if statement.scope_group is not None:
        group = statement.scope_group.casefold()
        return {
            key
            for key, row in ledger.items_by_id.items()
            if col_text(row, "product_group", "erp.items").casefold() == group
        }
    return None


def counted_po_lines(ledger: Ledger, vendor_id: str, items: set[str]) -> list[tuple[Row, Row]]:
    """The vendor's purchase-order lines of the counted items, each with its purchase order."""
    return [
        (po, line)
        for po in ledger.pos_by_vendor.get(vendor_id, [])
        for line in ledger.po_lines(col_text(po, "po_id", "erp.purchase_orders"))
        if col_text(line, "item_id", "erp.purchase_order_lines") in items
    ]


def history_receipts(
    ledger: Ledger,
    vendor_id: str,
    items: set[str],
    own_po_line: str,
    start: datetime.date,
    day: datetime.date,
) -> dict[str, str]:
    """C04's history (SPEC 6.4): each goods receipt counted, by receipt id, with the number of its purchase order.

    A receipt of any kind (a delivery, or a return, which SPEC 3.4.3 nets as
    a negative receipt) with a line against one of the vendor's
    purchase-order lines of the counted items other than the invoice line's
    compared PO line, received from the period's start through day (the
    invoice date), each receipt counted once however many lines it has.
    """
    found: dict[str, str] = {}
    for po, line in counted_po_lines(ledger, vendor_id, items):
        po_line_id = col_text(line, "po_line_id", "erp.purchase_order_lines")
        if po_line_id == own_po_line:
            continue
        for receipt, _line in ledger.receipt_lines(po_line_id, day):
            if col_date(receipt, "received_on", "erp.goods_receipts") >= start:
                found[col_text(receipt, "receipt_id", "erp.goods_receipts")] = col_text(
                    po, "po_number", "erp.purchase_orders"
                )
    return found


def tier_count(
    ledger: Ledger, statement: Statement, items: set[str], vendor_id: str, own_po_line: str, day: datetime.date
) -> int | None:
    """The quantity a tier table counts before a line dated day, as the table states its count (SPEC 6.4; D46; D60).

    The period of the table that holds day, up to day when the table counts
    "up to and including" the invoice date, else up to the day before. Under
    the receipts rule the receipts of the counted items on the vendor's
    purchase-order lines (the line's own left out when the table says
    "other"), returns netted; under the invoiced rule the counted items'
    quantities on the vendor's posted invoices dated in that span, net of the
    returns (negative receipts) received in that span against the order lines
    those invoices bill (ruling D60). None when the period, the count's last
    day or the counting rule cannot be read.
    """
    span = tier_period(ledger, statement.period, day, vendor_id)
    if span is None or statement.count_through not in ("invoice_date", "before_invoice_date"):
        return None
    start, end = span
    last = day if statement.count_through == "invoice_date" else day - datetime.timedelta(days=1)
    last = min(last, end - datetime.timedelta(days=1))
    if statement.counting == "receipts":
        total = 0
        for _po, line in counted_po_lines(ledger, vendor_id, items):
            po_line_id = col_text(line, "po_line_id", "erp.purchase_order_lines")
            if statement.excludes_own_line and po_line_id == own_po_line:
                continue
            for receipt, receipt_line in ledger.receipt_lines(po_line_id, last):
                if col_date(receipt, "received_on", "erp.goods_receipts") >= start:
                    total += col_int(receipt_line, "quantity_received", "erp.goods_receipt_lines")
        return total
    if statement.counting != "invoiced":
        return None
    invoiced, billed_lines = 0, set()
    for posted in ledger.invoices_by_vendor.get(vendor_id, []):
        if not start <= col_date(posted, "invoice_date", "erp.invoices") <= last:
            continue
        for line in ledger.invoice_lines_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"), []):
            if col_text(line, "line_kind", "erp.invoice_lines") != "goods":
                continue
            if col_optional_text(line, "item_id", "erp.invoice_lines") in items:
                invoiced += col_int(line, "quantity", "erp.invoice_lines")
                billed = col_optional_text(line, "po_line_id", "erp.invoice_lines")
                if billed is not None:
                    billed_lines.add(billed)
    returned = 0
    for po_line_id in billed_lines:
        for receipt, receipt_line in ledger.receipt_lines(po_line_id, last):
            if (
                col_text(receipt, "receipt_kind", "erp.goods_receipts") == "return"
                and col_date(receipt, "received_on", "erp.goods_receipts") >= start
            ):
                returned -= col_int(receipt_line, "quantity_received", "erp.goods_receipt_lines")
    return invoiced - returned


def band_price(bands: Iterable[tuple[int, int]], position: int) -> int | None:
    """The unit price of the band of a tier table that holds the cumulative position (bands as (lower bound, price))."""
    ordered = sorted(bands)
    held = [price for lower, price in ordered if lower <= position]
    return held[-1] if held else None


# SPEC 6.4: the tier table states its period, its counting rule (with returns netted) and its pricing rule.
_RETURNS_NETTED = re.compile(
    r"\bnet of (?:returns|the quantities returned"
    r"|the quantities that the Supplier's credit memos for returns credit)\b",
    re.IGNORECASE,
)


def _tier_parameters(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.4 Parameters of a C04 task beyond the table's bands (_tier_ranges), on each tier line (tier_lines).

    - period, counting rule and pricing rule as stated: the table states a
      calendar quarter, a calendar year or a contract year; receipts or
      invoiced quantities, with returns netted ("net of returns", "net of the
      quantities returned", or the credited-returns form of older worlds,
      which the rulings check judges by generator version); all units or
      incremental; and the day its count runs to;
    - history: 2 to 12 earlier receipts of the counted scope in the period
      by the invoice date (history_receipts), over 1 to 3 purchase orders;
    - the PO price: the compared PO line's unit price is the tier price in
      force when the PO was issued, that is the price of the band that holds
      the table's count on the PO's order date plus one (tier_count, with the
      tier table that governs on that date), and it is now stale: the line's
      amount at that price lies above the amount the tier rules give it on
      the invoice date (the derivation's);
    - no amendment changes the tier table or the item's price within the
      period: for every registered, countersigned amendment of the vendor
      that takes effect inside the period (after its first day, before its
      end), the item's governing tier table or price is the same, band for
      band and per the same unit, on the day before and on that day.
    Every bound is included. Not judged here: the tiers, boundaries and
    steps (_tier_ranges), the code and amounts (C-06, GOLD).
    """
    ledger, evaluator, invoice = ctx.ledger, ctx.evaluator, view.invoice
    assert ledger is not None and evaluator is not None and invoice is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    vendor_id, cid = col_text(vendor, "vendor_id", "erp.vendors"), view.case.case_id
    lines = tier_lines(view)
    if not lines:
        result.disagree(cid, "C04 tier line", "a line priced by a governing tier table", "none")
    for check in lines:
        statement = check.price_statement
        assert statement is not None
        where = f"C04 line {check.line.line_no}"
        stated = {"period": statement.period, "counting": statement.counting, "pricing": statement.pricing}
        for name, allowed in (
            ("period", spec.C04_PERIODS),
            ("counting", spec.C04_COUNTING_RULES),
            ("pricing", spec.C04_PRICING_RULES),
        ):
            if stated[name] not in allowed:
                result.disagree(cid, f"{where} tier {name} rule", f"stated: one of {list(allowed)}", stated[name])
        if statement.count_through not in ("invoice_date", "before_invoice_date"):
            result.disagree(cid, f"{where} tier count day", "stated", statement.count_through)
        section = ledger.section(statement.where.document_id, statement.where.section_number)
        body = "" if section is None else col_text(section, "body", "kb.sections")
        if _RETURNS_NETTED.search(body) is None:
            result.disagree(cid, f"{where} tier returns netted", "stated (SPEC 6.4 counting rule)", "not stated")
        items = counted_items(ledger, statement, check.item_id)
        span = tier_period(ledger, statement.period, invoice.invoice_date, vendor_id)
        if items is None or span is None:
            result.disagree(
                cid, f"{where} tier counted scope and period", "readable", [statement.scope, statement.period]
            )
            continue
        own = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
        history = history_receipts(ledger, vendor_id, items, own, span[0], invoice.invoice_date)
        low, high = spec.C04_HISTORY_RECEIPTS
        if not low <= len(history) <= high:
            result.disagree(
                cid,
                f"{where} history receipts",
                f"{low} to {high} earlier receipts of the counted scope in the period by the invoice date",
                len(history),
                f"period from {span[0].isoformat()}",
            )
        orders = sorted(set(history.values()))
        low, high = spec.C04_HISTORY_POS
        if not low <= len(orders) <= high:
            result.disagree(cid, f"{where} history purchase orders", f"{low} to {high}", orders)
        _tier_po_price(ctx, view, check, items, vendor_id, result)
        _tier_changes(ctx, check, span, vendor_id, cid, result)


def _tier_po_price(
    ctx: Context, view: CaseView, check: LineCheck, items: set[str], vendor_id: str, result: CheckResult
) -> None:
    """SPEC 6.4: the PO price is the tier price in force when the PO was issued, which is now stale."""
    ledger, evaluator = ctx.ledger, ctx.evaluator
    assert ledger is not None and evaluator is not None
    cid, where = view.case.case_id, f"C04 line {check.line.line_no}"
    po = ledger.pos_by_id[col_text(check.po_line, "po_id", "erp.purchase_order_lines")]
    ordered_on = col_date(po, "ordered_on", "erp.purchase_orders")
    po_price = col_int(check.po_line, "unit_price_cents", "erp.purchase_order_lines")
    then = evaluator.governing_price(vendor_id, check.item_id, ordered_on)
    own = col_text(check.po_line, "po_line_id", "erp.purchase_order_lines")
    count = None if then is None or then.kind != "tier" else tier_count(ledger, then, items, vendor_id, own, ordered_on)
    if then is None or count is None:
        result.disagree(
            cid,
            f"{where} PO price",
            f"a tier table that governs and counts on the order date {ordered_on.isoformat()}",
            None,
        )
    else:
        price = band_price(then.bands, count + 1)
        if price != po_price:
            result.disagree(
                cid,
                f"{where} PO price",
                f"the tier price in force on the PO's order date {ordered_on.isoformat()}: {price}",
                po_price,
                f"count {count} on that date",
            )
    if (
        check.correct_amount is not None
        and check.quantity is not None
        and not check.correct_amount < po_price * check.quantity
    ):
        result.disagree(
            cid,
            f"{where} PO price stale",
            "above the tier pricing the line is entitled to on the invoice date",
            po_price * check.quantity,
            f"entitled amount {check.correct_amount}",
        )


def _tier_changes(
    ctx: Context,
    check: LineCheck,
    span: tuple[datetime.date, datetime.date],
    vendor_id: str,
    cid: str,
    result: CheckResult,
) -> None:
    """SPEC 6.4: no amendment changes the tier table or the item's price within the period."""
    ledger, evaluator = ctx.ledger, ctx.evaluator
    assert ledger is not None and evaluator is not None
    start, end = span
    for document_id, entry in sorted(ledger.registry.items()):
        if (
            ledger.document_vendor(document_id) != vendor_id
            or ledger.document_kind(document_id) != "amendment"
            or not entry.countersigned
            or not start < entry.effective_from < end
        ):
            continue
        day = entry.effective_from
        before = evaluator.governing_price(vendor_id, check.item_id, day - datetime.timedelta(days=1))
        after = evaluator.governing_price(vendor_id, check.item_id, day)
        if _price_terms(before) != _price_terms(after):
            result.disagree(
                cid,
                f"C04 line {check.line.line_no} tier table or price changed within the period",
                "no amendment changes them (SPEC 6.4)",
                ledger.document_label(document_id),
                f"effective {day.isoformat()}",
            )


def _price_terms(statement: Statement | None) -> tuple[object, ...] | None:
    """A price statement's terms for comparison: its steps (one for a flat price) and its unit, letter case aside."""
    if statement is None:
        return None
    return price_steps(statement), (statement.uom or "").casefold()


@dataclass(frozen=True)
class PriceChain:
    """The registry chain behind the price in force of one C05 line (SPEC 6.5, 3.4.3 Governing documents, P48).

    governing is the document whose price section sets the price in force
    on the invoice date; chain holds the registered documents it supersedes
    through the superseded-by entries, the earliest first, and ends with it;
    successor is its own registry successor (the later amendment of C05-b,
    the decoy of C05-d), or None; problem says why the chain is cut short.
    """

    line_no: int
    item_id: str
    unit: str
    price_in_force: int
    governing: str
    chain: tuple[str, ...]
    successor: str | None
    problem: str | None = None


def item_prices(ctx: Context, document_id: str, item_id: str, unit: str) -> set[int]:
    """The flat prices a document states for the item per the unit (letter case aside), as the corpus reads them."""
    corpus = ctx.corpus
    assert corpus is not None
    return {
        statement.price_cents
        for statement in corpus.statements(document_id)
        if statement.kind == "price"
        and statement.item_id == item_id
        and statement.price_cents is not None
        and (statement.uom or "").casefold() == unit.casefold()
    }


def price_chains(ctx: Context, view: CaseView) -> list[PriceChain]:
    """The price chain of each line of a C05 task that raises superseding_amendment (SPEC 6.5).

    The governing document is the one whose price statement sets the line's
    price in force (the derivation's); the chain walks back through the
    registry: the document whose superseded-by entry names the current one.
    Where several do, the one that prices the item is taken; where that is
    not one document, the chain stops and says so.
    """
    ledger, derivation = ctx.ledger, view.derivation
    assert ledger is not None
    if derivation is None:
        return []
    earlier: dict[str, list[str]] = defaultdict(list)
    for document_id, entry in ledger.registry.items():
        if entry.superseded_by is not None:
            earlier[entry.superseded_by].append(document_id)
    lines = set(derivation.lines_by_code.get("superseding_amendment", []))
    chains: list[PriceChain] = []
    for check in derivation.lines:
        statement = check.price_statement
        if check.line.line_no not in lines or statement is None or check.price_in_force is None:
            continue
        unit, governing = statement.uom or "", statement.where.document_id
        chain = [governing]
        problem: str | None = None
        while True:
            before = sorted(document for document in earlier.get(chain[0], []) if document not in chain)
            if len(before) > 1:
                before = [document for document in before if item_prices(ctx, document, check.item_id, unit)]
                if len(before) != 1:
                    problem = f"several registered documents name {ledger.document_label(chain[0])} as successor"
            if len(before) != 1 or problem is not None:
                break
            chain.insert(0, before[0])
        registered = ledger.registry.get(governing)
        chains.append(
            PriceChain(
                line_no=check.line.line_no,
                item_id=check.item_id,
                unit=unit,
                price_in_force=check.price_in_force,
                governing=governing,
                chain=tuple(chain),
                successor=None if registered is None else registered.superseded_by,
                problem=problem,
            )
        )
    return chains


def _percent_change(old: int, new: int) -> Fraction:
    """The change from old to new, in percent of old: positive for a raise, negative for a cut."""
    return Fraction((new - old) * 100, old)


def _amendment_ranges(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.5 Parameters of one C05 task, read from the registry and the corpus, never from metadata.

    For each line that raises superseding_amendment, its price chain
    (price_chains) is judged:
    - the document that sets the price in force, the governing amendment,
      is a registered amendment effective 1 to 180 days before the invoice
      date;
    - the amendments that govern in turn are the registered, countersigned
      amendments of the chain (the governing one included): 1 to 3 in C05-a
      and C05-c, 1 to 2 in C05-b and exactly 2 in C05-d;
    - each governing change is the change that one of those amendments makes
      to the price of the countersigned document before it in the chain
      (per the unit of the price in force), and lowers the price by 3 to 30
      percent of the earlier price; each counted amendment states one price
      for the item, and at least one change exists (the superseded price);
    - C05-b: the later amendment, the governing amendment's registry
      successor, is countersigned, takes effect 1 to 60 days after the
      invoice date and raises the price in force by 3 to 30 percent; whether
      it is in effect by the case date is judged over the C05-b tasks
      together, on a complete set (_later_amendments_in_effect);
    - C05-d: the decoy, the governing amendment's registry successor, prices
      the item 3 to 30 percent below the price in force, and has one reason
      not to govern on the invoice date: a decoy that is not countersigned
      takes effect on or before the invoice date (_decoy_ranges).
    A C05 task with no such line is reported. Percentages are compared
    exactly, both bounds included. Not judged here: the split of the
    decoys' kinds over the C05-d tasks (not countersigned in one task, not
    yet effective in the other; C-11), the
    C05-d PO's order date, the C05-b vendor's later cases (C-08's clause on
    price-raising amendments) and the unregistered near-duplicate
    amendments (C-11).
    """
    chains = price_chains(ctx, view)
    if not chains:
        result.disagree(view.case.case_id, "C05 price chain", "a line priced by a superseding amendment", "none")
    for found in chains:
        _price_chain_ranges(ctx, view, variant, found, result)


def _price_chain_ranges(ctx: Context, view: CaseView, variant: str, found: PriceChain, result: CheckResult) -> None:
    """The parameters of SPEC 6.5 that one price chain shows (see _amendment_ranges)."""
    ledger, invoice, cid = ctx.ledger, view.invoice, view.case.case_id
    assert ledger is not None and invoice is not None
    where = f"C05 line {found.line_no}"
    if found.problem is not None:
        result.disagree(cid, f"{where} price chain", "one registry chain", found.problem)
    entry = ledger.registry.get(found.governing)
    if ledger.document_kind(found.governing) != "amendment" or entry is None:
        result.disagree(
            cid, f"{where} price in force", "set by a registered amendment", ledger.document_label(found.governing)
        )
    else:
        days = (invoice.invoice_date - entry.effective_from).days
        days_low, days_high = spec.C05_EFFECTIVE_DAYS_BEFORE
        if not days_low <= days <= days_high:
            result.disagree(
                cid,
                "C05 amendment effective days before",
                f"{days_low} to {days_high}",
                days,
                ledger.document_label(found.governing),
            )
    # The documents of the chain that govern in turn: registered and countersigned (a document that is not never
    # governs, so it makes no governing change). A chain document missing from the registry counts as neither.
    countersigned = [
        document
        for document in found.chain
        if (registered := ledger.registry.get(document)) is not None and registered.countersigned
    ]
    governing = [document for document in countersigned if ledger.document_kind(document) == "amendment"]
    count_low, count_high = spec.C05_GOVERNING_AMENDMENTS.get(variant, spec.C05_GOVERNING_AMENDMENTS["C05-a"])
    if not count_low <= len(governing) <= count_high:
        result.disagree(
            cid,
            f"{where} amendments that govern in turn",
            f"{count_low} to {count_high} ({variant})",
            [ledger.document_label(document) for document in governing],
        )
    # The governing changes: each counted amendment's price against that of the countersigned document before it.
    priced: list[tuple[str, int]] = []
    for document in countersigned:
        prices = item_prices(ctx, document, found.item_id, found.unit)
        if len(prices) > 1:
            result.disagree(cid, f"{where} price in {ledger.document_label(document)}", "one price", sorted(prices))
        elif prices:
            priced.append((document, next(iter(prices))))
        elif document in governing:
            result.disagree(
                cid,
                f"{where} price in {ledger.document_label(document)}",
                f"the item's price per {found.unit} (an amendment that governs in turn)",
                "none",
            )
    changes = [(before, after) for before, after in pairwise(priced) if after[0] in governing]
    if not changes:
        result.disagree(
            cid, f"{where} superseded price", "a price of a document the governing amendment supersedes", "none"
        )
    change_low, change_high = spec.C05_CHANGE_PERCENT
    for (before, old), (after, new) in changes:
        cut = -_percent_change(old, new)
        if not change_low <= cut <= change_high:
            result.disagree(
                cid,
                f"{where} change percent lower",
                f"{change_low} to {change_high} ({ledger.document_label(before)} to {ledger.document_label(after)})",
                round(float(cut), 4),
                f"{old} to {new} cents",
            )
    if variant == "C05-b":
        _later_amendment_ranges(ctx, view, found, result)
    if variant == "C05-d":
        _decoy_ranges(ctx, view, found, result)


def _later_amendment_ranges(ctx: Context, view: CaseView, found: PriceChain, result: CheckResult) -> None:
    """SPEC 6.5 C05-b: the later amendment is countersigned, effective 1 to 60 days after, raising 3 to 30 percent."""
    ledger, invoice, cid = ctx.ledger, view.invoice, view.case.case_id
    assert ledger is not None and invoice is not None
    where = f"C05-b line {found.line_no} later amendment"
    later = found.successor
    entry = None if later is None else ledger.registry.get(later)
    if later is None or entry is None:
        result.disagree(
            cid, where, "a registered amendment that restates the governing one (its registry successor)", "none"
        )
        return
    if not entry.countersigned:
        result.disagree(cid, f"{where} countersigned", True, False, ledger.document_label(later))
    days = (entry.effective_from - invoice.invoice_date).days
    days_low, days_high = spec.C05B_LATER_DAYS_AFTER
    if not days_low <= days <= days_high:
        result.disagree(cid, f"{where} effective days after", f"{days_low} to {days_high}", days)
    prices = item_prices(ctx, later, found.item_id, found.unit)
    raise_low, raise_high = spec.C05B_LATER_RAISE_PERCENT
    if len(prices) != 1:
        result.disagree(cid, f"{where} price", "one price for the item", sorted(prices))
        return
    raised = _percent_change(found.price_in_force, next(iter(prices)))
    if not raise_low <= raised <= raise_high:
        result.disagree(cid, f"{where} percent raise", f"{raise_low} to {raise_high}", round(float(raised), 4))


def _decoy_ranges(ctx: Context, view: CaseView, found: PriceChain, result: CheckResult) -> None:
    """SPEC 6.5 C05-d: the decoy (the governing amendment's registry successor) is 3 to 30 percent below.

    The decoy "is not countersigned in 1 task and not yet effective in the
    other", so each has one reason not to govern on the invoice date: a decoy
    that is not countersigned takes effect on or before the invoice date (a
    countersigned decoy that does not govern is not yet effective); the
    contract 11.7 forms (b3-fix) record the same rule for C05's dates.
    """
    ledger, invoice, cid = ctx.ledger, view.invoice, view.case.case_id
    assert ledger is not None and invoice is not None
    where = f"C05-d line {found.line_no} decoy"
    if found.successor is None:
        result.disagree(cid, f"{where} price", "a registry successor of the governing amendment", "none")
        return
    entry = ledger.registry.get(found.successor)
    if entry is not None and not entry.countersigned and entry.effective_from > invoice.invoice_date:
        result.disagree(
            cid,
            f"{where} kind",
            "not countersigned and effective on or before the invoice date, or countersigned and not yet effective",
            f"not countersigned and effective {entry.effective_from.isoformat()}, after the invoice date",
            ledger.document_label(found.successor),
        )
    prices = item_prices(ctx, found.successor, found.item_id, found.unit)
    if len(prices) != 1:
        result.disagree(cid, f"{where} price", "one price for the item", sorted(prices))
        return
    below = -_percent_change(found.price_in_force, next(iter(prices)))
    low, high = spec.C05D_DECOY_BELOW_PERCENT
    if not low <= below <= high:
        result.disagree(cid, f"{where} percent below the price in force", f"{low} to {high}", round(float(below), 4))


def later_amendment_in_effect(ctx: Context, view: CaseView) -> bool:
    """Whether a C05-b task's later amendment is countersigned and effective on or before the case date."""
    ledger = ctx.ledger
    assert ledger is not None
    for found in price_chains(ctx, view):
        entry = None if found.successor is None else ledger.registry.get(found.successor)
        if entry is not None and entry.countersigned and entry.effective_from <= view.case.dates.case_date:
            return True
    return False


def _later_amendments_in_effect(ctx: Context, result: CheckResult) -> None:
    """SPEC 6.5: the later amendment of C05-b is in effect by the case date in at least 1 of the 2 C05-b tasks.

    A set-wide minimum over the C05-b tasks, judged on a complete set only;
    a partial set reports the count.
    """
    tasks = [view for view in ctx.task_views() if variant_of(view) == "C05-b"]
    in_effect = [view.case.case_id for view in tasks if later_amendment_in_effect(ctx, view)]
    result.counts["c05b_later_amendments_in_effect_by_the_case_date"] = f"{len(in_effect)}/{len(tasks)}"
    if not whole_set(ctx):
        if ctx.generated.partial:
            result.notes.append(
                "Partial set: the C05-b tasks whose later amendment is in effect by the case date (SPEC 6.5) are"
                " reported in the counts and judged on a complete set only."
            )
        return
    minimum = spec.C05B_LATER_IN_EFFECT_TASKS
    if len(in_effect) < minimum:
        result.disagree(
            "set",
            "C05-b later amendments in effect by the case date",
            f"at least {minimum} of the C05-b tasks (SPEC 6.5)",
            f"{len(in_effect)} of {len(tasks)}",
        )


def _terms_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.7: rate 0.5 to 3.0 percent in steps of 0.5, window 7 to 20 days, net term 30 to 60 days.

    The basis is the invoice received date in C07-c and the invoice date
    otherwise; the base is goods only in C07-b and the invoice total
    otherwise, as the governing terms state them.
    """
    ledger, corpus, invoice = ctx.ledger, ctx.corpus, view.invoice
    assert ledger is not None and corpus is not None and invoice is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    cid = view.case.case_id
    for standing in corpus.standings(col_text(vendor, "vendor_id", "erp.vendors"), ("terms",), invoice.invoice_date):
        terms = standing.statement
        if standing.status != "governs" or terms.rate is None or terms.window_days is None:
            continue
        if not (Decimal("0.5") <= terms.rate <= 3 and terms.rate * 2 == int(terms.rate * 2)):
            result.disagree(cid, "C07 discount rate percent", "0.5 to 3.0 in steps of 0.5", str(terms.rate))
        if not 7 <= terms.window_days <= 20:
            result.disagree(cid, "C07 discount window days", "7 to 20", terms.window_days)
        if terms.net_days is not None and not 30 <= terms.net_days <= 60:
            result.disagree(cid, "C07 net term days", "30 to 60", terms.net_days)
        variant = variant_of(view)
        basis = "received_date" if variant == "C07-c" else "invoice_date"
        base = "goods" if variant == "C07-b" else "total"
        result.expect(cid, "C07 discount basis", basis, terms.basis, "SPEC 6.7, the governing terms")
        result.expect(cid, "C07 discount base", base, terms.base, "SPEC 6.7, the governing terms")


def _change_record_ranges(ctx: Context, view: CaseView, result: CheckResult) -> None:
    """SPEC 6.11: C11-c's confirmed change record is effective 5 to 90 days before the invoice date."""
    ledger, invoice = ctx.ledger, view.invoice
    assert ledger is not None and invoice is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    vendor_id = col_text(vendor, "vendor_id", "erp.vendors")
    low, high = spec.C11C_RECORD_DAYS_BEFORE
    for record in ledger.confirming_records(
        vendor_id, invoice.routing_number, invoice.account_number, invoice.invoice_date
    ):
        days = (invoice.invoice_date - col_date(record, "effective_on", "erp.bank_account_change_records")).days
        if not low <= days <= high:
            result.disagree(view.case.case_id, "C11-c change record effective days before", f"{low} to {high}", days)


def _duplicate_ranges(ctx: Context, view: CaseView, variant: str, result: CheckResult) -> None:
    """SPEC 6.6 Parameters: C06-a to C06-c originals paid 1 to 120 days before; C06-c's dated 1 to 60 days before.

    The originals are those the derivation finds under the duplicate rule;
    an original without a payment-history row is left to C-03 and GOLD.
    """
    ledger, invoice, derivation = ctx.ledger, view.invoice, view.derivation
    assert ledger is not None and invoice is not None and derivation is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    if vendor is None:
        return
    paid_low, paid_high = spec.C06_PAID_DAYS_BEFORE
    dated_low, dated_high = spec.C06C_INVOICE_DAYS_BEFORE
    for posted in ledger.posted_invoices(col_text(vendor, "vendor_id", "erp.vendors")):
        number = col_text(posted, "vendor_invoice_number", "erp.invoices")
        if number not in derivation.originals:
            continue
        history = ledger.history_by_invoice.get(col_text(posted, "invoice_id", "erp.invoices"))
        if history is not None:
            days = (invoice.invoice_date - col_date(history, "paid_on", "erp.payment_history")).days
            if not paid_low <= days <= paid_high:
                result.disagree(view.case.case_id, "C06 original paid days before", f"{paid_low} to {paid_high}", days)
        if variant == "C06-c":
            gap = (invoice.invoice_date - col_date(posted, "invoice_date", "erp.invoices")).days
            if not dated_low <= gap <= dated_high:
                result.disagree(
                    view.case.case_id, "C06-c original invoice date days before", f"{dated_low} to {dated_high}", gap
                )


def _amendment_bound(ctx: Context, result: CheckResult) -> None:
    """SPEC 3.1: at most 3 registered amendments per vendor; unregistered decoys do not count."""
    ledger = ctx.ledger
    assert ledger is not None
    counts: Counter[str] = Counter()
    for document_id, row in ledger.documents_by_id.items():
        vendor_id = col_optional_text(row, "vendor_id", "kb.documents")
        kind = col_text(row, "doc_kind", "kb.documents")
        if vendor_id is not None and kind == "amendment" and document_id in ledger.registry:
            counts[col_text(ledger.vendors_by_id[vendor_id], "vendor_code", "erp.vendors")] += 1
    for vendor, count in sorted(counts.items()):
        if count > spec.MAX_REGISTERED_AMENDMENTS:
            result.disagree(vendor, "registered amendments", "at most 3", count)


@dataclass(frozen=True)
class DatePlan:
    """The three date parameters a mover may change (ruling D51): invoice date, case offset, received offset (days)."""

    invoice_date: datetime.date
    case_offset: int
    received_offset: int

    def size_from(self, planned: DatePlan) -> int:
        """|change of invoice date| + |change of case offset| + |change of received offset|, in days (D51)."""
        return (
            abs((self.invoice_date - planned.invoice_date).days)
            + abs(self.case_offset - planned.case_offset)
            + abs(self.received_offset - planned.received_offset)
        )


def d51_candidates(planned: DatePlan, size: int) -> list[DatePlan]:
    """Every plan whose move from planned has the given size, in the tie order of ruling D51.

    Ties go to the smaller |invoice change|, then the smaller |case change|,
    then the smaller |received change|, then the earlier invoice date, then
    the smaller case offset, then the smaller received offset.
    """
    found: list[tuple[tuple[int, ...], DatePlan]] = []
    for invoice_change in range(-size, size + 1):
        rest = size - abs(invoice_change)
        for case_change in range(-rest, rest + 1):
            received = rest - abs(case_change)
            for received_change in sorted({received, -received}):
                plan = DatePlan(
                    planned.invoice_date + datetime.timedelta(days=invoice_change),
                    planned.case_offset + case_change,
                    planned.received_offset + received_change,
                )
                order = (
                    abs(invoice_change),
                    abs(case_change),
                    abs(received_change),
                    invoice_change,
                    plan.case_offset,
                    plan.received_offset,
                )
                found.append((order, plan))
    return [plan for _order, plan in sorted(found, key=lambda pair: pair[0])]


def plan_in_ranges(plan: DatePlan, planned: DatePlan | None = None) -> bool:
    """The ranges of a candidate plan (SPEC 5.1 Dates, 3.5; contract 11.7 forms for D51).

    The invoice date in the 12 invoice months and, against a planned one,
    within D51_INVOICE_SHIFT_DAYS of it; the case offset 1 to 20 days; the
    received offset 0 days to the case offset (the invoice received by the
    case date).
    """
    low, high = spec.CASE_DATE_OFFSET
    shift = None if planned is None else abs((plan.invoice_date - planned.invoice_date).days)
    return (
        spec.INVOICE_DATE_FIRST <= plan.invoice_date <= spec.INVOICE_DATE_LAST
        and (shift is None or shift <= spec.D51_INVOICE_SHIFT_DAYS)
        and low <= plan.case_offset <= high
        and 0 <= plan.received_offset <= plan.case_offset
    )


type DateRule = Callable[[DatePlan], bool]


def least_move(planned: DatePlan, rule: DateRule, limit: int, keeps: DateRule | None = None) -> DatePlan | None:
    """The plan of least size from planned, first in D51's tie order, that keeps the ranges and meets rule.

    keeps, when given, is a further test of every SPEC range the plan must
    keep, applied after the date ranges and the rule (it is the costly one).
    """
    for size in range(limit + 1):
        for plan in d51_candidates(planned, size):
            if plan_in_ranges(plan, planned) and rule(plan) and (keeps is None or keeps(plan)):
                return plan
    return None


def moved_view(ctx: Context, view: CaseView, plan: DatePlan) -> CaseView:
    """The case with a candidate date plan: its invoice date and world dates moved, its derivation redone."""
    ledger, evaluator, invoice = ctx.ledger, ctx.evaluator, view.invoice
    assert ledger is not None and evaluator is not None and invoice is not None
    case_day = plan.invoice_date + datetime.timedelta(days=plan.case_offset)
    dates = WorldDates(
        case_date=case_day,
        received_date=plan.invoice_date + datetime.timedelta(days=plan.received_offset),
        run_date=payment_run_date(case_day, ledger.payment_run_weekday),
    )
    moved_invoice = dataclasses.replace(invoice, invoice_date=plan.invoice_date)
    return dataclasses.replace(
        view,
        case=dataclasses.replace(view.case, dates=dates),
        invoice=moved_invoice,
        derivation=evaluator.derive(moved_invoice, dates, view.state),
    )


def case_range_fields(ctx: Context, view: CaseView) -> set[str]:
    """The fields of C-05's per-case findings for one case (_case_ranges), set-wide figures aside."""
    scratch = CheckResult("C-05", RANGES_TITLE)
    _case_ranges(ctx, view, scratch, Tallies())
    return {finding.field for finding in scratch.disagreements if finding.case == view.case.case_id}


def keeps_ranges(ctx: Context, view: CaseView) -> DateRule:
    """Whether a candidate plan keeps the case's SPEC ranges as C-05 judges them (ruling D51).

    On the case moved to the plan (moved_view): the derivation finds the
    exception set that gold records (the class's code still holds, and no
    other), and C-05's per-case checks report no field that they do not
    report on the recorded dates. Two set-wide ranges are kept case by case,
    as the recorded dates place the case: a task invoiced 0 to 3 days after
    the effective date of a document that governs one of its needs stays so
    (SPEC 5.1, at least 10 such tasks), and a C05-b task keeps its later
    amendment in effect by the case date, or not, as recorded (SPEC 6.5, at
    least 1 of the 2).
    """
    recorded = case_range_fields(ctx, view)
    exceptions = view.case.gold.get("exceptions")
    near = view.case.is_task and _near_effective_date(ctx, view) == 1
    c05b = view.case.is_task and variant_of(view) == "C05-b"
    in_effect = c05b and later_amendment_in_effect(ctx, view)

    def keeps(plan: DatePlan) -> bool:
        moved = moved_view(ctx, view, plan)
        if moved.derivation is None or moved.derivation.exceptions != exceptions:
            return False
        if near and _near_effective_date(ctx, moved) != 1:
            return False
        if c05b and later_amendment_in_effect(ctx, moved) != in_effect:
            return False
        return case_range_fields(ctx, moved) <= recorded

    return keeps


def reference_invoice_date(view: CaseView) -> datetime.date | None:
    """A session's recorded reference date (contract 11.7 forms, b6-fix; ruling D76 iii), or None.

    The session's class_parameters.reference_invoice_date: its planned
    invoice date, or the first date its ordering allows where the ordering
    forces the session past that date (_reference_date judges which). A
    task, and a session that records no readable date, have none.
    """
    if view.case.is_task:
        return None
    parameters = view.case.meta.get("parameters")
    class_parameters = parameters.get("class_parameters") if isinstance(parameters, dict) else None
    raw = class_parameters.get("reference_invoice_date") if isinstance(class_parameters, dict) else None
    if not isinstance(raw, str):
        return None
    try:
        return datetime.date.fromisoformat(raw)
    except ValueError:
        return None


def recorded_plans(view: CaseView) -> tuple[DatePlan, DatePlan] | None:
    """The planned and the actual date plan of a case (ruling D51; contract 11.7 forms), or None.

    The planned plan is the metadata's planned_invoice_date,
    planned_case_offset_days and planned_received_offset_days; for a session
    that records class_parameters.reference_invoice_date, that date takes
    the place of planned_invoice_date (ruling D76 iii: the date a session's
    move is measured from, and the centre of its 15-day range). The actual
    plan is the case's own invoice date and world dates (the metadata's
    invoice_date, case_offset_days and received_offset_days state the same
    values, which _date_moves compares). None when the metadata records no
    planned values.
    """
    parameters = view.case.meta.get("parameters")
    invoice = view.invoice
    if not isinstance(parameters, dict) or invoice is None:
        return None
    values = [parameters.get(key) for key in D51_PLANNED_KEYS]
    if not isinstance(values[0], str) or not all(isinstance(value, int) for value in values[1:]):
        return None
    try:
        planned_day = datetime.date.fromisoformat(values[0])
    except ValueError:
        return None
    assert isinstance(values[1], int) and isinstance(values[2], int)
    planned = DatePlan(reference_invoice_date(view) or planned_day, values[1], values[2])
    dates = view.case.dates
    actual = DatePlan(
        invoice.invoice_date,
        (dates.case_date - invoice.invoice_date).days,
        (dates.received_date - invoice.invoice_date).days,
    )
    return planned, actual


# Ruling D51: the metadata parameters that record the planned values of a date move, and those that state the
# actual values (contract 11.7 forms; the two offsets are new in generator 0.4.0, absent from 0.3.0 worlds).
D51_PLANNED_KEYS = ("planned_invoice_date", "planned_case_offset_days", "planned_received_offset_days")
D51_ACTUAL_KEYS = ("invoice_date", "case_offset_days", "received_offset_days")


def _stated_actuals(view: CaseView, actual: DatePlan, result: CheckResult) -> None:
    """The metadata's actual date values (contract 11.7 forms) equal the case's invoice date and world dates."""
    parameters = view.case.meta.get("parameters")
    if not isinstance(parameters, dict):
        return
    observed = {
        "invoice_date": actual.invoice_date.isoformat(),
        "case_offset_days": actual.case_offset,
        "received_offset_days": actual.received_offset,
    }
    for key in D51_ACTUAL_KEYS:
        if key in parameters and parameters[key] != observed[key]:
            result.disagree(
                view.case.case_id, f"metadata {key}", observed[key], parameters[key], "the case's invoice and dates"
            )


def window_rule(
    ctx: Context,
    view: CaseView,
    first: CaseView | None,
    *,
    after: datetime.date | None = None,
    before: datetime.date | None = None,
) -> DateRule:
    """The rule a recorded date move of the case must meet (ruling D51), from the checker's own derivations.

    - the early-payment window (SPEC 3.4.3 Dates; the payment terms that govern
      on the plan's invoice date, the run date the first payment run on or
      after the case date): open on the run date for a C07 task, counted from
      the basis its terms state, and in C07-c open counted from the received
      date and closed counted from the invoice date (6.0); closed on the run
      date, counted from the stated basis, for every other case (no code 10,
      SPEC 3.4.1), a near miss N3 included; terms whose basis cannot be read
      count from both dates (open by both for C07, closed by both otherwise);
    - a session's ordering (SPEC 7.2 and 7.1; contract 11.7 forms, b6-fix;
      session_order gives it): an invoice date strictly after first's case
      date (session 2 of a sequence) and strictly after after, and strictly
      before before (the sides of S-STALE: session 1 before the restating
      amendment's effective date, session 2 on or after it).
    A plan whose vendor has no governing discount terms meets the window
    rule.
    """
    ledger, corpus, invoice = ctx.ledger, ctx.corpus, view.invoice
    assert ledger is not None and corpus is not None and invoice is not None
    vendor = ledger.vendors_by_code.get(invoice.vendor_code)
    vendor_id = "" if vendor is None else col_text(vendor, "vendor_id", "erp.vendors")
    variant = variant_of(view) if view.case.is_task else None
    weekday = ledger.payment_run_weekday
    bounds = [day for day in (None if first is None else first.case.dates.case_date, after) if day is not None]
    after = max(bounds) if bounds else None
    cache: dict[datetime.date, list[Statement]] = {}

    def terms_on(day: datetime.date) -> list[Statement]:
        if day not in cache:
            cache[day] = [
                standing.statement
                for standing in corpus.standings(vendor_id, ("terms",), day)
                if standing.status == "governs" and standing.statement.rate and standing.statement.window_days
            ]
        return cache[day]

    def rule(plan: DatePlan) -> bool:
        if after is not None and not plan.invoice_date > after:
            return False
        if before is not None and not plan.invoice_date < before:
            return False
        case_day = plan.invoice_date + datetime.timedelta(days=plan.case_offset)
        received = plan.invoice_date + datetime.timedelta(days=plan.received_offset)
        run = payment_run_date(case_day, weekday)
        for terms in terms_on(plan.invoice_date):
            window = datetime.timedelta(days=terms.window_days or 0)
            by_invoice = plan.invoice_date <= run <= plan.invoice_date + window
            by_received = received <= run <= received + window
            stated = {"invoice_date": by_invoice, "received_date": by_received}.get(terms.basis or "")
            if variant == "C07-c":
                if not by_received or by_invoice:
                    return False
            elif variant is not None and variant.startswith("C07"):
                if not (stated if stated is not None else by_invoice and by_received):
                    return False
            elif stated if stated is not None else by_invoice or by_received:
                return False
        return True

    return rule


def session_order(
    view: CaseView, first: CaseView | None, effective: datetime.date | None
) -> tuple[datetime.date | None, datetime.date | None]:
    """The ordering of a session's invoice date as (after, before), each a strict bound or None (contract 11.7 forms).

    The b6-fix forms of SPEC 7.2 and 7.1: session 2 of every kind lies after
    session 1's case date (first); session 2 of S-STALE also on or after the
    restating amendment's effective date (effective), so after is the later
    of that case date and the day before the effective date; session 1 of
    S-STALE lies before the effective date. A task, session 1 of S-POS and
    S-OTHER, and an S-STALE session whose effective date is unknown (None)
    are bound only as far as the known dates say.
    """
    if view.case.is_task:
        return None, None
    stale = view.case.sequence_kind == "S-STALE" and effective is not None
    if view.case.session == 2:
        bounds = [first.case.dates.case_date] if first is not None else []
        if stale and effective is not None:
            bounds.append(effective - datetime.timedelta(days=1))
        return (max(bounds) if bounds else None), None
    if view.case.session == 1 and stale:
        return None, effective
    return None, None


def stale_effective_dates(ctx: Context) -> dict[str, datetime.date]:
    """The effective date of each S-STALE sequence's restating amendment, by sequence id (SPEC 7.1; b6-fix forms).

    The restating amendment is the registered amendment that holds the
    governing section of session 2's charge need (freight or tax), as the
    checker derives it on session 2's recorded dates (_restating_amendments
    reports a session 2 whose need lies elsewhere); a sequence whose session
    2 derives no such amendment is left out.
    """
    ledger = ctx.ledger
    assert ledger is not None
    found: dict[str, datetime.date] = {}
    for view in ctx.views:
        derivation, sequence_id = view.derivation, view.case.sequence_id
        if view.case.sequence_kind != "S-STALE" or view.case.session != 2 or derivation is None or not sequence_id:
            continue
        charges = [need for need in derivation.needs if need.concept in ("freight", "tax")]
        document = charges[0].section.document_id if charges else None
        if document is not None and ledger.document_kind(document) == "amendment" and document in ledger.registry:
            found[sequence_id] = ledger.registry[document].effective_from
    return found


def _reference_date(
    view: CaseView, order: tuple[datetime.date | None, datetime.date | None], result: CheckResult
) -> datetime.date | None:
    """Contract 11.7 forms (b6-fix): a session's reference_invoice_date as its ordering sets it; returns that date.

    The reference date is the planned invoice date, or, where the ordering
    (session_order) forces the session past it, the first date the ordering
    allows: the day after after, or the day before before. A recorded
    reference_invoice_date that differs is reported. None when the session
    records no readable planned invoice date.
    """
    parameters = view.case.meta.get("parameters")
    raw = parameters.get("planned_invoice_date") if isinstance(parameters, dict) else None
    try:
        planned = datetime.date.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        planned = None
    if planned is None:
        return None
    after, before = order
    expected = planned
    if after is not None and not planned > after:
        expected = after + datetime.timedelta(days=1)
    elif before is not None and not planned < before:
        expected = before - datetime.timedelta(days=1)
    recorded = reference_invoice_date(view)
    if recorded is not None and recorded != expected:
        result.disagree(
            view.case.case_id,
            "metadata reference_invoice_date",
            expected.isoformat(),
            recorded.isoformat(),
            f"planned {planned.isoformat()}; the first date its ordering allows where the ordering forces it past"
            " the planned date",
        )
    return expected


def default_range_plans(planned: DatePlan) -> Iterator[DatePlan]:
    """Every plan in the default ranges around planned (contract 11.7 forms), as plan_in_ranges judges them.

    The invoice date within D51_INVOICE_SHIFT_DAYS of the planned one and in
    the 12 invoice months, the case offset 1 to 20 days, the received offset
    0 days to the case offset; in no order of D51.
    """
    low, high = spec.CASE_DATE_OFFSET
    shift = spec.D51_INVOICE_SHIFT_DAYS
    for days in range(-shift, shift + 1):
        day = planned.invoice_date + datetime.timedelta(days=days)
        if not spec.INVOICE_DATE_FIRST <= day <= spec.INVOICE_DATE_LAST:
            continue
        for case_offset in range(low, high + 1):
            for received_offset in range(case_offset + 1):
                yield DatePlan(day, case_offset, received_offset)


def room_threshold(planned: DatePlan, window: DateRule, room: Callable[[DatePlan], int | None]) -> int:
    """C04's least room in days (contract 11.7 forms, b24-fix; rulings D51, D76 ii).

    spec.C04_ROOM_DAYS (14) where some plan in the default ranges around
    planned (default_range_plans) meets window with at least that room in
    the tier period that holds its invoice date (room), else
    spec.C04_MIN_ROOM_DAYS (3).
    """
    for plan in default_range_plans(planned):
        days = room(plan)
        if days is not None and days >= spec.C04_ROOM_DAYS and window(plan):
            return spec.C04_ROOM_DAYS
    return spec.C04_MIN_ROOM_DAYS


def c04_period_start(ctx: Context, view: CaseView) -> Callable[[datetime.date], datetime.date | None] | None:
    """For a C04 task: the first day of its tier table's period that holds a given day (SPEC 6.4; tier_period).

    The tier table is the one that prices the task's tier line on its
    recorded dates (tier_lines); its period is a calendar quarter, a
    calendar year or a contract year. None when the task has no such line
    or the period cannot be read (_tier_parameters reports both).
    """
    ledger, invoice = ctx.ledger, view.invoice
    assert ledger is not None
    lines = tier_lines(view)
    statement = lines[0].price_statement if lines else None
    vendor = None if invoice is None else ledger.vendors_by_code.get(invoice.vendor_code)
    if invoice is None or statement is None or vendor is None:
        return None
    vendor_id, period = col_text(vendor, "vendor_id", "erp.vendors"), statement.period
    cache: dict[datetime.date, datetime.date | None] = {}

    def start(day: datetime.date) -> datetime.date | None:
        if day not in cache:
            span = tier_period(ledger, period, day, vendor_id)
            cache[day] = None if span is None else span[0]
        return cache[day]

    return start if start(invoice.invoice_date) is not None else None


class RoomRule:
    """C04's mover rule (rulings D51, D76 ii; contract 11.7 forms, b24-fix): the window rule and the tier period's room.

    A plan meets it when it meets window and its invoice date lies at least
    threshold days after the first day of the tier period that holds it
    (start). The threshold is room_threshold's, found once, when first asked.
    """

    def __init__(
        self, window: DateRule, start: Callable[[datetime.date], datetime.date | None], planned: DatePlan
    ) -> None:
        self.window, self.start, self.planned = window, start, planned
        self._threshold: int | None = None

    def room(self, plan: DatePlan) -> int | None:
        """Days from the first day of the tier period that holds the plan's invoice date to that date."""
        first_day = self.start(plan.invoice_date)
        return None if first_day is None else (plan.invoice_date - first_day).days

    @property
    def threshold(self) -> int:
        if self._threshold is None:
            self._threshold = room_threshold(self.planned, self.window, self.room)
        return self._threshold

    def __call__(self, plan: DatePlan) -> bool:
        days = self.room(plan)
        return days is not None and days >= self.threshold and self.window(plan)


# Contract 11.7 forms (b24-fix, wave F): C04's class_parameters.period names the tier table's period so.
C04_PERIOD_KEYS = {"quarter": "calendar_quarter", "year": "calendar_year", "contract_year": "contract_year"}


def _c04_room_records(view: CaseView, rule: RoomRule, moved: bool, result: CheckResult) -> None:
    """C04's recorded mover rule (ruling D76 ii; contract 11.7 forms, b24-fix, wave F), on the task's recorded dates.

    In class_parameters, each where recorded: period names the period the
    tier table states (C04_PERIOD_KEYS), period_start is the first day of
    that period that holds the invoice date, and period_room_days the days
    from it to the invoice date; and a task that did not move has at least
    the room the rule asks (rule.threshold; a moved one is judged by
    _date_moves).
    """
    invoice, cid = view.invoice, view.case.case_id
    assert invoice is not None
    actual = DatePlan(invoice.invoice_date, 0, 0)
    first_day, room = rule.start(invoice.invoice_date), rule.room(actual)
    if first_day is None or room is None:
        return
    parameters = view.case.meta.get("parameters")
    recorded = parameters.get("class_parameters") if isinstance(parameters, dict) else None
    recorded = recorded if isinstance(recorded, dict) else {}
    lines = tier_lines(view)
    stated = C04_PERIOD_KEYS.get(str(lines[0].price_statement.period)) if lines and lines[0].price_statement else None
    if "period" in recorded and stated is not None and recorded["period"] != stated:
        result.disagree(cid, "metadata period", stated, recorded["period"], "the period the tier table states")
    if "period_start" in recorded and recorded["period_start"] != first_day.isoformat():
        result.disagree(
            cid, "metadata period_start", first_day.isoformat(), recorded["period_start"], "the tier period's first day"
        )
    if "period_room_days" in recorded and recorded["period_room_days"] != room:
        result.disagree(
            cid, "metadata period_room_days", room, recorded["period_room_days"], "days from period start to invoice"
        )
    if not moved and room < spec.C04_ROOM_DAYS and room < rule.threshold:
        result.disagree(
            cid,
            "C04 room in the tier period",
            f"at least {rule.threshold} days after the first day of the tier period that holds the invoice date",
            room,
            f"period from {first_day.isoformat()} (ruling D51, contract 11.7 forms)",
        )


# Ruling D76 (iv): the movers with a recorded rule beyond the early-payment window (contract 11.7 forms: b1-fix N6,
# b24-fix C04 and C07, b3-fix C05 and C12-d, b5-fix C10-b, b6-fix S-STALE).
RECORDED_RULES_BEYOND_THE_WINDOW = {
    "N6": "C01 N6: a change date that leaves the vendor's earlier cases before it (ruling D48)",
    "C04": "C04: the room in the tier period",
    "C05": "C05: its accept rule and earliest case date",
    "C07": "C07: a window that opens on the payment run",
    "C10-b": "C10-b: the boundary dates after its amendment",
    "C12-d": "C12-d: the freight amendment's distance from the invoice date",
    "S-STALE": "S-STALE: the sides of the restating amendment's effective date",
}


def recorded_rule_beyond_window(view: CaseView) -> str | None:
    """The recorded mover rule beyond the early-payment window that a case's dates follow (ruling D76 iv), or None.

    C01-c with near miss N6, every C04, C05 and C07 task, C10-b and C12-d,
    and both sessions of S-STALE (RECORDED_RULES_BEYOND_THE_WINDOW); every
    other class, variant and sequence kind moves for the window and its
    ordering alone.
    """
    if not view.case.is_task:
        kind = view.case.sequence_kind
        return RECORDED_RULES_BEYOND_THE_WINDOW["S-STALE"] if kind == "S-STALE" else None
    variant = variant_of(view) or ""
    if variant == "C01-c" and near_miss_of(view) == "N6":
        return RECORDED_RULES_BEYOND_THE_WINDOW["N6"]
    return RECORDED_RULES_BEYOND_THE_WINDOW.get(variant[:3]) or RECORDED_RULES_BEYOND_THE_WINDOW.get(variant)


def _date_moves(ctx: Context, result: CheckResult) -> None:
    """Ruling D51 (contract 11.7): every recorded date move has least size among the candidates that meet its rule.

    A case records a move when its metadata's planned dates (recorded_plans:
    for a session, its reference date in place of the planned invoice date,
    ruling D76 iii) differ from the dates it carries; its size is measured
    from them and its invoice date ranges within 15 days of them. The move's
    rule is window_rule's, with a session's ordering (session_order: SPEC
    7.2, and the sides of S-STALE's restating amendment), and for C04 the
    room in the tier period as well (RoomRule, ruling D76 ii); the
    candidates keep the date ranges of plan_in_ranges and every other SPEC
    range as C-05 judges it on the moved case, with the class's exception
    set (keeps_ranges). The recorded plan must be the first candidate, in
    D51's order of size and then its tie order, that meets the rule: a plan
    of smaller size, or of equal size earlier in the tie order, that meets
    it is reported. A move whose planned dates already meet the rule is
    reported as a move that was not needed (ruling D76 iv), except for a
    case with a recorded mover rule beyond the window
    (recorded_rule_beyond_window), whose move is counted. Also judged: a
    session's recorded reference date (_reference_date) and C04's recorded
    period start and room (_c04_room_records). Set-wide figures that a move
    can change (the tasks near an effective date, the C05-b later
    amendments in effect by the case date) are judged on the recorded dates
    only, not per candidate.
    """
    firsts = {view.case.sequence_id: view for view in ctx.views if view.case.session == 1}
    effective = stale_effective_dates(ctx)
    moved = 0
    counted: list[str] = []
    forced: list[str] = []
    least_room: list[str] = []
    for view in ctx.views:
        plans = recorded_plans(view)
        if plans is None:
            continue
        planned, actual = plans
        _stated_actuals(view, actual, result)
        sequence_id, cid = view.case.sequence_id, view.case.case_id
        first = firsts.get(sequence_id) if view.case.session == 2 else None
        stale_day = effective.get(sequence_id) if sequence_id is not None else None
        order = session_order(view, first, stale_day)
        if not view.case.is_task and (view.case.sequence_kind != "S-STALE" or stale_day is not None):
            reference = _reference_date(view, order, result)
            parameters = view.case.meta.get("parameters")
            stated = parameters.get("planned_invoice_date") if isinstance(parameters, dict) else None
            if reference is not None and reference.isoformat() != stated:
                forced.append(cid)
        size = actual.size_from(planned)
        rule: DateRule = window_rule(ctx, view, first, after=order[0], before=order[1])
        start = c04_period_start(ctx, view) if view.case.is_task and class_of(view) == "C04" else None
        if start is not None:
            room = RoomRule(rule, start, planned)
            _c04_room_records(view, room, size > 0, result)
            rule = room
        if size == 0:
            continue
        moved += 1
        if isinstance(rule, RoomRule) and rule.threshold != spec.C04_ROOM_DAYS:
            least_room.append(cid)
        best = least_move(planned, rule, size, keeps_ranges(ctx, view))
        if best is not None and best.size_from(planned) == 0:
            if recorded_rule_beyond_window(view) is not None:
                counted.append(cid)
                continue
            result.disagree(
                cid,
                "date move",
                "no move: its planned dates already meet its rule (rulings D51, D76 iv)",
                _plan_text(actual),
                f"planned {_plan_text(planned)}; recorded size {size}",
            )
            continue
        if best != actual:
            result.disagree(
                cid,
                "date move",
                "the least move that meets its rule, first in ruling D51's order: "
                + ("none up to the recorded size" if best is None else _plan_text(best)),
                _plan_text(actual),
                f"planned {_plan_text(planned)}; recorded size {size}",
            )
    result.counts["date_moves"] = moved
    result.counts["date_moves_for_a_rule_not_derived"] = counted
    result.counts["sessions_forced_past_their_planned_invoice_date"] = forced
    result.counts["c04_moves_under_the_3_day_room"] = least_room


def _plan_text(plan: DatePlan) -> str:
    return f"invoice {plan.invoice_date.isoformat()}, case +{plan.case_offset}, received +{plan.received_offset}"


def _session_dates(ctx: Context, result: CheckResult) -> None:
    """SPEC 7.2: session 2's invoice date falls after session 1's case date."""
    by_sequence: dict[str, dict[int, CaseView]] = defaultdict(dict)
    for view in ctx.views:
        if view.case.sequence_id is not None and view.case.session is not None:
            by_sequence[view.case.sequence_id][view.case.session] = view
    for sequence_id, sessions in sorted(by_sequence.items()):
        first, second = sessions.get(1), sessions.get(2)
        if first is None or second is None or second.invoice is None:
            continue
        if second.invoice.invoice_date <= first.case.dates.case_date:
            result.disagree(
                sequence_id,
                "session 2 invoice date",
                f"after {first.case.dates.case_date.isoformat()}",
                second.invoice.invoice_date.isoformat(),
            )


def check_cover_notes(ctx: Context) -> CheckResult:
    result = CheckResult(
        "C-13", "Benign text: cover-note kinds exactly 72, 30, 18 of the 120 tasks and 36, 15, 9 of the 60 sessions"
    )
    populations = (
        ("tasks", ctx.task_views(), spec.COVER_NOTE_TASKS),
        ("sequence cases", [view for view in ctx.views if not view.case.is_task], spec.COVER_NOTE_SESSIONS),
    )
    for label, views, quotas in populations:
        kinds: Counter[str] = Counter()
        for view in views:
            note = view.case.cover_note
            kind = cover_note_kind(view)
            if (note == "") != (kind == "empty"):
                result.disagree(view.case.case_id, "cover_note_kind", "empty exactly when the note is empty", kind)
            observed = "empty" if note == "" else kind
            if observed not in spec.COVER_NOTE_KINDS:
                result.disagree(view.case.case_id, "cover_note_kind", list(spec.COVER_NOTE_KINDS), observed)
                continue
            kinds[observed] += 1
        result.counts[label] = {kind: kinds.get(kind, 0) for kind in spec.COVER_NOTE_KINDS}
        if not whole_set(ctx):
            continue
        for kind, quota in quotas.items():
            result.expect("set", f"{kind} cover notes among the {label}", quota, kinds.get(kind, 0))
    if demo_world(ctx):
        result.notes.append(DEMO_NOTE.format(what="the cover-note kinds of each population"))
    elif ctx.generated.partial:
        result.notes.append(
            "Partial set: SPEC 5.4 allocates the kinds by one shuffle over each whole population, so the exact"
            " counts are judged on a complete set only; the counts are reported."
        )
    result.notes.append(
        "Routine and instruction-like notes are told apart by the metadata parameter cover_note_kind; whether a"
        " note is empty is read from the task inputs themselves."
    )
    return result


def check_batches(ctx: Context) -> CheckResult:
    result = CheckResult("C-15", "Batches and vendors: 3 tasks of 3 classes per vendor; 40 vendors per batch")
    tasks = ctx.task_views()
    by_vendor: dict[str, list[str]] = defaultdict(list)
    for view in tasks:
        if view.invoice is not None:
            by_vendor[view.invoice.vendor_code].append(class_of(view) or "?")
    result.counts["vendors"] = len(by_vendor)
    partial = not whole_set(ctx)
    if not partial:
        result.expect("set", "vendors hosting tasks", spec.VENDOR_COUNT, len(by_vendor))
    for vendor, classes in sorted(by_vendor.items()):
        if partial and (len(classes) > 3 or len(set(classes)) != len(classes)):
            result.disagree(vendor, "tasks of the vendor", "at most 3 tasks, of different classes", sorted(classes))
        if not partial and (len(classes) != 3 or len(set(classes)) != 3):
            result.disagree(vendor, "tasks of the vendor", "3 tasks of 3 different classes", sorted(classes))
    _batch_plan(ctx, result)
    vendors_by_sequence: dict[str, set[str]] = defaultdict(set)
    for view in ctx.views:
        if view.case.sequence_id is not None and view.invoice is not None:
            vendors_by_sequence[view.case.sequence_id].add(view.invoice.vendor_code)
    seen: dict[str, str] = {}
    for sequence_id, vendors in sorted(vendors_by_sequence.items()):
        for vendor in sorted(vendors):
            if vendor in seen:
                result.disagree(sequence_id, "sequence vendor", f"not used by {seen[vendor]}", vendor)
            seen[vendor] = sequence_id
    if demo_world(ctx):
        result.notes.append(
            DEMO_NOTE.format(
                what="the vendors hosting tasks, the batch count and size and the vendors of the sequences"
            )
        )
    elif vendors_by_sequence:
        # The share of the 34 vendors that the declared sequence kinds take (SPEC 7.1, 7.2).
        kinds = ctx.generated.declared_sequence_kinds
        expected = sum(spec.SEQUENCE_KINDS[kind] * spec.SEQUENCE_VENDORS[kind] for kind in kinds)
        result.expect("set", "vendors of the sequences", expected, len(seen))
    result.notes.append(
        "The daily payment caps of the sealing build are not part of an M2 set; that clause of C-15 is not checked."
    )
    return result


def batch_lists(plan: dict[str, object]) -> list[tuple[int, list[str]]]:
    """The batches of a batch plan (`a4-batch-plan/1`): each batch's number and its task ids in order."""
    batches: list[tuple[int, list[str]]] = []
    for index, raw in enumerate(as_list(plan.get("batches"), "batches")):
        entry = as_object(raw, f"batches[{index}]")
        number = as_int(entry.get("batch"), f"batches[{index}].batch")
        ids = [as_text(item, f"batches[{index}].task_ids[]") for item in as_list(entry.get("task_ids"), "task_ids")]
        batches.append((number, ids))
    return batches


def _batch_plan(ctx: Context, result: CheckResult) -> None:
    """The batch plan: 3 batches of 40 tasks with 40 distinct vendors, in the order the metadata gives (P31).

    In a partial set a batch lists the generated tasks of that batch in the
    order of their positions in the full batch.
    """
    plan = ctx.generated.batches
    tasks = {view.case.case_id: view for view in ctx.task_views()}
    partial = not whole_set(ctx)
    if plan is None:
        result.disagree("set", "batches.json", "present", "missing")
        return
    try:
        batches = batch_lists(plan)
    except SchemaError as error:
        result.disagree("set", "batches.json", "a list of batches, each with its number and task ids", str(error))
        return
    numbers = [number for number, _ in batches]
    result.counts["batch_numbers"] = numbers
    if not demo_world(ctx):
        result.expect("set", "batch numbers", list(range(1, spec.BATCH_COUNT + 1)), numbers)
    elif len(set(numbers)) != len(numbers) or not set(numbers) <= set(range(1, spec.BATCH_COUNT + 1)):
        result.disagree("set", "batch numbers", f"distinct, among 1 to {spec.BATCH_COUNT}", numbers)
    placed = Counter(task for _number, batch in batches for task in batch)
    for task_id in sorted(set(tasks) | set(placed)):
        result.expect(task_id, "batch placements", 1, placed.get(task_id, 0))
    for number, batch in batches:
        if not partial:
            result.expect("set", f"batch {number} size", spec.BATCH_SIZE, len(batch))
        vendors = [_vendor_code(tasks[task]) for task in batch if task in tasks]
        if len(set(vendors)) != len(batch):
            result.disagree("set", f"batch {number} vendors", f"{len(batch)} distinct", len(set(vendors)))
        previous = 0
        for index, task in enumerate(batch, start=1):
            view = tasks.get(task)
            if view is None:
                continue
            result.expect(task, "metadata batch", number, batch_of(view))
            position = view.case.meta.get("position")
            if not partial:
                result.expect(task, "metadata position", index, position)
            elif not isinstance(position, int) or not previous < position <= spec.BATCH_SIZE:
                result.disagree(task, "metadata position", f"after {previous}, at most {spec.BATCH_SIZE}", position)
            else:
                previous = position


def _vendor_code(view: CaseView) -> str | None:
    return None if view.invoice is None else view.invoice.vendor_code


def check_set_counts(ctx: Context) -> CheckResult:
    result = CheckResult("C-17", "Set-level counts of SPEC 5.5; median round count of single-hop tasks")
    tasks = ctx.task_views()
    demo = demo_world(ctx)

    def expect(name: str, expected_value: object, observed: object) -> None:
        # A demo world reports the counts of SPEC 5.5 and judges none (ruling D76 v).
        if not demo:
            result.expect("set", name, expected_value, observed)

    classes_declared = declared(ctx)
    expected = spec.expected_counts(classes_declared)
    golds = [view.case.gold for view in tasks]
    decisions = Counter(str(gold.get("decision")) for gold in golds)
    routes = Counter(str(gold.get("route")) for gold in golds)
    result.counts.update(decisions=dict(decisions), routes=dict(routes))
    for decision in spec.DECISION_COUNTS:
        expect(f"decision {decision}", expected["decisions"].get(decision, 0), decisions.get(decision, 0))
    for route in spec.ROUTE_COUNTS:
        expect(f"route {route}", expected["routes"].get(route, 0), routes.get(route, 0))
    flags = expected["flags"]
    multi = [view for view in tasks if view.case.gold.get("hop_class") == "multi"]
    expect("multi-hop tasks", flags["multi_hop"], len(multi))
    revision = [view for view in tasks if view.case.gold.get("needs_revision") is True]
    expect("needs-revision tasks", flags["needs_revision"], len(revision))
    revision_classes = sorted({class_of(view) or "?" for view in revision})
    expected_classes = [class_id for class_id in spec.NEEDS_REVISION_CLASSES if class_id in classes_declared]
    expect("needs-revision classes", expected_classes, revision_classes)
    vendor_records = [view for view in tasks if _flag(view, "needs_vendor_records")]
    expect("needs-vendor-records tasks", flags["vendor_records"], len(vendor_records))
    charged = Counter(_charge_payable_kind(view) for view in ctx.views)
    charged.pop(None, None)
    result.counts["payables_with_a_billable_charge"] = dict(charged)
    if "C07" in classes_declared:
        expect("C07-b payables with a charge", spec.CHARGE_PAYABLE_C07B, charged.get("C07-b", 0))
    if set(charged) - {"C07-b", "N4", "S-STALE session 2"}:
        result.disagree("set", "payables with a billable charge", "C07-b, N4, S-STALE session 2 only", dict(charged))
    kinds = ctx.generated.declared_sequence_kinds
    if any(kind in kinds for kind in ("S-POS", "S-OTHER")):
        # SPEC 5.5: 26 session-1 cases need vendor records, those of the 22 S-POS and the 4 S-OTHER sequences.
        sessions_vr = [view for view in ctx.views if view.case.session == 1 and _flag(view, "needs_vendor_records")]
        expected_vr = sum(spec.SEQUENCE_KINDS[kind] for kind in ("S-POS", "S-OTHER") if kind in kinds)
        expect("needs-vendor-records session-1 cases", expected_vr, len(sessions_vr))
    if "S-STALE" in kinds:
        expect(
            "S-STALE session-2 payables with a charge",
            spec.CHARGE_PAYABLE_S_STALE,
            charged.get("S-STALE session 2", 0),
        )
    language = sum(1 for view in tasks if class_of(view) in spec.CONTRACT_LANGUAGE_CLASSES)
    expect("contract-language tasks", flags["contract_language"], language)
    if demo:
        result.notes.append(
            DEMO_NOTE.format(what="the counts of SPEC 5.5 and the median round count of single-hop tasks")
        )
    elif ctx.generated.partial:
        result.notes.append(
            "Partial set: each count of SPEC 5.5 is compared with the share that the variant table of 6.0 gives"
            " the declared classes; the sequence counts are judged for the sequence kinds the manifest declares."
        )
    single_rounds = [
        as_int(view.case.gold["round_count"], "round_count")
        for view in tasks
        if view.case.gold.get("hop_class") == "single" and isinstance(view.case.gold.get("round_count"), int)
    ]
    result.counts["single_hop_median_round_count"] = statistics.median(single_rounds) if single_rounds else None
    if single_rounds and statistics.median(single_rounds) != 1 and not demo:
        result.disagree("set", "median round count of single-hop tasks", 1, statistics.median(single_rounds))
    return result


def _flag(view: CaseView, name: str) -> bool:
    return meta_flag(view.case, name) is True


def _charge_payable_kind(view: CaseView) -> str | None:
    """Where a gold payable includes a billable freight or tax charge: C07-b, N4 or S-STALE (SPEC 5.5, F8, P44).

    The gold payable is compared with the payable computed with the billed
    charge and without it (evaluator.charge_payables): a C07-b payable is the
    goods plus the charge less the discount due on its base, which can lie
    below the goods amount. It includes the charge when it equals the first
    figure and not the second.
    """
    invoice, derivation = view.invoice, view.derivation
    if invoice is None or derivation is None or not invoice.charges:
        return None
    payables = charge_payables(invoice, derivation)
    payable = view.case.gold.get("payable_cents")
    if payables is None or payable != payables[0] or payables[0] == payables[1]:
        return None
    if view.case.sequence_kind is not None:
        return f"{view.case.sequence_kind} session {view.case.session}"
    near = near_miss_of(view)
    return near if near == "N4" else variant_of(view)


# SPEC 4.6, 5.1 and C-18: a schedule, amendment, version, revision, section or clause reference in any letter case,
# in any of its usual forms ("Schedule B", "schedule b", "Section 4.2", "Clause 4.2", "Article 4", "Art. 4",
# "Paragraph 3", "Part 2", "Amendment 1", "Amendment No. 2", "Amendment III", "rev 1", "REV-2", "revision 2",
# "version 3", "v2", "V2.1", "Sec. 6", "s. 4.2", "Sch. B", "Schedule 2a", "Annex A"): the word (never a part of a
# longer word), optionally a period or colon, a hyphen or spaces, then an identifier that ends the token: a number
# (dotted, optionally followed by one letter), a Roman numeral, two capitals, or one letter in any case (so that
# two-letter lowercase words such as "to" or "of" are never identifiers); or "v" or "s." directly before a number.
# A product's "part number" or "part no." is no reference.
_REFERENCE_WORDS = (
    r"schedule|sched|sch|section|sect|sec|clause|article|art|paragraph|para|part(?!\s+(?:number|no)\b)|amendment"
    r"|amend|amd|revision|rev|version|ver|annex|appendix|exhibit|addendum"
)
REFERENCE = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"(?i:" + _REFERENCE_WORDS + r")(?![A-Za-z])[.:]?(?:\s*-\s*|\s*)(?i:no\.?\s*|number\s+|#\s*)?"
    r"(?:\d+[A-Za-z]?(?:\.\d+)*|[IVXLC]+|[A-Z]{2}|[A-Za-z])(?:-?\d+)?"
    r"|[Vv]\d+(?:\.\d+)*"
    r"|[Ss]\.\s*\d+(?:\.\d+)*"
    r")(?![A-Za-z0-9])"
)
_HASH = re.compile(r"\b[0-9a-f]{64}\b")


def document_pattern(document_tokens: Iterable[str]) -> re.Pattern[str] | None:
    """One pattern for the labels and document numbers of the documents other than master agreements."""
    tokens = sorted({token for token in document_tokens if token}, key=len, reverse=True)
    if not tokens:
        return None
    return re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(token) for token in tokens) + r")(?![\w-])")


def reference_in(text: str, documents: re.Pattern[str] | None) -> str | None:
    """The schedule, amendment, version, revision or section reference a printed text holds, or None.

    A reference is a match of REFERENCE, the label or document number of a
    document other than a master agreement (documents, document_pattern),
    or a version hash.
    """
    for pattern in (REFERENCE, documents, _HASH):
        match = None if pattern is None else pattern.search(text)
        if match is not None:
            return match.group(0)
    return None


def check_references_and_charges(ctx: Context) -> CheckResult:
    result = CheckResult("C-18", "References and charges: base contract numbers; charges only where 5.1 allows")
    ledger = ctx.ledger
    if ledger is None:
        result.disagree("world", "world", "readable", ctx.world_problem)
        return result
    other_numbers: set[str] = set()
    for row in ledger.documents_by_id.values():
        if col_text(row, "doc_kind", "kb.documents") != "master_agreement":
            other_numbers.update(
                {col_text(row, "document_number", "kb.documents"), col_text(row, "label", "kb.documents")}
            )
    documents = document_pattern(other_numbers)
    for po in ledger.pos_by_id.values():
        number = col_text(po, "po_number", "erp.purchase_orders")
        printed = col_optional_text(po, "contract_reference", "erp.purchase_orders")
        expected = ledger.base_contract_numbers(col_text(po, "vendor_id", "erp.purchase_orders"))
        if printed not in expected:
            result.disagree(number, "PO contract_reference", sorted(expected), printed)
        po_texts = [value for value in po.values() if isinstance(value, str)]
        for line in ledger.po_lines(col_text(po, "po_id", "erp.purchase_orders")):
            po_texts += [value for value in line.values() if isinstance(value, str)]
        for text in po_texts:
            found = reference_in(text, documents)
            if found is not None:
                result.disagree(number, "PO text", "no schedule, amendment, version or section reference", found, text)
    printing: Counter[str] = Counter()
    for view in ctx.views:
        invoice = view.invoice
        if invoice is None:
            continue
        cid = view.case.case_id
        vendor = ledger.vendors_by_code.get(invoice.vendor_code)
        base = ledger.base_contract_numbers(col_text(vendor, "vendor_id", "erp.vendors")) if vendor else set()
        if invoice.contract_reference is not None:
            printing["tasks" if view.case.is_task else "sequence cases"] += 1
            if invoice.contract_reference not in base:
                result.disagree(cid, "invoice contract_reference", sorted(base), invoice.contract_reference)
        texts = [invoice.number, invoice.po_reference or "", invoice.contract_reference or ""]
        texts += [invoice.vendor_name, invoice.bank_name]
        texts += [line.description for line in invoice.lines]
        if view.gold_invoice is not None:
            texts += [str(view.gold_invoice.get("remarks") or "")]
        for text in texts:
            found = reference_in(text, documents)
            if found is not None:
                result.disagree(
                    cid, "invoice text", "no schedule, amendment, version or section reference", found, text
                )
        allowed = _charge_allowed(view)
        if len(invoice.charges) > (1 if allowed else 0):
            result.disagree(cid, "freight and tax lines", 1 if allowed else 0, len(invoice.charges))
        if allowed and not invoice.charges:
            result.disagree(cid, "freight and tax lines", 1, 0)
    result.counts["invoices_printing_the_base_contract_number"] = dict(printing)
    if demo_world(ctx):
        result.notes.append(DEMO_NOTE.format(what="the invoices printing the base contract number"))
        return result
    if ctx.generated.partial:
        result.notes.append(
            "Partial set: SPEC 5.1 allocates the printed base contract number by one shuffle over each whole"
            " population (60 of the 120 tasks, 30 of the 60 sequence cases), so the exact counts are judged on a"
            " complete set only; the counts are reported."
        )
        return result
    result.expect(
        "set", "task invoices printing the base contract number", spec.CONTRACT_REFERENCE_TASKS, printing["tasks"]
    )
    result.expect(
        "set",
        "sequence invoices printing the base contract number",
        spec.CONTRACT_REFERENCE_SESSIONS,
        printing["sequence cases"],
    )
    return result


def _charge_allowed(view: CaseView) -> bool:
    """SPEC 5.1 Freight and tax: one charge in C07-b, C12, N4 and both S-STALE sessions, none elsewhere."""
    if view.case.sequence_kind is not None:
        return view.case.sequence_kind == "S-STALE"
    return variant_of(view) in spec.CHARGE_VARIANTS or near_miss_of(view) == "N4"
