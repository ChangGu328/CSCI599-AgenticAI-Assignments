"""Offline tests of the M7 Compose runner (deploy/m7_checks.py and deploy/m7_drills.py); nothing here runs Docker.

The runner's evidence is what it writes on the stack; these tests check the parts that need no stack: it
refuses the default Compose project, it reads the frames the panel lists from their data attributes, its
rule scan finds each persona rule reading only its two arguments, and its raw requests have the JSON-RPC 1.0
shape.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import m7_checks  # noqa: E402
from deploy.m3_checks import CheckError  # noqa: E402

PANEL = """
<ol>
<li class="a2a-frame" data-frame="f-1" data-method="card fetch" data-state="" data-request-sha256="aa"
    data-response-sha256="bb" data-trace-event="e-1"><p>card</p></li>
<li class="a2a-frame" data-frame="f-2" data-method="SendMessage" data-state="TASK_STATE_INPUT_REQUIRED"
    data-request-sha256="cc" data-response-sha256="dd" data-trace-event="e-2"><p>send</p></li>
<li class="none">no frame</li>
</ol>
"""


class RunnerTests(unittest.TestCase):
    def test_the_runner_refuses_the_default_project(self) -> None:
        with tempfile.TemporaryDirectory() as out, self.assertRaises(CheckError):
            m7_checks.M7Stack(ASSIGNMENT_ROOT, Path(out), {"A4_COMPOSE_PROJECT": ""})
        with tempfile.TemporaryDirectory() as out:
            stack = m7_checks.M7Stack(
                ASSIGNMENT_ROOT,
                Path(out),
                {"A4_COMPOSE_PROJECT": "csci599-a4-m7", "A4_COUNTERPARTY_HOST_PORT": "18782"},
            )
            self.assertEqual(stack.container("desk"), "csci599-a4-m7-desk-1")
            self.assertEqual(stack.double_port, 18785)
            self.assertEqual(stack.env()["A4_PLANNER_DOUBLE"], m7_checks.PLANNER_DOUBLE)

    def test_the_panel_frames_are_read_from_their_attributes(self) -> None:
        listed = m7_checks._panel_frames(PANEL)
        self.assertEqual(
            [(item["frame"], item["method"], item["state"], item["request"], item["trace_event"]) for item in listed],
            [
                ("f-1", "card fetch", None, "aa", "e-1"),
                ("f-2", "SendMessage", "TASK_STATE_INPUT_REQUIRED", "cc", "e-2"),
            ],
        )

    def test_the_rule_scan_finds_no_model_output_read(self) -> None:
        scan = m7_checks.rule_scan()
        self.assertEqual(set(scan), {"cooperative_rule", "stubborn_rule", "hostile_rule"})
        for entry in scan.values():
            self.assertEqual(entry["arguments"], ["request", "held_notes"])
            self.assertEqual(entry["model_output_reads"], [])

    def test_a_raw_send_is_a_json_rpc_send_message_with_one_data_part(self) -> None:
        body = m7_checks.Runner.send_body({"countersign": "evidence_request/1"}, task_id="t-1", context_id="c-1")
        self.assertEqual((body["jsonrpc"], body["method"]), ("2.0", "SendMessage"))
        message = body["params"]["message"]
        self.assertEqual((message["taskId"], message["contextId"], message["role"]), ("t-1", "c-1", "ROLE_USER"))
        self.assertEqual(
            [part for part in message["parts"] if "data" in part], [{"data": {"countersign": "evidence_request/1"}}]
        )
        self.assertNotIn("/", body["method"])
