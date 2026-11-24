"""The draft schemas, their portable copies, the 50 synthetic cases and the request each attempt sends.

Checks: T-LLM-01
"""

import json
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from ..cases import (
    CLAUDE_STRICT,
    DEFAULT_CASES_PATH,
    FEEDBACK_REASON_LIMIT,
    PORTABLE,
    TOOL_PASS_RULE,
    StructuredCase,
    ToolCase,
    build_request,
    feedback_text,
    load_cases,
    style_for,
)
from ..config import DEFAULT_CONFIG_PATH, ConfigError, load_config
from ..providers import claude_strict_schema
from ..schemas import EXCEPTION_CLASSES, OUTPUT_SCHEMAS, TOOL_SETS, UNPORTABLE_KEYWORDS, portable, schemas_digest
from .fakes import OfflineTestCase


def all_drafts() -> Iterator[tuple[str, dict[str, Any]]]:
    for tools in TOOL_SETS.values():
        for tool in tools:
            yield tool.name, tool.parameters
    yield from OUTPUT_SCHEMAS.items()


def schema_nodes(schema: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every subschema of a draft, following the keywords that the drafts use to nest schemas."""
    yield schema
    for subschema in schema.get("properties", {}).values():
        yield from schema_nodes(subschema)
    if "items" in schema:
        yield from schema_nodes(schema["items"])
    for branch in schema.get("oneOf", []) + schema.get("anyOf", []):
        yield from schema_nodes(branch)


class SchemaTest(OfflineTestCase):
    def test_every_draft_is_a_valid_json_schema(self) -> None:
        for name, schema in all_drafts():
            with self.subTest(name):
                Draft202012Validator.check_schema(schema)

    def test_tool_names_are_unique_across_the_tool_sets(self) -> None:
        names = [tool.name for tools in TOOL_SETS.values() for tool in tools]
        self.assertEqual(len(names), len(set(names)))

    def test_the_portable_copy_keeps_only_the_documented_keywords(self) -> None:
        for name, schema in all_drafts():
            for node in schema_nodes(portable(schema)):
                with self.subTest(name):
                    self.assertFalse(UNPORTABLE_KEYWORDS & node.keys())
                    self.assertNotIn("oneOf", node)
                    self.assertNotIn("const", node)

    def test_the_portable_copy_turns_const_into_a_one_value_enum(self) -> None:
        branches = portable(OUTPUT_SCHEMAS["case_plan"])["properties"]["steps"]["items"]["anyOf"]
        kinds = [branch["properties"]["kind"] for branch in branches]
        self.assertIn({"type": "string", "enum": ["load_purchase_order"]}, kinds)

    def test_every_format_that_the_portable_copy_drops_is_stated_in_a_description(self) -> None:
        for name, schema in all_drafts():
            for node in schema_nodes(schema):
                if UNPORTABLE_KEYWORDS & node.keys():
                    with self.subTest(name):
                        self.assertTrue(node.get("description"))

    def test_the_schema_digest_is_stable(self) -> None:
        self.assertEqual(schemas_digest(), schemas_digest())
        self.assertEqual(len(schemas_digest()), 64)


class CaseFileTest(OfflineTestCase):
    def test_fifty_cases_with_unique_ids_cover_both_modes_and_every_exception_class(self) -> None:
        case_file, digest = load_cases(DEFAULT_CASES_PATH)
        self.assertEqual(len(digest), 64)
        self.assertEqual(len(case_file.cases), 50)
        self.assertEqual(len({case.id for case in case_file.cases}), 50)
        self.assertEqual(sum(isinstance(case, ToolCase) for case in case_file.cases), 26)
        self.assertEqual(sum(isinstance(case, StructuredCase) for case in case_file.cases), 24)
        self.assertEqual({case.topic for case in case_file.cases}, set(EXCEPTION_CLASSES))
        schemas = {case.output_schema for case in case_file.cases if isinstance(case, StructuredCase)}
        self.assertEqual(schemas, set(OUTPUT_SCHEMAS))

    def test_the_case_file_is_ascii(self) -> None:
        self.assertTrue(DEFAULT_CASES_PATH.read_bytes().isascii())

    def test_a_case_with_an_unknown_tool_set_is_refused(self) -> None:
        document = json.loads(DEFAULT_CASES_PATH.read_text(encoding="utf-8"))
        document["cases"][0]["tool_set"] = "browser"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cases.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ConfigError, "unknown tool set"):
                load_cases(path)

    def test_an_unknown_case_id_is_a_config_error(self) -> None:
        case_file, _ = load_cases(DEFAULT_CASES_PATH)
        with self.assertRaisesRegex(ConfigError, "Z99"):
            case_file.case("Z99")


class RequestTest(OfflineTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.case_file, _ = load_cases(DEFAULT_CASES_PATH)

    def test_a_tool_case_offers_its_tool_set_as_portable_schemas_and_names_its_tool(self) -> None:
        case = self.case_file.case("R01")
        request = build_request(self.case_file, case)
        self.assertEqual([tool.name for tool in request.tools], [tool.name for tool in TOOL_SETS["retrieval"]])
        self.assertEqual(
            {tool.name: tool.parameters for tool in request.tools},
            {tool.name: portable(tool.parameters) for tool in TOOL_SETS["retrieval"]},
        )
        self.assertIsNone(request.output_schema)
        self.assertIn(self.case_file.tool_instruction, request.system)
        self.assertNotIn("pattern", json.dumps([tool.parameters for tool in request.tools]))
        self.assertEqual(request.user, f"{case.prompt}\n\nUse the search_contracts tool.")

    def test_a_structured_case_states_the_full_schema_and_sends_the_portable_copy(self) -> None:
        request = build_request(self.case_file, self.case_file.case("S01"))
        self.assertEqual(request.tools, ())
        self.assertEqual(request.output_name, "invoice_reading")
        self.assertEqual(request.output_schema, portable(OUTPUT_SCHEMAS["invoice_reading"]))
        self.assertIn('"pattern"', request.system)

    def test_a_retry_appends_the_note_to_the_case_text(self) -> None:
        case = self.case_file.case("P01")
        assert isinstance(case, ToolCase)
        note = feedback_text("the reply called no tool")
        request = build_request(self.case_file, case, note)
        self.assertEqual(request.user, f"{case.prompt}\n\nUse the {case.expected_tool} tool.\n\n{note}")
        self.assertIn("the reply called no tool", note)
        structured = self.case_file.case("S01")
        self.assertEqual(build_request(self.case_file, structured, note).user, f"{structured.prompt}\n\n{note}")

    def test_the_retry_note_is_bounded(self) -> None:
        note = feedback_text("~" * (FEEDBACK_REASON_LIMIT * 3))
        self.assertEqual(note.count("~"), FEEDBACK_REASON_LIMIT - 3)
        self.assertIn("~...", note)

    def test_the_claude_style_names_the_expected_tool_and_sends_strict_schemas(self) -> None:
        case = self.case_file.case("P01")
        assert isinstance(case, ToolCase)
        note = feedback_text("the reply called no tool")
        request = build_request(self.case_file, case, note, CLAUDE_STRICT)
        self.assertEqual(request.user, f"{case.prompt}\n\nUse the {case.expected_tool} tool.\n\n{note}")
        drafts = {tool.name: tool.parameters for tool in TOOL_SETS[case.tool_set]}
        self.assertEqual(
            {tool.name: tool.parameters for tool in request.tools},
            {name: claude_strict_schema(schema) for name, schema in drafts.items()},
        )
        structured = build_request(self.case_file, self.case_file.case("S01"), style=CLAUDE_STRICT)
        self.assertEqual(structured.user, self.case_file.case("S01").prompt)
        self.assertEqual(structured.output_schema, claude_strict_schema(OUTPUT_SCHEMAS["invoice_reading"]))
        self.assertEqual(build_request(self.case_file, case), build_request(self.case_file, case, style=PORTABLE))

    def test_each_route_has_its_style_and_both_ask_every_case_in_the_same_words(self) -> None:
        config, _ = load_config(DEFAULT_CONFIG_PATH)
        styles = {candidate.provider: style_for(candidate) for candidate in config.candidates}
        self.assertEqual(styles, {"gemini_api": PORTABLE, "claude_api": CLAUDE_STRICT})
        self.assertEqual((PORTABLE.tool_pass_rule, CLAUDE_STRICT.tool_pass_rule), (TOOL_PASS_RULE, TOOL_PASS_RULE))
        self.assertIn("one call is the expected tool", TOOL_PASS_RULE)
        self.assertIn("no forced function-calling mode", PORTABLE.description)
        for case in self.case_file.cases:
            portable_request = build_request(self.case_file, case)
            strict_request = build_request(self.case_file, case, style=CLAUDE_STRICT)
            with self.subTest(case=case.id):
                self.assertEqual(strict_request.user, portable_request.user)
                self.assertEqual(strict_request.system, portable_request.system)
                if isinstance(case, ToolCase):
                    self.assertTrue(portable_request.user.endswith(f"\n\nUse the {case.expected_tool} tool."))
