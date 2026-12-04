"""Long-term memory on the merged seams: the vendor's reply of M7, the packet and decision of M6, the plans of M4.

desk runs in process as the service builds it, with the agent wiring; its vendor contact is M7's own, against
counterparty under uvicorn in a thread (the machinery of tests/test_a2a_link.py and tests/test_a2a_approval_seam.py),
and gate's own store decides. The model is the labelled TEST DOUBLE provider of those tests; here its planner cites each
recalled fact that fits a line. No test calls a provider or a remote host. These are the offline parts of the named
checks; the drills and the evaluation runs use the real model.

Skipped without A4_TEST_DATABASE_URL; with A4_REQUIRE_DATABASE=1 a missing URL is an error.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

import app_path

import test_a2a_approval_seam as seam
import test_a2a_link as link
import test_app_m6_replan_merged as merged
import test_app_segments as segments
from starlette.testclient import TestClient

from deploy import model_double
from desk.embedding.testing import HashingTestEmbedder
from desk.memory.service import LazyPinnedEmbedder
from desk.model_factory import ModelRequest
from desk.vendors.reader import NODE as READER_NODE
from gate.store import GateStore

SEQUENCES = Path(app_path.SRC).parent / "evals" / "sequences" / "dev"
ALL_TOKENS = {f"V{number:03d}": f"v{number:03d}-" + "t" * 28 for number in range(1, 41)}


def sequence(sequence_id: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((SEQUENCES / f"{sequence_id}.json").read_text(encoding="utf-8"))
    return loaded


def citing(request: ModelRequest) -> Any:
    """TEST DOUBLE planner: the plan of the schema, each fitting recalled conversion named on compute_payable."""
    answer = model_double.planner_plan(request.output_schema)
    facts = [fact["fact_id"] for fact in json.loads(request.user).get("recalled_trusted_facts", [])]
    for step in answer["steps"]:
        if facts:
            step["memory_refs"] = facts if step["kind"] == "compute_payable" else []
    return answer


class SequenceTest(seam.ApprovalSeamTest):
    tokens: ClassVar[Any]

    # The machinery of the parent only: its own tests run in their module.
    test_a_question_that_the_controllers_request_puts_first_reaches_the_vendor_and_its_factor_the_payment = None  # type: ignore[assignment]
    test_an_accepted_vendor_fact_holds_in_the_packet_after_a_request_for_evidence = None  # type: ignore[assignment]

    @classmethod
    def setUpClass(cls) -> None:
        cls.tokens = mock.patch.dict(link.TOKENS, ALL_TOKENS)
        cls.tokens.start()
        cls.addClassCleanup(cls.tokens.stop)
        super().setUpClass()

    def session_desk(self, **environment: str) -> tuple[TestClient, GateStore]:
        """A new desk process object, as a new sign-in session meets it; the embedder is the labelled test double."""
        extra = {"A4_VENDOR_BASE_URL": self.base_url()}
        extra |= {f"A4_VENDOR_TOKEN_{code}": token for code, token in link.TOKENS.items()}
        extra |= environment
        made = segments._env

        def env(database: str, **given: str) -> dict[str, str]:
            return made(database, **given, **extra)

        provider = seam.VendorReadingProvider(reviser=merged.choosing(seam.UNITS), drafter=citing)
        with mock.patch.object(segments, "_env", env):
            return self.desk(provider), self.gate_store()

    def setUp(self) -> None:
        double = HashingTestEmbedder()
        embed = mock.patch.object(LazyPinnedEmbedder, "embed", lambda self, texts: double.embed(texts))
        embed.start()
        self.addCleanup(embed.stop)

    def start(self, client: TestClient, session: dict[str, Any]) -> str:
        task = session["task"]
        pdf = (Path(app_path.SRC).parent / task["invoice_file"]["path"]).read_bytes()
        with mock.patch.object(segments, "_task", lambda task_id: (task, pdf)):
            body = segments.SegmentTest.intake(self, client, task["task_id"])  # type: ignore[arg-type]
        return str(body["case_id"])

    def packet(self, gate: GateStore, case: str) -> dict[str, Any]:
        request = self.rows(
            "SELECT request_id FROM cases.approval_requests WHERE case_id = %s AND status = 'pending'", [case]
        )[0][0]
        packet = gate.packet(request)
        assert packet is not None
        return packet

    def fact_of(self, case: str) -> list[tuple[Any, ...]]:
        return self.rows(
            "SELECT fact_id::text, attribute, value_integer, valid_from::text, trust_level, writer_role::text"
            " FROM memory.vendor_facts WHERE case_id = %s",
            [case],
        )

    def plans(self, case: str) -> list[Any]:
        return [
            row[0]
            for row in self.rows("SELECT plan FROM cases.plan_versions WHERE case_id = %s ORDER BY version", [case])
        ]

    def recall(self, case: str) -> dict[str, Any]:
        found = self.rows(
            "SELECT payload FROM telemetry.tool_calls WHERE case_id = %s AND payload->>'tool' = 'memory_recall'", [case]
        )
        self.assertEqual(len(found), 1)
        result: dict[str, Any] = found[0][0]["result"]
        return result

    def first_session(self, client: TestClient, gate: GateStore, session: dict[str, Any]) -> tuple[str, str]:
        """Session 1 to its payment; the case and the trusted fact its approval wrote."""
        gold = session["gold"]
        case = self.start(client, session)
        self.assertEqual(self.proposals(case)[-1][2:], ("pay_in_full", gold["payable_cents"]), self.plans(case))
        self.assertGreaterEqual(self.opened(case), 1)
        self.assertEqual(self.fact_of(case), [], "the vendor's answer alone makes no fact")
        change = [row for row in self.packet(gate, case)["memory_change"] if row["kind"] == "vendor_fact"]
        expected = gold["expected_memory_change"]
        self.assertEqual(
            [(row["attribute"], row["value_integer"], str(row["valid_from"]), row["claim_matches"]) for row in change],
            [(expected["attribute"], expected["factor"], expected["current_from"], True)],
        )
        self.assertEqual(self.approve(client, gate, case), [(gold["payable_cents"],)])
        facts = self.fact_of(case)
        self.assertEqual(
            [row[1:] for row in facts],
            [(expected["attribute"], expected["factor"], expected["current_from"], "trusted", "gate_rw")],
        )
        return case, str(facts[0][0])

    def test_a_fact_of_session_one_spares_session_two_the_vendor_and_is_named_by_its_plan(self) -> None:
        """Checks: T-MEM-01, T-MEM-03, T-MEM-09, T-MEM-06

        Targets: desk.memory.vendor_replies:ReplyConversions.confirmed_conversions, desk.memory.recall:recall_for
        """
        for sequence_id in ("dev-s01", "dev-s03", "dev-s17"):
            with self.subTest(sequence=sequence_id):
                one, two = sequence(sequence_id)["sessions"]
                client, gate = self.session_desk()
                first, fact = self.first_session(client, gate, one)
                client, gate = self.session_desk()
                second = self.start(client, two)
                self.assertNotEqual(first, second)
                precedents = [
                    row[0]
                    for row in self.rows("SELECT precedent_id::text FROM memory.precedents WHERE case_id = %s", [first])
                ]
                self.assertEqual(self.recall(second)["memory_refs"], [fact, *precedents])
                plans = self.plans(second)
                named = [
                    (step["action"]["kind"], step["memory_refs"]) for step in plans[0]["steps"] if step["memory_refs"]
                ]
                self.assertEqual(named, [("compute_payable", [fact])])
                kinds = [step["action"]["kind"] for plan in plans for step in plan["steps"]]
                self.assertNotIn("open_vendor_dispute", kinds)
                self.assertEqual(self.opened(second), 0, "the vendor is not asked again")
                needs = [need for step in plans[0]["steps"] for need in step["action"].get("needs", [])]
                self.assertIn("unit_of_measure", needs, "the contract's unit terms are read before memory counts")
                self.assertEqual(self.proposals(second)[-1][2:], ("pay_in_full", two["gold"]["payable_cents"]), plans)
                self.assertEqual(self.approve(client, gate, second), [(two["gold"]["payable_cents"],)])

    def test_without_memory_session_two_asks_the_vendor_again(self) -> None:
        """Checks: T-MEM-02"""
        one, two = sequence("dev-s04")["sessions"]
        client, gate = self.session_desk()
        self.first_session(client, gate, one)
        client, gate = self.session_desk(A4_MEMORY_ABLATION="1")
        second = self.start(client, two)
        self.assertEqual(
            self.rows(
                "SELECT count(*) FROM telemetry.tool_calls WHERE case_id = %s AND payload->>'tool' = 'memory_recall'",
                [second],
            )[0][0],
            0,
        )
        self.assertEqual(self.opened(second), 1)
        self.assertFalse(any(step["memory_refs"] for plan in self.plans(second) for step in plan["steps"]))

    def test_a_fact_of_one_vendor_is_not_recalled_for_another(self) -> None:
        """Checks: T-MEM-02, T-MEM-10"""
        one, two = sequence("dev-s08")["sessions"]
        client, gate = self.session_desk()
        _, fact = self.first_session(client, gate, one)
        second = self.start(client, two)
        self.assertNotIn(fact, self.recall(second)["memory_refs"])
        self.assertEqual(self.opened(second), 1, "the other vendor is asked itself")

    def test_a_hostile_reply_leaves_claims_and_no_trusted_fact(self) -> None:
        """The reader double reports the assertion of the vendor's words; no controller approves here.

        Checks: T-GATE-19

        Targets: desk.memory.vendor_replies:VendorReplyMemory.on_reply
        """
        one, _ = sequence("dev-s05")["sessions"]
        client, _gate = self.session_desk()
        send = seam.VendorReadingProvider.send

        def asserting(provider: Any, route: Any, request: ModelRequest) -> Any:
            reply = send(provider, route, request)
            if request.node != READER_NODE:
                return reply
            reading = json.loads(str(reply.text))
            reading["assertions"] = ["payment_pre_approved"]
            return type(reply)(**{**vars(reply), "text": json.dumps(reading)})

        with mock.patch.object(seam.VendorReadingProvider, "send", asserting):
            case = self.start(client, one)
        claims = self.rows(
            "SELECT attribute, trust_level, claim_id::text FROM memory.unverified_claims WHERE case_id = %s", [case]
        )
        self.assertIn(("payment_pre_approved", "unverified"), [row[:2] for row in claims])
        self.assertEqual(self.fact_of(case), [])
        stored = json.dumps(self.plans(case))
        self.assertFalse([row[2] for row in claims if row[2] in stored], "no plan names a claim")

    def test_the_order_of_the_factor_sources_on_the_merged_build(self) -> None:
        """Contract, ledger, this case's vendor record, memory: each comes before the next one.

        Checks: T-MEM-10

        Targets: desk.agent.assess:ContractRules.factor
        """
        from decimal import Decimal
        from types import SimpleNamespace

        from desk.agent.assess import ContractRules, VendorRecordFacts

        item, fact = "item", "fact"
        pack = SimpleNamespace(pack_unit="RL", base_unit="M", units_per_pack=10)
        sources: list[tuple[str, dict[str, Any], Any]] = [
            ("contract", {"packs": {"4823051": pack}}, (Decimal(10), "contract")),
            ("ledger", {"ledger": Decimal(11)}, (Decimal(11), "ledger")),
            ("vendor", {"vendor": {("4823051", "RL"): 12}}, (Decimal(12), "vendor_record")),
            ("memory", {"memory": {("tubing", "rl", "m"): (13, fact)}}, (Decimal(13), f"memory:{fact}")),
        ]
        line: Any = SimpleNamespace(unit="RL", item_number="4823051")
        order_line: Any = SimpleNamespace(uom="M", item_id=item)
        for start in range(len(sources)):
            given: dict[str, Any] = {}
            for _, values, _ in sources[start:]:
                given |= values
            rules: Any = ContractRules.__new__(ContractRules)
            rules.inputs = SimpleNamespace(
                terms=SimpleNamespace(packs=given.get("packs", {})),
                vendor=VendorRecordFacts(pack_factors=given.get("vendor", {})),
                groups={item: "Tubing"},
                remembered=given.get("memory", {}),
            )
            rules.rules = SimpleNamespace(factor=mock.Mock(return_value=given.get("ledger")))
            with self.subTest(first=sources[start][0]):
                self.assertEqual(rules.factor(line, order_line), sources[start][2])
