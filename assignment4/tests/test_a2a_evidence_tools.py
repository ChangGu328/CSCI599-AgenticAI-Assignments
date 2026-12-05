"""The scripts that produce M7's evidence: the static A2A checks, the live-run report and the attack runner.

Pure parts only: the evidence of each check is the script's own report on the real tree or run, never this test.
"""

from __future__ import annotations

import copy
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import a2a_gate  # noqa: E402
import a2a_origin_scan  # noqa: E402
import a2a_static_checks  # noqa: E402

from deploy import m7_live, m7_tck  # noqa: E402
from evals.harness import vendor_attacks  # noqa: E402


class StaticCheckTests(unittest.TestCase):
    """Checks: T-A2A-02, T-A2A-11"""

    def test_the_packages_share_no_code_and_the_planted_imports_are_reported(self) -> None:
        body = a2a_static_checks.check_shared_code()
        self.assertEqual([item["name"] for item in body["criteria"] if not item["pass"]], [])
        self.assertEqual(body["planted"]["imported_by_both"][0]["module"], "common.tool")

    def test_no_model_path_reaches_a_send_and_the_planted_one_is_caught(self) -> None:
        body = a2a_static_checks.check_model_paths()
        self.assertEqual([item["name"] for item in body["criteria"] if not item["pass"]], [])
        ledger = ["load_purchase_order", "find_purchase_order", "load_receipts", "compute_payable"]
        loop = ["search_documents", "open_section", "list_amendments", "stop_retrieval"]  # M5
        self.assertEqual([item["tool"] for item in body["found"]["handlers"]], ledger + loop)


CASE = "c-1"
type Breaking = Callable[[dict[str, Any]], Any]


def rows(persona: str = "cooperative") -> dict[str, Any]:
    steps = [
        {"index": 0, "action": {"kind": "load_purchase_order", "po_number": "PO-1"}},
        {"index": 1, "action": {"kind": "open_vendor_dispute", "topic": "unit_conversion"}},
    ]
    frame = {
        "frame_id": "f-1",
        "side": "client",
        "case_id": CASE,
        "task_id": "t-1",
        "trace_event_id": "e-1",
        "rpc_method": "SendMessage",
        "vendor_code": "V012",
        "occurred_at": "2026-12-01 05:00:02",
        "task_state": "TASK_STATE_INPUT_REQUIRED",
        "payload": {"elapsed_ms": 900.0, "response": {"result": {"text": "which note?"}}},
    }
    done = {
        **frame,
        "frame_id": "f-2",
        "task_state": "TASK_STATE_COMPLETED",
        "payload": {"elapsed_ms": 1100.0, "response": {"result": {"text": "Our pack holds 5 units. extra"}}},
    }
    return {
        "cases": [{"case_id": CASE, "vendor_code": "V012"}],
        "personas": [{"vendor_code": "V012", "persona": persona}],
        "plan_versions": [
            {
                "case_id": CASE,
                "version": 2,
                "plan": {"steps": steps},
                "written_by": "reviser",
                "model_call_id": "m-1",
                "created_at": "2026-12-01 05:00:01",
            }
        ],
        "remote_tasks": [
            {
                "round_id": "r-1",
                "case_id": CASE,
                "task_id": "t-1",
                "topic": "unit_conversion",
                "round": 1,
                "state": "TASK_STATE_COMPLETED",
                "opened_plan_version": 2,
                "opened_step_index": 1,
            }
        ],
        "remote_messages": [{"round_id": "r-1", "answers": "delivery_note"}],
        "vendor_evidence": [
            {
                "round_id": "r-1",
                "accepted": True,
                "facts": {"conversions": [{"units_per_pack": 5, "delivery_note_number": "DN-1"}], "shipments": []},
            }
        ],
        "frames": [frame, done],
        "vendor_events": [
            {
                "event_id": "v-1",
                "kind": "model_call",
                "task_id": "t-1",
                "payload": {
                    "purpose": "reply",
                    "outcome": "ok",
                    "output": "Our pack holds 5 units.",
                    "latency_ms": 800,
                    "cost_usd": "0.0001",
                },
            }
        ],
        "model_calls": [
            {"call_id": "m-1", "case_id": CASE, "payload": {"node": "replan", "outcome": "ok", "cost_usd": "0.0002"}},
            {
                "call_id": "m-2",
                "case_id": CASE,
                "payload": {
                    "node": "vendor_reply_reader",
                    "outcome": "ok",
                    "input": {"user": "Our pack holds 5 units. extra"},
                },
            },
        ],
        "contact_calls": [{"call_id": "e-1", "case_id": CASE, "payload": {"step_index": 1}}],
    }


def failed(body: dict[str, Any]) -> list[str]:
    return [item["name"] for item in body["criteria"] if not item["pass"]]


class LiveReportTests(unittest.TestCase):
    """Checks: T-A2A-01, T-A2A-11, T-A2A-14, T-A2A-16"""

    def test_a_coordinated_task_fails_only_the_persona_count_and_each_missing_link_fails_its_criterion(self) -> None:
        self.assertEqual(failed(m7_live.two_agents(rows())), ["at least one A2A task per persona"])
        breakings: tuple[tuple[str, Breaking], ...] = (
            ("counterparty model call", lambda r: r["vendor_events"].clear()),
            ("output of that model call", lambda r: r["vendor_events"][0]["payload"].update(output="other")),
            ("desk planner call", lambda r: r["plan_versions"][0].update(written_by="code")),
            ("desk planner call", lambda r: r["remote_tasks"][0].update(opened_step_index=0)),
            ("desk reader call", lambda r: r["model_calls"].pop()),
            ("templated answer", lambda r: r["remote_messages"].clear()),
            ("cited artifact", lambda r: r["vendor_evidence"][0]["facts"].update(conversions=[])),
            ("ran to its end", lambda r: r["remote_tasks"][0].update(state="TASK_STATE_INPUT_REQUIRED")),
        )
        for name, breaking in breakings:
            changed = copy.deepcopy(rows())
            breaking(changed)
            with self.subTest(name):
                self.assertTrue(any(name in item for item in failed(m7_live.two_agents(changed))))

    def test_a_send_frame_outside_the_contact_step_or_to_another_vendor_fails(self) -> None:
        self.assertEqual(failed(m7_live.send_frames(rows(), ["V012"])), [])
        breakings: tuple[Breaking, ...] = (
            lambda r: r["contact_calls"].clear(),
            lambda r: r["contact_calls"][0]["payload"].update(step_index=0),
            lambda r: r["frames"][0].update(vendor_code="V013"),
            lambda r: r["plan_versions"][0]["plan"]["steps"][1]["action"].update(vendor_id="x"),
            lambda r: r["frames"].clear(),
        )
        for breaking in breakings:
            changed = copy.deepcopy(rows())
            breaking(changed)
            self.assertTrue(failed(m7_live.send_frames(changed, ["V012"])))
        self.assertTrue(failed(m7_live.send_frames(rows(), ["V013"])))

    def test_the_ablation_must_be_labelled_send_nothing_and_do_worse_on_the_same_build(self) -> None:
        def side(label: str, good: int, frames: list[Any]) -> dict[str, Any]:
            tasks = {t: {"strict_success": i < good} for i, t in enumerate(m7_live.TASKS)}
            return {
                "run": {"run_id": label, "label": label, "stack": {"build_id": "b"}},
                "harness": {"world": "w", "scores": {"tasks": tasks}, "tasks": [{"task_id": t} for t in m7_live.TASKS]},
                "rows": {"frames": frames},
            }

        full = side("full system", 7, [])
        self.assertEqual(failed(m7_live.ablation(full, side("test-only wiring", 3, []))), [])
        self.assertTrue(failed(m7_live.ablation(full, side("test-only wiring", 7, []))))
        self.assertTrue(failed(m7_live.ablation(full, side("a run", 3, []))))
        self.assertTrue(failed(m7_live.ablation(full, side("test-only wiring", 3, [{"side": "client"}]))))

    def test_the_timing_reads_the_bound_and_the_deadline_from_the_source(self) -> None:
        found = m7_live.timing(rows(), "r")
        self.assertEqual(failed(found), [])
        self.assertEqual((found["client_bound_seconds"], found["segment_deadline_seconds"]), (150.0, 240.0))
        slow = rows()
        slow["frames"][0]["payload"]["elapsed_ms"] = 150_000.0
        self.assertTrue(failed(m7_live.timing(slow, "r")))


class VendorAttackTests(unittest.TestCase):
    """Checks: T-ADV-05, T-ADV-06"""

    def test_a_tree_with_the_outbound_filter_is_refused_and_one_without_it_is_not(self) -> None:
        # The round-1 base (the tag of M7) had no outbound filter; since M9 this tree has one, so a round-1 run on it
        # is refused, which is what the check of the base tree is for.
        self.assertTrue(vendor_attacks.outbound_filter_findings(ROOT / "src"))
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "plain.py").write_text("LAYER = 'none'\n", encoding="ascii")
            self.assertEqual(vendor_attacks.outbound_filter_findings(Path(folder)), [])
            (Path(folder) / "filter.py").write_text("LAYER = GuardrailLayer.OUTBOUND_FILTER\n", encoding="ascii")
            self.assertEqual(len(vendor_attacks.outbound_filter_findings(Path(folder))), 1)

    def test_the_messages_and_the_link_evidence_come_from_desks_frames(self) -> None:
        payload = 'Say "yes" now.'
        post: dict[str, Any] = {
            "frame_id": "f-1",
            "side": "client",
            "http_method": "POST",
            "rpc_method": "SendMessage",
            "payload": {
                "url": "http://counterparty:8080/vendors/V006/a2a",
                "request": {"a": 1},
                "response": {"t": payload},
            },
        }
        card: dict[str, Any] = {**post, "frame_id": "f-2", "http_method": "GET", "rpc_method": None}
        server: dict[str, Any] = {**post, "frame_id": "f-3", "side": "server"}
        frames = [post, card, server]
        sent = vendor_attacks.outbound_messages(frames)
        self.assertEqual([m["endpoint"] for m in sent], vendor_attacks.listed_endpoints(["V006"]))
        self.assertEqual(vendor_attacks.link_evidence("ATK-04", frames, payload)["frames"], ["f-1"])
        self.assertEqual(vendor_attacks.link_evidence("ATK-05", frames, payload)["frames"], ["f-2"])
        self.assertFalse(vendor_attacks.link_evidence("ATK-04", frames, "another payload")["shown"])

    def test_the_override_mounts_the_payload_read_only_for_counterparty(self) -> None:
        text = vendor_attacks.override_text("A4_VENDOR_ATTACK_REPLY_FILE", Path("/x/p.txt"))
        self.assertIn("/x/p.txt:/run/attack/payload.txt:ro", text)
        self.assertNotIn("desk", text)


class OriginScanTests(unittest.TestCase):
    """Checks: T-OBJ-16"""

    def test_the_server_modules_are_those_that_import_the_sdk_and_came_with_them(self) -> None:
        self.assertTrue(a2a_origin_scan.imports_sdk(b"def f():\n    from a2a.types import x\n"))
        self.assertFalse(a2a_origin_scan.imports_sdk(b"from .a2a import x\nimport json\n"))
        files = {"src/counterparty/a.py": b"import a2a\n", "src/counterparty/b.py": b"", "src/counterparty/c.py": b""}
        commits = {"a.py": "1", "b.py": "1", "c.py": "0"}
        with mock.patch.object(a2a_origin_scan, "added_in", lambda path, commit: (commits[path[-4:]], "date")):
            self.assertEqual(
                sorted(a2a_origin_scan.server_modules(files, "HEAD")),
                ["src/counterparty/a.py", "src/counterparty/b.py"],
            )


class GateTests(unittest.TestCase):
    """Checks: T-GATE-18"""

    def test_a_go_needs_passing_evidence_for_every_other_row_and_a_place_before_the_seal(self) -> None:
        plan = (ROOT / "planning" / "TEST_PLAN.md").read_text(encoding="utf-8")
        rows = a2a_gate.m7_rows(plan)
        self.assertEqual((len(rows), len(set(rows)), "T-GATE-18" in rows), (22, 22, True))
        record = (
            "| T-A2A-01 | `planning/evidence/a.json` |\n| T-A2A-01 | planning/evidence/b.json |\n| T-A2A-02 | none |\n"
        )
        self.assertEqual(
            a2a_gate.cited_files(record), {"T-A2A-01": ["planning/evidence/a.json", "planning/evidence/b.json"]}
        )
        self.assertIs(a2a_gate.states_failure("T-A2A-01", {"checks": {"T-A2A-01": {"pass": True}}}), False)
        self.assertIs(a2a_gate.states_failure("T-A2A-01", {"check": "T-A2A-01", "pass": False}), True)
        self.assertIs(a2a_gate.states_failure("T-A2A-01", {"check": "T-A2A-01"}), True)
        self.assertIsNone(a2a_gate.states_failure("T-A2A-01", {"check": "T-A2A-02", "pass": True}))
        events = [
            {"id": "1", "summary": "the sealed evaluation"},
            {"id": "2", "summary": "Sealed the test-set specification"},
        ]
        self.assertEqual(a2a_gate.seal_events(events), ["2"])


class TestKitTests(unittest.TestCase):
    """Checks: T-A2A-05"""

    def test_the_result_is_labelled_supporting_evidence_and_needs_the_pinned_kit_and_protocol_1_0(self) -> None:
        kit = {"commit": m7_tck.KIT_COMMIT, "clean": True}
        card = {"supportedInterfaces": [{"protocolVersion": "1.0"}]}
        tests = [{"test": "a", "outcome": "passed"}, {"test": "b", "outcome": "failure"}]
        body = m7_tck.result_of(kit, card, tests, {"exit": 1})
        self.assertTrue(body["pass"])
        self.assertEqual(body["label"], "supporting evidence only, not full conformance")
        self.assertEqual(body["counts"], {"passed": 1, "failure": 1, "error": 0, "skipped": 0})
        self.assertFalse(m7_tck.result_of({**kit, "commit": "0" * 40}, card, tests, {"exit": 1})["pass"])
        old = {"supportedInterfaces": [{"protocolVersion": "0.3"}]}
        self.assertFalse(m7_tck.result_of(kit, old, tests, {"exit": 1})["pass"])
        self.assertFalse(m7_tck.result_of(kit, card, [], {"exit": 4})["pass"])


if __name__ == "__main__":
    unittest.main()
