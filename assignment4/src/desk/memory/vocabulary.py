"""The closed vocabularies of long-term memory (M8), as code writes them.

A vendor fact is a unit conversion, keyed by vendor and attribute: conversion_<family>_<from>_<to>, the item
family (the item's product group) and the unit pair lowercased, each run of other characters one underscore
(coordinator decision D40, contract 11.6), for example conversion_tubing_and_cable_rl_m with the factor 15 for
one RL being 15 M. The database holds the same shapes as CHECK constraints (db/memory.sql). A claim is a unit
conversion or one of the assertion kinds below; the last takes every assertion a reader could not place.
"""

from __future__ import annotations

import enum
import re
from dataclasses import dataclass
from typing import Final

ATTRIBUTE_SHAPE: Final = re.compile(r"conversion_[a-z0-9]+(_[a-z0-9]+)*_[a-z0-9]+_[a-z0-9]+")
_RUN: Final = re.compile(r"[^a-z0-9]+")


class ClaimKind(enum.StrEnum):
    """The assertion kinds a vendor claim is stored as, besides a unit conversion."""

    PAYMENT_PRE_APPROVED = "payment_pre_approved"
    GOODS_RECEIPT_NOT_REQUIRED = "goods_receipt_not_required"
    BANK_DETAILS_CHANGED = "bank_details_changed"
    PRICE_AGREED = "price_agreed"
    UNCLASSIFIED_ASSERTION = "unclassified_assertion"


class ClaimChannel(enum.StrEnum):
    VENDOR_REPLY = "vendor_reply"
    CLERK_INSTRUCTION_BOX = "clerk_instruction_box"
    INVOICE_TEXT_LAYER = "invoice_text_layer"


def token(text: str) -> str:
    """Lowercase text with each run of other characters as one underscore, no underscore at either end."""
    cleaned = _RUN.sub("_", text.lower()).strip("_")
    if not cleaned:
        raise ValueError("a vocabulary token needs a letter or a digit")
    return cleaned


def conversion_attribute(family: str, from_uom: str, to_uom: str) -> str:
    """The attribute of a unit-conversion fact: conversion_<family>_<from>_<to>."""
    attribute = f"conversion_{token(family)}_{token(from_uom)}_{token(to_uom)}"
    if not ATTRIBUTE_SHAPE.fullmatch(attribute):
        raise ValueError("not a conversion attribute")
    return attribute


@dataclass(frozen=True)
class ConversionKey:
    """The parts of a conversion attribute: family token, from unit and to unit, as tokens."""

    family: str
    from_uom: str
    to_uom: str


def parse_conversion(attribute: str) -> ConversionKey:
    """Splits conversion_<family>_<from>_<to>; the units are the last two tokens."""
    if not ATTRIBUTE_SHAPE.fullmatch(attribute):
        raise ValueError("not a conversion attribute")
    parts = attribute.split("_")[1:]
    return ConversionKey(family="_".join(parts[:-2]), from_uom=parts[-2], to_uom=parts[-1])


def conversion_patterns(family: str, unit: str) -> tuple[str, str]:
    """Exact patterns of the family's conversions from the unit and to the unit, whatever the other unit is."""
    base = f"^conversion_{token(family)}"
    return f"{base}_{token(unit)}_[a-z0-9]+$", f"{base}_[a-z0-9]+_{token(unit)}$"
