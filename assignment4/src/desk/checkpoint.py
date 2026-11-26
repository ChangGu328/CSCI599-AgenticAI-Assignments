"""The checkpointer of the case graph: PostgreSQL only, with a serializer that admits the closed types.

PostgreSQL is the only system of record (ADR 0007): the graph is compiled with the PostgreSQL
checkpointer and never with an in-memory one (check T-DEP-08). The serializer deserializes only the
serializer's own safe types and the closed record classes of desk.state (CHECKPOINT_TYPES), so a
checkpoint cannot bring back an object of any other class (it comes back as plain data), and the
closed types survive a round trip with their types (check T-SAFE-02, round-trip test).
"""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from .state import CHECKPOINT_TYPES


def allowed_checkpoint_types() -> list[tuple[str, str]]:
    return [(cls.__module__, cls.__qualname__) for cls in CHECKPOINT_TYPES]


def checkpoint_serializer() -> JsonPlusSerializer:
    """The serializer of every checkpoint of the case graph: strict, with the closed types admitted."""
    return JsonPlusSerializer(allowed_msgpack_modules=allowed_checkpoint_types())


def postgres_checkpointer(connection: Any) -> Any:
    """The PostgreSQL checkpointer over an open connection or pool, with the strict serializer."""
    from langgraph.checkpoint.postgres import PostgresSaver

    return PostgresSaver(connection, serde=checkpoint_serializer())
