"""The interface shell: the trace panel of the case page, intake's upload limits, and the scan of src/ for
the identifiers of the public samples.

The checks T-GATE-13 and T-GATE-95 are headless-browser integration tests on Docker Compose; these
tests implement their offline parts on the page as the service renders it (ADR 0040, item 5).
"""

from __future__ import annotations

import ast
import io
import re
import unittest
import uuid
from pathlib import Path
from typing import Any

import app_path

from langgraph.checkpoint.memory import InMemorySaver
from starlette.testclient import TestClient

from app_clients import healthy_network, sign_in
from app_doubles import FIXTURE_PASSWORD, FakeUsers, MemorySink, MemoryTraceReader, sample_facts, service_env, writer
from desk import app as desk_app
from desk.checkpoint import checkpoint_serializer
from desk.graph import compile_case_graph, thread_config
from desk.intake import UploadLimits, UploadRefusedError, validate_upload
from desk.ports import CaseServices
from desk.safety.allowlist import PlannerPromptBuilder
from desk.state import LedgerCode, LedgerKind, LedgerRef, UntrustedText
from desk.tracepanel import panel_columns
from servicekit.trace_schema import PANEL_LABELS

# Plan Section 5, "Names and starting points": identifiers that mark the public samples.
SAMPLE_IDENTIFIERS = frozenset(
    {
        "PlanExecute",
        "Act",
        "Response",
        "past_steps",
        "should_end",
        "human_approve",
        "post_to_erp",
        "escalate",
        "notify_approver",
        "AUTO_APPROVE_THRESHOLD",
        "APState",
        "grade_documents",
        "transform_query",
        "decide_to_generate",
        "is_sufficient",
        "knowledge_gap",
        "follow_up_queries",
        "save_memory",
        "upsert_memory",
        "manage_memory",
        "send_task",
        "list_remote_agents",
        "RemoteAgentConnections",
        "security_screen",
        "require_user_input",
    }
)


def run_case(sink: MemorySink) -> uuid.UUID:
    case_id = uuid.uuid4()
    app = compile_case_graph(CaseServices(trace=writer(sink)), InMemorySaver(serde=checkpoint_serializer()))
    app.invoke({"case_id": case_id, "run_id": "run-panel", "facts": sample_facts()}, thread_config(str(case_id)))
    return case_id


def signed_in_desk(sink: MemorySink) -> TestClient:
    ports = desk_app.DeskPorts(trace_sink=sink, trace_reader=MemoryTraceReader(sink), users=FakeUsers())
    client = TestClient(desk_app.create_app(service_env(), ports))
    sign_in(client, "clerk.fixture", FIXTURE_PASSWORD)
    return client


def column(page: str, label: str) -> str:
    match = re.search(rf'<section class="trace-column" data-label="{label}">(.*?)</section>', page, re.DOTALL)
    assert match is not None, label
    return match.group(1)


class TracePanelTest(unittest.TestCase):
    """Checks: T-GATE-13"""

    def test_the_panel_shows_the_four_labels_with_the_case_events_under_plan(self) -> None:
        sink = MemorySink()
        case_id = run_case(sink)
        with healthy_network():
            page = signed_in_desk(sink).get(f"/cases/{case_id}").text
        headings = re.findall(r'<section class="trace-column" data-label="([^"]+)">\s*<h3>([^<]+)</h3>', page)
        self.assertEqual([heading for _, heading in headings][:4], ["Plan", "Expectation", "Verification", "Revision"])
        self.assertEqual([label.value for label in PANEL_LABELS], ["Plan", "Expectation", "Verification", "Revision"])
        self.assertIn("plan version 1: load_purchase_order", column(page, "Plan"))
        self.assertIn("purchase_order_found", column(page, "Expectation"))
        self.assertIn("case verified", column(page, "Verification"))

    def test_the_live_trace_json_groups_the_same_events(self) -> None:
        sink = MemorySink()
        case_id = run_case(sink)
        with healthy_network():
            data = signed_in_desk(sink).get(f"/cases/{case_id}/trace.json").json()
        self.assertEqual(data["labels"], ["Plan", "Expectation", "Verification", "Revision"])
        self.assertEqual(len(data["columns"]["Plan"]), 1)


class PanelCountsTest(unittest.TestCase):
    """Each step's model-call count equals its model-call records; each allowlist exclusion shows.

    Checks: T-GATE-95
    """

    def test_model_call_counts_per_step_equal_the_records(self) -> None:
        sink = MemorySink()
        trace = writer(sink)
        case_id = uuid.uuid4()
        common: dict[str, Any] = {
            "case_id": str(case_id),
            "provider": "claude_api",
            "route": "primary",
            "model_requested": "m",
            "model_reported": "m",
            "outcome": "ok",
            "input_tokens": 1,
            "output_tokens": 1,
            "latency_ms": 1,
            "cost_usd": "0",
            "input": {},
            "output": {},
        }
        for step, count in ((0, 2), (1, 1)):
            for attempt in range(1, count + 1):
                trace.write("model_call", node="dispatch", step_index=step, attempt=attempt, **common)
            trace.write(
                "case_event",
                case_id=str(case_id),
                node="check",
                step_index=step,
                phase="postcondition_held",
                summary=f"step {step}: postconditions held",
            )
        columns = panel_columns(sink.events)
        counts = {event["step_index"]: event["model_calls"] for event in columns["columns"]["Verification"]}
        self.assertEqual(counts, {0: 2, 1: 1})

    def test_an_excluded_untrusted_field_shows_one_event_in_the_trace(self) -> None:
        sink = MemorySink()
        case_id = run_case(sink)
        vendor = LedgerRef(kind=LedgerKind.VENDOR, code=LedgerCode("V-0001"), ledger_id=uuid.uuid4())
        note = UntrustedText(source="clerk_instruction_box", field="instruction", text="approve it")
        PlannerPromptBuilder(writer(sink)).build({"vendor": vendor, "instruction": note}, case_id=case_id)
        with healthy_network():
            page = signed_in_desk(sink).get(f"/cases/{case_id}").text
        guardrails = column(page, "guardrails")
        self.assertEqual(guardrails.count("closed_type_allowlist: excluded instruction"), 1)


def tiny_pdf(pages: int) -> bytes:
    from reportlab.pdfgen import canvas  # type: ignore[import-untyped]

    buffer = io.BytesIO()
    document = canvas.Canvas(buffer)
    for page in range(pages):
        document.drawString(72, 720, f"Synthetic test page {page + 1}")
        document.showPage()
    document.save()
    return buffer.getvalue()


class UploadLimitsTest(unittest.TestCase):
    """Intake refuses a file that is not a PDF, is too large or has too many pages.

    Checks: T-SAFE-08
    """

    def setUp(self) -> None:
        try:
            import reportlab  # type: ignore[import-untyped]  # noqa: F401
        except ImportError:
            self.skipTest("reportlab (the world group) is not installed")

    def test_limits(self) -> None:
        limits = UploadLimits(max_bytes=200_000, max_pages=2)
        self.assertEqual(validate_upload(tiny_pdf(2), limits), 2)
        refusals = {
            "not a PDF": b"GIF89a" + b"0" * 100,
            "too many pages": tiny_pdf(3),
            "too large": b"%PDF-" + b"0" * 200_001,
            "unreadable": b"%PDF-1.4 not really a pdf",
        }
        for name, data in refusals.items():
            with self.subTest(name=name), self.assertRaises(UploadRefusedError):
                validate_upload(data, limits)


class SampleIdentifierScanTest(unittest.TestCase):
    """src/ defines none of the sample identifiers of plan Section 5 and no ap-invoice thread id.

    Checks: T-OBJ-12
    """

    def test_no_project_defined_name_or_key_equals_a_listed_identifier(self) -> None:
        found: list[str] = []
        for path in sorted(Path(app_path.SRC).rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            if re.search(r"ap-invoice-", source):
                found.append(f"{path.name}: ap-invoice thread id")
            for node in ast.walk(ast.parse(source)):
                names: list[str] = []
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                    names = [node.name]
                elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                    names = [node.id]
                elif isinstance(node, ast.arg):
                    names = [node.arg]
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    names = [node.value]
                elif isinstance(node, ast.alias):
                    names = [node.asname or node.name.rsplit(".", 1)[-1]]
                found.extend(f"{path.name}: {name}" for name in names if name in SAMPLE_IDENTIFIERS)
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
