"""Assignment 2 M1 compatibility probes.

Run from the assignment directory with the locked environment:

    uv run --frozen python scripts/compatibility.py --offline --output <fresh evidence path>
    uv run --frozen python scripts/compatibility.py --online --output <fresh evidence path>

Offline probes need no network and no credentials. Labeled test doubles (fixed
vectors, a fake chat model) stand in for providers and never count as provider
evidence. Online probes make a small, bounded number of real calls, one per
provider and capability, and record observable facts only: model IDs, token
counts, timings, and status. Secrets, URLs with credentials, and model output
text are never printed or persisted.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import warnings
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any, Literal, TypedDict

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pydantic import SecretStr  # noqa: E402

from src.config import Settings, redact_url  # noqa: E402

warnings.filterwarnings("ignore")
# RAGAS posts usage analytics to a third party unless this opt-out is set
# (ragas/_analytics.py in ragas 0.4.3, cached on first use). Set it before any
# RAGAS import, keeping an explicit user choice (ADR 0016).
os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")
ProbeResult = dict[str, Any]
Probe = Callable[[], Awaitable[dict[str, Any]]]
URL_QUERY = re.compile(r"(https?://[^\s?#'\"]+)\?[^\s'\"]*")
CHAT_PROMPT = "Reply with the single word: ready"
MAX_OUTPUT_TOKENS = 1024
CALL_TIMEOUT_SECONDS = 90.0


class ProbeFailure(Exception):
    """A probe ran but its acceptance condition did not hold."""


def scrub(text: str, secrets: list[str]) -> str:
    """Remove secrets and URL query strings, force ASCII, and bound the length."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = URL_QUERY.sub(r"\1?[REDACTED]", text)
    text = text.encode("ascii", errors="backslashreplace").decode("ascii")
    return text[:400]


async def run_probe(name: str, probe: Probe, secrets: list[str]) -> ProbeResult:
    started = time.perf_counter()
    try:
        details = await probe()
        status = "passed"
        error = None
    except ProbeFailure as failure:
        details, status, error = {}, "failed", scrub(str(failure), secrets)
    except Exception as exc:  # noqa: BLE001 - every failure is reported, never raised
        details, status = {}, "failed"
        error = scrub(f"{type(exc).__name__}: {exc}", secrets)
    result: ProbeResult = {
        "name": name,
        "status": status,
        "seconds": round(time.perf_counter() - started, 3),
        "details": details,
    }
    if error:
        result["error"] = error
    return result


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ProbeFailure(message)


# ---------------------------------------------------------------- offline


async def probe_pinned_versions() -> dict[str, Any]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    specs = project["project"]["dependencies"] + project["dependency-groups"]["dev"]
    installed, mismatches = {}, []
    for spec in specs:
        name, _, pinned = spec.partition("==")
        version = metadata.version(name)
        installed[name] = version
        if version != pinned:
            mismatches.append(f"{name}: pinned {pinned}, installed {version}")
    require(not mismatches, "; ".join(mismatches))
    require(platform.python_version().startswith("3.13."), "Python 3.13 is required.")
    return {"python": platform.python_version(), "packages": installed}


async def probe_chroma_embedded() -> dict[str, Any]:
    import chromadb
    from chromadb.config import Settings as ChromaSettings

    # Labeled test double: fixed 4-dimensional vectors instead of real embeddings.
    vectors = {"doc-a": [1.0, 0.0, 0.0, 0.0], "doc-b": [0.0, 1.0, 0.0, 0.0]}
    vectors["doc-c"] = [0.0, 0.0, 1.0, 0.0]
    with tempfile.TemporaryDirectory() as directory:
        client = chromadb.PersistentClient(
            path=directory, settings=ChromaSettings(anonymized_telemetry=False)
        )
        collection = client.get_or_create_collection(
            "m1_probe", embedding_function=None, configuration={"hnsw": {"space": "cosine"}}
        )
        embeddings: list[Sequence[float] | Sequence[int]] = list(vectors.values())
        collection.add(
            ids=list(vectors),
            embeddings=embeddings,
            documents=[f"text of {key}" for key in vectors],
            metadatas=[{"source": key} for key in vectors],
        )
        # Reopen in a separate process so the check reads from disk, not a cache.
        reader = (
            "import json,sys,chromadb\n"
            "from chromadb.config import Settings\n"
            "c=chromadb.PersistentClient(path=sys.argv[1],"
            "settings=Settings(anonymized_telemetry=False))\n"
            "col=c.get_collection('m1_probe',embedding_function=None)\n"
            "r=col.query(query_embeddings=[[0.1,0.9,0.0,0.0]],n_results=2)\n"
            "print(json.dumps({'count':col.count(),'top':r['ids'][0],"
            "'space':col.configuration_json['hnsw']['space']}))\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", reader, directory],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        require(completed.returncode == 0, "Reopening the persisted index failed.")
        reopened = json.loads(completed.stdout.strip().splitlines()[-1])
    require(reopened["count"] == 3, "Persisted collection does not hold 3 records.")
    require(reopened["top"][0] == "doc-b", "Nearest-neighbor query returned the wrong record.")
    require(reopened["space"] == "cosine", "Collection is not using cosine distance.")
    return {
        "mode": "embedded PersistentClient, no Chroma server",
        "telemetry_disabled": client.get_settings().anonymized_telemetry is False,
        "reopened_in_new_process": reopened,
        "test_double": "fixed 4-dimensional vectors",
    }


class StreamState(TypedDict):
    question: str
    answer: str


def build_stream_graph(token_delay: float) -> Any:
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.messages import AIMessage
    from langgraph.config import get_stream_writer
    from langgraph.graph import END, START, StateGraph

    async def plan(state: StreamState) -> dict[str, Any]:
        get_stream_writer()({"type": "node_start", "node": "plan"})
        return {}

    async def answer(state: StreamState) -> dict[str, Any]:
        writer = get_stream_writer()
        writer({"type": "node_start", "node": "answer"})
        # Labeled test double: a fake chat model that streams fixed words.
        model = GenericFakeChatModel(messages=iter([AIMessage(content="alpha beta gamma delta")]))
        text = ""
        async for chunk in model.astream(state["question"]):
            text += str(chunk.content)
            writer({"type": "token", "text": str(chunk.content)})
            await asyncio.sleep(token_delay)
        return {"answer": text}

    graph = StateGraph(StreamState)
    graph.add_node("plan", plan)
    graph.add_node("answer", answer)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "answer")
    graph.add_edge("answer", END)
    return graph.compile()


async def probe_langgraph_streaming() -> dict[str, Any]:
    graph = build_stream_graph(token_delay=0.0)
    modes: list[str] = []
    custom: list[dict[str, Any]] = []
    message_chunks = 0
    async for mode, chunk in graph.astream(
        {"question": "probe", "answer": ""}, stream_mode=["custom", "messages", "updates"]
    ):
        modes.append(mode)
        if mode == "custom":
            custom.append(chunk)
        elif mode == "messages" and str(chunk[0].content):
            message_chunks += 1
    node_starts = [event["node"] for event in custom if event["type"] == "node_start"]
    tokens = [event for event in custom if event["type"] == "token"]
    require(node_starts == ["plan", "answer"], f"Unexpected node order: {node_starts}")
    require(len(tokens) >= 4, "Too few custom token events.")
    require(message_chunks >= 4, "Messages stream mode did not capture model tokens.")
    require(modes.index("custom") < modes.index("messages"), "Trace did not precede tokens.")
    return {
        "stream_modes_seen": sorted(set(modes)),
        "custom_token_events": len(tokens),
        "message_chunks": message_chunks,
        "node_order": node_starts,
        "test_double": "GenericFakeChatModel",
    }


async def probe_checkpointer_threads() -> dict[str, Any]:
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, MessagesState, StateGraph

    def count_turns(state: MessagesState) -> dict[str, Any]:
        turns = sum(isinstance(message, HumanMessage) for message in state["messages"])
        return {"messages": [AIMessage(content=f"turns={turns}")]}

    graph = StateGraph(MessagesState)
    graph.add_node("count", count_turns)
    graph.add_edge(START, "count")
    graph.add_edge("count", END)
    app = graph.compile(checkpointer=InMemorySaver())

    async def ask(thread: str) -> str:
        result = await app.ainvoke(
            {"messages": [HumanMessage(content="hi")]},
            {"configurable": {"thread_id": thread}},
        )
        return str(result["messages"][-1].content)

    first, second, other = await ask("t1"), await ask("t1"), await ask("t2")
    require((first, second, other) == ("turns=1", "turns=2", "turns=1"), "Thread memory failed.")
    return {"same_thread": [first, second], "other_thread": other, "saver": "InMemorySaver"}


async def probe_checkpoint_conformance_harness() -> dict[str, Any]:
    from langgraph.checkpoint.conformance import checkpointer_test, validate
    from langgraph.checkpoint.memory import InMemorySaver

    @checkpointer_test(name="InMemorySaver")
    async def memory_saver() -> AsyncIterator[InMemorySaver]:
        yield InMemorySaver()

    report = await validate(memory_saver)
    results = {
        str(getattr(capability, "value", capability)): {
            "passed": result.passed,
            "tests_passed": result.tests_passed,
            "tests_failed": result.tests_failed,
        }
        for capability, result in report.results.items()
    }
    require(report.passed_all_base(), "Reference saver failed the base conformance suite.")
    return {
        "purpose": "Proves the official conformance suite runs on these pins; M6 runs it "
        "against the Firestore saver.",
        "conformance_level": report.conformance_level(),
        "capabilities": results,
    }


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


async def probe_fastapi_sse() -> dict[str, Any]:
    import httpx
    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import StreamingResponse

    graph = build_stream_graph(token_delay=0.25)
    app = FastAPI()

    def frame(event: str, data: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(data)}\n\n"

    @app.post("/probe/stream")
    async def stream() -> StreamingResponse:
        async def frames() -> AsyncIterator[str]:
            async for event in graph.astream(
                {"question": "probe", "answer": ""}, stream_mode="custom"
            ):
                kind = "token" if event["type"] == "token" else "trace"
                yield frame(kind, event)
            yield frame("done", {})

        return StreamingResponse(
            frames(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.05)
        require(server.started, "Local uvicorn server did not start.")
        arrivals: list[tuple[str, float]] = []
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=30) as client:
            async with client.stream("POST", f"http://127.0.0.1:{port}/probe/stream") as response:
                content_type = response.headers.get("content-type", "")
                async for line in response.aiter_lines():
                    if line.startswith("event: "):
                        arrivals.append((line[7:], time.perf_counter() - started))
    finally:
        server.should_exit = True
        thread.join(timeout=10)
    events = [name for name, _ in arrivals]
    tokens = [moment for name, moment in arrivals if name == "token"]
    done = next(moment for name, moment in arrivals if name == "done")
    require(content_type.startswith("text/event-stream"), "Wrong SSE content type.")
    require(events[-1] == "done" and events[0] == "trace", f"Unexpected frame order: {events}")
    require(len(tokens) >= 4, "Too few token frames.")
    require(done - tokens[0] >= 0.5, "Tokens were not delivered incrementally.")
    return {
        "transport": "real HTTP to a local uvicorn server",
        "frames": events,
        "first_token_seconds": round(tokens[0], 3),
        "done_seconds": round(done, 3),
        "content_type": content_type,
    }


async def probe_ragas_offline() -> dict[str, Any]:
    from ragas import EvaluationDataset, SingleTurnSample
    from ragas.metrics import (
        Faithfulness,
        LLMContextPrecisionWithReference,
        LLMContextRecall,
        ResponseRelevancy,
    )

    sample = SingleTurnSample(
        user_input="What does PEP 8 cover?",
        retrieved_contexts=["PEP 8 gives coding conventions for Python code."],
        response="PEP 8 covers Python coding conventions.",
        reference="PEP 8 is the style guide for Python code.",
    )
    dataset = EvaluationDataset(samples=[sample])
    metrics = [
        Faithfulness(),
        ResponseRelevancy(),
        LLMContextPrecisionWithReference(),
        LLMContextRecall(),
    ]
    return {
        "ragas_version": metadata.version("ragas"),
        "metrics": [metric.name for metric in metrics],
        "dataset_rows": len(dataset),
        "note": "Scores need a judge model; see the online ragas probe.",
    }


async def probe_firestore_client_offline() -> dict[str, Any]:
    from google.cloud import firestore
    from langgraph.checkpoint.base import BaseCheckpointSaver

    require(hasattr(firestore, "AsyncClient"), "google-cloud-firestore has no AsyncClient.")
    methods = ["aget_tuple", "alist", "aput", "aput_writes", "adelete_thread"]
    require(all(hasattr(BaseCheckpointSaver, name) for name in methods), "Saver API changed.")
    return {
        "google_cloud_firestore": metadata.version("google-cloud-firestore"),
        "saver_methods_to_implement": methods,
        "note": "A live write/read needs the Firestore emulator or a project; see --firestore-*.",
    }


async def probe_secret_redaction() -> dict[str, Any]:
    # Built at runtime so the source never contains a key-shaped literal.
    sentinel = "-".join(["tvly", "SENTINEL", "redaction", "probe", "0123456789"])
    settings = Settings(_env_file=None, tavily_api_key=SecretStr(sentinel))  # type: ignore[call-arg]
    endpoint = settings.tavily_endpoint()
    message = f"ConnectError: failed to reach {endpoint}"
    require(sentinel in endpoint, "Endpoint does not carry the key.")
    require(sentinel not in settings.public_tavily_endpoint(), "Public endpoint leaks the key.")
    require(sentinel not in scrub(message, []), "URL query scrubbing failed.")
    require(sentinel not in scrub(sentinel, [sentinel]), "Secret scrubbing failed.")
    return {
        "public_endpoint": settings.public_tavily_endpoint(),
        "scrubbed_example": scrub(message, []),
    }


async def probe_anthropic_payload_has_no_sampling_params() -> dict[str, Any]:
    from langchain_anthropic import ChatAnthropic
    from langchain_core.messages import HumanMessage

    # Field aliases differ from the documented keyword names, so pass a mapping.
    params: dict[str, Any] = {
        "model": "claude-sonnet-5-5",
        "api_key": "placeholder-not-a-key",
        "max_tokens": 64,
    }
    model = ChatAnthropic(**params)
    payload = model._get_request_payload([HumanMessage(content="hi")])
    sent = sorted(key for key in ("temperature", "top_p", "top_k") if key in payload)
    require(not sent, f"Anthropic payload carries sampling parameters: {sent}")
    return {"payload_keys": sorted(payload), "sampling_params_sent": sent}


OFFLINE: dict[str, Probe] = {
    "pinned_versions": probe_pinned_versions,
    "chroma_embedded": probe_chroma_embedded,
    "langgraph_streaming": probe_langgraph_streaming,
    "checkpointer_threads": probe_checkpointer_threads,
    "checkpoint_conformance_harness": probe_checkpoint_conformance_harness,
    "fastapi_sse": probe_fastapi_sse,
    "ragas_offline": probe_ragas_offline,
    "firestore_client_offline": probe_firestore_client_offline,
    "secret_redaction": probe_secret_redaction,
    "anthropic_payload_has_no_sampling_params": probe_anthropic_payload_has_no_sampling_params,
}


# ---------------------------------------------------------------- online


def secret(settings: Settings, provider: Literal["openai", "anthropic", "google", "tavily"]) -> str:
    value = {
        "openai": settings.openai_api_key,
        "anthropic": settings.anthropic_api_key,
        "google": settings.google_api_key,
        "tavily": settings.tavily_api_key,
    }[provider]
    if value is None:
        raise ProbeFailure(f"Blocked: the {provider} credential is not configured.")
    return value.get_secret_value()


def chat_model(settings: Settings, provider: Literal["openai", "anthropic", "google"]) -> Any:
    key = secret(settings, provider)
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=settings.openai_model,
            api_key=SecretStr(key),
            max_completion_tokens=MAX_OUTPUT_TOKENS,
            stream_usage=True,
            timeout=CALL_TIMEOUT_SECONDS,
            max_retries=1,
        )
    if provider == "anthropic":
        from langchain_anthropic import ChatAnthropic

        # Never pass temperature, top_p, or top_k to Anthropic (rejected since
        # API version 2026-10-21; non-default values are rejected by Sonnet 5.5).
        params: dict[str, Any] = {
            "model": settings.anthropic_model,
            "api_key": SecretStr(key),
            "max_tokens": MAX_OUTPUT_TOKENS,
            "timeout": CALL_TIMEOUT_SECONDS,
            "max_retries": 1,
        }
        return ChatAnthropic(**params)
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        api_key=key,
        max_tokens=MAX_OUTPUT_TOKENS,
        timeout=CALL_TIMEOUT_SECONDS,
        max_retries=1,
    )


def online_probes(settings: Settings) -> dict[str, Probe]:
    async def model_catalog() -> dict[str, Any]:
        import anthropic
        import openai
        from google import genai

        found: dict[str, Any] = {}
        openai_model = await asyncio.to_thread(
            openai.OpenAI(api_key=secret(settings, "openai")).models.retrieve,
            settings.openai_model,
        )
        found["openai"] = {"id": openai_model.id, "owned_by": openai_model.owned_by}
        anthropic_model = await asyncio.to_thread(
            anthropic.Anthropic(api_key=secret(settings, "anthropic")).models.retrieve,
            settings.anthropic_model,
        )
        found["anthropic"] = {
            "id": anthropic_model.id,
            "display_name": anthropic_model.display_name,
            "max_input_tokens": getattr(anthropic_model, "max_input_tokens", None),
        }
        google_client = genai.Client(api_key=secret(settings, "google"))
        google_model = await asyncio.to_thread(
            google_client.models.get, model=settings.gemini_model
        )
        found["google"] = {
            "name": google_model.name,
            "input_token_limit": google_model.input_token_limit,
            "output_token_limit": google_model.output_token_limit,
        }
        require(found["openai"]["id"] == settings.openai_model, "OpenAI model ID differs.")
        require(found["anthropic"]["id"] == settings.anthropic_model, "Anthropic model ID differs.")
        require(
            str(found["google"]["name"]).endswith(settings.gemini_model), "Gemini model differs."
        )
        return found

    def chat_probe(provider: Literal["openai", "anthropic", "google"]) -> Probe:
        async def probe() -> dict[str, Any]:
            from langchain_core.messages import HumanMessage

            model = chat_model(settings, provider)
            started = time.perf_counter()
            first: float | None = None
            chunks = 0
            final: Any = None
            async for chunk in model.astream([HumanMessage(content=CHAT_PROMPT)]):
                chunks += 1
                if first is None and chunk.text:
                    first = time.perf_counter() - started
                final = chunk if final is None else final + chunk
            require(final is not None and bool(final.text), "Empty response.")
            usage = final.usage_metadata or {}
            reported = final.response_metadata.get("model_name") or final.response_metadata.get(
                "model"
            )
            return {
                "requested_model": settings.provider_model(provider),
                "reported_model": reported,
                "stream_chunks": chunks,
                "first_text_seconds": round(first or 0.0, 3),
                "total_seconds": round(time.perf_counter() - started, 3),
                "input_tokens": usage.get("input_tokens"),
                "output_tokens": usage.get("output_tokens"),
                "answer_matches_prompt": "ready" in final.text.lower(),
                "answer_chars": len(final.text),
            }

        return probe

    def structured_probe(provider: Literal["openai", "anthropic", "google"]) -> Probe:
        async def probe() -> dict[str, Any]:
            from pydantic import BaseModel

            class RouteProbe(BaseModel):
                next_agent: Literal["research", "summary", "data", "finish"]
                reason: str

            model = chat_model(settings, provider).with_structured_output(
                RouteProbe, method="json_schema"
            )
            decision = await model.ainvoke(
                "Route this user request to one agent: research (web and corpus "
                "questions), summary (summarize a document), data (counts and filters "
                "over document metadata), or finish. Request: 'How many PEPs have the "
                "status Final?' Give a one-sentence reason."
            )
            require(isinstance(decision, RouteProbe), "Structured output did not validate.")
            return {"method": "json_schema", "next_agent": decision.next_agent}

        return probe

    async def embeddings() -> dict[str, Any]:
        from langchain_openai import OpenAIEmbeddings

        model = OpenAIEmbeddings(
            model=settings.openai_embedding_model, api_key=SecretStr(secret(settings, "openai"))
        )
        vector = await model.aembed_query("PEP 8 style guide for Python code")
        require(len(vector) > 0, "Empty embedding.")
        return {"model": settings.openai_embedding_model, "dimensions": len(vector)}

    async def tavily_mcp() -> dict[str, Any]:
        from langchain_mcp_adapters.client import MultiServerMCPClient

        secret(settings, "tavily")
        client = MultiServerMCPClient(
            {"tavily": {"transport": "streamable_http", "url": settings.tavily_endpoint()}}
        )
        tools = await asyncio.wait_for(client.get_tools(), timeout=CALL_TIMEOUT_SECONDS)
        names = sorted(tool.name for tool in tools)
        search = next(
            (tool for tool in tools if tool.name in ("tavily_search", "tavily-search")), None
        )
        require(search is not None, f"No Tavily search tool among {names}.")
        assert search is not None
        result = await asyncio.wait_for(
            search.ainvoke({"query": "latest stable Python release", "max_results": 1}),
            timeout=CALL_TIMEOUT_SECONDS,
        )
        require(bool(result), "Empty Tavily result.")
        schema = search.args if isinstance(search.args, dict) else {}
        return {
            "endpoint": settings.public_tavily_endpoint(),
            "transport": "streamable_http",
            "key_location": "tavilyApiKey query parameter",
            "tools": names,
            "search_tool": search.name,
            "search_tool_arguments": sorted(schema),
            "result_type": type(result).__name__,
            "result_items": len(result) if isinstance(result, list | tuple) else 1,
        }

    async def ragas_online() -> dict[str, Any]:
        from langchain_openai import ChatOpenAI, OpenAIEmbeddings
        from ragas import EvaluationDataset, SingleTurnSample, evaluate
        from ragas.dataset_schema import EvaluationResult
        from ragas.embeddings import LangchainEmbeddingsWrapper
        from ragas.llms import LangchainLLMWrapper
        from ragas.metrics import (
            Faithfulness,
            LLMContextPrecisionWithReference,
            LLMContextRecall,
            ResponseRelevancy,
        )

        key = SecretStr(secret(settings, "openai"))
        # The reasoning model accepts only its default temperature, so RAGAS must
        # not override it (bypass_temperature is the RAGAS option for such models).
        judge = LangchainLLMWrapper(
            ChatOpenAI(model=settings.openai_model, api_key=key, timeout=CALL_TIMEOUT_SECONDS),
            bypass_temperature=True,
        )
        embedder = LangchainEmbeddingsWrapper(
            OpenAIEmbeddings(model=settings.openai_embedding_model, api_key=key)
        )
        sample = SingleTurnSample(
            user_input="What does PEP 8 cover?",
            retrieved_contexts=[
                "PEP 8 gives coding conventions for the Python code in the standard library."
            ],
            response="PEP 8 gives coding conventions for Python code.",
            reference="PEP 8 is the style guide with coding conventions for Python code.",
        )
        result = await asyncio.to_thread(
            evaluate,
            EvaluationDataset(samples=[sample]),
            metrics=[
                Faithfulness(),
                ResponseRelevancy(),
                LLMContextPrecisionWithReference(),
                LLMContextRecall(),
            ],
            llm=judge,
            embeddings=embedder,
            raise_exceptions=True,
            show_progress=False,
        )
        require(isinstance(result, EvaluationResult), "RAGAS returned no result.")
        assert isinstance(result, EvaluationResult)
        scores = {name: round(float(value), 4) for name, value in result.scores[0].items()}
        require(len(scores) == 4, f"Expected four metric scores, got {sorted(scores)}.")
        return {"judge_model": settings.openai_model, "scores": scores, "samples": 1}

    return {
        "model_catalog": model_catalog,
        "chat_stream_openai": chat_probe("openai"),
        "chat_stream_anthropic": chat_probe("anthropic"),
        "chat_stream_google": chat_probe("google"),
        "structured_output_openai": structured_probe("openai"),
        "structured_output_anthropic": structured_probe("anthropic"),
        "structured_output_google": structured_probe("google"),
        "openai_embeddings": embeddings,
        "tavily_remote_mcp": tavily_mcp,
        "ragas_online": ragas_online,
    }


def firestore_probe(target: str, emulator: bool) -> Probe:
    async def probe() -> dict[str, Any]:
        from google.cloud import firestore

        if emulator:
            os.environ["FIRESTORE_EMULATOR_HOST"] = target
            project = "demo-csci599-a2"
        else:
            project = target
        client = firestore.AsyncClient(project=project)
        document = client.collection("m1_probe").document(f"probe-{os.getpid()}-{time.time_ns()}")
        await document.set({"turns": 1, "note": "m1 compatibility probe"})

        @firestore.async_transactional
        async def increment(transaction: Any) -> int:
            snapshot = await document.get(transaction=transaction)
            turns = int(snapshot.get("turns")) + 1
            transaction.update(document, {"turns": turns})
            return turns

        turns = await increment(client.transaction())
        reread = (await document.get()).to_dict() or {}
        await document.delete()
        require(turns == 2 and reread.get("turns") == 2, "Transactional update failed.")
        return {"backend": "emulator" if emulator else "project", "write_read_transaction": True}

    return probe


async def main_async(args: argparse.Namespace) -> int:
    settings = Settings(_env_file=args.env_file)  # type: ignore[call-arg]
    secrets = [
        value.get_secret_value()
        for value in (
            settings.openai_api_key,
            settings.anthropic_api_key,
            settings.google_api_key,
            settings.tavily_api_key,
        )
        if value is not None
    ]
    probes: dict[str, Probe] = {}
    if args.offline:
        probes.update(OFFLINE)
    if args.online:
        probes.update(online_probes(settings))
    if args.firestore_emulator:
        probes["firestore_emulator"] = firestore_probe(args.firestore_emulator, emulator=True)
    if args.firestore_project:
        probes["firestore_project"] = firestore_probe(args.firestore_project, emulator=False)
    if args.only:
        probes = {name: probe for name, probe in probes.items() if name in set(args.only)}
    if not probes:
        raise SystemExit("Choose --offline, --online, or a --firestore-* probe.")
    results = [await run_probe(name, probe, secrets) for name, probe in probes.items()]
    report = {
        "captured_at_utc": datetime.now(UTC).isoformat(),
        "scope": "Assignment 2 M1 compatibility probes",
        "modes": [m for m in ("offline", "online") if getattr(args, m)],
        "env_file_present": bool(args.env_file and Path(args.env_file).is_file()),
        "credentials_configured": settings.credential_status(),
        "results": results,
        "passed": all(result["status"] == "passed" for result in results),
        "limitations": "Test doubles are labeled in offline results. Model output text, "
        "tool output, secrets, and credentialed URLs are not recorded.",
    }
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        path = Path(args.output)
        if path.exists():
            raise SystemExit("Refusing to overwrite existing evidence; choose a fresh path.")
        path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report["passed"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Run probes with no network.")
    parser.add_argument("--online", action="store_true", help="Run bounded live probes.")
    parser.add_argument("--env-file", default=str(ROOT / ".env"), help="Credential file path.")
    parser.add_argument("--firestore-emulator", metavar="HOST:PORT")
    parser.add_argument("--firestore-project", metavar="PROJECT_ID")
    parser.add_argument("--only", nargs="*", help="Run only the named probes.")
    parser.add_argument("--output", help="Fresh evidence path to write.")
    return asyncio.run(main_async(parser.parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())

__all__ = ["main", "redact_url", "scrub"]
