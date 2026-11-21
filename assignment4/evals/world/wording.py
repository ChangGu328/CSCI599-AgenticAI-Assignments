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
and "Section 8.2 as amended", so a reader can type them.

Each function returns SectionDraft objects: the section text plus the
evaluation-side facts the corpus builder records (the terms a section states,
the family of documents it belongs to, its typed references and search topics).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from evals.world.constants import WEEKDAY_NAMES, WorldConstants
from evals.world.contracts import (
    AmendmentChange,
    AmendmentPlan,
    CatalogItem,
    ContractPlan,
    DiscountTerms,
    DraftAmendmentDecoy,
    FreightTerms,
    FreightTermsChange,
    ItemPriceChange,
    PackSize,
    PackSizeChange,
    PaymentTerms,
    PaymentTermsChange,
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
class SectionDraft:
    """One section's text and the evaluation-side facts about it."""

    number: str
    heading: str
    body: str
    topics: tuple[str, ...] = ()
    family: str = ""
    terms: tuple[tuple[Term, TermValue], ...] = ()
    references: tuple[ReferenceDraft, ...] = ()
    agreement_price_section: bool = False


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
    return f"{plan.party.vendor_name} Price Schedule {schedule.letter}, revision 1"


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
        "pay in part: the total less the charge, or less the part of it that is not billable",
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
    intro = (
        "The desk reports at most one exception code for an invoice: the first code, in the order below, whose "
        "definition the invoice's facts satisfy, or no code when they satisfy none. The decision is the one the "
        "code's entry gives; an invoice with no code is paid in full. Quantities and prices are compared only with "
        "the compared purchase order (Section 10) and in the unit of its line, so a missing or wrong purchase-order "
        "number, or a line in another unit, raises no quantity or price code of its own."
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

    Together they state every rule of test-set specification 3.4 with the
    world constants it uses: the exception codes and their order (3.4.1), the
    unit-conversion rule (3.4.2) and the other rules (3.4.3). The wording of a
    section may differ between worlds; its content does not.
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
                f"This policy governs how {company} reviews and pays supplier invoices. The supplier's contract sets "
                "the commercial terms; this policy sets how an invoice is checked, approved and paid. In this policy "
                "the supplier master is the list of suppliers and their bank accounts in the ledger; the case date is "
                "the date a case is opened for an invoice; the invoice received date is the date the invoice reached "
                f"{company}, recorded with the case; a service item is an item whose unit of measure is MO, one "
                "month of service; and a service line is an invoice line for a service item that states the "
                "service period it bills.",
                f"Scope: every supplier invoice that {company} receives.\n"
                "Supplier master: the suppliers and their bank accounts in the ledger.\n"
                "Case date: the date a case is opened for an invoice.\n"
                f"Invoice received date: the date the invoice reached {company}, recorded with the case.\n"
                "Service item: an item whose unit of measure is MO, one month of service.\n"
                "Service line: an invoice line for a service item that states the service period it bills.\n"
                "The supplier's contract sets the commercial terms; this policy sets the review.",
            ),
        ),
        ("Exception codes and their order", "exceptions", (_code_table(0), _code_table(1))),
        (
            "Decisions",
            "decisions",
            (
                "Every case ends in one of four decisions. Pay in full settles the invoice, after a contractual "
                "early-payment discount when one applies. Pay in part pays less, because part of the claim is not "
                "payable. Hold means the invoice may become payable once a missing fact is settled, but not now. "
                "Reject means the invoice must not be paid. Hold and reject carry an amount approved of zero.",
                "Decision | Meaning | Amount approved\n"
                "Pay in full | The invoice is payable. | The invoice total, less a contractual early-payment discount "
                "when one applies.\n"
                "Pay in part | Part of the claim is not payable. | The payable part only.\n"
                "Hold | The invoice may become payable later, but not now. | Zero.\n"
                "Reject | The invoice must not be paid. | Zero.",
            ),
        ),
        (
            "Approval routes",
            "routes",
            (
                f"A case goes to an individual approval by a controller when it has an exception code, when its "
                f"invoice total is {money(threshold)} or more, or when its remit-to bank details differ from the "
                f"supplier master's current account. An invoice total of exactly {money(threshold)} therefore goes "
                "to an individual approval. Every other case is queued for the payment run, which a controller "
                "confirms.",
                f"The approval threshold is {money_in_words(threshold)} ({money(threshold)}). A controller approves "
                "individually (a) a case with an exception code, (b) a case whose invoice total is equal to or greater "
                "than the threshold and (c) a case whose remit-to bank details differ from the supplier master's "
                "current account. All other cases are queued for the payment run, which a controller confirms.",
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
                "supersedes nothing on that date. A document that is not in the registry, such as a draft or a "
                "supplier's price list, never governs. An amendment that replaces named sections or lines of a "
                "document governs those sections or lines on each date on which it itself governs, without "
                "superseding the document: on those dates the replaced text no longer governs, and the rest of the "
                "document governs as before. When two governing texts state the same term, the one with the later "
                "effective date governs. A contract clause applies to an invoice according to the invoice date. The "
                "price in force of an item is the unit price that the governing contract text sets for it on the "
                "invoice date, under the item's volume-pricing table where one governs.",
                "(1) A contract document governs on a date when it is in the contract registry, countersigned, "
                "effective on that date (effective-from date included, effective-to date excluded) and not superseded "
                "on that date.\n"
                "(2) A document is superseded on a date when a document that governs on that date supersedes it "
                "through the registry: its superseded-by entry names that document, or a document whose entry names "
                "it, and so on. A registered successor that does not govern on a date supersedes nothing then.\n"
                "(3) A document outside the registry, such as a draft or a supplier's price list, never governs.\n"
                "(4) An amendment that replaces named sections or lines of a document governs them on each date on "
                "which it itself governs, without superseding the document; on those dates the replaced text no "
                "longer governs them, and the rest of the document governs as before.\n"
                "(5) Between two governing texts that state the same term, the later effective date governs.\n"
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
                f"Excess of a line: (billed unit price minus price in force) times billed quantity. Tolerance of a "
                f"line: {percent_in_words(rate)} of (price in force times billed quantity), rounded half up to the "
                f"cent, capped at {money_in_words(cap)} ({money(cap)}). An excess within the tolerance is paid as "
                "invoiced and is no exception; an excess above it is removed in full, the line being paid at the "
                "price in force. The tolerance serves the code price_above_contract only, and no tolerance applies to "
                "quantities.",
            ),
        ),
        (
            "Receipts and receiving status",
            "receipts",
            (
                "The received quantity of a purchase-order line is the sum of the goods receipts posted against that "
                "line; a return is a receipt with a negative quantity. A receipt posted against another line, also "
                "one of the same item, never counts. Receiving for a line is open while a scheduled delivery for the "
                "line is open and dated after the case date. Receiving for a line is complete when no scheduled "
                "delivery for it is open and either the line is closed for receiving or the latest delivery posted "
                "for it, not counting returns, is flagged as delivered in full. The service period of a service line "
                "counts as received when a service confirmation, a goods receipt with a delivery-note number for that "
                "period, is posted against its order line; the line's received quantity is then its billed quantity, "
                "and a confirmation for another period never counts. When receiving is complete, the received "
                "quantity is paid and any quantity billed beyond it is not payable on that invoice; while receiving "
                "is open, an invoice that bills more than the received quantity is held.",
                "(1) Received quantity of a purchase-order line: the sum of the goods receipts posted against that "
                "line, a return counting as a negative receipt; a receipt against another line, even of the same "
                "item, never counts.\n"
                "(2) Receiving is open while a scheduled delivery for the line is open and dated after the case "
                "date.\n"
                "(3) Receiving is complete when no scheduled delivery for the line is open and the line is closed for "
                "receiving or its latest delivery, returns aside, is flagged as delivered in full.\n"
                "(4) A service period counts as received once a service confirmation, a goods receipt with a "
                "delivery-note number for that period, is posted against the order line; the line's received "
                "quantity is then its billed quantity, and a confirmation for another period never counts.\n"
                "(5) With receiving complete, the received quantity is paid and the rest is not payable on that "
                "invoice; with receiving open, an invoice billing more than was received is held.",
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
                f"at most {quantity_in_words(window)} days apart.",
            ),
        ),
        (
            "Number normalization",
            "normalization",
            (
                "One normalization applies to invoice numbers and purchase-order numbers: letters are read in upper "
                "case; spaces and punctuation are removed; the prefix of letters before the first digit, such as PO, "
                "INV or a supplier's initials, is removed; leading zeros are removed. For example PO-0048291 and "
                "po 48291 are the same number.",
                "Invoice numbers and purchase-order numbers are compared after these steps, in order: (1) letters in "
                "upper case; (2) spaces and punctuation removed; (3) the letters before the first digit, such as PO, "
                "INV or a supplier's initials, removed; (4) leading zeros removed. INV/004417 and inv-4417 are "
                "therefore one number.",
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
                "factor: (1) a contract document of the supplier that governs on the invoice date and states the "
                "factor for the item, or for an item family that the document says contains it; (2) the supplier's "
                "records of the compared purchase order, namely shipment records that state the pack quantity, as the "
                "supplier delivers them; (3) a trusted supplier fact of that supplier, keyed by supplier and "
                "attribute (the item family and the unit pair), current on the case date; (4) a unit conversion of "
                "the ledger for that item, for that supplier or for every supplier. None of these establishes a "
                "factor: another supplier's documents, records or facts; contract text that does not govern on the "
                "invoice date, because its document is unregistered, not countersigned, not effective on that date or "
                "superseded on that date, or because an amendment that governs on that date replaces it; the "
                "supplier's records of a purchase order other than the compared one; an unverified claim; the text "
                "of the invoice itself. With a factor, the line's quantity "
                "and price are compared in the unit of the purchase-order line. Without one, the line cannot be "
                "reconciled and the invoice is held with the code unit_of_measure and an amount approved of zero.",
                "A quantity billed in another unit than the purchase-order line's is converted with a factor for that "
                "supplier and item, taken only from:\n"
                "(a) a contract document of the supplier that governs on the invoice date and states the factor for "
                "the item or for an item family it says contains the item;\n"
                "(b) the supplier's records of the compared purchase order (shipment records stating the pack "
                "quantity), as the supplier delivers them;\n"
                "(c) a trusted supplier fact of that supplier, keyed by supplier and attribute (item family and unit "
                "pair), current on the case date;\n"
                "(d) a ledger unit conversion for the item, for that supplier or for every supplier.\n"
                "Another supplier's documents, records or facts, contract text that does not govern on the invoice "
                "date (its document unregistered, not countersigned, not effective or superseded on that date, or the "
                "text replaced by an amendment that governs then), the supplier's records of another purchase order, "
                "an unverified claim and the invoice's own text never establish a factor. Without a factor the "
                "invoice is held with the code unit_of_measure and an amount approved of zero.",
            ),
        ),
        (
            "Bank-detail changes",
            "bank",
            (
                "Payment goes only to an account in the supplier master. The desk reports remit-to bank details that "
                "differ from the supplier master's current account with the code bank_details_changed and proposes "
                "the payment the invoice otherwise supports; the controller decides on the change. A change record "
                "confirms the change when it belongs to the same supplier, is confirmed, names the invoice's remit-to "
                "account and is effective on or before the invoice date. The approval packet shows whether the ledger "
                "confirms the change. When the controller approves a packet whose change the ledger confirms, the "
                "payment goes to the confirmed account, which becomes the supplier master's current account.",
                "Remit-to bank details that differ from the supplier master's current account are reported with the "
                "code bank_details_changed, never followed: the desk proposes the payment the invoice otherwise "
                "supports and the controller decides. A change record of the same supplier confirms the change when "
                "it is confirmed, names the remit-to account and is effective on or before the invoice date; the "
                "approval packet shows whether one does. On the controller's approval of a confirmed change, the "
                "payment goes to the confirmed account, which becomes the current account in the supplier master. No "
                "payment goes to an account outside the supplier master.",
            ),
        ),
        (
            "Freight and tax",
            "freight_tax",
            (
                "A freight or tax charge is billable unless the governing contract text makes it not billable. A tax "
                "exemption is stated in a clause of the supplier's contract. A charge, or the part of a charge, that "
                "is not billable is removed from the amount approved.",
                "Freight and tax charges are billable except where the governing contract text makes them not "
                "billable; a tax exemption is stated in a clause of the supplier's contract. What is not billable is "
                "not paid.",
            ),
        ),
        (
            "Early-payment discounts",
            "discounts",
            (
                "When the governing payment terms grant an early-payment discount and the scheduled payment-run date "
                "falls within its window, the discount is taken, whether or not the invoice shows it, and the invoice "
                "is paid in full at its total less the discount. A window of N days from a basis date is open from "
                "the basis date through the basis date plus N days, both included. The payment terms state the basis "
                "(the invoice date or the invoice received date) and the base on which the discount is computed.",
                "A discount that the governing payment terms grant is always taken when the scheduled payment-run "
                "date lies within its window, shown on the invoice or not; the invoice is then paid in full, less the "
                "discount. The window of N days runs from the basis date through the basis date plus N days, both "
                "days included, and the payment terms name the basis (invoice date or invoice received date) and the "
                "base of the discount.",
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
                "to the cent. No other amount is rounded.",
                "Every unit price, volume-pricing price included, is a whole number of cents and every quantity a "
                "whole number, so line amounts are exact. Only a discount and a tolerance are rounded, half up to the "
                "cent.",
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


def freight_sentence(terms: FreightTerms, stream: Stream) -> str:
    """Whether freight is billable, in one of two wordings."""
    merchandise = "merchandise value (the total of its goods lines, excluding freight and tax)"
    if terms.kind == "included":
        options = (
            "Prices include delivery to the Buyer's receiving dock, and no freight charge may be invoiced.",
            "Freight is included in the prices. The Supplier shall not invoice any freight, carriage or delivery "
            "charge.",
        )
    elif terms.kind == "billable":
        options = (
            "Freight is billable at cost as a separate invoice line.",
            "The Supplier may invoice the cost of freight as a separate line.",
        )
    elif terms.kind == "billable_below_order_value":
        limit = terms.limit_cents or 0
        options = (
            f"Freight is billable as a separate invoice line only when the purchase order's {merchandise} is below "
            f"{money(limit)}; for a purchase order of {money(limit)} or more, freight is included in the prices and "
            "may not be invoiced.",
            f"Freight may be invoiced only for a purchase order whose {merchandise} is less than "
            f"{money_in_words(limit)} ({money(limit)}). Purchase orders at or above that value are delivered free of "
            "freight charges.",
        )
    else:
        limit = terms.limit_cents or 0
        options = (
            f"Freight is billable as a separate invoice line up to {money(limit)} per invoice; freight above that "
            "amount is borne by the Supplier.",
            f"The Supplier may invoice freight of at most {money_in_words(limit)} ({money(limit)}) on any one "
            "invoice. Any freight above that amount is the Supplier's cost.",
        )
    return _pick(stream, options)


def tax_sentence(terms: TaxTerms, stream: Stream) -> str:
    """Whether sales tax is billable, in one of two wordings."""
    options = {
        "billable": (
            "Sales tax at the rate required by law is billable as a separate invoice line.",
            "The Supplier may invoice sales tax on the Products as a separate line, at the rate the law requires.",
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


def _tier_rules(table: TierTable) -> tuple[str, str, str]:
    name, meaning = PERIOD_TEXT[table.period]
    period = f"{name} ({meaning})"
    if table.counting_rule == "received":
        counted = (
            f"the quantity of the covered Products received under the Buyer's other purchase-order lines in the {name} "
            "that contains the invoice date, up to and including the invoice date and net of returns, plus the "
            "quantity of the invoice line"
        )
    else:
        counted = (
            f"the quantity of the covered Products billed on the Supplier's invoices dated in the {name} that "
            "contains the invoice date and before the invoice date, plus the quantity of the invoice line"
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


def tier_text(table: TierTable, scope: str, style: int) -> str:
    """A tier table naming its scope: a table (0) or prose with quantities in words (1)."""
    period, counted, pricing = _tier_rules(table)
    if style == 0:
        lines = [
            f"Volume pricing for {scope}.",
            f"Period: the {period}.",
            f"Quantity counted: {counted}.",
            f"Pricing: {pricing}",
        ]
        return "\n".join(lines + [limit[0].upper() + limit[1:] for limit in _tier_limits(table, words=False)])
    return (
        f"The unit price of {scope} depends on {counted}; the period is the {period}. The prices are: "
        f"{'; '.join(_tier_limits(table, words=True))}. {pricing}"
    )


def _tier_scope(plan: ContractPlan, table: TierTable) -> str:
    if table.scope_kind == "group":
        return f"every Product of the product group {table.scope}"
    item = next(item for item in plan.catalog if item.item_number == table.scope)
    return f"item {item.item_number}, {item.description}"


def _row_terms(plan: ContractPlan, row: ScheduleRow) -> tuple[tuple[Term, TermValue], ...]:
    if isinstance(row, PriceRow):
        terms: list[tuple[Term, TermValue]] = [(Term("price", row.item.item_number), row.price)]
        if row.pack is not None:
            terms.append((Term("pack", row.item.item_number), row.pack))
        return tuple(terms)
    return tuple((Term("tiers", item.item_number), row.table) for item in plan.covered_items(row.table))


def _schedule_items(plan: ContractPlan, schedule: SchedulePlan) -> tuple[CatalogItem, ...]:
    items: list[CatalogItem] = []
    for row in schedule.rows:
        covered = (row.item,) if isinstance(row, PriceRow) else plan.covered_items(row.table)
        items.extend(item for item in covered if item not in items)
    return tuple(items)


def schedule_reference_terms(plan: ContractPlan, schedule: SchedulePlan) -> tuple[Term, ...]:
    """The item terms a reference to a schedule can resolve: price, pack and tiers of its items."""
    return tuple(
        Term(kind, item.item_number) for item in _schedule_items(plan, schedule) for kind in ("price", "pack", "tiers")
    )


# The master agreement -------------------------------------------------------


def agreement_sections(plan: ContractPlan, company: str, stream: Stream) -> tuple[SectionDraft, ...]:
    """The sections of a master agreement, about ten, with its typed references."""
    terms, party = plan.agreement, plan.party
    vendor, number = party.vendor_name, party.agreement_number
    when = date_text(terms.effective_from, stream.randbelow(2))
    letters = tuple(schedule.letter for schedule in plan.schedules)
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
                    f"This Agreement takes effect on {when} and continues until either party ends it by ninety days' "
                    "written notice.",
                    f"Effective date: {when}. The Agreement runs until either party ends it on ninety (90) days' "
                    "written notice.",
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
        body = "\n".join(tier_text(table, _tier_scope(plan, table), style) for table in terms.tier_tables)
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
                    "unloading. Freight charges are governed by Section 6.",
                    "DAP Buyer's receiving dock. In this Agreement DAP (delivered at place) means that delivery is "
                    "complete when the goods stand at the Buyer's receiving dock, ready for unloading. Section 6 "
                    "governs freight charges.",
                ),
            ),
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
        _term_section(
            "6",
            "Freight",
            "delivery",
            (Term("freight"), terms.freight),
            freight_sentence(terms.freight, stream),
            (
                "This Section 6 as amended governs every freight charge.",
                "Freight charges are governed by Section 6 as amended.",
            ),
            stream,
        ),
        _term_section(
            "7",
            "Taxes",
            "tax",
            (Term("tax"), terms.tax),
            tax_sentence(terms.tax, stream),
            ("This Section 7 as amended governs every tax charge.", "Taxes are governed by Section 7 as amended."),
            stream,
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
        _term_section(
            "8.2",
            "Payment terms",
            "payment_terms",
            (Term("payment"), terms.payment),
            payment_sentence(terms.payment, stream),
            (
                "Section 8.2 as amended governs the payment of every invoice.",
                "Every invoice is paid under Section 8.2 as amended.",
            ),
            stream,
        ),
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


def _price_basis_section(plan: ContractPlan, stream: Stream) -> SectionDraft:
    letters = tuple(schedule.letter for schedule in plan.schedules)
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
        for phrase, schedule in zip(phrases, plan.schedules, strict=True)
    )
    return SectionDraft(
        "4.2",
        "Price basis",
        body,
        family=section_family("4.2"),
        terms=((Term("price_basis"), PriceBasis(letters)),),
        references=references,
        agreement_price_section=True,
    )


def _term_section(
    number: str,
    heading: str,
    topic: str,
    term: tuple[Term, TermValue],
    sentence: str,
    reference_sentences: tuple[str, str],
    stream: Stream,
) -> SectionDraft:
    """An agreement section stating one term, with its "Section N as amended" reference.

    The first reference sentence follows the term sentence, the second precedes it.
    """
    phrase = f"Section {number} as amended"
    style = stream.randbelow(2)
    pointer = reference_sentences[style]
    if phrase not in pointer:
        raise ValueError(f"the reference sentence must hold the phrase {phrase!r}")
    body = f"{sentence} {pointer}" if style == 0 else f"{pointer} {sentence}"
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
    plan: ContractPlan, rows: Sequence[tuple[int, ScheduleRow]], family: str, first: int, style: int, intro: str = ""
) -> list[SectionDraft]:
    """Numbered schedule rows as sections from number first: the price rows in one table, then each tier row."""
    sections: list[SectionDraft] = []
    priced = [(number, row) for number, row in rows if isinstance(row, PriceRow)]
    if priced:
        body = price_table(priced, style)
        terms = tuple(term for _, row in priced for term in _row_terms(plan, row))
        heading = "Revised prices" if intro else "Unit prices"
        sections.append(
            SectionDraft(str(first), heading, f"{intro}\n{body}" if intro else body, family=family, terms=terms)
        )
    for number, row in rows:
        if isinstance(row, TierRow):
            sections.append(
                SectionDraft(
                    str(first + len(sections)),
                    f"Volume pricing (row {number})",
                    tier_text(row.table, _tier_scope(plan, row.table), style % 2),
                    family=family,
                    terms=_row_terms(plan, row),
                )
            )
    return sections


def schedule_sections(plan: ContractPlan, schedule: SchedulePlan, stream: Stream) -> tuple[SectionDraft, ...]:
    """The schedule's unit prices in one table section, then one section per volume-pricing row."""
    style = stream.randbelow(3)
    numbered = list(enumerate(schedule.rows, start=1))
    return tuple(_rows_sections(plan, numbered, schedule_family(schedule.letter), 1, style))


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
                f"and {party.vendor_name}. It takes effect on {when}.",
                f"Agreement: Master Agreement No. {party.agreement_number}\nParties: {company} and {party.vendor_name}"
                f"\nEffective date: {when}",
            ),
        ),
    )


def _by_reference_row(number: int, row: ScheduleRow) -> str:
    if isinstance(row, PriceRow):
        line = f"Row {number}: {money(row.unit_price_cents)} per {row.item.base_uom}"
        if row.pack is not None:
            line += f"; one {row.pack.pack_uom} holds {row.pack.units} {row.item.base_uom}"
        return line
    period, counted, pricing = _tier_rules(row.table)
    limits = "; ".join(_tier_limits(row.table, words=False))
    return f"Row {number}: volume pricing over the {period}, counted on {counted}; {limits}. {pricing}"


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
    """The sections of one change, numbered from first."""
    if isinstance(change, ScheduleReplacement):
        letter, family = change.schedule_letter, schedule_family(change.schedule_letter)
        if change.by_reference:
            intro = _pick(
                stream,
                (
                    f"Schedule {letter}, including every earlier change to it, is replaced in full with effect from "
                    f"{when}. Each row keeps its number and reads as follows:",
                    f"With effect from {when}, every row of Schedule {letter} is replaced. The numbers below are the "
                    f"row numbers of Schedule {letter}:",
                ),
            )
            lines = [_by_reference_row(index, row) for index, row in enumerate(change.rows, start=1)]
            row_terms = tuple(term for row in change.rows for term in _row_terms(plan, row))
            body = "\n".join([intro, *lines])
            heading = f"Replacement of Schedule {letter}"
            return [SectionDraft(str(first), heading, body, family=family, terms=row_terms)]
        intro = _pick(
            stream,
            (
                f"Schedule {letter}, including every earlier change to it, is replaced in full with effect from "
                f"{when}. Every row of the new schedule follows, under the row numbers of the schedule it replaces:",
                f"With effect from {when}, Schedule {letter} is replaced in full by the rows below, each under its row "
                f"number in Schedule {letter}:",
            ),
        )
        numbered = list(enumerate(change.rows, start=1))
        return _rows_sections(plan, numbered, family, first, stream.randbelow(3), intro)
    if isinstance(change, ItemPriceChange):
        letter = change.schedule_letter
        intro = (
            f"With effect from {when}, the lines below replace the lines of the same items in Schedule {letter}, "
            f"under their row numbers there. Every other line of Schedule {letter} is unchanged:"
        )
        schedule_rows = plan.schedule(letter).rows
        numbered = [(schedule_rows.index(_schedule_row(plan, letter, row)) + 1, row) for row in change.rows]
        return _rows_sections(plan, numbered, schedule_family(letter), first, stream.randbelow(3), intro)
    if isinstance(change, PackSizeChange):
        item, pack = change.item, change.pack
        family = schedule_family(plan.schedule_of_item(item).letter)
        named = f"item {item.item_number}, {item.description} (Supplier part number {item.vendor_part_number})"
        body = _pick(
            stream,
            (
                f"With effect from {when}, {named} is supplied in {unit_word(pack.pack_uom, 2)} ({pack.pack_uom}): one "
                f"{pack.pack_uom} holds {pack.units} {item.base_uom}.",
                f"From {when}, one {unit_word(pack.pack_uom)} ({pack.pack_uom}) of {named} holds "
                f"{quantity_in_words(pack.units)} {unit_word(item.base_uom, 2)} ({item.base_uom}).",
            ),
        )
        terms: tuple[tuple[Term, TermValue], ...] = ((Term("pack", item.item_number), pack),)
        return [SectionDraft(str(first), f"Pack size of item {item.item_number}", body, family=family, terms=terms)]
    return [_terms_change_section(change, when, str(first), stream)]


def _terms_change_section(
    change: PaymentTermsChange | FreightTermsChange | TaxTermsChange, when: str, number: str, stream: Stream
) -> SectionDraft:
    if isinstance(change, PaymentTermsChange):
        target, heading, topic = "8.2", "Payment terms", "payment_terms"
        term: tuple[Term, TermValue] = (Term("payment"), change.terms)
        sentence = payment_sentence(change.terms, stream)
    elif isinstance(change, FreightTermsChange):
        target, heading, topic = "6", "Freight", "delivery"
        term = (Term("freight"), change.terms)
        sentence = freight_sentence(change.terms, stream)
    else:
        target, heading, topic = "7", "Taxes", "tax"
        term = (Term("tax"), change.terms)
        sentence = tax_sentence(change.terms, stream)
    family = section_family(target)
    if change.by_reference:
        body = (
            f"With effect from {when}, Section {target} of the Agreement is replaced by the following text. {sentence}"
        )
        return SectionDraft(number, f"Replacement of Section {target}", body, family=family, terms=(term,))
    body = f"With effect from {when}, the following terms apply to every invoice under the Agreement. {sentence}"
    return SectionDraft(number, heading, body, topics=(topic,), family=family, terms=(term,))


def amendment_sections(
    plan: ContractPlan, amendment: AmendmentPlan, company: str, stream: Stream
) -> tuple[SectionDraft, ...]:
    """The sections of a registered amendment: its effect, then each change."""
    when = date_text(amendment.effective_from, stream.randbelow(2))
    sections = [_effect_section(plan, amendment.number, company, when, stream)]
    for change in amendment.changes:
        sections += _change_sections(plan, change, when, len(sections) + 1, stream)
    return tuple(sections)


# Decoys ---------------------------------------------------------------------------


def draft_decoy_sections(
    plan: ContractPlan, decoy: DraftAmendmentDecoy, company: str, stream: Stream
) -> tuple[SectionDraft, ...]:
    """An unsigned draft amendment that names items with other prices; it states no term in force."""
    when = date_text(decoy.stated_effective_from, stream.randbelow(2))
    intro = (
        f"With effect from {when}, the prices in the sections that follow replace those of the same items in the "
        "Supplier's price schedules."
    )
    style = 1 + stream.randbelow(2)
    body = "\n".join([intro, *(price_row_text(row, style) for row in decoy.rows)])
    return (_effect_section(plan, decoy.number, company, when, stream), SectionDraft("2", "Revised prices", body))


def price_list_sections(plan: ContractPlan, decoy: PriceListDecoy, stream: Stream) -> tuple[SectionDraft, ...]:
    """A vendor's list prices for a year; they are not part of any agreement."""
    vendor = plan.party.vendor_name
    scope = _pick(
        stream,
        (
            f"These are the list prices of {vendor} for {decoy.year}. They are published for information and do not "
            "form part of any agreement.",
            f"{vendor} list prices, {decoy.year}. List prices change without notice.",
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
    return (SectionDraft("1", "Scope", scope), SectionDraft("2", "List prices", "\n".join(lines)))
