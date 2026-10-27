"""Build the supervisor `StateGraph` (ORCH-01, ORCH-02).

Topology:

    START -> supervisor
    supervisor --(route_from_state reads next_agent)--> research | summary | data | finalize
    research -> supervisor;  summary -> supervisor;  data -> supervisor
    finalize -> END

Workers return only to the supervisor; there is no worker-to-worker edge. Which
worker runs, and how often, is decided at run time from `next_agent`.
"""

from __future__ import annotations

from typing import Any, Final, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Checkpointer

from src.agents.agent import AGENT_NAMES, AGENTS, AgentName
from src.graph.context import GraphDeps, TurnContext
from src.graph.finalize import make_finalize
from src.graph.state import AgentState
from src.graph.supervisor import FINALIZE_NODE, make_supervisor, route_from_state
from src.graph.workers import make_worker

SUPERVISOR_NODE: Final = "supervisor"
WORKER_NODES: Final[tuple[AgentName, ...]] = AGENT_NAMES
ROUTE_MAP: Final[dict[str, str]] = {
    **{name: name for name in WORKER_NODES},
    FINALIZE_NODE: FINALIZE_NODE,
}
GRAPH_NAME: Final = "csci599-a2-supervisor"


def recursion_limit(hop_limit: int) -> int:
    """LangGraph steps for the longest legal turn, plus slack. A turn takes at most
    `hop_limit` worker steps, `hop_limit + 1` supervisor steps, and one finalize step,
    so the hop limit always ends a turn before LangGraph's recursion limit."""
    return 2 * hop_limit + 5


def build_graph(
    deps: GraphDeps, checkpointer: Checkpointer = None
) -> CompiledStateGraph[AgentState, TurnContext, Any, Any]:
    graph = StateGraph(AgentState, context_schema=TurnContext)
    graph.add_node(SUPERVISOR_NODE, cast(Any, make_supervisor(deps)))
    for name in WORKER_NODES:
        graph.add_node(name, cast(Any, make_worker(AGENTS[name], deps)))
        graph.add_edge(name, SUPERVISOR_NODE)
    graph.add_node(FINALIZE_NODE, cast(Any, make_finalize(deps)))
    graph.add_edge(START, SUPERVISOR_NODE)
    graph.add_conditional_edges(
        SUPERVISOR_NODE, cast(Any, route_from_state), cast(Any, dict(ROUTE_MAP))
    )
    graph.add_edge(FINALIZE_NODE, END)
    return graph.compile(checkpointer=checkpointer, name=GRAPH_NAME)
