"""RAGAS samples from real graph turns (ADR 0061 Sections 1 to 3).

Each frozen question runs as one turn through `src.graph.runner.stream_turn`, the
generator `POST /api/chat` consumes, with a fresh session. The sample is built from
the turn's final state:

- `response`: `final_answer` without the Notes section and without `[S#]`/`[W#]`
  markers (and without a bare "Sources:" line left by a citation repair);
- `contexts`: the text of every source the turn read (`state["sources"]`), in the
  order first read, corpus chunks and web results alike;
- the cited markers, routes, tools, usage, and cost come from the trace.

`make_executor` builds the routed production executor, or an evaluation-only
executor in which a single provider counts as configured, so every call site routes
to it (the forced-provider comparison). That override exists only here; the API
never builds it.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from langchain_core.language_models.chat_models import BaseChatModel

from src.agents.sources import strip_markers, without_notes
from src.config import Provider, Settings
from src.graph.live_check import _turn_record, ascii_text, run_one
from src.llm.catalog import PROVIDERS
from src.llm.executor import LLMExecutor
from src.rag.citations import NOT_IN_SOURCES, STATUS_NOT_IN_SOURCES
from src.rag.embeddings import cost_usd as embedding_cost_usd

ROUTED: Final = "routed"
FORCED: Final[dict[str, Provider]] = {
    "forced-openai": "openai",
    "forced-anthropic": "anthropic",
    "forced-google": "google",
}
CONFIGURATIONS: Final = (ROUTED, *FORCED)
SESSION_PREFIX: Final = "m9a-ragas"


def make_executor(
    settings: Settings,
    configuration: str,
    *,
    model_factory: Callable[[Provider], BaseChatModel] | None = None,
) -> LLMExecutor:
    """The routed executor, or one where only the forced provider is configured."""
    if configuration == ROUTED:
        return LLMExecutor(settings, model_factory=model_factory)
    if configuration not in FORCED:
        raise ValueError(f"Unknown configuration {configuration!r}.")
    forced = FORCED[configuration]
    configured = {
        provider: provider == forced and settings.provider_key(provider) is not None
        for provider in PROVIDERS
    }
    return LLMExecutor(settings, model_factory=model_factory, configured=configured)


def scoring_response(answer: str) -> str:
    """The answer as RAGAS scores it: no Notes, no markers, no bare 'Sources:' line."""
    text = strip_markers(without_notes(answer)).rstrip()
    lines = text.splitlines()
    if lines and lines[-1].strip() == "Sources:":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def context_records(sources: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What the report stores per context: full PEP text, but only a digest of web text."""
    records = []
    for entry in sources:
        text = str(entry.get("text") or "")
        record: dict[str, Any] = {
            "marker": entry.get("marker"),
            "kind": entry.get("kind"),
            "agent": entry.get("agent"),
            "tool": entry.get("tool"),
            "title": ascii_text(str(entry.get("title") or "")),
            "url": entry.get("url"),
            "chars": len(text),
            "text_sha256": _sha256(text),
        }
        if entry.get("kind") == "chunk":
            record.update(
                chunk_id=entry.get("chunk_id"),
                pep_number=entry.get("pep_number"),
                section_path=ascii_text(str(entry.get("section_path") or "")),
                text=ascii_text(text),
            )
        records.append(record)
    return records


def says_not_in_sources(text: str) -> bool:
    """True when the text contains the fixed not-in-sources sentence (any spacing)."""
    return NOT_IN_SOURCES.lower().rstrip(".") in " ".join(text.lower().split())


def final_citation_status(items: Sequence[Mapping[str, Any]]) -> str | None:
    for item in items:
        if (
            item.get("kind") == "trace"
            and item.get("type") == "citation_check"
            and item.get("node") == "finalize"
            and item.get("stage") == "final"
        ):
            return str(item.get("status"))
    return None


def label_hits(
    sources: Sequence[Mapping[str, Any]], labels: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """ADR 0014 document and section hits of the turn's corpus sources (information)."""
    document = section = False
    for entry in sources:
        if entry.get("kind") != "chunk":
            continue
        path = str(entry.get("section_path") or "").lower()
        for label in labels:
            if int(entry.get("pep_number") or 0) != int(label["pep"]):
                continue
            document = True
            if str(label.get("section") or "").lower() in path:
                section = True
    return {"document_hit": document, "section_hit": section}


@dataclass
class GraphSample:
    """One frozen question answered by one configuration."""

    question_id: str
    configuration: str
    question: str
    reference: str
    status: str
    answer: str = ""
    response: str = ""
    contexts: list[str] = field(default_factory=list)
    record: dict[str, Any] = field(default_factory=dict)
    failure: str | None = None

    @property
    def scorable(self) -> bool:
        return self.status == "answered"

    @property
    def cost_usd(self) -> float:
        return float(self.record.get("cost_usd") or 0.0) + float(
            self.record.get("embedding_cost_usd") or 0.0
        )


async def run_question(
    graph: Any,
    deps: Any,
    configuration: str,
    item: Mapping[str, Any],
    *,
    budget: float | None,
) -> GraphSample:
    """Run one frozen question through the graph and build its sample."""
    tokens_before = int(deps.tools.query_embedding_tokens)
    session = f"{SESSION_PREFIX}-{configuration}-{item['id']}"
    state, items, first_token, seconds = await run_one(
        graph, deps, item["question"], session, budget=budget
    )
    record = _turn_record(item["id"], item["question"], state, items, first_token, seconds)
    record["embedding_cost_usd"] = round(
        embedding_cost_usd(int(deps.tools.query_embedding_tokens) - tokens_before), 8
    )
    record["stopped_at_cap"] = any(i.get("kind") == "stopped_at_cap" for i in items)
    record["route_decisions"] = [
        {
            k: item.get(k)
            for k in (
                "agent",
                "call_site",
                "attempt",
                "provider",
                "rule_id",
                "matched_rule_id",
                "dimension",
                "fallback_from",
            )
        }
        for item in items
        if item.get("kind") == "trace" and item.get("type") == "llm_route"
    ]
    sources = list(state.get("sources") or [])
    citation_status = final_citation_status(items)
    record["final_citation_status"] = citation_status
    answer = str(state.get("final_answer") or "")
    # A citation repair can append agent markers to a refusal, so the sentence counts too.
    record["refusal"] = citation_status == STATUS_NOT_IN_SOURCES or says_not_in_sources(
        scoring_response(answer)
    )
    record["label_hits"] = label_hits(sources, item["sources"])
    record["contexts"] = context_records(sources)
    sample = GraphSample(
        question_id=item["id"],
        configuration=configuration,
        question=item["question"],
        reference=item["reference"],
        status="answered",
        answer=answer,
        response=scoring_response(answer),
        contexts=[str(entry.get("text") or "") for entry in sources],
        record=record,
    )
    if record["stopped_at_cap"]:
        sample.status, sample.failure = "failed", "stopped at the cost cap"
    elif record["graph_error"]:
        sample.status, sample.failure = "failed", "the graph raised an error"
    elif not sample.response:
        sample.status, sample.failure = "failed", "empty answer"
    return sample
