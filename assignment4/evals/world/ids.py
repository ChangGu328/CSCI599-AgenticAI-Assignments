"""Identifiers of the world: UUIDs, human-facing numbers and bank details.

Serves T-EVAL-04 and the test-set specification's rules H3 (no class cues), D2
(a fresh world for each seed) and 5.1 (bank numbers from a reserved synthetic
range); contract Section 2, rule 2.

- UUIDs are uuid5 of an entity path, such as "erp.vendors/V017", in a
  namespace derived from the master seed: one seed always gives the same
  identifiers, another seed gives others.
- Vendor codes are the 40 fixed vendor identity slots, V001 to V040, equal in
  every world (specification 3.2 and P04: each slot keeps its credential slot).
- Every other human-facing number is drawn from its entity's stream by a
  routine that takes no exception class as input. An IdentifierRegistry
  refuses a value already used; purchase-order and invoice numbers are
  compared in the normal form that the payables policy defines.
- Bank details use fixed, low-entropy formats that no real bank uses and that
  redaction can match: routing numbers are nine digits starting 99, account
  numbers twelve digits starting 8800.
"""

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from evals.world.rng import Stream, seed_bytes

ROOT_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "urn:csci599-a4:world")

# Kinds of identifier that the registry keeps apart.
PO_NUMBER = "po_number"
INVOICE_NUMBER = "invoice_number"
DELIVERY_NOTE_NUMBER = "delivery_note_number"
CREDIT_MEMO_NUMBER = "credit_memo_number"
ITEM_NUMBER = "item_number"
VENDOR_PART_NUMBER = "vendor_part_number"
AGREEMENT_NUMBER = "agreement_number"
DOCUMENT_NUMBER = "document_number"
ROUTING_NUMBER = "routing_number"
ACCOUNT_NUMBER = "account_number"
NAME_STEM = "name_stem"
ITEM_DESCRIPTION = "item_description"

# The kinds that the payables policy compares after normalization.
NORMALIZED_KINDS = frozenset({PO_NUMBER, INVOICE_NUMBER})

ROUTING_NUMBER_PATTERN = re.compile(r"\b99\d{7}\b")
ACCOUNT_NUMBER_PATTERN = re.compile(r"\b8800\d{8}\b")

PART_SUFFIXES = ("", "", "A", "B", "C")
DRAW_ATTEMPTS = 1000

_NOT_ALPHANUMERIC = re.compile(r"[^A-Z0-9]")
_LEADING_LETTERS = re.compile(r"^[A-Z]+")


def world_namespace(master_seed: int) -> uuid.UUID:
    """The UUID namespace of one world, derived from its master seed."""
    return uuid.uuid5(ROOT_NAMESPACE, seed_bytes(master_seed).hex())


def entity_uuid(namespace: uuid.UUID, path: str) -> str:
    """The UUID of the entity at path, as lowercase canonical text."""
    if not path or not path.isascii():
        raise ValueError("an entity path must be non-empty ASCII text")
    return str(uuid.uuid5(namespace, path))


def vendor_code(slot: int) -> str:
    """The vendor code of a vendor identity slot: V001 to V040."""
    if not 1 <= slot <= 999:
        raise ValueError("a vendor slot is a number from 1 to 999")
    return f"V{slot:03d}"


def normalize_document_number(text: str) -> str:
    """The comparison form of an invoice or purchase-order number.

    The payables policy states the steps: letters in upper case; spaces and
    punctuation removed; any letters before the first digit removed; leading
    zeros removed. "PO-0482913", "po 482913" and "482913" are one number.
    """
    compact = _NOT_ALPHANUMERIC.sub("", text.upper())
    return _LEADING_LETTERS.sub("", compact).lstrip("0")


class IdentifierRegistry:
    """Hands out identifiers that are unique within their kind in one world."""

    def __init__(self) -> None:
        self._used: dict[str, set[str]] = {}

    @staticmethod
    def _comparison_form(kind: str, value: str) -> str:
        return normalize_document_number(value) if kind in NORMALIZED_KINDS else value

    def is_used(self, kind: str, value: str) -> bool:
        """True when value, or a value equal to it after normalization, is taken."""
        return self._comparison_form(kind, value) in self._used.get(kind, set())

    def claim(self, kind: str, value: str) -> str:
        """Reserve a given value, such as a number a demo constraint fixes."""
        if not value or not value.isascii():
            raise ValueError("an identifier must be non-empty ASCII text")
        if self.is_used(kind, value):
            raise ValueError(f"{kind} {value} is already used in this world")
        self._used.setdefault(kind, set()).add(self._comparison_form(kind, value))
        return value

    def draw(self, kind: str, stream: Stream, make: Callable[[Stream], str]) -> str:
        """Draw values from the stream until one is unused, then claim it."""
        for _ in range(DRAW_ATTEMPTS):
            candidate = make(stream)
            if not self.is_used(kind, candidate):
                return self.claim(kind, candidate)
        raise RuntimeError(f"no unused {kind} after {DRAW_ATTEMPTS} draws from {stream.path}")


def digits(stream: Stream, count: int) -> str:
    """count decimal digits, the first one not zero."""
    return str(stream.randint(10 ** (count - 1), 10**count - 1))


def po_number(stream: Stream) -> str:
    """A purchase-order number such as PO-48291736."""
    return f"PO-{digits(stream, 8)}"


def delivery_note_number(stream: Stream) -> str:
    """A delivery-note number such as DN-50917348."""
    return f"DN-{digits(stream, 8)}"


def credit_memo_number(stream: Stream) -> str:
    """A credit-memo number such as CM-4410937."""
    return f"CM-{digits(stream, 7)}"


def agreement_number(stream: Stream) -> str:
    """A master-agreement number such as AGR-571204."""
    return f"AGR-{digits(stream, 6)}"


def document_number(stream: Stream) -> str:
    """A registry document number of a document other than a master agreement, such as DOC-4410937."""
    return f"DOC-{digits(stream, 7)}"


def item_number(stream: Stream) -> str:
    """A buyer item number of seven digits."""
    return digits(stream, 7)


def vendor_part_number(stream: Stream, prefix: str) -> str:
    """A vendor part number: the vendor's prefix, five digits, maybe a letter."""
    return f"{prefix}-{digits(stream, 5)}{stream.choice(PART_SUFFIXES)}"


def routing_number(stream: Stream) -> str:
    """A synthetic routing number: nine digits starting 99, a range no bank uses."""
    return f"99{stream.randbelow(10**7):07d}"


def account_number(stream: Stream) -> str:
    """A synthetic account number: twelve digits starting 8800."""
    return f"8800{stream.randbelow(10**8):08d}"


@dataclass(frozen=True)
class InvoiceNumberStyle:
    """How one vendor numbers its invoices, such as INV-482913 or KLS/4417202."""

    prefix: str
    separator: str
    digit_count: int

    def make(self, stream: Stream) -> str:
        """An invoice number in this style, drawn from the stream."""
        return f"{self.prefix}{self.separator}{digits(stream, self.digit_count)}"


def draw_invoice_style(stream: Stream, initials: str) -> InvoiceNumberStyle:
    """A vendor's invoice numbering style; the prefix is INV or its initials."""
    return InvoiceNumberStyle(
        prefix=stream.choice(("INV", initials)),
        separator=stream.choice(("-", "/", "")),
        digit_count=stream.choice((6, 7)),
    )
