"""T-ORCH-01: the graph compiles with a clean supervisor topology (ORCH-01, ORCH-02)."""

from __future__ import annotations

from pathlib import Path

from test_graph_doubles import Scenario, make_world

from src.graph import GRAPH_NAME, WORKER_NODES, recursion_limit

WORKERS = {"research", "summary", "data"}


def edges(tmp_path: Path) -> tuple[set[str], set[tuple[str, str, bool]]]:
    world = make_world(tmp_path, Scenario())
    drawn = world.graph.get_graph()
    nodes = set(drawn.nodes)
    found = {(e.source, e.target, bool(e.conditional)) for e in drawn.edges}
    assert world.graph.name == GRAPH_NAME
    return nodes, found


def test_graph_has_supervisor_three_workers_and_finalize(tmp_path: Path) -> None:
    nodes, _ = edges(tmp_path)
    assert nodes == {"__start__", "supervisor", *WORKERS, "finalize", "__end__"}
    assert set(WORKER_NODES) == WORKERS


def test_workers_return_only_to_the_supervisor(tmp_path: Path) -> None:
    _, found = edges(tmp_path)
    for worker in WORKERS:
        outgoing = {
            (target, conditional) for source, target, conditional in found if source == worker
        }
        assert outgoing == {("supervisor", False)}, worker


def test_no_worker_to_worker_edge(tmp_path: Path) -> None:
    _, found = edges(tmp_path)
    assert not [(s, t) for s, t, _ in found if s in WORKERS and t in WORKERS]


def test_supervisor_routes_conditionally_to_workers_or_finalize(tmp_path: Path) -> None:
    _, found = edges(tmp_path)
    outgoing = {(t, c) for s, t, c in found if s == "supervisor"}
    assert outgoing == {(name, True) for name in (*WORKERS, "finalize")}


def test_entry_and_exit(tmp_path: Path) -> None:
    _, found = edges(tmp_path)
    assert ("__start__", "supervisor", False) in found
    assert ("finalize", "__end__", False) in found
    assert {s for s, t, _ in found if t == "__end__"} == {"finalize"}


def test_recursion_limit_exceeds_the_longest_legal_turn() -> None:
    for hops in range(1, 12):
        steps = hops + (hops + 1) + 1  # workers, supervisor visits, finalize
        assert recursion_limit(hops) > steps
