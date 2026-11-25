"""The case graph skeleton, its node list and the two fixed schemas (M3).

The graph runs with the M3 stub services and an in-memory checkpointer that only these tests use;
both are test doubles, and the service compiles the graph with the PostgreSQL checkpointer.
"""

from __future__ import annotations

import hashlib
import sys
import unittest
import uuid
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app_doubles import MemorySink, sample_facts, writer
from desk import state
from desk.checkpoint import checkpoint_serializer
from desk.graph import NODE_NAMES, NODE_PACKAGES, build_case_graph, compile_case_graph, load_fixed, thread_config
from desk.ports import CaseServices
from servicekit.trace_schema import CaseEvent, CasePhase

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fixed_schemas


def compiled(sink: MemorySink | None = None) -> Any:
    services = CaseServices(trace=writer(sink))
    return compile_case_graph(services, InMemorySaver(serde=checkpoint_serializer()))


def graph_nodes(app: Any) -> list[str]:
    return sorted(name for name in app.get_graph().nodes if not name.startswith("__"))


def graph_edges(app: Any) -> set[tuple[str, str]]:
    return {(edge.source, edge.target) for edge in app.get_graph().edges}


def compare_with_fixed(nodes: list[str]) -> list[str]:
    """The differences between a node list and the list recorded at M3; empty when they agree."""
    fixed = load_fixed()["nodes"]
    return sorted(set(nodes) ^ set(fixed))


class FixedGraphTest(unittest.TestCase):
    """Checks: T-GATE-12"""

    def test_nodes_equal_the_list_recorded_at_m3(self) -> None:
        app = compiled()
        self.assertEqual(graph_nodes(app), sorted(load_fixed()["nodes"]))
        self.assertEqual(list(NODE_NAMES), load_fixed()["nodes"])
        self.assertEqual(compare_with_fixed(graph_nodes(app)), [])

    def test_the_node_list_names_every_node_of_the_check(self) -> None:
        listed = "draft, dispatch, check, replan, verify, decide, retrieval, approval request, interrupt, decision read"
        listed += ", vendor contact and wait, memory recall, finalize"
        self.assertEqual(sorted(NODE_NAMES), sorted(name.strip().replace(" ", "_") for name in listed.split(",")))

    def test_a_planted_rename_fails_the_comparison(self) -> None:
        nodes = graph_nodes(compiled())
        renamed = [("verify_case" if name == "verify" else name) for name in nodes]
        self.assertEqual(compare_with_fixed(renamed), ["verify", "verify_case"])

    def test_every_node_has_a_feature_package(self) -> None:
        self.assertEqual(sorted(NODE_PACKAGES), sorted(NODE_NAMES))

    def test_committed_schema_files_equal_the_generated_ones(self) -> None:
        for path, text in fixed_schemas.generated().items():
            with self.subTest(path=path.name):
                self.assertEqual(path.read_text(encoding="utf-8"), text, "regenerate with scripts/fixed_schemas.py")

    def test_schema_digests_match_the_record(self) -> None:
        src = Path(fixed_schemas.SRC)
        for entry in load_fixed()["schemas"]:
            with self.subTest(path=entry["path"]):
                digest = hashlib.sha256((src / entry["path"]).read_bytes()).hexdigest()
                self.assertEqual(digest, entry["sha256"])

    def test_the_state_schema_types_the_shared_types(self) -> None:
        schema = state.case_state_json_schema()
        for name in ("PlanVersion", "MismatchRecord", "PlanStep", "LoadPurchaseOrder", "OpenVendorDispute"):
            self.assertIn(f'"{name}"', schema)
        self.assertEqual(load_fixed()["step_kinds"], list(state.STEP_KINDS))
        self.assertNotIn("decide", state.STEP_KINDS)


class GraphRoutingTest(unittest.TestCase):
    """The routing of the skeleton: verify gates decide, and the approval seam of plan Section 5.

    Checks: T-GATE-12
    """

    def test_verify_has_an_edge_to_replan_and_decide_is_reached_only_from_verify(self) -> None:
        edges = graph_edges(compiled())
        self.assertIn(("verify", "replan"), edges)
        self.assertEqual({source for source, target in edges if target == "decide"}, {"verify"})

    def test_without_verify_no_path_reaches_decide(self) -> None:
        edges = {edge for edge in graph_edges(compiled()) if "verify" not in edge}
        reached, frontier = {"__start__"}, ["__start__"]
        while frontier:
            node = frontier.pop()
            for source, target in edges:
                if source == node and target not in reached:
                    reached.add(target)
                    frontier.append(target)
        self.assertNotIn("decide", reached)

    def test_a_case_runs_to_the_interrupt_with_only_the_request_id_and_packet_hash(self) -> None:
        sink = MemorySink()
        app = compiled(sink)
        case_id = uuid.uuid4()
        result = app.invoke(
            {"case_id": case_id, "run_id": "run-test", "facts": sample_facts()}, thread_config(str(case_id))
        )
        interrupts = result["__interrupt__"]
        self.assertEqual(len(interrupts), 1)
        self.assertEqual(set(interrupts[0].value), {"request_id", "packet_hash"})
        self.assertEqual(result["status"], state.CaseStatus.WAITING_APPROVAL)
        phases = [event.phase for event in sink.events if isinstance(event, CaseEvent)]
        self.assertEqual(phases[0], CasePhase.PLAN_CREATED)
        self.assertIn(CasePhase.CASE_VERIFIED, phases)

    def test_a_resume_without_a_decision_row_finalizes_nothing(self) -> None:
        app = compiled()
        case_id = uuid.uuid4()
        config = thread_config(str(case_id))
        first = app.invoke({"case_id": case_id, "facts": sample_facts()}, config)
        second = app.invoke(Command(resume={"request_id": str(first["approval_request_id"])}), config)
        self.assertEqual(second["status"], state.CaseStatus.WAITING_APPROVAL)
        self.assertIn("__interrupt__", second)
        self.assertIsNone(second.get("decision_seen"), "no decision is seen, and none is kept from earlier")

    def test_the_thread_id_is_not_of_the_sample_form(self) -> None:
        thread = thread_config("00000000-0000-0000-0000-000000000001")["configurable"]["thread_id"]
        self.assertTrue(thread.startswith("case:"))
        self.assertNotIn("ap-invoice-", thread)

    def test_build_case_graph_needs_a_checkpointer_to_compile_for_the_service(self) -> None:
        import inspect

        parameters = inspect.signature(compile_case_graph).parameters
        self.assertIs(parameters["checkpointer"].default, inspect.Parameter.empty)
        self.assertIsNotNone(build_case_graph(CaseServices(trace=writer())))


if __name__ == "__main__":
    unittest.main()
