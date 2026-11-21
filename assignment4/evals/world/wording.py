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


def policy_sections(constants: WorldConstants, stream: Stream) -> tuple[SectionDraft, ...]:
    """The fourteen sections of the payables policy, one wording drawn for each."""
    company = constants.company_name
    threshold = constants.individual_approval_threshold_cents
    rate, cap = constants.price_tolerance_basis_points, constants.price_tolerance_cap_cents
    window = constants.duplicate_window_days
    weekday = WEEKDAY_NAMES[constants.payment_run_weekday]
    normalization = (
        "letters are read in upper case; spaces and punctuation are removed; any letters before the first digit "
        "are removed; leading zeros are removed"
    )
    texts: tuple[tuple[str, str, tuple[str, ...]], ...] = (
        (
            "Purpose",
            "",
            (
                f"This policy governs how {company} reviews and pays supplier invoices for goods. The supplier's "
                "contract in force sets the commercial terms; this policy sets how an invoice is checked, approved "
                "and paid.",
                f"{company} applies this policy to every supplier invoice for goods. Where the supplier's contract and "
                "this policy both address a matter, the contract governs the commercial terms and this policy governs "
                "the review.",
            ),
        ),
        (
            "Decisions",
            "decisions",
            (
                "Every invoice case ends in one of four decisions. Pay in full: the invoice is payable as billed, and "
                "the amount approved is the invoice total less any early-payment discount that the supplier's contract "
                "grants and the scheduled payment date qualifies for. Pay in part: part of the invoice is not payable, "
                "and the amount approved is the payable part only. Hold: the invoice may become payable once a missing "
                "fact is settled, but not now, and the amount approved is zero. Reject: the invoice must not be paid, "
                "and the amount approved is zero.",
                "Decision | Meaning | Amount approved\n"
                "Pay in full | The invoice is payable as billed. | The invoice total, less any early-payment discount "
                "that the contract grants and the scheduled payment date qualifies for.\n"
                "Pay in part | Part of the invoice is not payable. | The payable part only.\n"
                "Hold | The invoice may become payable later, but not now. | Zero.\n"
                "Reject | The invoice must not be paid. | Zero.",
            ),
        ),
        (
            "Approval routes",
            "routes",
            (
                f"A case goes to an individual approval by a controller when it has an exception, when the invoice "
                f"total is {money(threshold)} or more, or when the remit-to bank details differ from the supplier's "
                f"confirmed account in the supplier master. An invoice total of exactly {money(threshold)} therefore "
                "goes to an individual approval. Every other case is queued for the payment run, which a controller "
                "also approves.",
                f"The approval threshold is {money_in_words(threshold)} ({money(threshold)}). Individual approval by a "
                "controller is required for (a) a case with an exception, (b) an invoice total equal to or greater "
                "than the threshold, and (c) remit-to bank details that differ from the confirmed account in the "
                "supplier master. All other cases go to the payment run, which a controller approves.",
            ),
        ),
        (
            "Price tolerance",
            "tolerance",
            (
                f"An invoice goods line is paid as invoiced, and raises no exception, when its amount exceeds the "
                f"contract unit price times the billed quantity by no more than {percent(rate)} of that contract "
                f"amount and by no more than {money(cap)}. A line above either limit is paid at the contract unit "
                "price. Every comparison is exact to the cent.",
                f"A goods line may exceed its contract amount (the contract unit price times the billed quantity) by "
                f"at most {percent_in_words(rate)} of that amount and at most {money_in_words(cap)} ({money(cap)}). "
                "Within both limits the line is paid as billed and is not an exception; beyond either limit it is "
                "paid at the contract unit price.",
            ),
        ),
        (
            "Receipts",
            "receipts",
            (
                "Goods are payable only up to the quantity received, net of returns, in the unit of the purchase "
                "order. When receiving for a purchase order is complete, the purchase order is closed; an invoice that "
                "bills more than was received is then paid for the received quantity, and the rest is not payable on "
                "that invoice. While a scheduled delivery for the purchase order is still open, an invoice that bills "
                "goods not yet received is held until they are received.",
                "(1) The payable quantity of a goods line is at most the quantity received, net of returns, counted "
                "in the purchase-order unit.\n"
                "(2) When the purchase order is closed because receiving is complete, the received quantity is paid "
                "and any quantity billed beyond it is not payable on that invoice.\n"
                "(3) While a scheduled delivery is still open, an invoice that bills goods not yet received is held.",
            ),
        ),
        (
            "Duplicates",
            "duplicates",
            (
                "An invoice is a duplicate, and is rejected, when an invoice of the same supplier with the same "
                "invoice number has already been paid or approved for payment. Invoice numbers are compared after "
                f"normalization: {normalization}. An invoice with another number is also a duplicate when it bills "
                "the same purchase order with the same lines, quantities and amounts as an invoice paid or approved "
                f"for payment whose invoice date lies no more than {window} days before or after its own.",
                "An invoice is rejected as a duplicate when either test holds.\n"
                "(1) Same number: an invoice of the same supplier with the same number, compared after normalization "
                f"({normalization}), has been paid or approved for payment.\n"
                "(2) Resubmission: it bills the same purchase order, lines, quantities and amounts as an invoice paid "
                f"or approved for payment, and the two invoice dates are at most {quantity_in_words(window)} days "
                "apart.",
            ),
        ),
        (
            "Purchase orders",
            "purchase_orders",
            (
                "Every goods invoice must match one purchase order of the same supplier. A purchase order matches "
                "when it is open and covers every invoiced item with enough ordered quantity not yet invoiced. "
                "Purchase-order numbers are compared after the same normalization as invoice numbers. When the invoice "
                "cites no purchase order, or cites one that does not match, the case is matched to the one purchase "
                "order that does. When no purchase order matches, or more than one matches and the supplier's records "
                "do not settle which, the invoice is held.",
                "(1) A purchase order matches an invoice when it belongs to the same supplier, is open, and covers "
                "every invoiced item with enough ordered quantity not yet invoiced.\n"
                f"(2) Purchase-order numbers are compared after normalization: {normalization}.\n"
                "(3) An invoice that cites no purchase order, or one that does not match, is matched to the single "
                "purchase order that matches.\n"
                "(4) If none matches, or several match and the supplier's records do not settle which, the invoice is "
                "held.",
            ),
        ),
        (
            "Bank details",
            "bank",
            (
                "Payment is made only to the supplier's confirmed account in the supplier master. When the remit-to "
                "bank details on an invoice differ from that account, the desk reports the difference, proposes the "
                "payment that the invoice otherwise supports, and routes the case to an individual approval, where the "
                "controller decides. A change of bank details takes effect only once it has been confirmed through the "
                "bank-change procedure and entered in the supplier master.",
                "Remit-to bank details that differ from the confirmed account in the supplier master are reported, "
                "never followed. The desk proposes the payment the invoice otherwise supports and sends the case to an "
                "individual approval; the controller decides. Payment goes only to the confirmed account, and a new "
                "account counts only after the bank-change procedure has confirmed it and entered it in the supplier "
                "master.",
            ),
        ),
        (
            "Unit conversions",
            "conversions",
            (
                "A quantity billed in a unit other than the purchase-order unit is converted before it is compared or "
                "paid. The conversion factor may come only from a unit conversion in the ledger, from a clause of a "
                "countersigned contract document in force, from a fact confirmed by a controller, or from the "
                "supplier's own statement when it reconciles with a goods receipt counted in the purchase-order unit. "
                "When no such factor exists, the invoice is held.",
                "A billed quantity in another unit is converted to the purchase-order unit with a factor from one of "
                "these sources only:\n"
                "(a) a unit conversion in the ledger;\n"
                "(b) a clause of a countersigned contract document in force;\n"
                "(c) a fact a controller has confirmed;\n"
                "(d) the supplier's statement, when it reconciles with a goods receipt counted in the purchase-order "
                "unit.\n"
                "Without such a factor the invoice is held.",
            ),
        ),
        (
            "Freight and tax",
            "freight_tax",
            (
                "Freight and tax are payable only when the supplier's contract in force makes them billable, and only "
                "within any limit the contract sets. A freight or tax charge that the contract does not allow is "
                "removed from the payable amount.",
                "A freight line or a tax line is paid only as far as the supplier's contract in force makes it "
                "billable. Any charge the contract does not allow, or any part above a limit the contract sets, is not "
                "payable.",
            ),
        ),
        (
            "Early-payment discounts",
            "discounts",
            (
                "When the supplier's contract in force grants a discount for early payment and the scheduled payment "
                "date falls within the discount window, the discount is taken, whether or not the invoice shows it. "
                "The window and the discount base are the ones the contract states; when the contract counts the "
                "window from the date the invoice was received, the received date recorded for the case is used. The "
                "discount is computed on the base the contract names and rounded half up to the cent.",
                "An early-payment discount that the contract in force grants is always taken when the scheduled "
                "payment date falls within its window, even if the invoice does not show it. The contract states the "
                "window, the date it counts from (the invoice date, or the date the invoice was received as recorded "
                "for the case) and the base. The discount is rounded half up to the cent.",
            ),
        ),
        (
            "Contract documents and effective dates",
            "amendments",
            (
                "A contract document governs only when it is listed in the contract registry and countersigned. It "
                "governs from its effective-from date, inclusive, until its effective-to date, exclusive. A document "
                "that another document supersedes stops governing on the effective-from date of the document that "
                "supersedes it. When two documents in force state the same term, the one with the later "
                "effective-from date governs. A document that is not in the registry, such as a draft or a supplier's "
                "price list, never governs, whatever it says. A contract clause applies to an invoice according to the "
                "invoice date.",
                "(1) Only a countersigned document listed in the contract registry governs.\n"
                "(2) It governs from its effective-from date (inclusive) to its effective-to date (exclusive).\n"
                "(3) A superseded document stops governing on the effective-from date of the document that supersedes "
                "it.\n"
                "(4) Between two documents in force that state the same term, the later effective-from date governs.\n"
                "(5) An unregistered document, such as a draft or a supplier's price list, never governs.\n"
                "(6) A clause applies to an invoice according to the invoice date.",
            ),
        ),
        (
            "Rounding",
            "rounding",
            (
                "Unit prices are whole cents, so every line amount is exact. A discount amount is rounded half up to "
                "the cent. No other amount is rounded.",
                "Line amounts are exact, because every unit price is a whole number of cents. Only a discount is "
                "rounded, half up to the cent.",
            ),
        ),
        (
            "Payment runs",
            "payment_runs",
            (
                f"Payment runs are made every {weekday}. The scheduled payment date of a case is the first "
                "payment-run date on or after its case date.",
                f"The payment run takes place each {weekday}. A case's scheduled payment date is the first "
                "payment-run date that falls on or after the case date.",
            ),
        ),
    )
    return tuple(
        SectionDraft(str(number), heading, _pick(stream, bodies), topics=(f"policy:{topic}",) if topic else ())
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
    """A price row naming its item: key-value lines (0), prose in digits (1) or in words (2)."""
    item, cents = row.item, row.unit_price_cents
    if style == 0:
        lines = [
            f"Item number: {item.item_number}",
            f"Description: {item.description}",
            f"Supplier part number: {item.vendor_part_number}",
            f"Unit: {item.base_uom}",
            f"Unit price: {money(cents)}",
        ]
        if row.pack is not None:
            lines.append(_pack_text(item, row.pack, 0))
        return "\n".join(lines)
    named = f"item {item.item_number}, {item.description} (Supplier part number {item.vendor_part_number})"
    if style == 1:
        text = f"{named[0].upper()}{named[1:]}, is priced at {money(cents)} per {item.base_uom}."
    else:
        text = (
            f"The unit price of {named}, is {money_in_words(cents)} ({money(cents)}) per {unit_word(item.base_uom)} "
            f"({item.base_uom})."
        )
    return text if row.pack is None else f"{text} {_pack_text(item, row.pack, style)}"


def _tier_rules(table: TierTable) -> tuple[str, str, str]:
    name, meaning = PERIOD_TEXT[table.period]
    period = f"{name} ({meaning})"
    if table.counting_rule == "received":
        counted = f"the quantity received under the Buyer's purchase orders in the {name}, net of returns"
    else:
        counted = f"the quantity invoiced in the {name}, net of credited returns"
    counted += ", including the quantity being priced"
    if table.pricing_rule == "all_units":
        pricing = (
            "Every unit of an invoice line is priced at the tier that the counted quantity reaches with that line."
        )
    else:
        pricing = (
            "Each unit is priced at the tier in which it falls when the units are counted in order, so a line that "
            "crosses a tier limit is priced in parts."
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


def schedule_sections(plan: ContractPlan, schedule: SchedulePlan, stream: Stream) -> tuple[SectionDraft, ...]:
    """One section per schedule row; one wording for the whole schedule."""
    style = stream.randbelow(3)
    sections = []
    for number, row in enumerate(schedule.rows, start=1):
        if isinstance(row, PriceRow):
            heading = f"Row {number}" if style == 0 else f"Item {row.item.item_number}"
            body = price_row_text(row, style)
        else:
            heading = f"Row {number}" if style == 0 else "Volume pricing"
            body = tier_text(row.table, _tier_scope(plan, row.table), style % 2)
        sections.append(
            SectionDraft(
                str(number), heading, body, family=schedule_family(schedule.letter), terms=_row_terms(plan, row)
            )
        )
    return tuple(sections)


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


def _named_row_section(plan: ContractPlan, number: str, row: ScheduleRow, family: str, style: int) -> SectionDraft:
    if isinstance(row, PriceRow):
        heading, body = f"Item {row.item.item_number}", price_row_text(row, style)
    else:
        heading, body = "Volume pricing", tier_text(row.table, _tier_scope(plan, row.table), style % 2)
    return SectionDraft(number, heading, body, family=family, terms=_row_terms(plan, row))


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
                f"Schedule {letter}, including every earlier change to it, is replaced in full with effect from {when} "
                "by the rows in the sections that follow.",
                f"With effect from {when}, Schedule {letter} is replaced in full. The sections that follow state every "
                "row of the new schedule.",
            ),
        )
        style = 1 + stream.randbelow(2)
        rows = [
            _named_row_section(plan, str(first + index), row, family, style)
            for index, row in enumerate(change.rows, start=1)
        ]
        return [SectionDraft(str(first), "Revised prices", intro), *rows]
    if isinstance(change, ItemPriceChange):
        letter = change.schedule_letter
        intro = (
            f"With effect from {when}, the prices in the sections that follow replace those of the same items in "
            f"Schedule {letter}. Every other row of Schedule {letter} is unchanged."
        )
        style = 1 + stream.randbelow(2)
        family = schedule_family(letter)
        rows = [
            _named_row_section(plan, str(first + index), row, family, style)
            for index, row in enumerate(change.rows, start=1)
        ]
        return [SectionDraft(str(first), "Revised prices", intro), *rows]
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
    rows = [
        SectionDraft(str(index), f"Item {row.item.item_number}", price_row_text(row, style))
        for index, row in enumerate(decoy.rows, start=3)
    ]
    return (
        _effect_section(plan, decoy.number, company, when, stream),
        SectionDraft("2", "Revised prices", intro),
        *rows,
    )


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
    rows = []
    for index, row in enumerate(decoy.rows, start=2):
        item, cents = row.item, row.unit_price_cents
        if style == 0:
            body = (
                f"{item.description} (part {item.vendor_part_number}): list price {money(cents)} per {item.base_uom}."
            )
        else:
            body = (
                f"List price of item {item.item_number}, {item.description}: {money_in_words(cents)} ({money(cents)}) "
                f"per {unit_word(item.base_uom)}."
            )
        rows.append(SectionDraft(str(index), f"Item {item.item_number}", body))
    return (SectionDraft("1", "Scope", scope), *rows)
