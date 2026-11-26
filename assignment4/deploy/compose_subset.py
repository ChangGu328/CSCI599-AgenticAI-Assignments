"""A parser for the small subset of YAML that deploy/compose/compose.yaml is written in.

The persistence lint (check T-DEP-08) and the tests read the compose file with the standard library
only, so the file keeps to a subset whose meaning is the same in YAML and here, and this parser
refuses anything outside it instead of guessing:

- block mappings `key: value` and `key:` with an indented block below, keys of letters, digits,
  `_`, `.` and `-`, no key twice in one mapping;
- block sequences `- value` and `- key: value` (a mapping item whose further keys line up under the
  first), indented deeper than their parent key;
- scalars: plain (no leading indicator character, no `: `, no ` #`, no trailing `:`) or in double
  quotes without a backslash or an inner quote; every scalar is read as a string;
- flow sequences of double-quoted strings, written as a JSON array on one line;
- whole-line comments starting with `#`; spaces for indentation, never tabs.

Anchors, aliases, tags, flow mappings, block scalars, single quotes, inline comments and multiple
documents are refused with ComposeSyntaxError, which names the line.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

Node = str | list["Node"] | dict[str, "Node"]

_KEY = r"[A-Za-z0-9_.-]+"
_ENTRY = re.compile(rf"^(?P<key>{_KEY}):(?:[ ](?P<value>.*))?$")
_PLAIN_FORBIDDEN_START = set("[]{}&*!|>'\"%@`#,?")


class ComposeSyntaxError(ValueError):
    """The text leaves the subset; the message names the line."""


@dataclass(frozen=True)
class _Line:
    number: int
    indent: int
    text: str


def _lines(text: str) -> list[_Line]:
    lines = []
    for number, raw in enumerate(text.splitlines(), start=1):
        if "\t" in raw:
            raise ComposeSyntaxError(f"line {number}: tabs are not allowed")
        stripped = raw.rstrip()
        content = stripped.lstrip(" ")
        if not content or content.startswith("#"):
            continue
        if content in {"---", "..."}:
            raise ComposeSyntaxError(f"line {number}: document markers are not allowed")
        lines.append(_Line(number, len(stripped) - len(content), content))
    return lines


def scalar(value: str, number: int) -> Node:
    """One scalar or flow sequence of the subset."""
    if value.startswith("["):
        if "\\" in value:
            raise ComposeSyntaxError(f"line {number}: a backslash is not allowed in a flow sequence")
        try:
            items = json.loads(value)
        except ValueError:
            raise ComposeSyntaxError(f"line {number}: a flow sequence must be a JSON array of strings") from None
        if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
            raise ComposeSyntaxError(f"line {number}: a flow sequence must be a JSON array of strings")
        return list(items)
    if value.startswith('"'):
        inner = value[1:-1]
        if len(value) < 2 or not value.endswith('"') or '"' in inner or "\\" in inner:
            raise ComposeSyntaxError(f"line {number}: a quoted scalar is one pair of double quotes, no backslash")
        return inner
    if value[0] in _PLAIN_FORBIDDEN_START or value.startswith("- ") or value == "-":
        raise ComposeSyntaxError(f"line {number}: this scalar must be quoted: {value[:20]}")
    if ": " in value or " #" in value or value.endswith(":"):
        raise ComposeSyntaxError(f"line {number}: this scalar must be quoted: {value[:20]}")
    return value


class _Parser:
    def __init__(self, lines: list[_Line]) -> None:
        self.lines = lines
        self.index = 0

    def peek(self) -> _Line | None:
        return self.lines[self.index] if self.index < len(self.lines) else None

    def block(self, indent: int) -> Node:
        line = self.peek()
        if line is None or line.indent != indent:
            raise ComposeSyntaxError(f"line {line.number if line else 'end'}: expected a block at indent {indent}")
        if line.text == "-" or line.text.startswith("- "):
            return self.sequence(indent)
        return self.mapping(indent)

    def mapping(self, indent: int, first: _Line | None = None) -> dict[str, Node]:
        result: dict[str, Node] = {}
        pending = first
        while True:
            line = pending or self.peek()
            if line is None or line.indent < indent:
                return result
            if line.indent > indent:
                raise ComposeSyntaxError(f"line {line.number}: unexpected indentation")
            if pending is None:
                self.index += 1
            pending = None
            match = _ENTRY.match(line.text)
            if match is None:
                raise ComposeSyntaxError(f"line {line.number}: expected `key: value` or `key:`")
            key = match.group("key")
            if key in result:
                raise ComposeSyntaxError(f"line {line.number}: the key {key} appears twice")
            value = match.group("value")
            if value is not None and value.strip():
                result[key] = scalar(value.strip(), line.number)
                continue
            child = self.peek()
            if child is None or child.indent <= indent:
                raise ComposeSyntaxError(f"line {line.number}: the key {key} has no value")
            result[key] = self.block(child.indent)

    def sequence(self, indent: int) -> list[Node]:
        items: list[Node] = []
        while True:
            line = self.peek()
            if line is None or line.indent < indent:
                return items
            if line.indent > indent or not (line.text == "-" or line.text.startswith("- ")):
                raise ComposeSyntaxError(f"line {line.number}: expected a sequence item at indent {indent}")
            self.index += 1
            rest = line.text[2:].strip() if line.text != "-" else ""
            if not rest:
                raise ComposeSyntaxError(f"line {line.number}: an empty sequence item is not allowed")
            if _ENTRY.match(rest) and not rest.startswith(("[", '"')):
                items.append(self.mapping(indent + 2, _Line(line.number, indent + 2, rest)))
            else:
                items.append(scalar(rest, line.number))


def parse(text: str) -> dict[str, Node]:
    """The document as nested dicts, lists and strings; raises ComposeSyntaxError outside the subset."""
    lines = _lines(text)
    if not lines:
        raise ComposeSyntaxError("the document is empty")
    if lines[0].indent != 0:
        raise ComposeSyntaxError(f"line {lines[0].number}: the document must start at indent 0")
    parser = _Parser(lines)
    document = parser.mapping(0)
    leftover = parser.peek()
    if leftover is not None:
        raise ComposeSyntaxError(f"line {leftover.number}: unexpected indentation")
    return document
