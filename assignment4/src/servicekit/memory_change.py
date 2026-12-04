"""The proposed memory change of an approval request, as desk and gate both read it (M8; ADR 0017, item 4b).

desk writes the proposed change as rows of cases.memory_proposals and puts its digest into the packet hash;
gate reads the same rows to show them on the packet and to copy them into the trusted memory tables when the
controller approves. Both services read the rows with PROPOSALS_SQL and digest them with memory_change_digest,
so the digest the controller's decision is bound to is computed from exactly the rows gate writes. The digest
covers every column that reaches a trusted row; the embedding enters as the SHA-256 of its values packed as
32-bit floats, the precision the database keeps, so a vector read back from the database digests like the one
desk wrote. Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Mapping, Sequence
from typing import Any, Final

PROPOSAL_COLUMNS: Final = (
    "ordinal",
    "kind",
    "vendor_id",
    "attribute",
    "item_id",
    "source_item_id",
    "value_integer",
    "valid_from",
    "source_claim_id",
    "exception_code",
    "decision",
    "document_id",
    "section_id",
    "version_hash",
    "embedding",
    "embedding_model",
)
PROPOSALS_SQL: Final = (
    f"SELECT {', '.join(PROPOSAL_COLUMNS)} FROM cases.memory_proposals"
    " WHERE case_id = %s AND plan_version = %s ORDER BY ordinal"
)
EMPTY_DIGEST_INPUT: Final = "[]"


def parse_vector(value: Any) -> list[float] | None:
    """A pgvector value as the driver returns it without an adapter (text such as '[0.1,0.2]'), or a list."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not (text.startswith("[") and text.endswith("]")):
            raise ValueError("not a vector literal")
        inner = text[1:-1].strip()
        return [float(part) for part in inner.split(",")] if inner else []
    return [float(part) for part in value]


def vector_literal(values: Sequence[float]) -> str:
    """The text form pgvector accepts for a vector column."""
    return "[" + ",".join(repr(float(value)) for value in values) + "]"


def embedding_sha256(values: Sequence[float] | None) -> str | None:
    """SHA-256 of the vector packed as little-endian 32-bit floats, or None without a vector."""
    if values is None:
        return None
    return hashlib.sha256(struct.pack(f"<{len(values)}f", *values)).hexdigest()


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def canonical(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The rows as plain JSON values in ordinal order, the embedding replaced by its digest."""
    entries = []
    for row in sorted(rows, key=lambda item: int(item["ordinal"])):
        entry: dict[str, Any] = {}
        for column in PROPOSAL_COLUMNS:
            value = row.get(column)
            if column == "embedding":
                entry["embedding_sha256"] = embedding_sha256(parse_vector(value))
            elif column in ("ordinal", "value_integer"):
                entry[column] = None if value is None else int(value)
            else:
                entry[column] = _text(value)
        entries.append(entry)
    return entries


def memory_change_digest(rows: Sequence[Mapping[str, Any]]) -> str:
    """The digest of a proposed memory change; an empty change has the digest of an empty list."""
    body = json.dumps(canonical(rows), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(body.encode("ascii")).hexdigest()


def bound_memory_change(rows: Sequence[Mapping[str, Any]]) -> str | None:
    """The digest that the packet hash binds (servicekit.packet.PacketFields.memory_change): None without a
    proposed row, so a packet that proposes nothing has the hash it had before M8."""
    return memory_change_digest(rows) if rows else None
