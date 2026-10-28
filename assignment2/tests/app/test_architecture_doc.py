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
)
# Files the document names that later milestones create (marked Pending in the text).
PENDING_FILES = {"docs/evaluation.md", "docs/cost_analysis.md", "deploy.sh", "Dockerfile"}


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


def test_named_repository_files_exist() -> None:
    names = REPOSITORY_PATH.findall(text())
    names += [n for n in ("deploy.sh", "Dockerfile") if f"`{n}`" in text()]
    assert names
    for name in names:
        if name in PENDING_FILES:
            continue
        assert list(ROOT.glob(name)), name


@pytest.mark.parametrize("name", ["state-schema", "agents", "rag-config", "agent-models"])
def test_a_missing_marker_fails(name: str) -> None:
    broken = text().replace(f"<!-- {name}:begin -->", "")
    with pytest.raises(AssertionError):
        block(name, broken)


def test_document_is_english_ascii() -> None:
    assert text().isascii()
