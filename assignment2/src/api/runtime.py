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

Conversation memory (ADR 0040). With `STATE_BACKEND=firestore`, the graph's
checkpointer is the Firestore saver (ADR 0009) behind `GuardedSaver`, which builds
the Firestore client on first use (never at startup), bounds every store call, and
reports failures instead of raising them into the turn; documents carry an
`expire_at` field `STATE_TTL_DAYS` after their last write. Otherwise (the default,
for local development) it is LangGraph's in-process `InMemorySaver`, bounded to
`MAX_MEMORY_SESSIONS` conversations (the least recently used one is dropped first;
finding 25), behind the same guard. In-process memory is never described as
durable. The runtime also keeps the same graph without a checkpointer, which a turn
uses when the store cannot be read (`src.graph.runner`).
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Final

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
)
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph.state import CompiledStateGraph
from pydantic import ValidationError

from src.config import Settings
from src.graph import AgentState, GraphDeps, TurnContext, build_graph
from src.state.guard import GuardedSaver
from src.telemetry.redaction import Redactor, secrets_from

# Fields checked together by the settings model validator (turn bounds).
TURN_BOUND_FIELDS: Final = (
    "turn_deadline_seconds",
    "finalize_reserve_seconds",
    "llm_attempt_timeout_seconds",
)
MAX_MEMORY_SESSIONS: Final = 500
# Firestore documents expire this long after their last write (a TTL policy on
# `expire_at` deletes them; M8 enables the policy). Every turn rewrites the
# documents a conversation still uses.
STATE_TTL_DAYS: Final = 30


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

    def prune(self, thread_ids: Sequence[str], *, strategy: str = "keep_latest") -> None:
        """Keep only the latest checkpoint per namespace, with the blobs it references
        and its pending writes (the graph's state has no `DeltaChannel`)."""
        if strategy == "delete":
            for thread_id in thread_ids:
                self.delete_thread(thread_id)
            return
        for thread_id in thread_ids:
            for namespace, saved in list(self.storage.get(thread_id, {}).items()):
                if not saved:
                    continue
                keep = max(saved)
                stored = self.serde.loads_typed(saved[keep][0])
                versions = {(ch, str(v)) for ch, v in stored["channel_versions"].items()}
                for checkpoint_id in [c for c in saved if c != keep]:
                    del saved[checkpoint_id]
                    self.writes.pop((thread_id, namespace, checkpoint_id), None)
                for key in [k for k in self.blobs if k[0] == thread_id and k[1] == namespace]:
                    if (key[2], str(key[3])) not in versions:
                        del self.blobs[key]

    async def aprune(self, thread_ids: Sequence[str], *, strategy: str = "keep_latest") -> None:
        self.prune(thread_ids, strategy=strategy)


Graph = CompiledStateGraph[AgentState, TurnContext, Any, Any]


@dataclass
class Runtime:
    """The long-lived graph services of one process."""

    deps: GraphDeps
    graph: Graph
    memory: dict[str, Any]
    saver: BoundedMemorySaver | None = None
    # The checkpointer the graph uses (None in tests that pass their own graph).
    store: GuardedSaver | None = None


def build_saver(settings: Settings) -> tuple[GuardedSaver, BoundedMemorySaver | None]:
    """The graph's checkpointer: Firestore or in-process memory, behind the guard.

    Nothing here contacts a store or resolves credentials; the Firestore client is
    created on first use, inside the guard's bound. Every stored value is scrubbed of
    the configured credentials first (ADR 0040 P15)."""
    scrub = Redactor(secrets_from(settings)).deep_scrub
    if settings.state_backend == "firestore":
        project = settings.resolved_firestore_project()
        database = settings.firestore_database

        def firestore() -> BaseCheckpointSaver[Any]:
            from google.cloud.firestore_v1.async_client import AsyncClient

            from src.state.firestore_saver import AsyncFirestoreSaver

            client = AsyncClient(project=project, database=database)
            return AsyncFirestoreSaver(client, ttl=timedelta(days=STATE_TTL_DAYS))

        guard = GuardedSaver(
            firestore,
            backend="firestore",
            durable=True,
            name="AsyncFirestoreSaver",
            scrub=scrub,
        )
        return guard, None
    memory = BoundedMemorySaver()
    return GuardedSaver(
        lambda: memory, backend="memory", durable=False, name="BoundedMemorySaver", scrub=scrub
    ), memory


def memory_status(settings: Settings, environ: Mapping[str, str] = os.environ) -> dict[str, Any]:
    """Configured conversation-memory facts for `/health` (no store is contacted);
    `/health` adds the guard's latest outcomes.

    On Cloud Run (`K_SERVICE` is set), in-process memory is reported degraded: the
    service would claim durable multi-turn state while an instance replacement or a
    scale-out loses it (rubric audit G74, ADR 0044)."""
    if settings.state_backend == "firestore":
        return {
            "status": "ok",
            "backend": "firestore",
            "durable": True,
            "database": settings.firestore_database,
            "project_configured": settings.resolved_firestore_project() is not None,
            "ttl_days": STATE_TTL_DAYS,
            "detail": "Firestore (durable): conversations survive instance replacement "
            f"and expire {STATE_TTL_DAYS} days after their last turn. If the store "
            "cannot be read, a turn answers without earlier turns and says so.",
        }
    part: dict[str, Any] = {
        "status": "ok",
        "backend": "memory",
        "durable": False,
        "session_limit": MAX_MEMORY_SESSIONS,
        "detail": "In-process memory (not durable): a conversation lasts while this "
        f"process runs; at most {MAX_MEMORY_SESSIONS} conversations are kept, the "
        "least recently used dropped first.",
    }
    if environ.get("K_SERVICE"):
        part["status"] = "degraded"
        part["cloud_run"] = True
        part["note"] = (
            "This Cloud Run service keeps conversation memory in process memory, so a "
            "conversation is lost when an instance is replaced or another instance "
            "answers. Set STATE_BACKEND=firestore for durable memory."
        )
    return part


def build_runtime(loaded: LoadedSettings | None = None) -> Runtime:
    """The production runtime: real providers, Tavily, index, and conversation memory."""
    loaded = loaded or load_settings()
    deps = GraphDeps.from_settings(loaded.settings)
    store, memory = build_saver(loaded.settings)
    graph = build_graph(deps, checkpointer=store)
    return Runtime(
        deps=deps,
        graph=graph,
        memory=memory_status(loaded.settings),
        saver=memory,
        store=store,
    )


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
