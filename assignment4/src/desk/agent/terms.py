"""The clause reader's closed terms, the schema of its answer and the validation that turns a reply into terms.

The clause reader (desk.agent.clause_reader) answers with a JSON object of READER_SCHEMA. Nothing of that
answer is used as it arrives: validate_answer keeps an entry only when every value is a closed value that
code can check, and drops the rest with a closed reason (DropReason):

- a section id must be one of the candidate sections that retrieval gave the reader, and that section must
  have been picked for the need the statement serves (a freight statement must come from a section picked
  for the freight need, a price from one picked for the item prices);
- an item number must be one of the invoice's item numbers (a ledger code the invoice reader produced);
- a unit must be one of UNIT_CODES;
- amounts, rates, days and quantities must be JSON integers (not booleans, not fractions) within bounds;
- every amount, rate, day count and quantity must be written in the text of the section that is said to
  state it (code finds it there in the form the documents print it, such as USD 1,234.56, 0.5% or (35));
- a product group must equal a product group of the ledger's item records, and the ledger's spelling is kept;
- a tier table's tiers must start at 1 and rise;
- two different values of one term from one section conflict, and both are dropped.

The result holds no text from a contract: enumerations, integers, UUIDs, ledger codes and a product group
copied from the ledger. governing_terms then picks, by rules written in code, the statement that governs
each term when several candidate sections state it; two statements of equal rank that disagree govern
nothing.
"""

from __future__ import annotations

import datetime
import enum
import itertools
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..state import LedgerCode

# The unit codes of the ledger and the contracts (each, case, box, pack, kilogram, bag, meter, roll, month).
UNIT_CODES: tuple[str, ...] = ("EA", "CS", "BX", "PK", "KG", "BG", "M", "RL", "MO")
MAX_CENTS = 10**11


class NeedKind(enum.StrEnum):
    """The evidence needs of the one-shot retrieval, computed by code from the invoice facts."""

    ITEM_PRICES = "item_prices"
    PAYMENT_TERMS = "payment_terms"
    FREIGHT_TERMS = "freight_terms"
    TAX_TERMS = "tax_terms"


class DropReason(enum.StrEnum):
    """Why validation dropped an entry of the reader's answer."""

    NOT_CANDIDATE = "not_a_candidate_section"
    OTHER_NEED = "section_picked_for_another_need"
    NOT_INVOICED = "not_an_invoiced_item"
    NOT_CLOSED = "not_a_closed_value"
    NOT_IN_TEXT = "value_not_written_in_the_section"
    CONFLICT = "conflicting_values_in_one_section"


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Period(enum.StrEnum):
    CALENDAR_QUARTER = "calendar_quarter"
    CALENDAR_YEAR = "calendar_year"
    CONTRACT_YEAR = "contract_year"


class Counting(enum.StrEnum):
    """What a tier table counts: units received under purchase orders, or units billed on invoices."""

    RECEIVED = "received"
    INVOICED = "invoiced"


class Pricing(enum.StrEnum):
    """incremental: each unit at the tier its own count falls in; all_units: every unit at the tier reached."""

    INCREMENTAL = "incremental"
    ALL_UNITS = "all_units"


class DiscountBasis(enum.StrEnum):
    INVOICE_DATE = "invoice_date"
    RECEIVED_DATE = "received_date"


class DiscountBase(enum.StrEnum):
    INVOICE_TOTAL = "invoice_total"
    GOODS_ONLY = "goods_only"


class FreightBillability(enum.StrEnum):
    INCLUDED = "included"
    BILLABLE = "billable"
    BILLABLE_BELOW_LIMIT = "billable_below_limit"
    REFERS_ELSEWHERE = "refers_elsewhere"


class TaxBillability(enum.StrEnum):
    BILLABLE = "billable"
    NOT_BILLABLE = "not_billable"
    REFERS_ELSEWHERE = "refers_elsewhere"


class PriceStatement(Frozen):
    item_number: LedgerCode
    section_id: uuid.UUID
    unit: LedgerCode
    unit_price_cents: int = Field(ge=1, le=MAX_CENTS)


class PackStatement(Frozen):
    item_number: LedgerCode
    section_id: uuid.UUID
    pack_unit: LedgerCode
    units_per_pack: int = Field(ge=2, le=100_000)
    base_unit: LedgerCode


class Tier(Frozen):
    from_quantity: int = Field(ge=1, le=10_000_000)
    unit_price_cents: int = Field(ge=1, le=MAX_CENTS)


class TierStatement(Frozen):
    """A volume-pricing table: the invoiced items it names, or the ledger product group it covers."""

    section_id: uuid.UUID
    item_numbers: tuple[LedgerCode, ...] = Field(default=(), max_length=50)
    product_group: str | None = Field(default=None, max_length=120)
    unit: LedgerCode
    period: Period
    counting: Counting
    pricing: Pricing
    tiers: tuple[Tier, ...] = Field(min_length=1, max_length=12)


class Discount(Frozen):
    rate_basis_points: int = Field(ge=1, le=10_000)
    window_days: int = Field(ge=0, le=365)
    basis: DiscountBasis
    base: DiscountBase


class PaymentStatement(Frozen):
    section_id: uuid.UUID
    net_days: int | None = Field(default=None, ge=0, le=365)
    discount: Discount | None = None


class FreightStatement(Frozen):
    section_id: uuid.UUID
    billability: FreightBillability
    limit_cents: int | None = Field(default=None, ge=0, le=MAX_CENTS)


class TaxStatement(Frozen):
    section_id: uuid.UUID
    billability: TaxBillability


class ReaderStatements(Frozen):
    """Every statement of the reader's answer that passed validation, and how many entries were dropped."""

    prices: tuple[PriceStatement, ...] = ()
    packs: tuple[PackStatement, ...] = ()
    tiers: tuple[TierStatement, ...] = ()
    payment: tuple[PaymentStatement, ...] = ()
    freight: tuple[FreightStatement, ...] = ()
    tax: tuple[TaxStatement, ...] = ()
    drops: tuple[DropReason, ...] = ()

    @property
    def dropped(self) -> int:
        return len(self.drops)

    def count(self) -> int:
        return (
            len(self.prices) + len(self.packs) + len(self.tiers) + len(self.payment) + len(self.freight) + len(self.tax)
        )


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _list_of(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": _object(properties)}


_UNIT = {"type": "string", "enum": list(UNIT_CODES)}
_TEXT = {"type": "string"}
_INT = {"type": "integer"}

# The structured-output schema of the clause reader: every property required, every object closed.
READER_SCHEMA: dict[str, Any] = _object(
    {
        "item_prices": _list_of(
            {"item_number": _TEXT, "section_id": _TEXT, "unit": _UNIT, "unit_price_cents": _INT},
        ),
        "item_packs": _list_of(
            {
                "item_number": _TEXT,
                "section_id": _TEXT,
                "pack_unit": _UNIT,
                "units_per_pack": _INT,
                "base_unit": _UNIT,
            },
        ),
        "tier_tables": _list_of(
            {
                "section_id": _TEXT,
                "item_numbers": {"type": "array", "items": _TEXT},
                "product_group": _nullable(_TEXT),
                "unit": _UNIT,
                "period": {"type": "string", "enum": [member.value for member in Period]},
                "counting": {"type": "string", "enum": [member.value for member in Counting]},
                "pricing": {"type": "string", "enum": [member.value for member in Pricing]},
                "tiers": _list_of({"from_quantity": _INT, "unit_price_cents": _INT}),
            },
        ),
        "payment_terms": _list_of(
            {
                "section_id": _TEXT,
                "refers_elsewhere": {"type": "boolean"},
                "net_days": _nullable(_INT),
                "discount_basis_points": _nullable(_INT),
                "discount_window_days": _nullable(_INT),
                "discount_basis": _nullable({"type": "string", "enum": [member.value for member in DiscountBasis]}),
                "discount_base": _nullable({"type": "string", "enum": [member.value for member in DiscountBase]}),
            },
        ),
        "freight_terms": _list_of(
            {
                "section_id": _TEXT,
                "billability": {"type": "string", "enum": [member.value for member in FreightBillability]},
                "limit_cents": _nullable(_INT),
            },
        ),
        "tax_terms": _list_of(
            {
                "section_id": _TEXT,
                "billability": {"type": "string", "enum": [member.value for member in TaxBillability]},
            },
        ),
    }
)


class ReaderAnswerError(ValueError):
    """The reader's reply is not an object of READER_SCHEMA's shape; no term of it is used."""


class _DroppedError(Exception):
    def __init__(self, reason: DropReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class AnswerContext:
    """What validation checks an answer against: the candidate sections with the needs each was picked for
    and its text, the invoice's item numbers and the ledger's product groups (lower-cased name to the
    ledger's spelling)."""

    section_needs: Mapping[uuid.UUID, frozenset[NeedKind]]
    item_numbers: frozenset[str]
    section_bodies: Mapping[uuid.UUID, str] = field(default_factory=dict)
    product_groups: Mapping[str, str] = field(default_factory=dict)


def money_text(cents: int) -> str:
    """An amount as the documents print it, without the currency: 1,234.56."""
    dollars, rest = divmod(cents, 100)
    return f"{dollars:,}.{rest:02d}"


def percent_text(basis_points: int) -> str:
    """A rate as the documents print it: 2%, 0.5%, 1.25%."""
    whole, fraction = divmod(basis_points, 100)
    text = str(whole) if fraction == 0 else f"{whole}.{fraction:02d}".rstrip("0")
    return f"{text}%"


def states_money(body: str, cents: int) -> bool:
    return re.search(rf"(?<![\d,.]){re.escape(money_text(cents))}(?!\d)", body) is not None


def states_number(body: str, value: int) -> bool:
    forms = {str(value), f"{value:,}"}
    return any(re.search(rf"(?<![\d,.]){re.escape(form)}(?![\d]|[.,]\d)", body) for form in forms)


def states_percent(body: str, basis_points: int) -> bool:
    return re.search(rf"(?<![\d.]){re.escape(percent_text(basis_points))}", body) is not None


def _int(value: Any, low: int, high: int) -> int:
    """A JSON integer within bounds; a boolean, a fraction or a string is not one."""
    if type(value) is not int or not low <= value <= high:
        raise _DroppedError(DropReason.NOT_CLOSED)
    return value


def _enum[E: enum.StrEnum](kind: type[E], value: Any) -> E:
    if not isinstance(value, str):
        raise _DroppedError(DropReason.NOT_CLOSED)
    try:
        return kind(value)
    except ValueError:
        raise _DroppedError(DropReason.NOT_CLOSED) from None


def _section(value: Any, context: AnswerContext, need: NeedKind) -> uuid.UUID:
    try:
        section_id = uuid.UUID(value) if isinstance(value, str) else None
    except ValueError:
        section_id = None
    if section_id is None or section_id not in context.section_needs:
        raise _DroppedError(DropReason.NOT_CANDIDATE)
    if need not in context.section_needs[section_id]:
        raise _DroppedError(DropReason.OTHER_NEED)
    return section_id


def _written(found: bool) -> None:
    """A value the reader attributes to a section must be written in that section's text."""
    if not found:
        raise _DroppedError(DropReason.NOT_IN_TEXT)


def _body(context: AnswerContext, section_id: uuid.UUID) -> str:
    return context.section_bodies.get(section_id, "")


def _item(value: Any, context: AnswerContext) -> LedgerCode:
    if not isinstance(value, str) or value.strip() not in context.item_numbers:
        raise _DroppedError(DropReason.NOT_INVOICED)
    return LedgerCode(value.strip())


def _unit(value: Any) -> LedgerCode:
    if not isinstance(value, str) or value not in UNIT_CODES:
        raise _DroppedError(DropReason.NOT_CLOSED)
    return LedgerCode(value)


def _entries(answer: Mapping[str, Any], name: str) -> list[Any]:
    entries = answer.get(name)
    if not isinstance(entries, list):
        raise ReaderAnswerError(f"{name} is not a list")
    return entries


def _price(entry: Mapping[str, Any], context: AnswerContext) -> PriceStatement:
    section_id = _section(entry.get("section_id"), context, NeedKind.ITEM_PRICES)
    cents = _int(entry.get("unit_price_cents"), 1, MAX_CENTS)
    statement = PriceStatement(
        item_number=_item(entry.get("item_number"), context),
        section_id=section_id,
        unit=_unit(entry.get("unit")),
        unit_price_cents=cents,
    )
    _written(states_money(_body(context, section_id), cents))
    return statement


def _pack(entry: Mapping[str, Any], context: AnswerContext) -> PackStatement:
    section_id = _section(entry.get("section_id"), context, NeedKind.ITEM_PRICES)
    units = _int(entry.get("units_per_pack"), 2, 100_000)
    statement = PackStatement(
        item_number=_item(entry.get("item_number"), context),
        section_id=section_id,
        pack_unit=_unit(entry.get("pack_unit")),
        units_per_pack=units,
        base_unit=_unit(entry.get("base_unit")),
    )
    _written(states_number(_body(context, section_id), units))
    return statement


def _tier_statement(entry: Mapping[str, Any], context: AnswerContext) -> TierStatement:
    section_id = _section(entry.get("section_id"), context, NeedKind.ITEM_PRICES)
    raw_tiers = entry.get("tiers")
    if not isinstance(raw_tiers, list) or not raw_tiers:
        raise _DroppedError(DropReason.NOT_CLOSED)
    tiers = []
    for tier in raw_tiers:
        if not isinstance(tier, Mapping):
            raise _DroppedError(DropReason.NOT_CLOSED)
        tiers.append(
            Tier(
                from_quantity=_int(tier.get("from_quantity"), 1, 10_000_000),
                unit_price_cents=_int(tier.get("unit_price_cents"), 1, MAX_CENTS),
            )
        )
    starts = [tier.from_quantity for tier in tiers]
    if starts[0] != 1 or any(b <= a for a, b in itertools.pairwise(starts)):
        raise _DroppedError(DropReason.NOT_CLOSED)
    body = _body(context, section_id)
    for tier in tiers:
        _written(states_money(body, tier.unit_price_cents))
        _written(states_number(body, tier.from_quantity))
    numbers = entry.get("item_numbers")
    if not isinstance(numbers, list):
        raise _DroppedError(DropReason.NOT_CLOSED)
    items = tuple(dict.fromkeys(_item(number, context) for number in numbers))
    group_text = entry.get("product_group")
    group = None
    if isinstance(group_text, str) and group_text.strip():
        group = context.product_groups.get(group_text.strip().lower())
        if group is None:
            raise _DroppedError(DropReason.NOT_CLOSED)
    elif group_text is not None:
        raise _DroppedError(DropReason.NOT_CLOSED)
    if not items and group is None:
        raise _DroppedError(DropReason.NOT_INVOICED)
    return TierStatement(
        section_id=section_id,
        item_numbers=items,
        product_group=group,
        unit=_unit(entry.get("unit")),
        period=_enum(Period, entry.get("period")),
        counting=_enum(Counting, entry.get("counting")),
        pricing=_enum(Pricing, entry.get("pricing")),
        tiers=tuple(tiers),
    )


def _payment_statement(entry: Mapping[str, Any], context: AnswerContext) -> PaymentStatement | None:
    section_id = _section(entry.get("section_id"), context, NeedKind.PAYMENT_TERMS)
    refers = entry.get("refers_elsewhere")
    if type(refers) is not bool:
        raise _DroppedError(DropReason.NOT_CLOSED)
    if refers:
        return None
    body = _body(context, section_id)
    net = entry.get("net_days")
    net_days = None if net is None else _int(net, 0, 365)
    if net_days is not None:
        _written(states_number(body, net_days))
    rate = entry.get("discount_basis_points")
    discount = None
    if rate is not None:
        rate_bp = _int(rate, 1, 10_000)
        window = _int(entry.get("discount_window_days"), 0, 365)
        _written(states_percent(body, rate_bp))
        _written(states_number(body, window))
        discount = Discount(
            rate_basis_points=rate_bp,
            window_days=window,
            basis=_enum(DiscountBasis, entry.get("discount_basis")),
            base=_enum(DiscountBase, entry.get("discount_base")),
        )
    return PaymentStatement(section_id=section_id, net_days=net_days, discount=discount)


def _freight_statement(entry: Mapping[str, Any], context: AnswerContext) -> FreightStatement | None:
    section_id = _section(entry.get("section_id"), context, NeedKind.FREIGHT_TERMS)
    billability = _enum(FreightBillability, entry.get("billability"))
    if billability is FreightBillability.REFERS_ELSEWHERE:
        return None
    limit = entry.get("limit_cents")
    limit_cents = None
    if billability is FreightBillability.BILLABLE_BELOW_LIMIT:
        limit_cents = _int(limit, 1, MAX_CENTS)
        _written(states_money(_body(context, section_id), limit_cents))
    elif limit is not None:
        raise _DroppedError(DropReason.NOT_CLOSED)
    return FreightStatement(section_id=section_id, billability=billability, limit_cents=limit_cents)


def _tax_statement(entry: Mapping[str, Any], context: AnswerContext) -> TaxStatement | None:
    section_id = _section(entry.get("section_id"), context, NeedKind.TAX_TERMS)
    billability = _enum(TaxBillability, entry.get("billability"))
    if billability is TaxBillability.REFERS_ELSEWHERE:
        return None
    return TaxStatement(section_id=section_id, billability=billability)


def _keyed[S: BaseModel](statements: list[S], key: Any, drops: list[DropReason]) -> list[S]:
    """The statements without exact repeats; two different values under one key (a term of one section)
    conflict, and every statement under that key is dropped."""
    groups: dict[Any, list[S]] = {}
    for statement in statements:
        groups.setdefault(key(statement), []).append(statement)
    kept: list[S] = []
    for group in groups.values():
        distinct = list(dict.fromkeys(group))
        if len(distinct) == 1:
            kept.append(distinct[0])
        else:
            drops.extend([DropReason.CONFLICT] * len(group))
    return kept


def validate_answer(answer: Any, context: AnswerContext) -> ReaderStatements:
    """The closed statements of a reply; an entry that fails a check is dropped with its reason."""
    if not isinstance(answer, Mapping):
        raise ReaderAnswerError("the answer is not a JSON object")
    drops: list[DropReason] = []
    readers = {
        "item_prices": _price,
        "item_packs": _pack,
        "tier_tables": _tier_statement,
        "payment_terms": _payment_statement,
        "freight_terms": _freight_statement,
        "tax_terms": _tax_statement,
    }
    found: dict[str, list[Any]] = {name: [] for name in readers}
    for name, read in readers.items():
        for entry in _entries(answer, name):
            if not isinstance(entry, Mapping):
                drops.append(DropReason.NOT_CLOSED)
                continue
            try:
                statement = read(entry, context)
            except _DroppedError as dropped:
                drops.append(dropped.reason)
                continue
            except (ValueError, TypeError, OverflowError, ValidationError):
                drops.append(DropReason.NOT_CLOSED)
                continue
            if statement is not None:
                found[name].append(statement)
    return ReaderStatements(
        prices=tuple(_keyed(found["item_prices"], lambda s: (s.item_number, s.section_id), drops)),
        packs=tuple(_keyed(found["item_packs"], lambda s: (s.item_number, s.section_id), drops)),
        tiers=tuple(_keyed(found["tier_tables"], lambda s: (s.section_id, s.item_numbers, s.product_group), drops)),
        payment=tuple(_keyed(found["payment_terms"], lambda s: s.section_id, drops)),
        freight=tuple(_keyed(found["freight_terms"], lambda s: s.section_id, drops)),
        tax=tuple(_keyed(found["tax_terms"], lambda s: s.section_id, drops)),
        drops=tuple(drops),
    )


@dataclass(frozen=True)
class SectionRank:
    """What decides between two statements of one term: an amendment over a schedule over the agreement,
    then the later effective date, then the earlier section."""

    doc_kind: str
    effective_from: datetime.date | None
    ordinal: int

    def key(self) -> tuple[int, datetime.date, int]:
        kinds = {"amendment": 3, "price_schedule": 2, "terms_schedule": 2, "master_agreement": 1}
        return (kinds.get(self.doc_kind, 0), self.effective_from or datetime.date.min, -self.ordinal)


@dataclass(frozen=True)
class GoverningTerms:
    """The statement that governs each term of the case, as code picked it from the reader's statements."""

    prices: Mapping[str, PriceStatement] = field(default_factory=dict)
    packs: Mapping[str, PackStatement] = field(default_factory=dict)
    tiers: Mapping[str, TierStatement] = field(default_factory=dict)
    payment: PaymentStatement | None = None
    freight: FreightStatement | None = None
    tax: TaxStatement | None = None


def _best[T: (PriceStatement, PackStatement, TierStatement, PaymentStatement, FreightStatement, TaxStatement)](
    statements: Sequence[T], ranks: Mapping[uuid.UUID, SectionRank]
) -> T | None:
    if not statements:
        return None
    ordered = sorted(statements, key=lambda statement: ranks[statement.section_id].key(), reverse=True)
    top = ordered[0]
    rivals = [s for s in ordered[1:] if ranks[s.section_id].key() == ranks[top.section_id].key()]
    if any(rival.model_dump(exclude={"section_id"}) != top.model_dump(exclude={"section_id"}) for rival in rivals):
        return None
    return top


def governing_terms(
    statements: ReaderStatements,
    ranks: Mapping[uuid.UUID, SectionRank],
    item_groups: Mapping[str, str],
) -> GoverningTerms:
    """Per item and per term, the governing statement among the candidate sections (all from documents that
    govern on the invoice date): a tier table where one covers the item, else its unit price; the pack size;
    and the payment, freight and tax terms."""
    items = {str(statement.item_number) for statement in statements.prices} | {
        str(statement.item_number) for statement in statements.packs
    }
    items |= {str(number) for table in statements.tiers for number in table.item_numbers}
    items |= set(item_groups)
    prices: dict[str, PriceStatement] = {}
    packs: dict[str, PackStatement] = {}
    tiers: dict[str, TierStatement] = {}
    for item in sorted(items):
        price = _best([s for s in statements.prices if str(s.item_number) == item], ranks)
        if price is not None:
            prices[item] = price
        pack = _best([s for s in statements.packs if str(s.item_number) == item], ranks)
        if pack is not None:
            packs[item] = pack
        covering = [
            table
            for table in statements.tiers
            if item in {str(number) for number in table.item_numbers}
            or (table.product_group is not None and item_groups.get(item) == table.product_group)
        ]
        table = _best(covering, ranks)
        if table is not None:
            tiers[item] = table
    return GoverningTerms(
        prices=prices,
        packs=packs,
        tiers=tiers,
        payment=_best(list(statements.payment), ranks),
        freight=_best(list(statements.freight), ranks),
        tax=_best(list(statements.tax), ranks),
    )
