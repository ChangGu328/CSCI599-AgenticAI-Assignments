"""T-DOC-01 to T-DOC-04 drift checks against `docs/architecture.md`, the file the rubric
names (ORCH-06, RAG-02, ROUTE-03, SUB-05, SUB-06; audit items G5, G9, G20, G46, G62).

Every table between `<!-- name:begin -->` and `<!-- name:end -->` markers is compared
with the code: the state schema, the agents and their tools, the model and provider per
agent, the routing tiers, rules, thresholds, and prices, the RAG configuration, the trace
events, the bounds, the SSE frames, and the production augmentation template and citation
rules. The `docs/sections` tests stay in place until M10 decides the single source.
"""

from __future__ import annotations

import re
import typing
from pathlib import Path

import pytest

from src.agents import AGENTS
from src.agents.prompts import (
    AGENT_ROUND_TEMPLATE,
    RESEARCH_PROMPT,
    SUMMARY_PROMPT,
    UNTRUSTED_RULE,
)
from src.api.sse import FRAME_EVENTS
from src.config import DEFAULT_OPENAI_EMBEDDING_MODEL, Settings
from src.data.sql_tool import DEFAULT_MAX_ROWS, DEFAULT_TIME_LIMIT_SECONDS
from src.graph.finalize import FINALIZE_PROMPT
from src.graph.state import AgentState
from src.llm.catalog import PROVIDER_LABEL, TIER_ORDER
from src.llm.docs_check import TABLES, marked_table, routing_doc_drift
from src.llm.router import DEFAULT_MODELS
from src.llm.rules import RULES
from src.llm.signals import CallSite
from src.rag import parameters as p
from src.rag.citations import NOT_IN_SOURCES
from src.rag.lexical import FTS_TABLE, FTS_TOKENIZER
from src.rag.pep import ADMITTED_LICENSES
from src.telemetry.trace import TRACE_TYPES

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "architecture.md"
MARKED = (
    "state-schema",
    "agents",
    "agent-models",
    *TABLES,
    "rag-config",
    "sse-frames",
    "trace-events",
    "bounds",
    "augmentation-template",
    "augmentation-rules",
    "tools",
    "rag-chain-callers",
    "service-limits",
)


def text() -> str:
    return DOC.read_text(encoding="utf-8")


def block(name: str, content: str | None = None) -> str:
    content = text() if content is None else content
    begin, end = f"<!-- {name}:begin -->", f"<!-- {name}:end -->"
    assert content.count(begin) == 1 and content.count(end) == 1, name
    return content.split(begin, 1)[1].split(end, 1)[0]


def table(name: str) -> list[list[str]]:
    rows = [line for line in block(name).splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[2:]]


def code(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def squash(value: str) -> str:
    return " ".join(value.split())


def test_every_marked_block_appears_exactly_once() -> None:
    for name in MARKED:
        block(name)


def test_state_schema_fields_match_the_state_type() -> None:
    documented = [code(row[0])[0] for row in table("state-schema")]
    assert documented == list(AgentState.__annotations__)


TYPE_WORDS = {"str": "string", "int": "integer", "list": "list"}


def test_documented_state_types_match_the_annotations() -> None:
    hints = typing.get_type_hints(AgentState, include_extras=True)
    for row in table("state-schema"):
        name = code(row[0])[0]
        hint = hints[name]
        base = typing.get_origin(hint) or hint
        if base is typing.Annotated:
            base = typing.get_origin(typing.get_args(hint)[0]) or typing.get_args(hint)[0]
        word = TYPE_WORDS[getattr(base, "__name__", str(base))]
        assert row[1].startswith(word), (name, row[1])


def test_agent_table_matches_the_agent_specs() -> None:
    rows = table("agents")
    assert len(rows) == len(AGENTS)
    for row, spec in zip(rows, AGENTS.values(), strict=True):
        assert row[0] == spec.label
        assert code(row[1]) == [spec.call_site.value]
        assert code(row[2]) == list(spec.tool_names)
        assert row[3] == spec.responsibility


def expected_agent_models() -> list[list[str]]:
    """One row per routing rule: the agent or step, and the primary provider and model."""
    labels = {spec.call_site: spec.label for spec in AGENTS.values()}
    labels[CallSite.SUPERVISOR] = "Supervisor (orchestration)"
    labels[CallSite.FINALIZE] = "Finalize (orchestration)"
    rows = []
    for rule in RULES:
        primary = TIER_ORDER[rule.tier][0]
        rows.append(
            [
                labels[rule.call_site],
                f"`{rule.call_site.value}`",
                f"`{rule.rule_id}`",
                rule.tier.value,
                PROVIDER_LABEL[primary],
                f"`{DEFAULT_MODELS[primary]}`",
            ]
        )
    return rows


def test_model_and_provider_per_agent_match_the_rule_table() -> None:
    """SUB-06: handout Section 6 asks for the model and provider choice per agent."""
    assert table("agent-models") == expected_agent_models()
    assert {row[0] for row in table("agent-models")} >= {s.label for s in AGENTS.values()}


def test_routing_tables_match_the_router() -> None:
    """T-DOC-04 against architecture.md: tiers, rules, thresholds, and prices."""
    assert routing_doc_drift(text()) == []


def test_every_rule_and_the_dimension_column_are_documented() -> None:
    rows = marked_table(text(), "routing-rules")
    assert {row[0].strip("`") for row in rows} == {r.rule_id for r in RULES} | {
        "fallback.next_healthy"
    }
    header = block("routing-rules").strip().splitlines()[0]
    assert header.rstrip().endswith("| Dimension |")


def test_routing_drift_and_missing_markers_are_detected() -> None:
    content = text()
    prefix = "| `summary.long_context` | Summary | Always (whole-document summaries) |"
    changed = content.replace(
        f"{prefix} long_context | Anthropic |", f"{prefix} fast | Google Gemini |"
    )
    assert changed != content and routing_doc_drift(changed)
    for name in TABLES:
        assert routing_doc_drift(content.replace(f"<!-- {name}:begin -->", ""))


RAG_EXPECTED = {
    "Corpus": p.CORPUS_NAME,
    "Source repository": p.CORPUS_REPOSITORY_URL,
    "Pinned commit": p.CORPUS_COMMIT,
    "Files read": "peps/pep-NNNN.rst",
    "Admitted license classes": ", ".join(sorted(ADMITTED_LICENSES)),
    "Chunk size (characters, body only)": str(p.CHUNK_SIZE),
    "Chunk overlap (characters)": str(p.CHUNK_OVERLAP),
    "Sections not embedded": ", ".join(p.EXCLUDED_SECTION_TITLES),
    "Chunk ID format": "pep-NNNN#sSS-cCC",
    "Embedding model": DEFAULT_OPENAI_EMBEDDING_MODEL,
    "Vector store collection": p.COLLECTION_NAME,
    "Distance": p.DISTANCE_SPACE,
    "Top-k": str(p.TOP_K),
    "Retrieval mode": p.RETRIEVAL_MODE,
    "Fusion method": "weighted reciprocal rank fusion",
    "Candidates per method (N)": str(p.FUSION_CANDIDATES),
    "RRF constant (K)": str(p.RRF_K),
    "Vector weight": str(p.VECTOR_WEIGHT),
    "Lexical weight": str(p.LEXICAL_WEIGHT),
    "Lexical index": f"SQLite FTS5 {FTS_TABLE}, bm25()",
    "FTS5 tokenizer": FTS_TOKENIZER,
    "Minimum admitted documents": str(p.MIN_CORPUS_DOCUMENTS),
    "Minimum chunks": str(p.MIN_CORPUS_CHUNKS),
    "Minimum section hit rate at k": str(p.MIN_SECTION_HIT_RATE),
    "Minimum document hit rate at k": str(p.MIN_DOCUMENT_HIT_RATE),
    "SQL row cap": str(DEFAULT_MAX_ROWS),
    "SQL time limit (seconds)": str(DEFAULT_TIME_LIMIT_SECONDS),
}


def test_rag_configuration_matches_the_code() -> None:
    """T-DOC-03 against architecture.md: corpus source, chunking, k, and retrieval."""
    documented = {row[0]: code(row[1])[0] for row in table("rag-config")}
    assert documented == RAG_EXPECTED


def test_augmentation_template_is_the_production_round_template() -> None:
    """G9, G47: the documented template is the one deployed agents use, not the eval chain."""
    fenced = block("augmentation-template").strip()
    assert fenced.startswith("```text\n") and fenced.endswith("\n```")
    assert fenced[len("```text\n") : -len("\n```")] == AGENT_ROUND_TEMPLATE


RULE_SOURCES = {
    "Research Agent, output contract": RESEARCH_PROMPT,
    "Research Agent, refusal rule": RESEARCH_PROMPT,
    "Summary Agent, output contract": SUMMARY_PROMPT,
    "All agents": UNTRUSTED_RULE,
    "Finalize, rule 1": FINALIZE_PROMPT,
}


def test_quoted_citation_rules_are_in_the_prompts() -> None:
    items = [line for line in block("augmentation-rules").splitlines() if line.startswith("- ")]
    assert len(items) == len(RULE_SOURCES)
    for line in items:
        label, quoted = line[2:].split(": ", 1)
        assert quoted.startswith('"') and quoted.endswith('"'), line
        assert squash(quoted[1:-1]) in squash(RULE_SOURCES[label]), label
    assert NOT_IN_SOURCES in squash(text())
    assert "pep-0008#s04-c02" in text()


def test_trace_event_table_matches_the_trace_types() -> None:
    assert [code(row[0])[0] for row in table("trace-events")] == list(TRACE_TYPES)


def test_bounds_table_matches_settings_defaults() -> None:
    defaults = Settings.model_construct()
    for row in table("bounds"):
        name = code(row[0])[0]
        assert float(row[1]) == float(getattr(defaults, name.lower())), name


def test_sse_frame_table_and_stated_bounds_match_the_code() -> None:
    from src.api.chat import KEEPALIVE_SECONDS, STREAM_GRACE_SECONDS
    from src.api.schemas import MAX_QUERY_CHARS

    documented = [code(row[0])[0] for row in table("sse-frames")]
    assert sorted(documented) == sorted(FRAME_EVENTS) and len(documented) == 5
    flat = squash(text())
    assert f"every {KEEPALIVE_SECONDS:g} seconds" in flat
    assert f"plus {STREAM_GRACE_SECONDS:g} seconds" in flat
    assert f"1 to {MAX_QUERY_CHARS:,} characters" in flat


def test_handout_section_5_3_items_are_inline() -> None:
    """T-DOC-01 structure: every Section 5.3 item is in this file, not only linked."""
    content = text()
    diagram = content.split("```mermaid", 1)[1].split("```", 1)[0]
    for name in ("next_agent", "routing_reason", "Research Agent", "Summary Agent"):
        assert name in diagram, name
    for name in ("Data Agent", "Tavily", "Firestore", "Gemini", "OpenAI", "Anthropic"):
        assert name in diagram, name
    for heading in (
        "## 2. State schema",
        "## 3. Agents, responsibilities, and tools",
        "### 3.1 Model and provider per agent",
        "### 5.3 Routing table",
        "### 6.3 Why share one tool (rationale)",
        "### 7.1 Configuration values",
        "### 7.4 Augmentation prompt template (production)",
        "## 10. Durable state",
    ):
        assert heading in content, heading


def test_pending_parts_name_a_later_milestone() -> None:
    """Pending blocks are well formed; the final M10 gate requires none to remain."""
    for milestone in re.findall(r"\*\*Pending \(([^)]*)\)\.?\*\*", text()):
        assert set(milestone.split(", ")) <= {"M6", "M7", "M8", "M9"}, milestone


REPOSITORY_PATH = re.compile(r"`((?:src|tests|scripts|planning|docs|static|data/corpus)/[^`\s]+)`")


def pending_text(content: str) -> str:
    """The Pending blockquotes, and whole sections that open with one (E45)."""
    parts: list[str] = []
    for section in re.split(r"(?m)^(?=## )", content):
        paragraphs = [p for p in section.split("\n\n") if p.strip()]
        if len(paragraphs) > 1 and paragraphs[1].startswith("> **Pending"):
            parts.append(section)
            continue
        parts.extend(p for p in paragraphs if p.lstrip().startswith("> **Pending"))
    return "\n".join(parts)


def test_named_repository_files_exist_or_are_pending() -> None:
    """E45: a file the document names must exist, unless only a Pending part names it.

    At the final gate no Pending part is left, so every named file must exist.
    """
    content = text()
    pending = pending_text(content)
    outside = content
    for part in sorted(set(pending.split("\n")), key=len, reverse=True):
        if part.strip():
            outside = outside.replace(part, "")
    names = set(REPOSITORY_PATH.findall(content))
    names |= {n for n in ("deploy.sh", "Dockerfile") if f"`{n}`" in content}
    assert names
    for name in sorted(names):
        if list(ROOT.glob(name)):
            continue
        assert f"`{name}`" in pending and f"`{name}`" not in outside, name


def test_documented_rag_chain_callers_are_the_real_ones() -> None:
    """E45: after M9 the RAGAS runner may stop calling build_rag_chain; the text must follow."""
    documented = {
        name
        for name in REPOSITORY_PATH.findall(block("rag-chain-callers"))
        if name.endswith(".py") and name != "src/rag/chain.py"
    }
    actual = {
        path.relative_to(ROOT).as_posix()
        for folder in ("src", "tests", "scripts", "main.py")
        for path in ((ROOT / folder).rglob("*.py") if (ROOT / folder).is_dir() else [])
        if "build_rag_chain(" in path.read_text(encoding="utf-8")
        and path.relative_to(ROOT).as_posix() != "src/rag/chain.py"
        and path.resolve() != Path(__file__).resolve()
    }
    assert documented == actual


def test_the_readme_links_the_evaluation_report_once_it_exists() -> None:
    """E45: when M9 adds docs/evaluation.md, the README must link it, not call it pending."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if (ROOT / "docs/evaluation.md").is_file():
        assert "[docs/evaluation.md](docs/evaluation.md)" in readme
        assert "not written yet" not in readme
    else:
        assert "Pending (M9)" in readme


@pytest.mark.parametrize("name", ["state-schema", "agents", "rag-config", "agent-models"])
def test_a_missing_marker_fails(name: str) -> None:
    broken = text().replace(f"<!-- {name}:begin -->", "")
    with pytest.raises(AssertionError):
        block(name, broken)


def test_document_is_english_ascii() -> None:
    assert text().isascii()


def literals(path: str, pattern: str) -> set[str]:
    """String literals the code assigns, read from its source (no constant exists)."""
    source = (ROOT / path).read_text(encoding="utf-8")
    return {value for match in re.findall(pattern, source) for value in match if value}


def row(name: str, field: str) -> list[str]:
    return next(r for r in table(name) if code(r[0]) and code(r[0])[0] == field)


def test_state_values_match_the_code() -> None:
    """E24: the next_agent values, route sources, and answer statuses the table lists."""
    from src.graph.state import NEXT_AGENT_VALUES

    assert code(row("state-schema", "next_agent")[1]) == list(NEXT_AGENT_VALUES)
    sources = literals("src/graph/supervisor.py", r'\bsource = (?:"\w*", "\w*", )?"(\w+)"()')
    assert set(code(row("state-schema", "route_history")[3])) == sources
    statuses = literals("src/graph/finalize.py", r'\bstatus = "(\w+)"()')
    assert set(code(row("state-schema", "answer_status")[3])) == statuses


def test_sse_error_codes_and_done_statuses_match_the_code() -> None:
    import src.api.chat as chat

    frames = {code(r[0])[0]: r[2] for r in table("sse-frames")}
    codes = literals("src/api/chat.py", r'"code":\s*"(\w+)"(?:\s+if\s+[\w.]+\s+else\s+"(\w+)")?')
    # A code given by a constant, such as SHUTDOWN_CODE (M6), is resolved too.
    named = literals("src/api/chat.py", r'"code":\s*([A-Z][A-Z0-9_]+)\b()')
    codes |= {getattr(chat, name) for name in named}
    assert "server_shutting_down" in codes
    error = re.search(r"`code` \(([^)]*)\)", frames["error"])
    assert error and set(code(error.group(1))) == codes
    done = re.search(r"`status` \(([^)]*)\)", frames["done"])
    assert done and set(code(done.group(1))) == literals("src/api/chat.py", r'\bstatus = "(\w+)"()')


BOUND_NAMES = (
    "GRAPH_HOP_LIMIT",
    "TURN_DEADLINE_SECONDS",
    "FINALIZE_RESERVE_SECONDS",
    "AGENT_MAX_TOOL_ROUNDS",
    "AGENT_MAX_TOOL_CALLS_PER_ROUND",
    "TAVILY_DISCOVERY_TIMEOUT_SECONDS",
    "TAVILY_CALL_TIMEOUT_SECONDS",
    "TAVILY_RETRY_AFTER_SECONDS",
    "TAVILY_RATE_LIMIT_RETRIES",
    "TAVILY_RATE_LIMIT_MAX_WAIT_SECONDS",
    "LLM_ATTEMPT_TIMEOUT_SECONDS",
)


def test_bounds_table_has_exactly_the_bounds() -> None:
    """E24: a deleted bounds row fails, not only a changed value."""
    assert tuple(code(r[0])[0] for r in table("bounds")) == BOUND_NAMES


def test_tool_table_matches_the_agents() -> None:
    owners: dict[str, set[str]] = {}
    for spec in AGENTS.values():
        for tool in spec.tool_names:
            owners.setdefault(tool, set()).add(spec.label.split()[0])
    documented = {code(r[0])[0]: set(r[1].split(", ")) for r in table("tools")}
    assert documented == owners


def test_diagram_tool_edges_match_the_agents() -> None:
    diagram = text().split("```mermaid", 1)[1].split("```", 1)[0]
    nodes = dict(re.findall(r"(\w+)\[\"(Research|Summary|Data) Agent\"\]", diagram))
    drawn: dict[str, set[str]] = {}
    for node, label in re.findall(r'^\s*(\w+) -\. "([^"]+)" \.->', diagram, re.MULTILINE):
        if node in nodes:
            tools = {re.sub(r"\s*\(.*\)", "", t).strip() for t in label.split(",")}
            drawn.setdefault(nodes[node], set()).update(tools)
    assert drawn == {s.label.split()[0]: set(s.tool_names) for s in AGENTS.values()}


def stated_bounds() -> list[str]:
    from src.agents.agent import MAX_LOG_ARGUMENT_CHARS, MAX_LOG_ENTRY_CHARS, TOOL_TIMEOUT_SECONDS
    from src.agents.tools import MAX_TOOL_TEXT_CHARS
    from src.api.chat import CANCEL_WAIT_SECONDS
    from src.api.runtime import MAX_MEMORY_SESSIONS
    from src.graph.state import HISTORY_MESSAGE_CHARS, HISTORY_MESSAGES
    from src.graph.supervisor import RESULT_PREVIEW_CHARS
    from src.mcp.tavily import MAX_EXTRACT_CHARS, MAX_RESULT_CONTENT_CHARS

    s = Settings.model_construct()
    return [
        f"at most {HISTORY_MESSAGES} earlier messages of up to {HISTORY_MESSAGE_CHARS:,}",
        f"{HISTORY_MESSAGES} earlier messages of up to {HISTORY_MESSAGE_CHARS:,} characters each,"
        f" {RESULT_PREVIEW_CHARS:,} characters per agent result shown to the supervisor,"
        f" {MAX_LOG_ENTRY_CHARS:,} characters per tool-log entry (with tool arguments cut at"
        f" {MAX_LOG_ARGUMENT_CHARS}), {MAX_TOOL_TEXT_CHARS:,} characters of rows or lines per"
        f" SQL or listing result, {MAX_RESULT_CONTENT_CHARS:,} characters per web search"
        f" result, and {MAX_EXTRACT_CHARS:,} characters per extracted page",
        f"bounded to {MAX_MEMORY_SESSIONS} conversations",
        f"each bounded by a {TOOL_TIMEOUT_SECONDS:g}-second tool limit",
        f"After {s.llm_circuit_failure_threshold} consecutive health failures",
        f"for {s.llm_circuit_cooldown_seconds:g} seconds (`LLM_CIRCUIT_COOLDOWN_SECONDS`)",
        f"first-output limit of {s.llm_first_output_timeout_seconds:g} seconds",
        f"overall limit of {s.llm_call_timeout_seconds:g} seconds",
        f"given up to {CANCEL_WAIT_SECONDS:g} seconds to stop",
        *stated_m6_bounds(),
    ]


def stated_m6_bounds() -> list[str]:
    """The M6 numbers the document states: stored messages, the store, the history route."""
    from src.api.history import HISTORY_MESSAGES_RETURNED, HISTORY_READ_SECONDS
    from src.api.runtime import STATE_TTL_DAYS
    from src.api.shutdown import SHUTDOWN_RETRY_AFTER_SECONDS
    from src.graph.state import STORED_MESSAGE_BYTES, STORED_MESSAGES
    from src.state.firestore_saver import MAX_VALUE_BYTES
    from src.state.guard import READ_SECONDS, RETRY_AFTER_SECONDS, WRITE_SECONDS

    return [
        f"the newest {STORED_MESSAGES} messages and at most {STORED_MESSAGE_BYTES:,} bytes",
        f"reads {READ_SECONDS:g} s, writes {WRITE_SECONDS:g} s, retention {STATE_TTL_DAYS}"
        f" days after the last write, at most {MAX_VALUE_BYTES:,} bytes per stored value,"
        f" and the history route reads at most {HISTORY_MESSAGES_RETURNED} messages within"
        f" {HISTORY_READ_SECONDS:g} seconds",
        f"timestamp {STATE_TTL_DAYS} days after the write",
        f"Reads are bounded at {READ_SECONDS:g} seconds and writes at {WRITE_SECONDS:g} seconds",
        f"a failed build is retried after {RETRY_AFTER_SECONDS:g} seconds",
        f"A value over {MAX_VALUE_BYTES:,} bytes",
        f"`Retry-After: {SHUTDOWN_RETRY_AFTER_SECONDS}`",
    ]


def test_service_limits_table_matches_settings_defaults() -> None:
    """M6 re-sync: the usage-limit and shutdown settings and their defaults."""
    defaults = Settings.model_construct()
    rows = table("service-limits")
    assert [code(r[0])[0] for r in rows] == [
        "RATE_LIMIT_TURNS_PER_HOUR",
        "RATE_LIMIT_CLIENT_HOP",
        "DAILY_SPEND_LIMIT_USD",
        "SHUTDOWN_CANCEL_SECONDS",
    ]
    for r in rows:
        name = code(r[0])[0]
        value = getattr(defaults, name.lower())
        documented = code(r[1])[0] if code(r[1]) else r[1]
        if isinstance(value, str):
            assert documented == value, name
        else:
            assert float(documented) == float(value), name


def test_stated_prose_bounds_match_the_constants() -> None:
    """E24: the numbers Section 0 lists as checked."""
    flat = squash(text())
    for phrase in stated_bounds():
        assert phrase in flat, phrase
