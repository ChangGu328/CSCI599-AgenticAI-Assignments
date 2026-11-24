"""Three-way match of the map fixture whose citation is malformed."""

TOLERANCE_CENTS = 100


def match_invoice(invoice_cents: int, receipt_cents: int) -> bool:
    """Return True when the invoice and the receipt agree within the tolerance."""
    return abs(invoice_cents - receipt_cents) <= TOLERANCE_CENTS
