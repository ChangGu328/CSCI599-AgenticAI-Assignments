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
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from langchain_core.language_models.chat_models import BaseChatModel

from src.agents.sources import NOTES_HEADING, safe_web_url, strip_markers
from src.config import Provider, Settings
from src.graph.live_check import _turn_record, ascii_text
from src.graph.runner import stream_turn
from src.llm.catalog import PROVIDERS
from src.llm.executor import LLMExecutor
from src.mcp.tavily import McpCallOutcome, TavilyMCP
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


# Answer statuses under which finalize appended its Notes section (src/graph/finalize.py).
SYSTEM_NOTES_STATUSES: Final = frozenset({"partial", "fallback"})


def scoring_response(answer: str, *, system_notes: bool) -> str:
    """The answer as RAGAS scores it: no system Notes, no markers, no bare 'Sources:'.

    Only the Notes section finalize appended is removed: the last one, and only when
    the turn's status says finalize appended it. A "Notes:" section the model wrote
    itself is part of the answer and is scored."""
    text = answer.rsplit(NOTES_HEADING, 1)[0] if system_notes else answer
    text = strip_markers(text).rstrip()
    lines = text.splitlines()
    if lines and lines[-1].strip() == "Sources:":
        lines = lines[:-1]
    return "\n".join(lines).strip()


class RecordingTavily(TavilyMCP):
    """The production Tavily client, recording each web result's text by URL.

    The graph state need not keep source texts (a2-m6 stores sources without text to
    bound checkpoint size, ADR 0044), so the evaluator keeps the web texts the turn
    read here, keyed the way the source registry keys them (`safe_web_url`), keeping
    the longest text per URL as the registry does when an extracted page replaces a
    snippet. Only the evaluator builds it (ADR 0067)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.web_texts: dict[str, str] = {}

    def begin_turn(self) -> None:
        self.web_texts = {}

    async def call(self, tool_name: str, arguments: Mapping[str, Any]) -> McpCallOutcome:
        outcome = await super().call(tool_name, arguments)
        for result in outcome.results:
            url = safe_web_url(result.url)
            if url and len(result.content) > len(self.web_texts.get(url, "")):
                self.web_texts[url] = result.content
        return outcome


class ContextTexts:
    """Recovers each source's text outside production code (ADR 0067): corpus chunks
    from the same index by chunk ID (the text the retriever and `get_document` return
    is the stored document), web results from `RecordingTavily` by URL."""

    def __init__(self, deps: Any) -> None:
        self.deps = deps

    def begin_turn(self) -> None:
        tavily = getattr(self.deps.tools, "tavily", None)
        if isinstance(tavily, RecordingTavily):
            tavily.begin_turn()

    def chunk_texts(self, chunk_ids: Sequence[str]) -> dict[str, str]:
        if not chunk_ids or self.deps.index is None:
            return {}
        got = self.deps.index.get().get(ids=list(chunk_ids), include=["documents"])
        return {str(i): str(d or "") for i, d in zip(got["ids"], got["documents"], strict=True)}

    def web_texts(self) -> dict[str, str]:
        tavily = getattr(self.deps.tools, "tavily", None)
        return dict(tavily.web_texts) if isinstance(tavily, RecordingTavily) else {}

    def resolve(self, sources: Sequence[Mapping[str, Any]]) -> tuple[list[str], dict[str, Any]]:
        """The text of every source, in order, and a check record. A state text that is
        present must equal the recovered one; a source with no text left is listed."""
        chunk_ids = [str(e.get("chunk_id")) for e in sources if e.get("kind") == "chunk"]
        chunks = self.chunk_texts(chunk_ids)
        web = self.web_texts()
        texts: list[str] = []
        mismatched: list[str] = []
        empty: list[str] = []
        for entry in sources:
            key = str(entry.get("chunk_id") if entry.get("kind") == "chunk" else entry.get("url"))
            recovered = chunks.get(key, "") if entry.get("kind") == "chunk" else web.get(key, "")
            stated = str(entry.get("text") or "")
            if stated and recovered and stated != recovered:
                mismatched.append(str(entry.get("marker")))
            text = recovered or stated
            if not text:
                empty.append(str(entry.get("marker")))
            texts.append(text)
        check = {
            "sources": len(sources),
            "state_texts_present": sum(1 for e in sources if e.get("text")),
            "recovered": sum(1 for t in texts if t),
            "mismatched_markers": mismatched,
            "empty_markers": empty,
        }
        return texts, check


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def context_records(
    sources: Sequence[Mapping[str, Any]], texts: Sequence[str]
) -> list[dict[str, Any]]:
    """What the report stores per context: full PEP text, but only a digest of web text."""
    records = []
    for entry, text in zip(sources, texts, strict=True):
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


def _words(text: str) -> str:
    return " ".join(text.lower().split()).rstrip(".")


def says_not_in_sources(text: str) -> bool:
    """True when the text contains the fixed not-in-sources sentence (any spacing)."""
    return _words(NOT_IN_SOURCES) in _words(text)


def is_refusal(response: str, citation_status: str | None) -> bool:
    """A refusal: the final check says not_in_sources, or the whole scored response is
    the not-in-sources sentence (a citation repair can add markers to a refusal). A
    cited answer that refuses only one part is not a refusal (ADR 0065)."""
    return citation_status == STATUS_NOT_IN_SOURCES or _words(response) == _words(NOT_IN_SOURCES)


def answer_writer(record: Mapping[str, Any]) -> str | None:
    """The provider of the successful finalize attempt; None if finalize never succeeded."""
    for call in record.get("llm_calls") or []:
        if call.get("call_site") != "finalize":
            continue
        for attempt in call.get("attempts") or []:
            if attempt.get("outcome") == "success":
                return str(attempt.get("provider"))
    return None


def any_call_succeeded(record: Mapping[str, Any]) -> bool:
    return any(
        attempt.get("outcome") == "success"
        for call in record.get("llm_calls") or []
        for attempt in call.get("attempts") or []
    )


TurnGuard = Callable[[float], bool]


async def stream_question(
    graph: Any, deps: Any, query: str, session: str, guard: TurnGuard | None
) -> tuple[dict[str, Any], list[dict[str, Any]], float | None, float]:
    """One turn through `stream_turn` (the generator the API consumes). After every
    routed call the guard sees the turn's cost so far; False stops the turn there, so
    at most the call in flight passes the budget (the M4 live-check bound)."""
    items: list[dict[str, Any]] = []
    state: dict[str, Any] = {}
    started = time.monotonic()
    first_token: float | None = None
    cost = 0.0
    stream = stream_turn(graph, deps, query, session)
    try:
        async for item in stream:
            if item.get("kind") == "result":
                state = dict(item["state"])
                continue
            if item.get("kind") == "token" and first_token is None and item.get("text"):
                first_token = time.monotonic() - started
            items.append(item)
            if item.get("type") == "llm_call":
                cost += float(item.get("total_cost_usd") or 0.0)
                if guard is not None and not guard(cost):
                    items.append({"kind": "stopped_at_cap", "cost_usd": round(cost, 6)})
                    break
    finally:
        await stream.aclose()
    return state, items, first_token, time.monotonic() - started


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
    guard: TurnGuard | None,
) -> GraphSample:
    """Run one frozen question through the graph and build its sample."""
    tokens_before = int(deps.tools.query_embedding_tokens)
    session = f"{SESSION_PREFIX}-{configuration}-{item['id']}"
    resolver = ContextTexts(deps)
    resolver.begin_turn()
    state, items, first_token, seconds = await stream_question(
        graph, deps, item["question"], session, guard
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
    response = scoring_response(
        answer, system_notes=state.get("answer_status") in SYSTEM_NOTES_STATUSES
    )
    record["refusal"] = is_refusal(response, citation_status)
    record["partial_refusal"] = not record["refusal"] and says_not_in_sources(response)
    record["answer_writer"] = answer_writer(record)
    record["any_call_succeeded"] = any_call_succeeded(record)
    record["label_hits"] = label_hits(sources, item["sources"])
    texts, record["context_check"] = resolver.resolve(sources)
    record["contexts"] = context_records(sources, texts)
    record["corpus_failures"] = [
        e for e in state.get("agent_errors") or [] if e.get("error_kind") == "retrieval_error"
    ]
    sample = GraphSample(
        question_id=item["id"],
        configuration=configuration,
        question=item["question"],
        reference=item["reference"],
        status="answered",
        answer=answer,
        response=response,
        contexts=texts,
        record=record,
    )
    agent_answered = any(r.get("answer") for r in state.get("agent_results") or [])
    if record["stopped_at_cap"]:
        sample.status, sample.failure = "failed", "stopped at the cost cap"
    elif record["graph_error"]:
        sample.status, sample.failure = "failed", "the graph raised an error"
    elif not record["any_call_succeeded"]:
        sample.status, sample.failure = "failed", "no model call succeeded (outage)"
    elif state.get("answer_status") == "fallback" and not agent_answered:
        sample.status, sample.failure = "failed", "finalize failed and no agent answered"
    elif record["corpus_failures"]:
        sample.status, sample.failure = "failed", "a corpus tool failed (index or embeddings)"
    elif record["context_check"]["empty_markers"] or record["context_check"]["mismatched_markers"]:
        sample.status, sample.failure = "failed", "a source's text could not be recovered"
    elif not sample.response:
        sample.status, sample.failure = "failed", "empty answer"
    return sample
