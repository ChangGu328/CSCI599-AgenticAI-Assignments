"""LangGraph's native in-memory checkpointer with its prune contract implemented."""

from __future__ import annotations

from collections.abc import Sequence

from langgraph.checkpoint.memory import InMemorySaver


class PruningInMemorySaver(InMemorySaver):
    """``InMemorySaver`` that can drop superseded checkpoints of a thread (ADR 0023).

    ``InMemorySaver`` keeps every checkpoint version, and each one stores the full
    message list, so retained memory grows quadratically with turns. ``keep_latest``
    retains the newest checkpoint per namespace, its pending writes, and the channel
    blobs it references. That is all the next invocation reads; the conversation
    graph has no ``DeltaChannel`` that would need older ancestors.
    """

    def prune(self, thread_ids: Sequence[str], *, strategy: str = "keep_latest") -> None:
        if strategy == "delete":
            for thread_id in thread_ids:
                self.delete_thread(thread_id)
            return
        if strategy != "keep_latest":
            raise ValueError("The prune strategy must be keep_latest or delete.")
        for thread_id in thread_ids:
            namespaces = self.storage.get(thread_id, {})
            for namespace, checkpoints in namespaces.items():
                if not checkpoints:
                    continue
                latest = max(checkpoints)
                for checkpoint_id in [key for key in checkpoints if key != latest]:
                    del checkpoints[checkpoint_id]
                    self.writes.pop((thread_id, namespace, checkpoint_id), None)
                versions = self.serde.loads_typed(checkpoints[latest][0])["channel_versions"]
                referenced = {
                    (thread_id, namespace, channel, version)
                    for channel, version in versions.items()
                }
                for key in [
                    key
                    for key in self.blobs
                    if key[0] == thread_id and key[1] == namespace and key not in referenced
                ]:
                    del self.blobs[key]

    async def aprune(self, thread_ids: Sequence[str], *, strategy: str = "keep_latest") -> None:
        self.prune(thread_ids, strategy=strategy)
