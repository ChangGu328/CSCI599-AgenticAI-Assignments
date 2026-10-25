"""Offline unit tests for the Firestore saver helpers.

Behavior against Firestore itself is verified by scripts/verify_firestore_saver.py
with the official conformance suite on the local emulator. These tests cover the
pure helpers and the documented sync-API boundary without any network.
"""

from __future__ import annotations

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud.firestore_v1.async_client import AsyncClient

from src.state.firestore_saver import AsyncFirestoreSaver, _digest, _namespace


def offline_saver() -> AsyncFirestoreSaver:
    # Labeled test double setup: anonymous credentials, no request is ever sent.
    client = AsyncClient(project="demo-offline-test", credentials=AnonymousCredentials())
    return AsyncFirestoreSaver(client, root_collection="unit_tests")


def test_digest_is_stable_and_separates_parts() -> None:
    assert _digest("thread", "ns") == _digest("thread", "ns")
    assert _digest("thread", "ns") != _digest("threadns", "")
    assert len(_digest("a/b", "c:d|e")) == 64


def test_document_ids_are_safe_for_any_key() -> None:
    saver = offline_saver()
    reference = saver._thread_ref("user/../session", "child:1|grandchild:2")
    assert "/" not in reference.id and len(reference.id) == 64


def test_namespace_defaults_to_root() -> None:
    assert _namespace({"configurable": {"thread_id": "t"}}) == ""
    assert _namespace({"configurable": {"thread_id": "t", "checkpoint_ns": "child:1"}}) == "child:1"


def test_next_version_is_monotonic_across_formats() -> None:
    saver = offline_saver()
    first = saver.get_next_version(None, None)
    second = saver.get_next_version(first, None)
    from_int = saver.get_next_version(7, None)  # type: ignore[arg-type]
    assert first < second
    assert first.split(".")[0].endswith("1") and second.split(".")[0].endswith("2")
    assert int(from_int.split(".")[0]) == 8


def test_sync_api_is_not_offered() -> None:
    saver = offline_saver()
    with pytest.raises(NotImplementedError):
        saver.get_tuple({"configurable": {"thread_id": "t"}})
