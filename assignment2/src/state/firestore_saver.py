"""LangGraph checkpoint saver backed by Google Cloud Firestore (async client).

The saver stores LangGraph checkpoints so that conversation state survives Cloud
Run instance replacement (ADR 0009). It uses only Google's official
`google.cloud.firestore.AsyncClient` and is verified with the official
`langgraph-checkpoint-conformance` suite (scripts/verify_firestore_saver.py).

Layout, chosen so that production Firestore needs no composite index:

    {root}/{thread_doc}                       one per (thread_id, checkpoint_ns)
    {root}/{thread_doc}/checkpoints/{doc}     checkpoint without channel values
    {root}/{thread_doc}/blobs/{doc}           one channel value at one version
    {root}/{thread_doc}/writes/{doc}          one pending write

Queries use a single field each: equality on `thread_id` across thread
documents, and ordering or range on `checkpoint_id` inside one subcollection.
Document IDs are SHA-256 digests, so any thread ID, namespace, channel, or task
ID is a safe document ID.

Retention (ADR 0040): when the saver is given a `ttl`, every document it writes
carries an `expire_at` timestamp (write time plus `ttl`), so a Firestore TTL policy
on the field `expire_at` of the collection groups `langgraph_threads`,
`checkpoints`, `blobs`, and `writes` deletes an idle conversation as a whole. Every
turn writes a new version of every state channel, so the documents a conversation
still uses are refreshed on each turn. `aprune` keeps only the latest checkpoint
of a thread, with the blobs it references and its pending writes; the graph's
state has no `DeltaChannel`, so no older checkpoint is needed to rebuild it.

Semantics follow LangGraph's reference `InMemorySaver`:

- channel values are stored per channel and version, and only for the channels
  listed in `new_versions`;
- special writes (errors, interrupts) overwrite earlier ones, while regular
  writes are never overwritten;
- pending writes are ordered by task path, task ID, and index;
- lists are returned newest first, and metadata filters are applied after
  loading.

The synchronous BaseCheckpointSaver methods are intentionally not implemented:
the service runs graphs only through the async API.
"""

from __future__ import annotations

import hashlib
import random
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from google.cloud.firestore_v1 import FieldFilter
from google.cloud.firestore_v1.async_client import AsyncClient
from google.cloud.firestore_v1.async_document import AsyncDocumentReference
from google.cloud.firestore_v1.base_document import DocumentSnapshot
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    PendingWrite,
    get_checkpoint_id,
    get_checkpoint_metadata,
    writes_sort_key,
)
from langgraph.checkpoint.serde.base import SerializerProtocol

DEFAULT_ROOT_COLLECTION = "langgraph_threads"
# Firestore allows 500 writes per batch; stay below it.
BATCH_LIMIT = 450
EMPTY = "empty"
# Firestore's document limit is 1 MiB (1,048,576 bytes, field names and the document
# path included). A serialized value above this bound is refused before anything of
# the checkpoint is written (rubric audit G3, ADR 0044).
MAX_VALUE_BYTES = 1_000_000
# Value bytes in one commit; Firestore's request limit is 10 MiB.
BATCH_BYTES = 8_000_000


class StateTooLarge(ValueError):
    """A state value is too large for one Firestore document; nothing was written.

    The message names the channel and the size only, never the value."""


def _check_size(channel: str, value: bytes) -> None:
    if len(value) > MAX_VALUE_BYTES:
        raise StateTooLarge(
            f"The '{channel}' state value is {len(value):,} bytes, above the "
            f"{MAX_VALUE_BYTES:,}-byte document bound; the checkpoint was not saved."
        )


def _batches(items: Sequence[tuple[Any, dict[str, Any], int]]) -> list[list[tuple[Any, Any]]]:
    """Groups of (reference, data) within the per-commit write and byte bounds."""
    groups: list[list[tuple[Any, Any]]] = []
    current: list[tuple[Any, Any]] = []
    size = 0
    for reference, data, nbytes in items:
        if current and (len(current) >= BATCH_LIMIT or size + nbytes > BATCH_BYTES):
            groups.append(current)
            current, size = [], 0
        current.append((reference, data))
        size += nbytes
    if current:
        groups.append(current)
    return groups


def _digest(*parts: str) -> str:
    """Return a stable document ID for the given key parts."""
    return hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()


def _namespace(config: RunnableConfig) -> str:
    return str(config["configurable"].get("checkpoint_ns", ""))


class AsyncFirestoreSaver(BaseCheckpointSaver[str]):
    """Async LangGraph checkpoint saver on Firestore."""

    def __init__(
        self,
        client: AsyncClient,
        *,
        root_collection: str = DEFAULT_ROOT_COLLECTION,
        serde: SerializerProtocol | None = None,
        ttl: timedelta | None = None,
    ) -> None:
        super().__init__(serde=serde)
        self.client = client
        self.root = client.collection(root_collection)
        self.ttl = ttl

    def _expiry(self) -> dict[str, datetime]:
        """The `expire_at` field for a document written now (empty without a TTL)."""
        return {"expire_at": datetime.now(UTC) + self.ttl} if self.ttl else {}

    # ------------------------------------------------------------ references

    def _thread_ref(self, thread_id: str, checkpoint_ns: str) -> AsyncDocumentReference:
        return self.root.document(_digest(thread_id, checkpoint_ns))

    @staticmethod
    def _checkpoint_ref(thread: AsyncDocumentReference, checkpoint_id: str) -> Any:
        return thread.collection("checkpoints").document(_digest(checkpoint_id))

    @staticmethod
    def _blob_ref(thread: AsyncDocumentReference, channel: str, version: str) -> Any:
        return thread.collection("blobs").document(_digest(channel, version))

    @staticmethod
    def _write_ref(
        thread: AsyncDocumentReference, checkpoint_id: str, task_id: str, index: int
    ) -> Any:
        return thread.collection("writes").document(_digest(checkpoint_id, task_id, str(index)))

    # ------------------------------------------------------------- loading

    async def _load_blobs(
        self, thread: AsyncDocumentReference, versions: ChannelVersions
    ) -> dict[str, Any]:
        references = [
            self._blob_ref(thread, channel, str(version)) for channel, version in versions.items()
        ]
        values: dict[str, Any] = {}
        if not references:
            return values
        async for snapshot in self.client.get_all(references):
            if not snapshot.exists:
                continue
            data = snapshot.to_dict() or {}
            if data["value_type"] == EMPTY:
                continue
            values[data["channel"]] = self.serde.loads_typed((data["value_type"], data["value"]))
        return values

    async def _load_writes(
        self, thread: AsyncDocumentReference, checkpoint_id: str
    ) -> list[PendingWrite]:
        query = thread.collection("writes").where(
            filter=FieldFilter("checkpoint_id", "==", checkpoint_id)
        )
        rows = [snapshot.to_dict() or {} async for snapshot in query.stream()]
        rows.sort(key=lambda row: writes_sort_key(row["task_path"], row["task_id"], row["idx"]))
        return [
            (
                row["task_id"],
                row["channel"],
                self.serde.loads_typed((row["value_type"], row["value"])),
            )
            for row in rows
        ]

    async def _to_tuple(
        self,
        thread: AsyncDocumentReference,
        thread_id: str,
        checkpoint_ns: str,
        snapshot: DocumentSnapshot[Any],
        metadata: CheckpointMetadata | None = None,
    ) -> CheckpointTuple:
        data = snapshot.to_dict() or {}
        checkpoint_id: str = data["checkpoint_id"]
        stored: Checkpoint = self.serde.loads_typed((data["checkpoint_type"], data["checkpoint"]))
        if metadata is None:
            metadata = self.serde.loads_typed((data["metadata_type"], data["metadata"]))
        parent_id = data.get("parent_checkpoint_id")
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            },
            checkpoint={
                **stored,
                "channel_values": await self._load_blobs(thread, stored["channel_versions"]),
            },
            metadata=metadata,
            parent_config=(
                {
                    "configurable": {
                        "thread_id": thread_id,
                        "checkpoint_ns": checkpoint_ns,
                        "checkpoint_id": parent_id,
                    }
                }
                if parent_id
                else None
            ),
            pending_writes=await self._load_writes(thread, checkpoint_id),
        )

    # ------------------------------------------------------------ async API

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = _namespace(config)
        thread = self._thread_ref(thread_id, checkpoint_ns)
        if checkpoint_id := get_checkpoint_id(config):
            snapshot = await self._checkpoint_ref(thread, checkpoint_id).get()
            if not snapshot.exists:
                return None
        else:
            query = (
                thread.collection("checkpoints")
                .order_by("checkpoint_id", direction="DESCENDING")
                .limit(1)
            )
            latest = [item async for item in query.stream()]
            if not latest:
                return None
            snapshot = latest[0]
        return await self._to_tuple(thread, thread_id, checkpoint_ns, snapshot)

    async def _thread_documents(self, config: RunnableConfig | None) -> list[tuple[str, str]]:
        """Return the (thread_id, checkpoint_ns) pairs a list call must visit."""
        if config is None:
            query: Any = self.root
        else:
            thread_id = str(config["configurable"]["thread_id"])
            if "checkpoint_ns" in config["configurable"]:
                return [(thread_id, _namespace(config))]
            query = self.root.where(filter=FieldFilter("thread_id", "==", thread_id))
        pairs = []
        async for snapshot in query.stream():
            data = snapshot.to_dict() or {}
            pairs.append((str(data["thread_id"]), str(data["checkpoint_ns"])))
        return sorted(pairs)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        remaining = limit
        config_checkpoint_id = get_checkpoint_id(config) if config else None
        before_id = get_checkpoint_id(before) if before else None
        for thread_id, checkpoint_ns in await self._thread_documents(config):
            if remaining is not None and remaining <= 0:
                return
            thread = self._thread_ref(thread_id, checkpoint_ns)
            if config_checkpoint_id:
                snapshot = await self._checkpoint_ref(thread, config_checkpoint_id).get()
                snapshots = [snapshot] if snapshot.exists else []
            else:
                query: Any = thread.collection("checkpoints")
                if before_id:
                    query = query.where(filter=FieldFilter("checkpoint_id", "<", before_id))
                query = query.order_by("checkpoint_id", direction="DESCENDING")
                if remaining is not None and not filter:
                    query = query.limit(remaining)
                snapshots = [item async for item in query.stream()]
            for snapshot in snapshots:
                data = snapshot.to_dict() or {}
                if before_id and data["checkpoint_id"] >= before_id:
                    continue
                metadata: CheckpointMetadata = self.serde.loads_typed(
                    (data["metadata_type"], data["metadata"])
                )
                if filter and not all(metadata.get(key) == value for key, value in filter.items()):
                    continue
                if remaining is not None:
                    if remaining <= 0:
                        return
                    remaining -= 1
                yield await self._to_tuple(thread, thread_id, checkpoint_ns, snapshot, metadata)

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = _namespace(config)
        thread = self._thread_ref(thread_id, checkpoint_ns)
        stored = checkpoint.copy()
        values: dict[str, Any] = stored.pop("channel_values", {})  # type: ignore[misc]

        blob_writes: list[tuple[Any, dict[str, Any], int]] = []
        for channel, version in new_versions.items():
            value_type, value = (
                self.serde.dumps_typed(values[channel]) if channel in values else (EMPTY, b"")
            )
            _check_size(channel, value)
            blob_writes.append(
                (
                    self._blob_ref(thread, channel, str(version)),
                    {
                        "channel": channel,
                        "version": str(version),
                        "value_type": value_type,
                        "value": value,
                        **self._expiry(),
                    },
                    len(value),
                )
            )
        checkpoint_type, checkpoint_bytes = self.serde.dumps_typed(stored)
        metadata_type, metadata_bytes = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )
        _check_size("checkpoint", checkpoint_bytes + metadata_bytes)
        # Every size is checked before the first commit, so an oversize turn leaves the
        # stored conversation exactly as it was. Blobs are committed before the
        # checkpoint document, so a reader never sees a checkpoint whose channel
        # values are missing.
        for group in _batches(blob_writes):
            batch = self.client.batch()
            for reference, data in group:
                batch.set(reference, data)
            await batch.commit()

        batch = self.client.batch()
        batch.set(
            thread, {"thread_id": thread_id, "checkpoint_ns": checkpoint_ns, **self._expiry()}
        )
        batch.set(
            self._checkpoint_ref(thread, checkpoint["id"]),
            {
                "checkpoint_id": checkpoint["id"],
                "parent_checkpoint_id": config["configurable"].get("checkpoint_id"),
                "checkpoint_type": checkpoint_type,
                "checkpoint": checkpoint_bytes,
                "metadata_type": metadata_type,
                "metadata": metadata_bytes,
                **self._expiry(),
            },
        )
        await batch.commit()
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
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
        thread_id = str(config["configurable"]["thread_id"])
        checkpoint_ns = _namespace(config)
        checkpoint_id = str(config["configurable"]["checkpoint_id"])
        thread = self._thread_ref(thread_id, checkpoint_ns)
        planned = []
        for position, (channel, value) in enumerate(writes):
            index = WRITES_IDX_MAP.get(channel, position)
            planned.append(
                (index, self._write_ref(thread, checkpoint_id, task_id, index), channel, value)
            )

        # Regular writes are never overwritten; special writes always are.
        regular = [reference for index, reference, _, _ in planned if index >= 0]
        existing = set()
        if regular:
            async for snapshot in self.client.get_all(regular):
                if snapshot.exists:
                    existing.add(snapshot.reference.path)

        pending = [item for item in planned if item[0] < 0 or item[1].path not in existing]
        documents: list[tuple[Any, dict[str, Any], int]] = []
        for index, reference, channel, value in pending:
            value_type, value_bytes = self.serde.dumps_typed(value)
            _check_size(channel, value_bytes)
            documents.append(
                (
                    reference,
                    {
                        "checkpoint_id": checkpoint_id,
                        "task_id": task_id,
                        "task_path": task_path,
                        "idx": index,
                        "channel": channel,
                        "value_type": value_type,
                        "value": value_bytes,
                        **self._expiry(),
                    },
                    len(value_bytes),
                )
            )
        for group in _batches(documents):
            batch = self.client.batch()
            for reference, data in group:
                batch.set(reference, data)
            await batch.commit()

    async def adelete_thread(self, thread_id: str) -> None:
        query = self.root.where(filter=FieldFilter("thread_id", "==", thread_id))
        threads = [snapshot.reference async for snapshot in query.stream()]
        for thread in threads:
            references: list[Any] = []
            for name in ("checkpoints", "blobs", "writes"):
                references.extend(
                    [snapshot.reference async for snapshot in thread.collection(name).stream()]
                )
            references.append(thread)
            for start in range(0, len(references), BATCH_LIMIT):
                batch = self.client.batch()
                for reference in references[start : start + BATCH_LIMIT]:
                    batch.delete(reference)
                await batch.commit()

    async def _delete(self, references: Sequence[Any]) -> None:
        for start in range(0, len(references), BATCH_LIMIT):
            batch = self.client.batch()
            for reference in references[start : start + BATCH_LIMIT]:
                batch.delete(reference)
            await batch.commit()

    async def aprune(self, thread_ids: Sequence[str], *, strategy: str = "keep_latest") -> None:
        """Keep only the latest checkpoint per namespace (`keep_latest`), with the
        blobs it references and its pending writes, or delete the threads (`delete`).

        The latest checkpoint is committed after its blobs (`aput`), so every blob it
        references exists; blobs and writes of older checkpoints are deleted."""
        if strategy == "delete":
            for thread_id in thread_ids:
                await self.adelete_thread(thread_id)
            return
        if strategy != "keep_latest":
            raise ValueError(f"Unknown prune strategy: {strategy}")
        for thread_id in thread_ids:
            query = self.root.where(filter=FieldFilter("thread_id", "==", thread_id))
            threads = [snapshot.reference async for snapshot in query.stream()]
            for thread in threads:
                latest = [
                    item
                    async for item in thread.collection("checkpoints")
                    .order_by("checkpoint_id", direction="DESCENDING")
                    .limit(1)
                    .stream()
                ]
                if not latest:
                    continue
                data = latest[0].to_dict() or {}
                keep_id: str = data["checkpoint_id"]
                stored: Checkpoint = self.serde.loads_typed(
                    (data["checkpoint_type"], data["checkpoint"])
                )
                keep_blobs = {
                    _digest(channel, str(version))
                    for channel, version in stored["channel_versions"].items()
                }
                stale: list[Any] = [
                    snapshot.reference
                    async for snapshot in thread.collection("checkpoints").stream()
                    if snapshot.id != latest[0].id
                ]
                stale += [
                    snapshot.reference
                    async for snapshot in thread.collection("blobs").stream()
                    if snapshot.id not in keep_blobs
                ]
                stale += [
                    snapshot.reference
                    async for snapshot in thread.collection("writes").stream()
                    if (snapshot.to_dict() or {}).get("checkpoint_id") != keep_id
                ]
                await self._delete(stale)

    # Adapted from https://github.com/langchain-ai/langgraph/blob/main/libs/checkpoint/langgraph/checkpoint/memory/__init__.py - same monotonic string versions as the reference saver.  # noqa: E501
    def get_next_version(self, current: str | None, channel: None) -> str:
        if current is None:
            current_version = 0
        elif isinstance(current, int):
            current_version = current
        else:
            current_version = int(current.split(".")[0])
        return f"{current_version + 1:032}.{random.random():016}"
