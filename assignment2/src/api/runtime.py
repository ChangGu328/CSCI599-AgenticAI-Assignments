"""Build the graph runtime without letting any failure stop the app (REL-01).

`load_settings()` never raises. Invalid values fall back to their defaults one
field at a time, so a bad `TURN_DEADLINE_SECONDS` does not also drop the provider
keys; only the names of the rejected fields are kept (pydantic's error text can
echo the rejected input, which may be a credential).

If the `.env` file itself cannot be read (permissions, not UTF-8), the settings are
read again without it, so credentials set as environment variables still apply, and
`/health` says the file was unreadable (coordinator audit, finding 11).

`RuntimeHolder` builds the graph lazily and caches it. Building reads settings and
local paths only (`GraphDeps.from_settings`): no network call, no index opened, no
MCP discovery. If building fails anyway, the failure is recorded for `/health` and
the next request tries again; the app keeps serving the page and `/health`.

Conversation memory uses LangGraph's in-process `InMemorySaver` in this milestone,
bounded to `MAX_MEMORY_SESSIONS` conversations (the least recently used one is
dropped first; finding 25). It is not durable and is never described as durable;
the Firestore saver and its degrade path are M6.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import ChannelVersions, Checkpoint, CheckpointMetadata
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
MAX_MEMORY_SESSIONS: Final = 500


@dataclass
class LoadedSettings:
    settings: Settings
    # Names of settings whose configured values were rejected and replaced by defaults.
    rejected: list[str] = field(default_factory=list)
    # True when nothing could be read and every value is a default (no credentials).
    defaults_only: bool = False
    # True when the .env file could not be read and only the environment was used.
    env_file_unreadable: bool = False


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
    without_env_file = False
    for _ in range(4):
        overrides: dict[str, Any] = {
            name: Settings.model_fields[name].default
            for name in rejected
            if name in Settings.model_fields
        }
        if without_env_file:
            overrides["_env_file"] = None
        try:
            return LoadedSettings(
                factory(**overrides), rejected, env_file_unreadable=without_env_file
            )
        except ValidationError as error:
            more = [name for name in _rejected_fields(error) if name not in rejected]
            if not more:
                break
            rejected += more
        except Exception:  # noqa: BLE001 - an unreadable environment must not stop startup
            if without_env_file:
                break
            without_env_file = True
    return LoadedSettings(
        Settings.model_construct(),
        sorted(rejected),
        defaults_only=True,
        env_file_unreadable=without_env_file,
    )


class BoundedMemorySaver(InMemorySaver):
    """In-process checkpoints for at most `max_sessions` conversations.

    Each saved checkpoint marks its conversation as recently used; past the bound,
    the least recently used conversation is deleted whole. Not durable (M6)."""

    def __init__(self, max_sessions: int = MAX_MEMORY_SESSIONS) -> None:
        super().__init__()
        self.max_sessions = max_sessions
        self.evicted = 0
        self._recent: OrderedDict[str, None] = OrderedDict()

    @property
    def sessions(self) -> int:
        return len(self._recent)

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        saved = super().put(config, checkpoint, metadata, new_versions)
        thread_id = str(config["configurable"]["thread_id"])
        self._recent[thread_id] = None
        self._recent.move_to_end(thread_id)
        while len(self._recent) > self.max_sessions:
            oldest, _ = self._recent.popitem(last=False)
            self.delete_thread(oldest)
            self.evicted += 1
        return saved


Graph = CompiledStateGraph[AgentState, TurnContext, Any, Any]


@dataclass
class Runtime:
    """The long-lived graph services of one process."""

    deps: GraphDeps
    graph: Graph
    memory: dict[str, Any]
    saver: BoundedMemorySaver | None = None


def memory_status(settings: Settings) -> dict[str, Any]:
    """Conversation-memory facts for `/health` (no store is contacted)."""
    status: dict[str, Any] = {
        "status": "ok",
        "backend": "memory",
        "durable": False,
        "session_limit": MAX_MEMORY_SESSIONS,
        "detail": "In-process memory: a conversation lasts while this process runs; "
        f"at most {MAX_MEMORY_SESSIONS} conversations are kept, the least recently "
        "used dropped first.",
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
    saver = BoundedMemorySaver()
    graph = build_graph(deps, checkpointer=saver)
    return Runtime(deps=deps, graph=graph, memory=memory_status(loaded.settings), saver=saver)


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
