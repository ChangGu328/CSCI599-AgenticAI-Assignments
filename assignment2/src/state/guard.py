"""A checkpointer guard: every store call is bounded, and a failure only degrades.

`GuardedSaver` wraps the real checkpoint saver (the Firestore saver, or the
in-process one in development) and is what the graph is compiled with. It never
lets the store stop the app or hang a turn (REL-01, REL-02, DEP-05; ADR 0040):

- The inner saver is built lazily, on first use and off the event loop, so building
  the app makes no network call (the Firestore client resolves credentials when it
  is created). A failed build is remembered and retried after `RETRY_AFTER_SECONDS`.
- Reads (`aget_tuple`, `alist`, the delta-channel history) are bounded by
  `READ_SECONDS`. A failed or timed-out read raises `StateStoreError`, so the caller
  can run the turn without memory instead of failing it.
- Writes (`aput`, `aput_writes`) are bounded by `WRITE_SECONDS`. A failed or
  timed-out write is recorded and never raised: the answer has usually been
  streamed already, and the store keeps the conversation as it was before the turn.
  A timed-out write may still complete later on the server, so it is reported as
  not confirmed.
- A turn can be scoped with `turn_scope()`. Its `TurnWrites` collects the outcome of
  that turn's writes. Once the turn is marked `abandoned`, or the task that opened
  the scope is being cancelled (the user pressed Stop or left), its remaining writes
  are skipped, so a stopped turn never replaces a newer turn's checkpoint. LangGraph
  makes the end-of-turn write from its own task while it unwinds a cancelled run;
  that task inherits the scope, so the check sees the cancellation.
- `status()` reports the latest outcome of each kind of call for `/health`; it never
  contacts the store.
- With `scrub`, every channel value and pending write passes through it before it is
  stored, so no configured credential is checkpointed (ADR 0040 P15). The scrub
  runs inside the guarded write, so its failure is a recorded write failure.

Version strings use the same scheme as the wrapped savers (LangGraph's reference
`InMemorySaver`), so `get_next_version` needs no store call.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
import time
from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final, Literal

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    DeltaChannelHistory,
)

# Bounds on one store call. A read happens before the answer starts, so it is kept
# short enough not to delay a turn much, and long enough for a cold Firestore
# channel; a write happens after the answer has streamed.
READ_SECONDS: Final = 8.0
WRITE_SECONDS: Final = 10.0
PRUNE_SECONDS: Final = 10.0
RETRY_AFTER_SECONDS: Final = 30.0

Operation = Literal["connect", "read", "write", "prune"]
WriteStatus = Literal["ok", "failed", "skipped"]


class StateStoreError(RuntimeError):
    """A store call failed or timed out; `kind` is the exception class name only."""

    def __init__(self, operation: Operation, kind: str) -> None:
        super().__init__(f"conversation store {operation} failed ({kind})")
        self.operation = operation
        self.kind = kind


ReadKey = tuple[str, str, str | None]


def _read_key(config: RunnableConfig) -> ReadKey:
    configurable = config.get("configurable") or {}
    checkpoint_id = configurable.get("checkpoint_id")
    return (
        str(configurable.get("thread_id")),
        str(configurable.get("checkpoint_ns") or ""),
        str(checkpoint_id) if checkpoint_id else None,
    )


@dataclass
class TurnWrites:
    """The writes of one turn: their outcome, and whether the turn was abandoned.

    `reads` holds the turn's pre-turn read until LangGraph's own read at the start of
    the run takes it, so that second read makes no store call and cannot fail a turn
    whose memory was already read (review finding B2)."""

    abandoned: bool = False
    # The task that opened the scope; its pending cancellation abandons the turn.
    owner: asyncio.Task[Any] | None = None
    attempted: int = 0
    failed: int = 0
    skipped: int = 0
    error_kind: str | None = None
    reads: dict[ReadKey, CheckpointTuple | None] = field(default_factory=dict)

    @property
    def stopped(self) -> bool:
        return self.abandoned or bool(self.owner is not None and self.owner.cancelling())

    @property
    def status(self) -> WriteStatus | None:
        if self.failed:
            return "failed"
        if self.skipped:
            return "skipped"
        return "ok" if self.attempted else None


_TURN: ContextVar[TurnWrites | None] = ContextVar("a2_state_turn", default=None)


@contextlib.contextmanager
def turn_scope() -> Iterator[TurnWrites]:
    """Collect the writes made in this context (tasks started inside inherit it)."""
    writes = TurnWrites(owner=asyncio.current_task())
    token = _TURN.set(writes)
    try:
        yield writes
    finally:
        _TURN.reset(token)


@dataclass
class _Outcome:
    status: Literal["ok", "failed"]
    error_kind: str | None
    at: str
    ms: float

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "error_kind": self.error_kind, "at": self.at, "ms": self.ms}


@dataclass
class _Record:
    outcomes: dict[str, _Outcome] = field(default_factory=dict)
    failures: dict[str, int] = field(default_factory=dict)

    def note(self, operation: Operation, started: float, error: BaseException | None) -> None:
        kind = None if error is None else type(error).__name__
        self.outcomes[operation] = _Outcome(
            "ok" if error is None else "failed",
            kind,
            datetime.now(UTC).isoformat(timespec="seconds"),
            round((time.monotonic() - started) * 1000, 1),
        )
        if error is not None:
            self.failures[operation] = self.failures.get(operation, 0) + 1


def _thread(config: RunnableConfig) -> str:
    return str(config["configurable"]["thread_id"])


class GuardedSaver(BaseCheckpointSaver[str]):
    """Bounded, failure-reporting wrapper around a checkpoint saver (async API)."""

    def __init__(
        self,
        factory: Callable[[], BaseCheckpointSaver[Any]],
        *,
        backend: str,
        durable: bool,
        name: str | None = None,
        scrub: Callable[[Any], Any] | None = None,
        read_seconds: float = READ_SECONDS,
        write_seconds: float = WRITE_SECONDS,
        prune_seconds: float = PRUNE_SECONDS,
        retry_after_seconds: float = RETRY_AFTER_SECONDS,
    ) -> None:
        super().__init__()
        self._factory = factory
        self.backend = backend
        self.durable = durable
        # The wrapped saver's class name, reported in state trace events.
        self.name = name or backend
        # Applied to every stored channel value and pending write (ADR 0040 P15).
        self._scrub = scrub
        self.read_seconds = read_seconds
        self.write_seconds = write_seconds
        self.prune_seconds = prune_seconds
        self.retry_after_seconds = retry_after_seconds
        self._inner: BaseCheckpointSaver[Any] | None = None
        self._build_failed_at: float | None = None
        self._build_error: str | None = None
        self._lock = asyncio.Lock()
        self._record = _Record()

    # ------------------------------------------------------------ inner saver

    @property
    def inner(self) -> BaseCheckpointSaver[Any] | None:
        """The wrapped saver, once built (None before the first use)."""
        return self._inner

    async def _saver(self) -> BaseCheckpointSaver[Any]:
        if self._inner is not None:
            return self._inner
        async with self._lock:
            if self._inner is not None:
                return self._inner
            now = time.monotonic()
            if (
                self._build_failed_at is not None
                and now - self._build_failed_at < self.retry_after_seconds
            ):
                raise StateStoreError("connect", self._build_error or "unavailable")
            try:
                inner = await asyncio.wait_for(asyncio.to_thread(self._factory), self.read_seconds)
            except Exception as error:  # noqa: BLE001 - reported, the turn goes on
                self._build_failed_at = time.monotonic()
                self._build_error = type(error).__name__
                self._record.note("connect", now, error)
                raise StateStoreError("connect", type(error).__name__) from None
            self._record.note("connect", now, None)
            self._inner = inner
            self._build_failed_at = self._build_error = None
            return inner

    async def _read[T](self, call: Callable[[BaseCheckpointSaver[Any]], Any]) -> T:
        saver = await self._saver()
        started = time.monotonic()
        try:
            result: T = await asyncio.wait_for(call(saver), self.read_seconds)
        except Exception as error:  # noqa: BLE001 - becomes StateStoreError
            self._record.note("read", started, error)
            raise StateStoreError("read", type(error).__name__) from None
        self._record.note("read", started, None)
        return result

    async def _write(self, call: Callable[[BaseCheckpointSaver[Any]], Any]) -> bool:
        """Run one write; True when it was confirmed. Never raises an `Exception`."""
        turn = _TURN.get()
        if turn is not None and turn.stopped:
            turn.skipped += 1
            return False
        if turn is not None:
            turn.attempted += 1
            turn.reads.clear()  # a held read is older than this write
        started = time.monotonic()
        try:
            saver = await self._saver()
            await asyncio.wait_for(call(saver), self.write_seconds)
        except Exception as error:  # noqa: BLE001 - a write failure never fails the turn
            self._record.note("write", started, error)
            if turn is not None:
                turn.failed += 1
                turn.error_kind = (
                    error.kind if isinstance(error, StateStoreError) else type(error).__name__
                )
            return False
        self._record.note("write", started, None)
        return True

    # -------------------------------------------------------------- async API

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        turn = _TURN.get()
        key = _read_key(config)
        if turn is not None and key in turn.reads:
            # LangGraph's read at the start of the run: served once from the turn's
            # pre-turn read instead of a second store call (B2).
            return turn.reads.pop(key)
        result: CheckpointTuple | None = await self._read(lambda s: s.aget_tuple(config))
        if turn is not None:
            turn.reads[key] = result
        return result

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        async def collect(saver: BaseCheckpointSaver[Any]) -> list[CheckpointTuple]:
            return [
                item
                async for item in saver.alist(config, filter=filter, before=before, limit=limit)
            ]

        items: list[CheckpointTuple] = await self._read(collect)
        for item in items:
            yield item

    async def aget_delta_channel_history(
        self, *, config: RunnableConfig, channels: Sequence[str]
    ) -> Mapping[str, DeltaChannelHistory]:
        result: Mapping[str, DeltaChannelHistory] = await self._read(
            lambda s: s.aget_delta_channel_history(config=config, channels=channels)
        )
        return result

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        def store(saver: BaseCheckpointSaver[Any]) -> Any:
            # Scrubbed inside the guarded write, so a scrub failure is a failed write
            # that is recorded, never an error that ends the turn (review finding B7).
            stored = checkpoint
            if self._scrub is not None:
                stored = {**checkpoint, "channel_values": self._scrub(checkpoint["channel_values"])}
            return saver.aput(config, stored, metadata, new_versions)

        await self._write(store)
        # The config LangGraph would get back from the saver, saved or not.
        return {
            "configurable": {
                "thread_id": _thread(config),
                "checkpoint_ns": str(config["configurable"].get("checkpoint_ns", "")),
                "checkpoint_id": checkpoint["id"],
            }
        }

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        def store(saver: BaseCheckpointSaver[Any]) -> Any:
            stored = writes
            if self._scrub is not None:
                stored = [(channel, self._scrub(value)) for channel, value in writes]
            return saver.aput_writes(config, stored, task_id, task_path)

        await self._write(store)

    async def adelete_thread(self, thread_id: str) -> None:
        await self._read(lambda s: s.adelete_thread(thread_id))

    async def aprune_thread(self, thread_id: str) -> bool:
        """Keep only the latest checkpoint of `thread_id`; best effort, never raises."""
        started = time.monotonic()
        try:
            saver = await self._saver()
            await asyncio.wait_for(saver.aprune([thread_id]), self.prune_seconds)
        except NotImplementedError:
            return False
        except Exception as error:  # noqa: BLE001 - pruning only bounds storage
            self._record.note("prune", started, error)
            return False
        self._record.note("prune", started, None)
        return True

    # --------------------------------------------------------------- sync API
    # The service runs graphs only through the async API. The sync methods delegate
    # without bounds, for tools and tests that inspect a graph synchronously.

    def _sync_saver(self) -> BaseCheckpointSaver[Any]:
        if self._inner is None:
            self._inner = self._factory()
        return self._inner

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return self._sync_saver().get_tuple(config)

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        return self._sync_saver().list(config, filter=filter, before=before, limit=limit)

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return self._sync_saver().put(config, checkpoint, metadata, new_versions)

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        self._sync_saver().put_writes(config, writes, task_id, task_path)

    def delete_thread(self, thread_id: str) -> None:
        self._sync_saver().delete_thread(thread_id)

    def get_next_version(self, current: str | None, channel: None) -> str:
        # Adapted from https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint/langgraph/checkpoint/memory/__init__.py - the version scheme of the savers it wraps.  # noqa: E501
        if current is None:
            current_version = 0
        elif isinstance(current, int):
            current_version = current
        else:
            current_version = int(current.split(".")[0])
        return f"{current_version + 1:032}.{random.random():016}"

    # ------------------------------------------------------------- reporting

    def status(self) -> dict[str, Any]:
        """Facts for `/health`; no store call. Degraded while the latest read, write,
        or connection attempt failed."""
        outcomes = self._record.outcomes
        latest = [outcomes[name] for name in ("connect", "read", "write") if name in outcomes]
        failing = [
            name
            for name in ("connect", "read", "write")
            if name in outcomes and outcomes[name].status == "failed"
        ]
        state = "degraded" if failing else ("ok" if latest else "not_used_yet")
        return {
            "status": state,
            "failing": failing,
            "last": {name: outcome.as_dict() for name, outcome in outcomes.items()},
            "failures": dict(self._record.failures),
            "bounds_seconds": {
                "read": self.read_seconds,
                "write": self.write_seconds,
                "prune": self.prune_seconds,
            },
        }
