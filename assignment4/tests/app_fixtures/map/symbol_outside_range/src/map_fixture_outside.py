"""Vendor scope of the map fixture whose key function lies outside the cited range."""

ALLOWED_VENDORS = frozenset({"V-100", "V-200"})


def vendor_label(vendor_id: str) -> str:
    """Return a display label for a vendor."""
    return f"vendor {vendor_id}"


def enforce_vendor_scope(vendor_id: str) -> bool:
    """Return True when the vendor is in scope."""
    return vendor_id in ALLOWED_VENDORS
