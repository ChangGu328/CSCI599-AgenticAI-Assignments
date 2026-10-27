"""Build the graph runtime without letting any failure stop the app (REL-01).

`load_settings()` never raises. Invalid values fall back to their defaults one
field at a time, so a bad `TURN_DEADLINE_SECONDS` does not also drop the provider
keys; only the names of the rejected fields are kept (pydantic's error text can
echo the rejected input, which may be a credential).

`RuntimeHolder` builds the graph lazily and caches it. Building reads settings and
local paths only (`GraphDeps.from_settings`): no network call, no index opened, no
MCP discovery. If building fails anyway, the failure is recorded for `/health` and
the next request tries again; the app keeps serving the page and `/health`.

Conversation memory uses LangGraph's in-process `InMemorySaver` in this milestone.
It is not durable and is never described as durable; the Firestore saver and its
degrade path are M6.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError

from src.config import Settings
from src.graph import AgentState, GraphDeps, TurnContext, build_graph

# Fields checked together by the settings model validator (turn bounds).
TURN_BOUND_FIELDS: Final = (
    "turn_deadline_seconds",
    "finalize_reserve_seconds",
    "llm_attempt_timeout_seconds",
)


@dataclass
class LoadedSettings:
    settings: Settings
    # Names of settings whose configured values were rejected and replaced by defaults.
    rejected: list[str] = field(default_factory=list)
    # True when nothing could be read and every value is a default (no credentials).
    defaults_only: bool = False


def _rejected_fields(error: ValidationError) -> list[str]:
    names: set[str] = set()
    for item in error.errors():
        location = [str(part) for part in item.get("loc", ())]
        if location:
            names.add(location[0])
        else:
            names.update(TURN_BOUND_FIELDS)
    return sorted(names)


def load_settings(factory: Callable[..., Settings] = Settings) -> LoadedSettings:
    """Read the settings; never raises. Rejected values fall back to their defaults."""
    rejected: list[str] = []
    for _ in range(3):
        defaults = {
            name: Settings.model_fields[name].default
            for name in rejected
            if name in Settings.model_fields
        }
        try:
            return LoadedSettings(factory(**defaults), rejected)
        except ValidationError as error:
            more = [name for name in _rejected_fields(error) if name not in rejected]
            if not more:
                break
            rejected += more
        except Exception:  # noqa: BLE001 - an unreadable environment must not stop startup
            break
    return LoadedSettings(Settings.model_construct(), sorted(rejected), defaults_only=True)


Graph = CompiledStateGraph[AgentState, TurnContext, Any, Any]


@dataclass
class Runtime:
    """The long-lived graph services of one process."""

    deps: GraphDeps
    graph: Graph
    memory: dict[str, Any]


def memory_status(settings: Settings) -> dict[str, Any]:
    """Conversation-memory facts for `/health` (no store is contacted)."""
    status: dict[str, Any] = {
        "status": "ok",
        "backend": "memory",
        "durable": False,
        "detail": "In-process memory: a conversation lasts while this process runs.",
    }
    if settings.state_backend != "memory":
        status.update(
            status="degraded",
            configured_backend=settings.state_backend,
            detail="The configured durable store is not wired in this build; "
            "conversation memory is in-process only.",
        )
    return status


def build_runtime(loaded: LoadedSettings | None = None) -> Runtime:
    """The production runtime: real providers, Tavily, index, and in-process memory."""
    loaded = loaded or load_settings()
    deps = GraphDeps.from_settings(loaded.settings)
    graph = build_graph(deps, checkpointer=InMemorySaver())
    return Runtime(deps=deps, graph=graph, memory=memory_status(loaded.settings))


class RuntimeHolder:
    """Build the runtime once, on first need; remember a failure instead of raising."""

    def __init__(self, factory: Callable[[], Runtime]) -> None:
        self._factory = factory
        self._lock = threading.Lock()
        self._runtime: Runtime | None = None
        self.error: str | None = None
        self.attempts = 0

    @property
    def runtime(self) -> Runtime | None:
        return self._runtime

    def get(self) -> Runtime | None:
        """The runtime, building it if needed. None (with `error` set) if building fails."""
        if self._runtime is not None:
            return self._runtime
        with self._lock:
            if self._runtime is None:
                self.attempts += 1
                try:
                    self._runtime = self._factory()
                    self.error = None
                except Exception as error:  # noqa: BLE001 - startup and requests must go on
                    # The class name only: an exception message could carry a value.
                    self.error = type(error).__name__
            return self._runtime
