"""Long-term memory across a run segment that dies inside a plan (ADR 0064, ADR 0065).

A vendor's confirmed conversion becomes part of the packet's memory change only through the assessment that the steps
of a plan build, and a remembered conversion counts only while the plan's reads stand. A segment that continues the
thread builds these again (the continuation guard). These tests end a segment once before or after each node from the
vendor contact to the approval request, let desk's tick continue the case, and compare the packet's memory change,
the proposal and the vendor contacts with those of an uninterrupted run.

desk runs in process with M7's vendor contact against counterparty under uvicorn in a thread, as in
tests/test_app_m8_sequence.py; the model and the embedder are that module's labelled TEST DOUBLES. No test calls a
provider or a remote host. Skipped without A4_TEST_DATABASE_URL; with A4_REQUIRE_DATABASE=1 a missing URL is an error.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest import mock

import test_app_m4_continuation as continued
import test_app_m8_sequence as sequences
import test_app_segments as segments
from starlette.testclient import TestClient

from gate.store import GateStore
from servicekit.pg import Database

# The nodes from the vendor contact to the approval request; a segment ends once at the first entry of one of them.
AFTER_CONTACT = ("vendor_contact_and_wait", "check", "replan", "dispatch", "retrieval", "verify", "decide")
LAST = "approval_request"
# The columns of a proposed memory row that do not name this case's own rows.
CHANGE_COLUMNS = (
    "kind",
    "vendor_id",
    "attribute",
    "item_id",
    "source_item_id",
    "value_integer",
    "valid_from",
    "decision",
    "document_id",
    "section_id",
    "version_hash",
    "claim_matches",
)


class NamedDeath(continued.Death):
    """TEST DOUBLE of the death of an instance: once, before or after the first entry of the named node that follows
    the first node of the given set (the vendor contact, or the plan's first dispatch where no vendor is asked)."""

    def __init__(self, name: str, when: str, start: str) -> None:
        super().__init__(0, when)
        self.name, self.start, self.started = name, start, False

    def wrapped(self, name: str, action: Callable[[Any], Any]) -> Callable[[Any], Any]:
        def node(state: Any) -> Any:
            self.started = self.started or name == self.start
            here = self.started and name == self.name and self.node is None
            if here and self.when == "before":
                self.node = name
                raise continued.InstanceGoneError(name)
            result = action(state)
            if here:
                self.node = name
                raise continued.InstanceGoneError(name)
            return result

        return node


class MemoryContinuationTest(sequences.SequenceTest):
    """Targets: desk.planning.continuation:Continuation._approval_request"""

    # The machinery of the parent only: its own tests run in their module.
    test_a_fact_of_session_one_spares_session_two_the_vendor_and_is_named_by_its_plan = None  # type: ignore[assignment]
    test_without_memory_session_two_asks_the_vendor_again = None  # type: ignore[assignment]
    test_a_fact_of_one_vendor_is_not_recalled_for_another = None  # type: ignore[assignment]
    test_a_hostile_reply_leaves_claims_and_no_trusted_fact = None  # type: ignore[assignment]
    test_the_order_of_the_factor_sources_on_the_merged_build = None  # type: ignore[assignment]

    def setUp(self) -> None:
        super().setUp()
        # Some thirty segments open thousands of sessions; the labelled pool double of the M4 boundary tests keeps
        # them from using up the local ports that the rest of the suite needs.
        kept = continued.KeptSessions()
        self.addCleanup(kept.close)
        patched = mock.patch.object(Database, "connect", lambda database, **how: kept.connect(database, **how))
        patched.start()
        self.addCleanup(patched.stop)

    def settle(self, client: TestClient, case: str) -> None:
        for _ in range(6):
            if self.rows("SELECT status FROM cases.cases WHERE case_id = %s", [case])[0][0] != "open":
                return
            segments.SegmentTest.tick(self, client)  # type: ignore[arg-type]

    def change(self, gate: GateStore, case: str) -> list[tuple[Any, ...]]:
        rows = self.packet(gate, case)["memory_change"]
        return sorted(tuple(str(row.get(column)) for column in CHANGE_COLUMNS) for row in rows)

    def outcome(self, gate: GateStore, case: str) -> tuple[Any, ...]:
        status = self.rows("SELECT status, park_reason FROM cases.cases WHERE case_id = %s", [case])[0]
        return (*status, self.proposals(case)[-1][2:], self.opened(case), self.change(gate, case))

    def every_node(self, session: dict[str, Any], start: str, nodes: tuple[str, ...]) -> tuple[Any, ...]:
        """The outcome of one uninterrupted run; then one run per node and side, each compared with it."""
        client, gate = self.session_desk()
        whole = self.outcome(gate, self.start(client, session))
        self.assertEqual(whole[0], "waiting_approval", whole)
        ended: list[tuple[str, str]] = []
        for name in (*nodes, LAST):
            for when in ("before", "after"):
                client, gate = self.session_desk()
                death = NamedDeath(name, when, start)
                with continued.dying(death):
                    case = self.start(client, session)
                if death.node is None:
                    continue  # a node that this plan does not enter after its start
                ended.append((name, when))
                with self.subTest(node=name, when=when):
                    self.settle(client, case)
                    self.assertEqual(self.outcome(gate, case), whole)
        for name in (nodes[0], "decide", LAST):
            self.assertEqual([when for node, when in ended if node == name], ["before", "after"], ended)
        return whole

    def test_a_vendor_fact_in_the_packet_survives_a_restart_at_every_node_from_the_contact_to_the_request(
        self,
    ) -> None:
        """The vendor confirmed the conversion and the payable rests on it: every continued segment proposes the same
        vendor fact, so the packet hash binds the same memory change, and the vendor is asked as often as once.

        Checks: T-MEM-09

        Targets: desk.planning.continuation:Continuation._vendor
        """
        one, _ = sequences.sequence("dev-s01")["sessions"]
        whole = self.every_node(one, "vendor_contact_and_wait", AFTER_CONTACT)
        expected = one["gold"]["expected_memory_change"]
        facts = [row for row in whole[4] if row[0] == "vendor_fact"]
        self.assertEqual(
            [(row[2], row[5], row[6], row[11]) for row in facts],
            [(expected["attribute"], str(expected["factor"]), expected["current_from"], "True")],
        )
        self.assertGreaterEqual(whole[3], 1)

    def test_a_remembered_fact_counts_the_same_in_every_continued_segment_of_session_two(self) -> None:
        """Session 2 rests on the fact that session 1's approval wrote: a segment that dies anywhere in its plan still
        pays the gold amount without asking the vendor, and proposes the same memory change.

        Checks: T-MEM-01

        Targets: desk.planning.continuation:Continuation.guarded
        """
        one, two = sequences.sequence("dev-s03")["sessions"]
        client, gate = self.session_desk()
        self.first_session(client, gate, one)
        whole = self.every_node(two, "dispatch", ("dispatch", "retrieval", "verify", "decide"))
        self.assertEqual(whole[2], ("pay_in_full", two["gold"]["payable_cents"]))
        self.assertEqual(whole[3], 0, "the vendor is not asked again")
