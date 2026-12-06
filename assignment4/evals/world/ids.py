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
- A value of a small finite pool, such as an item description, is drawn
  totally: the owner walks every value of the pool in its own order
  (DrawOrder), drawn from its stream, and takes the first one that no other
  entity holds, so the draw fails only when the pool is exhausted.
- A draw that finds no unused value raises WorldDrawError, which the world
  build reports as a generation error of the seed.
- A sealed build runs inside excluding(), which makes every registry of the
  build treat the identifiers of the committed development and demo worlds
  as taken (rule D2; evals.world.exclusion). Other builds exclude nothing.
- Bank details use fixed, low-entropy formats that no real bank uses and that
  redaction can match: routing numbers are nine digits starting 99, account
  numbers twelve digits starting 8800.
"""

import re
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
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
    punctuation removed; the letters before the first digit removed when they
    are a prefix it lists (PO, INV and the supplier's initials); leading zeros
    removed. "PO-0482913", "po 482913" and "482913" are one number. Every
    invoice and purchase-order number of a world carries one of those prefixes
    or none, so removing any letters before the first digit, as this does, is
    the policy's rule on every such number (tests/test_world_policy.py).
    """
    compact = _NOT_ALPHANUMERIC.sub("", text.upper())
    return _LEADING_LETTERS.sub("", compact).lstrip("0")


class WorldDrawError(Exception):
    """No unused value is left to draw: the world of this seed cannot be generated as it is drawn."""


class DrawOrder(Iterator[str]):
    """Every value of a finite pool in one owner's order, drawn lazily from the owner's stream.

    The order is a uniform random permutation of the pool, built by a partial
    Fisher-Yates shuffle as it is read: each value read costs one bounded draw
    from the stream, so an owner that takes a few values of a large pool draws
    little. IdentifierRegistry.draw_in_order reads it, skipping values that the
    world already uses, so its draw fails only when the whole pool is taken.
    """

    def __init__(self, pool: str, values: Iterable[str], stream: Stream) -> None:
        self.pool = pool
        self.path = stream.path
        self._values = list(values)
        if len(set(self._values)) != len(self._values):
            raise ValueError(f"{pool} list a value twice")
        self._stream = stream
        self._read = 0

    def __len__(self) -> int:
        """The number of values of the pool."""
        return len(self._values)

    def __next__(self) -> str:
        position = self._read
        if position == len(self._values):
            raise StopIteration
        chosen = position + self._stream.randbelow(len(self._values) - position)
        values = self._values
        values[position], values[chosen] = values[chosen], values[position]
        self._read = position + 1
        return values[position]


def _comparison_form(kind: str, value: str) -> str:
    return normalize_document_number(value) if kind in NORMALIZED_KINDS else value


# Identifiers of other worlds that a sealed world must not draw (SPEC 9 D2; exclusion.py), by kind, in comparison
# form. Empty unless a build runs inside excluding(): the development and demo worlds never set it.
_EXCLUDED: ContextVar[Mapping[str, frozenset[str]] | None] = ContextVar("excluded_identifiers", default=None)


@contextmanager
def excluding(identifiers: Mapping[str, Iterable[str]]) -> Iterator[None]:
    """Every IdentifierRegistry made inside the block treats the given values of each kind as taken."""
    token = _EXCLUDED.set(
        {kind: frozenset(_comparison_form(kind, value) for value in values) for kind, values in identifiers.items()}
    )
    try:
        yield
    finally:
        _EXCLUDED.reset(token)


class IdentifierRegistry:
    """Hands out identifiers that are unique within their kind in one world.

    A registry made inside ids.excluding() also refuses the identifiers of the
    other worlds it names, so a draw skips them as it skips a value this world
    already uses; outside it (every development and demo build) nothing is
    excluded and every draw is unchanged.
    """

    def __init__(self) -> None:
        self._used: dict[str, set[str]] = {}
        self._excluded = _EXCLUDED.get() or {}

    @staticmethod
    def _comparison_form(kind: str, value: str) -> str:
        return _comparison_form(kind, value)

    def is_used(self, kind: str, value: str) -> bool:
        """True when value, or a value equal to it after normalization, is taken or excluded."""
        form = self._comparison_form(kind, value)
        return form in self._used.get(kind, set()) or form in self._excluded.get(kind, frozenset())

    def claim(self, kind: str, value: str) -> str:
        """Reserve a given value, such as a number a demo constraint fixes."""
        if not value or not value.isascii():
            raise ValueError("an identifier must be non-empty ASCII text")
        if self.is_used(kind, value):
            raise ValueError(f"{kind} {value} is already used in this world")
        self._used.setdefault(kind, set()).add(self._comparison_form(kind, value))
        return value

    def draw(self, kind: str, stream: Stream, make: Callable[[Stream], str]) -> str:
        """Draw values from the stream until one is unused, then claim it.

        For identifiers from a range far larger than a world uses, such as an
        eight-digit number; a small pool is drawn with draw_in_order.
        """
        for _ in range(DRAW_ATTEMPTS):
            candidate = make(stream)
            if not self.is_used(kind, candidate):
                return self.claim(kind, candidate)
        raise WorldDrawError(f"no unused {kind} after {DRAW_ATTEMPTS} draws from {stream.path}")

    def draw_in_order(self, kind: str, order: DrawOrder) -> str:
        """Claim the next value of an owner's order that the world does not use yet.

        Total: a value already used is skipped, and WorldDrawError means that
        every value of the pool is taken (a value once used stays used).
        """
        for candidate in order:
            if not self.is_used(kind, candidate):
                return self.claim(kind, candidate)
        raise WorldDrawError(f"no unused {kind} is left: all {len(order)} of {order.pool} are taken ({order.path})")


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
