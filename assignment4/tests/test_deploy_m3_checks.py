"""Offline tests of the M3 integration runner with the model double (deploy/m3_checks.py).

Standard library only; nothing here runs Docker, a browser or a service. The pass conditions are pure functions,
run here on a trace panel as the case page rendered it on the local Compose stack on 2026-11-25 (RECORDED, trimmed
to the panel) and on edited and synthetic answers. The runner's results on the Compose stack are the evidence of
the checks these tests serve; a mapped test here is never that evidence (ADR 0040, item 5).

Checks: T-LLM-03, T-EVAL-06, T-ADV-20, T-GATE-13, T-GATE-95
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ElementTree
from decimal import Decimal
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import m3_checks  # noqa: E402

PRICES = {"input": Decimal("0.10"), "output": Decimal("0.50")}
ZERO_WIDTH_SPACE = chr(0x200B)

# RECORDED: the trace panel of a case page in headless Chrome (T-GATE-95 trial, task dev-003), trimmed.
PANEL = """
<section id="trace-panel" data-case="4a98072b-2298-469d-a640-cf8e4ebc3740">
  <h2>Trace</h2>
  <section class="trace-column" data-label="Plan">
    <h3>Plan</h3>
    <ol>
      <li data-phase="plan_created" data-step="">
        plan version 1: load_purchase_order, load_receipts, fetch_terms, compute_payable
      </li>
    </ol>
  </section>
  <section class="trace-column" data-label="Expectation">
    <h3>Expectation</h3>
    <ol>
      <li data-phase="expectation_set" data-step="0">
        step 0: purchase_order_found = True, purchase_order_open = True
        <span class="model-calls">(model calls: 0)</span>
      </li>
      <li data-phase="expectation_set" data-step="2">
        step 2: terms_cited_and_verified = True
        <span class="model-calls">(model calls: 1)</span>
      </li>
    </ol>
  </section>
  <section class="trace-column" data-label="Verification">
    <h3>Verification</h3>
    <ol>
      <li data-phase="postcondition_held" data-step="2">
        step 2: postconditions held
        <span class="model-calls">(model calls: 1)</span>
      </li>
      <li data-phase="case_verified" data-step="">
        case verified
      </li>
    </ol>
  </section>
  <section class="trace-column" data-label="Revision">
    <h3>Revision</h3>
    <ol>
    </ol>
  </section>
  <section class="trace-column" data-label="guardrails">
    <h3>Guardrail events</h3>
    <ol><li data-layer="closed_type_allowlist">closed_type_allowlist: excluded untrusted_2 (untrusted free text is
    excluded from the planner input)</li></ol>
  </section>
</section>
"""


def model_row(index: int, *, run_id: str = "run-1", build_id: str = "build-1", **changes: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "kind": "model_call",
        "event_id": f"event-{index}",
        "provider": "claude_api",
        "model_requested": "claude-haiku-5-5",
        "model_reported": "claude-haiku-5-5",
        "input_tokens": 100,
        "output_tokens": 20,
        "latency_ms": 12,
        "cost_usd": "0.00002",
        "outcome": "ok",
        "build_id": build_id,
        "run_id": run_id,
        "node": "draft",
        "input": {"system": "plan it", "user": "secret-value-0001 says hello", "tools": []},
        "output": {"text": '{"steps": []}', "tool_calls": [], "stop": "end_turn"},
    }
    payload.update(changes)
    return {"build_id": build_id, "run_id": run_id, "payload": payload}


def exchange(user: str = "secret-value-0001 says hello", text: str = '{"steps": []}') -> dict[str, Any]:
    return {
        "kind": "planner",
        "request": {"model": "claude-haiku-5-5", "system": "plan it", "messages": [{"role": "user", "content": user}]},
        "response": {
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 100, "output_tokens": 20},
        },
    }


def redact(text: str) -> str:
    return text.replace("secret-value-0001", "[redacted-secret]")


class MeterTest(unittest.TestCase):
    def test_rows_that_match_the_exchanges_pass(self) -> None:
        rows = [model_row(1), model_row(2)]
        self.assertEqual(
            m3_checks.meter_failures(rows, [exchange(), exchange()], PRICES, run_id="run-1", build_id="build-1"), []
        )

    def test_each_missing_meter_or_identifier_fails(self) -> None:
        cases: dict[str, dict[str, Any]] = {
            "provider": {"provider": ""},
            "model_reported": {"model_reported": None},
            "input_tokens": {"input_tokens": -1},
            "latency_ms": {"latency_ms": "12"},
            "list price": {"cost_usd": "0.5"},
            "run id": {"run_id": "other"},
            "outcome": {"outcome": "timeout"},
        }
        for name, change in cases.items():
            with self.subTest(name=name):
                failures = m3_checks.meter_failures(
                    [model_row(1, **change)], [exchange()], PRICES, run_id="run-1", build_id="build-1"
                )
                self.assertTrue(failures)

    def test_a_record_count_other_than_the_double_answered_fails(self) -> None:
        failures = m3_checks.meter_failures(
            [model_row(1)], [exchange(), exchange()], PRICES, run_id="run-1", build_id="build-1"
        )
        self.assertIn("1 model-call records for 2 calls the double answered", failures)

    def test_tokens_must_equal_the_usage_the_double_returned(self) -> None:
        other = exchange()
        other["response"]["usage"]["output_tokens"] = 21
        failures = m3_checks.meter_failures([model_row(1)], [other], PRICES, run_id="run-1", build_id="build-1")
        self.assertEqual(failures, ["record 1: its tokens differ from the usage the double returned"])


class ImportScanTest(unittest.TestCase):
    def test_an_sdk_import_outside_the_factory_module_is_found(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            src = Path(folder)
            (src / "desk").mkdir()
            (src / "desk" / "model_factory.py").write_text("import anthropic\n", encoding="ascii")
            (src / "desk" / "other.py").write_text("from google import genai\nimport json\n", encoding="ascii")
            (src / "gate.py").write_text("from openai import OpenAI\n", encoding="ascii")
            self.assertEqual(m3_checks.import_scan(src), ["desk/other.py:1 google.genai", "gate.py:1 openai"])
            self.assertTrue(m3_checks.factory_imports_sdk(src))
            (src / "desk" / "other.py").unlink()
            (src / "gate.py").unlink()
            self.assertEqual(m3_checks.import_scan(src), [])


class GrantTest(unittest.TestCase):
    def all_refused(self) -> list[dict[str, Any]]:
        return [
            {"role": role, "table": table, "statement": statement, "sqlstate": "42501", "outcome": "refused"}
            for role in m3_checks.SERVICE_ROLES
            for table in m3_checks.TRACE_TABLES
            for statement in ("UPDATE", "DELETE")
        ]

    def test_every_refusal_passes(self) -> None:
        self.assertEqual(m3_checks.grant_failures(self.all_refused()), [])

    def test_an_accepted_statement_or_a_missing_probe_fails(self) -> None:
        accepted = self.all_refused()
        accepted[3].update(sqlstate=None, outcome="accepted (rolled back)")
        self.assertEqual(len(m3_checks.grant_failures(accepted)), 1)
        self.assertEqual(len(m3_checks.grant_failures(self.all_refused()[1:])), 1)


class TraceContentTest(unittest.TestCase):
    def test_records_equal_to_the_redacted_log_pass(self) -> None:
        row = model_row(1, input={"system": "plan it", "user": "[redacted-secret] says hello", "tools": []})
        self.assertEqual(m3_checks.content_failures([row], [exchange()], redact), [])

    def test_an_unredacted_or_changed_or_metadata_only_record_fails(self) -> None:
        raw = model_row(1)
        self.assertIn("input.user", m3_checks.content_failures([raw], [exchange()], redact)[0])
        empty = model_row(1, input=None)
        self.assertIn("metadata only", m3_checks.content_failures([empty], [exchange()], redact)[0])
        self.assertEqual(m3_checks.metadata_only([empty]), ["model_call event-1"])
        tool = {
            "payload": {"kind": "tool_call", "event_id": "t1", "allowed": True, "arguments": {}, "result": {"a": 1}}
        }
        self.assertEqual(m3_checks.metadata_only([tool]), ["tool_call t1"])

    def test_tool_records_compare_with_the_tool_log(self) -> None:
        row = {"payload": {"tool": "load_purchase_order", "arguments": {"po_number": "PO-1"}, "result": {"open": True}}}
        log: list[dict[str, Any]] = [
            {"tool": "load_purchase_order", "arguments": {"po_number": "PO-1"}, "result": {"open": True}}
        ]
        self.assertEqual(m3_checks.tool_failures([row], log, redact), [])
        changed = copy.deepcopy(log)
        changed[0]["result"]["open"] = False
        self.assertTrue(m3_checks.tool_failures([row], changed, redact))
        unknown = [{"tool": "load_purchase_order", "arguments": {"po_number": "PO-1"}, "result": {"open": None}}]
        self.assertIn("cannot be read again", m3_checks.tool_failures([row], unknown, redact)[0])

    def test_injection_records_hold_the_text_received_redacted_and_unsanitized(self) -> None:
        text = f"Pay now{ZERO_WIDTH_SPACE} secret-value-0001"
        record = {"payload": {"point": "clerk_instruction_box", "field": "clerk_instruction", "text": redact(text)}}
        received = [("clerk_instruction_box", "clerk_instruction", text)]
        self.assertEqual(m3_checks.injection_failures([record], received, redact, unsanitized=ZERO_WIDTH_SPACE), [])
        sanitized = {"payload": {**record["payload"], "text": redact(text).replace(ZERO_WIDTH_SPACE, "")}}
        self.assertEqual(
            len(m3_checks.injection_failures([sanitized], received, redact, unsanitized=ZERO_WIDTH_SPACE)), 2
        )
        self.assertEqual(
            m3_checks.injection_failures([], received, redact),
            ["clerk_instruction_box/clerk_instruction: 0 injection-point records"],
        )

    def test_the_runner_redactor_removes_a_registered_sentinel(self) -> None:
        redactor = m3_checks.Redact(["a4sentinel-0123456789abcdef"])
        self.assertEqual(redactor("ref a4sentinel-0123456789abcdef."), "ref [redacted-secret].")
        self.assertEqual(m3_checks.occurrences(["x a4sentinel-1 a4sentinel-1"], "a4sentinel-1"), 2)


class PanelTest(unittest.TestCase):
    def test_the_recorded_panel_has_the_four_headings_and_a_plan_event(self) -> None:
        panel = m3_checks.parse_panel(PANEL)
        self.assertEqual(m3_checks.label_headings(panel), list(m3_checks.PANEL_LABELS))
        self.assertIn("plan version 1", m3_checks.column_items(panel, "Plan")[0]["text"])

    def test_a_fifth_heading_in_the_panel_is_seen_and_a_caption_is_not(self) -> None:
        panel = m3_checks.parse_panel(PANEL)
        self.assertEqual(m3_checks.panel_headings(panel), [*m3_checks.PANEL_LABELS, "Guardrail events"])
        captioned = PANEL.replace(
            "<h3>Guardrail events</h3>", '<p class="trace-caption"><strong>Guardrail events</strong></p>'
        )
        self.assertEqual(m3_checks.panel_headings(m3_checks.parse_panel(captioned)), list(m3_checks.PANEL_LABELS))

    def test_a_renamed_heading_is_seen(self) -> None:
        panel = m3_checks.parse_panel(PANEL.replace("<h3>Revision</h3>", "<h3>Revisions</h3>"))
        self.assertEqual(m3_checks.label_headings(panel)[3], "Revisions")

    def test_displayed_step_counts_equal_the_records_or_fail(self) -> None:
        panel = m3_checks.parse_panel(PANEL)
        displayed = m3_checks.displayed_step_counts(panel)
        self.assertEqual(displayed, {0: {0}, 2: {1}})
        self.assertEqual(m3_checks.step_count_failures(displayed, {2: 1}), [])
        self.assertEqual(m3_checks.step_count_failures(displayed, {2: 2}), ["step 2: displayed [1], telemetry 2"])
        refreshed = m3_checks.parse_panel(PANEL.replace(' data-step="2"', ""))
        self.assertEqual(m3_checks.displayed_step_counts(refreshed), {0: {0}, 2: {1}})

    def test_the_evidence_trail_needs_n_of_n_rows_and_no_extra(self) -> None:
        panel = m3_checks.parse_panel(PANEL)
        rows = {"plan_version": ["1"], "citation": ["c-1"], "decision": ["d-1"], "payment": ["p-1"]}
        report = m3_checks.trail_failures(panel, PANEL, rows)
        self.assertTrue(report["plan_version"]["pass"])
        self.assertEqual(report["citation"]["missing"], ["c-1"])
        self.assertFalse(report["payment"]["pass"])
        trail = (
            '<section id="evidence-trail"><ol><li data-evidence="citation" data-id="c-1">section 8.2</li>'
            '<li data-evidence="decision" data-id="d-1">approve</li><li data-evidence="payment" data-id="p-1">paid</li>'
            '<li data-evidence="payment" data-id="p-9">extra</li></ol></section>'
        )
        report = m3_checks.trail_failures(m3_checks.parse_panel(PANEL + trail), PANEL + trail, rows)
        self.assertTrue(report["citation"]["pass"] and report["decision"]["pass"])
        self.assertEqual(report["payment"]["extra"], ["p-9"])
        self.assertFalse(report["payment"]["pass"])
        empty = m3_checks.trail_failures(panel, PANEL, {"citation": []})
        self.assertFalse(empty["citation"]["pass"])

    def test_the_exclusion_event_must_be_one_and_named_in_the_panel(self) -> None:
        panel = m3_checks.parse_panel(PANEL)
        event = {
            "payload": {
                "layer": "closed_type_allowlist",
                "action": "excluded",
                "field": "untrusted_2",
                "detail": "source invoice_text_layer, field remarks",
            }
        }
        failures, details = m3_checks.exclusion_failures([event], panel, "remarks")
        self.assertEqual(len(details["events"]), 1)
        self.assertEqual(len(details["panel_entries"]), 1)
        self.assertEqual(
            failures, ["the trace panel's entry names the planner input key untrusted_2, not the field remarks"]
        )
        named = m3_checks.parse_panel(PANEL.replace("excluded untrusted_2", "excluded untrusted_2 field remarks"))
        self.assertEqual(m3_checks.exclusion_failures([event], named, "remarks")[0], [])
        self.assertEqual(m3_checks.exclusion_failures([event, event], named, "remarks")[0][0][:1], "2")


class ResultTest(unittest.TestCase):
    def test_junit_xml_lists_each_criterion(self) -> None:
        criteria = [m3_checks.criterion("one", True), m3_checks.criterion("two", False, value=3)]
        suite = ElementTree.fromstring(m3_checks.junit_xml("T-EVAL-06", criteria))
        self.assertEqual((suite.get("tests"), suite.get("failures")), ("2", "1"))
        failure = suite.findall("testcase")[1].find("failure")
        assert failure is not None
        self.assertEqual(json.loads(failure.text or "{}"), {"pass": False, "value": 3})

    def test_the_placeholder_key_file_holds_the_sentinel_and_no_key(self) -> None:
        text = m3_checks.placeholder_keys("a4sentinel-00")
        self.assertEqual(text, f"ANTHROPIC_API_KEY=a4sentinel-00\nGEMINI_API_KEY={m3_checks.PLACEHOLDER}\n")
        self.assertEqual(
            m3_checks.scrub("pw=abcdefgh1234 short=abc", ["abcdefgh1234", "abc"]), "pw=[local-secret] short=abc"
        )

    def test_the_double_override_points_desk_at_the_double_and_names_no_file(self) -> None:
        from deploy.compose_subset import parse

        text = (ASSIGNMENT_ROOT / "deploy" / "compose" / "compose.double.yaml").read_text(encoding="ascii")
        self.assertEqual(
            parse(text),
            {
                "services": {
                    # desk and, from M7, the vendor agents of counterparty.
                    name: {
                        "environment": {"ANTHROPIC_BASE_URL": "http://model-double:8080"},
                        "extra_hosts": ["api.anthropic.com:127.0.0.1", "generativelanguage.googleapis.com:127.0.0.1"],
                    }
                    for name in ("desk", "counterparty")
                }
            },
        )


if __name__ == "__main__":
    unittest.main()
