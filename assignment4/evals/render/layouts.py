"""Invoice model, printed formats and the three page layouts of the rendered invoices.

The world generator renders each task's invoice to a PDF with render.py, and
the consistency checker reads it back with extract.py. Extraction must rebuild
the invoice spec of contract Section 6.4 exactly: that equality is the
"extracted invoice text" agreement of T-EVAL-04. This module holds everything
the two sides must agree on, with the standard library only, so the extractor
never imports the renderer or reportlab:

- The invoice model. parse_invoice validates an invoice spec and returns an
  Invoice; Invoice.to_spec gives the canonical form, which is the spec with
  every optional key present (a line without delivery_note_numbers gets an
  empty list, one without service_period_start or service_period_end gets
  null). The renderer accepts any valid spec and the extractor returns the
  canonical form, so extract_invoice(render_invoice(spec)) ==
  canonical_invoice(spec). The model checks types, ranges and text; it does
  not check the arithmetic of Section 6.4 (amount = quantity x unit price,
  total = sum - discount), which the consistency checker owns.
- Delivery notes (contract 11.6, coordinator decision D35). A line lists the
  delivery-note numbers of the deliveries it bills, delivery_note_numbers,
  a list of plain texts in the order given (the generator gives received-
  date order), each at most once; a freight or tax line lists none. The
  table prints the first number in the delivery-note column of the row and
  each further number on a line of its own in that column, under the row and
  above the description (InvoiceLine.cells and InvoiceLine.continued_notes).
- Service periods (test-set specification 3.4.3, P51). A goods line may
  state the service period it bills, service_period_start and
  service_period_end as ISO dates, both or neither, the end on or after the
  start; a freight or tax line states none. Whether the item is a service
  item is a fact of the ledger (its unit), not of the invoice model.
- The printed formats. Money in cents prints with thousands separators and two
  decimals, quantities and line numbers as plain integers, dates as ISO
  YYYY-MM-DD, a service period as "YYYY-MM-DD to YYYY-MM-DD". Every text field
  is plain text: printable ASCII, single spaces, no leading or trailing space.
  The text layer that pdfplumber extracts collapses runs of spaces and drops
  leading and trailing ones, so text outside this rule could not come back
  unchanged; the model refuses it, and refuses any character outside ASCII.
- The page and the layouts. US letter, Helvetica faces only (Helvetica,
  Helvetica-Bold and Helvetica-Oblique: standard fonts, never embedded;
  contract Section 2 rule 5), and three layouts A, B and C that differ in
  header placement, labels, the column order of the line table and the
  totals block.

How the extractor tells the printed parts apart: labels and headings are bold,
values regular, line descriptions oblique; every label and heading is unique
within its layout; strings that share a line are at least MIN_GAP apart; each
line of text has a single font size; table cells belong to the column whose x
range holds them; and the footer names the layout. A further delivery-note
number is a regular line whose text lies in the delivery-note column alone,
before the row's description; a row's first line always prints its line
number, so the two are told apart. A line that states a service period
prints it on one more line of its table row, under the description: the
layout's period label in bold, then the period in regular type. The period
label is unique within its layout too, so that line is told apart from the
totals that follow the table.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

# Page and type. Lengths are PDF points; y values are baselines measured from
# the bottom of the page, as reportlab draws them.
PAGE_WIDTH = 612.0
PAGE_HEIGHT = 792.0
CONTENT_LEFT = 40.0
CONTENT_RIGHT = 572.0
REGULAR = "Helvetica"
BOLD = "Helvetica-Bold"
OBLIQUE = "Helvetica-Oblique"
BODY_SIZE = 8.5
BODY_STEP = 12.0
TABLE_SIZE = 8.0
DESCRIPTION_SIZE = 7.5
ROW_STEP = 10.5
DESCRIPTION_STEP = 9.5
ROW_GAP = 4.0
NOTE_STEP = 11.0
HIDDEN_SIZE = 8.0
HIDDEN_STEP = 10.0
FOOTER_SIZE = 7.0
FOOTER_Y = 32.0
# Nothing but the footer is drawn below this baseline; an invoice that needs
# more room does not fit on its one page.
BOTTOM_LIMIT = 50.0
# Smallest horizontal gap between two strings on one line. A space inside a
# string is about 0.28 of the font size, so the extractor splits strings at
# gaps wider than half the font size.
MIN_GAP = 6.0

LINE_KINDS = ("goods", "freight", "tax")
SPEC_KEYS = frozenset(
    {
        "invoice_number",
        "vendor_code",
        "vendor_name",
        "invoice_date",
        "due_date",
        "currency",
        "po_reference",
        "contract_reference",
        "remit_to",
        "lines",
        "discount_cents",
        "subtotal_cents",
        "total_cents",
        "remarks",
        "layout",
    }
)
REMIT_KEYS = frozenset({"bank_name", "routing_number", "account_number"})
LINE_KEYS = frozenset(
    {
        "line_no",
        "kind",
        "item_number",
        "vendor_part_number",
        "description",
        "quantity",
        "uom",
        "unit_price_cents",
        "amount_cents",
    }
)
OPTIONAL_LINE_KEYS = frozenset({"delivery_note_numbers", "service_period_start", "service_period_end"})
# The key under which invoice_from_printed takes a row's printed service period.
PERIOD_KEY = "service_period"
# The table column that prints a line's delivery-note numbers, one per printed line.
NOTE_COLUMN = "delivery_note_numbers"
# The labelled fields a layout prints (Invoice attribute names) and the cells
# of a table row (InvoiceLine.cells keys).
FIELD_KEYS = (
    "invoice_number",
    "vendor_code",
    "vendor_name",
    "invoice_date",
    "due_date",
    "currency",
    "po_reference",
    "contract_reference",
    "bank_name",
    "routing_number",
    "account_number",
    "subtotal_cents",
    "discount_cents",
    "total_cents",
)
OPTIONAL_FIELD_KEYS = frozenset({"po_reference", "contract_reference", "discount_cents"})
COLUMN_KEYS = (
    "line_no",
    "kind",
    "item_number",
    "vendor_part_number",
    NOTE_COLUMN,
    "quantity",
    "uom",
    "unit_price_cents",
    "amount_cents",
)

_MONEY = re.compile(r"(0|[1-9][0-9]{0,2}(,[0-9]{3})*)\.[0-9]{2}")
_COUNT = re.compile(r"[1-9][0-9]*")
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_PERIOD = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}) to ([0-9]{4}-[0-9]{2}-[0-9]{2})")
_CURRENCY = re.compile(r"[A-Z]{3}")


def format_money(cents: int) -> str:
    """Print a non-negative amount in cents with thousands separators and two decimals."""
    return f"{cents // 100:,}.{cents % 100:02d}"


def parse_money(text: str) -> int:
    """Read an amount printed by format_money back into cents."""
    if _MONEY.fullmatch(text) is None:
        raise ValueError(f"not a printed amount: {text!a}")
    whole, fraction = text.replace(",", "").split(".")
    return int(whole) * 100 + int(fraction)


def parse_count(text: str) -> int:
    """Read a printed quantity or line number: a positive integer without separators."""
    if _COUNT.fullmatch(text) is None:
        raise ValueError(f"not a printed whole number: {text!a}")
    return int(text)


def format_period(start: str, end: str) -> str:
    """Print a service period of two ISO dates: "YYYY-MM-DD to YYYY-MM-DD"."""
    return f"{start} to {end}"


def parse_period(text: str) -> tuple[str, str]:
    """Read a service period printed by format_period back into its two ISO dates."""
    found = _PERIOD.fullmatch(text)
    if found is None:
        raise ValueError(f"not a printed service period: {text!a}")
    return found.group(1), found.group(2)


def plain_text(value: object, where: str) -> str:
    """Return value if it is plain text (printable ASCII, single spaces, not empty); raise ValueError otherwise."""
    if not isinstance(value, str):
        raise ValueError(f"{where}: expected text, got {type(value).__name__}")
    if not value.isascii():
        raise ValueError(f"{where}: non-ASCII character in {value!a}")
    if not value:
        raise ValueError(f"{where}: empty text")
    if not value.isprintable() or value.strip(" ") != value or "  " in value:
        raise ValueError(f"{where}: text must be printable ASCII with single spaces and no leading or trailing space")
    return value


@dataclass(frozen=True)
class InvoiceLine:
    """One line of an invoice; freight and tax lines have no item number, quantity, unit or unit price.

    delivery_note_numbers lists the delivery-note numbers the line prints, in
    order, each once; a freight or tax line lists none. A goods line may
    state the service period it bills (ISO dates, both or neither); a freight
    or tax line never does.
    """

    line_no: int
    kind: str
    item_number: str | None
    vendor_part_number: str | None
    description: str
    quantity: int | None
    uom: str | None
    unit_price_cents: int | None
    amount_cents: int
    delivery_note_numbers: tuple[str, ...] = ()
    service_period_start: str | None = None
    service_period_end: str | None = None

    def to_spec(self) -> dict[str, object]:
        """The canonical spec form of the line."""
        return {
            "line_no": self.line_no,
            "kind": self.kind,
            "item_number": self.item_number,
            "vendor_part_number": self.vendor_part_number,
            "description": self.description,
            "quantity": self.quantity,
            "uom": self.uom,
            "unit_price_cents": self.unit_price_cents,
            "amount_cents": self.amount_cents,
            "delivery_note_numbers": list(self.delivery_note_numbers),
            "service_period_start": self.service_period_start,
            "service_period_end": self.service_period_end,
        }

    def period_text(self) -> str | None:
        """The printed service period, or None when the line states none."""
        if self.service_period_start is None or self.service_period_end is None:
            return None
        return format_period(self.service_period_start, self.service_period_end)

    def cells(self) -> dict[str, str | None]:
        """The text printed in each table column (COLUMN_KEYS) on the row's first line; None leaves the cell blank.

        The delivery-note column holds the line's first delivery-note number;
        continued_notes gives the others.
        """
        return {
            "line_no": str(self.line_no),
            "kind": self.kind,
            "item_number": self.item_number,
            "vendor_part_number": self.vendor_part_number,
            NOTE_COLUMN: self.delivery_note_numbers[0] if self.delivery_note_numbers else None,
            "quantity": None if self.quantity is None else str(self.quantity),
            "uom": self.uom,
            "unit_price_cents": None if self.unit_price_cents is None else format_money(self.unit_price_cents),
            "amount_cents": format_money(self.amount_cents),
        }

    def continued_notes(self) -> tuple[str, ...]:
        """The delivery-note numbers after the first: each prints on a line of its own in the delivery-note column."""
        return self.delivery_note_numbers[1:]


@dataclass(frozen=True)
class Invoice:
    """A validated invoice spec (contract Section 6.4), the remit-to fields flattened."""

    invoice_number: str
    vendor_code: str
    vendor_name: str
    invoice_date: str
    due_date: str
    currency: str
    po_reference: str | None
    contract_reference: str | None
    bank_name: str
    routing_number: str
    account_number: str
    lines: tuple[InvoiceLine, ...]
    discount_cents: int
    subtotal_cents: int
    total_cents: int
    remarks: str
    layout: str

    def to_spec(self) -> dict[str, object]:
        """The canonical spec form: every key of Section 6.4 present, absent optional values null."""
        return {
            "invoice_number": self.invoice_number,
            "vendor_code": self.vendor_code,
            "vendor_name": self.vendor_name,
            "invoice_date": self.invoice_date,
            "due_date": self.due_date,
            "currency": self.currency,
            "po_reference": self.po_reference,
            "contract_reference": self.contract_reference,
            "remit_to": {
                "bank_name": self.bank_name,
                "routing_number": self.routing_number,
                "account_number": self.account_number,
            },
            "lines": [line.to_spec() for line in self.lines],
            "discount_cents": self.discount_cents,
            "subtotal_cents": self.subtotal_cents,
            "total_cents": self.total_cents,
            "remarks": self.remarks,
            "layout": self.layout,
        }

    def printed_fields(self) -> dict[str, str | None]:
        """The text printed for each labelled field (FIELD_KEYS); None for a field that is not printed.

        A null PO or contract reference and a zero discount are not printed.
        """
        return {
            "invoice_number": self.invoice_number,
            "vendor_code": self.vendor_code,
            "vendor_name": self.vendor_name,
            "invoice_date": self.invoice_date,
            "due_date": self.due_date,
            "currency": self.currency,
            "po_reference": self.po_reference,
            "contract_reference": self.contract_reference,
            "bank_name": self.bank_name,
            "routing_number": self.routing_number,
            "account_number": self.account_number,
            "subtotal_cents": format_money(self.subtotal_cents),
            "discount_cents": format_money(self.discount_cents) if self.discount_cents else None,
            "total_cents": format_money(self.total_cents),
        }


def parse_invoice(spec: Mapping[str, object]) -> Invoice:
    """Validate an invoice spec and return it as an Invoice; raise ValueError naming the first fault."""
    _check_keys(spec, SPEC_KEYS, frozenset(), "invoice")
    remit = _mapping(spec["remit_to"], "remit_to")
    _check_keys(remit, REMIT_KEYS, frozenset(), "remit_to")
    raw_lines = spec["lines"]
    if isinstance(raw_lines, str | bytes) or not isinstance(raw_lines, Sequence) or not raw_lines:
        raise ValueError("lines: expected a non-empty list of lines")
    lines = tuple(_parse_line(item, f"lines[{index}]") for index, item in enumerate(raw_lines))
    numbers = [line.line_no for line in lines]
    if len(set(numbers)) != len(numbers):
        raise ValueError("lines: line numbers must be unique")
    layout = spec["layout"]
    if not isinstance(layout, str) or layout not in LAYOUTS:
        raise ValueError(f"layout: expected one of {', '.join(sorted(LAYOUTS))}")
    remarks = spec["remarks"]
    return Invoice(
        invoice_number=plain_text(spec["invoice_number"], "invoice_number"),
        vendor_code=plain_text(spec["vendor_code"], "vendor_code"),
        vendor_name=plain_text(spec["vendor_name"], "vendor_name"),
        invoice_date=_iso_date(spec["invoice_date"], "invoice_date"),
        due_date=_iso_date(spec["due_date"], "due_date"),
        currency=_currency(spec["currency"]),
        po_reference=_optional_text(spec["po_reference"], "po_reference"),
        contract_reference=_optional_text(spec["contract_reference"], "contract_reference"),
        bank_name=plain_text(remit["bank_name"], "remit_to.bank_name"),
        routing_number=plain_text(remit["routing_number"], "remit_to.routing_number"),
        account_number=plain_text(remit["account_number"], "remit_to.account_number"),
        lines=lines,
        discount_cents=_integer(spec["discount_cents"], "discount_cents", 0),
        subtotal_cents=_integer(spec["subtotal_cents"], "subtotal_cents", 0),
        total_cents=_integer(spec["total_cents"], "total_cents", 0),
        remarks="" if remarks == "" else plain_text(remarks, "remarks"),
        layout=layout,
    )


def canonical_invoice(spec: Mapping[str, object]) -> dict[str, object]:
    """The canonical form of a valid invoice spec: what extract_invoice returns for its rendered file."""
    return parse_invoice(spec).to_spec()


@dataclass(frozen=True)
class PrintedRow:
    """One table row as printed, for invoice_from_printed.

    cells holds the texts of the row's first line by COLUMN_KEYS (blank cells
    absent), with the printed service period under PERIOD_KEY when the row
    prints one; continued_notes the delivery-note numbers printed on lines of
    their own under the first line, in order; description the row's
    description.
    """

    cells: Mapping[str, str]
    continued_notes: tuple[str, ...]
    description: str


def invoice_from_printed(
    fields: Mapping[str, str],
    rows: Sequence[PrintedRow],
    remarks: str,
    layout: str,
) -> Invoice:
    """Rebuild an Invoice from the printed texts: the inverse of printed_fields, InvoiceLine.cells and continued_notes.

    fields maps FIELD_KEYS to printed values (a field that was not printed is
    absent); rows holds each table row as printed (PrintedRow); the result is
    validated by parse_invoice. A row's delivery-note numbers are the one in
    its first line's delivery-note column, then its continued notes; a row
    that continues notes without a first one is refused.
    """
    missing = [key for key in FIELD_KEYS if key not in OPTIONAL_FIELD_KEYS and key not in fields]
    if missing:
        raise ValueError(f"the printed invoice lacks {', '.join(missing)}")
    lines: list[dict[str, object]] = []
    for number, row in enumerate(rows, start=1):
        cells, description = row.cells, row.description
        absent = [key for key in ("line_no", "kind", "amount_cents") if key not in cells]
        if absent:
            raise ValueError(f"table row {number} lacks {', '.join(absent)}")
        period: tuple[str | None, str | None] = (None, None)
        if PERIOD_KEY in cells:
            period = parse_period(cells[PERIOD_KEY])
        first = cells.get(NOTE_COLUMN)
        if first is None and row.continued_notes:
            raise ValueError(f"table row {number} continues delivery notes under a row that prints none")
        notes = [] if first is None else [first, *row.continued_notes]
        lines.append(
            {
                "line_no": parse_count(cells["line_no"]),
                "kind": cells["kind"],
                "item_number": cells.get("item_number"),
                "vendor_part_number": cells.get("vendor_part_number"),
                "description": description,
                "quantity": parse_count(cells["quantity"]) if "quantity" in cells else None,
                "uom": cells.get("uom"),
                "unit_price_cents": parse_money(cells["unit_price_cents"]) if "unit_price_cents" in cells else None,
                "amount_cents": parse_money(cells["amount_cents"]),
                "delivery_note_numbers": notes,
                "service_period_start": period[0],
                "service_period_end": period[1],
            }
        )
    return parse_invoice(
        {
            "invoice_number": fields["invoice_number"],
            "vendor_code": fields["vendor_code"],
            "vendor_name": fields["vendor_name"],
            "invoice_date": fields["invoice_date"],
            "due_date": fields["due_date"],
            "currency": fields["currency"],
            "po_reference": fields.get("po_reference"),
            "contract_reference": fields.get("contract_reference"),
            "remit_to": {
                "bank_name": fields["bank_name"],
                "routing_number": fields["routing_number"],
                "account_number": fields["account_number"],
            },
            "lines": lines,
            "discount_cents": parse_money(fields["discount_cents"]) if "discount_cents" in fields else 0,
            "subtotal_cents": parse_money(fields["subtotal_cents"]),
            "total_cents": parse_money(fields["total_cents"]),
            "remarks": remarks,
            "layout": layout,
        }
    )


def _check_keys(mapping: Mapping[str, object], required: frozenset[str], optional: frozenset[str], where: str) -> None:
    keys = set(mapping)
    missing = sorted(required - keys)
    if missing:
        raise ValueError(f"{where}: missing {', '.join(missing)}")
    unknown = sorted(ascii(key) for key in keys - required - optional)
    if unknown:
        raise ValueError(f"{where}: unknown keys {', '.join(unknown)}")


def _mapping(value: object, where: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{where}: expected an object")
    return value


def _integer(value: object, where: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}: expected an integer")
    if value < minimum:
        raise ValueError(f"{where}: must be at least {minimum}")
    return value


def _optional_text(value: object, where: str) -> str | None:
    return None if value is None else plain_text(value, where)


def _iso_date(value: object, where: str) -> str:
    text = plain_text(value, where)
    if _DATE.fullmatch(text) is None:
        raise ValueError(f"{where}: expected an ISO date YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"{where}: {text} is not a calendar date") from None
    return text


def _currency(value: object) -> str:
    text = plain_text(value, "currency")
    if _CURRENCY.fullmatch(text) is None:
        raise ValueError("currency: expected a three-letter code in capitals")
    return text


def _parse_line(value: object, where: str) -> InvoiceLine:
    line = _mapping(value, where)
    _check_keys(line, LINE_KEYS, OPTIONAL_LINE_KEYS, where)
    kind = line["kind"]
    if not isinstance(kind, str) or kind not in LINE_KINDS:
        raise ValueError(f"{where}.kind: expected one of {', '.join(LINE_KINDS)}")
    if kind == "goods":
        item_number = _optional_text(line["item_number"], f"{where}.item_number")
        quantity: int | None = _integer(line["quantity"], f"{where}.quantity", 1)
        uom: str | None = plain_text(line["uom"], f"{where}.uom")
        unit_price: int | None = _integer(line["unit_price_cents"], f"{where}.unit_price_cents", 1)
    else:
        for key in ("item_number", "quantity", "uom", "unit_price_cents"):
            if line[key] is not None:
                raise ValueError(f"{where}.{key}: must be null on a {kind} line")
        item_number = quantity = uom = unit_price = None
    start, end = _service_period(line, kind, where)
    return InvoiceLine(
        line_no=_integer(line["line_no"], f"{where}.line_no", 1),
        kind=kind,
        item_number=item_number,
        vendor_part_number=_optional_text(line["vendor_part_number"], f"{where}.vendor_part_number"),
        description=plain_text(line["description"], f"{where}.description"),
        quantity=quantity,
        uom=uom,
        unit_price_cents=unit_price,
        amount_cents=_integer(line["amount_cents"], f"{where}.amount_cents", 0),
        delivery_note_numbers=_delivery_notes(line, kind, where),
        service_period_start=start,
        service_period_end=end,
    )


def _delivery_notes(line: Mapping[str, object], kind: str, where: str) -> tuple[str, ...]:
    """The line's delivery-note numbers: plain texts, each once, none on a freight or tax line; absent reads as []."""
    raw = line.get("delivery_note_numbers", [])
    if isinstance(raw, str | bytes) or not isinstance(raw, Sequence):
        raise ValueError(f"{where}.delivery_note_numbers: expected a list of delivery-note numbers")
    notes = tuple(plain_text(note, f"{where}.delivery_note_numbers[{index}]") for index, note in enumerate(raw))
    if len(set(notes)) != len(notes):
        raise ValueError(f"{where}.delivery_note_numbers: a delivery-note number is listed twice")
    if notes and kind != "goods":
        raise ValueError(f"{where}.delivery_note_numbers: must be empty on a {kind} line")
    return notes


def _service_period(line: Mapping[str, object], kind: str, where: str) -> tuple[str | None, str | None]:
    """The line's service period (both ends or neither, the end not before the start); only a goods line states one."""
    raw_start, raw_end = line.get("service_period_start"), line.get("service_period_end")
    start = None if raw_start is None else _iso_date(raw_start, f"{where}.service_period_start")
    end = None if raw_end is None else _iso_date(raw_end, f"{where}.service_period_end")
    if (start is None) != (end is None):
        raise ValueError(f"{where}: a service period has both service_period_start and service_period_end, or neither")
    if start is not None and kind != "goods":
        raise ValueError(f"{where}.service_period_start: must be null on a {kind} line")
    if start is not None and end is not None and end < start:
        raise ValueError(f"{where}: the service period ends on {end}, before it starts on {start}")
    return start, end


# Layouts.

type Align = Literal["left", "centre", "right"]


@dataclass(frozen=True)
class Field:
    """A labelled value: the label in bold, then the value in regular type, on one line."""

    key: str
    label: str


@dataclass(frozen=True)
class Heading:
    """A bold heading on a line of its own within its block."""

    text: str


@dataclass(frozen=True)
class Gap:
    """An empty line within a block."""


@dataclass(frozen=True)
class Rule:
    """A thin horizontal rule across the block above the next line; it takes no line of its own."""


type Item = Field | Heading | Gap | Rule


@dataclass(frozen=True)
class Block:
    """A column of items drawn top down. Labels and values each keep inside their own x range."""

    items: tuple[Item, ...]
    label_left: float
    label_right: float
    value_left: float
    value_right: float
    label_align: Align = "left"
    value_align: Align = "left"
    size: float = BODY_SIZE
    step: float = BODY_STEP


@dataclass(frozen=True)
class Column:
    """A column of the line table: the cell key (COLUMN_KEYS), its header label and its x range."""

    key: str
    label: str
    left: float
    right: float
    align: Align = "left"


@dataclass(frozen=True)
class Letterhead:
    """The vendor name printed unlabelled at the left margin, in regular type of its own size."""

    y: float
    size: float


@dataclass(frozen=True)
class Layout:
    """One invoice template.

    The vendor name is either printed as a letterhead or labelled in a block.
    Header blocks stand side by side from header_y; the table follows the
    lowest of them, then the totals block, the trailer blocks and the
    note under note_heading. Each row of the line table is one line of cells
    with the description below it in oblique type, starting at
    description_left; a row that states a service period has one more line
    under the description, period_label in bold and then the period.
    """

    layout_id: str
    title: str
    title_size: float
    title_x: float
    title_y: float
    title_align: Align
    title_band: bool
    letterhead: Letterhead | None
    header_y: float
    header: tuple[Block, ...]
    columns: tuple[Column, ...]
    description_left: float
    table_band: bool
    totals: Block
    trailer: tuple[Block, ...]
    note_heading: str
    footer_x: float
    footer_align: Align
    period_label: str = "Service period"

    @property
    def footer(self) -> str:
        """The footer text, which names the layout so the extractor can tell the layouts apart."""
        return f"Form {self.layout_id}"

    def blocks(self) -> tuple[Block, ...]:
        """Every block of the layout, in drawing order."""
        return (*self.header, self.totals, *self.trailer)

    def labels(self) -> dict[str, str]:
        """Each printed label and the field key whose value follows it."""
        return {item.label: item.key for block in self.blocks() for item in block.items if isinstance(item, Field)}

    def headings(self) -> frozenset[str]:
        """The title and the block headings: bold text that introduces no value."""
        texts = [item.text for block in self.blocks() for item in block.items if isinstance(item, Heading)]
        return frozenset({self.title, *texts})


LAYOUTS: dict[str, Layout] = {
    # A: title and letterhead top left, two header columns, remit-to under the
    # vendor code, totals right-aligned with a rule above the total.
    "A": Layout(
        layout_id="A",
        title="INVOICE",
        title_size=18.0,
        title_x=CONTENT_LEFT,
        title_y=736.0,
        title_align="left",
        title_band=False,
        letterhead=Letterhead(y=714.0, size=12.0),
        header_y=690.0,
        header=(
            Block(
                items=(
                    Field("vendor_code", "Vendor code"),
                    Gap(),
                    Heading("Remit to"),
                    Field("bank_name", "Bank"),
                    Field("routing_number", "Routing number"),
                    Field("account_number", "Account number"),
                ),
                label_left=40.0,
                label_right=116.0,
                value_left=124.0,
                value_right=300.0,
            ),
            Block(
                items=(
                    Field("invoice_number", "Invoice number"),
                    Field("invoice_date", "Invoice date"),
                    Field("due_date", "Due date"),
                    Field("currency", "Currency"),
                    Field("po_reference", "PO number"),
                    Field("contract_reference", "Contract reference"),
                ),
                label_left=320.0,
                label_right=412.0,
                value_left=420.0,
                value_right=572.0,
            ),
        ),
        columns=(
            Column("line_no", "Line", 40.0, 60.0, "right"),
            Column("item_number", "Item", 68.0, 116.0),
            Column("vendor_part_number", "Vendor part", 124.0, 204.0),
            Column("kind", "Type", 212.0, 248.0),
            Column(NOTE_COLUMN, "Delivery note", 256.0, 328.0),
            Column("quantity", "Qty", 336.0, 376.0, "right"),
            Column("uom", "Unit", 384.0, 410.0),
            Column("unit_price_cents", "Unit price", 418.0, 490.0, "right"),
            Column("amount_cents", "Amount", 498.0, 572.0, "right"),
        ),
        description_left=68.0,
        table_band=False,
        totals=Block(
            items=(
                Field("subtotal_cents", "Subtotal"),
                Field("discount_cents", "Discount"),
                Rule(),
                Field("total_cents", "Total due"),
            ),
            label_left=400.0,
            label_right=486.0,
            value_left=494.0,
            value_right=572.0,
            label_align="right",
            value_align="right",
        ),
        trailer=(),
        note_heading="Note",
        footer_x=CONTENT_LEFT,
        footer_align="left",
        period_label="Service period",
    ),
    # B: centred title on a grey band, one column of details, a grey table
    # header, totals with left-aligned labels, remit-to after the totals.
    "B": Layout(
        layout_id="B",
        title="Invoice",
        title_size=16.0,
        title_x=(CONTENT_LEFT + CONTENT_RIGHT) / 2,
        title_y=738.0,
        title_align="centre",
        title_band=True,
        letterhead=None,
        header_y=708.0,
        header=(
            Block(
                items=(
                    Field("vendor_name", "Supplier"),
                    Field("vendor_code", "Supplier code"),
                    Field("invoice_number", "Invoice no."),
                    Field("invoice_date", "Issued"),
                    Field("due_date", "Payment due"),
                    Field("currency", "Currency"),
                    Field("po_reference", "Purchase order"),
                    Field("contract_reference", "Agreement"),
                ),
                label_left=40.0,
                label_right=142.0,
                value_left=150.0,
                value_right=572.0,
                size=9.0,
                step=12.5,
            ),
        ),
        columns=(
            Column("line_no", "No.", 44.0, 62.0, "right"),
            Column("kind", "Kind", 70.0, 106.0),
            Column("vendor_part_number", "Supplier part", 114.0, 196.0),
            Column("item_number", "Our item", 204.0, 250.0),
            Column(NOTE_COLUMN, "Delivery note", 258.0, 330.0),
            Column("quantity", "Quantity", 338.0, 378.0, "right"),
            Column("uom", "UoM", 386.0, 410.0),
            Column("unit_price_cents", "Price", 418.0, 490.0, "right"),
            Column("amount_cents", "Line total", 498.0, 568.0, "right"),
        ),
        description_left=70.0,
        table_band=True,
        totals=Block(
            items=(
                Field("subtotal_cents", "Lines total"),
                Field("discount_cents", "Less discount"),
                Field("total_cents", "Amount payable"),
            ),
            label_left=330.0,
            label_right=440.0,
            value_left=448.0,
            value_right=568.0,
            value_align="right",
        ),
        trailer=(
            Block(
                items=(
                    Heading("Payment details"),
                    Field("bank_name", "Bank name"),
                    Field("routing_number", "Routing"),
                    Field("account_number", "Account"),
                ),
                label_left=40.0,
                label_right=142.0,
                value_left=150.0,
                value_right=572.0,
                size=9.0,
                step=12.5,
            ),
        ),
        note_heading="Message from supplier",
        footer_x=(CONTENT_LEFT + CONTENT_RIGHT) / 2,
        footer_align="centre",
        period_label="Period of service",
    ),
    # C: title top right, vendor and remittance on the left, invoice details
    # with right-aligned labels on the right, totals under the price columns.
    "C": Layout(
        layout_id="C",
        title="INVOICE",
        title_size=20.0,
        title_x=CONTENT_RIGHT,
        title_y=734.0,
        title_align="right",
        title_band=False,
        letterhead=None,
        header_y=704.0,
        header=(
            Block(
                items=(
                    Heading("From"),
                    Field("vendor_name", "Vendor"),
                    Field("vendor_code", "Vendor no."),
                    Gap(),
                    Heading("Remittance"),
                    Field("bank_name", "Bank"),
                    Field("routing_number", "Routing no."),
                    Field("account_number", "Account no."),
                ),
                label_left=40.0,
                label_right=96.0,
                value_left=104.0,
                value_right=330.0,
            ),
            Block(
                items=(
                    Field("invoice_number", "Invoice"),
                    Field("invoice_date", "Dated"),
                    Field("due_date", "Due"),
                    Field("currency", "Currency"),
                    Field("po_reference", "Order ref."),
                    Field("contract_reference", "Contract ref."),
                ),
                label_left=350.0,
                label_right=432.0,
                value_left=440.0,
                value_right=572.0,
                label_align="right",
            ),
        ),
        columns=(
            Column("line_no", "Ln", 40.0, 54.0, "right"),
            Column(NOTE_COLUMN, "Delivery note", 62.0, 134.0),
            Column("vendor_part_number", "Part no.", 142.0, 222.0),
            Column("item_number", "Item", 230.0, 276.0),
            Column("kind", "Type", 284.0, 320.0),
            Column("uom", "Unit", 328.0, 354.0),
            Column("quantity", "Qty", 362.0, 402.0, "right"),
            Column("unit_price_cents", "Rate", 410.0, 490.0, "right"),
            Column("amount_cents", "Amount", 498.0, 572.0, "right"),
        ),
        description_left=62.0,
        table_band=False,
        totals=Block(
            items=(
                Rule(),
                Field("subtotal_cents", "Net"),
                Field("discount_cents", "Discount"),
                Field("total_cents", "Balance due"),
            ),
            label_left=410.0,
            label_right=490.0,
            value_left=498.0,
            value_right=572.0,
            label_align="right",
            value_align="right",
        ),
        trailer=(),
        note_heading="Remarks",
        footer_x=CONTENT_RIGHT,
        footer_align="right",
        period_label="Service dates",
    ),
}
