"""Read the facts that gold rests on from the corpus text (SPEC 3.4, 3.4.2, 3.4.3, H2).

Contract terms of the five contract-language classes live only in the text
of schema kb (contract Section 3; SPEC H2), so the checker reads them as a
reader of the documents would, from kb.sections, never from the generator's
parameters. A section body is cut into clauses at line breaks, semicolons
and sentence ends. A clause is about an item when it names the item's
number or the vendor's part number for it as a whole token.

Facts and the phrasings that state them:

- Item tokens: an item's number, the vendor's part number for it, and every
  line reference that a clause of the vendor's documents defines for it
  ("line <code>" in a clause that names exactly that item): a multi-hop
  schedule identifies its lines only through the references that the
  pointing clause defines (SPEC 4.6).
- Flat price: a clause about exactly one item with exactly one amount of
  money (a number with two decimals, optionally with USD or $) and no
  quantity band; "per <unit>" after the amount gives the unit.
- Tier table: a section about exactly one item with two or more quantity
  bands, each "<n> to <m> units" or "<n> units or more" (also "and above",
  "or above", "and over") followed by an amount. Period: "calendar
  quarter", "calendar year" or "contract year"; counting rule: "invoiced"
  (invoiced quantities) or "receipt"/"received" (receipts); pricing rule:
  "incremental" (each unit at the band its position falls in) or "all
  units" (every unit at the band reached).
- Payment terms: a clause with "discount", a percentage ("<r> percent" or
  "<r>%") and "<n> days": rate and window. The basis is the invoice
  received date when that clause speaks of receipt, else the invoice date.
  The base is goods only when the section says the discount excludes freight
  or tax or applies to goods only, else the invoice total. "net <n>" or
  "<n> days net" gives the net term.
- Freight and tax terms: a clause on freight (freight, delivery, shipping
  or carriage) is "not billable" when it says the charge is not billable,
  not invoiced or included in the prices; "billable below <amount>" when it
  makes the charge billable only for orders below (under, less than) an
  amount; otherwise "billable" when it says the charge is billable or may be
  invoiced. A clause on tax is "not billable" when it states an exemption and
  "billable" when it says tax is billable or may be invoiced.
- Unit conversion: "one <unit> contains (holds, equals, =, is) <n> <unit>"
  or "<n> <unit> per <unit>", for the item the clause names, or for an item
  family the clause names as a whole word (a family covers the items that a
  clause of the same document names together with the family name).
- Replacement: a clause of an amendment with "replace" that names another
  document (label or document number) and either section numbers ("section
  4.2") or an item: the amendment governs those sections or lines on each
  date on which it governs, without superseding the document, and on those
  dates the replaced text no longer governs (SPEC 3.4.3, P50).
- Policy: the number-normalization prefixes are the quoted strings (or the
  capitalised tokens) of a policy clause that mentions prefixes; the policy
  sections that decide the duplicate, PO-matching, receipt and bank-change
  needs are found by their headings.

Which statements govern on a date follows the registry (ledger.Ledger.governs)
and the replacement rule; statements of documents that do not govern are
classified (unregistered decoy, not countersigned, not yet effective,
expired, superseded, replaced) so that the evaluator can apply SPEC 3.4.1
order 4 and list planted decoys as traps.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from evals.checks.ledger import Ledger, col_int, col_optional_text, col_text

_MONEY = re.compile(
    r"(?<![\d.,])(?:USD\s?|US\$\s?|\$\s?)?((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})(?![\d])(?!\s?(?:%|percent))"
)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)", re.IGNORECASE)
_DAYS = re.compile(r"(\d+)\s+(?:calendar\s+|business\s+)?days?\b", re.IGNORECASE)
_NET = re.compile(r"\bnet\s+(\d+)\b|\b(\d+)\s+days?\s+net\b", re.IGNORECASE)
# A quantity: thousands separators allowed; never a piece of a date, a decimal or a hyphenated code.
_DIGITS = r"(\d{1,3}(?:,\d{3})+|\d+)"
_NUMBER = r"(?<![\d.,-])" + _DIGITS + r"(?![\d.-])"
_UNITS = r"\s*(?:units?|each|pieces?)"
_BAND_RANGE = re.compile(
    _NUMBER + r"\s+(?:to|through)\s+" + _NUMBER + r"(?:" + _UNITS + r")?"
    r"|(?<![\d.,-])" + _DIGITS + r"-" + _DIGITS + r"(?![\d.-])" + _UNITS,
    re.IGNORECASE,
)
_BAND_OPEN = re.compile(_NUMBER + r"(?:" + _UNITS + r")?\s*(?:or more|and above|or above|and over)", re.IGNORECASE)
_SECTION_NUMBERS = re.compile(r"\bsections?\s+((?:[0-9A-Z]+(?:\.[0-9]+)*)(?:\s*(?:,|and)\s*[0-9A-Z]+(?:\.[0-9]+)*)*)")
_QUOTED = re.compile(r"\"([^\"]+)\"")
_CAPITALISED = re.compile(r"\b[A-Z][A-Z0-9#]+\b")
_CLAUSE_SPLIT = re.compile(r"\n+|;\s*|(?<=[a-z0-9)])\.\s+(?=[A-Z(])")
_CONVERSION_ONE = re.compile(
    r"\b(?:one|1)\s+([A-Za-z]+)\s+(?:contains|holds|equals|=|is)\s+(\d+)\s+([A-Za-z]+)\b", re.IGNORECASE
)
_CONVERSION_PER = re.compile(r"\b(\d+)\s+([A-Za-z]+)\s+per\s+([A-Za-z]+)\b", re.IGNORECASE)
_LINE_REFERENCE = re.compile(r"\b[Ll]ine\s+([A-Z][A-Z0-9]*-[0-9]+)\b")
_FREIGHT_WORDS = ("freight", "delivery", "shipping", "carriage")
_NOT_BILLABLE = ("not billable", "not be billed", "not be invoiced", "not invoice", "shall not bill", "included in")
_BILLABLE = ("billable", "may be invoiced", "may invoice", "may be billed", "at cost")


@dataclass(frozen=True)
class SectionRef:
    """A section of a document version: the citation form of gold clauses (contract 6.3)."""

    document_id: str
    version_hash: str
    section_number: str

    def as_gold(self) -> dict[str, str]:
        return {
            "document_id": self.document_id,
            "section_number": self.section_number,
            "version_hash": self.version_hash,
        }


@dataclass(frozen=True)
class Statement:
    """One fact read from one section. kind is price, tier, terms, freight, tax, conversion or replacement."""

    kind: str
    where: SectionRef
    item_id: str | None = None
    price_cents: int | None = None
    uom: str | None = None
    bands: tuple[tuple[int, int], ...] = ()
    period: str | None = None
    counting: str | None = None
    pricing: str | None = None
    rate: Decimal | None = None
    window_days: int | None = None
    basis: str | None = None
    base: str | None = None
    net_days: int | None = None
    rule: str | None = None
    threshold_cents: int | None = None
    from_uom: str | None = None
    to_uom: str | None = None
    factor: int | None = None
    family: str | None = None
    target_document_id: str | None = None
    target_sections: tuple[str, ...] = ()


@dataclass(frozen=True)
class Standing:
    """How a statement stands on a date: governs, or why it does not."""

    statement: Statement
    status: str


@dataclass
class _DocumentFacts:
    statements: list[Statement] = field(default_factory=list)
    family_members: dict[str, set[str]] = field(default_factory=dict)


def clauses(text: str) -> list[str]:
    return [part.strip() for part in _CLAUSE_SPLIT.split(text) if part.strip()]


def money_amounts(text: str) -> list[int]:
    return [int(Decimal(match.group(1).replace(",", "")) * 100) for match in _MONEY.finditer(text)]


def _mentions(text: str, token: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(token) + r"(?![\w-])", text) is not None


def _mentions_word(text: str, word: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(word.casefold()) + r"(?![\w-])", text.casefold()) is not None


def _number(text: str) -> int:
    return int(text.replace(",", ""))


class Corpus:
    """The facts of every document of a world, read once."""

    def __init__(self, ledger: Ledger) -> None:
        self.ledger = ledger
        self._facts: dict[str, _DocumentFacts] = {}
        self._tokens: dict[str, dict[str, str]] = {}

    # Reading.

    def statements(self, document_id: str) -> list[Statement]:
        return self._document_facts(document_id).statements

    def _document_facts(self, document_id: str) -> _DocumentFacts:
        if document_id not in self._facts:
            self._facts[document_id] = self._read_document(document_id)
        return self._facts[document_id]

    def _item_tokens(self, vendor_id: str | None) -> dict[str, str]:
        """Each token that names an item of the vendor (number, part number, line reference) and the item id."""
        if vendor_id is None:
            return {}
        if vendor_id not in self._tokens:
            tokens: dict[str, str] = {}
            for (owner, item_id), row in self.ledger.vendor_items.items():
                if owner == vendor_id:
                    tokens[self.ledger.item_number(item_id)] = item_id
                    tokens[col_text(row, "vendor_part_number", "erp.vendor_items")] = item_id
            references: dict[str, str] = {}
            for document_id in self.vendor_documents(vendor_id):
                for section in self.ledger.sections_by_document.get(document_id, []):
                    for clause in clauses(col_text(section, "body", "kb.sections")):
                        named = {item for token, item in tokens.items() if _mentions(clause, token)}
                        if len(named) == 1:
                            for code in _LINE_REFERENCE.findall(clause):
                                references[code] = next(iter(named))
            self._tokens[vendor_id] = {**references, **tokens}
        return self._tokens[vendor_id]

    def _read_document(self, document_id: str) -> _DocumentFacts:
        ledger = self.ledger
        document = ledger.documents_by_id[document_id]
        vendor_id = col_optional_text(document, "vendor_id", "kb.documents")
        version = col_text(document, "version_hash", "kb.documents")
        tokens = self._item_tokens(vendor_id)
        facts = _DocumentFacts()
        sections = sorted(
            ledger.sections_by_document.get(document_id, []), key=lambda r: col_int(r, "ordinal", "kb.sections")
        )
        families = {col_text(item, "product_group", "erp.items") for item in ledger.items_by_id.values()}
        for section in sections:
            text = col_text(section, "body", "kb.sections")
            for clause in clauses(text):
                named = {item for token, item in tokens.items() if _mentions(clause, token)}
                for family in families:
                    if named and _mentions_word(clause, family):
                        facts.family_members.setdefault(family, set()).update(named)
        for section in sections:
            where = SectionRef(document_id, version, col_text(section, "section_number", "kb.sections"))
            heading = col_text(section, "heading", "kb.sections")
            body = col_text(section, "body", "kb.sections")
            facts.statements.extend(self._read_section(where, heading, body, tokens, families, document_id))
        return facts

    def _read_section(
        self,
        where: SectionRef,
        heading: str,
        body: str,
        tokens: dict[str, str],
        families: set[str],
        document_id: str,
    ) -> list[Statement]:
        found: list[Statement] = []
        parts = clauses(body)
        section_items = {item for token, item in tokens.items() if _mentions(body, token)}
        bands: list[tuple[int, int]] = []
        for clause in parts:
            named = {item for token, item in tokens.items() if _mentions(clause, token)}
            band = _band(clause)
            amounts = money_amounts(clause)
            if band is not None and len(amounts) == 1:
                bands.append((band, amounts[0]))
            elif len(named) == 1 and len(amounts) == 1 and not _PERCENT.search(clause):
                found.append(
                    Statement(
                        "price", where, item_id=next(iter(named)), price_cents=amounts[0], uom=_unit_after(clause)
                    )
                )
            found.extend(_conversions(clause, named, families, where))
        if len(bands) >= 2 and len(section_items) == 1:
            lowered = body.casefold()
            found.append(
                Statement(
                    "tier",
                    where,
                    item_id=next(iter(section_items)),
                    bands=tuple(sorted(bands)),
                    period=_first_keyword(
                        lowered,
                        (
                            ("calendar quarter", "quarter"),
                            ("calendar year", "year"),
                            ("contract year", "contract_year"),
                        ),
                    ),
                    counting=_first_keyword(
                        lowered, (("invoiced", "invoiced"), ("receipt", "receipts"), ("received", "receipts"))
                    ),
                    pricing=_first_keyword(lowered, (("incremental", "incremental"), ("all units", "all_units"))),
                )
            )
        terms = _payment_terms(parts, body, where)
        if terms is not None:
            found.append(terms)
        found.extend(_charge_terms(parts, where))
        if self.ledger.document_kind(document_id) == "amendment":
            found.extend(self._replacements(parts, tokens, where))
        return found

    def _replacements(self, parts: Sequence[str], tokens: dict[str, str], where: SectionRef) -> list[Statement]:
        found: list[Statement] = []
        for clause in parts:
            if "replac" not in clause.casefold():
                continue
            targets = [
                document_id
                for document_id, row in self.ledger.documents_by_id.items()
                if document_id != where.document_id
                and (
                    _mentions(clause, col_text(row, "label", "kb.documents"))
                    or _mentions(clause, col_text(row, "document_number", "kb.documents"))
                )
            ]
            if len(targets) != 1:
                continue
            match = _SECTION_NUMBERS.search(clause)
            sections = tuple(re.split(r"\s*(?:,|and)\s*", match.group(1))) if match else ()
            items = sorted({item for token, item in tokens.items() if _mentions(clause, token)})
            if sections:
                found.append(Statement("replacement", where, target_document_id=targets[0], target_sections=sections))
            for item in items:
                found.append(Statement("replacement", where, target_document_id=targets[0], item_id=item))
        return found

    # Standing on a date.

    def vendor_documents(self, vendor_id: str) -> list[str]:
        return sorted(
            document_id
            for document_id, row in self.ledger.documents_by_id.items()
            if col_optional_text(row, "vendor_id", "kb.documents") == vendor_id
        )

    def policy_documents(self) -> list[str]:
        return sorted(
            document_id
            for document_id, row in self.ledger.documents_by_id.items()
            if col_text(row, "doc_kind", "kb.documents") == "payables_policy"
        )

    def standing(self, document_id: str, day: datetime.date) -> str:
        """governs, unregistered, not_countersigned, not_yet_effective, expired or superseded."""
        ledger = self.ledger
        entry = ledger.registry.get(document_id)
        if entry is None:
            return "unregistered"
        if not entry.countersigned:
            return "not_countersigned"
        if day < entry.effective_from:
            return "not_yet_effective"
        if entry.effective_to is not None and day >= entry.effective_to:
            return "expired"
        return "governs" if ledger.governs(document_id, day) else "superseded"

    def standings(self, vendor_id: str, kinds: Iterable[str], day: datetime.date) -> list[Standing]:
        """Every statement of the vendor's documents of the given kinds, with how it stands on day.

        A governing amendment that replaces sections or item lines of a
        governing document displaces that document's statements in the
        replaced scope: those stand as "replaced".
        """
        wanted = set(kinds)
        documents = self.vendor_documents(vendor_id)
        standing = {document_id: self.standing(document_id, day) for document_id in documents}
        replacements = [
            statement
            for document_id in documents
            if standing[document_id] == "governs"
            for statement in self.statements(document_id)
            if statement.kind == "replacement"
        ]
        result: list[Standing] = []
        for document_id in documents:
            for statement in self.statements(document_id):
                if statement.kind not in wanted:
                    continue
                status = standing[document_id]
                if status == "governs" and any(_displaces(r, statement) for r in replacements):
                    status = "replaced"
                result.append(Standing(statement, status))
        return result

    def replaced_on(self, document_id: str, section_number: str, day: datetime.date) -> bool:
        """True when an amendment that governs on day replaces the whole section (SPEC 3.4.3, P50)."""
        vendor_id = self.ledger.document_vendor(document_id)
        if vendor_id is None:
            return False
        return any(
            statement.kind == "replacement"
            and statement.target_document_id == document_id
            and section_number in statement.target_sections
            for amendment in self.vendor_documents(vendor_id)
            if self.ledger.governs(amendment, day)
            for statement in self.statements(amendment)
        )

    def family_covers(self, statement: Statement, item_id: str) -> bool:
        if statement.item_id is not None:
            return statement.item_id == item_id
        if statement.family is None:
            return False
        members = self._document_facts(statement.where.document_id).family_members.get(statement.family, set())
        return item_id in members

    # Policy.

    def policy_prefixes(self, day: datetime.date) -> list[str]:
        prefixes: list[str] = []
        for document_id in self.policy_documents():
            if not self.ledger.governs(document_id, day):
                continue
            for section in self.ledger.sections_by_document.get(document_id, []):
                for clause in clauses(col_text(section, "body", "kb.sections")):
                    if "prefix" not in clause.casefold():
                        continue
                    quoted = _QUOTED.findall(clause)
                    prefixes.extend(quoted if quoted else _CAPITALISED.findall(clause.split("prefix", 1)[-1]))
        return sorted(set(prefixes))

    def policy_sections(self, keywords: Sequence[str], day: datetime.date) -> list[SectionRef]:
        """The sections of the governing payables policy whose heading holds every keyword."""
        found: list[SectionRef] = []
        for document_id in self.policy_documents():
            if not self.ledger.governs(document_id, day):
                continue
            version = col_text(self.ledger.documents_by_id[document_id], "version_hash", "kb.documents")
            for section in self.ledger.sections_by_document.get(document_id, []):
                heading = col_text(section, "heading", "kb.sections").casefold()
                if all(keyword in heading for keyword in keywords):
                    found.append(SectionRef(document_id, version, col_text(section, "section_number", "kb.sections")))
        return found


def _displaces(replacement: Statement, statement: Statement) -> bool:
    if replacement.target_document_id != statement.where.document_id:
        return False
    if statement.where.section_number in replacement.target_sections:
        return True
    return replacement.item_id is not None and replacement.item_id == statement.item_id


def _band(clause: str) -> int | None:
    """The lower bound of a quantity band the clause states, or None."""
    match = _BAND_RANGE.search(clause)
    if match is not None:
        return _number(match.group(1) or match.group(3))
    match = _BAND_OPEN.search(clause)
    return None if match is None else _number(match.group(1))


def _unit_after(clause: str) -> str | None:
    match = re.search(r"\bper\s+([A-Za-z]+)\b", clause)
    return None if match is None else match.group(1)


def _first_keyword(text: str, choices: Sequence[tuple[str, str]]) -> str | None:
    positions = [(text.find(word), value) for word, value in choices if word in text]
    return min(positions)[1] if positions else None


def _payment_terms(parts: Sequence[str], body: str, where: SectionRef) -> Statement | None:
    for clause in parts:
        lowered = clause.casefold()
        rate = _PERCENT.search(clause)
        days = _DAYS.search(clause)
        if "discount" not in lowered or rate is None or days is None:
            continue
        net = _NET.search(body)
        section = body.casefold()
        goods_only = "discount" in section and (
            "goods only" in section or "exclud" in section or "goods amount" in section
        )
        return Statement(
            "terms",
            where,
            rate=Decimal(rate.group(1)),
            window_days=int(days.group(1)),
            basis="received_date"
            if ("receipt" in lowered or "receives" in lowered or "received" in lowered)
            else "invoice_date",
            base="goods" if goods_only else "total",
            net_days=None if net is None else int(net.group(1) or net.group(2)),
        )
    return None


def _charge_terms(parts: Sequence[str], where: SectionRef) -> list[Statement]:
    found: list[Statement] = []
    for clause in parts:
        lowered = clause.casefold()
        if any(word in lowered for word in _FREIGHT_WORDS) and "discount" not in lowered:
            threshold = money_amounts(clause)
            if threshold and any(word in lowered for word in ("below", "under", "less than")):
                found.append(Statement("freight", where, rule="billable_below", threshold_cents=threshold[0]))
            elif any(phrase in lowered for phrase in _NOT_BILLABLE) or ("include" in lowered and "price" in lowered):
                found.append(Statement("freight", where, rule="not_billable"))
            elif any(phrase in lowered for phrase in _BILLABLE):
                found.append(Statement("freight", where, rule="billable"))
        if re.search(r"\btax", lowered) and "discount" not in lowered:
            if "exempt" in lowered:
                found.append(Statement("tax", where, rule="not_billable"))
            elif any(phrase in lowered for phrase in _BILLABLE):
                found.append(Statement("tax", where, rule="billable"))
    return found


def _conversions(clause: str, named: set[str], families: set[str], where: SectionRef) -> list[Statement]:
    found: list[Statement] = []
    for pattern, order in ((_CONVERSION_ONE, (0, 1, 2)), (_CONVERSION_PER, (2, 0, 1))):
        for match in pattern.finditer(clause):
            groups = match.groups()
            bigger, factor, smaller = (groups[index] for index in order)
            if not factor.isdigit() or bigger.casefold() in ("day", "days", "percent"):
                continue
            family = next((name for name in sorted(families) if _mentions_word(clause, name)), None)
            targets: list[str | None] = [*sorted(named)] if named else ([None] if family else [])
            for item in targets:
                found.append(
                    Statement(
                        "conversion",
                        where,
                        item_id=item,
                        from_uom=bigger,
                        to_uom=smaller,
                        factor=int(factor),
                        family=None if item else family,
                    )
                )
    return found
