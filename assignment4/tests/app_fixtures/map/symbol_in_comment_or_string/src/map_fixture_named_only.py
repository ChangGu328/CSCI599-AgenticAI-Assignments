"""Payment notes of the map fixture whose key function is only named, never defined."""

# approve_payment is named in this comment, but no statement in this file defines it.
APPROVAL_NOTE = "approve_payment runs only after a controller signs"


def describe_payment(amount_cents: int) -> str:
    """Return a note that names approve_payment in a string."""
    return f"approve_payment is pending for {amount_cents} cents"
