"""Canonical bytes for every file the generator writes, and their digests.

Serves T-EVAL-04 (byte identity) and contract Section 2, rule 3:

- A JSON document has sorted keys, ASCII escapes, an indent of 2 and one final
  newline.
- A JSON Lines file has one row per line, sorted keys, separators "," and ":",
  rows sorted by primary key and one final newline.
- Every string must already be ASCII (the assignment's text rule) and no value
  may be a float (money is integer cents): either raises CanonicalError before
  anything is written, as does a repeated primary key.
"""

import hashlib
import itertools
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

type JsonValue = str | int | bool | list[JsonValue] | dict[str, JsonValue] | None
type JsonObject = dict[str, JsonValue]

_READ_SIZE = 1 << 16


class CanonicalError(ValueError):
    """A value that cannot be written canonically."""


def require_ascii(text: str, where: str) -> str:
    """Return text unchanged, or raise when it holds a character outside ASCII."""
    if not text.isascii():
        raise CanonicalError(f"non-ASCII text at {where}")
    return text


def check_json_value(value: object, where: str = "$") -> None:
    """Raise unless value is JSON made of ASCII strings, integers, booleans and nulls."""
    if value is None or isinstance(value, bool | int):
        return
    if isinstance(value, float):
        raise CanonicalError(f"float at {where}: amounts and quantities are integers")
    if isinstance(value, str):
        require_ascii(value, where)
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            check_json_value(item, f"{where}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalError(f"non-text key at {where}")
            require_ascii(key, f"{where} key")
            check_json_value(item, f"{where}.{key}")
    else:
        raise CanonicalError(f"{type(value).__name__} at {where} is not a JSON value")


def json_document_bytes(document: Mapping[str, JsonValue]) -> bytes:
    """A JSON document: sorted keys, ASCII, indent 2, one final newline."""
    check_json_value(dict(document))
    return (json.dumps(document, sort_keys=True, ensure_ascii=True, indent=2) + "\n").encode("ascii")


def _sort_key(row: Mapping[str, JsonValue], primary_key: Sequence[str]) -> tuple[tuple[int, int, str], ...]:
    parts: list[tuple[int, int, str]] = []
    for column in primary_key:
        value = row[column]
        if isinstance(value, bool) or not isinstance(value, int | str):
            raise CanonicalError(f"primary-key column {column} holds {value!r}, not text or an integer")
        parts.append((0, value, "") if isinstance(value, int) else (1, 0, value))
    return tuple(parts)


def jsonl_bytes(rows: Sequence[Mapping[str, JsonValue]], primary_key: Sequence[str]) -> bytes:
    """JSON Lines: rows sorted by primary key, compact separators, final newline."""
    keyed = []
    for row in rows:
        check_json_value(dict(row))
        keyed.append((_sort_key(row, primary_key), row))
    keyed.sort(key=lambda pair: pair[0])
    for (first, _), (second, _) in itertools.pairwise(keyed):
        if first == second:
            raise CanonicalError(f"repeated primary key {first}")
    lines = [json.dumps(row, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n" for _, row in keyed]
    return "".join(lines).encode("ascii")


def sha256_bytes(data: bytes) -> str:
    """The SHA-256 of data, as lowercase hex."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """The SHA-256 of a file's bytes, as lowercase hex."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_READ_SIZE):
            digest.update(block)
    return digest.hexdigest()


def write_bytes(path: Path, data: bytes) -> str:
    """Write data exactly, creating parent directories; return its SHA-256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return sha256_bytes(data)


def write_json(path: Path, document: Mapping[str, JsonValue]) -> str:
    """Write a canonical JSON document; return its SHA-256."""
    return write_bytes(path, json_document_bytes(document))


def write_jsonl(path: Path, rows: Sequence[Mapping[str, JsonValue]], primary_key: Sequence[str]) -> str:
    """Write canonical JSON Lines; return the file's SHA-256."""
    return write_bytes(path, jsonl_bytes(rows, primary_key))
