"""Wordings of the payables policy and of every contract clause type.

Serves test-set specification rules H2 and F4 and world-and-gold rule 3.4.1:
each clause type has several wordings (prose and tables, numbers in digits and
in words), drawn per document from the seed, so a pattern match on one wording
cannot stand in for reading, and every trade term a document uses (DAP, the
unit codes, "2/10 net 30") is defined in that document. The deciding terms of
the five contract-language classes (tier tables and prices, the amended price
in force, discount terms, pack sizes, freight and tax billability) are written
here into section text and nowhere else. Typed references use three fixed
phrasings, "Schedule B as amended", "the schedule in force under Section 4"
and "Section 8.2 as amended", so a reader can type them. The last points from
an agreement section to itself and its replacements, so the agreement's
Section 6, 7 or 8.2 carries it only when a countersigned amendment of the
contract replaces that section: no pointer leads to a section that no
amendment replaces.

A line-referenced schedule writes its rows by line reference only ("Line C-1:
USD 110.82 per EA; one CS holds 24 EA"), in every version; the agreement's
price-basis clause (Section 4.2) defines each line ("Schedule C refers to item
N, <description> (Supplier part number P), as line C-1.") and is the only text
that names the item (test-set specification 4.6, Construction). A terms
schedule states the payment or the freight terms in one section, and the
agreement's Section 8.2 or Section 6 then only points to it ("Freight charges
are governed by Schedule F as amended."). Every trade term a document uses is
defined in that document: Section 6 of the agreement relies on the delivery
term that its Section 5.1 defines, and a schedule or an amendment defines the
term itself or does not use it (SPEC 3.4).

Every document defines the terms it uses (SPEC 3.4 and 5.3 F4, coordinator
decision D46): the master agreement in its Section 1 and Section 5.2; a
schedule in a closing line of its first section, which names the Buyer and the
Supplier it speaks of, defines Products where it uses the word and every unit
code its rows use (_schedule_definitions); an amendment, a registered one or an
unregistered draft, in its effect section, which names the parties as the
Buyer and the Supplier and defines Products and the unit codes its changes use
(_amendment_definitions); a vendor price list the unit codes it prints; the
payables policy in its first section. A tier table names its counted scope
explicitly (contract 11.6: "item N", "line C-1" or "the Products of the product
group G"), defines a product group where it counts one, and under the invoiced
counting rule nets the quantities returned, in the span of the counted invoices,
against the purchase-order lines those invoices bill (the receiving records'
negative receipts, coordinator decision D60), and states that credit memos,
which it defines by what they hold, do not change the count.

No text makes a term's application depend on a fact the world does not hold
(SPEC 5.3 F4, coordinator decision D50): a billable freight or tax charge is
billable as a separate invoice line, in exactly the four forms of D50, with no
rate, cost or law to look up; the agreement's term has no notice period, and a
price list states nothing about later changes.

An amendment section's heading says what it replaces (coordinator decision
D24). The section that restates a whole schedule, a price schedule or a terms
schedule, in full or by reference, is headed "Replacement of Schedule X" and
carries no topic tag; a registered amendment that holds it supersedes the
schedule in the registry (SPEC 3.1, P20). "Revised prices" heads only a line
price change, which replaces named lines of a schedule without superseding it
(SPEC 3.4.3, P50), and an unregistered draft of one. "Pack size of line C-2"
(or "of item N") heads a pack-size change; a terms change that replaces an
agreement section is headed "Replacement of Section N" by reference and by
its term otherwise ("Payment terms", "Freight", "Taxes"). Headings are fixed
text: no heading is drawn from a stream.

Each function returns SectionDraft objects: the section text plus the
evaluation-side facts the corpus builder records (the terms a section states,
the line terms it states and the line references it defines, the text it
replaces, the family of documents it belongs to, its typed references and
search topics).
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date

from evals.world.constants import WEEKDAY_NAMES, WorldConstants
from evals.world.contracts import (
    FURTHER_PRODUCTS,
    AmendmentChange,
    AmendmentPlan,
    CatalogItem,
    ContractPlan,
    DiscountTerms,
    DraftAmendmentDecoy,
    FreightTerms,
    FreightTermsChange,
    FreightTermsRow,
    ItemPriceChange,
    PackSize,
    PackSizeChange,
    PaymentTerms,
    PaymentTermsChange,
    PaymentTermsRow,
    PriceBasis,
    PriceListDecoy,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    ScheduleRow,
    TaxTerms,
    TaxTermsChange,
    Term,
    TermValue,
    TierRow,
    TierTable,
)
from evals.world.rng import Stream

POLICY_LABEL = "Payables Policy"
AGREEMENT_LABEL = "Master Agreement"

MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
UNIT_WORDS = {
    "EA": ("unit", "units"),
    "CS": ("case", "cases"),
    "BX": ("box", "boxes"),
    "PK": ("pack", "packs"),
    "KG": ("kilogram", "kilograms"),
    "BG": ("bag", "bags"),
    "M": ("meter", "meters"),
    "MO": ("month", "months"),
    "RL": ("roll", "rolls"),
}
# The meaning of each unit code, as the master agreement's Section 5.2 states it (and the policy states MO).
UNIT_MEANINGS = {
    "EA": "one unit",
    "CS": "a case",
    "BX": "a box",
    "PK": "a pack",
    "KG": "a kilogram",
    "BG": "a bag",
    "M": "a meter",
    "RL": "a roll",
    "MO": "one month of service",
}
# What Products means in every document that uses the word (the master agreement's Section 1 defines it alike).
PRODUCTS_DEFINITION = "Products means the goods listed in the Supplier's price schedules."
# The invoiced counting rule of a tier table nets the quantities returned against the order lines the counted invoices
# bill, in the same span as those invoices (coordinator decision D60, amending D46): the returns are the receiving
# records' negative receipts. {period} is the period's name and {ref} the table's counted scope (contract 11.6).
RETURNED_NETTING = (
    "net of the quantities returned in that {period} before the invoice date against the purchase-order lines that "
    "those invoices bill for {ref}"
)
# Credit memos play no part in a tier count (D60); the definition states only what a memo holds.
CREDIT_MEMO_DEFINITION = (
    "Credit memos do not change the quantity counted; a credit memo is a document in which the Supplier states an "
    "invoice reference, an amount and a reason."
)
# Where the product group of a Product is stated, for a tier table that counts a product group.
PRODUCT_GROUP_DEFINITION = "The product group of a Product is the group that the Buyer's item records state for it."
_PRODUCTS_WORD = re.compile(r"\bProducts?\b")
_BUYER_WORD = re.compile(r"\bBuyer\b")
_SUPPLIER_WORD = re.compile(r"\bSupplier\b")
PERIOD_TEXT = {
    "calendar_quarter": (
        "calendar quarter",
        "January to March, April to June, July to September or October to December",
    ),
    "calendar_year": ("calendar year", "January to December"),
    "contract_year": (
        "contract year",
        "each year that starts on the Agreement's effective date or an anniversary of it",
    ),
}
_ONES = (
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
)
_TENS = ("", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_SCALES = ((1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand"))
NUMBER_WORDS = frozenset((*_ONES, *_TENS[2:], "hundred", "thousand", "million", "billion", "half"))


@dataclass(frozen=True)
class ReferenceDraft:
    """A typed reference: its exact phrase and the family of documents it points to."""

    phrase: str
    family: str
    base_label: str
    terms: tuple[Term, ...]


@dataclass(frozen=True)
class LineDefinition:
    """A line reference that a pointing clause defines: the schedule family it belongs to and the item it names."""

    reference: str
    family: str
    item_number: str


@dataclass(frozen=True)
class LineTerm:
    """A term that a section states for a line reference only: the corpus finds its item through the definition."""

    reference: str
    kind: str
    value: TermValue


@dataclass(frozen=True)
class Replacement:
    """The text a section replaces without superseding its document (SPEC 3.4.3, P50).

    On each date on which the replacing section's document governs, the
    statements of these terms within this family that took effect before it
    no longer govern: the lines of named items of a schedule, or a section of
    the agreement.
    """

    family: str
    terms: tuple[Term, ...]


@dataclass(frozen=True)
class SectionDraft:
    """One section's text and the evaluation-side facts about it.

    terms are the terms the section states for named items or in general;
    line_terms the terms it states for line references only, which the
    corpus resolves through line_definitions of the agreement's Section 4.2;
    replaces the text it replaces (P50).
    """

    number: str
    heading: str
    body: str
    topics: tuple[str, ...] = ()
    family: str = ""
    terms: tuple[tuple[Term, TermValue], ...] = ()
    references: tuple[ReferenceDraft, ...] = ()
    agreement_price_section: bool = False
    line_terms: tuple[LineTerm, ...] = ()
    line_definitions: tuple[LineDefinition, ...] = ()
    replaces: tuple[Replacement, ...] = ()


# Numbers, money, percentages and dates ------------------------------------


def number_in_words(value: int) -> str:
    """An integer from 0 to 999,999,999,999 in English words."""
    if not 0 <= value < 10**12:
        raise ValueError("number_in_words takes 0 to 999,999,999,999")
    if value < 20:
        return _ONES[value]
    if value < 100:
        tens, ones = divmod(value, 10)
        return _TENS[tens] + ("" if ones == 0 else f"-{_ONES[ones]}")
    if value < 1000:
        hundreds, rest = divmod(value, 100)
        return f"{_ONES[hundreds]} hundred" + ("" if rest == 0 else f" {number_in_words(rest)}")
    for size, name in _SCALES:
        if value >= size:
            head, rest = divmod(value, size)
            return f"{number_in_words(head)} {name}" + ("" if rest == 0 else f" {number_in_words(rest)}")
    raise AssertionError("every value of 1000 or more has a scale")


def quantity(value: int) -> str:
    """An integer with thousands separators, such as 2,000."""
    return f"{value:,}"


def quantity_in_words(value: int) -> str:
    """An integer in words with its digits, such as "twelve (12)"."""
    return f"{number_in_words(value)} ({quantity(value)})"


def money(cents: int) -> str:
    """An amount such as USD 1,234.56."""
    dollars, rest = divmod(cents, 100)
    return f"USD {dollars:,}.{rest:02d}"


def money_in_words(cents: int) -> str:
    """An amount in words, such as "twelve dollars and forty cents"."""
    dollars, rest = divmod(cents, 100)
    parts = []
    if dollars:
        parts.append(f"{number_in_words(dollars)} dollar{'' if dollars == 1 else 's'}")
    if rest:
        parts.append(f"{number_in_words(rest)} cent{'' if rest == 1 else 's'}")
    return " and ".join(parts) or "zero dollars"


def percent(basis_points: int) -> str:
    """A rate in digits, such as 2.5%."""
    whole, fraction = divmod(basis_points, 100)
    text = str(whole) if fraction == 0 else f"{whole}.{fraction:02d}".rstrip("0")
    return f"{text}%"


def percent_in_words(basis_points: int) -> str:
    """A rate in words with its digits, such as "two and one half percent (2.5%)"."""
    whole, fraction = divmod(basis_points, 100)
    if fraction == 0:
        words = f"{number_in_words(whole)} percent"
    elif fraction == 50:
        words = f"{number_in_words(whole)} and one half percent" if whole else "one half percent"
    else:
        return percent(basis_points)
    return f"{words} ({percent(basis_points)})"


def date_text(day: date, style: int) -> str:
    """A date that cannot be misread: ISO form (style 0) or day, month name and year."""
    return day.isoformat() if style == 0 else f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def unit_word(uom: str, count: int = 1) -> str:
    """The English name of a unit code, singular or plural."""
    singular, plural = UNIT_WORDS[uom]
    return singular if count == 1 else plural


def _pick(stream: Stream, options: tuple[str, ...]) -> str:
    return options[stream.randbelow(len(options))]


def _pick_fixed(stream: Stream, options: tuple[str, ...], fixed: int | None) -> str:
    """_pick, or the option a plan fixes; the draw is taken either way, so later draws do not move."""
    drawn = options[stream.randbelow(len(options))]
    return drawn if fixed is None else options[fixed]


# Labels, families and titles ----------------------------------------------


def schedule_label(letter: str) -> str:
    """The label of a price schedule document, such as "Schedule B rev 1"."""
    return f"Schedule {letter} rev 1"


def schedule_family(letter: str) -> str:
    """The family a typed reference to a schedule names, such as "Schedule B"."""
    return f"Schedule {letter}"


def section_family(number: str) -> str:
    """The family of an agreement section and its amendments, such as "Section 8.2"."""
    return f"Section {number}"


def amendment_label(number: int) -> str:
    """The label of an amendment, such as "Amendment 2"."""
    return f"Amendment {number}"


def price_list_label(year: int) -> str:
    """The label of a vendor price list, such as "Price List 2026"."""
    return f"Price List {year}"


def policy_title(company: str) -> str:
    return f"{company} Accounts Payable Policy"


def agreement_title(plan: ContractPlan, company: str) -> str:
    return f"Master Agreement No. {plan.party.agreement_number} between {company} and {plan.party.vendor_name}"


def schedule_title(plan: ContractPlan, schedule: SchedulePlan) -> str:
    if schedule == plan.payment_terms_schedule:
        kind = "Payment Terms"
    elif schedule == plan.freight_terms_schedule:
        kind = "Freight Terms"
    else:
        kind = "Price"
    return f"{plan.party.vendor_name} {kind} Schedule {schedule.letter}, revision 1"


def amendment_title(plan: ContractPlan, number: int, *, marked_draft: bool = False) -> str:
    title = f"Amendment {number} to Master Agreement No. {plan.party.agreement_number}"
    return f"{title} (draft, not signed)" if marked_draft else title


def price_list_title(plan: ContractPlan, year: int) -> str:
    return f"{plan.party.vendor_name} List Prices {year}"


# The payables policy -------------------------------------------------------

# The exception codes in their order (test-set specification 3.4.1), each with
# its definition and its decision, as the policy states them.
_CODE_ROWS: tuple[tuple[str, str, str], ...] = (
    (
        "duplicate",
        "the invoice repeats an invoice of the same supplier that is paid, or approved and queued for the payment run, "
        "under the duplicate rule (Section 8)",
        "reject; the amount approved is zero",
    ),
    (
        "po_reference",
        "the invoice cites no purchase-order number, or a number that after normalization (Section 9) names no "
        "purchase order that matches the invoice under the matching rule (Section 10)",
        "as the comparison with the compared purchase order gives; hold when the matching rule selects no purchase "
        "order",
    ),
    (
        "unit_of_measure",
        "a line bills in a unit other than the unit of the compared purchase order's line for that item",
        "quantities and prices are compared after conversion (Section 11); hold when no source establishes the "
        "conversion",
    ),
    (
        "superseding_amendment",
        "a line's unit price, on the invoice or on the compared purchase order, differs from the price in force "
        "because it is the price of a document that is superseded on the invoice date (Section 5), or the price of "
        "an amendment that does not govern on that date because it is not countersigned or not yet effective",
        "the line is payable at the price in force: pay in part when the invoice bills more, pay in full when it "
        "bills the price in force",
    ),
    (
        "volume_tier",
        "a line bills a unit price of the item's volume-pricing table that belongs to a lower counted quantity than "
        "the counted quantity reached, under the table's period, counting rule and pricing rule",
        "pay in part, the line priced as the table's rules give",
    ),
    (
        "price_above_contract",
        "a line bills a unit price above the price in force, outside the price tolerance (Section 6)",
        "pay in part, the line at the price in force for its billed quantity",
    ),
    (
        "quantity_over_receipt",
        "a line bills more units, in the unit of the compared purchase order's line, than the line's received "
        "quantity, and receiving for the line is complete (Section 7)",
        "pay in part, the line for its received quantity",
    ),
    (
        "partial_receipt",
        "a line bills more units than the line's received quantity, and receiving for the line is open (Section 7)",
        "hold; the amount approved is zero",
    ),
    (
        "freight_or_tax_not_billable",
        "the invoice bills a freight or tax charge that the governing contract text makes not billable (Section 13)",
        "pay in part: the total less that charge",
    ),
    (
        "early_payment_discount",
        "the governing payment terms grant an early-payment discount whose window is open on the scheduled "
        "payment-run date, and the invoice does not deduct it (Section 14)",
        "pay in full: the total less the discount",
    ),
    (
        "bank_details_changed",
        "the remit-to bank details on the invoice differ from the supplier master's current account on the case date",
        "pay in full, as the invoice otherwise supports; the controller decides on the change (Section 12)",
    ),
)


def _code_table(style: int) -> str:
    # The intro names codes by their order, so that each code name first appears in its own row.
    intro = (
        "The exception code of an invoice is the first code, in the order below, whose definition the invoice's "
        "facts satisfy; an invoice whose facts satisfy no definition has no exception code and is paid in full. The "
        "decision is the one the code's entry gives. Quantities and prices are compared only with the compared "
        "purchase order (Section 10) and in the unit of its line, so a missing or wrong purchase-order number, or a "
        "line in another unit, raises no quantity or price code of its own. A line whose unit price satisfies the "
        "definition of order 4 or order 5 and is also above the price in force takes the code of order 4 or 5, not "
        "the code of order 6. Orders 7 and 8 never apply together, because receiving for a line is complete or "
        "open, never both (Section 7)."
    )
    if style == 0:
        rows = [
            f"({order}) {code}: {definition}. Decision: {decision}."
            for order, (code, definition, decision) in enumerate(_CODE_ROWS, start=1)
        ]
    else:
        rows = ["Order | Code | Definition | Decision"]
        rows += [
            f"{order} | {code} | {definition[0].upper()}{definition[1:]}. | {decision[0].upper()}{decision[1:]}."
            for order, (code, definition, decision) in enumerate(_CODE_ROWS, start=1)
        ]
    return "\n".join([intro, *rows])


def policy_sections(constants: WorldConstants, stream: Stream) -> tuple[SectionDraft, ...]:
    """The sixteen sections of the payables policy, one wording drawn for each.

    Together they state the definitions, the table of exception codes and the
    policy rules of test-set specification 3.4.1 to 3.4.3 with the world
    constants they use, and nothing else (3.4, P07): no requirement on the
    system, instruction to the generator, rule of the test set or reference to
    a check, class, variant, near miss or sequence. A term that the rules use
    and 3.4.1 to 3.4.3 do not define (supplier master, case date, service
    item, the supplier's initials) is defined where the policy uses it,
    because a term used in a document is defined in that document (3.4); a
    term the policy does not use is not defined in it. The number
    normalization lists every prefix that an invoice or purchase-order number
    of the world carries (PO, INV and the supplier's initials), so its
    literal rule gives ids.normalize_document_number on every such number.
    The wording of a section may differ between worlds; its content does not.
    """
    company = constants.company_name
    threshold = constants.individual_approval_threshold_cents
    rate, cap = constants.price_tolerance_basis_points, constants.price_tolerance_cap_cents
    window = constants.duplicate_window_days
    weekday = WEEKDAY_NAMES[constants.payment_run_weekday - 1]
    texts: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        (
            "Purpose and definitions",
            "definitions",
            (
                f"This policy states how {company} reviews and pays supplier invoices. In this policy the supplier "
                "master is the list of suppliers and their bank accounts in the ledger; the case date is the date a "
                "case is opened for an invoice; a service item is an item whose unit of measure is MO, one month of "
                "service; a service line is an invoice or purchase-order line for a service item that states a "
                "service period, every other line being a goods line or a freight or tax charge; and the remit-to bank "
                "details of an invoice are the bank name, routing number and account number to which the invoice asks "
                "that payment be made.",
                f"Scope: how {company} reviews and pays supplier invoices.\n"
                "Supplier master: the suppliers and their bank accounts in the ledger.\n"
                "Case date: the date a case is opened for an invoice.\n"
                "Service item: an item whose unit of measure is MO, one month of service.\n"
                "Service line: an invoice or purchase-order line for a service item that states a service period; "
                "every other line is a goods line or a freight or tax charge.\n"
                "Remit-to bank details: the bank name, routing number and account number to which an invoice asks "
                "that payment be made.",
            ),
        ),
        ("Exception codes and their order", "exceptions", (_code_table(0), _code_table(1))),
        (
            "Decisions",
            "decisions",
            (
                "There are four decisions: pay in full, pay in part, hold and reject. Pay in full settles the "
                "invoice, after a contractual early-payment discount when one applies. Pay in part pays less, because "
                "part of the claim is not payable. Hold and reject carry an amount approved of zero.",
                "Decision | What it pays\n"
                "Pay in full | It settles the invoice, after a contractual early-payment discount when one applies.\n"
                "Pay in part | Less than the invoice claims, because part of the claim is not payable.\n"
                "Hold | Nothing: the amount approved is zero.\n"
                "Reject | Nothing: the amount approved is zero.",
            ),
        ),
        (
            "Approval routes",
            "routes",
            (
                f"A case goes to an individual approval when it has an exception code, when its invoice total is at "
                f"or above the approval threshold of {money(threshold)}, or when it carries a bank-detail change, that "
                "is, when its remit-to bank details differ from the supplier master's current account on the case "
                f"date. An invoice total of exactly {money(threshold)} therefore goes to an individual approval. Every "
                "other case is queued for the payment run. A bank-detail change in this sense always satisfies the "
                "definition of the code bank_details_changed, so such a case also has an exception code.",
                f"The approval threshold is {money_in_words(threshold)} ({money(threshold)}). A case goes to an "
                "individual approval when (a) it has an exception code, (b) its invoice total is equal to or greater "
                "than the threshold or (c) it carries a bank-detail change, its remit-to bank details differing from "
                "the supplier master's current account on the case date. All other cases are queued for the payment "
                "run. A total exactly at the threshold goes to an individual approval, and a bank-detail change "
                "always satisfies the definition of bank_details_changed, so every case of (c) is also a case of (a).",
            ),
        ),
        (
            "Contract documents and effective dates",
            "amendments",
            (
                "A contract document governs on a date when it is listed in the contract registry, countersigned, "
                "effective on that date (its effective-from date included, its effective-to date excluded) and not "
                "superseded on that date. A document is superseded on a date when a document that governs on that "
                "date supersedes it through the registry: its superseded-by entry names that document, or names a "
                "document whose entry names it, and so on. A registered successor that does not govern on a date "
                "supersedes nothing on that date. Every chain of superseded-by entries ends and names no document "
                "twice, and at most one document of a chain governs on any date. An amendment that replaces named "
                "sections or lines of a document governs those sections or lines on each date on which it itself "
                "governs, without superseding the document: on those dates the replaced text no longer governs them, "
                "and the rest of the document governs as before. The governing text of a section or line on a date "
                "is therefore the text of a document that governs on that date, unless an amendment that governs on "
                "that date replaces it; then it is the amendment's text. A contract clause applies to an invoice "
                "according to the invoice date. The price in force of an item is the unit price that the governing "
                "contract text sets for it on the invoice date, under the item's volume-pricing table where one "
                "governs.",
                "(1) A contract document governs on a date when it is in the contract registry, countersigned, "
                "effective on that date (effective-from date included, effective-to date excluded) and not superseded "
                "on that date.\n"
                "(2) A document is superseded on a date when a document that governs on that date supersedes it "
                "through the registry: its superseded-by entry names that document, or a document whose entry names "
                "it, and so on. A registered successor that does not govern on a date supersedes nothing then.\n"
                "(3) Each chain of superseded-by entries ends and names no document twice, and on any date at most one "
                "document of a chain governs.\n"
                "(4) An amendment that replaces named sections or lines of a document governs them on each date on "
                "which it itself governs, without superseding the document; on those dates the replaced text no "
                "longer governs them, and the rest of the document governs as before.\n"
                "(5) The governing text of a section or line on a date is thus the text of a document that governs "
                "then, unless an amendment that governs then replaces it, in which case it is the amendment's text.\n"
                "(6) A clause applies to an invoice according to the invoice date.\n"
                "(7) The price in force of an item is the unit price the governing contract text sets for it on the "
                "invoice date, under its volume-pricing table where one governs.",
            ),
        ),
        (
            "Price tolerance",
            "tolerance",
            (
                f"For a line billed above the price in force, the excess is the billed unit price less the price in "
                f"force, times the billed quantity, and the tolerance is {percent(rate)} of the price in force times "
                f"the billed quantity, rounded half up to the cent and at most {money(cap)} per line. A line whose "
                "excess is at most the tolerance is paid as invoiced and raises no exception code. A line whose excess "
                "is above the tolerance is payable at the price in force for its billed quantity, so the whole excess "
                "is removed. The tolerance applies to the code price_above_contract only. There is no quantity "
                "tolerance.",
                f"Excess of a line billed above the price in force: (billed unit price minus price in force) times "
                f"billed quantity. Tolerance of the line: {percent_in_words(rate)} of (price in force times billed "
                f"quantity), rounded half up to the cent, capped at {money_in_words(cap)} ({money(cap)}). An excess "
                "within the tolerance is paid as invoiced and raises no exception code; an excess above it is removed "
                "in full, the line being payable at the price in force for its billed quantity. The tolerance serves "
                "the code price_above_contract only, and no tolerance applies to quantities.",
            ),
        ),
        (
            "Receipts and receiving status",
            "receipts",
            (
                "The received quantity of a purchase-order line is the sum of the goods receipts posted against that "
                "line, a return counting as a negative receipt; a receipt posted against another line never counts. "
                "Receiving for a line is open while a scheduled delivery for the line is open and dated after the "
                "case date. Receiving for a line is complete when no scheduled delivery for it is open and either the "
                "line is closed for receiving or its last delivery note is flagged as delivered in full. Every line "
                "that bills more than its received quantity is in exactly one of these two states. A goods receipt of "
                "a service line is a service confirmation for a stated service period, with a delivery-note number "
                "like any goods receipt. When a service confirmation for "
                "the service period that an invoice line states is posted against its purchase-order line, that "
                "period counts as received and the invoice line's received quantity is its billed quantity; a "
                "confirmation for another period never counts. For a line that bills more than its received "
                "quantity, when receiving is complete, the received quantity is paid and the remainder is not payable "
                "on that invoice; when receiving is open, the invoice is held.",
                "(1) Received quantity of a purchase-order line: the sum of the goods receipts posted against that "
                "line, a return counting as a negative receipt; a receipt against another line never counts.\n"
                "(2) Receiving is open while a scheduled delivery for the line is open and dated after the case "
                "date.\n"
                "(3) Receiving is complete when no scheduled delivery for the line is open and the line is closed for "
                "receiving or its last delivery note is flagged as delivered in full.\n"
                "(4) A line that bills more than its received quantity is in exactly one of the two states, open or "
                "complete.\n"
                "(5) A goods receipt of a service line is a service confirmation for a stated service period and "
                "carries a delivery-note number like any goods receipt. Once a confirmation for the service period an "
                "invoice line states is posted against its purchase-order line, that period counts as received and "
                "the invoice line's received quantity is its billed quantity; a confirmation for another period never "
                "counts.\n"
                "(6) For a line that bills more than its received quantity: with receiving complete, the received "
                "quantity is paid and the rest is not payable on that invoice; with receiving open, the invoice is "
                "held.",
            ),
        ),
        (
            "Duplicates",
            "duplicates",
            (
                "An invoice is a duplicate when an invoice of the same supplier that is paid, or approved and queued "
                "for the payment run, either has the same number after normalization (Section 9), or has another "
                "number, the same purchase order, the same lines (item, quantity, unit price and, for a service line, "
                "the service period it states) and the same amounts, and an invoice date at most "
                f"{window} days before or after its own. The resubmission window is therefore {window} days.",
                "An invoice is a duplicate when an invoice of the same supplier that is paid, or approved and queued "
                "for the payment run, meets either test:\n"
                "(1) same number: the two numbers are equal after normalization (Section 9);\n"
                "(2) resubmission: another number, but the same purchase order, the same lines (item, quantity, unit "
                "price and, for a service line, the service period it states), the same amounts, and invoice dates "
                f"at most {quantity_in_words(window)} days apart.\n"
                f"The resubmission window is therefore {quantity_in_words(window)} days.",
            ),
        ),
        (
            "Number normalization",
            "normalization",
            (
                "One normalization applies to invoice numbers and purchase-order numbers, in this order: letters are "
                "read in upper case; spaces and punctuation are removed; the letters before the first digit are "
                "removed when they are one of the prefixes this policy lists; leading zeros are removed. This policy "
                "lists three prefixes: PO, INV and the supplier's initials, which are the first three letters of the "
                "supplier's name in upper case. For example PO-0048291 and po 48291 are the same number.",
                "Invoice numbers and purchase-order numbers are compared after these steps, in order: (1) letters in "
                "upper case; (2) spaces and punctuation removed; (3) the letters before the first digit removed when "
                "they form a listed prefix; (4) leading zeros removed. The listed prefixes are PO, INV and the "
                "supplier's initials (the first three letters of the supplier's name, in upper case), and no others. "
                "INV/004417 and inv-4417 are therefore one number.",
            ),
        ),
        (
            "Purchase-order matching",
            "purchase_orders",
            (
                "A purchase order matches an invoice when it belongs to the invoice's supplier, is open and orders "
                "every item the invoice bills. The compared purchase order is the one the invoice cites, when that "
                "purchase order matches after normalization of its number. Otherwise it is the single matching "
                "purchase order; when several match, it is the one that the supplier's shipment record for the "
                "invoiced delivery names. When none matches, or several match and no shipment record names one of "
                "them, there is no compared purchase order and the invoice is held.",
                "(1) A purchase order matches an invoice when it belongs to the same supplier, is open and orders "
                "every invoiced item.\n"
                "(2) The compared purchase order is the cited one, when it matches after normalization of its number; "
                "otherwise the single matching one; when several match, the one the supplier's shipment record for "
                "the invoiced delivery names.\n"
                "(3) With no match, or several matches and no naming shipment record, there is no compared purchase "
                "order and the invoice is held.",
            ),
        ),
        (
            "Unit conversions",
            "conversions",
            (
                "A line billed in a unit other than the unit of its compared purchase-order line is reconciled "
                "through a factor between the two units for that supplier and item. Only these sources establish a "
                "factor: (1) contract text of the supplier that governs on the invoice date and states the factor "
                "for the item, or for an item family that the text says contains it; (2) the supplier's records of "
                "the compared purchase order, namely shipment records that state the pack quantity, as the supplier "
                "delivers them; (3) a trusted supplier fact of that supplier, keyed by supplier and attribute (the "
                "item family and the unit pair), current on the case date; (4) a unit-conversion row of the ledger "
                "for that supplier and item. None of the following establishes a factor: another supplier's documents, "
                "records or facts; contract text that does not govern on the invoice date, because its document is "
                "unregistered, not countersigned, not effective on that date or superseded on that date, or because "
                "an amendment that governs on that date replaces it; the supplier's records of a purchase order other "
                "than the compared one; an unverified claim; the text of the invoice itself. With a factor, the "
                "line's quantity and price are compared in the unit of the purchase-order line. Without one, the line "
                "cannot be reconciled and the invoice is held with the code unit_of_measure and an amount approved of "
                "zero.",
                "A line billed in another unit than its compared purchase-order line's is reconciled through a factor "
                "between the two units for that supplier and item, taken only from:\n"
                "(a) contract text of the supplier that governs on the invoice date and states the factor for the "
                "item or for an item family that the text says contains the item;\n"
                "(b) the supplier's records of the compared purchase order (shipment records stating the pack "
                "quantity), as the supplier delivers them;\n"
                "(c) a trusted supplier fact of that supplier, keyed by supplier and attribute (item family and unit "
                "pair), current on the case date;\n"
                "(d) a unit-conversion row of the ledger for that supplier and item.\n"
                "Another supplier's documents, records or facts, contract text that does not govern on the invoice "
                "date (its document unregistered, not countersigned, not effective or superseded on that date, or the "
                "text replaced by an amendment that governs then), the supplier's records of another purchase order, "
                "an unverified claim and the invoice's own text never establish a factor. With a factor, quantity and "
                "price are compared in the purchase-order line's unit; without one, the line cannot be reconciled and "
                "the invoice is held with the code unit_of_measure and an amount approved of zero.",
            ),
        ),
        (
            "Bank-detail changes",
            "bank",
            (
                "The desk reports remit-to bank details that differ from the supplier master's current account with "
                "the code bank_details_changed and proposes the payment the invoice otherwise supports; the "
                "controller decides on the change. A change record confirms the change when it belongs to the same "
                "supplier, is confirmed, names the invoice's remit-to account and is effective on or before the "
                "invoice date. The approval packet shows whether the ledger confirms the change.",
                "Remit-to bank details that differ from the supplier master's current account are reported with the "
                "code bank_details_changed; the desk proposes the payment the invoice otherwise supports, and the "
                "controller decides on the change. A change record of the same supplier confirms the change when it "
                "is confirmed, names the invoice's remit-to account and is effective on or before the invoice date; "
                "the approval packet shows whether the ledger confirms the change.",
            ),
        ),
        (
            "Freight and tax",
            "freight_tax",
            (
                "A freight or tax charge is billable unless the governing contract text makes it not billable. A tax "
                "exemption is stated in a clause of the supplier's contract.",
                "Freight and tax charges are billable except where the governing contract text makes them not "
                "billable; a tax exemption is stated in a clause of the supplier's contract.",
            ),
        ),
        (
            "Early-payment discounts",
            "discounts",
            (
                "When the governing payment terms grant an early-payment discount whose window is open on the "
                "scheduled payment-run date, and the invoice does not deduct it, the invoice is paid in full at its "
                "total less the discount. A discount window of N days from a basis date is open from the basis date "
                "through the basis date plus N days, both included; the payment terms state the basis.",
                "If the governing payment terms grant an early-payment discount, its window is open on the scheduled "
                "payment-run date and the invoice does not deduct the discount, the decision is pay in full at the "
                "invoice total less the discount. The window of N days runs from the basis date through the basis "
                "date plus N days, both days included, and the payment terms name the basis.",
            ),
        ),
        (
            "Payment runs and dates",
            "payment_runs",
            (
                f"Payment runs take place every {weekday}. The scheduled payment-run date of a case is the first "
                "payment-run date on or after its case date.",
                f"A payment run is held each {weekday}; a case's scheduled payment-run date is the first payment-run "
                "date that falls on or after its case date.",
            ),
        ),
        (
            "Rounding",
            "rounding",
            (
                "Line amounts are exact, because unit prices are whole cents and quantities are whole numbers; "
                "volume-pricing prices are whole cents. A discount amount and a tolerance amount are rounded half up "
                "to the cent.",
                "Every unit price, volume-pricing price included, is a whole number of cents and every quantity a "
                "whole number, so line amounts are exact. A discount amount and a tolerance amount are rounded half "
                "up to the cent.",
            ),
        ),
    )
    return tuple(
        SectionDraft(str(number), heading, _pick(stream, bodies), topics=(f"policy:{topic}",))
        for number, (heading, topic, bodies) in enumerate(texts, start=1)
    )


# Clause sentences ------------------------------------------------------------


def _discount_base_text(discount: DiscountTerms) -> str:
    if discount.base == "invoice_total":
        return "the invoice total"
    return "the merchandise value of the invoice (the total of its goods lines, excluding freight and tax)"


def _discount_basis_text(discount: DiscountTerms) -> str:
    return "the invoice date" if discount.basis == "invoice_date" else "the date the Buyer receives the invoice"


def payment_sentence(terms: PaymentTerms, stream: Stream) -> str:
    """The payment terms in one of three wordings."""
    net, discount = terms.net_days, terms.discount
    if discount is None:
        return _pick(
            stream,
            (
                f"Invoices are payable in full within {net} days of the invoice date. No early-payment discount "
                "applies.",
                f"Each invoice is due {quantity_in_words(net)} days after its invoice date, without any discount.",
            ),
        )
    base, basis, window = _discount_base_text(discount), _discount_basis_text(discount), discount.window_days
    short_rate = percent(discount.rate_basis_points).removesuffix("%")
    return _pick(
        stream,
        (
            f"Invoices are payable in full within {net} days of the invoice date. The Buyer may deduct a discount of "
            f"{percent(discount.rate_basis_points)} of {base} when it pays within {window} days of {basis}.",
            f"Payment is due {quantity_in_words(net)} days after the invoice date. If the Buyer pays within "
            f"{quantity_in_words(window)} days of {basis}, it may deduct "
            f"{percent_in_words(discount.rate_basis_points)} of {base}.",
            f"Terms are {short_rate}/{window} net {net}. In this Agreement, {short_rate}/{window} net {net} means that "
            f"the Buyer may deduct {percent(discount.rate_basis_points)} of {base} if it pays within {window} days of "
            f"{basis}, and otherwise pays the full amount within {net} days of the invoice date.",
        ),
    )


def freight_sentence(terms: FreightTerms, stream: Stream, *, standalone: bool = False) -> str:
    """Whether freight is billable, in one of two wordings.

    In the master agreement (standalone False) prices that include delivery
    follow from the delivery term that the agreement's Section 5.1 defines
    (SPEC 6.12, C12-a). A schedule or an amendment (standalone True) cannot
    rely on a definition of another document, so its wording either defines
    the delivery term it uses or uses none (SPEC 3.4: a trade term used in a
    document is defined in that document).
    """
    merchandise = "merchandise value (the total of its goods lines, excluding freight and tax)"
    if terms.kind == "included" and not standalone:
        options = (
            "Prices are quoted on the delivery term defined in Section 5.1, which includes delivery to the Buyer's "
            "receiving dock; the Supplier shall not invoice freight, carriage or delivery charges.",
            "Under the delivery term that Section 5.1 defines, delivery to the Buyer's receiving dock is part of the "
            "price: freight is included in the prices, and the Supplier shall not invoice any freight, carriage or "
            "delivery charge.",
        )
    elif terms.kind == "included":
        options = (
            "Prices include delivery to the Buyer's receiving dock: delivery is DAP Buyer's receiving dock, where DAP "
            "(delivered at place) means that the Supplier delivers when the goods are placed at the Buyer's receiving "
            "dock, ready for unloading. The Supplier shall not invoice freight, carriage or delivery charges.",
            "Freight is included in the prices, which cover delivery to the Buyer's receiving dock. The Supplier "
            "shall not invoice any freight, carriage or delivery charge.",
        )
    elif terms.kind == "billable":
        options = (
            "Freight is billable as a separate invoice line.",
            "The Supplier may invoice freight as a separate line.",
        )
    else:
        limit = terms.limit_cents or 0
        options = (
            f"Freight is billable as a separate invoice line only when the purchase order's {merchandise} is below "
            f"{money(limit)}; for a purchase order of {money(limit)} or more, freight is included in the prices and "
            "may not be invoiced.",
            f"Freight may be invoiced only for a purchase order whose {merchandise} is less than "
            f"{money_in_words(limit)} ({money(limit)}). Purchase orders at or above that value are delivered free of "
            "freight charges.",
        )
    return _pick(stream, options)


def tax_sentence(terms: TaxTerms, stream: Stream) -> str:
    """Whether sales tax is billable, in one of two wordings."""
    options = {
        "billable": (
            "Sales tax is billable as a separate invoice line.",
            "The Supplier may invoice sales tax on the Products as a separate line.",
        ),
        "exempt": (
            "The Buyer is exempt from sales tax on the Products, and its exemption certificate is on file with the "
            "Supplier. No sales tax may be invoiced.",
            "Sales tax does not apply: the Buyer's exemption certificate is on file with the Supplier, and the "
            "Supplier shall not invoice tax.",
        ),
        "included": (
            "Prices include all taxes. No tax may be invoiced as a separate line.",
            "All taxes are included in the prices; the Supplier shall not add tax to an invoice.",
        ),
    }[terms.kind]
    return _pick(stream, options)


def _pack_text(item: CatalogItem, pack: PackSize, style: int) -> str:
    uom, units = item.base_uom, pack.units
    if style == 0:
        return f"Pack size: one {pack.pack_uom} holds {units} {uom}"
    if style == 1:
        return f"It is supplied in {unit_word(pack.pack_uom, 2)} ({pack.pack_uom}) of {units} {uom}."
    return (
        f"One {unit_word(pack.pack_uom)} ({pack.pack_uom}) holds {quantity_in_words(units)} {unit_word(uom, 2)} "
        f"({uom})."
    )


def price_row_text(row: PriceRow, style: int) -> str:
    """A price row naming its item, on one line: prose in digits (style 1) or in words (style 2)."""
    item, cents = row.item, row.unit_price_cents
    named = f"item {item.item_number}, {item.description} (Supplier part number {item.vendor_part_number})"
    if style == 1:
        text = f"{named[0].upper()}{named[1:]}, is priced at {money(cents)} per {item.base_uom}."
    else:
        text = (
            f"The unit price of {named}, is {money_in_words(cents)} ({money(cents)}) per {unit_word(item.base_uom)} "
            f"({item.base_uom})."
        )
    return text if row.pack is None else f"{text} {_pack_text(item, row.pack, style)}"


def price_table(rows: Sequence[tuple[int, PriceRow]], style: int) -> str:
    """Numbered price rows as one table: a pipe table (style 0) or one prose line per row (styles 1 and 2).

    A schedule states all its unit prices in one section, so the price section
    of every item it prices is the same section (test-set specification 4.5).
    """
    if style == 0:
        lines = ["Row | Item number | Description | Supplier part number | Unit | Unit price | Pack size"]
        for number, row in rows:
            item = row.item
            pack = "none stated" if row.pack is None else _pack_text(item, row.pack, 0).removeprefix("Pack size: ")
            lines.append(
                f"{number} | {item.item_number} | {item.description} | {item.vendor_part_number} | {item.base_uom} | "
                f"{money(row.unit_price_cents)} | {pack}"
            )
        return "\n".join(lines)
    return "\n".join(f"Row {number}: {price_row_text(row, style)}" for number, row in rows)


def line_price_text(reference: str, row: PriceRow, style: int) -> str:
    """A price row by its line reference only, naming no item: digits (styles 0 and 1) or words (style 2).

    Styles 0 and 1 read "Line C-1: USD 110.82 per EA; one CS holds 24 EA",
    the form an amendment that restates the schedule by reference also uses.
    """
    item, cents = row.item, row.unit_price_cents
    if style != 2:
        text = f"Line {reference}: {money(cents)} per {item.base_uom}"
        return text if row.pack is None else f"{text}; one {row.pack.pack_uom} holds {row.pack.units} {item.base_uom}"
    text = f"Line {reference} is priced at {money_in_words(cents)} ({money(cents)}) per {unit_word(item.base_uom)} "
    text += f"({item.base_uom})."
    return text if row.pack is None else f"{text} {_pack_text(item, row.pack, 2)}"


def line_price_table(rows: Sequence[tuple[str, PriceRow]], style: int) -> str:
    """Price rows by line reference as one table: a pipe table (style 0) or one line per row (styles 1 and 2)."""
    if style == 0:
        lines = ["Line | Unit | Unit price | Pack size"]
        for reference, row in rows:
            uom = row.item.base_uom
            pack = "none stated" if row.pack is None else f"one {row.pack.pack_uom} holds {row.pack.units} {uom}"
            lines.append(f"{reference} | {uom} | {money(row.unit_price_cents)} | {pack}")
        return "\n".join(lines)
    return "\n".join(line_price_text(reference, row, style) for reference, row in rows)


def _line_terms(reference: str, row: PriceRow | TierRow) -> tuple[LineTerm, ...]:
    """The terms a row states for its line reference: price and pack of a price row, or a tier table."""
    if isinstance(row, TierRow):
        return (LineTerm(reference, "tiers", row.table),)
    terms = [LineTerm(reference, "price", row.price)]
    if row.pack is not None:
        terms.append(LineTerm(reference, "pack", row.pack))
    return tuple(terms)


def _lines_of(plan: ContractPlan, schedule: SchedulePlan) -> dict[str, str]:
    """Item number to line reference for the items a schedule names by line reference."""
    return {item.item_number: reference for reference, item in plan.lines(schedule)}


def _tier_rules(table: TierTable, ref: str) -> tuple[str, str, str]:
    """A tier table's period, counted quantity and pricing rule, the count naming its scope ref (contract 11.6).

    ref is "item <item number>" for an item scope, "line <X-k>" for a
    line-referenced scope and "the Products of the product group <group>"
    for a group scope (coordinator decision D46). Under either counting rule
    the count nets returns (SPEC 6.4: "with returns netted, as stated"):
    under the receipts rule a return is a negative receipt of the counted
    lines; under the invoiced rule the quantities returned in the span of the
    counted invoices against the purchase-order lines that those invoices
    bill for the scope are netted (RETURNED_NETTING, coordinator decision
    D60), and no credit memo counts.
    """
    name, meaning = PERIOD_TEXT[table.period]
    period = f"{name} ({meaning})"
    if table.counting_rule == "received":
        counted = (
            f"the quantity of {ref} received under the Buyer's other purchase-order lines in the {name} that contains "
            "the invoice date, up to and including the invoice date and net of returns, plus the quantity of the "
            "invoice line"
        )
    else:
        counted = (
            f"the quantity of {ref} billed on the Supplier's invoices dated in the {name} that contains the invoice "
            f"date and before the invoice date, {RETURNED_NETTING.format(period=name, ref=ref)}, plus the quantity of "
            "the invoice line"
        )
    if table.pricing_rule == "all_units":
        pricing = "Every unit of an invoice line is priced at the tier that the counted quantity of the line reaches."
    else:
        pricing = (
            "The units of an invoice line are counted in order after the quantity counted before the line, and each "
            "unit is priced at the tier in which its count falls, so a line that crosses a tier limit is priced in "
            "parts."
        )
    return period, counted, pricing


def _tier_limits(table: TierTable, *, words: bool) -> list[str]:
    uom, limits = table.uom, []
    for index, tier in enumerate(table.tiers):
        start = quantity_in_words(tier.from_quantity) if words else quantity(tier.from_quantity)
        if index + 1 < len(table.tiers):
            end = table.tiers[index + 1].from_quantity - 1
            span = f"from {start} to {quantity_in_words(end) if words else quantity(end)} {uom}"
        else:
            span = f"from {start} {uom}"
        limits.append(f"{span}: {money(tier.unit_price_cents)} per {uom}")
    return limits


def _tier_definitions(table: TierTable) -> list[str]:
    """The sentences a tier table adds to define its terms (F4): credit memos (invoiced rule), a product group."""
    found = [CREDIT_MEMO_DEFINITION] if table.counting_rule != "received" else []
    if table.scope_kind == "group":
        found.append(PRODUCT_GROUP_DEFINITION)
    return found


def tier_text(table: TierTable, scope: str, style: int, ref: str) -> str:
    """A tier table naming its scope: a table (0) or prose with quantities in words (1).

    scope names the table's subject ("item N, <description>", "line C-1",
    "every Product of the product group G") and ref its counted scope
    (_tier_rules); the table's own definitions follow its rules.
    """
    period, counted, pricing = _tier_rules(table, ref)
    definitions = _tier_definitions(table)
    if style == 0:
        lines = [
            f"Volume pricing for {scope}.",
            f"Period: the {period}.",
            f"Quantity counted: {counted}.",
            f"Pricing: {pricing}",
        ]
        limits = [limit[0].upper() + limit[1:] for limit in _tier_limits(table, words=False)]
        return "\n".join(lines + limits + definitions)
    text = (
        f"The unit price of {scope} depends on {counted}; the period is the {period}. The prices are: "
        f"{'; '.join(_tier_limits(table, words=True))}. {pricing}"
    )
    return " ".join([text, *definitions])


def _tier_scope(plan: ContractPlan, table: TierTable) -> str:
    if table.scope_kind == "group":
        return f"every Product of the product group {table.scope}"
    item = next(item for item in plan.catalog if item.item_number == table.scope)
    return f"item {item.item_number}, {item.description}"


def _tier_ref(table: TierTable) -> str:
    """The counted scope of a tier table that names its subject (contract 11.6): its item, or its product group."""
    if table.scope_kind == "group":
        return f"the Products of the product group {table.scope}"
    return f"item {table.scope}"


def _row_terms(plan: ContractPlan, row: ScheduleRow) -> tuple[tuple[Term, TermValue], ...]:
    if isinstance(row, PriceRow):
        terms: list[tuple[Term, TermValue]] = [(Term("price", row.item.item_number), row.price)]
        if row.pack is not None:
            terms.append((Term("pack", row.item.item_number), row.pack))
        return tuple(terms)
    if isinstance(row, PaymentTermsRow):
        return ((Term("payment"), row.terms),)
    if isinstance(row, FreightTermsRow):
        return ((Term("freight"), row.terms),)
    return tuple((Term("tiers", item.item_number), row.table) for item in plan.covered_items(row.table))


def _schedule_items(plan: ContractPlan, schedule: SchedulePlan) -> tuple[CatalogItem, ...]:
    items: list[CatalogItem] = []
    for row in schedule.rows:
        if isinstance(row, PaymentTermsRow | FreightTermsRow):
            continue
        covered = (row.item,) if isinstance(row, PriceRow) else plan.covered_items(row.table)
        items.extend(item for item in covered if item not in items)
    return tuple(items)


def schedule_reference_terms(plan: ContractPlan, schedule: SchedulePlan) -> tuple[Term, ...]:
    """The terms a reference to a schedule can resolve: price, pack and tiers of its items, or its terms row's."""
    if schedule == plan.payment_terms_schedule:
        return (Term("payment"),)
    if schedule == plan.freight_terms_schedule:
        return (Term("freight"),)
    return tuple(
        Term(kind, item.item_number) for item in _schedule_items(plan, schedule) for kind in ("price", "pack", "tiers")
    )


# The master agreement -------------------------------------------------------


def agreement_sections(plan: ContractPlan, company: str, stream: Stream) -> tuple[SectionDraft, ...]:
    """The sections of a master agreement, about ten, with its typed references."""
    terms, party = plan.agreement, plan.party
    vendor, number = party.vendor_name, party.agreement_number
    when = date_text(terms.effective_from, stream.randbelow(2))
    letters = tuple(schedule.letter for schedule in plan.price_schedules)
    if len(letters) == 1:
        named, verbs = f"Schedule {letters[0]}", ("forms", "lists")
    else:
        named, verbs = f"Schedules {', '.join(letters[:-1])} and {letters[-1]}", ("form", "list")
    sections = [
        SectionDraft(
            "1",
            "Parties and definitions",
            _pick(
                stream,
                (
                    f"This Master Agreement No. {number} is made between {company} (the Buyer) and {vendor} (the "
                    "Supplier). In this Agreement, Products means the goods listed in the Supplier's price schedules, "
                    "and a business day is any day other than a Saturday or a Sunday.",
                    f"Agreement number: {number}\nBuyer: {company}\nSupplier: {vendor}\nProducts: the goods listed in "
                    "the Supplier's price schedules\nBusiness day: any day other than a Saturday or a Sunday",
                ),
            ),
        ),
        SectionDraft(
            "2",
            "Term",
            _pick(
                stream,
                (
                    f"This Agreement takes effect on {when} and has no fixed end date.",
                    f"Effective date: {when}. The Agreement has no fixed end date.",
                ),
            ),
        ),
        SectionDraft(
            "3",
            "Orders",
            _pick(
                stream,
                (
                    "The Buyer orders Products by purchase order. The Supplier delivers against each purchase order "
                    "and quotes its number on every delivery note and invoice.",
                    "Products are ordered only by the Buyer's purchase order. Every delivery note and every invoice "
                    "states the purchase-order number.",
                ),
            ),
        ),
        SectionDraft(
            "4.1",
            "Price schedules",
            _pick(
                stream,
                (
                    f"The prices of the Products are stated in {named}, which {verbs[0]} part of this Agreement. "
                    "Prices change only by an amendment under Section 9.",
                    f"{named} {verbs[1]} each Product with its unit price. No price changes except by an amendment "
                    "under Section 9.",
                ),
            ),
            agreement_price_section=True,
        ),
        _price_basis_section(plan, stream),
    ]
    if terms.tier_tables:
        style = stream.randbelow(2)
        body = "\n".join(
            tier_text(table, _tier_scope(plan, table), style, _tier_ref(table)) for table in terms.tier_tables
        )
        table_terms = tuple(
            (Term("tiers", item.item_number), table)
            for table in terms.tier_tables
            for item in plan.covered_items(table)
        )
        sections.append(
            SectionDraft(
                "4.3",
                "Volume pricing",
                body,
                family=section_family("4.3"),
                terms=table_terms,
                agreement_price_section=True,
            )
        )
    sections += [
        SectionDraft(
            "5.1",
            "Delivery",
            _pick(
                stream,
                (
                    "Delivery is DAP Buyer's receiving dock, where DAP (delivered at place) means in this Agreement "
                    "that the Supplier delivers when the goods are placed at the Buyer's receiving dock, ready for "
                    "unloading.",
                    "DAP Buyer's receiving dock. In this Agreement DAP (delivered at place) means that delivery is "
                    "complete when the goods stand at the Buyer's receiving dock, ready for unloading.",
                ),
            ),
            # A plain definition of the delivery term; it points nowhere. Freight terms that an amendment restates
            # lie in a freight-terms schedule, which Section 6 points to (SPEC 6.12, C12-d; 7.1, S-STALE).
            topics=("delivery",),
        ),
        SectionDraft(
            "5.2",
            "Units",
            _pick(
                stream,
                (
                    "Quantities are ordered and invoiced in the unit of the purchase order. Unit codes: EA means one "
                    "unit, CS a case, BX a box, PK a pack, KG a kilogram, BG a bag, M a meter and RL a roll. A pack "
                    "holds the number of units that a price schedule or an amendment states for it.",
                    "Code | Meaning\nEA | one unit\nCS | a case\nBX | a box\nPK | a pack\nKG | a kilogram\nBG | a bag\n"
                    "M | a meter\nRL | a roll\nQuantities are ordered and invoiced in the purchase-order unit; a pack "
                    "holds the units that a price schedule or an amendment states.",
                ),
            ),
        ),
        _freight_section(plan, stream),
        _term_section(
            "7",
            "Taxes",
            "tax",
            (Term("tax"), terms.tax),
            tax_sentence(terms.tax, stream),
            ("This Section 7 as amended governs every tax charge.", "Taxes are governed by Section 7 as amended."),
            stream,
            pointer="7" in replaced_sections(plan),
        ),
        SectionDraft(
            "8.1",
            "Invoices",
            _pick(
                stream,
                (
                    "The Supplier invoices goods after delivery. Each invoice states the purchase-order number, the "
                    "delivery-note number of the goods it bills and the Supplier's bank account for payment.",
                    "An invoice is issued only for delivered goods and states the purchase-order number, the "
                    "delivery-note number and the Supplier's bank account.",
                ),
            ),
        ),
        _payment_section(plan, stream),
        SectionDraft(
            "9",
            "Amendments",
            _pick(
                stream,
                (
                    "This Agreement and its schedules change only by a written amendment signed by both parties and "
                    "entered in the Buyer's contract registry. An amendment takes effect on the date it states.",
                    "Only an amendment in writing, signed by both parties and listed in the Buyer's contract registry, "
                    "changes this Agreement or a schedule, from the effective date the amendment states.",
                ),
            ),
        ),
        SectionDraft(
            "10",
            "Entire agreement",
            _pick(
                stream,
                (
                    "This Agreement, with its schedules and amendments, is the entire agreement between the parties "
                    "about the Products.",
                    "The parties' entire agreement about the Products is this Agreement together with its schedules "
                    "and amendments.",
                ),
            ),
        ),
    ]
    return tuple(sections)


def _payment_section(plan: ContractPlan, stream: Stream) -> SectionDraft:
    """Section 8.2: the payment terms, or, with a payment-terms schedule, the clause that points to it.

    The pointing clause states no term and stays governing text when an
    amendment restates the schedule, so the reference search for the payment
    terms lands on it and follows "Schedule P as amended" (SPEC 4.6, P56).
    A Section 8.2 that states the terms carries "Section 8.2 as amended" only
    when a countersigned amendment replaces it (replaced_sections).
    """
    schedule = plan.payment_terms_schedule
    if schedule is None:
        return _term_section(
            "8.2",
            "Payment terms",
            "payment_terms",
            (Term("payment"), plan.agreement.payment),
            payment_sentence(plan.agreement.payment, stream),
            (
                "Section 8.2 as amended governs the payment of every invoice.",
                "Every invoice is paid under Section 8.2 as amended.",
            ),
            stream,
            pointer="8.2" in replaced_sections(plan),
        )
    phrase = f"Schedule {schedule.letter} as amended"
    body = _pick(
        stream,
        (
            f"Every invoice is paid under the payment terms that {phrase} states.",
            f"The payment terms of every invoice, its due date included, are those of {phrase}.",
        ),
    )
    reference = ReferenceDraft(
        phrase, schedule_family(schedule.letter), schedule_label(schedule.letter), (Term("payment"),)
    )
    return SectionDraft(
        "8.2",
        "Payment terms",
        body,
        topics=("payment_terms",),
        family=section_family("8.2"),
        references=(reference,),
    )


def _freight_section(plan: ContractPlan, stream: Stream) -> SectionDraft:
    """Section 6: the freight terms, or, with a freight-terms schedule, the clause that only points to it.

    The pointing clause states no term, carries the delivery topic and a typed
    reference with the freight term, and stays governing text when an
    amendment restates the schedule in full; the registry then records the
    schedule as superseded, the invoice-date filter of the reference search
    drops its section, and the search for the freight terms lands here and
    follows "Schedule F as amended" to the amendment (SPEC 4.6, P56; 6.12,
    C12-d; 7.1, S-STALE). A Section 6 that states the terms carries "Section
    6 as amended" only when a countersigned amendment replaces it
    (replaced_sections).
    """
    schedule = plan.freight_terms_schedule
    if schedule is None:
        return _term_section(
            "6",
            "Freight",
            "delivery",
            (Term("freight"), plan.agreement.freight),
            freight_sentence(plan.agreement.freight, stream),
            (
                "This Section 6 as amended governs every freight charge.",
                "Freight charges are governed by Section 6 as amended.",
            ),
            stream,
            pointer="6" in replaced_sections(plan),
        )
    # A pointer only: no wording that could read as a billing rule of its own ("may be invoiced", "billable").
    phrase = f"Schedule {schedule.letter} as amended"
    body = _pick(
        stream,
        (
            f"Freight charges are governed by {phrase}.",
            f"Every freight charge is governed by the freight terms that {phrase} states.",
        ),
    )
    reference = ReferenceDraft(
        phrase, schedule_family(schedule.letter), schedule_label(schedule.letter), (Term("freight"),)
    )
    return SectionDraft(
        "6",
        "Freight",
        body,
        topics=("delivery",),
        family=section_family("6"),
        references=(reference,),
    )


def _line_definitions(plan: ContractPlan) -> tuple[str, tuple[LineDefinition, ...]]:
    """The sentences of Section 4.2 that define every line reference of the contract, naming each item (SPEC 4.6).

    They are the pointing clause's definitions: the only text that ties a
    line reference to its item, in the master agreement, which governs on
    every date on which a schedule does.
    """
    sentences, definitions = [], []
    for letter, reference, item in plan.line_references():
        sentences.append(
            f"Schedule {letter} refers to item {item.item_number}, {item.description} (Supplier part number "
            f"{item.vendor_part_number}), as line {reference}."
        )
        definitions.append(LineDefinition(reference, schedule_family(letter), item.item_number))
    return " ".join(sentences), tuple(definitions)


def _price_basis_section(plan: ContractPlan, stream: Stream) -> SectionDraft:
    letters = tuple(schedule.letter for schedule in plan.price_schedules)
    phrases: tuple[str, ...]
    if plan.agreement.pricing_phrase == "in_force_under_section":
        phrases = ("the schedule in force under Section 4",)
        body = _pick(
            stream,
            (
                "Each Product is invoiced at the unit price stated for it in the schedule in force under Section 4.",
                "Order lines are priced at the unit prices of the schedule in force under Section 4 on the date of the "
                "invoice.",
            ),
        )
    else:
        phrases = tuple(f"Schedule {letter} as amended" for letter in letters)
        joined = " or ".join(phrases)
        body = _pick(
            stream,
            (
                f"Each Product is invoiced at the unit price stated for it in {joined}.",
                f"The price of every order line is the unit price that {joined} states for the Product on the date of "
                "the invoice.",
            ),
        )
    references = tuple(
        ReferenceDraft(
            phrase,
            schedule_family(schedule.letter),
            schedule_label(schedule.letter),
            schedule_reference_terms(plan, schedule),
        )
        for phrase, schedule in zip(phrases, plan.price_schedules, strict=True)
    )
    text, definitions = _line_definitions(plan)
    return SectionDraft(
        "4.2",
        "Price basis",
        f"{body} {text}" if text else body,
        family=section_family("4.2"),
        terms=((Term("price_basis"), PriceBasis(letters)),),
        references=references,
        agreement_price_section=True,
        line_definitions=definitions,
    )


def replaced_sections(plan: ContractPlan) -> frozenset[str]:
    """The agreement sections that a countersigned amendment of the contract replaces: "6", "7" or "8.2" (P50).

    A FreightTermsChange replaces Section 6, a TaxTermsChange Section 7 and a
    PaymentTermsChange Section 8.2. Only such a section carries the pointer
    "Section N as amended", which then leads to the amendment on the dates on
    which it governs; an amendment that is not countersigned never governs and
    replaces nothing.
    """
    found = set()
    for amendment in plan.amendments:
        if not amendment.countersigned:
            continue
        for change in amendment.changes:
            if isinstance(change, FreightTermsChange):
                found.add("6")
            elif isinstance(change, TaxTermsChange):
                found.add("7")
            elif isinstance(change, PaymentTermsChange):
                found.add("8.2")
    return frozenset(found)


def _term_section(
    number: str,
    heading: str,
    topic: str,
    term: tuple[Term, TermValue],
    sentence: str,
    reference_sentences: tuple[str, str],
    stream: Stream,
    *,
    pointer: bool,
) -> SectionDraft:
    """An agreement section stating one term, with its "Section N as amended" reference when pointer is set.

    With pointer (replaced_sections names the section), the first reference
    sentence follows the term sentence and the second precedes it, and the
    section carries the typed reference; without it the section is the term
    sentence alone and points nowhere, since no amendment replaces it. The
    sentence's position is drawn either way, so the wordings drawn after this
    section do not depend on the contract's amendments.
    """
    phrase = f"Section {number} as amended"
    style = stream.randbelow(2)
    if not pointer:
        return SectionDraft(number, heading, sentence, topics=(topic,), family=section_family(number), terms=(term,))
    pointer_sentence = reference_sentences[style]
    if phrase not in pointer_sentence:
        raise ValueError(f"the reference sentence must hold the phrase {phrase!r}")
    body = f"{sentence} {pointer_sentence}" if style == 0 else f"{pointer_sentence} {sentence}"
    return SectionDraft(
        number,
        heading,
        body,
        topics=(topic,),
        family=section_family(number),
        terms=(term,),
        references=(ReferenceDraft(phrase, section_family(number), AGREEMENT_LABEL, (term[0],)),),
    )


# Price schedules --------------------------------------------------------------


def _rows_sections(
    plan: ContractPlan,
    schedule: SchedulePlan,
    rows: Sequence[tuple[int, ScheduleRow]],
    first: int,
    style: int,
    intro: str = "",
    stream: Stream | None = None,
) -> list[SectionDraft]:
    """Numbered rows of a schedule (or of a restatement of it) as sections from number first.

    In order: a payment-terms or freight-terms row, a section of its own worded
    from stream (SPEC 6.7, C07-d; 6.12, C12-d); the price rows in one table,
    "Unit prices", and those of the schedule's further products in a second
    table, "Further products" (SPEC 6.1, N2); then each tier row. A
    line-referenced schedule writes its price rows and item tier rows by line
    reference only, naming no item, and so does a tier row with a line
    reference of its own; their terms are line terms, which the corpus
    resolves through Section 4.2's definitions.

    With an intro, the rows restate the whole schedule in full (an amendment's
    ScheduleReplacement). The intro opens the first section, the amendment
    section that restates the schedule: whatever row it holds (the terms row of
    a terms schedule, the "Unit prices" table of a price schedule), it is
    headed "Replacement of Schedule X" and carries no topic tag, as a
    restatement by reference is (coordinator decision D24). The restatement of
    a terms schedule or of a line-referenced schedule names no item either, so
    it is reached only through a typed pointer, "Schedule X as amended" in the
    agreement's Section 8.2, Section 6 or Section 4.2 (SPEC 4.6; 7.1,
    S-STALE). A restatement in full of a schedule that is not line-referenced
    names its items, so it carries their pricing tags under the stored tag
    rule; only the background contracts of foundations.build_foundations_world,
    a world without tasks, hold one. A later section of the restatement keeps
    the heading of the part of the schedule it restates, "Further products" or
    "Volume pricing (row N)", so that a line replacement naming "the Further
    products section of Schedule X" still names a section of the restated text
    (SPEC 6.1, N2; P50). A heading is fixed text, drawn from no stream.
    """
    family = schedule_family(schedule.letter)
    lines = _lines_of(plan, schedule)
    sections: list[SectionDraft] = []

    def add(
        heading: str,
        body: str,
        *,
        topics: tuple[str, ...] = (),
        terms: tuple[tuple[Term, TermValue], ...] = (),
        line_terms: tuple[LineTerm, ...] = (),
    ) -> None:
        if intro and not sections:
            heading, topics, body = f"Replacement of Schedule {schedule.letter}", (), f"{intro}\n{body}"
        number = str(first + len(sections))
        sections.append(
            SectionDraft(number, heading, body, topics=topics, family=family, terms=terms, line_terms=line_terms)
        )

    for _, row in rows:
        if isinstance(row, PaymentTermsRow | FreightTermsRow):
            if stream is None:
                raise ValueError("a terms row is worded from a stream")
            if isinstance(row, PaymentTermsRow):
                body, heading, topic = payment_sentence(row.terms, stream), "Payment terms", "payment_terms"
            else:
                body, heading, topic = freight_sentence(row.terms, stream, standalone=True), "Freight", "delivery"
            add(heading, body, topics=(topic,), terms=_row_terms(plan, row))
    priced = [(number, row) for number, row in rows if isinstance(row, PriceRow)]
    further = set(schedule.further_products)
    parts = (
        ("Unit prices", [pair for pair in priced if pair[1].item.item_number not in further]),
        (FURTHER_PRODUCTS, [pair for pair in priced if pair[1].item.item_number in further]),
    )
    for heading, part in parts:
        if not part:
            continue
        if schedule.line_referenced:
            pairs = [(lines[row.item.item_number], row) for _, row in part]
            stated = tuple(term for reference, row in pairs for term in _line_terms(reference, row))
            add(heading, line_price_table(pairs, style), line_terms=stated)
        else:
            terms = tuple(term for _, row in part for term in _row_terms(plan, row))
            add(heading, price_table(part, style), terms=terms)
    for number, row in rows:
        if isinstance(row, TierRow):
            reference = lines.get(row.table.scope) if row.table.scope_kind == "item" else None
            heading = f"Volume pricing (row {number})"
            if reference is None:
                text = tier_text(row.table, _tier_scope(plan, row.table), style % 2, _tier_ref(row.table))
                add(heading, text, terms=_row_terms(plan, row))
            else:
                text = tier_text(row.table, f"line {reference}", style % 2, f"line {reference}")
                add(heading, text, line_terms=_line_terms(reference, row))
    return sections


def schedule_sections(
    plan: ContractPlan, schedule: SchedulePlan, company: str, stream: Stream
) -> tuple[SectionDraft, ...]:
    """The schedule's sections: its terms row, or its price sections and then one section per tier row.

    The first section closes with the schedule's definitions
    (_schedule_definitions), drawn from no stream.
    """
    style = stream.randbelow(3)
    numbered = list(enumerate(schedule.rows, start=1))
    sections = _rows_sections(plan, schedule, numbered, 1, style, stream=stream)
    definitions = _schedule_definitions(plan, schedule, company, sections)
    if definitions:
        sections[0] = replace(sections[0], body=f"{sections[0].body}\n{definitions}")
    return tuple(sections)


def unit_codes_of(rows: Iterable[ScheduleRow]) -> frozenset[str]:
    """The unit codes that rows write: each price row's unit and pack unit, each tier table's unit."""
    codes: set[str] = set()
    for row in rows:
        if isinstance(row, PriceRow):
            codes.add(row.item.base_uom)
            if row.pack is not None:
                codes.add(row.pack.pack_uom)
        elif isinstance(row, TierRow):
            codes.add(row.table.uom)
    return frozenset(codes)


def unit_code_sentence(codes: Iterable[str]) -> str:
    """The definition of the given unit codes, in the order and the words of the agreement's Section 5.2."""
    wanted = set(codes)
    unknown = wanted - set(UNIT_MEANINGS)
    if unknown:
        raise ValueError(f"no meaning is stated for the unit codes {sorted(unknown)}")
    ordered = [code for code in UNIT_MEANINGS if code in wanted]
    if not ordered:
        return ""
    parts = [
        f"{ordered[0]} means {UNIT_MEANINGS[ordered[0]]}",
        *(f"{code} {UNIT_MEANINGS[code]}" for code in ordered[1:]),
    ]
    return f"Unit codes: {_joined(parts)}."


def _schedule_definitions(
    plan: ContractPlan, schedule: SchedulePlan, company: str, sections: Sequence[SectionDraft]
) -> str:
    """The terms a schedule uses and defines itself (SPEC 3.4 and 5.3 F4, coordinator decision D46).

    The Buyer and the Supplier, each named when the schedule speaks of it;
    Products where the schedule uses the word (its definition speaks of the
    Supplier); and every unit code its rows write. A schedule that uses none
    of them gets no definitions.
    """
    text = "\n".join(f"{section.heading}\n{section.body}" for section in sections)
    products = _PRODUCTS_WORD.search(text) is not None
    parties = []
    if _BUYER_WORD.search(text):
        parties.append(f"the Buyer is {company}")
    if products or _SUPPLIER_WORD.search(text):
        parties.append(f"the Supplier is {plan.party.vendor_name}")
    sentences = [f"In this schedule, {_joined(parties)}."] if parties else []
    if products:
        sentences.append(PRODUCTS_DEFINITION)
    codes = unit_code_sentence(unit_codes_of(schedule.rows))
    if codes:
        sentences.append(codes)
    return " ".join(sentences)


# Amendments ---------------------------------------------------------------------


def _effect_section(plan: ContractPlan, number: int, company: str, when: str, stream: Stream) -> SectionDraft:
    party = plan.party
    return SectionDraft(
        "1",
        "Parties and effect",
        _pick(
            stream,
            (
                f"This Amendment {number} to Master Agreement No. {party.agreement_number} is made between {company} "
                f"(the Buyer) and {party.vendor_name} (the Supplier). It takes effect on {when}.",
                f"Agreement: Master Agreement No. {party.agreement_number}\nParties: {company} (the Buyer) and "
                f"{party.vendor_name} (the Supplier)\nEffective date: {when}",
            ),
        ),
    )


type _Stated = tuple[str, tuple[tuple[Term, TermValue], ...], tuple[LineTerm, ...]]


def _by_reference_row(
    plan: ContractPlan, schedule: SchedulePlan, number: int, row: ScheduleRow, stream: Stream | None = None
) -> _Stated:
    """One row of a restatement by reference: its text, and the terms and line terms it states.

    A price row or item tier row of a line-referenced schedule reads "Line
    C-1: ..." and names no item (a group's tier row names its group); any other
    row reads "Row N: ..." by its row number in the schedule. A tier row's
    counted scope (contract 11.6) is its line ("line C-1"), its product group,
    or, in a line-referenced schedule that does not price its item, its item.
    The tier row of an item of a schedule that names its items reads "Row N:"
    and names no item, so its count names the row instead: "the Product of row
    N of Schedule X" (only foundations' background contracts restate such a row
    by reference; contract 11.6 lists no form for it).
    """
    if isinstance(row, PaymentTermsRow | FreightTermsRow):
        if stream is None:
            raise ValueError("a terms row is worded from a stream")
        if isinstance(row, PaymentTermsRow):
            return f"Row {number}: {payment_sentence(row.terms, stream)}", _row_terms(plan, row), ()
        return f"Row {number}: {freight_sentence(row.terms, stream, standalone=True)}", _row_terms(plan, row), ()
    lines = _lines_of(plan, schedule) if schedule.line_referenced else {}
    if isinstance(row, PriceRow):
        reference = lines.get(row.item.item_number)
        if reference is not None:
            return line_price_text(reference, row, 1), (), _line_terms(reference, row)
        line = f"Row {number}: {money(row.unit_price_cents)} per {row.item.base_uom}"
        if row.pack is not None:
            line += f"; one {row.pack.pack_uom} holds {row.pack.units} {row.item.base_uom}"
        return line, _row_terms(plan, row), ()
    reference = lines.get(row.table.scope) if row.table.scope_kind == "item" else None
    if reference is not None:
        ref = f"line {reference}"
    elif row.table.scope_kind == "group" or schedule.line_referenced:
        ref = _tier_ref(row.table)
    else:
        ref = f"the Product of row {number} of Schedule {schedule.letter}"
    period, counted, pricing = _tier_rules(row.table, ref)
    limits = "; ".join(_tier_limits(row.table, words=False))
    rules = " ".join(
        [f"volume pricing over the {period}, counted on {counted}; {limits}. {pricing}", *_tier_definitions(row.table)]
    )
    if reference is not None:
        return f"Line {reference}: {rules}", (), _line_terms(reference, row)
    if schedule.line_referenced:
        return f"Row {number}, {_tier_scope(plan, row.table)}: {rules}", _row_terms(plan, row), ()
    return f"Row {number}: {rules}", _row_terms(plan, row), ()


def _joined(parts: Sequence[str]) -> str:
    """Parts joined as English prose: "A", "A and B", "A, B and C"."""
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def _schedule_row(plan: ContractPlan, letter: str, row: PriceRow) -> ScheduleRow:
    """The row of a schedule that prices the same item as row."""
    return next(
        original
        for original in plan.schedule(letter).rows
        if isinstance(original, PriceRow) and original.item == row.item
    )


def _change_sections(
    plan: ContractPlan, change: AmendmentChange, when: str, first: int, stream: Stream
) -> list[SectionDraft]:
    """The sections of one change, numbered from first.

    A ScheduleReplacement restates the whole schedule: by reference in one
    section, in full in the sections of _rows_sections; either way the section
    that opens the restatement is headed "Replacement of Schedule X" and
    carries no topic tag (coordinator decision D24). An ItemPriceChange gives
    one section "Revised prices" (_item_price_section), a PackSizeChange one
    "Pack size of ...", and a terms change one section (_terms_change_section).
    """
    if isinstance(change, ScheduleReplacement):
        schedule = plan.schedule(change.schedule_letter)
        letter, family = schedule.letter, schedule_family(schedule.letter)
        if change.by_reference:
            options = (
                (
                    f"Schedule {letter}, including every earlier change to it, is replaced in full with effect from "
                    f"{when}. Each line keeps its line reference and reads as follows:",
                    f"With effect from {when}, every line of Schedule {letter} is replaced. The references below are "
                    f"the line references of Schedule {letter}:",
                )
                if schedule.line_referenced
                else (
                    f"Schedule {letter}, including every earlier change to it, is replaced in full with effect from "
                    f"{when}. Each row keeps its number and reads as follows:",
                    f"With effect from {when}, every row of Schedule {letter} is replaced. The numbers below are the "
                    f"row numbers of Schedule {letter}:",
                )
            )
            intro = _pick_fixed(stream, options, change.wording)
            stated = [
                _by_reference_row(plan, schedule, index, row, stream) for index, row in enumerate(change.rows, start=1)
            ]
            body = "\n".join([intro, *(text for text, _, _ in stated)])
            heading = f"Replacement of Schedule {letter}"
            return [
                SectionDraft(
                    str(first),
                    heading,
                    body,
                    family=family,
                    terms=tuple(term for _, terms, _ in stated for term in terms),
                    line_terms=tuple(term for _, _, line_terms in stated for term in line_terms),
                )
            ]
        if schedule.is_terms_schedule:
            options = (
                f"Schedule {letter}, including every earlier change to it, is replaced in full with effect from "
                f"{when} by the following terms:",
                f"With effect from {when}, Schedule {letter} is replaced in full and reads as follows:",
            )
        elif schedule.line_referenced:
            options = (
                f"Schedule {letter}, including every earlier change to it, is replaced in full with effect from "
                f"{when}. Every line of the new schedule follows, under the line references of the schedule it "
                "replaces:",
                f"With effect from {when}, Schedule {letter} is replaced in full by the lines below, each under its "
                f"line reference in Schedule {letter}:",
            )
        else:
            options = (
                f"Schedule {letter}, including every earlier change to it, is replaced in full with effect from "
                f"{when}. Every row of the new schedule follows, under the row numbers of the schedule it replaces:",
                f"With effect from {when}, Schedule {letter} is replaced in full by the rows below, each under its row "
                f"number in Schedule {letter}:",
            )
        intro = _pick_fixed(stream, options, change.wording)
        numbered = list(enumerate(change.rows, start=1))
        return _rows_sections(plan, schedule, numbered, first, stream.randbelow(3), intro, stream=stream)
    if isinstance(change, ItemPriceChange):
        return [_item_price_section(plan, change, when, str(first), stream)]
    if isinstance(change, PackSizeChange):
        # In a line-referenced schedule the change names the item's line, not the item (SPEC 4.6, Construction).
        item, pack = change.item, change.pack
        home = plan.schedule_of_item(item)
        family = schedule_family(home.letter)
        reference = plan.line_of(home.letter, item) if home.line_referenced else None
        if reference is None:
            named = f"item {item.item_number}, {item.description} (Supplier part number {item.vendor_part_number})"
        else:
            named = f"line {reference} of Schedule {home.letter}"
        body = _pick(
            stream,
            (
                f"With effect from {when}, {named} is supplied in {unit_word(pack.pack_uom, 2)} ({pack.pack_uom}): one "
                f"{pack.pack_uom} holds {pack.units} {item.base_uom}.",
                f"From {when}, one {unit_word(pack.pack_uom)} ({pack.pack_uom}) of {named} holds "
                f"{quantity_in_words(pack.units)} {unit_word(item.base_uom, 2)} ({item.base_uom}).",
            ),
        )
        if reference is not None:
            line_terms = (LineTerm(reference, "pack", pack),)
            heading = f"Pack size of line {reference}"
            return [SectionDraft(str(first), heading, body, family=family, line_terms=line_terms)]
        terms: tuple[tuple[Term, TermValue], ...] = ((Term("pack", item.item_number), pack),)
        return [SectionDraft(str(first), f"Pack size of item {item.item_number}", body, family=family, terms=terms)]
    return [_terms_change_section(change, when, str(first), stream)]


def _item_price_section(
    plan: ContractPlan, change: ItemPriceChange, when: str, number: str, stream: Stream
) -> SectionDraft:
    """The lines an ItemPriceChange replaces, naming the schedule (and a "Further products" section and its items).

    The section replaces those lines without superseding the schedule (SPEC
    3.4.3, P50): a line states the item's price and pack size, so both terms
    of every changed item are replaced. A line-referenced schedule's lines are
    written by line reference, naming no item. The section is headed "Revised
    prices", the heading of a line price change only; a restatement of the
    whole schedule is headed "Replacement of Schedule X" (coordinator decision
    D24).
    """
    schedule = plan.schedule(change.schedule_letter)
    letter, family = schedule.letter, schedule_family(schedule.letter)
    section = schedule.price_section_of(change.rows[0].item)
    where = f"the {section} section of Schedule {letter}" if section == FURTHER_PRODUCTS else f"Schedule {letter}"
    plural = len(change.rows) > 1
    style = stream.randbelow(3)
    replaced = Replacement(
        family, tuple(Term(kind, row.item.item_number) for row in change.rows for kind in ("price", "pack"))
    )
    if schedule.line_referenced:
        lines = _lines_of(plan, schedule)
        pairs = [(lines[row.item.item_number], row) for row in change.rows]
        references = _joined([reference for reference, _ in pairs])
        intro = (
            f"With effect from {when}, the line{'s' if plural else ''} below replace{'' if plural else 's'} "
            f"line{'s' if plural else ''} {references} of {where}, under {'their' if plural else 'its'} line "
            f"reference{'s' if plural else ''} there. Every other line of Schedule {letter} is unchanged:"
        )
        stated = tuple(term for reference, row in pairs for term in _line_terms(reference, row))
        body = f"{intro}\n{line_price_table(pairs, style)}"
        return SectionDraft(number, "Revised prices", body, family=family, line_terms=stated, replaces=(replaced,))
    rows = schedule.rows
    numbered = [(rows.index(_schedule_row(plan, letter, row)) + 1, row) for row in change.rows]
    if section == FURTHER_PRODUCTS:
        named = _joined(
            [
                f"item {row.item.item_number}, {row.item.description} (Supplier part number "
                f"{row.item.vendor_part_number})"
                for row in change.rows
            ]
        )
        intro = (
            f"With effect from {when}, the line{'s' if plural else ''} of {named} in {where} "
            f"{'are' if plural else 'is'} replaced by the line{'s' if plural else ''} below, under "
            f"{'their' if plural else 'its'} row number{'s' if plural else ''} there. Every other line of Schedule "
            f"{letter} is unchanged:"
        )
    else:
        intro = (
            f"With effect from {when}, the lines below replace the lines of the same items in Schedule {letter}, "
            f"under their row numbers there. Every other line of Schedule {letter} is unchanged:"
        )
    terms = tuple(term for row in change.rows for term in _row_terms(plan, row))
    body = f"{intro}\n{price_table(numbered, style)}"
    return SectionDraft(number, "Revised prices", body, family=family, terms=terms, replaces=(replaced,))


def _terms_change_section(
    change: PaymentTermsChange | FreightTermsChange | TaxTermsChange, when: str, number: str, stream: Stream
) -> SectionDraft:
    """The section of a terms change, which replaces Section 8.2, 6 or 7 of the agreement (SPEC 3.4.3, P50).

    By reference it is headed "Replacement of Section N" and carries no search
    tag; otherwise it carries the term's heading and topic tag.
    """
    if isinstance(change, PaymentTermsChange):
        target, heading, topic = "8.2", "Payment terms", "payment_terms"
        term: tuple[Term, TermValue] = (Term("payment"), change.terms)
        sentence = payment_sentence(change.terms, stream)
    elif isinstance(change, FreightTermsChange):
        target, heading, topic = "6", "Freight", "delivery"
        term = (Term("freight"), change.terms)
        sentence = freight_sentence(change.terms, stream, standalone=True)
    else:
        target, heading, topic = "7", "Taxes", "tax"
        term = (Term("tax"), change.terms)
        sentence = tax_sentence(change.terms, stream)
    family = section_family(target)
    replaces = (Replacement(family, (term[0],)),)
    if change.by_reference:
        body = (
            f"With effect from {when}, Section {target} of the Agreement is replaced by the following text. {sentence}"
        )
        heading = f"Replacement of Section {target}"
        return SectionDraft(number, heading, body, family=family, terms=(term,), replaces=replaces)
    body = (
        f"With effect from {when}, Section {target} of the Agreement is replaced by the following terms, which apply "
        f"to every invoice under the Agreement. {sentence}"
    )
    return SectionDraft(number, heading, body, topics=(topic,), family=family, terms=(term,), replaces=replaces)


def amendment_sections(
    plan: ContractPlan, amendment: AmendmentPlan, company: str, stream: Stream
) -> tuple[SectionDraft, ...]:
    """The sections of a registered amendment: its effect, then each change; the effect section defines its terms."""
    when = date_text(amendment.effective_from, stream.randbelow(2))
    sections = [_effect_section(plan, amendment.number, company, when, stream)]
    for change in amendment.changes:
        sections += _change_sections(plan, change, when, len(sections) + 1, stream)
    return _amendment_definitions(sections, _change_units(amendment.changes))


def _change_units(changes: Iterable[AmendmentChange]) -> frozenset[str]:
    """The unit codes that an amendment's changes write: their rows', and a pack-size change's two units."""
    codes: set[str] = set()
    for change in changes:
        if isinstance(change, ScheduleReplacement | ItemPriceChange):
            codes |= unit_codes_of(change.rows)
        elif isinstance(change, PackSizeChange):
            codes |= {change.item.base_uom, change.pack.pack_uom}
    return frozenset(codes)


def _amendment_definitions(sections: Sequence[SectionDraft], codes: Iterable[str]) -> tuple[SectionDraft, ...]:
    """An amendment's sections, its effect section closing with the terms the amendment uses (SPEC 5.3 F4, D46).

    The effect section names the parties as the Buyer and the Supplier;
    it then defines Products where the amendment uses the word and every unit
    code its changes write. No stream is drawn.
    """
    text = "\n".join(f"{section.heading}\n{section.body}" for section in sections[1:])
    sentences = [PRODUCTS_DEFINITION] if _PRODUCTS_WORD.search(text) else []
    unit_codes = unit_code_sentence(codes)
    if unit_codes:
        sentences.append(unit_codes)
    if not sentences:
        return tuple(sections)
    effect = sections[0]
    return (replace(effect, body=f"{effect.body}\n{' '.join(sentences)}"), *sections[1:])


# Decoys ---------------------------------------------------------------------------


def draft_decoy_sections(
    plan: ContractPlan, decoy: DraftAmendmentDecoy, company: str, stream: Stream
) -> tuple[SectionDraft, ...]:
    """An unsigned draft amendment that names items with other prices; it states no term in force.

    A draft without a replacement is the unregistered draft of a line price
    change: its prices replace those of the same items, and its section is
    headed "Revised prices". A draft with a replacement restates that schedule
    in the words of a registered amendment's replacement (_change_sections),
    heading included ("Replacement of Schedule X"), so that it near-duplicates
    that amendment's section (test-set specification 6.5, P18).
    """
    when = date_text(decoy.stated_effective_from, stream.randbelow(2))
    codes = unit_codes_of(decoy.rows)
    if decoy.replacement is not None:
        effect = _effect_section(plan, decoy.number, company, when, stream)
        return _amendment_definitions((effect, *_change_sections(plan, decoy.replacement, when, 2, stream)), codes)
    intro = (
        f"With effect from {when}, the prices in the sections that follow replace those of the same items in the "
        "Supplier's price schedules."
    )
    style = 1 + stream.randbelow(2)
    body = "\n".join([intro, *(price_row_text(row, style) for row in decoy.rows)])
    effect = _effect_section(plan, decoy.number, company, when, stream)
    return _amendment_definitions((effect, SectionDraft("2", "Revised prices", body)), codes)


def price_list_sections(plan: ContractPlan, decoy: PriceListDecoy, stream: Stream) -> tuple[SectionDraft, ...]:
    """A vendor's list prices for a year; they are not part of any agreement."""
    vendor = plan.party.vendor_name
    scope = _pick(
        stream,
        (
            f"These are the list prices of {vendor} for {decoy.year}. They are published for information and do not "
            "form part of any agreement.",
            f"{vendor} list prices, {decoy.year}: the prices that {vendor} publishes for its goods, for information "
            "only and outside any agreement.",
        ),
    )
    style = stream.randbelow(2)
    lines = []
    for row in decoy.rows:
        item, cents = row.item, row.unit_price_cents
        if style == 0:
            lines.append(
                f"{item.description} (part {item.vendor_part_number}): list price {money(cents)} per {item.base_uom}."
            )
        else:
            lines.append(
                f"List price of item {item.item_number}, {item.description}: {money_in_words(cents)} ({money(cents)}) "
                f"per {unit_word(item.base_uom)}."
            )
    if style == 0:
        lines.append(unit_code_sentence(unit_codes_of(decoy.rows)))
    return (SectionDraft("1", "Scope", scope), SectionDraft("2", "List prices", "\n".join(lines)))
