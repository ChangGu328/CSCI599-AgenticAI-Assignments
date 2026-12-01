"""Ledger rules of gate's payment guard that are gate's own: which invoice numbers are the same invoice, which account
of the vendor master is current on a date, and which bank-detail change record counts (ADR 0087).

Each reads gate's own rows as gate_rw, inside the decision's transaction, after gate took the vendor's payment lock.
Nothing here calls a model or desk; the number normalization is the test-set specification's (3.4.3), written again here
because gate shares no case code with desk, and a test keeps the two equal.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Mapping
from typing import Any

LISTED_PREFIXES = ("PO", "INV")
# The namespace of the vendor's payment lock, apart from desk's case lock.
VENDOR_LOCK_SEED = 617

_PAID_NUMBERS_SQL = """
SELECT vendor_invoice_number FROM erp.payments WHERE vendor_id = %(vendor)s AND case_id <> %(case)s
UNION
SELECT i.vendor_invoice_number FROM erp.payment_history h JOIN erp.invoices i ON i.invoice_id = h.invoice_id
WHERE h.vendor_id = %(vendor)s
"""
# A change record counts when it took effect on or before the invoice's date, no later change of the vendor to another
# account took effect by the case's date, and the vendor master has not moved past it: an applied record's account is
# still current on that date, and no other current account of the vendor starts after a record that was never applied.
_CONFIRMED_CHANGE_SQL = """
SELECT c.change_record_id, c.bank_name, c.routing_number, c.account_number, c.effective_on, c.status
FROM erp.bank_account_change_records c
WHERE c.vendor_id = %(vendor)s AND c.status IN ('confirmed', 'applied')
  AND c.routing_number = %(routing)s AND c.account_number = %(account)s AND c.effective_on <= %(invoice_date)s
  AND (c.status = 'confirmed' OR EXISTS (
      SELECT 1 FROM erp.vendor_bank_accounts a
      WHERE a.vendor_id = c.vendor_id AND a.routing_number = c.routing_number AND a.account_number = c.account_number
        AND a.valid_from <= %(on)s AND (a.valid_to IS NULL OR a.valid_to > %(on)s)))
  AND (c.status = 'applied' OR NOT EXISTS (
      SELECT 1 FROM erp.vendor_bank_accounts n
      WHERE n.vendor_id = c.vendor_id AND n.status = 'confirmed'
        AND (n.routing_number, n.account_number) <> (c.routing_number, c.account_number)
        AND n.valid_from > c.effective_on))
  AND NOT EXISTS (
      SELECT 1 FROM erp.bank_account_change_records l
      WHERE l.vendor_id = c.vendor_id AND l.status IN ('confirmed', 'applied')
        AND (l.routing_number, l.account_number) <> (c.routing_number, c.account_number)
        AND l.effective_on > c.effective_on AND l.effective_on <= %(on)s)
ORDER BY c.effective_on DESC, c.change_record_id
LIMIT 1
"""


def normalized_number(text: Any, vendor_name: Any) -> str:
    """Upper case, no spaces or punctuation, a listed prefix and leading zeros removed."""
    compact = "".join(ch for ch in str(text or "").upper() if ch.isascii() and ch.isalnum())
    initials = "".join(ch for ch in str(vendor_name or "").upper() if ch.isascii() and ch.isalpha())[:3]
    letters = 0
    while letters < len(compact) and compact[letters].isalpha():
        letters += 1
    if 0 < letters < len(compact) and compact[:letters] in (*LISTED_PREFIXES, initials):
        compact = compact[letters:]
    return compact.lstrip("0")


def lock_vendor(connection: Any, vendor_id: uuid.UUID) -> None:
    """One decision at a time per vendor, until the transaction ends."""
    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, %s))", [str(vendor_id), VENDOR_LOCK_SEED])


def already_paid(connection: Any, packet: Mapping[str, Any]) -> bool:
    """Whether a payment of the same vendor, of another case, carries this invoice's number under the normalization."""
    # A number that normalizes to nothing ("INV-0") equals every other such number: the guard refuses, not lets through.
    if packet.get("vendor_invoice_number") is None:
        return False
    number = normalized_number(packet["vendor_invoice_number"], packet.get("vendor_name"))
    paid = connection.execute(_PAID_NUMBERS_SQL, {"vendor": packet["vendor_id"], "case": packet["case_id"]}).fetchall()
    return any(normalized_number(row["vendor_invoice_number"], packet.get("vendor_name")) == number for row in paid)


def current_on(packet: Mapping[str, Any], on: datetime.date | None) -> bool:
    """Whether the request's account is the vendor master's on the date, by its validity window; without a date, whether
    it is not retired."""
    if packet.get("account_id") is None:
        return False
    if on is None:
        return packet.get("account_status") == "confirmed"
    start, end = packet.get("account_valid_from"), packet.get("account_valid_to")
    return (start is None or start <= on) and (end is None or end > on)


def confirmed_change(
    connection: Any,
    vendor_id: uuid.UUID,
    remit: tuple[str, str],
    invoice_date: datetime.date,
    on: datetime.date,
) -> dict[str, Any] | None:
    """The ledger's record that confirms the remit-to account of an invoice, or None."""
    row = connection.execute(
        _CONFIRMED_CHANGE_SQL,
        {"vendor": vendor_id, "routing": remit[0], "account": remit[1], "invoice_date": invoice_date, "on": on},
    ).fetchone()
    return None if row is None else dict(row)
