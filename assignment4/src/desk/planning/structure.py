"""Structural checks of the case graph's planning routes (checks T-PLAN-05 and T-PLAN-09).

The checks read the compiled graph's own edge list (graph.get_graph()), so they judge the wiring that runs,
not a copy of it:

- the check node can route to the replan node (a failed postcondition is replanned, T-PLAN-05);
- the verify node can route to the replan node (a failed invariant re-enters replan, T-PLAN-09);
- every path from the start to the decide node passes through the verify node, and only the verify node
  enters decide (T-PLAN-09).

structural_findings returns one line of text per broken property, so a test asserts an empty list on the
release wiring and a non-empty list on a mutated graph.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

START = "__start__"


def edges_of(compiled: Any) -> list[tuple[str, str]]:
    """The (source, target) pairs of a compiled LangGraph graph, conditional edges included."""
    drawable = compiled.get_graph()
    return [(str(edge.source), str(edge.target)) for edge in drawable.edges]


def _successors(edges: Iterable[tuple[str, str]]) -> dict[str, set[str]]:
    following: dict[str, set[str]] = {}
    for source, target in edges:
        following.setdefault(source, set()).add(target)
    return following


def paths_to(
    edges: Iterable[tuple[str, str]], target: str, *, start: str = START, limit: int = 10_000
) -> list[list[str]]:
    """Every simple path from start to target (no node twice), up to limit paths."""
    following = _successors(edges)
    found: list[list[str]] = []
    stack: list[list[str]] = [[start]]
    while stack and len(found) < limit:
        path = stack.pop()
        for successor in sorted(following.get(path[-1], ())):
            if successor == target:
                found.append([*path, successor])
            elif successor not in path:
                stack.append([*path, successor])
    return found


def structural_findings(edges: Iterable[tuple[str, str]]) -> list[str]:
    pairs = list(edges)
    following: Mapping[str, set[str]] = _successors(pairs)
    findings: list[str] = []
    if "replan" not in following.get("check", set()):
        findings.append("no edge from check to replan: a failed postcondition is not replanned")
    if "replan" not in following.get("verify", set()):
        findings.append("no edge from verify to replan: a failed invariant does not re-enter replan")
    entering = sorted({source for source, target in pairs if target == "decide"})
    if entering != ["verify"]:
        findings.append(f"decide is entered from {entering}, not from verify alone")
    bypass = [path for path in paths_to(pairs, "decide") if "verify" not in path]
    if bypass:
        findings.append(f"{len(bypass)} path(s) reach decide without passing verify")
    return findings
