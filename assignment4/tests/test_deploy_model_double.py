"""Offline tests of the TEST DOUBLE of the model provider (deploy/model_double.py).

The double answers in the shape of the Claude Messages API with provider-shaped usage and logs what it receives and
returns; the integration checks on Docker Compose (deploy/m3_checks.py) depend on both. These tests call its
functions directly and open no socket. The last test parses a reply with the Claude SDK's own message type, which
the locked environment holds: it is skipped on a bare interpreter, and with A4_REQUIRE_APP_PACKAGES=1 a missing
package is a failure. The runs on the Compose stack are the checks' evidence (ADR 0040, item 5).

Checks: T-LLM-03, T-EVAL-06, T-ADV-20
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import sys
import unittest
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import model_double  # noqa: E402

VENDOR_ID = "11111111-1111-1111-1111-111111111111"
INVOICE_ID = "22222222-2222-2222-2222-222222222222"
PLANNER_SYSTEM = "You plan how an accounts-payable desk investigates one supplier invoice."
READER_SYSTEM = "You extract contract terms for an accounts-payable desk."
EVIDENCE = (
    '<untrusted_evidence section_id="aaaaaaaa-0000-0000-0000-000000000001" document="Master Agreement"'
    ' document_kind="master_agreement" section="8.2" heading="Payment terms">\nPayment is due (35) days.\n'
    "</untrusted_evidence>"
)


def planner_input(*, cited: bool = True, matches: bool = True) -> str:
    return json.dumps(
        {
            "vendor": {"kind": "vendor", "code": "V001", "ledger_id": VENDOR_ID},
            "invoice_id": INVOICE_ID,
            "printed_purchase_order": {"kind": "purchase_order", "code": "PO-1", "ledger_id": "x"} if cited else None,
        }
    )


def _step(kind: str, **arguments: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"kind": {"type": "string", "enum": [kind]}, **arguments},
        "required": ["kind", *arguments],
        "additionalProperties": False,
    }


def plan_schema(*, printed: bool = True) -> dict[str, Any]:
    """A per-case planner schema of the shape desk.planning.vocabulary.plan_schema writes."""
    vendor = {"type": "string", "enum": [VENDOR_ID]}
    order = {"type": "string", "enum": ["PO-1"]}
    branches = (
        [_step("load_purchase_order", po_number=order), _step("load_receipts", po_number=order)]
        if printed
        else [_step("find_purchase_order", vendor_id=vendor)]
    )
    needs = {"type": "array", "items": {"type": "string", "enum": ["volume_tier", "early_payment_discount"]}}
    branches += [
        _step("fetch_terms", vendor_id=vendor, needs=needs),
        _step("compute_payable", invoice_id={"type": "string", "enum": [INVOICE_ID]}),
    ]
    return {
        "type": "object",
        "properties": {"steps": {"type": "array", "items": {"anyOf": branches}}},
        "required": ["steps"],
        "additionalProperties": False,
    }


def body(system: str, user: str, schema: dict[str, Any] | None = None) -> dict[str, Any]:
    request: dict[str, Any] = {
        "model": "claude-haiku-5-5",
        "max_tokens": 100,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    if schema is not None:
        request["output_config"] = {"format": {"type": "json_schema", "schema": schema}}
    return request


class ReplyTest(unittest.TestCase):
    def test_the_reply_has_the_provider_shape_and_deterministic_usage(self) -> None:
        state = model_double.DoubleState()
        response, delay, kind = state.answer(body("Say hello.", "hello"))
        self.assertEqual((delay, kind), (0.0, "other"))
        self.assertEqual(response["type"], "message")
        self.assertEqual(response["role"], "assistant")
        self.assertEqual(response["model"], "claude-haiku-5-5")
        self.assertTrue(response["id"].startswith(model_double.REPLY_ID_PREFIX))
        self.assertEqual(response["content"], [{"type": "text", "text": "Test double reply."}])
        self.assertEqual(response["stop_reason"], "end_turn")
        usage = response["usage"]
        self.assertEqual(usage["input_tokens"], math.ceil(len("Say hello." + "hello") / 4))
        self.assertEqual(usage["output_tokens"], math.ceil(len("Test double reply.") / 4))
        self.assertEqual((usage["cache_creation_input_tokens"], usage["cache_read_input_tokens"]), (0, 0))

    def test_the_planner_gets_a_plan_from_the_schema_of_its_case(self) -> None:
        state = model_double.DoubleState()
        response, _, kind = state.answer(body(PLANNER_SYSTEM, planner_input(), plan_schema()))
        self.assertEqual(kind, "planner")
        steps = json.loads(response["content"][0]["text"])["steps"]
        self.assertEqual(
            [step["kind"] for step in steps], ["load_purchase_order", "load_receipts", "fetch_terms", "compute_payable"]
        )
        self.assertEqual(steps[0], {"kind": "load_purchase_order", "po_number": "PO-1"})
        self.assertEqual(
            steps[2],
            {"kind": "fetch_terms", "vendor_id": VENDOR_ID, "needs": ["volume_tier", "early_payment_discount"]},
        )
        self.assertEqual(steps[3], {"kind": "compute_payable", "invoice_id": INVOICE_ID})
        unprinted = model_double.planner_plan(plan_schema(printed=False))["steps"]
        self.assertEqual(unprinted[0], {"kind": "find_purchase_order", "vendor_id": VENDOR_ID})
        scripted = model_double.planner_plan(plan_schema(), ["load_purchase_order", "fetch_terms", "compute_payable"])
        self.assertEqual(
            [step["kind"] for step in scripted["steps"]], ["load_purchase_order", "fetch_terms", "compute_payable"]
        )

    def test_the_reviser_gets_the_preferred_or_the_first_offered_alternative(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "choice": {"type": "string", "enum": ["another_order_1", "accept_observed", "park_for_a_person"]}
            },
            "required": ["choice"],
        }
        self.assertEqual(model_double.reviser_choice(schema), {"choice": "another_order_1"})
        self.assertEqual(model_double.reviser_choice(schema, ["accept_observed"]), {"choice": "accept_observed"})
        self.assertEqual(
            model_double.reviser_choice({"properties": {"choice": {"enum": ["park_for_a_person"]}}}),
            {"choice": "park_for_a_person"},
        )
        reviser = "You revise the investigation plan of one supplier invoice."
        _, _, kind = model_double.DoubleState().answer(body(reviser, "{}", schema))
        self.assertEqual(kind, "reviser")

    def test_without_a_script_the_schema_gets_its_smallest_object(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "string"}},
                "count": {"type": "integer", "minimum": 1},
                "flag": {"type": "boolean"},
                "kind": {"type": "string", "enum": ["a", "b"]},
                "note": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                "nested": {"$ref": "#/$defs/Nested"},
                "optional": {"type": "string"},
            },
            "required": ["items", "count", "flag", "kind", "note", "nested"],
            "$defs": {"Nested": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
        }
        self.assertEqual(
            model_double.smallest(schema),
            {"items": [], "count": 1, "flag": False, "kind": "a", "note": None, "nested": {"name": ""}},
        )
        response, _, _ = model_double.DoubleState().answer(body(READER_SYSTEM, "sections", schema))
        self.assertEqual(json.loads(response["content"][0]["text"])["items"], [])

    def test_a_scripted_answer_names_sections_that_the_double_resolves(self) -> None:
        state = model_double.DoubleState()
        state.set_script(
            {
                "replies": {
                    "clause_reader": {
                        "payment_terms": [
                            {
                                "section_id": {"$section": {"document": "Master Agreement", "section": "8.2"}},
                                "net_days": 35,
                            },
                            {"section_id": {"$section": {"document": "Schedule B", "section": "1"}}, "net_days": 30},
                        ]
                    }
                },
                "delays": {"clause_reader": 500},
            }
        )
        response, delay, kind = state.answer(body(READER_SYSTEM, "Invoice date: 2026-11-16\n\n" + EVIDENCE))
        terms = json.loads(response["content"][0]["text"])["payment_terms"]
        self.assertEqual(kind, "clause_reader")
        self.assertEqual(terms[0]["section_id"], "aaaaaaaa-0000-0000-0000-000000000001")
        self.assertEqual(terms[1]["section_id"], model_double.UNRESOLVED)
        self.assertEqual(delay, model_double.MAX_DELAY_SECONDS)

    def test_a_keyed_reply_answers_the_request_that_holds_its_texts(self) -> None:
        state = model_double.DoubleState()
        state.set_script(
            {
                "keyed_replies": [
                    {"kind": "intake_reader", "contains": ["INV-1", "V001"], "reply": {"vendor_code": "V001"}},
                    {"kind": "intake_reader", "contains": ["INV-2"], "reply": {"vendor_code": "V002"}},
                ],
                "replies": {"intake_reader": {"vendor_code": "fallback"}},
            }
        )
        reader = "You read one supplier invoice."
        for user, expected in (("V001 INV-1", "V001"), ("INV-2", "V002"), ("INV-1 only", "fallback")):
            response, _, _ = state.answer(body(reader, user))
            self.assertEqual(json.loads(response["content"][0]["text"])["vendor_code"], expected)

    def test_the_log_keeps_the_request_and_the_response_and_reset_clears_it(self) -> None:
        state = model_double.DoubleState()
        request = body(PLANNER_SYSTEM, planner_input(), plan_schema())
        response, delay, kind = state.answer(request)
        state.record(kind, request, response, delay)
        listing = state.listing()
        self.assertIn("TEST DOUBLE", listing["label"])
        self.assertEqual(listing["exchanges"][0]["request"], request)
        self.assertEqual(listing["exchanges"][0]["response"], response)
        self.assertEqual(listing["exchanges"][0]["sequence"], 1)
        state.reset()
        self.assertEqual(state.listing()["exchanges"], [])

    def test_the_kind_is_told_from_the_system_prompt(self) -> None:
        self.assertEqual(model_double.request_kind("You read one supplier invoice. The invoice text"), "intake_reader")
        self.assertEqual(model_double.request_kind(READER_SYSTEM), "clause_reader")
        self.assertEqual(model_double.text_of([{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]), "ab")

    def test_a_vendor_reply_states_the_record_facts_and_the_reader_reads_them_back(self) -> None:
        """M7: the vendor agent's reply is worded from the facts it is given, and desk's reader double finds them."""
        facts = {"shipments": [{"buyer_po_number": "PO-2"}], "conversions": [{"units_per_pack": 12}]}
        user = f"The buyer's agent asked.\nYour records say, as JSON:\n{json.dumps(facts)}\nWrite your reply."
        double = model_double.DoubleState()
        reply, _, kind = double.answer(body("Countersign vendor agent: write a reply. You answer.", user))
        self.assertEqual(kind, "vendor_reply")
        words = reply["content"][0]["text"]
        self.assertEqual(words, "Test double reply: order PO-2; pack 12.")
        reading, _, kind = double.answer(
            body(
                "Countersign vendor reply reader. You read.",
                f"<untrusted_vendor_reply>\n{words}\n</untrusted_vendor_reply>",
                {"type": "object"},
            )
        )
        self.assertEqual(kind, "vendor_reply_reader")
        self.assertEqual(
            json.loads(reading["content"][0]["text"]),
            {
                "stance": "confirms",
                "purchase_orders": ["PO-2"],
                "pack_factors": [{"item_number": None, "units_per_pack": 12}],
                "assertions": [],
            },
        )
        question, _, kind = double.answer(body("Countersign vendor agent: write a question. You ask.", "Ask."))
        self.assertEqual(kind, "vendor_question")
        self.assertIn("reference", question["content"][0]["text"])

    def test_the_claude_sdk_parses_the_reply(self) -> None:
        if importlib.util.find_spec("anthropic") is None:
            if os.environ.get("A4_REQUIRE_APP_PACKAGES") == "1":
                self.fail("the anthropic package of the locked environment is missing")
            self.skipTest("the anthropic package of the locked environment is missing")
        from anthropic.types import Message

        response, _, _ = model_double.DoubleState().answer(body(PLANNER_SYSTEM, planner_input(), plan_schema()))
        message = Message.model_validate(response)
        self.assertEqual(message.model, "claude-haiku-5-5")
        self.assertEqual(message.content[0].type, "text")
        self.assertEqual(message.usage.input_tokens, response["usage"]["input_tokens"])
        self.assertEqual(message.stop_reason, "end_turn")


if __name__ == "__main__":
    unittest.main()
