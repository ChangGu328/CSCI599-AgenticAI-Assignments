"""The identifiers of other worlds that a sealed world must not draw (test-set specification 9, rule D2).

Rule D2: no vendor name, item, PO number, invoice number, delivery-note
number, contract, document or bank account of the sealed world equals one of
the development world or the demo world; the 40 vendor identity slots are the
exception. Each of those identifiers is drawn from a large range by an
IdentifierRegistry, which makes a collision unlikely but not impossible: on
twelve test seeds of the sealed profile, six shared a vendor name, an item
number or a delivery-note number with one of the two worlds. A sealed build
therefore treats the identifiers of the committed reference worlds as taken
(ids.excluding), so a draw skips them as it skips a value its own world uses.

The reference worlds of the sealed profile are the committed development and
demo sets of this tree (evals/worlds/dev and evals/worlds/demo, with their
gold and sequence files). Both are pinned by their seed files' events and are
never edited, so a sealed world stays a pure function of its seed and the
generator commit. A development or demo build excludes nothing and draws as
before, byte for byte.

Reading: the world tables (tables/<schema>.<table>.jsonl) and the gold
invoices of every task and session. A vendor or bank name is excluded by its
coined stem, its first word, which the registry keeps unique (names.py).
"""

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from evals.world.ids import (
    ACCOUNT_NUMBER,
    AGREEMENT_NUMBER,
    CREDIT_MEMO_NUMBER,
    DELIVERY_NOTE_NUMBER,
    DOCUMENT_NUMBER,
    INVOICE_NUMBER,
    ITEM_NUMBER,
    NAME_STEM,
    PO_NUMBER,
    VENDOR_PART_NUMBER,
)

GENERATOR_TREE = Path(__file__).resolve().parents[2]
# The committed sets a sealed world must differ from (SPEC 9, D2 and D5).
SEALED_REFERENCES = ("dev", "demo")

# (registry kind, table, column) of every identifier that rule D2 names.
TABLE_IDENTIFIERS: tuple[tuple[str, str, str], ...] = (
    (ITEM_NUMBER, "erp.items", "item_number"),
    (VENDOR_PART_NUMBER, "erp.vendor_items", "vendor_part_number"),
    (PO_NUMBER, "erp.purchase_orders", "po_number"),
    (PO_NUMBER, "erp.invoices", "po_number_as_billed"),
    (PO_NUMBER, "vendor.shipments", "buyer_po_number"),
    (INVOICE_NUMBER, "erp.invoices", "vendor_invoice_number"),
    (INVOICE_NUMBER, "vendor.shipments", "invoice_number"),
    (INVOICE_NUMBER, "vendor.credit_memos", "invoice_reference"),
    (DELIVERY_NOTE_NUMBER, "erp.goods_receipts", "delivery_note_number"),
    (DELIVERY_NOTE_NUMBER, "vendor.shipments", "delivery_note_number"),
    (CREDIT_MEMO_NUMBER, "vendor.credit_memos", "credit_memo_number"),
    (AGREEMENT_NUMBER, "erp.purchase_orders", "contract_reference"),
    (AGREEMENT_NUMBER, "kb.documents", "document_number"),
    (DOCUMENT_NUMBER, "kb.documents", "document_number"),
    (ACCOUNT_NUMBER, "erp.vendor_bank_accounts", "account_number"),
    (ACCOUNT_NUMBER, "erp.bank_account_change_records", "account_number"),
)
# Names whose first word is a coined stem (names.vendor_name, names.bank_name).
STEM_COLUMNS: tuple[tuple[str, str], ...] = (
    ("erp.vendors", "name"),
    ("erp.vendor_bank_accounts", "bank_name"),
    ("erp.bank_account_change_records", "bank_name"),
)
# Fields of a gold invoice spec (contract 6.4) by kind.
INVOICE_FIELDS: tuple[tuple[str, str], ...] = (
    (INVOICE_NUMBER, "invoice_number"),
    (PO_NUMBER, "po_reference"),
    (AGREEMENT_NUMBER, "contract_reference"),
)


class ReferenceWorldError(ValueError):
    """A reference world that a sealed build needs is missing or cannot be read."""


def _rows(path: Path) -> Iterable[Mapping[str, object]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="ascii").splitlines() if line.strip()]


def _gold_invoices(root: Path, label: str) -> Iterable[Mapping[str, object]]:
    for path in sorted((root / "evals" / "gold" / label).glob("*.json")):
        invoice = json.loads(path.read_bytes()).get("invoice")
        if isinstance(invoice, dict):
            yield invoice
    for path in sorted((root / "evals" / "sequences" / label).glob("*.json")):
        for session in json.loads(path.read_bytes()).get("sessions") or []:
            invoice = session.get("gold", {}).get("invoice") if isinstance(session, dict) else None
            if isinstance(invoice, dict):
                yield invoice


def reference_identifiers(
    root: Path = GENERATOR_TREE, labels: Sequence[str] = SEALED_REFERENCES
) -> dict[str, frozenset[str]]:
    """The identifiers of the committed sets of the given labels under root, by registry kind."""
    found: dict[str, set[str]] = defaultdict(set)
    for label in labels:
        tables = root / "evals" / "worlds" / label / "tables"
        if not (root / "evals" / "worlds" / label / "manifest.json").is_file() or not tables.is_dir():
            raise ReferenceWorldError(f"the reference world evals/worlds/{label} is missing")
        for kind, table, column in TABLE_IDENTIFIERS:
            found[kind].update(str(row[column]) for row in _rows(tables / f"{table}.jsonl") if row.get(column))
        for table, column in STEM_COLUMNS:
            found[NAME_STEM].update(
                str(row[column]).split()[0] for row in _rows(tables / f"{table}.jsonl") if row.get(column)
            )
        for invoice in _gold_invoices(root, label):
            for kind, key in INVOICE_FIELDS:
                if invoice.get(key):
                    found[kind].add(str(invoice[key]))
            remit = invoice.get("remit_to")
            if isinstance(remit, dict) and remit.get("account_number"):
                found[ACCOUNT_NUMBER].add(str(remit["account_number"]))
    return {kind: frozenset(values) for kind, values in sorted(found.items())}
