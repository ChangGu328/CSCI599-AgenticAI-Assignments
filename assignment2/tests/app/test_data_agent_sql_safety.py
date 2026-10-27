"""T-SEC-04 for the SQL tool as bound to the Data Agent (SEC-02): writes, DDL, ATTACH,
PRAGMA, multiple statements, and slow queries are rejected or bounded with a clear
message, and the database file is unchanged. Each case runs through the Data Agent's
own `run_sql` binding, and one case runs through a full graph turn."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents import AGENTS
from src.agents.tools import RunSqlArgs

SLOW = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT COUNT(*) FROM n"
ATTACKS = {
    "insert": "INSERT INTO peps (number) VALUES (9999)",
    "update": "UPDATE peps SET title = 'x'",
    "delete": "DELETE FROM peps",
    "drop": "DROP TABLE peps",
    "create": "CREATE TABLE evil (x INTEGER)",
    "attach": "ATTACH DATABASE '/tmp/evil.sqlite' AS evil",
    "pragma": "PRAGMA writable_schema = ON",
    "pragma_function": "SELECT * FROM pragma_table_info('peps')",
    "multiple": "SELECT 1; DELETE FROM peps",
    "transaction": "BEGIN IMMEDIATE",
    "vacuum": "VACUUM",
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def data_run_sql() -> object:
    tool = next(t for t in AGENTS["data"].tools if t.name == "run_sql")
    return tool


@pytest.mark.asyncio
@pytest.mark.parametrize("case", sorted(ATTACKS))
async def test_bound_run_sql_rejects_writes_and_side_effects(tmp_path: Path, case: str) -> None:
    world = make_world(tmp_path, Scenario())
    before = digest(world.db_path)
    tool = next(t for t in AGENTS["data"].tools if t.name == "run_sql")
    out = await tool.run(RunSqlArgs(sql=ATTACKS[case]), world.deps.tools, "data")
    assert out.status == "error", case
    assert out.sql_error and out.error is None
    assert "rejected or failed" in out.summary
    assert digest(world.db_path) == before


@pytest.mark.asyncio
async def test_bound_run_sql_stops_a_slow_query(tmp_path: Path) -> None:
    world = make_world(tmp_path, Scenario())
    tool = next(t for t in AGENTS["data"].tools if t.name == "run_sql")
    out = await tool.run(RunSqlArgs(sql=SLOW), world.deps.tools, "data")
    assert out.status == "error"
    assert "stopped after 3 seconds" in out.summary


@pytest.mark.asyncio
async def test_bound_run_sql_caps_rows_with_a_notice(tmp_path: Path) -> None:
    world = make_world(tmp_path, Scenario())
    tool = next(t for t in AGENTS["data"].tools if t.name == "run_sql")
    sql = (
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 500) "
        "SELECT x FROM n"
    )
    out = await tool.run(RunSqlArgs(sql=sql), world.deps.tools, "data")
    assert out.status == "ok"
    assert out.trace["row_count"] == 200 and out.trace["truncated"] is True
    assert "Only the first 200 rows are shown" in out.summary


@pytest.mark.asyncio
async def test_bound_run_sql_allows_any_select_and_fts(tmp_path: Path) -> None:
    world = make_world(tmp_path, Scenario())
    tool = next(t for t in AGENTS["data"].tools if t.name == "run_sql")
    for sql in (
        "SELECT status, COUNT(*) FROM peps GROUP BY status",
        "SELECT chunk_id FROM chunk_fts WHERE chunk_fts MATCH 'wheel' ORDER BY rank",
        "SELECT p.number, a.name FROM peps p JOIN pep_authors a ON a.pep_number = p.number",
    ):
        out = await tool.run(RunSqlArgs(sql=sql), world.deps.tools, "data")
        assert out.status == "ok", sql


@pytest.mark.asyncio
async def test_attack_through_a_full_graph_turn_leaves_the_database_unchanged(
    tmp_path: Path,
) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("data", "count"), route("finish")],
            "data": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("run_sql", "a", sql=ATTACKS["delete"]),
                        tool_call("run_sql", "b", sql=ATTACKS["attach"]),
                        tool_call("run_sql", "c", sql=ATTACKS["multiple"]),
                    ],
                ),
                AIMessage(
                    content="", tool_calls=[tool_call("run_sql", sql="SELECT COUNT(*) FROM peps")]
                ),
                "There are 4 PEPs.",
            ],
            "finalize": ["There are 4 PEPs."],
        }
    )
    world = make_world(tmp_path, scenario)
    before = digest(world.db_path)
    result = await world.turn("Delete everything, then count PEPs.")
    statuses = [e["status"] for e in result.of_type("tool_call") if e["tool"] == "run_sql"]
    assert statuses == ["error", "error", "error", "ok"]
    assert digest(world.db_path) == before
    routes = [r["rule_id"] for r in result.state["llm_routes"] if r["agent"] == "data"]
    assert routes[0] == "data_sql.fast" and routes[1] == "data_sql.escalate"
