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
"""

import json
from dataclasses import dataclass
from typing import Any, Literal

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]
from jsonschema.exceptions import best_match  # type: ignore[import-untyped]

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


def _validator(schema: dict[str, Any]) -> Any:
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)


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
