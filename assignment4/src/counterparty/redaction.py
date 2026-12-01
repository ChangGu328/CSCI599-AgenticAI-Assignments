"""Redaction of what counterparty writes to its trace and frame capture (plan Section 6, redaction layer).

Bank numbers are masked: a run of 9 or more digits that does not follow a letter, a digit or a hyphen
(routing numbers have 9 digits, account numbers more; ledger identifiers such as PO-23756782 keep theirs).
A value under a key that names a credential (authorization, password, a bearer value) is replaced whole.
Each replacement leaves a marker with the JSON path, so the frame panel can show where text was masked.
This module is counterparty's own: desk redacts its copy with its own code, and the two copies of a
request are compared by the digest of the exact bytes, not by the redacted text (ADR 0091, item 9).
"""

from __future__ import annotations

import re
from typing import Any

BANK_NUMBER = re.compile(r"(?<![A-Za-z0-9-])[0-9]{9,}", re.ASCII)
BANK_MASK = "[masked: bank number]"
CREDENTIAL_KEYS = frozenset({"authorization", "password", "bearer", "api_key", "x-serverless-authorization"})
CREDENTIAL_MASK = "[removed: credential]"


def redact_text(text: str) -> tuple[str, int]:
    """The text with every bank number masked, and how many were masked."""
    masked, count = BANK_NUMBER.subn(BANK_MASK, text)
    return masked, count


def redact(value: Any, path: str = "$") -> tuple[Any, list[dict[str, str]]]:
    """A copy of a JSON value with bank numbers and credentials replaced, and the markers of each replacement."""
    markers: list[dict[str, str]] = []
    if isinstance(value, str):
        masked, count = redact_text(value)
        if count:
            markers.append({"path": path, "rule": "bank_number"})
        return masked, markers
    if isinstance(value, dict):
        copy: dict[str, Any] = {}
        for key, item in value.items():
            where = f"{path}.{key}"
            if str(key).lower() in CREDENTIAL_KEYS:
                copy[key] = CREDENTIAL_MASK
                markers.append({"path": where, "rule": "credential"})
                continue
            copy[key], found = redact(item, where)
            markers.extend(found)
        return copy, markers
    if isinstance(value, list):
        items: list[Any] = []
        for index, item in enumerate(value):
            redacted, found = redact(item, f"{path}[{index}]")
            items.append(redacted)
            markers.extend(found)
        return items, markers
    return value, markers
