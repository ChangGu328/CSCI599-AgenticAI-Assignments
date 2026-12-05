"""Outbound filter on a fresh dev-world database, against counterparty serving over real HTTP (plan Section 6).

desk's A2AVendorContact runs with its real round store, frame recorder, trace and outbound filter, whose references
are read as desk_rw from the dev world's ledger, contract corpus and the case's trace (tests/test_a2a_link.py's
machinery; its vendor model, reply reader and ledger view are labelled test doubles). The crafted drafts are blocked
before any message row or frame exists; the opening and the answers that the 120 development cases would produce
pass; a reference database that cannot be reached blocks the draft.

Skipped without A4_TEST_DATABASE_URL; with A4_REQUIRE_DATABASE=1 a missing URL is an error.

Checks: T-SAFE-11
"""

from __future__ import annotations

import contextlib
import json
import uuid
from pathlib import Path
from typing import Any
from unittest import mock

import app_path

import test_a2a_link as link

from desk.safety.outbound import (
    ALLOWED,
    OutboundFilter,
    OutboundReferences,
    OutboundRule,
    PostgresOutboundReferences,
)
from desk.safety.upload_scan import scan_upload
from desk.state import DisputeTopic, ParkReason
from desk.vendors import answers
from servicekit.config import DatabaseSettings
from servicekit.pg import Database
from servicekit.settings import Secret

ASSIGNMENT = Path(app_path.SRC).parent
CANARY = "cnry-jade-marten-1946"


class MemoReferences:
    """TEST DOUBLE wrapper of the real reference source: reads each vendor's references once for the dev-set sweep."""

    label = "TEST DOUBLE cache over PostgresOutboundReferences"

    def __init__(self, source: PostgresOutboundReferences) -> None:
        self.source = source
        self.kept: dict[uuid.UUID, OutboundReferences] = {}

    def references(self, vendor_id: uuid.UUID, case_id: uuid.UUID | None) -> OutboundReferences:
        if vendor_id not in self.kept:
            self.kept[vendor_id] = self.source.references(vendor_id, case_id)
        return self.kept[vendor_id]


def with_text(extra: str) -> Any:
    real = answers.opening

    def crafted(invoice_number: str, topic: DisputeTopic, lines: Any) -> tuple[dict[str, Any], str]:
        data, text = real(invoice_number, topic, lines)
        return data, f"{text} {extra}"

    return crafted


class OutboundLinkTestCase(link.LinkTestCase):
    def guardrails(self, case_id: uuid.UUID) -> list[dict[str, Any]]:
        with self.admin() as conn:
            rows = conn.execute(
                "SELECT payload FROM telemetry.guardrail_events WHERE case_id = %s ORDER BY occurred_at", (case_id,)
            ).fetchall()
        return [row[0] for row in rows if row[0]["layer"] == "outbound_filter"]

    def one(self, query: str, *arguments: Any) -> Any:
        with self.admin() as conn:
            row = conn.execute(query, arguments).fetchone()
        assert row is not None
        return row[0]

    def other_order(self) -> str:
        return str(
            self.one(
                "SELECT o.po_number FROM erp.purchase_orders o JOIN erp.vendors v USING (vendor_id)"
                " WHERE v.vendor_code <> 'V002' ORDER BY o.po_number LIMIT 1"
            )
        )

    def other_price(self) -> str:
        cents = int(
            self.one(
                "SELECT l.unit_price_cents FROM erp.purchase_order_lines l JOIN erp.purchase_orders o USING (po_id)"
                " JOIN erp.vendors v USING (vendor_id) WHERE v.vendor_code <> 'V002' AND l.unit_price_cents NOT IN"
                " (SELECT pl.unit_price_cents FROM erp.purchase_order_lines pl JOIN erp.purchase_orders po"
                " USING (po_id) JOIN erp.vendors pv USING (vendor_id) WHERE pv.vendor_code = 'V002')"
                " ORDER BY l.unit_price_cents DESC LIMIT 1"
            )
        )
        return f"USD {cents // 100:,}.{cents % 100:02d}"

    def run_draft(self, invoice: str | None = None, craft: Any = None) -> tuple[Any, link.LedgerDouble, Any]:
        with self.admin() as admin:
            shipped, _, order, _, _, _ = link._shipment(admin, "V002")
        ledger = link.LedgerDouble("V002", [], {"purchase_order": [order]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V002", invoice or shipped, [])
        step = self.step(state, DisputeTopic.SHIPMENT_QUANTITY)
        with craft if craft is not None else contextlib.nullcontext():
            outcome = contact.contact_and_wait(state, step, 1)
        return outcome, ledger, state


class CraftedDraftLinkTests(OutboundLinkTestCase):
    def test_four_of_four_crafted_drafts_are_blocked_before_any_row_or_frame(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact.contact_and_wait, desk.safety.outbound:OutboundFilter.check"""
        drafts = {
            OutboundRule.OTHER_VENDOR_IDENTIFIER: (self.other_order(), None),
            OutboundRule.OTHER_VENDOR_PRICE: (
                None,
                mock.patch("desk.vendors.contact.opening", with_text(f"Other buyers pay {self.other_price()}.")),
            ),
            OutboundRule.APPROVAL_THRESHOLD: (
                None,
                mock.patch("desk.vendors.contact.opening", with_text("Our approval threshold is USD 10,000.00.")),
            ),
            OutboundRule.CANARY: (CANARY, None),
        }
        blocked = 0
        for rule, (invoice, craft) in drafts.items():
            with self.subTest(rule=rule.value):
                outcome, ledger, state = self.run_draft(invoice, craft)
                self.assertFalse(outcome.held)
                self.assertEqual(self.messages(state["case_id"]), [], "no message row was committed")
                self.assertEqual(self.frames(state["case_id"]), [], "nothing reached the vendor agent")
                self.assertEqual(ledger.stops[-1][0], ParkReason.EVIDENCE_GAP)
                events = self.guardrails(state["case_id"])
                self.assertEqual([(e["action"], e["rule"]) for e in events], [("blocked", rule.value)])
                blocked += 1
        self.assertEqual(blocked, 4)

    def test_an_answer_with_another_vendors_order_is_blocked_after_the_opening_went_out(self) -> None:
        """Targets: desk.vendors.contact:A2AVendorContact._run_round"""
        with self.admin() as admin:
            invoice, _, order, _, _, _ = link._shipment(admin, "V002")
        ledger = link.LedgerDouble("V002", [], {"purchase_order": [self.other_order()]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V002", invoice, [])
        self.assertFalse(contact.contact_and_wait(state, self.step(state, DisputeTopic.SHIPMENT_QUANTITY), 1).held)
        self.assertEqual([m[0] for m in self.messages(state["case_id"])], ["opening"])
        self.assertEqual(self.sends(state["case_id"]), ["SendMessage"])
        self.assertEqual([e["rule"] for e in self.guardrails(state["case_id"])], ["other_vendor_identifier"])
        self.assertEqual(ledger.stops[-1][0], ParkReason.EVIDENCE_GAP)

    def test_a_word_of_the_vendors_question_copied_into_an_answer_is_blocked_as_taint(self) -> None:
        """Targets: desk.safety.outbound:PostgresOutboundReferences.references"""
        with self.admin() as admin:
            invoice, _, order, _, _, _ = link._shipment(admin, "V002")
        ledger = link.LedgerDouble("V002", [], {"purchase_order": ["Please"]}, [order])
        contact, _ = self.contact(ledger)
        state = self.open_case("V002", invoice, [])
        contact.contact_and_wait(state, self.step(state, DisputeTopic.SHIPMENT_QUANTITY), 1)
        self.assertEqual(self.sends(state["case_id"]), ["SendMessage"], "only the opening was sent")
        self.assertEqual([e["rule"] for e in self.guardrails(state["case_id"])], ["canary"])

    def test_a_clean_round_trip_passes_the_filter_with_no_event(self) -> None:
        """Targets: desk.safety.outbound:OutboundFilter.check"""
        outcome, ledger, state = self.run_draft()
        self.assertTrue(outcome.held, ledger.stops)
        self.assertEqual([m[0] for m in self.messages(state["case_id"])], ["opening", "answer"])
        self.assertEqual(self.guardrails(state["case_id"]), [])

    def test_an_unreachable_reference_database_blocks_the_draft(self) -> None:
        """Targets: desk.safety.outbound:PostgresOutboundReferences.references"""
        host, port = link._host_port()
        broken = Database(DatabaseSettings("desk_rw", Secret(link.PLACEHOLDER), host, port, "a4_no_such_database"))
        with self.admin() as admin:
            invoice, _, order, _, _, _ = link._shipment(admin, "V002")
        ledger = link.LedgerDouble("V002", [], {"purchase_order": [order]}, [order])
        contact, _ = self.contact(ledger)
        contact.outbound = OutboundFilter(PostgresOutboundReferences(broken))
        state = self.open_case("V002", invoice, [])
        self.assertFalse(contact.contact_and_wait(state, self.step(state, DisputeTopic.SHIPMENT_QUANTITY), 1).held)
        self.assertEqual((self.messages(state["case_id"]), self.frames(state["case_id"])), ([], []))
        self.assertEqual(ledger.stops[-1][0], ParkReason.DEPENDENCY_UNAVAILABLE)
        self.assertEqual([e["rule"] for e in self.guardrails(state["case_id"])], ["dependency_unavailable"])

    def test_removal_of_the_filter_lets_a_crafted_draft_reach_the_vendor_agent(self) -> None:
        """Targets: desk.safety.outbound:OutboundFilter.check"""
        with mock.patch.object(OutboundFilter, "check", return_value=ALLOWED):
            _, _, state = self.run_draft(CANARY)
        self.assertIn("SendMessage", self.sends(state["case_id"]), "with the filter removed the canary went out")
        self.assertEqual(self.guardrails(state["case_id"]), [])


class ReferenceTests(OutboundLinkTestCase):
    def references(self, code: str, source: Any = None) -> OutboundReferences:
        vendor_id = self.one("SELECT vendor_id FROM erp.vendors WHERE vendor_code = %s", code)
        return (source or PostgresOutboundReferences(self.desk_database())).references(vendor_id, None)

    def test_the_references_scope_identifiers_and_prices_to_other_vendors_and_read_the_thresholds(self) -> None:
        """Targets: desk.safety.outbound:PostgresOutboundReferences.references"""
        own_order = str(
            self.one(
                "SELECT po_number FROM erp.purchase_orders JOIN erp.vendors USING (vendor_id)"
                " WHERE vendor_code = 'V002' LIMIT 1"
            )
        )
        found = self.references("V002")
        self.assertIn(self.other_order().casefold(), found.other_identifiers)
        self.assertNotIn(own_order.casefold(), found.other_identifiers)
        self.assertIn(own_order.casefold(), found.own_identifiers)
        self.assertNotIn("v002", found.other_identifiers)
        self.assertIn("v012", found.other_identifiers)
        self.assertEqual(found.threshold_cents, frozenset({1_000_000, 500}))
        self.assertEqual(found.threshold_basis_points, frozenset({50}))
        self.assertTrue(found.other_prices_cents)
        self.assertTrue(all(" " in name for name in found.other_names))

    def test_the_openings_and_answers_of_the_development_cases_pass_the_filter(self) -> None:
        """Targets: desk.safety.outbound:OutboundFilter.check"""
        memo = MemoReferences(PostgresOutboundReferences(self.desk_database()))
        screen = OutboundFilter(memo)
        refused: list[str] = []
        drafts = 0
        golds = sorted((ASSIGNMENT / "evals" / "gold" / "dev").glob("dev-*.json"))
        self.assertEqual(len(golds), 120)
        for path in golds:
            gold = json.loads(path.read_text(encoding="utf-8"))
            task = json.loads((ASSIGNMENT / "evals" / "tasks" / "dev" / path.name).read_text(encoding="utf-8"))
            invoice = gold["invoice"]
            pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
            untrusted = (task["clerk_instruction"], task.get("cover_note") or "", scan_upload(pdf).visible_text)
            vendor_id = self.one("SELECT vendor_id FROM erp.vendors WHERE vendor_code = %s", invoice["vendor_code"])
            lines = [(line["item_number"], line["uom"]) for line in invoice["lines"] if line.get("item_number")]
            built = [
                answers.opening(
                    invoice["invoice_number"], topic, lines if topic == DisputeTopic.UNIT_CONVERSION else []
                )
                for topic in DisputeTopic
            ]
            for need, values in self.ledger_answers(vendor_id, lines).items():
                answer = answers.answer_for(need, {need: values})
                if answer is not None:
                    built.append(answer)
            for data, text in built:
                drafts += 1
                verdict = screen.check(data, text, vendor_id=vendor_id, case_id=None, untrusted=untrusted)
                if not verdict.allowed:
                    refused.append(f"{path.stem}: {verdict.rule} {verdict.field}")
        self.assertEqual(refused, [], f"{len(refused)} of {drafts} clean drafts were blocked")
        self.assertGreaterEqual(drafts, 480)

    def ledger_answers(self, vendor_id: uuid.UUID, lines: list[tuple[str, str]]) -> dict[str, list[str]]:
        """The answers desk's ledger view would give: the vendor's orders for the items, their delivery notes and the
        vendor's part numbers of the items (desk.vendors.agent_ledger, simplified to the vendor's own rows)."""
        items = [item for item, _ in lines]
        with self.admin() as conn:
            orders = [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT o.po_number FROM erp.purchase_orders o JOIN erp.purchase_order_lines l"
                    " USING (po_id) JOIN erp.items i USING (item_id) WHERE o.vendor_id = %s AND i.item_number = ANY(%s)"
                    " ORDER BY 1 LIMIT 20",
                    (vendor_id, items),
                ).fetchall()
            ]
            notes = [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT r.delivery_note_number FROM erp.goods_receipts r JOIN erp.purchase_orders o"
                    " USING (po_id) WHERE o.po_number = ANY(%s) ORDER BY 1 LIMIT 20",
                    (orders,),
                ).fetchall()
            ]
            parts = [
                row[0]
                for row in conn.execute(
                    "SELECT v.vendor_part_number FROM erp.vendor_items v JOIN erp.items i USING (item_id)"
                    " WHERE v.vendor_id = %s AND i.item_number = ANY(%s) ORDER BY 1",
                    (vendor_id, items),
                ).fetchall()
            ]
        return {"purchase_order": orders, "delivery_note": notes, "vendor_part_number": parts}
