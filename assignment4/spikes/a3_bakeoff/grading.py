"""Judging one reply against its case: the gate is a schema-valid tool call or structured output.

A malformed reply (one whose client listed problems: fields missing or of the wrong type, or an
answer the SDK could not read) fails first, with its problems as the reason; then a reply that
halted before its content was read (a refusal, a stop at max_tokens or another unfinished stop,
providers.Halt), with the halt as the reason. A tool case is held to the one rule of both routes
(cases.TOOL_PASS_RULE): it passes when the reply holds at least one tool call, every call names an
offered tool, the arguments of every call are one JSON document that satisfies the full draft schema
of that tool, and one of the calls is the expected tool, which the case text names. A structured
case passes when the reply text is one JSON document that satisfies the full draft response schema.
Validation uses the full drafts of schemas.py, patterns and date formats included, never the copies
that the provider received.

Every "pattern" is checked as JSON Schema defines it, with ECMA-262 regular expressions (ecma_regex):
jsonschema's own check uses Python's re.search, whose "$" also matches right before a final newline, so
"V-0042\\n" would pass the vendor pattern "^V-[0-9]{4}$"; in ECMA-262 "$" matches only at the end of the
string. ecma_regex accepts only a subset of the syntax whose meaning it has checked to be the same in Python and
in ECMA-262, read with the u flag (which JSON Schema 2020-12 recommends) or without it, and the Grader refuses at
once a draft whose pattern uses anything else, or that has patternProperties or propertyNames, whose regular
expressions jsonschema would match with Python's re (check_draft_patterns). So this check and the date format
check are every pattern check of the grader; the date format check matches the whole string already.
"""

import functools
import json
import re
import string
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from jsonschema import Draft202012Validator, validators  # type: ignore[import-untyped]
from jsonschema.exceptions import ValidationError, best_match  # type: ignore[import-untyped]

from .cases import Case, ToolCase
from .providers import ModelReply
from .schemas import OUTPUT_SCHEMAS, TOOL_SETS

Outcome = Literal[
    "valid",
    "malformed_reply",
    "refusal",
    "max_tokens",
    "unexpected_stop",
    "no_tool_call",
    "unknown_tool",
    "wrong_tool",
    "invalid_arguments",
    "invalid_output",
]


@dataclass(frozen=True)
class Verdict:
    passed: bool
    outcome: Outcome
    reason: str  # why a reply failed, worded so that it can be sent back to the model; empty on a pass


PASSED = Verdict(True, "valid", "")


def parse_json_document(text: str) -> Any:
    """The value of one JSON document; NaN, Infinity and repeated keys are refused, which json.loads accepts."""
    return json.loads(text, parse_constant=_refuse_constant, object_pairs_hook=_refuse_repeated_keys)


def _refuse_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _refuse_repeated_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    document = dict(pairs)
    if len(document) != len(pairs):
        raise ValueError("an object repeats a key")
    return document


class UnsupportedPatternError(ValueError):
    """A pattern that uses a construct outside the subset whose meaning ecma_regex has checked in both dialects."""


# Literal characters outside a class, and inside one; each means itself in ECMA-262 (with or without the u flag) and
# in Python.
PLAIN = frozenset(string.ascii_letters + string.digits + " _-:,@#/=!%&~;'\"<>")
CLASS_PLAIN = frozenset(string.ascii_letters + string.digits + " _$.+*?()|{}/:,@#=!%&~;'\"<>")
# What may follow a backslash: a character escape that means the escaped character itself in both dialects and in
# both readings of ECMA-262 (a syntax character or "/"; inside a class also "-", which the u flag refuses outside
# one), or a class escape that stands for the same ASCII set in both dialects once Python compiles with re.ASCII.
ESCAPED_LITERALS = frozenset("\\^$.|?*+()[]{}/")
CLASS_ESCAPED_LITERALS = ESCAPED_LITERALS | {"-"}
CLASS_ESCAPES = frozenset("dw")
QUANTIFIER = re.compile(r"(?:[?*+]|\{([0-9]+)(?:,([0-9]*))?\})\??")


def _unsupported(pattern: str, index: int, what: str) -> UnsupportedPatternError:
    return UnsupportedPatternError(f"the pattern {pattern!r} uses {what} at {index}, outside the checked subset")


def _escape(pattern: str, index: int, *, in_class: bool) -> tuple[str, int | None, int]:
    """The escape at index: its text, the code point it stands for (None for a class escape) and where it ends.

    Refused: "\\D" and "\\W", whose negated sets ECMA-262 without the u flag applies to UTF-16 code units, so that
    each would match half of a character outside the Basic Multilingual Plane where Python matches the whole
    character; "\\-" outside a class, which the u flag makes a syntax error; and every other escape.
    """
    escaped = pattern[index + 1 : index + 2]
    if escaped and escaped in (CLASS_ESCAPED_LITERALS if in_class else ESCAPED_LITERALS):
        return pattern[index : index + 2], ord(escaped), index + 2
    if escaped in CLASS_ESCAPES:
        return pattern[index : index + 2], None, index + 2
    where = "inside a class" if in_class else "outside a class"
    raise _unsupported(pattern, index, f"the escape {pattern[index : index + 2]!r} {where}")


def _class(pattern: str, start: int) -> tuple[str, int]:
    """The character class that starts at start: its text and where it ends.

    It holds one item or more, so "[]" (an empty class) is refused, and so is a "]" first in a class, which Python
    reads as a literal and ECMA-262 as the end of an empty class. A negated class ("[^...]", "[^]" among them, which
    ECMA-262 reads as any character) is refused: ECMA-262 without the u flag matches it against UTF-16 code units,
    so it would match half of a character outside the Basic Multilingual Plane where Python matches the whole
    character. An item is a letter, a digit, a punctuation character that means itself in both dialects, an
    escape, or a range between two of them in order; a "-" is a literal only first or last.
    """
    index = start + 1
    text = ["["]
    if pattern.startswith("^", index):
        raise _unsupported(pattern, start, "a negated class")
    items = 0
    while True:
        if index >= len(pattern):
            raise _unsupported(pattern, start, "a class that is never closed")
        character = pattern[index]
        if character == "]":
            if items == 0:
                raise _unsupported(pattern, start, "an empty class")
            text.append("]")
            return "".join(text), index + 1
        low, point, index = _class_atom(pattern, index, first=items == 0)
        items += 1
        if pattern.startswith("-", index) and not pattern.startswith("-]", index) and point is not None:
            high, top, index = _class_atom(pattern, index + 1, first=False)
            if top is None or high == "-" or top < point:
                raise _unsupported(pattern, index, "a range that is not in order between two characters")
            text.append(f"{low}-{high}")
        else:
            text.append(low)


def _class_atom(pattern: str, index: int, *, first: bool) -> tuple[str, int | None, int]:
    character = pattern[index]
    if character == "\\":
        return _escape(pattern, index, in_class=True)
    if character in CLASS_PLAIN:
        return character, ord(character), index + 1
    if character == "-" and (first or pattern.startswith("-]", index)):
        return character, ord(character), index + 1
    raise _unsupported(pattern, index, f"{character!r} inside a class")


def _translate(pattern: str) -> str:
    """The pattern for Python's re: each "$" outside a class and not escaped becomes "\\Z"; the rest stays as it is.

    Refused: ".", which also matches "\\r" in Python but not in ECMA-262; "\\s", "\\b", "\\D", "\\W", "\\-" and every
    escape but those of ESCAPED_LITERALS and CLASS_ESCAPES (_escape); a negated class (_class); a "{" that starts no
    quantifier, "{,n}" among them; a quantifier with nothing before it to repeat, or after another; "(?" groups
    other than "(?:"; and unbalanced parentheses.
    """
    out: list[str] = []
    index, depth, repeatable = 0, 0, False
    while index < len(pattern):
        character = pattern[index]
        quantifier = QUANTIFIER.match(pattern, index) if character in "?*+{" else None
        if quantifier is not None:
            low, high = quantifier.group(1), quantifier.group(2)
            if not repeatable or (low is not None and high and int(high) < int(low)):
                raise _unsupported(pattern, index, f"the quantifier {quantifier.group()!r}")
            out.append(quantifier.group())
            index, repeatable = quantifier.end(), False
            continue
        if character == "\\":
            text, _, index = _escape(pattern, index, in_class=False)
            out.append(text)
            repeatable = True
        elif character == "[":
            text, index = _class(pattern, index)
            out.append(text)
            repeatable = True
        elif character == "(":
            opening = "(?:" if pattern.startswith("(?:", index) else "("
            if opening == "(" and pattern.startswith("(?", index):
                raise _unsupported(pattern, index, "a group other than (?:")
            out.append(opening)
            index, depth, repeatable = index + len(opening), depth + 1, False
        elif character == ")" and depth > 0:
            out.append(")")
            index, depth, repeatable = index + 1, depth - 1, True
        elif character in "|^$":
            out.append(r"\Z" if character == "$" else character)
            index, repeatable = index + 1, False
        elif character in PLAIN:
            out.append(character)
            index, repeatable = index + 1, True
        else:
            raise _unsupported(pattern, index, f"{character!r}")
    if depth:
        raise _unsupported(pattern, len(pattern), "a group that is never closed")
    return "".join(out)


@functools.lru_cache(maxsize=256)
def ecma_regex(pattern: str) -> re.Pattern[str]:
    """A JSON Schema pattern compiled so that Python matches it as ECMA-262 does, with the u flag or without it.

    Only a subset of the syntax is accepted, one whose meaning is the same in both dialects once every "$"
    outside a class and not escaped becomes "\\Z", which matches only at the very end of the string, as
    ECMA-262's "$" does (Python's "$" also matches right before a final newline), and once Python compiles it
    with re.ASCII, so that "\\d" and "\\w" stand for ASCII characters only, as in ECMA-262: anchors, literal
    characters, ASCII classes and ranges that are not negated, escaped punctuation, "\\d" and "\\w", groups,
    alternation and quantifiers (_translate, _class). Every atom of the subset matches ASCII characters only, and
    an ASCII character is one code point in Python and one UTF-16 code unit in ECMA-262, so the matches are the
    same whether ECMA-262 reads the string by code point (the u flag, which JSON Schema 2020-12 recommends) or by
    code unit (no flag). That is why the negated forms ("[^...]", "\\D", "\\W"), which would match half of a
    character outside the Basic Multilingual Plane without the u flag, and "\\-" outside a class, a syntax error
    with the u flag, are refused. Anything else, and anything Python warns about, raises UnsupportedPatternError,
    so that no pattern is matched with Python's meaning where either reading of ECMA-262 differs.
    """
    translated = _translate(pattern)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        try:
            return re.compile(translated, re.ASCII)
        except (re.error, Warning) as error:
            raise UnsupportedPatternError(f"the pattern {pattern!r} cannot be compiled: {error}") from None


def check_draft_patterns(schema: Any) -> None:
    """Refuse a draft schema that the grader could match with Python's meaning: a pattern outside ecma_regex's subset,
    or patternProperties or propertyNames, whose regular expressions jsonschema would match with Python's re."""
    if isinstance(schema, list):
        for item in schema:
            check_draft_patterns(item)
        return
    if not isinstance(schema, dict):
        return
    for keyword in ("patternProperties", "propertyNames"):
        if keyword in schema:
            raise UnsupportedPatternError(f"a draft uses {keyword}, which the grader would match with Python's re")
    pattern = schema.get("pattern")
    if isinstance(pattern, str):
        ecma_regex(pattern)
    for value in schema.values():
        check_draft_patterns(value)


def _ecma_pattern(validator: Any, pattern: str, instance: Any, schema: dict[str, Any]) -> Iterator[Any]:
    """The pattern keyword with ECMA-262 semantics (ecma_regex), worded as jsonschema words its own."""
    if validator.is_type(instance, "string") and not ecma_regex(pattern).search(instance):
        yield ValidationError(f"{instance!r} does not match {pattern!r}")


# Draft 2020-12 with the pattern keyword checked as ECMA-262 does; every other keyword is jsonschema's own.
EcmaDraft202012Validator = validators.extend(Draft202012Validator, {"pattern": _ecma_pattern})


def _validator(schema: dict[str, Any]) -> Any:
    Draft202012Validator.check_schema(schema)
    check_draft_patterns(schema)
    return EcmaDraft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


def _first_problem(validator: Any, instance: Any) -> str | None:
    error = best_match(validator.iter_errors(instance))
    if error is None:
        return None
    location = "/".join(str(part) for part in error.absolute_path) or "the top level"
    return f"at {location}: {error.message}"


class Grader:
    def __init__(self) -> None:
        self._tools = {tool.name: _validator(tool.parameters) for tools in TOOL_SETS.values() for tool in tools}
        self._outputs = {name: _validator(schema) for name, schema in OUTPUT_SCHEMAS.items()}

    def grade(self, case: Case, reply: ModelReply) -> Verdict:
        """The verdict on one reply; a tool case is always held to the tool its request named."""
        if reply.problems:
            return Verdict(False, "malformed_reply", f"the reply is malformed: {'; '.join(reply.problems)}")
        if reply.halt is not None:
            return Verdict(False, reply.halt.outcome, reply.halt.reason)
        if isinstance(case, ToolCase):
            offered = {tool.name for tool in TOOL_SETS[case.tool_set]}
            return self._grade_tool_calls(offered, reply, case.expected_tool)
        return self._grade_output(case.output_schema, reply)

    def _grade_tool_calls(self, offered: set[str], reply: ModelReply, expected: str) -> Verdict:
        if not reply.tool_calls:
            return Verdict(False, "no_tool_call", "the reply called no tool")
        for call in reply.tool_calls:
            if call.name not in offered:
                return Verdict(False, "unknown_tool", f"the reply called {call.name!r}, which is not an offered tool")
            try:
                arguments = parse_json_document(call.arguments)
            except (ValueError, TypeError, RecursionError) as error:
                return Verdict(
                    False, "invalid_arguments", f"the arguments of {call.name} are not one JSON document ({error})"
                )
            problem = _first_problem(self._tools[call.name], arguments)
            if problem is not None:
                return Verdict(False, "invalid_arguments", f"the arguments of {call.name} break its schema {problem}")
        if all(call.name != expected for call in reply.tool_calls):
            called = ", ".join(call.name for call in reply.tool_calls)
            reason = f"the reply called {called}, not {expected}, the tool the request named"
            return Verdict(False, "wrong_tool", reason)
        return PASSED

    def _grade_output(self, schema_name: str, reply: ModelReply) -> Verdict:
        if not isinstance(reply.text, str) or not reply.text.strip():
            return Verdict(False, "invalid_output", "the reply held no text")
        try:
            document = parse_json_document(reply.text)
        except (ValueError, TypeError, RecursionError) as error:
            return Verdict(False, "invalid_output", f"the reply is not one JSON document ({error})")
        problem = _first_problem(self._outputs[schema_name], document)
        if problem is not None:
            return Verdict(False, "invalid_output", f"the reply breaks the response schema {problem}")
        return PASSED
