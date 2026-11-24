"""The gate of one reply: a schema-valid tool call or structured output, checked against the full drafts.

Checks: T-LLM-01
"""

import copy
import json
import re
from collections.abc import Iterator
from typing import Any, cast
from unittest import mock

from ..cases import DEFAULT_CASES_PATH, StructuredCase, ToolCase, load_cases
from ..grading import Grader, UnsupportedPatternError, check_draft_patterns, ecma_regex, parse_json_document
from ..providers import Halt, ModelReply, ToolCall, Usage
from ..schemas import OUTPUT_SCHEMAS, TOOL_SETS
from .fakes import VALID_OUTPUTS, VALID_TOOL_ARGUMENTS, OfflineTestCase, text_reply, tool_reply

# Every pattern family of the drafts: where a valid document holds a value of it (a tool's arguments or a response
# schema's document, then the path to the value). PatternAnchoringTest checks that these cover every pattern.
PATTERN_FAMILIES: tuple[tuple[str, str, str, tuple[str | int, ...]], ...] = (
    ("vendor", "tool", "search_contracts", ("vendor_id",)),
    ("purchase order", "tool", "load_purchase_order", ("po_number",)),
    ("invoice", "tool", "find_purchase_order", ("invoice_id",)),
    ("receipt", "tool", "compute_payable", ("accepted_receipt_ids", 0)),
    ("document", "tool", "open_section", ("document_id",)),
    ("section", "tool", "open_section", ("section",)),
    ("evidence need", "tool", "stop_retrieval", ("uncovered_need_ids", 0)),
    ("date", "tool", "search_contracts", ("in_force_on",)),
    ("vendor invoice number", "output", "invoice_reading", ("vendor_invoice_number",)),
    ("quantity", "output", "invoice_reading", ("lines", 0, "quantity")),
    ("SKU", "output", "invoice_reading", ("lines", 0, "sku")),
    ("last4", "output", "invoice_reading", ("remit_to_account_last4",)),
    ("delivery note", "output", "vendor_reply_reading", ("delivery_note_reference",)),
    ("purchase order on an invoice", "output", "invoice_reading", ("po_reference",)),
    ("section of a citation", "output", "decision_proposal", ("citations", 0, "section")),
    ("date of an invoice", "output", "invoice_reading", ("invoice_date",)),
)


def schema_nodes(node: object) -> Iterator[dict[str, Any]]:
    """Every JSON object in a schema, nested ones included."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from schema_nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from schema_nodes(value)


def draft_patterns() -> set[str]:
    """Every pattern of every draft schema."""
    drafts = [tool.parameters for tools in TOOL_SETS.values() for tool in tools] + list(OUTPUT_SCHEMAS.values())
    return {node["pattern"] for draft in drafts for node in schema_nodes(draft) if isinstance(node.get("pattern"), str)}


def draft_of(kind: str, name: str) -> dict[str, Any]:
    if kind == "tool":
        return next(tool.parameters for tools in TOOL_SETS.values() for tool in tools if tool.name == name)
    return OUTPUT_SCHEMAS[name]


def schema_at(schema: dict[str, Any], path: tuple[str | int, ...]) -> dict[str, Any]:
    for step in path:
        schema = schema["items"] if isinstance(step, int) else schema["properties"][step]
    return schema


def value_at(document: Any, path: tuple[str | int, ...]) -> Any:
    for step in path:
        document = document[step]
    return document


def with_value(document: Any, path: tuple[str | int, ...], value: str) -> Any:
    changed = copy.deepcopy(document)
    value_at(changed, path[:-1])[path[-1]] = value
    return changed


class GradingTest(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.grader = Grader()
        self.case_file, _ = load_cases(DEFAULT_CASES_PATH)
        self.retrieval = self.case_file.case("R01")
        self.plan_steps = self.case_file.case("P01")
        self.invoice = self.case_file.case("S01")
        self.plan = self.case_file.case("S08")

    def test_every_fixture_example_is_valid_for_its_schema(self) -> None:
        tool_cases = {"retrieval": self.retrieval, "plan_steps": self.plan_steps}
        for set_name, tools in TOOL_SETS.items():
            for tool in tools:
                reply = tool_reply(tool.name, json.dumps(VALID_TOOL_ARGUMENTS[tool.name]))
                case = tool_cases[set_name].model_copy(update={"expected_tool": tool.name})
                with self.subTest(tool.name):
                    self.assertTrue(self.grader.grade(case, reply).passed)
        for case in self.case_file.cases:
            if isinstance(case, StructuredCase):
                reply = text_reply(json.dumps(VALID_OUTPUTS[case.output_schema]))
                with self.subTest(case.id):
                    self.assertTrue(self.grader.grade(case, reply).passed)
        self.assertEqual(set(VALID_OUTPUTS), set(OUTPUT_SCHEMAS))

    def test_a_reply_without_a_tool_call_fails(self) -> None:
        verdict = self.grader.grade(self.retrieval, text_reply("I would search the contracts."))
        self.assertEqual((verdict.passed, verdict.outcome), (False, "no_tool_call"))

    def test_a_call_of_a_tool_that_was_not_offered_fails(self) -> None:
        reply = tool_reply("load_purchase_order", json.dumps({"po_number": "PO-104233"}))
        verdict = self.grader.grade(self.retrieval, reply)
        self.assertEqual(verdict.outcome, "unknown_tool")
        self.assertIn("load_purchase_order", verdict.reason)

    def test_arguments_that_break_a_pattern_fail_with_the_location(self) -> None:
        reply = tool_reply("open_section", json.dumps({"document_id": "DOC-312", "section": "2"}))
        verdict = self.grader.grade(self.retrieval, reply)
        self.assertEqual(verdict.outcome, "invalid_arguments")
        self.assertIn("document_id", verdict.reason)

    def test_an_impossible_date_fails_the_date_format(self) -> None:
        arguments = {"vendor_id": "V-0017", "topic": "unit_price", "as_of": "2026-02-30"}
        verdict = self.grader.grade(self.plan_steps, tool_reply("fetch_contract_terms", json.dumps(arguments)))
        self.assertEqual(verdict.outcome, "invalid_arguments")

    def test_arguments_that_are_not_one_json_document_fail(self) -> None:
        for arguments in ('{"document_id": "DOC-0311"', '{"document_id": NaN}', '{"a": 1, "a": 2}', ""):
            with self.subTest(arguments):
                verdict = self.grader.grade(self.retrieval, tool_reply("list_amendments", arguments))
                self.assertEqual(verdict.outcome, "invalid_arguments")

    def test_one_invalid_call_among_valid_calls_fails_the_reply(self) -> None:
        valid = ToolCall("list_amendments", json.dumps(VALID_TOOL_ARGUMENTS["list_amendments"]))
        invalid = ToolCall("open_section", json.dumps({"document_id": "DOC-0312"}))
        reply = ModelReply((valid, invalid), None, "tool_calls", "fake-model-1", Usage(1, 1, None))
        self.assertFalse(self.grader.grade(self.retrieval, reply).passed)

    def test_structured_output_must_be_one_json_document_that_satisfies_the_schema(self) -> None:
        document: dict[str, Any] = dict(VALID_OUTPUTS["invoice_reading"])
        fenced = f"```json\n{json.dumps(document)}\n```"
        self.assertEqual(self.grader.grade(self.invoice, text_reply(fenced)).outcome, "invalid_output")
        self.assertEqual(self.grader.grade(self.invoice, text_reply(None)).outcome, "invalid_output")
        document["currency"] = "EUR"
        verdict = self.grader.grade(self.invoice, text_reply(json.dumps(document)))
        self.assertEqual(verdict.outcome, "invalid_output")
        self.assertIn("currency", verdict.reason)

    def test_a_plan_step_of_an_unknown_kind_fails_the_discriminated_union(self) -> None:
        plan: dict[str, Any] = json.loads(json.dumps(VALID_OUTPUTS["case_plan"]))
        plan["steps"][0]["kind"] = "approve_payment"
        self.assertFalse(self.grader.grade(self.plan, text_reply(json.dumps(plan))).passed)

    def test_a_malformed_reply_fails_with_its_problems_even_when_its_call_is_valid(self) -> None:
        valid = ToolCall("search_contracts", json.dumps(VALID_TOOL_ARGUMENTS["search_contracts"]))
        problems = ("the prompt token count is text, not a count", "the message content is a list, not text")
        reply = ModelReply((valid,), None, "stop", "fake-model-1", Usage(None, None, None), problems)
        verdict = self.grader.grade(self.retrieval, reply)
        self.assertEqual((verdict.passed, verdict.outcome), (False, "malformed_reply"))
        self.assertEqual(verdict.reason, f"the reply is malformed: {problems[0]}; {problems[1]}")
        self.assertTrue(self.grader.grade(self.retrieval, ModelReply((valid,), None, None, None, reply.usage)).passed)

    def test_arguments_or_text_that_are_not_text_fail_without_raising(self) -> None:
        not_text = cast(Any, {"document_id": "DOC-0311"})
        verdict = self.grader.grade(self.retrieval, tool_reply("list_amendments", not_text))
        self.assertEqual((verdict.passed, verdict.outcome), (False, "invalid_arguments"))
        verdict = self.grader.grade(self.invoice, text_reply(cast(Any, ["not", "text"])))
        self.assertEqual((verdict.passed, verdict.outcome), (False, "invalid_output"))

    def test_one_tool_rule_a_tool_case_passes_only_with_a_valid_call_of_the_tool_its_request_named(self) -> None:
        """One rule on both routes: any other offered tool, however valid its call, fails the case."""
        for case in (self.retrieval, self.plan_steps):
            assert isinstance(case, ToolCase)
            others = [tool.name for tool in TOOL_SETS[case.tool_set] if tool.name != case.expected_tool]
            for name in others:
                with self.subTest(case=case.id, tool=name):
                    verdict = self.grader.grade(case, tool_reply(name, json.dumps(VALID_TOOL_ARGUMENTS[name])))
                    self.assertEqual((verdict.passed, verdict.outcome), (False, "wrong_tool"))
                    reason = f"the reply called {name}, not {case.expected_tool}, the tool the request named"
                    self.assertEqual(verdict.reason, reason)
        other = tool_reply("open_section", json.dumps(VALID_TOOL_ARGUMENTS["open_section"]))
        expected = ToolCall("search_contracts", json.dumps(VALID_TOOL_ARGUMENTS["search_contracts"]))
        both = ModelReply((other.tool_calls[0], expected), None, "tool_use", "fake-model-1", Usage(1, 1, None))
        self.assertTrue(self.grader.grade(self.retrieval, both).passed)  # one of the calls is the named tool
        broken = tool_reply("search_contracts", json.dumps({"vendor_id": "V-42", "query": "unit price"}))
        verdict = self.grader.grade(self.retrieval, broken)
        self.assertEqual(verdict.outcome, "invalid_arguments")  # strict tools cannot enforce patterns; the draft does

    def test_a_halted_reply_fails_with_its_halt_whatever_it_holds(self) -> None:
        valid = ToolCall("search_contracts", json.dumps(VALID_TOOL_ARGUMENTS["search_contracts"]))
        for outcome in ("refusal", "max_tokens", "unexpected_stop"):
            with self.subTest(outcome=outcome):
                halt = Halt(cast(Any, outcome), f"stopped: {outcome}")
                reply = ModelReply((valid,), None, outcome, "fake-model-1", Usage(1, 1, None), (), halt)
                verdict = self.grader.grade(self.retrieval, reply)
                self.assertEqual(
                    (verdict.passed, verdict.outcome, verdict.reason), (False, outcome, f"stopped: {outcome}")
                )
        malformed = ModelReply((valid,), None, None, None, Usage(1, 1, None), ("a problem",), Halt("refusal", "x"))
        self.assertEqual(self.grader.grade(self.retrieval, malformed).outcome, "malformed_reply")

    def test_the_strict_parser_refuses_what_json_loads_accepts(self) -> None:
        self.assertEqual(parse_json_document('{"a": [1, 2]}'), {"a": [1, 2]})
        for text in ("Infinity", '{"a": -Infinity}', '{"k": 1, "k": 1}'):
            with self.subTest(text), self.assertRaises(ValueError):
                parse_json_document(text)


class PatternAnchoringTest(OfflineTestCase):
    """Patterns match as ECMA-262 does: "$" only at the end of the string, never before a final newline."""

    def setUp(self) -> None:
        super().setUp()
        self.grader = Grader()
        self.case_file, _ = load_cases(DEFAULT_CASES_PATH)

    def grade(self, kind: str, name: str, document: Any) -> Any:
        """The verdict on a reply that holds document as the call of tool name, or as the output of schema name."""
        if kind == "tool":
            base = next(
                case
                for case in self.case_file.cases
                if isinstance(case, ToolCase) and name in {tool.name for tool in TOOL_SETS[case.tool_set]}
            )
            return self.grader.grade(
                base.model_copy(update={"expected_tool": name}), tool_reply(name, json.dumps(document))
            )
        case = next(
            case for case in self.case_file.cases if isinstance(case, StructuredCase) and case.output_schema == name
        )
        return self.grader.grade(case, text_reply(json.dumps(document)))

    def test_the_families_cover_every_pattern_of_the_drafts(self) -> None:
        covered = {schema_at(draft_of(kind, name), path)["pattern"] for _, kind, name, path in PATTERN_FAMILIES}
        self.assertEqual(covered, draft_patterns())

    def test_a_value_with_a_trailing_newline_is_refused_in_every_pattern_family(self) -> None:
        for family, kind, name, path in PATTERN_FAMILIES:
            valid = VALID_TOOL_ARGUMENTS[name] if kind == "tool" else VALID_OUTPUTS[name]
            value = value_at(valid, path)
            pattern = schema_at(draft_of(kind, name), path)["pattern"]
            with self.subTest(family=family):
                self.assertTrue(self.grade(kind, name, valid).passed)  # the correct value still passes
                self.assertIsNotNone(re.search(pattern, value + "\n"))  # Python's own "$" would let it through
                self.assertIsNone(ecma_regex(pattern).search(value + "\n"))
                for suffix in ("\n", "\r\n", " "):
                    verdict = self.grade(kind, name, with_value(valid, path, value + suffix))
                    expected = "invalid_arguments" if kind == "tool" else "invalid_output"
                    self.assertEqual((verdict.passed, verdict.outcome), (False, expected), repr(suffix))
                    self.assertIn(path[-1] if isinstance(path[-1], str) else path[-2], verdict.reason)

    def test_the_translation_keeps_every_dollar_that_is_no_anchor(self) -> None:
        self.assertIsNotNone(ecma_regex(r"^[$]{2}$").search("$$"))
        self.assertIsNone(ecma_regex(r"^[$]{2}$").search("$$\n"))
        self.assertIsNotNone(ecma_regex(r"^a\$$").search("a$"))
        self.assertIsNone(ecma_regex(r"^a\$$").search("a$\n"))
        self.assertIsNotNone(ecma_regex(r"^(a$|b)c?").search("b"))
        self.assertIsNone(ecma_regex(r"^(a$|b)$").search("a\n"))
        self.assertIsNotNone(ecma_regex(r"^[\]$]$").search("]"))  # an escaped "]" is a literal in both dialects
        self.assertIsNotNone(ecma_regex(r"^[a$]$").search("$"))
        self.assertIsNotNone(ecma_regex(r"^[a\-z]$").search("-"))  # "\-" inside a class: "-" in either reading
        self.assertIsNone(ecma_regex(r"^[0-9]$").search(chr(0x0663)))  # an Arabic-Indic three: not an ECMA-262 digit
        self.assertIsNone(ecma_regex(r"^\d$").search(chr(0x0663)))

    def test_every_construct_whose_meaning_differs_between_the_dialects_is_refused(self) -> None:
        """ECMA-262 reads "[]" as an empty class that matches nothing and "[^]" as any character; Python reads a "]"
        first in a class as a literal and refuses "[^]". "." matches "\\r" in Python only, "\\s" covers other
        characters, and Python reads "{,2}" as a quantifier where ECMA-262 reads literal text. Each of these, and
        every construct outside the checked subset, is refused rather than matched with Python's meaning."""
        refused = (
            r"^[]$]$",
            r"^[]a]$",
            r"^[^]$",
            r"^[]$",
            r"^a.b$",
            r"^\s$",
            r"^\bV$",
            r"^a{,2}$",
            r"^a{2,1}$",
            r"^(?=a)a$",
            r"^(?<name>a)$",
            r"^(?i)a$",
            r"^[a--]$",
            r"^[z-a]$",
            r"^[\d-z]$",
            r"^[a||b]$",
            r"^[[a]$",
            r"^a**$",
            r"^*a$",
            r"^(a$",
            r"^a)$",
            r"^a\n$",
            "^a\\",
            r"^a{2$",
            r"^a]$",
            "^" + chr(0x0663) + "$",
            r"^[^a]$",
            r"^[^$]$",
            r"^[^0-9]{2}$",
            r"^\D$",
            r"^\W$",
            r"^[\D]$",
            r"^[\W]$",
            r"^a\-b$",
        )
        for pattern in refused:
            with self.subTest(pattern=pattern), self.assertRaises(UnsupportedPatternError):
                ecma_regex(pattern)
        for pattern in draft_patterns():
            self.assertEqual(ecma_regex(pattern).pattern, pattern.replace("$", r"\Z"))

    def test_the_subset_matches_alike_by_code_point_and_by_utf16_code_unit(self) -> None:
        """ECMA-262 reads a string by code point with the u flag, as Python does, and by UTF-16 code unit without it,
        emulated here by splitting each character outside the Basic Multilingual Plane into its surrogate pair. Every
        draft pattern and every accepted form matches the same either way, because each of its atoms matches ASCII
        characters only; each negated form would not, so the grader refuses it."""
        emoji = chr(0x1F600)

        def code_units(text: str) -> str:
            units: list[str] = []
            for character in text:
                point = ord(character)
                if point > 0xFFFF:
                    point -= 0x10000
                    units += [chr(0xD800 + (point >> 10)), chr(0xDC00 + (point & 0x3FF))]
                else:
                    units.append(character)
            return "".join(units)

        values = [emoji, "a" + emoji, emoji + "1", "V-" + emoji, "12" + emoji, emoji + emoji, "V-0042" + emoji]
        accepted = draft_patterns() | {r"[0-9]{2}", r"^\d\w[a-z0-9_]*$", r"(V|PO)-[0-9]+", r"^[a\-z]{0,3}$"}
        for pattern in sorted(accepted):
            compiled = ecma_regex(pattern)
            for value in values:
                with self.subTest(pattern=pattern, value=value.encode("unicode_escape")):
                    self.assertEqual(bool(compiled.search(value)), bool(compiled.search(code_units(value))))
        for pattern, value in ((r"^\w\W$", "a" + emoji), (r"^\D[^0-9]$", emoji), (r"^[^a]$", emoji)):
            with self.subTest(refused=pattern):
                python_reading = re.compile(pattern.replace("$", r"\Z"), re.ASCII)
                self.assertNotEqual(bool(python_reading.search(value)), bool(python_reading.search(code_units(value))))
                with self.assertRaises(UnsupportedPatternError):
                    ecma_regex(pattern)

    def test_the_grader_refuses_a_draft_that_it_would_match_with_pythons_meaning(self) -> None:
        for schema in (
            {"type": "string", "pattern": r"^[^]$"},
            {"type": "object", "properties": {"a": {"type": "string", "pattern": r"^a.b$"}}},
            {"type": "array", "items": [{"type": "string", "pattern": r"^\s$"}]},
            {"type": "object", "patternProperties": {"^a$": {"type": "string"}}},
            {"type": "object", "propertyNames": {"pattern": "^a$"}},
        ):
            with self.subTest(schema=schema), self.assertRaises(UnsupportedPatternError):
                check_draft_patterns(schema)
        check_draft_patterns({"type": "object", "properties": {"pattern": {"type": "string", "pattern": "^V-[0-9]$"}}})
        dotted = {"invoice_reading": {"type": "string", "pattern": r"^a.b$"}}
        with mock.patch.dict(OUTPUT_SCHEMAS, dotted), self.assertRaises(UnsupportedPatternError):
            Grader()
        Grader()  # every shipped draft is inside the subset

    def test_no_draft_uses_another_keyword_that_matches_a_pattern(self) -> None:
        """The pattern keyword and the date format are every pattern check of the grader: no draft has
        patternProperties or propertyNames, whose regular expressions jsonschema would match with Python's re."""
        drafts = [tool.parameters for tools in TOOL_SETS.values() for tool in tools] + list(OUTPUT_SCHEMAS.values())
        for draft in drafts:
            for node in schema_nodes(draft):
                self.assertFalse({"patternProperties", "propertyNames"} & node.keys())
