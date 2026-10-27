"""T-DOC-02: the documented state schema matches `AgentState` exactly (ORCH-06), and the
agent, trace-event, and bounds tables in `docs/sections/orchestration.md` match the code."""

from __future__ import annotations

import re
from pathlib import Path

from src.agents import AGENTS
from src.config import Settings
from src.graph.state import AgentState
from src.telemetry.trace import TRACE_TYPES

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs/sections/orchestration.md"


def table(name: str) -> list[list[str]]:
    text = DOC.read_text(encoding="utf-8")
    match = re.search(rf"<!-- {name}:begin -->\n(.*?)\n<!-- {name}:end -->", text, re.DOTALL)
    assert match, name
    rows = [line for line in match.group(1).splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[2:]]


def code(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def test_state_schema_fields_match_the_state_type() -> None:
    documented = [code(row[0])[0] for row in table("state-schema")]
    assert documented == list(AgentState.__annotations__)


def test_agent_table_matches_the_agent_specs() -> None:
    rows = table("agents")
    assert len(rows) == len(AGENTS)
    for row, spec in zip(rows, AGENTS.values(), strict=True):
        assert row[0] == spec.label
        assert code(row[1]) == [spec.call_site.value]
        assert code(row[2]) == list(spec.tool_names)
        assert row[3] == spec.responsibility


def test_trace_event_table_matches_the_trace_types() -> None:
    assert [code(row[0])[0] for row in table("trace-events")] == list(TRACE_TYPES)


def test_bounds_table_matches_settings_defaults() -> None:
    defaults = Settings.model_construct()
    for row in table("bounds"):
        name = code(row[0])[0]
        value = getattr(defaults, name.lower())
        assert float(row[1]) == float(value), name
