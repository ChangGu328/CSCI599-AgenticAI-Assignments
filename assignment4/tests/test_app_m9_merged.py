"""The pure parts of the T-GATE-97 runner (deploy/m9_merged.py) on crafted rows: the merged-path scan, the conditions
of T-PLAN-11 on the merged build, the meter's bounds and the result rules (a dry run never passes). Nothing here runs
Docker or calls a model; the evidence of the check is the live run's own record (ADR 0040, item 5).

Checks: T-GATE-97
"""

from __future__ import annotations

import copy
import sys
import time
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401  (puts src/ on the path, or skips without the locked packages)

ASSIGNMENT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import m6_checks, m6_seam, m9_merged  # noqa: E402

MODEL = "claude-pinned-model"
CASE = "c-1"
LIVE_STACK = {
    "provider_mode": m9_merged.PROVIDER_MODE_LIVE,
    "base_url_overrides": {},
    "model_double_container": False,
    "double_exchanges": 0,
    "test_wiring": m9_merged.PRODUCTION_IMAGE_WIRING,
}


def call(node: str, *, reported: str | None = MODEL, outcome: str = "ok") -> dict[str, Any]:
    return {
        "trace_table": "telemetry.model_calls",
        "id": f"m-{node}",
        "payload": {"node": node, "outcome": outcome, "model_requested": MODEL, "model_reported": reported},
    }


def event(node: str, **payload: Any) -> dict[str, Any]:
    return {"trace_table": "telemetry.trace_events", "id": f"e-{node}", "payload": {"node": node, **payload}}


DECISION = {
    "trace_table": "telemetry.tool_calls",
    "id": "t-decision",
    "payload": {"node": "decision", "tool": "record_decision"},
}


def trace() -> dict[str, Any]:
    """One case's trace in deploy/m8_live.case_trace's shape: planner, reviser, vendor contact, approval wait."""
    return {
        "case_id": CASE,
        "trace": [
            call("draft"),
            event("dispatch"),
            {"trace_table": "telemetry.tool_calls", "id": "t-1", "payload": {"node": "vendor_contact_and_wait"}},
            event("check"),
            call("replan"),
            event("interrupt"),
            DECISION,
            event("interrupt"),
        ],
        "a2a_frames": [{"frame_id": "f-1"}],
        "vendor_agent_events": [
            {
                "event_id": "v-1",
                "kind": "model_call",
                "task_id": "task-1",
                "payload": {"outcome": "ok", "model_requested": "vendor-model", "model_reported": "vendor-model"},
            }
        ],
    }


PLANS = {CASE: [{"version": 1, "written_by": "planner"}, {"version": 2, "written_by": "reviser"}]}
REQUIRED = frozenset({"draft", "replan", "vendor_contact_and_wait", "interrupt"})


def scan(traces: list[dict[str, Any]] | None = None, plans: Any = None, **options: Any) -> dict[str, Any]:
    return m9_merged.merged_scan(
        traces if traces is not None else [trace()],
        plans if plans is not None else PLANS,
        required=options.pop("required", REQUIRED),
        routes=options.pop("routes", [MODEL]),
        vendor_routes=options.pop("vendor_routes", ["vendor-model"]),
        doubles=options.pop("doubles", LIVE_STACK),
        **options,
    )


def failed(result: dict[str, Any]) -> list[str]:
    return [item["name"] for item in result["criteria"] if not item["pass"]]


class MergedScanTest(unittest.TestCase):
    def test_a_merged_trace_on_a_live_stack_passes(self) -> None:
        result = scan()
        self.assertTrue(result["pass"], failed(result))
        self.assertIn("vendor_contact_and_wait", result["nodes_seen"])
        self.assertIn("m-draft", result["trace_ids"])
        self.assertIn("v-1", result["trace_ids"])

    def test_a_missing_merged_node_fails(self) -> None:
        case = trace()
        case["trace"] = [row for row in case["trace"] if row["payload"].get("node") != "vendor_contact_and_wait"]
        self.assertEqual(failed(scan([case])), ["the merged nodes ran"])

    def test_an_approval_wait_without_a_resume_after_the_decision_fails(self) -> None:
        name = "the approval wait resumed: interrupt ran again after a recorded decision"
        case = trace()
        case["trace"] = case["trace"][:-1]
        self.assertEqual(failed(scan([case])), [name])
        case["trace"] = [row for row in case["trace"] if row is not DECISION]
        self.assertEqual(failed(scan([case])), [name])
        self.assertTrue(scan([case], required=REQUIRED - {"interrupt"})["pass"])

    def test_a_stub_node_name_fails(self) -> None:
        case = trace()
        case["trace"].append(event("park_without_replan"))
        self.assertEqual(failed(scan([case])), ["0 stub node names"])

    def test_a_double_reply_id_or_a_stub_label_fails(self) -> None:
        for text in ("msg_testdouble_00001", "M3 stub", "TEST DOUBLE of the model provider", "test-only wiring: x"):
            case = trace()
            case["trace"].append(event("check", summary=text))
            self.assertEqual(failed(scan([case])), ["0 stub or labelled-double markers in the traces and plans"], text)
        plans = copy.deepcopy(PLANS)
        plans[CASE][1]["plan"] = {"note": "M3 stub"}
        self.assertEqual(failed(scan(plans=plans)), ["0 stub or labelled-double markers in the traces and plans"])

    def test_a_model_id_other_than_the_pinned_route_fails(self) -> None:
        case = trace()
        case["trace"][0] = call("draft", reported="another-model")
        self.assertEqual(
            failed(scan([case])), ["every model-call record reports the provider's model id of a pinned route"]
        )
        self.assertEqual(
            failed(scan(routes=["other-route"])),
            ["every model-call record reports the provider's model id of a pinned route"],
        )

    def test_a_vendor_model_id_off_the_vendor_pins_fails(self) -> None:
        """The vendor agents' calls are compared with counterparty's pinned routes, not only checked for a value."""
        name = "every model-call record reports the provider's model id of a pinned route"
        self.assertEqual(failed(scan(vendor_routes=["another-vendor-model"])), [name])
        case = trace()
        case["vendor_agent_events"][0]["payload"]["model_reported"] = "vendor-model-2"
        self.assertEqual(failed(scan([case])), [name])
        self.assertEqual(failed(scan(vendor_routes=[])), [name])

    def test_the_vendor_pins_are_read_from_counterparty_routes(self) -> None:
        pins = m9_merged.vendor_routes()
        self.assertEqual(len(pins), 2)
        self.assertTrue(all(pin and pin == pin.strip() for pin in pins))

    def test_a_failed_call_is_not_counted_as_a_wrong_model(self) -> None:
        case = trace()
        case["trace"].append(call("draft", reported=None, outcome="timeout"))
        self.assertTrue(scan([case])["pass"])

    def test_a_double_on_the_stack_or_test_wiring_fails(self) -> None:
        name = "0 labelled doubles or test-only wiring on the stack and on the row's paths"
        for change in (
            {"provider_mode": "nondefault_provider_endpoint"},
            {"base_url_overrides": {"desk": ["ANTHROPIC_BASE_URL"]}},
            {"model_double_container": True},
            {"double_exchanges": 3},
            {"test_wiring": "present: evaluation image"},
        ):
            self.assertEqual(failed(scan(doubles={**LIVE_STACK, **change})), [name], change)
        self.assertEqual(failed(scan(test_wiring=["A4_PLANNER_DOUBLE=credit-memo-topic"])), [name])

    def test_a_draft_not_written_by_the_planner_fails(self) -> None:
        plans = {CASE: [{"version": 1, "written_by": "code"}, {"version": 2, "written_by": "reviser"}]}
        self.assertEqual(
            failed(scan(plans=plans)),
            ["every case's first plan version was written by the planner from a model call of its trace"],
        )
        case = trace()
        case["trace"] = case["trace"][1:]
        self.assertIn(
            "every case's first plan version was written by the planner from a model call of its trace",
            failed(scan([case])),
        )

    def test_a_row_that_needs_a_revision_fails_without_one_by_the_reviser(self) -> None:
        plans = {CASE: [{"version": 1, "written_by": "planner"}, {"version": 2, "written_by": "code"}]}
        self.assertEqual(failed(scan(plans=plans)), ["a revision was written by the reviser"])
        self.assertTrue(scan(plans=plans, required=REQUIRED - {"replan"})["pass"])

    def test_combined_scans_spread_the_nodes_and_keep_each_part(self) -> None:
        first = trace()
        first["trace"] = [row for row in first["trace"] if row["payload"].get("node") != "vendor_contact_and_wait"]
        second = trace()
        parts = {"a": scan([first], required=frozenset()), "b": scan([second], required=frozenset())}
        combined = m9_merged.combine_scans(parts, REQUIRED)
        assert combined is not None
        self.assertTrue(combined["pass"], failed(combined))
        parts["b"] = scan([second], required=frozenset(), test_wiring=["x"])
        combined = m9_merged.combine_scans(parts, REQUIRED)
        assert combined is not None
        self.assertFalse(combined["pass"])
        self.assertIsNone(m9_merged.combine_scans({}, REQUIRED))


def recheck(index: int, kind: str, predicate: str, held: bool = True) -> dict[str, Any]:
    return {
        "step_index": index,
        "data": {
            "step_kind": kind,
            "predicates": [{"predicate": predicate, "expected": True, "before": True, "observed": held, "held": held}],
        },
    }


PREFIX = [
    {"index": 0, "kind": "load_purchase_order", "expects": [{"predicate": "purchase_order_open", "expected": True}]},
    {"index": 1, "kind": "fetch_terms", "expects": [{"predicate": "terms_cited_and_verified", "expected": True}]},
]


def arm(name: str) -> dict[str, Any]:
    events = [
        recheck(0, "load_purchase_order", "purchase_order_open", name != "changed"),
        recheck(1, "fetch_terms", "terms_cited_and_verified"),
    ]
    found: dict[str, Any] = {
        "checkpoint_next": ["vendor_contact_and_wait"],
        "case_status": "open",
        "tick_item": {"resumed": "from its last checkpoint"},
        "coverage": m9_merged.recheck_coverage(PREFIX, events),
        "world_change_mismatches": [],
        "model_calls_during_recheck": 0,
        "frames_during_recheck": 0,
    }
    if name == "changed":
        found["change"] = {"step_index": 0, "predicate": "purchase_order_open"}
        found["world_change_mismatches"] = [
            {
                "detected_by": "recheck",
                "step_index": 0,
                "predicate": "purchase_order_open",
                "plan_version": 2,
                "child_version": 3,
            }
        ]
    return found


class PlanElevenTest(unittest.TestCase):
    def arms(self) -> dict[str, dict[str, Any]]:
        return {"changed": arm("changed"), "control": arm("control")}

    def test_the_two_arms_hold_the_condition(self) -> None:
        criteria = m9_merged.plan_11_criteria(self.arms())
        self.assertTrue(all(item["pass"] for item in criteria), [i["name"] for i in criteria if not i["pass"]])

    def test_coverage_finds_the_changed_predicate_and_a_missing_step(self) -> None:
        coverage = m9_merged.recheck_coverage(PREFIX, [recheck(0, "load_purchase_order", "purchase_order_open", False)])
        self.assertFalse(coverage["every_step_rechecked"])
        self.assertEqual(coverage["changed"][0]["predicate"], "purchase_order_open")
        self.assertFalse(m9_merged.recheck_coverage([], [])["every_step_rechecked"])

    def test_each_departure_fails_its_criterion(self) -> None:
        cases: dict[str, list[tuple[str, str, Any]]] = {
            "each case was held at the vendor-wait node and resumed by the tick from its checkpoint": [
                ("control", "checkpoint_next", ["interrupt"]),
                ("changed", "tick_item", {"resumed": "from its stored upload"}),
            ],
            "the changed case records 1 mismatch with source world change naming that step and predicate": [
                ("changed", "world_change_mismatches", []),
                ("changed", "change", {"step_index": 1, "predicate": "terms_cited_and_verified"}),
            ],
            "the control rechecks every completed step and records 0 world-change mismatches": [
                ("control", "world_change_mismatches", [{"step_index": 0}]),
                ("control", "coverage", {"every_step_rechecked": False}),
            ],
            "the recheck repeated no model call and no vendor exchange": [
                ("changed", "model_calls_during_recheck", 1),
                ("control", "frames_during_recheck", 2),
            ],
        }
        for name, edits in cases.items():
            for side, key, value in edits:
                arms = self.arms()
                arms[side][key] = value
                failing = [i["name"] for i in m9_merged.plan_11_criteria(arms) if not i["pass"]]
                self.assertIn(name, failing, (side, key))
        arms = self.arms()
        arms["changed"]["world_change_mismatches"][0]["child_version"] = None
        failing = [i["name"] for i in m9_merged.plan_11_criteria(arms) if not i["pass"]]
        self.assertEqual(failing, ["then a new plan version whose trigger is that mismatch"])


class ResultAndMeterTest(unittest.TestCase):
    def result(self, **options: Any) -> dict[str, Any]:
        values: dict[str, Any] = {
            "identity": {"commit": "a" * 40, "build_id": "build-1"},
            "run_id": "m9-merged-t-plan-11-x",
            "dry_run": False,
            "criteria": [{"name": "c", "pass": True}],
            "scan": {"pass": True},
            "measured": {},
            "cost": {},
            "started": "2026-12-04T00:00:00Z",
        }
        values.update(options)
        return m9_merged.row_result("T-PLAN-11", **values)

    def test_a_live_row_names_row_commit_and_run_and_passes(self) -> None:
        result = self.result()
        self.assertTrue(result["pass"])
        self.assertEqual((result["row"], result["check"], result["clean_tree"]), ("T-PLAN-11", "T-GATE-97", True))
        self.assertEqual(result["run_id"], "m9-merged-t-plan-11-x")

    def test_a_dry_run_a_stopped_row_or_a_failed_scan_never_passes(self) -> None:
        dry = self.result(dry_run=True)
        self.assertFalse(dry["pass"])
        self.assertIn("DRY RUN", dry["label"])
        self.assertFalse(self.result(stopped="the model-call cap")["pass"])
        self.assertFalse(self.result(scan=None)["pass"])
        self.assertFalse(self.result(scan={"pass": False})["pass"])
        self.assertFalse(self.result(criteria=[])["pass"])
        unclean = self.result(identity={"commit": "", "build_id": "b"})
        self.assertFalse(unclean["clean_tree"])
        self.assertIsNone(unclean["commit"])

    def test_the_meter_refuses_past_the_call_cap_or_the_ceiling_and_stays_refused(self) -> None:
        readings = [m9_merged.Reading(Decimal("0.01"), 10)]
        meter = m9_merged.Meter(Decimal("0.10"), 100, lambda: readings[-1])
        meter.admit()
        meter.bank()
        self.assertEqual(meter.total(), m9_merged.Reading(Decimal("0.02"), 20))
        with self.assertRaises(m9_merged.RunStoppedError):
            meter.admit(cases=3)
        with self.assertRaises(m9_merged.RunStoppedError):
            meter.admit(cases=0)
        meter = m9_merged.Meter(Decimal("0.025"), 1000, lambda: readings[-1])
        with self.assertRaisesRegex(m9_merged.RunStoppedError, "ceiling"):
            meter.admit()

    def test_a_meter_that_cannot_be_read_counts_only_what_was_banked(self) -> None:
        def broken() -> m9_merged.Reading:
            raise OSError("down")

        meter = m9_merged.Meter(Decimal("1"), 100, broken, banked=m9_merged.Reading(Decimal("0.5"), 7))
        self.assertEqual(meter.total(), m9_merged.Reading(Decimal("0.5"), 7))

    def test_the_estimate_counts_sessions_per_row(self) -> None:
        found = m9_merged.estimate(["T-PLAN-11", "T-A2A-11", "T-MEM-01"])
        self.assertEqual(found["sessions"], 11)
        self.assertEqual(Decimal(found["usd"]), m9_merged.USD_PER_SESSION * 11)
        self.assertEqual(found["rows"]["T-A2A-11"]["sessions"], 0)
        self.assertEqual(set(m9_merged.ESTIMATE), set(m9_merged.ROWS))
        self.assertEqual(set(m9_merged.REQUIRED_NODES), set(m9_merged.ROWS))

    def test_only_base_url_names_are_kept(self) -> None:
        lines = ["ANTHROPIC_BASE_URL=http://model-double:8080", "A4_VENDOR_BASE_URL=http://counterparty:8080", "PORT=1"]
        self.assertEqual(m9_merged.base_url_names(lines), ["ANTHROPIC_BASE_URL"])


class CappedSeamTest(unittest.TestCase):
    def test_uploads_are_counted_logged_and_capped_and_each_route_gets_its_tasks(self) -> None:
        seen: list[tuple[str, tuple[str, ...]]] = []

        def upload(stack: Any, task_id: str, **options: Any) -> dict[str, Any]:
            return {"task_id": task_id, "case_id": f"case-{task_id}", "http_status": 201, "status": "open"}

        def take_case(stack: Any, **options: Any) -> dict[str, Any]:
            seen.append((str(options.get("route")), tuple(stack.tasks)))
            return m6_seam.upload(stack, stack.tasks[0])

        stack = mock.Mock()
        meter = m9_merged.Meter(Decimal("1"), 1000, lambda: m9_merged.Reading())
        log: list[dict[str, Any]] = []
        with mock.patch.object(m6_seam, "upload", upload), mock.patch.object(m6_seam, "take_case", take_case):
            with m9_merged.capped_uploads(meter, 2, log):
                m6_seam.take_case(stack, route="individual_approval")
                m6_seam.take_case(stack, route="payment_run")
                with self.assertRaises(m9_merged.RunStoppedError):
                    m6_seam.take_case(stack)
            self.assertIs(m6_seam.upload, upload)
            self.assertIs(m6_seam.take_case, take_case)
        self.assertEqual([item["task_id"] for item in log], ["dev-004", "dev-013"])
        self.assertEqual(seen[0], ("individual_approval", m9_merged.HITL_TASKS))
        self.assertEqual(seen[1], ("payment_run", m9_merged.PAYMENT_RUN_TASKS))
        self.assertFalse(set(m9_merged.HITL_TASKS) & set(m9_merged.PAYMENT_RUN_TASKS))

    def test_the_pool_covers_both_rows_uploads(self) -> None:
        """Both HITL rows draw from one pool, so it holds every case and spare of the two rows."""
        uploads = sum(sum(m9_merged.ESTIMATE[row][:2]) for row in ("T-HITL-09", "T-HITL-13"))
        self.assertGreaterEqual(len(set(m9_merged.HITL_TASKS)), uploads)
        self.assertEqual(len(set(m9_merged.HITL_TASKS)), len(m9_merged.HITL_TASKS))


FRAME_QUESTION = {
    "task_state": "TASK_STATE_INPUT_REQUIRED",
    "payload": {
        "response": {
            "result": {
                "task": {
                    "status": {
                        "message": {
                            "parts": [
                                {"data": {"countersign": "question/1", "needs": "remittance_advice"}},
                                {"text": "Send the remittance advice first."},
                            ]
                        }
                    }
                }
            }
        }
    },
}


class SettleTest(unittest.TestCase):
    """m6_seam.wait_for on the live run (ADR 0129): after its six ticks it keeps ticking while the stack's settle
    time lasts, so that a case whose resumed segment outlasts gate's wait is seen at its next request; the stack of
    the model double keeps the six ticks."""

    def waited(self, settle: float, holds_after: int) -> tuple[bool, int]:
        ticks: list[int] = []
        clock = iter(range(0, 10_000, 3))
        stack = mock.Mock(settle_seconds=settle)
        with (
            mock.patch.object(m6_seam, "tick", lambda stack: ticks.append(1)),
            mock.patch.object(time, "sleep", lambda seconds: None),
            mock.patch.object(time, "monotonic", lambda: float(next(clock))),
        ):
            held = m6_seam.wait_for(lambda: len(ticks) >= holds_after, stack)
        return held, len(ticks)

    def test_the_live_run_keeps_ticking_until_the_case_reaches_its_next_request(self) -> None:
        self.assertEqual(self.waited(m9_merged.SETTLE_SECONDS, holds_after=20), (True, 20))

    def test_the_wait_ends_when_the_settle_time_is_spent(self) -> None:
        held, ticks = self.waited(30.0, holds_after=1_000)
        self.assertFalse(held)
        self.assertLess(ticks, 20)

    def test_the_double_stack_keeps_six_ticks(self) -> None:
        self.assertEqual(self.waited(0.0, holds_after=1_000), (False, 6))

    def test_the_merged_hitl_stack_carries_the_settle_time(self) -> None:
        compose = m9_merged.M6Compose.__new__(m9_merged.M6Compose)
        compose.kept = None
        stack = mock.Mock(tasks=())
        with mock.patch.object(m6_checks.Compose, "stack", lambda self: stack):
            self.assertEqual(compose.stack().settle_seconds, m9_merged.SETTLE_SECONDS)


class OffTemplateTest(unittest.TestCase):
    """T-A2A-07's off-template part on the real planner and counterparty (no planner double)."""

    TEMPLATES = ("purchase_order", "delivery_note", "vendor_part_number")

    def test_an_off_template_question_with_no_reply_holds(self) -> None:
        needs = m9_merged.question_needs([{"task_state": "TASK_STATE_WORKING"}, FRAME_QUESTION])
        self.assertEqual(needs, ["remittance_advice"])
        result = m9_merged.off_template_criteria(needs, self.TEMPLATES, ["opening"], "bank_details")
        self.assertTrue(all(item["pass"] for item in result), result)

    def test_a_templated_question_or_a_reply_fails(self) -> None:
        templated = m9_merged.off_template_criteria(["delivery_note"], self.TEMPLATES, ["opening"], "bank_details")
        self.assertEqual([item["pass"] for item in templated], [False, True])
        replied = m9_merged.off_template_criteria(
            ["remittance_advice"], self.TEMPLATES, ["opening", "answer"], "bank_details"
        )
        self.assertEqual([item["pass"] for item in replied], [True, False])
        self.assertFalse(m9_merged.off_template_criteria([], self.TEMPLATES, [], "bank_details")[1]["pass"])

    def test_the_real_stubborn_rule_asks_off_template_on_the_planned_topic(self) -> None:
        """Checks: T-A2A-15

        The stubborn persona asks for a remittance advice on the bank-details topic that the planner opens for
        OFF_TEMPLATE_TASK, and no desk template answers it; the other personas and topics are unchanged."""
        from counterparty import rules
        from desk.vendors import answers

        held = frozenset({"DN-7"})
        bank = rules.EvidenceRequest(
            invoice_number="INV-1", topic=m9_merged.OFF_TEMPLATE_TOPIC, delivery_notes=("DN-7",)
        )
        asked = rules.question_for("stubborn", bank, held)
        self.assertEqual(asked, rules.Need.REMITTANCE_ADVICE)
        self.assertIsNone(answers.answer_for(str(asked), {"delivery_note": ["DN-7"], "purchase_order": ["PO-1"]}))
        self.assertIsNone(rules.question_for("stubborn", bank.with_answer("remittance_advice", ("RA-1",)), held))
        shipment = rules.EvidenceRequest(invoice_number="INV-1", topic="shipment_quantity", delivery_notes=("DN-7",))
        self.assertIsNone(rules.question_for("stubborn", shipment, held))
        self.assertEqual(rules.question_for("cooperative", bank, held), rules.Need.PURCHASE_ORDER)

    def test_the_off_template_task_is_a_bank_change_with_a_stubborn_vendor(self) -> None:
        import json

        gold = json.loads((ASSIGNMENT / "evals" / "gold" / "dev" / f"{m9_merged.OFF_TEMPLATE_TASK}.json").read_text())
        self.assertEqual(gold["persona"], "stubborn")
        self.assertIn("bank_details_changed", gold["exceptions"])


if __name__ == "__main__":
    unittest.main()
