"""Amount cap of the map fixture whose cited range starts after it ends."""

MAX_AMOUNT_CENTS = 500_000


def enforce_amount_cap(amount_cents: int) -> bool:
    """Return True when the amount lies inside the cap."""
    return 0 < amount_cents <= MAX_AMOUNT_CENTS
