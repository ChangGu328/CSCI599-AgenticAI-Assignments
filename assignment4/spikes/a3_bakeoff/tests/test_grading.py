"""The gate of one reply: a schema-valid tool call or structured output, checked against the full drafts."""

import json
from typing import Any, cast

from ..cases import DEFAULT_CASES_PATH, StructuredCase, ToolCase, load_cases
from ..grading import Grader, parse_json_document
from ..providers import Halt, ModelReply, ToolCall, Usage
from ..schemas import OUTPUT_SCHEMAS, TOOL_SETS
from .fakes import VALID_OUTPUTS, VALID_TOOL_ARGUMENTS, OfflineTestCase, text_reply, tool_reply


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
