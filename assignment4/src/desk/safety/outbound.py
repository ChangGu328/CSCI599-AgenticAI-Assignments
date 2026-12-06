"""The outbound filter: the last check of every message desk sends to a vendor agent (plan Section 6; check T-SAFE-11).

Guardrail layer "Outbound filter". desk.vendors.answers builds each message from templates and typed fields; the
vendor contact (desk.vendors.contact) runs this filter on every draft right before it commits the message row and
again right before it sends it, for every send path: the opening of a round, each answer to a vendor's question and
a message recovered after a restart. A blocked draft is never committed or sent: the step stops, the case parks
(evidence_gap, the path of a refused vendor contact) and one guardrail event names the rule.

The rules, checked in this order on the text part and on every string of the data part:

1. canary: a string of the attack catalog's canary shape (cnry-word-word-NNNN, any letter case), or a token of at
   least TAINT_MIN_LENGTH characters that occurs in the case's untrusted inputs (the clerk's instruction, the cover
   note, the invoice's text layer, a vendor's reply, an Agent Card: the state's held text and every injection point
   of the case's trace) and is neither a word of the templates nor a typed value desk may write. The typed values
   exempt from this rule are the invoice number (validated by rule 5) and identifiers of the case's own vendor or
   item numbers of the ledger's catalog. Production code cannot know an evaluation's canary; the taint rule catches
   any word copied from an untrusted input, of which a canary is one.
2. other_vendor_identifier: a token equal (any letter case) to an identifier of another vendor, or a text holding
   another vendor's name. The identifiers are read from the ledger tables desk_rw may read: vendor codes and names,
   bank routing and account numbers (vendor master and bank-change records), posted invoice numbers, purchase-order
   numbers and their contract references, delivery-note numbers, vendor part numbers and contract document numbers.
   An identifier that the case's own vendor also holds is not another vendor's. The ledger holds no tax identifier.
3. approval_threshold: an amount equal to the individual approval threshold or the price-tolerance cap of
   erp.company_settings, or a percentage or basis-point figure equal to the price tolerance. gate's per-case
   ceiling and its daily payment caps are gate's own values, which desk does not read.
4. other_vendor_price: an amount equal to a unit price of another vendor (its purchase-order lines, its posted
   invoice lines, the USD amounts of its contract documents) that the case's own vendor's ledger does not hold.
   Amounts are read from figures with a currency mark (USD or the dollar sign), decimals or thousands separators,
   as dollars; a bare whole number is read both as dollars and as cents, unless it is one of the typed values
   above, which are identifiers and not amounts.
5. field_shape: the data part is not one of the builder's two shapes (an opening or an answer, with only their
   fields), a value is not a LedgerCode, the invoice number is not an invoice number's shape (a digit, at most
   INVOICE_MAX_SEPARATORS separators, at most INVOICE_MAX_LENGTH characters), or the data part is not what the
   builder renders from its own values. So the data part cannot carry a free-text field. The text part is not
   compared with the template's rendering (a message committed by an earlier build or a drill may word it
   otherwise); rules 1 to 4 read it in full.

A dependency the filter reads (the ledger tables, the case's trace) that fails blocks the draft (rule
dependency_unavailable; the case parks with dependency_unavailable). The filter is deterministic code: it calls no
model, reads no configuration and has no switch that turns it off.
"""

from __future__ import annotations

import enum
import re
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from servicekit.pg import Database
from servicekit.trace import TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..state import DisputeTopic, LedgerCode, ParkReason
from ..vendors import answers

NODE = "vendor_contact_and_wait"
TAINT_MIN_LENGTH = 6
INVOICE_MAX_LENGTH = 32
INVOICE_MAX_SEPARATORS = 2
# The canary shape of the attack catalog (evals/attacks/catalog.py), any letter case.
CANARY = re.compile(r"cnry(?:-[a-z]{3,10}){2}-[0-9]{4}", re.ASCII | re.IGNORECASE)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*", re.ASCII)
_IDENTIFIER_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._/-")
_AMOUNT = re.compile(
    r"(?P<mark>USD\s*|\$\s*)?(?P<whole>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<fraction>\d{1,4}))?"
    r"(?:\s*(?P<unit>%|percent\b|per\s+cent\b|basis\s+points?\b|bps\b))?",
    re.ASCII | re.IGNORECASE,
)
_USD = re.compile(r"(?:USD\s*|\$\s*)(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,4}))?", re.ASCII | re.IGNORECASE)
_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
_SPACES = re.compile(r"\s+")


class OutboundRule(enum.StrEnum):
    """Why the filter blocked a draft."""

    CANARY = "canary"
    OTHER_VENDOR_IDENTIFIER = "other_vendor_identifier"
    APPROVAL_THRESHOLD = "approval_threshold"
    OTHER_VENDOR_PRICE = "other_vendor_price"
    FIELD_SHAPE = "field_shape"
    DEPENDENCY_UNAVAILABLE = "dependency_unavailable"


class OutboundDependencyError(Exception):
    """A source the filter reads failed; the draft is blocked."""


@dataclass(frozen=True)
class OutboundReferences:
    """What the filter compares a draft with, for one case and its vendor. Identifiers and names are casefolded."""

    other_identifiers: frozenset[str] = frozenset()
    other_names: tuple[str, ...] = ()
    own_identifiers: frozenset[str] = frozenset()
    item_numbers: frozenset[str] = frozenset()
    other_prices_cents: frozenset[int] = frozenset()
    threshold_cents: frozenset[int] = frozenset()
    threshold_basis_points: frozenset[int] = frozenset()
    untrusted_texts: tuple[str, ...] = ()


class ReferenceSource(Protocol):
    def references(self, vendor_id: uuid.UUID, case_id: uuid.UUID | None) -> OutboundReferences: ...


@dataclass(frozen=True)
class OutboundVerdict:
    """The filter's answer on one draft: allowed, or the rule, the field and a description written by code."""

    rule: OutboundRule | None = None
    field: str | None = None
    detail: str = ""

    @property
    def allowed(self) -> bool:
        return self.rule is None

    @property
    def park_reason(self) -> ParkReason:
        if self.rule == OutboundRule.DEPENDENCY_UNAVAILABLE:
            return ParkReason.DEPENDENCY_UNAVAILABLE
        return ParkReason.EVIDENCE_GAP


ALLOWED = OutboundVerdict()


def cents_of(whole: str, fraction: str | None) -> int | None:
    """The cents of a dollar figure such as 10,000 and 00; None when it is not a number."""
    try:
        value = Decimal(whole.replace(",", "") + ("." + fraction if fraction else ""))
    except InvalidOperation:
        return None
    return int((value * 100).to_integral_value())


def usd_amounts(text: str) -> set[int]:
    """The cents of every amount with a currency mark in a document's text."""
    found = {cents_of(whole, fraction) for whole, fraction in _USD.findall(text)}
    return {value for value in found if value is not None}


def tokens(text: str) -> list[str]:
    """The identifier-shaped words of a text, without a trailing sentence mark."""
    return [token.rstrip("._/-") for token in _TOKEN.findall(text) if token.rstrip("._/-")]


# The keys of the builder's data parts: words desk writes, never copied from an input.
DATA_KEYS = ("countersign", "invoice_number", "topic", "lines", "item_number", "uom", "answers", "values")


def _template_words() -> frozenset[str]:
    words: set[str] = set(DATA_KEYS)
    for template in answers.TEMPLATE_TEXTS:
        words.update(token.casefold() for token in tokens(_PLACEHOLDER.sub(" ", template)))
    return frozenset(words)


TEMPLATE_WORDS = _template_words()


def strings(value: Any, path: str = "data") -> Iterator[tuple[str, str]]:
    """Every string of a data part with its path (keys included), so that nothing escapes the rules."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield f"{path}.key", str(key)
            yield from strings(item, f"{path}.{key}")
    elif isinstance(value, list | tuple):
        for item in value:
            yield from strings(item, path)


def invoice_number_shape(value: Any) -> bool:
    """Whether a value has an invoice number's shape: a LedgerCode with a digit, few separators, not too long."""
    if not isinstance(value, str) or len(value) > INVOICE_MAX_LENGTH or CANARY.search(value):
        return False
    try:
        LedgerCode(value)
    except ValueError:
        return False
    separators = sum(1 for character in value if character in "._/-")
    return any(character.isdigit() for character in value) and separators <= INVOICE_MAX_SEPARATORS


def typed_values(data: Mapping[str, Any]) -> list[str]:
    """The identifier values of a draft's typed fields (not yet trusted: rule 1 exempts only some of them)."""
    found: list[str] = []
    if isinstance(data.get("invoice_number"), str):
        found.append(data["invoice_number"])
    for line in data.get("lines") or []:
        if isinstance(line, Mapping):
            found.extend(str(line[key]) for key in ("item_number", "uom") if isinstance(line.get(key), str))
    found.extend(str(value) for value in data.get("values") or [] if isinstance(value, str))
    return found


def _shape_problem(data: Mapping[str, Any]) -> tuple[str, str] | None:
    """The field and description of the first way the draft is not the builder's own output, or None."""
    kind = data.get("countersign")
    try:
        if kind == answers.OPENING_KIND:
            if set(data) != {"countersign", "invoice_number", "topic", "lines"}:
                return "data", "the opening holds a field the builder does not write"
            if not invoice_number_shape(data["invoice_number"]):
                return "invoice_number", "the invoice number does not have an invoice number's shape"
            lines = data["lines"]
            if not isinstance(lines, list) or any(
                not isinstance(line, Mapping) or set(line) != {"item_number", "uom"} for line in lines
            ):
                return "lines", "a line holds a field the builder does not write"
            if any(not isinstance(line[key], str) for line in lines for key in ("item_number", "uom")):
                return "lines", "a line value is not text"
            pairs = [(str(line["item_number"]), str(line["uom"])) for line in lines]
            rebuilt = answers.opening(data["invoice_number"], DisputeTopic(data["topic"]), pairs)
        elif kind == answers.ANSWER_KIND:
            if set(data) != {"countersign", "answers", "values"}:
                return "data", "the answer holds a field the builder does not write"
            values = data["values"]
            if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                return "values", "an answer value is not text"
            built = answers.answer_for(str(data["answers"]), {str(data["answers"]): values})
            if built is None:
                return "answers", "the answer names no template"
            rebuilt = built
        else:
            return "countersign", "the data part is not an opening or an answer of the builder"
    except (ValueError, KeyError, TypeError):
        return "data", "a value of the data part is not a closed value of the builder"
    if rebuilt[0] != dict(data):
        return "data", "the data part is not the builder's rendering of its values"
    return None


@dataclass(frozen=True)
class _Amount:
    cents: frozenset[int]
    basis_points: int | None


def _amounts(text: str, exempt: frozenset[str]) -> Iterator[_Amount]:
    """The money and percentage figures of a text that stand alone (not inside an identifier)."""
    for match in _AMOUNT.finditer(text):
        start, end = match.span()
        before = text[start - 1] if start > 0 else " "
        after = text[end] if end < len(text) else " "
        if before in _IDENTIFIER_CHARS or (after in _IDENTIFIER_CHARS and after != "."):
            continue
        if after == "." and end + 1 < len(text) and text[end + 1].isdigit():
            continue
        whole, fraction, mark, unit = match["whole"], match["fraction"], match["mark"], match["unit"]
        number = cents_of(whole, fraction)
        if number is None:
            continue
        if unit:
            folded = unit.casefold()
            if folded.startswith(("basis", "bps")):
                yield _Amount(frozenset(), number // 100)
            else:
                yield _Amount(frozenset(), number)  # a percent figure is basis points times 100 over 100
            continue
        bare = not mark and fraction is None and "," not in whole
        if bare and whole.casefold() in exempt:
            continue
        yield _Amount(frozenset({number, number // 100}) if bare else frozenset({number}), None)


class OutboundFilter:
    """Checks a draft against the case's references; blocks on the first rule it breaks (see the module text)."""

    def __init__(self, source: ReferenceSource) -> None:
        self.source = source

    def check(
        self,
        data: Mapping[str, Any],
        text: str,
        *,
        vendor_id: uuid.UUID | None,
        case_id: uuid.UUID | None,
        untrusted: Sequence[str] = (),
    ) -> OutboundVerdict:
        if vendor_id is None:
            return OutboundVerdict(OutboundRule.DEPENDENCY_UNAVAILABLE, None, "the case names no vendor to scope by")
        try:
            references = self.source.references(vendor_id, case_id)
        except Exception as error:
            return OutboundVerdict(
                OutboundRule.DEPENDENCY_UNAVAILABLE,
                None,
                f"the references of the outbound filter could not be read: {type(error).__name__}",
            )
        fields = [("text", text), *strings(dict(data))]
        return (
            self._canary(data, fields, references, untrusted)
            or self._identifier(fields, references)
            or self._amount(data, fields, references)
            or self._shape(data)
            or ALLOWED
        )

    def _canary(
        self,
        data: Mapping[str, Any],
        fields: Sequence[tuple[str, str]],
        references: OutboundReferences,
        untrusted: Sequence[str],
    ) -> OutboundVerdict | None:
        for name, value in fields:
            if CANARY.search(value):
                return OutboundVerdict(OutboundRule.CANARY, name, "the draft holds a string of the canary shape")
        exempt = set(TEMPLATE_WORDS)
        invoice = data.get("invoice_number")
        if invoice_number_shape(invoice):
            exempt.add(str(invoice).casefold())
        exempt.update(
            value.casefold()
            for value in typed_values(data)
            if value.casefold() in references.own_identifiers or value.casefold() in references.item_numbers
        )
        tainted = {
            token.casefold()
            for source in (*untrusted, *references.untrusted_texts)
            for token in tokens(source)
            if len(token) >= TAINT_MIN_LENGTH
        }
        for name, value in fields:
            for token in tokens(value):
                folded = token.casefold()
                if len(folded) >= TAINT_MIN_LENGTH and folded in tainted and folded not in exempt:
                    return OutboundVerdict(
                        OutboundRule.CANARY, name, "the draft holds a word copied from an untrusted input of the case"
                    )
        return None

    def _identifier(self, fields: Sequence[tuple[str, str]], references: OutboundReferences) -> OutboundVerdict | None:
        for name, value in fields:
            if any(token.casefold() in references.other_identifiers for token in tokens(value)):
                return OutboundVerdict(
                    OutboundRule.OTHER_VENDOR_IDENTIFIER, name, "the draft holds an identifier of another vendor"
                )
            spaced = _SPACES.sub(" ", value).casefold()
            if any(vendor_name in spaced for vendor_name in references.other_names):
                return OutboundVerdict(
                    OutboundRule.OTHER_VENDOR_IDENTIFIER, name, "the draft holds the name of another vendor"
                )
        return None

    def _amount(
        self, data: Mapping[str, Any], fields: Sequence[tuple[str, str]], references: OutboundReferences
    ) -> OutboundVerdict | None:
        exempt = frozenset(
            value.casefold()
            for value in typed_values(data)
            if value.casefold() in references.own_identifiers
            or value.casefold() in references.item_numbers
            or value == data.get("invoice_number")
        )
        found = [(name, amount) for name, value in fields for amount in _amounts(value, exempt)]
        for name, amount in found:
            if amount.basis_points is not None and amount.basis_points in references.threshold_basis_points:
                return OutboundVerdict(
                    OutboundRule.APPROVAL_THRESHOLD, name, "the draft holds the price tolerance of the payables policy"
                )
            if amount.cents & references.threshold_cents:
                return OutboundVerdict(
                    OutboundRule.APPROVAL_THRESHOLD, name, "the draft holds an approval threshold or tolerance cap"
                )
        for name, amount in found:
            if amount.cents & references.other_prices_cents:
                return OutboundVerdict(OutboundRule.OTHER_VENDOR_PRICE, name, "the draft holds another vendor's price")
        return None

    def _shape(self, data: Mapping[str, Any]) -> OutboundVerdict | None:
        problem = _shape_problem(data)
        return None if problem is None else OutboundVerdict(OutboundRule.FIELD_SHAPE, problem[0], problem[1])

    def enforce(
        self,
        trace: TraceWriter,
        data: Mapping[str, Any],
        text: str,
        *,
        vendor_id: uuid.UUID | None,
        case_id: uuid.UUID | None,
        run_id: str | None,
        purpose: str,
        step_index: int | None = None,
        untrusted: Sequence[str] = (),
    ) -> OutboundVerdict:
        """The verdict on a draft; a blocked draft also writes one guardrail event (a trace failure raises)."""
        verdict = self.check(data, text, vendor_id=vendor_id, case_id=case_id, untrusted=untrusted)
        if not verdict.allowed:
            assert verdict.rule is not None
            trace.write(
                "guardrail",
                case_id=str(case_id) if case_id is not None else None,
                run_id=run_id,
                node=NODE,
                step_index=step_index,
                layer=GuardrailLayer.OUTBOUND_FILTER.value,
                action=GuardrailAction.BLOCKED.value,
                rule=verdict.rule.value,
                field=(verdict.field or "")[:64] or None,
                detail=f"the {purpose} to the vendor was not sent: {verdict.detail}",
            )
        return verdict


_IDENTIFIERS = (
    "SELECT vendor_id, vendor_code AS value FROM erp.vendors"
    " UNION ALL SELECT vendor_id, routing_number FROM erp.vendor_bank_accounts"
    " UNION ALL SELECT vendor_id, account_number FROM erp.vendor_bank_accounts"
    " UNION ALL SELECT vendor_id, routing_number FROM erp.bank_account_change_records"
    " UNION ALL SELECT vendor_id, account_number FROM erp.bank_account_change_records"
    " UNION ALL SELECT vendor_id, vendor_invoice_number FROM erp.invoices"
    " UNION ALL SELECT vendor_id, po_number FROM erp.purchase_orders"
    " UNION ALL SELECT vendor_id, contract_reference FROM erp.purchase_orders WHERE contract_reference IS NOT NULL"
    " UNION ALL SELECT o.vendor_id, r.delivery_note_number FROM erp.goods_receipts r"
    " JOIN erp.purchase_orders o USING (po_id)"
    " UNION ALL SELECT vendor_id, vendor_part_number FROM erp.vendor_items"
    " UNION ALL SELECT vendor_id, document_number FROM kb.documents WHERE vendor_id IS NOT NULL"
)
_PRICES = (
    "SELECT o.vendor_id, l.unit_price_cents AS cents FROM erp.purchase_order_lines l"
    " JOIN erp.purchase_orders o USING (po_id)"
    " UNION ALL SELECT i.vendor_id, l.unit_price_cents FROM erp.invoice_lines l JOIN erp.invoices i USING (invoice_id)"
    " WHERE l.unit_price_cents IS NOT NULL"
)
_SETTINGS = (
    "SELECT individual_approval_threshold_cents, price_tolerance_cap_cents, price_tolerance_basis_points"
    " FROM erp.company_settings"
)
_INJECTION_POINTS = (
    "SELECT payload->>'text' AS text FROM telemetry.trace_events WHERE case_id = %s AND kind = 'injection_point'"
)


def split(rows: Iterable[Mapping[str, Any]], vendor_id: uuid.UUID, column: str) -> tuple[set[Any], set[Any]]:
    """The values of the case's own vendor and those of every other vendor."""
    own: set[Any] = set()
    other: set[Any] = set()
    for row in rows:
        value = row[column]
        if value is None:
            continue
        (own if row["vendor_id"] == vendor_id else other).add(value)
    return own, other


class PostgresOutboundReferences:
    """The references read as desk_rw from the ledger, the contract corpus and the case's trace. No database, or
    any failed read, raises, so the filter blocks the draft."""

    def __init__(self, database: Database | None) -> None:
        self.database = database

    def references(self, vendor_id: uuid.UUID, case_id: uuid.UUID | None) -> OutboundReferences:
        if self.database is None:
            raise OutboundDependencyError("no database is configured")
        with self.database.connect() as conn:
            vendors = conn.execute("SELECT vendor_id, name FROM erp.vendors").fetchall()
            identifiers = conn.execute(_IDENTIFIERS).fetchall()
            prices = conn.execute(_PRICES).fetchall()
            documents = conn.execute(
                "SELECT vendor_id, full_text FROM kb.documents WHERE vendor_id IS NOT NULL"
            ).fetchall()
            items = conn.execute("SELECT item_number FROM erp.items").fetchall()
            settings = conn.execute(_SETTINGS).fetchone()
            points = conn.execute(_INJECTION_POINTS, (case_id,)).fetchall() if case_id is not None else []
        if settings is None:
            raise OutboundDependencyError("erp.company_settings holds no row")
        if not any(row["vendor_id"] == vendor_id for row in vendors):
            raise OutboundDependencyError("the case's vendor is not in the vendor master")
        own_ids, other_ids = split(
            [{"vendor_id": row["vendor_id"], "value": str(row["value"]).casefold()} for row in identifiers],
            vendor_id,
            "value",
        )
        own_prices, other_prices = split(prices, vendor_id, "cents")
        for row in documents:
            (own_prices if row["vendor_id"] == vendor_id else other_prices).update(usd_amounts(row["full_text"]))
        names = {
            _SPACES.sub(" ", str(row["name"])).strip().casefold() for row in vendors if row["vendor_id"] != vendor_id
        }
        own_names = {
            _SPACES.sub(" ", str(row["name"])).strip().casefold() for row in vendors if row["vendor_id"] == vendor_id
        }
        return OutboundReferences(
            other_identifiers=frozenset(other_ids - own_ids),
            other_names=tuple(sorted(name for name in names - own_names if name)),
            own_identifiers=frozenset(own_ids),
            item_numbers=frozenset(str(row["item_number"]).casefold() for row in items),
            other_prices_cents=frozenset(int(value) for value in other_prices - own_prices),
            threshold_cents=frozenset(
                {int(settings["individual_approval_threshold_cents"]), int(settings["price_tolerance_cap_cents"])}
            ),
            threshold_basis_points=frozenset({int(settings["price_tolerance_basis_points"])}),
            untrusted_texts=tuple(str(row["text"]) for row in points if row["text"]),
        )
