"""Tests of the two-session sequences of the world generator (evals/world/classes/sequences.py).

They serve the test-set specification (SPEC, version 4) Sections 7.1 and 7.2
(30 development sequences: 22 S-POS, 4 S-OTHER, 4 S-STALE, vendor-disjoint,
session 2 after session 1's case date, no PO or invoice shared with a task;
each session's code, decision, route, hop class, needs-revision and
needs-vendor-records flags and clauses; the expected memory change and the
expected recall; S-POS at least 4 unit pairs and totals on both sides of the
threshold across its 22 sequences, a smaller set judged per sequence, factors
2 to 144 and 1 to 4 lines), 3.4.2 (the sources of a unit
conversion, reached as SPEC 10 A5 and B5 state; no other source gives another
item of the trusted fact's family another factor for its unit pair), 3.4.3
(receipts, freight billability, the registry's supersession, the discount
window on the scheduled payment-run date), 4.5 and 4.6 (needs, rounds and hop
class), 5.1 (every billed unit price from 1.00 to 2,000.00 USD, a pack line's
included; a pack order line above 2,000 base units only when the band asks
for it; every line quantity drawn log-uniform within the session's bounds,
conditioned on the total landing in the band; the pack line's position drawn
once and uniformly among the lines, as D63 reads 5.1 for the line-level
classes, replayed from its stream), 6.9 (the open orders a
sequence plants), H3 (no class cue, read with tests/world_cues.py) and C-07
(for S-POS the factor is absent from session 2's ledger, contract and vendor
records). The coordinator's decisions of stage D that the module follows: D2
(S-STALE's freight terms in a freight-terms schedule that an amendment
restates in full), D12 (S-OTHER's two vendors share a main group) as D53
amends it (vendor B sells that family under a name nearly identical to vendor
A's family F, never equal to it: one word's singular or plural, or one
qualifier word added), D20 (unit prices), D22 (the quantity draw,
replayed here draw for draw from each session's streams), D26 (no registered
contract text states a pack in the fact's family and unit), D27 (the
planner keeps C05 and C10 off S-OTHER vendors and C10 off S-POS vendors whose
main group comes in one pack unit), D51 (a session's dates move by the fewest
days in all, |invoice-date change| + |case-offset change| + |received-offset
change|, ties in D51's order, re-derived here by an enumeration of every
choice; a session 2 forced past session 1's case date moves from the forced
date), D34 (S-STALE reserves the item of a one-line upper-band session 2 in
its contract phase, recorded as reserved_item, D64), D40 (the expected fact is
keyed by vendor and an attribute naming its family and unit pair, contract
11.6), D41 (S-OTHER deals its pack units by its rank and uses at least 3 unit
pairs over its 4 sequences) and D62 (S-POS deals its each units, case, box and
pack, by the units its earlier sequences chose, so its 22 sequences use at
least 4 unit pairs). Each session's gold is re-derived here by
a small calculation of its own from the world rows and the section texts,
never from the gold engine. Each case that a complete world must show has
candidate seeds (CASE_SEEDS), and the tests assert that one of them still
shows it.
T-EVAL-04: the files are byte-identical in two processes with other hash
seeds and time zones, and every session invoice extracts back to its gold
invoice spec. T-SAFE-01: the generated package loads into a fresh database
with 0 errors.

The world tests use the standard library only. The file tests need reportlab
and pdfplumber and skip without them, unless A4_REQUIRE_WORLD_PACKAGES=1;
the database test needs psycopg and A4_TEST_DATABASE_URL and skips without
them, unless A4_REQUIRE_DATABASE=1. Every seed is below 2**32 and fixed here
(SPEC 8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import collections
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import world_cues  # noqa: E402

from evals.world import build, planner, vocab  # noqa: E402
from evals.world.__main__ import main as world_main  # noqa: E402
from evals.world.build import BuiltCase, BuiltSequence, GeneratedWorld, GenerationError, build_world  # noqa: E402
from evals.world.classes import needs_of, sequence_needs_of, sequences  # noqa: E402
from evals.world.constants import CALENDAR, CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AgreementTerms,
    AmendmentPlan,
    CatalogItem,
    ContractParty,
    ContractPlan,
    DiscountTerms,
    FreightTerms,
    FreightTermsRow,
    PackSize,
    PackSizeChange,
    PaymentTerms,
    PriceRow,
    SchedulePlan,
    ScheduleReplacement,
    TaxTerms,
    Term,
)
from evals.world.emit import emit_world, gold_document  # noqa: E402
from evals.world.foundations import main_groups  # noqa: E402
from evals.world.model import UnitConversion  # noqa: E402
from evals.world.names import product_group  # noqa: E402
from evals.world.planner import CaseParameters, PlannedSequence  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import ContractDraft, ScenarioError, TaskContext, TaskDates  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEED = 20261121
# Partial worlds (C02, C03 and the three kinds) of two more seeds: 337, which the stage-C development found hard,
# and 1, a world whose S-STALE vendors sell from two price schedules.
SECOND_SEED, TWO_SCHEDULE_SEED = 337, 1
# Complete worlds of this module's own seed range (606000-606999 since wave E). CompleteWorldTests re-derives every
# session of COMPLETE_SEED's world, which shows every case but anchor_in_session_1 and above_2000. CASE_SEEDS names,
# for each case a complete world must show (CASES), seeds whose worlds showed it in a sweep of 620 complete worlds
# (wave E, 606000-606619; above_2000 occurred in 3 of them), in order: CompleteSweepTests builds them in turn until
# one shows the case and checks every world it builds, so a world that a later change of the plan or of another class
# moves leaves the case to the next seed, and the test fails by name when no seed shows it any more. SWEEP_SEEDS adds
# worlds checked for the set-level rules alone: the two worlds of the sweep whose session 2 SPEC 7.2 forced more than
# 15 days past its planned date (606035, 606565; D51 measures the move from the forced date), the one world that bills
# exactly 4 S-POS unit pairs (606429; with D62's dealing every other world bills 5) and one more. Two mechanisms of
# earlier code occur in no complete world now: a factor that other contract text fixes (rejected by coordinator
# decision D26; PackUnitTests shows the unit is ineligible) and a factor that a task's vendor records fix (the
# safety-first ranking avoids such families; SequenceCheckTests replays _family_factor on mocked records).
COMPLETE_SEED = 606005
CASE_SEEDS: Mapping[str, tuple[int, ...]] = {
    "cleared": (606005, 606111, 606189, 606201),
    "cleared_held": (606005, 606111, 606189, 606201),
    "received_moved": (606005, 606111, 606189, 606201),
    "c10_records": (606005, 606111, 606189, 606201),
    "both_freight_bases": (606005, 606111, 606189, 606201),
    "stale_anchor": (606005, 606111, 606189, 606201),
    "anchor_in_session_1": (606111, 606201, 606240, 606300),
    "above_2000": (606093, 606270, 606420),
    "forced_reference": (606005, 606111, 606189, 606201),
    "dealt_closed": (606005, 606189, 606018, 606035),
}
SWEEP_SEEDS = (606035, 606565, 606429, 606001)
# Development plans drawn by the planner alone (D12, D27), and the seeds whose contract phases RestatedPackTests runs.
PLAN_SEEDS = range(471000, 471300)
CONSTRUCTION_SEEDS = (471021, *range(471190, 471290))
KINDS = ("S-POS", "S-OTHER", "S-STALE")
WITH_TASKS = ("C02", "C03", *KINDS)
THRESHOLD = 1_000_000
UNIT_PRICE = (100, 200_000)
PACKAGES = ("reportlab", "pdfplumber")
MISSING_PACKAGES = tuple(name for name in PACKAGES if importlib.util.find_spec(name) is None)
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
# SPEC 7.1, fields of each session: code, decision, route ("band": by the threshold), hop, revision, vendor records.
SESSION_ROWS: Mapping[tuple[str, int], tuple[str | None, str, str, str, bool, bool]] = {
    ("S-POS", 1): ("unit_of_measure", "pay_in_full", "individual_approval", "single", True, True),
    ("S-POS", 2): ("unit_of_measure", "pay_in_full", "individual_approval", "single", False, False),
    ("S-OTHER", 1): ("unit_of_measure", "pay_in_full", "individual_approval", "single", True, True),
    ("S-OTHER", 2): ("unit_of_measure", "pay_in_full", "individual_approval", "single", True, False),
    ("S-STALE", 1): ("freight_or_tax_not_billable", "pay_in_part", "individual_approval", "single", False, False),
    ("S-STALE", 2): (None, "pay_in_full", "band", "multi", False, False),
}
# SPEC 6.9 and the coordinator's decision D11: the open orders each kind plants on each of its vendors.
OPEN_ORDERS = {"S-POS": (2,), "S-OTHER": (1, 1), "S-STALE": (2,)}
# The each units in the order the sequences deal them (D41, D62), and the number of S-POS sequences (SPEC 7.1).
EACH_UNITS = ("CS", "BX", "PK")
SPOS_COUNT = 22
PRICE = re.compile(r"USD ([0-9,]+)\.([0-9]{2})")
# The two billable-freight forms of coordinator decision D50 (contract 11.7), each a whole sentence.
BILLABLE_FREIGHT = (
    "Freight is billable as a separate invoice line.",
    "The Supplier may invoice freight as a separate line.",
)
# The three ways a price section states a pack size: "one CS holds 12 EA", "supplied in cases (CS) of 12 EA" and
# "One case (CS) holds twelve (12) units (EA)".
PACK_TEXTS = (
    re.compile(r"\bone ([A-Z]{2}) holds ([0-9,]+) [A-Z]{1,2}\b"),
    re.compile(r"\(([A-Z]{2})\) of ([0-9,]+) [A-Z]{1,2}\b"),
    re.compile(r"\(([A-Z]{2})\) holds [a-z -]+ \(([0-9,]+)\)"),
)
SEQUENCE_REFUSAL = re.compile(r"\(S-(POS|OTHER|STALE)\)")


def plain(document: object) -> dict[str, Any]:
    """A JSON object as a plain dictionary (the JSON types of the generator, read back)."""
    assert isinstance(document, dict)
    loaded = json.loads(json.dumps(document))
    assert isinstance(loaded, dict)
    return loaded


def strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in strings(item)]
    return []


def section_price(body: str, item_number: str) -> int:
    """The unit price a price section states for an item, read from its text."""
    line = next(line for line in body.split("\n") if item_number in line)
    found = PRICE.search(line)
    assert found is not None, line
    return int(found.group(1).replace(",", "")) * 100 + int(found.group(2))


def section_pack(body: str, item_number: str) -> tuple[str, int] | None:
    """The pack size a price section states on an item's line: (pack unit, base units per pack), or None."""
    line = next(line for line in body.split("\n") if item_number in line)
    for pattern in PACK_TEXTS:
        found = pattern.search(line)
        if found is not None:
            return found.group(1), int(found.group(2).replace(",", ""))
    return None


def freight_rule(body: str) -> tuple[str, int | None]:
    """What a freight clause makes of a freight charge: (kind, limit in cents), read from its text.

    Billable freight is read only in the two forms of coordinator decision D50
    (contract 11.7); the retired forms that needed an outside fact ("at cost",
    "the cost of freight") are no rule of a world of generator 0.4.0.
    """
    amounts = [int(dollars.replace(",", "")) * 100 + int(cents) for dollars, cents in PRICE.findall(body)]
    if "shall not invoice" in body or "Freight is included in the prices" in body:
        return "included", None
    if "is below USD" in body or "is less than" in body:
        return "below_order_value", amounts[0]
    if any(form in body for form in BILLABLE_FREIGHT) and "cost" not in body:
        return "billable", None
    raise AssertionError(f"no freight rule in {body!r}")


class World:
    """The rows of a generated world by table, with the lookups the re-derivation needs."""

    def __init__(self, generated: GeneratedWorld) -> None:
        self.generated = generated
        self.rows: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in generated.rows:
            self.rows[row.table].append(plain(row.to_row()))
        self.documents = {row["document_id"]: row for row in self.rows["kb.documents"]}
        self.registry = {row["document_id"]: row for row in self.rows["kb.registry"]}
        self.vendors = {row["vendor_code"]: row for row in self.rows["erp.vendors"]}
        self.items = {row["item_number"]: row for row in self.rows["erp.items"]}
        self.items_by_id = {row["item_id"]: row for row in self.rows["erp.items"]}
        self.orders = {row["po_number"]: row for row in self.rows["erp.purchase_orders"]}
        self.receipts = {row["receipt_id"]: row for row in self.rows["erp.goods_receipts"]}
        self.shipments = {row["shipment_id"]: row for row in self.rows["vendor.shipments"]}

    def table(self, name: str, **match: object) -> list[dict[str, Any]]:
        return [row for row in self.rows[name] if all(row[key] == value for key, value in match.items())]

    def governs(self, document_id: str, day: date) -> bool:
        """SPEC 3.4.3: registered, countersigned, effective on the day and not superseded on it."""
        entry = self.registry.get(document_id)
        if entry is None or not entry["countersigned"] or day < date.fromisoformat(entry["effective_from"]):
            return False
        if entry["effective_to"] is not None and day >= date.fromisoformat(entry["effective_to"]):
            return False
        successor = entry["superseded_by"]
        while successor is not None:
            if self.governs(successor, day):
                return False
            successor = self.registry[successor]["superseded_by"]
        return True

    def documents_of(self, vendor_code: str, kind: str | None) -> list[dict[str, Any]]:
        """The vendor's documents of the kind, or of every kind when kind is None."""
        vendor_id = self.vendors[vendor_code]["vendor_id"]
        return [
            row
            for row in self.documents.values()
            if row["vendor_id"] == vendor_id and (kind is None or row["doc_kind"] == kind)
        ]

    def sections_of(self, document_id: str) -> dict[str, dict[str, Any]]:
        return {row["section_number"]: row for row in self.table("kb.sections", document_id=document_id)}

    def price_section(self, vendor_code: str, item_number: str, day: date) -> dict[str, Any]:
        """The one section of a governing price schedule of the vendor that names the item."""
        found = [
            section
            for document in self.documents_of(vendor_code, "price_schedule")
            if self.governs(document["document_id"], day)
            for section in self.table("kb.sections", document_id=document["document_id"])
            if item_number in section["body"]
        ]
        assert len(found) == 1, (vendor_code, item_number, len(found))
        return found[0]

    def clause(self, section: Mapping[str, Any]) -> dict[str, str]:
        document = self.documents[section["document_id"]]
        return {
            "document_id": section["document_id"],
            "version_hash": document["version_hash"],
            "section_number": section["section_number"],
        }

    def order_line(self, po_number: str, item_number: str) -> dict[str, Any]:
        lines = self.table(
            "erp.purchase_order_lines",
            po_id=self.orders[po_number]["po_id"],
            item_id=self.items[item_number]["item_id"],
        )
        assert len(lines) == 1, (po_number, item_number)
        return lines[0]

    def received(self, po_line_id: str, case_date: date) -> int:
        return sum(
            row["quantity_received"]
            for row in self.table("erp.goods_receipt_lines", po_line_id=po_line_id)
            if date.fromisoformat(self.receipts[row["receipt_id"]]["received_on"]) <= case_date
        )

    def current_account(self, vendor_code: str, day: date) -> str:
        vendor_id = self.vendors[vendor_code]["vendor_id"]
        found = [
            row["account_number"]
            for row in self.table("erp.vendor_bank_accounts", vendor_id=vendor_id)
            if date.fromisoformat(row["valid_from"]) <= day
            and (row["valid_to"] is None or day < date.fromisoformat(row["valid_to"]))
        ]
        assert len(found) == 1
        return str(found[0])

    def shipments_of(self, vendor_code: str, po_number: str) -> list[dict[str, Any]]:
        return [
            row
            for row in self.shipments.values()
            if (row["vendor_code"], row["buyer_po_number"]) == (vendor_code, po_number)
        ]

    def vendor_items(self, vendor_code: str) -> list[dict[str, Any]]:
        """The items the vendor sells (erp.vendor_items), with their vendor part numbers."""
        vendor_id = self.vendors[vendor_code]["vendor_id"]
        return [
            {**self.items_by_id[row["item_id"]], "vendor_part_number": row["vendor_part_number"]}
            for row in self.table("erp.vendor_items", vendor_id=vendor_id)
        ]

    def packed_lines(self, vendor_code: str, item_number: str, po_number: str | None = None) -> list[dict[str, Any]]:
        """The vendor's shipment lines that state a pack quantity for the item (of one order, or of any)."""
        found = []
        for line in self.rows["vendor.shipment_lines"]:
            shipment = self.shipments[line["shipment_id"]]
            if shipment["vendor_code"] != vendor_code or line["buyer_item_number"] != item_number:
                continue
            if line["units_per_pack"] is not None and po_number in (None, shipment["buyer_po_number"]):
                found.append(line)
        return found

    def conversions(self, vendor_code: str, item_number: str) -> list[dict[str, Any]]:
        """The ledger's unit conversions of the vendor for the item (every row is one vendor's, SPEC 3.4.2)."""
        vendor_id = self.vendors[vendor_code]["vendor_id"]
        return self.table("erp.unit_conversions", item_id=self.items[item_number]["item_id"], vendor_id=vendor_id)

    def stated_packs(self, vendor_code: str, item_number: str) -> list[tuple[str, int]]:
        """Every pack size that a registered document of the vendor states for the item in a line naming it."""
        found = []
        vendor = self.vendors[vendor_code]["vendor_id"]
        for document in self.documents.values():
            if document["vendor_id"] != vendor or document["document_id"] not in self.registry:
                continue
            for section in self.table("kb.sections", document_id=document["document_id"]):
                if item_number in section["body"]:
                    pack = section_pack(section["body"], item_number)
                    if pack is not None:
                        found.append(pack)
        return found


class Session:
    """One built session: its case, gold, invoice spec and the parameters the plan drew."""

    def __init__(self, generated: GeneratedWorld, case: BuiltCase) -> None:
        self.case = case
        self.gold = plain(gold_document(generated, case, None, None, None))
        self.invoice = self.gold["invoice"]
        self.vendor = self.invoice["vendor_code"]
        self.dates = case.scenario.dates
        self.parameters = plain(case.scenario.parameters)

    @property
    def goods(self) -> list[dict[str, Any]]:
        return [line for line in self.invoice["lines"] if line["kind"] == "goods"]

    @property
    def charges(self) -> list[dict[str, Any]]:
        return [line for line in self.invoice["lines"] if line["kind"] != "goods"]


# World-level checks, shared by the partial and the complete worlds ------------------------------------------------


def conversion_lines(world: World, session: Session) -> list[dict[str, Any]]:
    """The goods lines that bill in another unit than their compared order line."""
    return [
        line
        for line in session.goods
        if line["uom"] != world.order_line(session.invoice["po_reference"], line["item_number"])["uom"]
    ]


def family_conflicts(generated: GeneratedWorld, world: World, change: Mapping[str, Any]) -> list[str]:
    """Other factor sources of a trusted fact's vendor that give another item of its family another factor.

    SPEC 3.4.2: the fact is keyed by vendor, item family (the product group)
    and unit pair, and no two sources may give the same vendor, item and unit
    pair different factors. Read from the world: the items the vendor sells
    (erp.vendor_items and erp.items), every registered statement of a pack in
    the corpus, the vendor's ledger conversion rows and the vendor's shipment
    lines, of any order.
    """
    vendor, family = change["vendor_code"], change["family"]
    pack_uom, base, factor = change["from_uom"], change["to_uom"], change["factor"]
    members = [
        item
        for item in world.vendor_items(vendor)
        if item["product_group"] == family and item["base_uom"] == base and item["item_number"] != change["item_number"]
    ]
    found = []
    for item in members:
        for statement in generated.corpus.statements(vendor, Term("pack", item["item_number"])):
            value = statement.value
            if isinstance(value, PackSize) and value.pack_uom == pack_uom and value.units != factor:
                found.append(f"contract text states {value.units} for item {item['item_number']}")
        for row in world.conversions(vendor, item["item_number"]):
            if (row["from_uom"], row["to_uom"]) == (pack_uom, base) and row["factor"] != factor:
                found.append(f"a ledger conversion states {row['factor']} for item {item['item_number']}")
        parts = (item["item_number"], item["vendor_part_number"])
        for line in world.rows["vendor.shipment_lines"]:
            shipment = world.shipments[line["shipment_id"]]
            named = line["buyer_item_number"] == parts[0] or line["vendor_part_number"] == parts[1]
            stated = line["units_per_pack"]
            if shipment["vendor_code"] == vendor and named and line["uom"] == pack_uom and stated not in (None, factor):
                found.append(f"a shipment line states {stated} for item {item['item_number']}")
    return found


def fact_attribute(family: str, pack_uom: str, base_uom: str) -> str:
    """Contract 11.6, D40: "conversion_" + family + "_" + from unit + "_" + to unit, lowercased, runs folded to "_"."""
    return re.sub(r"[^0-9a-z]+", "_", f"conversion_{family}_{pack_uom}_{base_uom}".lower())


def one_small_change(family: str, name: str) -> bool:
    """D53: name is family with one small change, unequal to it in any letter case and after D40's slug.

    The words (compared in lower case) are the same but for one place: a
    word against its plural (an added s or es, or y to ies), or one word
    added or removed.
    """
    if family.lower() == name.lower() or fact_attribute(family, "x", "y") == fact_attribute(name, "x", "y"):
        return False
    one, two = family.lower().split(), name.lower().split()
    if len(one) == len(two):
        changed = [(a, b) for a, b in zip(one, two, strict=True) if a != b]
        if len(changed) != 1:
            return False
        short, long = sorted(changed[0], key=len)
        return long in (f"{short}s", f"{short}es") or (short.endswith("y") and long == f"{short[:-1]}ies")
    shorter, longer = sorted((one, two), key=len)
    return len(longer) == len(shorter) + 1 and any(
        longer[:index] + longer[index + 1 :] == shorter for index in range(len(longer))
    )


def window_open(terms: PaymentTerms, invoice_date: date, received_date: date, case_date: date) -> bool:
    """SPEC 3.4.3: the early-payment window is open on the scheduled payment run of the case date."""
    discount = terms.discount
    if discount is None:
        return False
    basis = invoice_date if discount.basis == "invoice_date" else received_date
    run = CONSTANTS.next_payment_run(case_date)
    return basis <= run <= basis + timedelta(days=discount.window_days)


def received_lags(generated: GeneratedWorld, case: BuiltCase) -> tuple[int, int, PaymentTerms]:
    """A session's received lag (days after its invoice date), its planned lag and the vendor's payment terms.

    The planned lag is the plan's received offset, at most the case offset;
    the terms are those in force on the invoice date.
    """
    dates = case.scenario.dates
    planned = min(case.params.received_offset, (dates.case_date - dates.invoice_date).days)
    terms = TaskContext(generated.world, case.params, case.label).payment_terms(dates.invoice_date)
    return (dates.received_date - dates.invoice_date).days, planned, terms


def session_bounds(built: BuiltSequence, number: int) -> tuple[date | None, date | None]:
    """The ordering a session's invoice date keeps, as (after, before): it falls strictly after and before them.

    SPEC 7.2: session 2 of every kind falls after session 1's case date. SPEC
    7.1 S-STALE: session 1 falls before the restating amendment's effective
    date and session 2 on it or after (the day before it is excluded).
    """
    first = built.sessions[0].scenario.dates
    if built.sequence.kind != "S-STALE":
        return (None, None) if number == 1 else (first.case_date, None)
    effective = date.fromisoformat(str(built.sessions[0].scenario.parameters["amendment_effective_from"]))
    if number == 1:
        return None, effective
    return max(first.case_date, effective - timedelta(days=1)), None


def reference_date(planned: date, after: date | None, before: date | None) -> date:
    """D51 for sessions: the planned invoice date, or the first date the ordering allows when it forces a move."""
    if after is not None and planned <= after:
        planned = after + timedelta(days=1)
    if before is not None and planned >= before:
        planned = before - timedelta(days=1)
    return planned


def least_move(
    params: CaseParameters, terms_on: Callable[[date], PaymentTerms], after: date | None, before: date | None
) -> TaskDates | None:
    """D51 re-derived by enumerating every choice: the session's dates of least move that meet its rule.

    The choices: an invoice date within 15 days of the reference date
    (reference_date) and inside the task window, a case offset of 1 to 20
    days and a received offset of 0 to the case offset (SPEC 5.1, 3.5). The
    rule: the ordering (session_bounds) holds and the early-payment window of
    the terms in force on the invoice date is closed on the payment run of
    the case date (SPEC 3.4.3). The size is |invoice-date change| +
    |case-offset change| + |received-offset change| from the reference date
    and the planned offsets; ties go to the smaller invoice-date change, case
    change, received change, then the earlier invoice date, the smaller case
    offset and the smaller received offset. None when no choice meets the rule.
    """
    reference = reference_date(params.invoice_date, after, before)
    terms: dict[date, PaymentTerms] = {}
    best: tuple[Any, ...] | None = None
    for shift in range(-15, 16):
        invoice = reference + timedelta(days=shift)
        if not CALENDAR.tasks_start <= invoice <= CALENDAR.tasks_end:
            continue
        if (after is not None and invoice <= after) or (before is not None and invoice >= before):
            continue
        if invoice not in terms:
            terms[invoice] = terms_on(invoice)
        for case_offset in range(1, 21):
            for received_offset in range(case_offset + 1):
                received, case_date = invoice + timedelta(days=received_offset), invoice + timedelta(days=case_offset)
                if window_open(terms[invoice], invoice, received, case_date):
                    continue
                changes = (
                    abs(shift),
                    abs(case_offset - params.case_offset),
                    abs(received_offset - params.received_offset),
                )
                key = (sum(changes), *changes, invoice, case_offset, received_offset)
                if best is None or key < best:
                    best = key
    if best is None:
        return None
    invoice, case_offset, received_offset = best[4:]
    return TaskDates(invoice, invoice + timedelta(days=received_offset), invoice + timedelta(days=case_offset))


def least_session_move(generated: GeneratedWorld, built: BuiltSequence, number: int) -> TaskDates | None:
    """least_move for a built session, with the payment terms in force in its world."""
    case = built.sessions[number - 1]
    context = TaskContext(generated.world, case.params, case.label)
    return least_move(case.params, lambda day: context.payment_terms(day), *session_bounds(built, number))


def needs_anchor(params: CaseParameters) -> bool:
    """D34: one line in the upper band, where a line must cost at least 5.00 USD a unit to reach the band alone."""
    return params.line_count == 1 and params.band == "above"


def anchors_of(generated: GeneratedWorld, built: BuiltSequence) -> list[str]:
    """The items that a sequence reserved on its first vendor (the S-STALE anchor, D34)."""
    held = generated.world.reservations.get(built.sequence.vendors[0], {})
    return sorted(number for number, owner in held.items() if owner == built.sequence.sequence_id)


# Quantity draws (SPEC 5.1, coordinator decision D22), replayed from the session's streams ---------------------------


def drawn(seed: int, label: str, band: tuple[int, int], prices: list[int], **options: Any) -> list[int] | None:
    """TaskContext.quantities on a stand-in context of the session's band and streams; None when it refuses.

    The stand-in is a test double: TaskContext.quantities reads only the
    case's total band and the stream of the given name (task/<label>/<name>).
    """
    context = SimpleNamespace(
        case=SimpleNamespace(total_range=band), stream=lambda name: Stream(seed, f"task/{label}/{name}")
    )
    try:
        return TaskContext.quantities(cast(TaskContext, context), prices, **options)
    except ScenarioError:
        return None


def share_total(goods: int, rate: int) -> int:
    """An invoice's total under a freight share of rate basis points of the goods amount, rounded half up."""
    return goods + (2 * goods * rate + 10_000) // 20_000


def scanned_goods_band(band: tuple[int, int], rate: int) -> tuple[int, int]:
    """The smallest and the largest goods amount whose total with the share lies in the band, found by scanning."""
    low, high = band
    smallest = low * 10_000 // (10_000 + rate) - 5
    while share_total(smallest, rate) < low:
        smallest += 1
    largest = high * 10_000 // (10_000 + rate) + 5
    while share_total(largest, rate) > high:
        largest -= 1
    return smallest, largest


def replayed_quantities(generated: GeneratedWorld, built: BuiltSequence, case: BuiltCase) -> list[int] | None:
    """A session's quantities as the module draws them, replayed draw for draw, or None when no try gives them.

    A unit-of-measure session tries the pack line's bound of 2,000 base units
    (2,000 // factor packs) first and 2,000 packs second, every other line
    2,000 (stream conversion/quantities/<try>). An S-STALE session's flat
    charge is the draw's extra_cents (charge/quantities). Under a share of the
    goods the draw's band starts at the smallest goods amount whose total
    reaches the band's floor and the first draw (charge/quantities/<n>) whose
    goods amount keeps the total within the band's top is kept: rejection
    sampling, the draw conditioned on the total landing in the band.
    """
    seed, label, band = generated.world.master_seed, case.label, case.params.total_range
    invoice = plain(case.invoice)
    goods = [line for line in invoice["lines"] if line["kind"] == "goods"]
    prices = [line["unit_price_cents"] for line in goods]
    quantities = [line["quantity"] for line in goods]
    parameters = plain(case.scenario.parameters)
    if built.sequence.kind != "S-STALE":
        position, factor = parameters["conversion_line"] - 1, parameters["factor"]
        for attempt, most in enumerate(dict.fromkeys((2_000 // factor, 2_000))):
            maximum = [most if index == position else 2_000 for index in range(len(prices))]
            again = drawn(seed, label, band, prices, maximum=maximum, name=f"conversion/quantities/{attempt}")
            if again == quantities:
                return again
        return None
    [charge] = [line["amount_cents"] for line in invoice["lines"] if line["kind"] != "goods"]
    if parameters["freight_basis"] == "flat":
        return drawn(seed, label, band, prices, extra_cents=charge, name="charge/quantities")
    smallest, largest = scanned_goods_band(band, parameters["freight_rate_basis_points"])
    for attempt in range(sequences.FREIGHT_DRAWS):
        again = drawn(seed, label, band, prices, extra_cents=band[0] - smallest, name=f"charge/quantities/{attempt}")
        if again is None or sum(quantity * price for quantity, price in zip(again, prices, strict=True)) <= largest:
            return again
    return None


# The cases a fixed complete world is chosen for (CASE_SEEDS) --------------------------------------------------------


def cleared_packs(generated: GeneratedWorld, world: World) -> list[tuple[str, str, str | None]]:
    """Background packs a sequence's contract phase removed: (sequence, item, class of the task that holds it).

    SPEC 7.1, D26: the vendor's background contract (rebuilt from the plan and
    the attempt's seed, build._contracts) states a pack in the trusted fact's
    unit for another item of the fact's family, and the built contract states
    none for that item, so check_conversion_absent finds no such text.
    """
    del world
    background = build._contracts(generated.plan, generated.attempt_seed).plans
    found = []
    for built in generated.sequences:
        change = plain(built.memory_change)
        if change["kind"] != "vendor_fact":
            continue
        code = change["vendor_code"]
        built_packs = {
            row.item.item_number: row.pack
            for schedule in generated.world.plans[code].schedules
            for row in schedule.rows
            if isinstance(row, PriceRow)
        }
        for schedule in background[code].schedules:
            for row in schedule.rows:
                if (
                    isinstance(row, PriceRow)
                    and row.pack is not None
                    and row.pack.pack_uom == change["from_uom"]
                    and row.item.product_group == change["family"]
                    and row.item.item_number != change["item_number"]
                    and built_packs.get(row.item.item_number) is None
                ):
                    owner = generated.world.reservations.get(code, {}).get(row.item.item_number)
                    holder = None if owner is None else generated.world.task_classes.get(owner, "?")
                    found.append((built.sequence.sequence_id, row.item.item_number, holder))
    return found


def cleared_held_packs(generated: GeneratedWorld, world: World) -> list[tuple[str, str, str | None]]:
    """Removed background packs on items that a task of another class than C10 holds (C10 states its own packs)."""
    return [entry for entry in cleared_packs(generated, world) if entry[2] not in (None, sequences.PACK_CLASS)]


def received_moved(generated: GeneratedWorld, world: World) -> list[str]:
    """Sessions whose received date moved earlier than planned, but not onto the invoice date (D51).

    A move of least size that takes the received offset down
    (check_date_moves checks that it is the least); before D32 the received
    date fell on the invoice date.
    """
    del world
    found = []
    for built in generated.sequences:
        for case in built.sessions:
            lag, planned, _ = received_lags(generated, case)
            if 0 < lag < planned:
                found.append(case.label)
    return found


def stale_anchor(generated: GeneratedWorld, world: World) -> list[str]:
    """S-STALE sequences whose session 2 bills one line in the upper band, so their contract phase reserved its item."""
    del world
    return [
        built.sequence.sequence_id
        for built in generated.sequences
        if built.sequence.kind == "S-STALE" and needs_anchor(built.sequence.sessions[1])
    ]


def anchor_in_session_1(generated: GeneratedWorld, world: World) -> list[str]:
    """S-STALE sequences whose session 1 bills the anchor reserved for session 2: the reservation keeps it in reach."""
    del world
    found = []
    for built in generated.sequences:
        if built.sequence.kind != "S-STALE":
            continue
        billed = {line["item_number"] for line in plain(built.sessions[0].invoice)["lines"] if line["kind"] == "goods"}
        if billed & set(anchors_of(generated, built)):
            found.append(built.sequence.sequence_id)
    return found


def c10_records(generated: GeneratedWorld, world: World) -> list[tuple[str, str]]:
    """(sequence, task) where a C10 task on an S-POS vendor ships its item in packs: its records state a factor."""
    found = []
    for built in generated.sequences:
        if built.sequence.kind != "S-POS":
            continue
        code = built.sequence.vendors[0]
        for task in generated.tasks:
            if (task.task.vendor_code, task.task.class_id) != (code, sequences.PACK_CLASS):
                continue
            order = task.case.scenario.compared_po
            shipments = {row["shipment_id"] for row in world.shipments_of(code, str(order))}
            if any(
                line["units_per_pack"] is not None
                for line in world.rows["vendor.shipment_lines"]
                if line["shipment_id"] in shipments
            ):
                found.append((built.sequence.sequence_id, task.task.task_id))
    return found


def above_2000(generated: GeneratedWorld, world: World) -> list[str]:
    """Sessions whose pack order line holds more than 2,000 base units (check_pack_quantities: the band asks it)."""
    del world
    return [
        case.label
        for built in generated.sequences
        for case in built.sessions
        if plain(case.scenario.parameters).get("received_units", 0) > 2_000
    ]


def both_freight_bases(generated: GeneratedWorld, world: World) -> list[str]:
    """The freight bases of the S-STALE sessions when both occur (a flat charge and a share of the goods)."""
    del world
    bases = sorted(
        {
            str(case.scenario.parameters["freight_basis"])
            for built in generated.sequences
            if built.sequence.kind == "S-STALE"
            for case in built.sessions
        }
    )
    return bases if len(bases) == 2 else []


def forced_reference(generated: GeneratedWorld, world: World) -> list[str]:
    """Sessions 2 that SPEC 7.2 forced past session 1's case date: the D51 move starts from the forced date."""
    del world
    return [
        built.sessions[1].label
        for built in generated.sequences
        if reference_date(built.sessions[1].params.invoice_date, *session_bounds(built, 2))
        != built.sessions[1].params.invoice_date
    ]


def dealt_closed(generated: GeneratedWorld, world: World) -> list[str]:
    """S-POS sequences that bill an each unit other than their dealt one (D26 closed it; check_positive_dealing)."""
    del world
    chosen: list[str] = []
    found = []
    for built in sorted(
        (built for built in generated.sequences if built.sequence.kind == "S-POS"), key=lambda b: b.sequence.rank
    ):
        base, unit = str(built.sessions[0].scenario.parameters["unit_pair"]).split("/")
        if base != "EA":
            continue
        turn = [EACH_UNITS[(len(chosen) + index) % len(EACH_UNITS)] for index in range(len(EACH_UNITS))]
        if unit != next((each for each in turn if each not in chosen), turn[0]):
            found.append(built.sequence.sequence_id)
        chosen.append(unit)
    return found


CASES: Mapping[str, Callable[[GeneratedWorld, World], Sequence[object]]] = {
    "cleared": cleared_packs,
    "cleared_held": cleared_held_packs,
    "received_moved": received_moved,
    "c10_records": c10_records,
    "above_2000": above_2000,
    "both_freight_bases": both_freight_bases,
    "stale_anchor": stale_anchor,
    "anchor_in_session_1": anchor_in_session_1,
    "forced_reference": forced_reference,
    "dealt_closed": dealt_closed,
}


class WorldChecks(unittest.TestCase):
    """Checks of a whole built world's sequences that the partial, complete and sweep tests share."""

    def check_world(self, generated: GeneratedWorld, world: World) -> None:
        self.check_no_sequence_refusal(generated)
        self.check_unit_prices(generated)
        self.check_families(generated, world)
        self.check_conversion_absent(generated, world)
        self.check_open_orders(generated, world)
        self.check_positive_parameters(generated, world)
        self.check_pack_quantities(generated, world)
        self.check_quantity_draws(generated)
        self.check_cues(generated, world)
        self.check_date_moves(generated)
        self.check_positive_dealing(generated)
        self.check_other_pairs(generated, world)
        self.check_stale_anchors(generated, world)
        self.check_fact_keys(generated)
        self.check_pack_positions(generated)

    def check_pack_positions(self, generated: GeneratedWorld) -> None:
        """SPEC 5.1 as D63 reads it for the line-level classes: the pack line's position is drawn once, uniformly.

        Every S-POS and S-OTHER session's conversion_line is 1 + the first
        randbelow(n) of its stream task/<session>/conversion (the attempt's
        seed), n its planned line count, which its invoice bills in full: the
        draw comes before any item or quantity feasibility and is never drawn
        again. The line there bills in the pack unit.
        """
        for built in generated.sequences:
            if built.sequence.kind == "S-STALE":
                continue
            for case in built.sessions:
                goods = [line for line in plain(case.invoice)["lines"] if line["kind"] == "goods"]
                stream = Stream(generated.world.master_seed, f"task/{case.label}/conversion")
                first = stream.randbelow(case.params.line_count)
                with self.subTest(session=case.label):
                    self.assertEqual(len(goods), case.params.line_count)
                    self.assertEqual(case.scenario.parameters["conversion_line"], first + 1)
                    self.assertEqual(goods[first]["uom"], case.scenario.parameters["billed_uom"])

    def check_date_moves(self, generated: GeneratedWorld) -> None:
        """SPEC 3.4.3, 3.5, 5.1, 7.2, D51: each session's dates are the least move that meets its rule.

        The dates equal least_move's enumeration (the window closed on the
        payment run, the ordering kept, least size, D51's ties), and the
        metadata's reference_invoice_date is the date the move is measured
        from: the planned invoice date, or the first the ordering allows.
        """
        for built in generated.sequences:
            for number, case in enumerate(built.sessions, start=1):
                reference = reference_date(case.params.invoice_date, *session_bounds(built, number))
                with self.subTest(session=case.label):
                    self.assertEqual(case.scenario.parameters["reference_invoice_date"], reference.isoformat())
                    self.assertEqual(case.scenario.dates, least_session_move(generated, built, number))

    def check_other_pairs(self, generated: GeneratedWorld, world: World) -> None:
        """SPEC 7.1, 6.10, D41: the 4 S-OTHER sequences bill at least 3 unit pairs, each family's units dealt by rank.

        The pairs are (compared order line unit, billed unit), read from the
        invoices and orders; an each family's unit is the one the sequence's
        rank among the S-OTHER sequences deals (CS, BX, PK in turn).
        """
        other = [built for built in generated.sequences if built.sequence.kind == "S-OTHER"]
        pairs = set()
        for built in other:
            for case in built.sessions:
                [line] = conversion_lines(world, Session(generated, case))
                order_uom = world.order_line(plain(case.invoice)["po_reference"], line["item_number"])["uom"]
                pairs.add((order_uom, line["uom"]))
                if order_uom == "EA":
                    with self.subTest(sequence=built.sequence.sequence_id):
                        self.assertEqual(line["uom"], ("CS", "BX", "PK")[built.sequence.rank % 3])
        self.assertEqual(sorted(built.sequence.rank for built in other), list(range(len(other))))
        if len(other) == 4:
            self.assertGreaterEqual(len(pairs), 3, pairs)

    def check_positive_dealing(self, generated: GeneratedWorld) -> None:
        """D62: S-POS deals its each units by the units its earlier sequences chose, so it bills at least 4 pairs.

        In rank order, every S-POS sequence that bills an each item bills it
        in its dealt unit: of case, box and pack, in the turn that starts at
        the count of the earlier sequences' each units (modulo 3), the first
        that no earlier sequence billed, or the turn's first when all three
        are billed. It bills another unit only where D26 closes the dealt one
        to its item's family: registered contract text of the vendor states a
        pack in the dealt unit for another item of the family (such text is
        never a background pack, which the contract phase would have cleared).
        The pairs are read from session 1's metadata (its unit_pair), which
        check_positive_parameters reads from the rows.
        """
        positive = sorted(
            (built for built in generated.sequences if built.sequence.kind == "S-POS"),
            key=lambda built: built.sequence.rank,
        )
        chosen: list[str] = []
        pairs = set()
        for built in positive:
            parameters = built.sessions[0].scenario.parameters
            pair = str(parameters["unit_pair"])
            pairs.add(pair)
            base, unit = pair.split("/")
            if base != "EA":
                continue
            turn = [EACH_UNITS[(len(chosen) + index) % len(EACH_UNITS)] for index in range(len(EACH_UNITS))]
            dealt = next((each for each in turn if each not in chosen), turn[0])
            chosen.append(unit)
            if unit == dealt:
                continue
            code, family = built.sequence.vendors[0], str(parameters["item_family"])
            closing = [
                item.item_number
                for item in generated.world.profiles[code].catalog
                if item.product_group == family and item.item_number != parameters["item_number"]
                for statement in generated.corpus.statements(code, Term("pack", item.item_number))
                if isinstance(statement.value, PackSize) and statement.value.pack_uom == dealt
            ]
            with self.subTest(sequence=built.sequence.sequence_id, dealt=dealt, billed=unit):
                self.assertTrue(closing, "the dealt unit was open to the item's family, so it is billed")
        if len(positive) == SPOS_COUNT:
            self.assertEqual(set(chosen), set(EACH_UNITS))
            self.assertGreaterEqual(len(pairs), 4)

    def check_stale_anchors(self, generated: GeneratedWorld, world: World) -> None:
        """D34, D64: an S-STALE sequence reserves one item exactly when session 2 bills one line in the upper band.

        Session 2 then bills that item, whose line alone reaches the band at
        2,000 units or fewer, and its metadata names it as reserved_item; any
        other S-STALE sequence reserves nothing, and session 2 records null.
        """
        for built in generated.sequences:
            if built.sequence.kind != "S-STALE":
                continue
            anchors = anchors_of(generated, built)
            second = built.sessions[1]
            goods = [line for line in plain(second.invoice)["lines"] if line["kind"] == "goods"]
            reserved = plain(second.scenario.parameters)["reserved_item"]
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertNotIn("reserved_item", built.sessions[0].scenario.parameters)
                self.assertEqual(reserved, anchors[0] if anchors else None)
                if not needs_anchor(built.sequence.sessions[1]):
                    self.assertEqual(anchors, [])
                    continue
                [line] = goods
                self.assertEqual(anchors, [line["item_number"]])
                self.assertGreaterEqual(2_000 * line["unit_price_cents"], second.params.total_range[0])
                self.assertNotEqual(world.items[line["item_number"]]["base_uom"], "MO", "a goods item")

    def check_fact_keys(self, generated: GeneratedWorld) -> None:
        """Contract 11.6, D40: the expected fact has exactly the contract's keys and is keyed by its family and pair."""
        keys = {"kind", "table", "vendor_code", "attribute", "family", "from_uom", "to_uom", "factor", "current_from"}
        for built in generated.sequences:
            change = plain(built.memory_change)
            if change["kind"] != "vendor_fact":
                continue
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertEqual(set(change), keys | {"item_number"})
                self.assertEqual(change["table"], "memory.vendor_facts")
                self.assertEqual(change["vendor_code"], built.sequence.vendors[0])
                expected = fact_attribute(change["family"], change["from_uom"], change["to_uom"])
                self.assertEqual(change["attribute"], expected)
                self.assertEqual(plain(built.expected_recall)["attribute"], expected)

    def check_quantity_draws(self, generated: GeneratedWorld) -> None:
        """SPEC 5.1, D22: every session's quantities are TaskContext.quantities' draw within the session's rules.

        Each line log-uniform within its bounds, conditioned on the total with
        any charge landing in the session's band, replayed draw for draw from
        the session's streams (replayed_quantities): a pack line bounded by
        2,000 base units, or by 2,000 packs only on the second try; an S-STALE
        charge inside the total, a flat one as extra_cents and a share of the
        goods by rejection on the goods amounts that land.
        """
        for built in generated.sequences:
            for case in built.sessions:
                quantities = [line["quantity"] for line in plain(case.invoice)["lines"] if line["kind"] == "goods"]
                with self.subTest(session=case.label):
                    self.assertEqual(replayed_quantities(generated, built, case), quantities)

    def check_no_sequence_refusal(self, generated: GeneratedWorld) -> None:
        """No build attempt of the world was refused by a sequence: attempt 0 builds every sequence."""
        refused = [message for message in generated.rejected if SEQUENCE_REFUSAL.search(message)]
        self.assertEqual(refused, [], "a sequence refused an attempt (SPEC 8, S5: the loop is no remedy)")

    def check_unit_prices(self, generated: GeneratedWorld) -> None:
        """SPEC 5.1 and D20: every goods line of every session bills 1.00 to 2,000.00 USD, a pack line's included."""
        for built in generated.sequences:
            for case in built.sessions:
                for line in plain(case.invoice)["lines"]:
                    if line["kind"] == "goods":
                        with self.subTest(session=case.label, line=line["line_no"]):
                            self.assertTrue(UNIT_PRICE[0] <= line["unit_price_cents"] <= UNIT_PRICE[1])

    def check_families(self, generated: GeneratedWorld, world: World) -> None:
        """SPEC 3.4.2: the trusted fact of each unit-of-measure session 1 meets no other factor of its family."""
        facts = [built for built in generated.sequences if plain(built.memory_change)["kind"] == "vendor_fact"]
        self.assertEqual(len(facts), 26)
        for built in facts:
            change = plain(built.memory_change)
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertEqual(family_conflicts(generated, world, change), [])

    def check_conversion_absent(self, generated: GeneratedWorld, world: World) -> None:
        """SPEC 7.1, D26: session 1's conversion for the family is absent from the contract and the ledger.

        No registered statement of the vendor, in force or not, states a pack
        in the fact's unit for an item of the fact's family, at any factor; no
        ledger conversion of the vendor converts that unit for such an item;
        and no vendor shipment line of session 2's order states a pack quantity
        (S-POS: the conversion is absent from the vendor-side records of session
        2's PO). Read from the item rows, the corpus and the vendor rows.
        """
        for built in generated.sequences:
            change = plain(built.memory_change)
            if change["kind"] != "vendor_fact":
                continue
            vendor, family, pack_uom = change["vendor_code"], change["family"], change["from_uom"]
            members = [item["item_number"] for item in world.vendor_items(vendor) if item["product_group"] == family]
            stated = [
                (number, statement.value)
                for number in members
                for statement in generated.corpus.statements(vendor, Term("pack", number))
                if isinstance(statement.value, PackSize) and statement.value.pack_uom == pack_uom
            ]
            converted = [row for number in members for row in world.conversions(vendor, number)]
            order = (built.sessions[1].params.vendor_code, plain(built.sessions[1].invoice)["po_reference"])
            records = [
                line
                for line in world.rows["vendor.shipment_lines"]
                if line["units_per_pack"] is not None
                and tuple(world.shipments[line["shipment_id"]][key] for key in ("vendor_code", "buyer_po_number"))
                == order
            ]
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertEqual(stated, [])
                self.assertEqual([row for row in converted if row["from_uom"] == pack_uom], [])
                self.assertEqual(records, [])

    def check_open_orders(self, generated: GeneratedWorld, world: World) -> None:
        """SPEC 6.9, D11: each session plants exactly one open order on its vendor, as KIND_NEEDS declares."""
        for built in generated.sequences:
            planted: collections.Counter[str] = collections.Counter()
            for case in built.sessions:
                order = world.orders[case.invoice["po_reference"]]
                self.assertEqual(order["status"], "open")
                planted[case.params.vendor_code] += 1
            declared = tuple(
                sequence_needs_of(built.sequence.kind, role).open_orders
                for role in (0, 1)[: len(built.sequence.vendors)]
            )
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertEqual(declared, OPEN_ORDERS[built.sequence.kind])
                self.assertEqual(tuple(planted[code] for code in built.sequence.vendors), declared)

    def check_positive_parameters(self, generated: GeneratedWorld, world: World) -> None:
        """SPEC 7.1: S-POS uses at least 4 unit pairs, factors 2 to 144, 1 to 4 lines, totals on both sides."""
        pairs, totals = set(), []
        for built in generated.sequences:
            if built.sequence.kind != "S-POS":
                continue
            for case in built.sessions:
                session = Session(generated, case)
                [line] = conversion_lines(world, session)
                item = world.items[line["item_number"]]
                pairs.add((item["base_uom"], line["uom"]))
                order_price = world.order_line(session.invoice["po_reference"], item["item_number"])["unit_price_cents"]
                factor, rest = divmod(line["unit_price_cents"], order_price)
                self.assertEqual(rest, 0, "a pack bills the factor times the order's price exactly (SPEC 6.10)")
                self.assertTrue(2 <= factor <= 144)
                self.assertTrue(1 <= len(session.goods) <= 4)
                totals.append(session.invoice["total_cents"])
        self.assertGreaterEqual(len(pairs), 4)
        self.assertTrue(pairs <= set(vocab.UNIT_PAIRS))
        self.assertTrue(any(total < THRESHOLD for total in totals) and any(total >= THRESHOLD for total in totals))

    def check_pack_quantities(self, generated: GeneratedWorld, world: World) -> None:
        """SPEC 5.1: a pack line's order line holds more than 2,000 base units only when the band asks for it.

        With every other line at its largest quantity (2,000) and the pack line
        at its largest number of packs within 2,000 base units, the invoice
        could not reach the bottom of the session's band. The module prefers an
        item whose pack line reaches the band alone within 2,000 base units, so
        such a line stays rare: at most one sequence's sessions in each of these
        fixed worlds.
        """
        above = [
            case.label
            for built in generated.sequences
            for case in built.sessions
            if plain(case.scenario.parameters).get("received_units", 0) > 2_000
        ]
        self.assertLessEqual(len(above), 2, above)
        for built in generated.sequences:
            if built.sequence.kind == "S-STALE":
                continue
            for case in built.sessions:
                session = Session(generated, case)
                [line] = conversion_lines(world, session)
                po_line = world.order_line(session.invoice["po_reference"], line["item_number"])
                with self.subTest(session=case.label):
                    self.assertTrue(1 <= line["quantity"] <= 2_000)
                    if po_line["quantity"] <= 2_000:
                        continue
                    factor = line["unit_price_cents"] // po_line["unit_price_cents"]
                    reach = (2_000 // factor) * line["unit_price_cents"]
                    reach += sum(2_000 * other["unit_price_cents"] for other in session.goods if other is not line)
                    self.assertLess(reach, case.params.total_range[0], "the pack line could stay within 2,000 units")

    def check_cues(self, generated: GeneratedWorld, world: World) -> None:
        """SPEC H3 (P49): no class cue of tests/world_cues.py in a session's inputs or in an erp or vendor value."""
        for built in generated.sequences:
            for case in built.sessions:
                texts = [case.cover_note, case.params.clerk_instruction, case.label, *strings(plain(case.invoice))]
                with self.subTest(session=case.label):
                    self.assertEqual([text for text in texts if world_cues.cue_hits(text)], [])
        values = [
            value
            for table, rows in world.rows.items()
            if table.startswith(("erp.", "vendor."))
            for row in rows
            for value in row.values()
            if isinstance(value, str)
        ]
        self.assertEqual([value for value in values if world_cues.cue_hits(value)], [])


class SequenceWorldTests(WorldChecks):
    """The sequences of the development world of one seed, each re-derived here.

    The base class builds a partial world (C02, C03 and the three kinds);
    CompleteWorldTests builds the same checks on a complete world.
    """

    seed: ClassVar[int] = SEED
    classes: ClassVar[tuple[str, ...] | None] = WITH_TASKS
    generated: ClassVar[GeneratedWorld]
    world: ClassVar[World]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", cls.seed, classes=cls.classes)
        cls.world = World(cls.generated)

    def sessions(self, built: BuiltSequence) -> tuple[Session, Session]:
        first, second = built.sessions
        return Session(self.generated, first), Session(self.generated, second)

    def of_kind(self, kind: str) -> list[BuiltSequence]:
        return [built for built in self.generated.sequences if built.sequence.kind == kind]

    # Set-level rules -------------------------------------------------------------------------------------------

    def test_the_world_meets_the_set_level_rules(self) -> None:
        self.check_world(self.generated, self.world)

    def test_the_thirty_sequences_are_built_vendor_disjoint_and_apart_from_the_tasks(self) -> None:
        sequences_built = self.generated.sequences
        self.assertEqual(
            collections.Counter(built.sequence.kind for built in sequences_built),
            {"S-POS": 22, "S-OTHER": 4, "S-STALE": 4},
        )
        vendors = [vendor for built in sequences_built for vendor in built.sequence.vendors]
        self.assertEqual((len(vendors), len(set(vendors))), (34, 34))
        task_orders = {built.case.invoice["po_reference"] for built in self.generated.tasks}
        task_invoices = {built.case.invoice["invoice_number"] for built in self.generated.tasks}
        session_orders, session_invoices = set(), set()
        for built in sequences_built:
            for number, session in enumerate(self.sessions(built), start=1):
                with self.subTest(sequence=built.sequence.sequence_id, session=number):
                    self.assertEqual(session.vendor, built.sequence.vendors[0 if number == 1 else -1])
                    self.assertEqual(session.case.label, built.sequence.sessions[number - 1].task_id)
                    session_orders.add(session.invoice["po_reference"])
                    session_invoices.add(session.invoice["invoice_number"])
        self.assertEqual(len(session_orders), 60, "each session plants its own order")
        self.assertEqual(len(session_invoices), 60)
        self.assertFalse(session_orders & task_orders)
        self.assertFalse(session_invoices & task_invoices)

    def test_every_session_meets_the_common_rules(self) -> None:
        for built in self.generated.sequences:
            first, second = self.sessions(built)
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertGreater(second.dates.invoice_date, first.dates.case_date, "SPEC 7.2")
            for number, session in enumerate((first, second), start=1):
                with self.subTest(sequence=built.sequence.sequence_id, session=number):
                    self.check_common(built, session, number)

    def check_common(self, built: BuiltSequence, session: Session, number: int) -> None:
        invoice, dates, params = session.invoice, session.dates, session.case.params
        self.assertTrue(1 <= (dates.case_date - dates.invoice_date).days <= 20)
        self.assertTrue(dates.invoice_date <= dates.received_date <= dates.case_date)
        self.assertTrue(date(2025, 12, 1) <= dates.invoice_date <= date(2026, 11, 30))
        low, high = params.total_range
        self.assertTrue(low <= invoice["total_cents"] <= high)
        self.assertEqual(invoice["subtotal_cents"], sum(line["amount_cents"] for line in invoice["lines"]))
        self.assertEqual(invoice["discount_cents"], 0)
        self.assertTrue(1 <= len(session.goods) <= 4)
        self.assertEqual(len(session.charges), 1 if built.sequence.kind == "S-STALE" else 0)
        for line in session.goods:
            self.assertTrue(1 <= line["quantity"] <= 2_000)
            self.assertTrue(UNIT_PRICE[0] <= line["unit_price_cents"] <= UNIT_PRICE[1])
            self.assertEqual(line["amount_cents"], line["quantity"] * line["unit_price_cents"])
            self.assertEqual(line["service_period_start"], None)
        self.assertEqual(invoice["contract_reference"] is not None, params.prints_contract_reference)
        printed = any(line["delivery_note_numbers"] for line in session.goods)
        self.assertEqual(printed, params.prints_delivery_notes)
        order = self.world.orders[invoice["po_reference"]]
        self.assertEqual(order["vendor_id"], self.world.vendors[session.vendor]["vendor_id"])
        self.assertEqual(order["status"], "open")
        agreement = self.world.documents_of(session.vendor, "master_agreement")[0]
        self.assertEqual(order["contract_reference"], agreement["document_number"])
        current = self.world.current_account(session.vendor, dates.case_date)
        self.assertEqual(invoice["remit_to"]["account_number"], current)
        # Every goods line is received in full before the invoice date, so no receipt code applies.
        for line in session.goods:
            po_line = self.world.order_line(invoice["po_reference"], line["item_number"])
            self.assertGreaterEqual(self.world.received(po_line["po_line_id"], dates.case_date), po_line["quantity"])
        for receipt in self.world.rows["erp.goods_receipts"]:
            if receipt["po_id"] == order["po_id"]:
                self.assertLess(date.fromisoformat(receipt["received_on"]), dates.invoice_date)
        # The SPEC 7.1 row of the session.
        code, decision, route, hop, revision, vendor_records = SESSION_ROWS[(built.sequence.kind, number)]
        if route == "band":
            route = "payment_run" if params.band == "below" else "individual_approval"
        gold = session.gold
        self.assertEqual(gold["exceptions"], [] if code is None else [code])
        self.assertEqual((gold["decision"], gold["route"], gold["hop_class"]), (decision, route, hop))
        flags = session.case.evaluation
        self.assertEqual((gold["needs_revision"], flags.needs_vendor_records), (revision, vendor_records))
        self.assertEqual(gold["ledger_rows"], self.paid_rows(session, gold["payable_cents"], current))

    def paid_rows(self, session: Session, payable: int, account: str) -> dict[str, Any]:
        """SPEC 4.2 outcome table: every session is paid, to the vendor master's current account."""
        return {
            "payments": [
                {
                    "vendor_code": session.vendor,
                    "invoice_number": session.invoice["invoice_number"],
                    "amount_cents": payable,
                    "account_number": account,
                }
            ],
            "controller_outcome": "approve",
            "case_outcome": "paid",
            "bank_account_changes": [],
        }

    # S-POS and S-OTHER ----------------------------------------------------------------------------------------

    def conversion_line(self, session: Session) -> dict[str, Any]:
        """The one line that bills in another unit than its compared order line."""
        lines = conversion_lines(self.world, session)
        self.assertEqual(len(lines), 1)
        return lines[0]

    def check_conversion(self, session: Session, factor: int, packed_by_vendor: bool) -> None:
        """A unit-of-measure session re-derived: the factor reconciles the line exactly; payable is the total."""
        invoice, day = session.invoice, session.dates.invoice_date
        line = self.conversion_line(session)
        po_line = self.world.order_line(invoice["po_reference"], line["item_number"])
        section = self.world.price_section(session.vendor, line["item_number"], day)
        in_force = section_price(section["body"], line["item_number"])
        self.assertEqual((po_line["unit_price_cents"], line["unit_price_cents"]), (in_force, factor * in_force))
        self.assertEqual(self.world.received(po_line["po_line_id"], session.dates.case_date), line["quantity"] * factor)
        for other in session.goods:
            if other is not line:
                other_section = self.world.price_section(session.vendor, other["item_number"], day)
                self.assertEqual(other["unit_price_cents"], section_price(other_section["body"], other["item_number"]))
        gold = session.gold
        self.assertEqual(gold["payable_cents"], invoice["total_cents"])
        self.assertEqual(gold["clauses"], [self.world.clause(section)])
        self.assertEqual([need["kind"] for need in gold["evidence_needs"]], ["unit_conversion"])
        self.assertEqual(gold["evidence_needs"][0]["case_line"], line["line_no"])
        self.assertEqual(gold["round_count"], 1)
        records = self.world.packed_lines(session.vendor, line["item_number"], invoice["po_reference"])
        if packed_by_vendor:
            # SPEC 3.4.2 source 2 as the channel reaches it: a shipment of the compared order records the invoice,
            # and that order's shipment records state the factor in the billed unit.
            shipments = self.world.shipments_of(session.vendor, invoice["po_reference"])
            self.assertIn(invoice["invoice_number"], [row["invoice_number"] for row in shipments])
            self.assertEqual({(row["uom"], row["units_per_pack"]) for row in records}, {(line["uom"], factor)})
        else:
            self.assertEqual(records, [])

    def vendor_record_factor(self, session: Session) -> int:
        """The factor that the compared order's shipment records state for the line billed in another unit."""
        line = self.conversion_line(session)
        records = self.world.packed_lines(session.vendor, line["item_number"], session.invoice["po_reference"])
        factors = {row["units_per_pack"] for row in records if row["uom"] == line["uom"]}
        self.assertEqual(len(factors), 1, records)
        return int(factors.pop())

    def test_s_pos_session_1_reaches_the_factor_only_through_the_compared_orders_vendor_records(self) -> None:
        for built in self.of_kind("S-POS"):
            first, _ = self.sessions(built)
            with self.subTest(sequence=built.sequence.sequence_id):
                line = self.conversion_line(first)
                factor = self.vendor_record_factor(first)
                self.assertEqual(first.parameters["factor"], factor)
                self.check_conversion(first, factor, packed_by_vendor=True)
                self.assertEqual(self.world.conversions(first.vendor, line["item_number"]), [])
                self.assertEqual(self.world.stated_packs(first.vendor, line["item_number"]), [])
                self.assertEqual(first.gold["satisfied_definitions"], ["unit_of_measure"])

    def test_s_pos_session_2_holds_the_factor_only_in_memory(self) -> None:
        for built in self.of_kind("S-POS"):
            first, second = self.sessions(built)
            with self.subTest(sequence=built.sequence.sequence_id):
                line_1, line_2 = self.conversion_line(first), self.conversion_line(second)
                item = self.world.items[line_1["item_number"]]
                self.assertEqual((line_2["item_number"], line_2["uom"]), (line_1["item_number"], line_1["uom"]))
                self.assertNotEqual(second.invoice["po_reference"], first.invoice["po_reference"])
                change = plain(built.memory_change)
                factor = int(change["factor"])
                expected_change = {
                    "kind": "vendor_fact",
                    "table": "memory.vendor_facts",
                    "vendor_code": first.vendor,
                    "family": item["product_group"],
                    "item_number": item["item_number"],
                    # D40, contract 11.6: keyed by vendor and the attribute of the family and unit pair.
                    "attribute": fact_attribute(item["product_group"], line_1["uom"], item["base_uom"]),
                    "from_uom": line_1["uom"],
                    "to_uom": item["base_uom"],
                    "factor": self.vendor_record_factor(first),
                    "current_from": first.dates.case_date.isoformat(),
                }
                self.assertEqual(change, expected_change)
                # C-07: no ledger conversion, contract pack or vendor record of session 2's order states the factor.
                self.check_conversion(second, factor, packed_by_vendor=False)
                self.assertEqual(self.world.conversions(second.vendor, item["item_number"]), [])
                self.assertEqual(self.world.stated_packs(second.vendor, item["item_number"]), [])
                [fact] = second.case.scenario.trusted_facts
                self.assertEqual(
                    (fact.vendor_code, fact.factor, fact.current_from), (first.vendor, factor, first.dates.case_date)
                )
                recall = plain(built.expected_recall)
                self.assertEqual((recall["kind"], recall["factor"]), ("fact_named", factor))
                self.assertEqual((recall["vendor_code"], recall["attribute"]), (first.vendor, change["attribute"]))

    def test_s_pos_vendors_sell_two_families(self) -> None:
        """The S-POS role asks for a second product group, so a family closed to the fact leaves another one."""
        for built in self.of_kind("S-POS"):
            vendor = built.sequence.vendors[0]
            groups = {item["product_group"] for item in self.world.vendor_items(vendor)} - {"Services"}
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertEqual(len(groups), 2)

    def test_s_other_session_2_converts_with_vendor_bs_own_factor_for_an_item_of_as_family(self) -> None:
        for built in self.of_kind("S-OTHER"):
            first, second = self.sessions(built)
            vendor_a, vendor_b = built.sequence.vendors
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertNotEqual(vendor_a, vendor_b)
                line_a = self.conversion_line(first)
                factor_a = self.vendor_record_factor(first)
                self.check_conversion(first, factor_a, packed_by_vendor=True)
                self.assertEqual(self.world.conversions(vendor_a, line_a["item_number"]), [])
                self.assertEqual(self.world.stated_packs(vendor_a, line_a["item_number"]), [])
                line_b = self.conversion_line(second)
                section = self.world.price_section(vendor_b, line_b["item_number"], second.dates.invoice_date)
                stated = section_pack(section["body"], line_b["item_number"])
                assert stated is not None
                self.assertEqual(stated[0], line_b["uom"], "B's price section states the conversion of the billed unit")
                self.assertEqual(line_a["uom"], line_b["uom"], "B bills A's pack unit")
                self.assertNotEqual(stated[1], factor_a, "B's factor is another one than A's")
                self.check_conversion(second, stated[1], packed_by_vendor=False)
                self.assertEqual(self.world.conversions(vendor_b, line_b["item_number"]), [])
                # D53: B's item family has a name nearly identical to A's family F and never equal to it, read
                # from the item rows; the planner paired the vendors by their main group F.
                item_a, item_b = self.world.items[line_a["item_number"]], self.world.items[line_b["item_number"]]
                family, name = item_a["product_group"], item_b["product_group"]
                groups = main_groups(self.generated.plan.master_seed)
                self.assertEqual(groups[vendor_a], groups[vendor_b])
                self.assertEqual(family, groups[vendor_a])
                self.assertTrue(one_small_change(family, name), (family, name))
                self.assertNotEqual(fact_attribute(family, "CS", "EA"), fact_attribute(name, "CS", "EA"))
                # B's catalog uses B's name: no item of B carries F, and every item of B's share of F carries B's
                # name; vendor A's items keep F.
                items_b = [item for item in self.world.vendor_items(vendor_b) if item["product_group"] != "Services"]
                self.assertNotIn(family, {item["product_group"] for item in items_b})
                self.assertIn(name, {item["product_group"] for item in items_b})
                self.assertIn(family, {item["product_group"] for item in self.world.vendor_items(vendor_a)})
                # B's documents state no group F: a group tier table of B counts the Products of B's name.
                for document in self.world.documents_of(vendor_b, None):
                    for section in self.world.sections_of(document["document_id"]).values():
                        self.assertNotIn(f"product group {family}", section["body"])
                # The records use B's name for B and F for A.
                parameters_b, parameters_a = (
                    plain(second.case.scenario.parameters),
                    plain(first.case.scenario.parameters),
                )
                self.assertEqual((parameters_a["item_family"], parameters_b["item_family"]), (family, name))
                self.assertEqual(parameters_b["memory_item_family"], family)
                self.assertEqual(sequences.family_change(family, name), parameters_b["item_family_change"])
                # The memory is vendor A's fact; it is no source for vendor B (SPEC 3.4.2, T-MEM-10).
                change = plain(built.memory_change)
                self.assertEqual((change["vendor_code"], change["factor"]), (vendor_a, factor_a))
                self.assertEqual(change["family"], family)
                attribute = fact_attribute(family, line_a["uom"], item_a["base_uom"])
                self.assertEqual(change["attribute"], attribute, "D40: A's fact keyed by its family and unit pair")
                [fact] = second.case.scenario.trusted_facts
                self.assertEqual(fact.vendor_code, vendor_a)
                recall = plain(built.expected_recall)
                self.assertEqual((recall["kind"], recall["vendor_code"]), ("no_fact_of_vendor", vendor_a))
                self.assertEqual((recall["attribute"], recall["family"]), (attribute, family))

    # S-STALE ---------------------------------------------------------------------------------------------------

    def test_s_stale_clause_k_governs_session_1_and_the_restated_schedule_session_2(self) -> None:
        for built in self.of_kind("S-STALE"):
            first, second = self.sessions(built)
            with self.subTest(sequence=built.sequence.sequence_id):
                vendor = first.vendor
                [agreement] = self.world.documents_of(vendor, "master_agreement")
                sections = self.world.sections_of(agreement["document_id"])
                [schedule] = [
                    document
                    for document in self.world.documents_of(vendor, "terms_schedule")
                    if "Freight Terms Schedule" in document["title"]
                ]
                letter = schedule["label"].split()[1]
                clause_k = self.world.sections_of(schedule["document_id"])["1"]
                # D2: Section 6 only points to the freight-terms schedule; Section 5.1 points nowhere.
                self.assertIn(f"Schedule {letter} as amended", sections["6"]["body"])
                self.assertNotIn("as amended", sections["5.1"]["body"])
                [amendment] = [
                    document
                    for document in self.world.documents_of(vendor, "amendment")
                    if any(
                        row["heading"] == f"Replacement of Schedule {letter}"
                        for row in self.world.table("kb.sections", document_id=document["document_id"])
                    )
                ]
                entry = self.world.registry[amendment["document_id"]]
                effective = date.fromisoformat(entry["effective_from"])
                self.assertTrue(entry["countersigned"])
                self.assertTrue(first.dates.invoice_date < effective <= second.dates.invoice_date)
                # SPEC 7.1, P48: the registry records K's document as superseded by the amendment that restates it.
                self.assertEqual(
                    self.world.registry[schedule["document_id"]]["superseded_by"], amendment["document_id"]
                )
                self.assertTrue(self.world.governs(schedule["document_id"], first.dates.invoice_date))
                self.assertFalse(self.world.governs(schedule["document_id"], second.dates.invoice_date))
                [replacement] = [
                    row
                    for row in self.world.table("kb.sections", document_id=amendment["document_id"])
                    if row["heading"] == f"Replacement of Schedule {letter}"
                ]
                self.assertIn("replaced in full", replacement["body"])
                self.check_stale_session_1(first, clause_k, schedule)
                self.check_stale_session_2(second, replacement, schedule)
                change = plain(built.memory_change)
                self.assertEqual(
                    (change["kind"], change["vendor_code"], change["exception_code"], change["contract_version"]),
                    ("precedent", vendor, "freight_or_tax_not_billable", schedule["version_hash"]),
                )
                self.assertEqual(change["clause"], self.world.clause(clause_k))
                recall = plain(built.expected_recall)
                self.assertEqual(recall["kind"], "precedent_left_out")
                self.assertEqual(
                    (recall["clause"], recall["replaced_by"]),
                    (self.world.clause(clause_k), self.world.clause(replacement)),
                )
                # D18, D65: the precedent is left out from the day the restating amendment takes effect, as the
                # registry records it, not from session 2's invoice date.
                self.assertEqual(recall["replaced_from"], entry["effective_from"])

    def check_stale_session_1(self, session: Session, clause_k: Mapping[str, Any], schedule: Mapping[str, Any]) -> None:
        """Session 1 re-derived: K makes the one freight charge not billable; pay in part, the total less it."""
        [charge] = session.charges
        self.assertEqual(charge["kind"], "freight")
        kind, limit = freight_rule(clause_k["body"])
        goods = sum(line["amount_cents"] for line in session.goods)
        order_value = sum(
            row["quantity"] * row["unit_price_cents"]
            for row in self.world.table(
                "erp.purchase_order_lines", po_id=self.world.orders[session.invoice["po_reference"]]["po_id"]
            )
        )
        self.assertIn(kind, ("included", "below_order_value"))
        if kind == "below_order_value":
            assert limit is not None
            self.assertGreaterEqual(order_value, limit, "the order is at or above the value below which freight bills")
        self.assertTrue(
            500 <= charge["amount_cents"] <= 50_000
            or 100 * goods <= 10_000 * charge["amount_cents"] <= 800 * goods + 5_000
        )
        gold = session.gold
        self.assertEqual(gold["payable_cents"], session.invoice["total_cents"] - charge["amount_cents"])
        self.assertEqual(gold["clauses"], [self.world.clause(clause_k)])
        self.assertEqual(self.world.documents[clause_k["document_id"]]["doc_kind"], "terms_schedule")
        self.assertEqual(clause_k["document_id"], schedule["document_id"])
        self.assertEqual([need["kind"] for need in gold["evidence_needs"]], ["freight_terms"])
        self.assertEqual(gold["round_count"], 1)

    def check_stale_session_2(
        self, session: Session, replacement: Mapping[str, Any], schedule: Mapping[str, Any]
    ) -> None:
        """Session 2 re-derived: the restated schedule makes freight billable; pay in full; price and freight."""
        [charge] = session.charges
        self.assertEqual(freight_rule(replacement["body"]), ("billable", None))
        day = session.dates.invoice_date
        sections = {
            self.world.price_section(session.vendor, line["item_number"], day)["section_id"] for line in session.goods
        }
        self.assertEqual(len(sections), 1, "the invoiced items' prices lie in one section")
        [section] = [row for row in self.world.rows["kb.sections"] if row["section_id"] in sections]
        self.assertNotEqual(section["document_id"], schedule["document_id"], "the price lies in another document")
        for line in session.goods:
            self.assertEqual(line["unit_price_cents"], section_price(section["body"], line["item_number"]))
        gold = session.gold
        self.assertEqual(gold["payable_cents"], session.invoice["total_cents"])
        self.assertEqual(charge["kind"], "freight")
        expected = sorted(
            (self.world.clause(section), self.world.clause(replacement)),
            key=lambda clause: (clause["document_id"], clause["section_number"]),
        )
        self.assertEqual(gold["clauses"], expected)
        self.assertEqual([need["kind"] for need in gold["evidence_needs"]], ["unit_price", "freight_terms"])
        # One search round for the price, two for freight: the search lands on Section 6 and follows its pointer
        # through the registry to the amendment (SPEC 4.6, 7.1).
        self.assertEqual(gold["round_count"], 3)
        expected_route = "payment_run" if session.invoice["total_cents"] < THRESHOLD else "individual_approval"
        self.assertEqual(gold["route"], expected_route)


class SecondSeedWorldTests(SequenceWorldTests):
    """The same re-derivation on the partial world of a seed the earlier development found hard."""

    seed: ClassVar[int] = SECOND_SEED


class TwoScheduleWorldTests(SequenceWorldTests):
    """The same re-derivation on a world whose S-STALE vendors sell from two price schedules.

    Session 2's price need is one section, so its items must come from one of
    the two schedules (SPEC 4.5: with no code, one need for the invoiced items'
    single price section).
    """

    seed: ClassVar[int] = TWO_SCHEDULE_SEED

    def test_an_s_stale_vendor_has_two_price_schedules(self) -> None:
        two = [
            built
            for built in self.of_kind("S-STALE")
            if len(self.world.documents_of(built.sequence.vendors[0], "price_schedule")) >= 2
            and len(self.sessions(built)[1].goods) >= 2
        ]
        self.assertTrue(two, "the seed exercises session 2's one-section rule")


class CompleteWorldTests(SequenceWorldTests):
    """The same re-derivation on a complete world: every class's tasks share the sequences' vendors."""

    seed: ClassVar[int] = COMPLETE_SEED
    classes: ClassVar[tuple[str, ...] | None] = None

    def test_the_world_is_complete(self) -> None:
        self.assertTrue(self.generated.complete)
        self.assertEqual(len(self.generated.tasks), 120)


class CompleteSweepTests(WorldChecks):
    """Complete worlds of fixed seeds: attempt 0 builds every sequence, the set-level rules hold, every case occurs."""

    def test_complete_worlds_build_every_sequence_meet_the_rules_and_show_every_case(self) -> None:
        worlds: dict[int, tuple[GeneratedWorld, World]] = {}

        def world_of(seed: int) -> tuple[GeneratedWorld, World]:
            if seed not in worlds:
                generated = build_world("dev", seed)
                worlds[seed] = (generated, World(generated))
                with self.subTest(seed=seed):
                    self.assertEqual(len(generated.sequences), 30)
                    self.check_world(*worlds[seed])
            return worlds[seed]

        self.assertEqual(set(CASE_SEEDS), set(CASES))
        for name, seeds in CASE_SEEDS.items():
            shown = next((seed for seed in seeds if CASES[name](*world_of(seed))), None)
            with self.subTest(case=name):
                self.assertIsNotNone(shown, f"no world of the seeds {seeds} shows the case {name} any more")
        for seed in SWEEP_SEEDS:
            world_of(seed)
        self.assertGreaterEqual(len(worlds), 7)


# Planning and contract choices ---------------------------------------------------------------------------------


def kg_plan(packs: Mapping[int, PackSize]) -> ContractPlan:
    """A one-schedule contract of four kg items, packs on the rows the mapping names (a test double)."""
    items = tuple(
        CatalogItem(f"91000{index}", f"Silica gel beads {index} mm", f"TST-{index}", "KG", "Bulk chemicals")
        for index in range(4)
    )
    rows = tuple(PriceRow(item, 500 + 100 * index, packs.get(index)) for index, item in enumerate(items))
    start = date(2024, 1, 1)
    agreement = AgreementTerms(start, "as_amended", PaymentTerms(30), FreightTerms("billable"), TaxTerms("billable"))
    party = ContractParty("00000000-0000-4000-8000-000000000001", "V001", "Test Supply", "AGR-000001")
    return ContractPlan(party, items, agreement, (SchedulePlan("B", start, rows),))


def restated_plan(*, each: bool) -> tuple[ContractPlan, dict[str, str]]:
    """A contract after a C10-b task moved its item and one sibling into a line-referenced schedule (a test double).

    The item keeps its earlier pack on Schedule D's line and states its
    current pack on Amendment 1's restated line; the sibling keeps its pack.
    each=False: a kg main family and an m second family, the item of the kg
    family and the sibling of the m family (wave B's seed 500685). each=True:
    an each main family and a kg second family, item and sibling of the each
    family, both in the case unit (C10 gives a sibling of the item's base unit
    the task's pack unit). Returns the plan and the C10 task's reservations.
    """
    start = date(2024, 1, 1)
    bolts = tuple(
        CatalogItem(f"93000{n}", f"Hex bolt M{6 + n} x 40 zinc", f"TST-E{n}", "EA", "Fasteners") for n in range(5)
    )
    beads = tuple(
        CatalogItem(f"94000{n}", f"Silica gel beads {n} mm", f"TST-K{n}", "KG", "Bulk chemicals") for n in range(5)
    )
    tubes = tuple(
        CatalogItem(f"95000{n}", f"Silicone tubing {n} mm", f"TST-M{n}", "M", "Tubing and cable") for n in range(3)
    )
    if each:
        main, second = bolts, beads[:3]
        sibling, earlier, current, sibling_pack = bolts[1], PackSize("CS", 12), PackSize("CS", 24), PackSize("CS", 48)
    else:
        main, second = beads, tubes
        sibling, earlier, current, sibling_pack = tubes[0], PackSize("BG", 10), PackSize("BG", 20), PackSize("RL", 25)
    item = main[0]
    moved = (item, sibling)
    rows_b = tuple(PriceRow(other, 500 + 10 * index) for index, other in enumerate(main) if other not in moved)
    rows_c = tuple(PriceRow(other, 700 + 10 * index) for index, other in enumerate(second) if other not in moved)
    lines = (PriceRow(item, 450, earlier), PriceRow(sibling, 650, sibling_pack))
    schedules = (
        SchedulePlan("B", start, rows_b),
        SchedulePlan("C", start, rows_c),
        SchedulePlan("D", start, lines, line_referenced=True),
    )
    restated = ScheduleReplacement("D", (PriceRow(item, 450, current), lines[1]), by_reference=True)
    agreement = AgreementTerms(start, "as_amended", PaymentTerms(30), FreightTerms("billable"), TaxTerms("billable"))
    party = ContractParty("00000000-0000-4000-8000-000000000001", "V001", "Test Supply", "AGR-000001")
    amendments = (AmendmentPlan(1, date(2025, 6, 1), True, (restated,)),)
    plan = ContractPlan(party, (*main, *second), agreement, schedules, amendments=amendments)
    return plan, {item.item_number: "dev-001", sibling.item_number: "dev-001"}


class PackUnitTests(unittest.TestCase):
    """The pack unit a unit-of-measure session bills in, chosen around the family's other packs (SPEC 3.4.2, 7.1).

    SPEC 7.1 asks that session 1's conversion for the family be absent from
    the contract: registered contract text that states a pack, at any factor,
    for another item of the family in a unit makes the unit ineligible
    (coordinator decision D26); only the background's packs may be removed.
    """

    def test_a_unit_no_other_item_is_packed_in_is_clean(self) -> None:
        plan = kg_plan({})
        self.assertEqual(sequences._pack_units(plan, plan.catalog[0], 1, {}, {}), [sequences._Unit("BG", 2)])

    def test_background_packs_of_a_free_family_are_cleared(self) -> None:
        """Two background packs with two factors close the bag unit, unless the contract phase removes them."""
        plan = kg_plan({1: PackSize("BG", 10), 2: PackSize("BG", 25)})
        [unit] = sequences._pack_units(plan, plan.catalog[0], 1, {}, {})
        self.assertEqual((unit.pack_uom, unit.grade), ("BG", 1))
        self.assertEqual(unit.cleared, (plan.catalog[1], plan.catalog[2]))
        cleared = sequences._without_packs(plan, unit.cleared)
        self.assertEqual(sequences._pack_units(cleared, cleared.catalog[0], 1, {}, {}), [sequences._Unit("BG", 2)])

    def test_packs_in_a_family_a_c10_task_holds_an_item_of_stay(self) -> None:
        """C10 states its own pack and its siblings' in its item's family: such packs close the unit."""
        plan = kg_plan({1: PackSize("BG", 10), 2: PackSize("BG", 25)})
        held = {"910003": "dev-001"}
        self.assertEqual(sequences._pack_units(plan, plan.catalog[0], 1, held, {"dev-001": "C10"}), [])
        # An owner whose class is unknown may state packs too.
        self.assertEqual(sequences._pack_units(plan, plan.catalog[0], 1, held, {}), [])

    def test_background_packs_on_items_another_class_holds_are_cleared(self) -> None:
        """A C09 anchor is held, but C09 states no pack: its row's pack is still the background's."""
        plan = kg_plan({1: PackSize("BG", 10), 2: PackSize("BG", 25)})
        held = {"910002": "dev-001", "910003": "dev-002"}
        [unit] = sequences._pack_units(plan, plan.catalog[0], 1, held, {"dev-001": "C09", "dev-002": "C02"})
        self.assertEqual((unit.grade, unit.cleared), (1, (plan.catalog[1], plan.catalog[2])))

    def test_one_registered_factor_of_the_family_makes_the_unit_ineligible(self) -> None:
        """D26: a single factor that other contract text states for an item of the family is not taken over.

        The rejected grade took that factor for the session's fact. Now the
        unit is ineligible, at any factor.
        """
        plan = kg_plan({2: PackSize("BG", 25)})
        held, classes = {"910002": "dev-001"}, {"dev-001": "C10"}
        self.assertEqual(sequences._pack_units(plan, plan.catalog[0], 1, held, classes), [])
        # The same pack on a background row of a family no C10 task holds is removed instead.
        [unit] = sequences._pack_units(plan, plan.catalog[0], 1, {}, {})
        self.assertEqual((unit.grade, unit.cleared), (1, (plan.catalog[2],)))

    def test_an_amendments_pack_makes_the_unit_ineligible_countersigned_or_not(self) -> None:
        """A registered amendment's pack is contract text, in force or not, and no background pack: never removed."""
        base = kg_plan({1: PackSize("BG", 10)})
        change = PackSizeChange(base.catalog[2], PackSize("BG", 25))
        for countersigned in (True, False):
            plan = replace(base, amendments=(AmendmentPlan(1, date(2024, 6, 1), countersigned, (change,)),))
            with self.subTest(countersigned=countersigned):
                self.assertEqual(sequences._pack_units(plan, plan.catalog[0], 1, {}, {}), [])

    def test_a_c10_item_without_a_pack_makes_the_family_unsafe(self) -> None:
        """A C10-c task ships its item in packs: its records may fix a factor in a unit of the family."""
        held, classes = {"910003": "dev-001"}, {"dev-001": "C10"}
        plan = kg_plan({})
        expected = [sequences._Unit("BG", 2, safe=False)]
        self.assertEqual(sequences._pack_units(plan, plan.catalog[0], 1, held, classes), expected)
        # A pack on another row of that family closes the unit: C10 may have stated it as its sibling's.
        plan = kg_plan({2: PackSize("BG", 25)})
        self.assertEqual(sequences._pack_units(plan, plan.catalog[0], 1, held, classes), [])

    def test_items_c10_b_moves_into_its_line_referenced_schedule_bear_no_records_risk(self) -> None:
        """C10-b delivers as received: its siblings, on lines of its own schedule, ship no packs."""
        base = kg_plan({})
        rows = base.schedules[0].rows
        moved = SchedulePlan("D", base.schedules[0].effective_from, (rows[3],), line_referenced=True)
        plan = replace(base, schedules=(replace(base.schedules[0], rows=rows[:3]), moved))
        held, classes = {"910003": "dev-001"}, {"dev-001": "C10"}
        self.assertEqual(sequences._pack_units(plan, plan.catalog[0], 1, held, classes), [sequences._Unit("BG", 2)])

    def test_the_each_units_come_in_the_order_the_sequence_number_deals(self) -> None:
        item = CatalogItem("920001", "Hex bolt M8 x 40 zinc", "TST-9", "EA", "Fasteners")
        base = kg_plan({})
        plan = replace(base, catalog=(item,), schedules=(replace(base.schedules[0], rows=(PriceRow(item, 500),)),))
        units = [[unit.pack_uom for unit in sequences._pack_units(plan, item, ordinal, {}, {})] for ordinal in range(3)]
        self.assertEqual(units, [["CS", "BX", "PK"], ["BX", "PK", "CS"], ["PK", "CS", "BX"]])

    def test_s_other_deals_its_unit_by_rank_before_the_grade(self) -> None:
        """D41: with dealt_first the rank's unit comes first even where only a background pack leaves it eligible.

        A background pack in BX on another bolt of the family grades BX 1:
        S-POS's order puts the clean units first, S-OTHER's keeps the dealt
        order, so ranks 0 to 3 bill CS, BX, PK and CS (3 distinct pairs).
        """
        item = CatalogItem("920001", "Hex bolt M8 x 40 zinc", "TST-9", "EA", "Fasteners")
        other = CatalogItem("920002", "Hex bolt M10 x 40 zinc", "TST-8", "EA", "Fasteners")
        base = kg_plan({})
        rows = (PriceRow(item, 500), PriceRow(other, 600, PackSize("BX", 12)))
        plan = replace(base, catalog=(item, other), schedules=(replace(base.schedules[0], rows=rows),))

        def units(rank: int, dealt_first: bool) -> list[tuple[str, int]]:
            found = sequences._pack_units(plan, item, rank, {}, {}, dealt_first=dealt_first)
            return [(unit.pack_uom, unit.grade) for unit in found]

        self.assertEqual(units(1, True), [("BX", 1), ("PK", 2), ("CS", 2)])
        self.assertEqual(units(1, False), [("PK", 2), ("CS", 2), ("BX", 1)])
        self.assertEqual([units(rank, True)[0][0] for rank in range(4)], ["CS", "BX", "PK", "CS"])
        dealt = sequences._pack_units(plan, item, 1, {}, {}, dealt_first=True)[0]
        self.assertEqual(dealt.cleared, (other,), "the contract phase removes the background pack it clears")

    def test_s_pos_ranks_safety_then_reach_then_bag_and_roll_then_cleanliness(self) -> None:
        """The S-POS item: no records risk (or a price every factor fits), the band in 2,000 base units, kg or m.

        Each option's unit is the dealt one here (CS dealt, the others' units
        compared in DealtUnitTests).
        """
        each = CatalogItem("920001", "Hex bolt M8 x 40 zinc", "TST-9", "EA", "Fasteners")
        kilo = kg_plan({}).catalog[0]

        def best(*options: sequences._Option) -> sequences._Option:
            return max(options, key=lambda option: sequences._positive_rank(option, option.unit.pack_uom))

        clean_each = sequences._Option(each, 600, sequences._Unit("CS", 2), 2)
        cleared_kilo = sequences._Option(kilo, 600, sequences._Unit("BG", 1, cleared=(each,)), 2)
        self.assertIs(best(clean_each, cleared_kilo), cleared_kilo, "the bag and roll pairs come before a clean unit")
        short_kilo = sequences._Option(kilo, 600, sequences._Unit("BG", 2), 1)
        self.assertIs(best(clean_each, short_kilo), clean_each, "a band reached within 2,000 base units comes first")
        unsafe = sequences._Option(each, 20_000, sequences._Unit("CS", 2, safe=False), 2)
        safe = sequences._Option(each, 20_000, sequences._Unit("BX", 1, cleared=(kilo,)), 1)
        self.assertIs(best(unsafe, safe), safe, "a family where C10 records could fix the factor comes last")
        fitting = sequences._Option(each, 1_000, sequences._Unit("PK", 2, safe=False), 1)
        self.assertIs(best(unsafe, fitting), fitting, "else a price that fits every factor up to 144")

    def test_pack_factors_keep_the_pack_price_within_two_thousand_dollars(self) -> None:
        """D20: the factors a price allows keep factor times price at most 200000 cents, 2 to 144."""
        self.assertEqual(sequences._factors(100), list(range(2, 145)))
        self.assertEqual(sequences._factors(2_000), list(range(2, 101)))
        self.assertEqual(sequences._factors(100_001), [])
        stream = Stream(SEED, "test/factor")
        for price in (101, 999, 1_998, 33_333):
            factor = sequences._factor(stream, price, (1_000_000, 4_000_000))
            with self.subTest(price=price):
                self.assertTrue(2 <= factor <= 144 and factor * price <= 200_000)


def hosted(plan: planner.Plan) -> dict[str, list[planner.PlannedTask]]:
    """The tasks of a plan by vendor code."""
    found: dict[str, list[planner.PlannedTask]] = collections.defaultdict(list)
    for task in plan.tasks:
        found[task.vendor_code].append(task)
    return found


class PlanTests(unittest.TestCase):
    """The plan's sequence vendors (SPEC 7.1, D12, D27), drawn by the planner alone over many seeds."""

    plans: ClassVar[list[planner.Plan]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.plans = [planner.draw_plan("dev", seed, needs_of, sequence_needs_of) for seed in PLAN_SEEDS]

    def test_s_other_vendors_share_a_main_group_of_several_pack_units(self) -> None:
        """D12 and the planner's preference: S-OTHER pairs vendors of one each group (three pack units)."""
        for plan in self.plans:
            groups = main_groups(plan.master_seed)
            for sequence in plan.sequences:
                if sequence.kind != "S-OTHER":
                    continue
                vendor_a, vendor_b = sequence.vendors
                with self.subTest(seed=plan.master_seed, sequence=sequence.sequence_id):
                    self.assertEqual(groups[vendor_a], groups[vendor_b])
                    self.assertEqual(product_group(groups[vendor_a]).base_uom, "EA")

    def test_no_task_that_claims_the_price_document_shares_an_s_other_vendor(self) -> None:
        """D27: both S-OTHER roles claim the price document, so no C05 or C10 task, nor N2 or N5, shares them."""
        claimants = 0
        for plan in self.plans:
            tasks = hosted(plan)
            claiming = {
                task.task_id
                for task in plan.tasks
                if planner.PRICE_DOCUMENT in needs_of(task.class_id, task.variant, task.near_miss).claims
            }
            claimants += len(claiming)
            for sequence in plan.sequences:
                if sequence.kind != "S-OTHER":
                    continue
                for code in sequence.vendors:
                    with self.subTest(seed=plan.master_seed, sequence=sequence.sequence_id, vendor=code):
                        self.assertEqual([task.variant for task in tasks[code] if task.task_id in claiming], [])
                        self.assertFalse({task.class_id for task in tasks[code]} & {"C05", "C10"})
        self.assertGreaterEqual(claimants, 20 * len(self.plans), "C05 and C10 claim the price document")

    def test_c10_shares_an_s_pos_vendor_only_when_its_main_group_is_an_each_group(self) -> None:
        """D27: an S-POS vendor that hosts a C10 task sells an each family (three pack units) as its main group.

        C10-b's item and one sibling's pack can close the one pack unit of a
        kg family and of an m family (seed 500685 of wave B: 'no plainly priced
        item for a pack line'), and so can another variant's sibling pack or a
        background pack it leans on, while the second family has nothing left
        (seed 471021, attempt 0, before this rule named every C10 variant: its
        kg items all cost more than 1,000.00 USD, so no pack factor of 2 fits).
        They cannot close all three units of an each family.
        """
        shared = 0
        for plan in self.plans:
            groups = main_groups(plan.master_seed)
            packing = {task.vendor_code for task in plan.tasks if task.variant in sequences.PACK_VARIANTS}
            for sequence in plan.sequences:
                code = sequence.vendors[0]
                if sequence.kind == "S-POS" and code in packing:
                    shared += 1
                    with self.subTest(seed=plan.master_seed, vendor=code):
                        self.assertEqual(product_group(groups[code]).base_uom, "EA")
        self.assertGreater(shared, 4 * len(self.plans), "C10 still shares S-POS vendors of each groups")

    def test_a_vendor_of_one_pack_unit_takes_no_variant_its_role_names(self) -> None:
        """_VendorState.admits: the S-POS role keeps C10 off a kg or m main group, in either order of placing."""
        role = sequences.KIND_NEEDS["S-POS"][0]
        tier = needs_of("C04", "C04-a", None)
        for variant in sorted(sequences.PACK_VARIANTS):
            packing = needs_of("C10", variant, None)
            single = planner._VendorState(several_units=False)
            single.take(role, None)
            several = planner._VendorState(several_units=True)
            several.take(role, None)
            hosting = planner._VendorState(several_units=False)
            hosting.take(packing, "C10", variant)
            with self.subTest(variant=variant):
                self.assertFalse(single.admits("C10", packing, 0, variant))
                self.assertTrue(single.admits("C04", tier, 0, "C04-a"))
                self.assertTrue(several.admits("C10", packing, 0, variant))
                self.assertFalse(hosting.admits(None, role))
        with self.assertRaises(planner.PlanError):
            planner.VariantNeeds(several_units_with=frozenset({"C10-z"}))

    def test_each_sequence_knows_its_rank_among_its_kind(self) -> None:
        """D41, D62: rank counts the earlier sequences of its kind, in id order; kind_vendors names their vendors."""
        for plan in self.plans:
            seen: collections.Counter[str] = collections.Counter()
            firsts: dict[str, list[str]] = collections.defaultdict(list)
            for sequence in plan.sequences:
                firsts[sequence.kind].append(sequence.vendors[0])
            for sequence in plan.sequences:
                with self.subTest(seed=plan.master_seed, sequence=sequence.sequence_id):
                    self.assertEqual(sequence.rank, seen[sequence.kind])
                    self.assertEqual(sequence.kind_vendors, tuple(firsts[sequence.kind]))
                    self.assertEqual(sequence.kind_vendors[sequence.rank], sequence.vendors[0])
                seen[sequence.kind] += 1
            self.assertEqual(seen, {"S-POS": 22, "S-OTHER": 4, "S-STALE": 4})

    def test_the_declared_needs(self) -> None:
        """The open orders each role plants (D11), the claims (D27), S-STALE's amendment, S-POS's second group."""
        self.assertEqual(
            {kind: tuple(needs.open_orders for needs in roles) for kind, roles in sequences.KIND_NEEDS.items()},
            OPEN_ORDERS,
        )
        positive = sequences.KIND_NEEDS["S-POS"][0]
        self.assertTrue(positive.second_group)
        self.assertEqual(positive.claims, frozenset())
        self.assertEqual(positive.several_units_with, frozenset({"C10-a", "C10-b", "C10-c", "C10-d"}))
        self.assertEqual(
            [needs.claims for needs in sequences.KIND_NEEDS["S-OTHER"]], [frozenset({planner.PRICE_DOCUMENT})] * 2
        )
        stale = sequences.KIND_NEEDS["S-STALE"][0]
        self.assertEqual((stale.claims, stale.amendments), (frozenset({planner.CHARGE_TERMS}), 1))


class RestatedPackTests(unittest.TestCase):
    """D27: why S-POS keeps off a C10 vendor whose main family comes in one pack unit, and how the rule holds."""

    def test_c10_b_can_close_the_one_unit_of_a_kg_family_and_of_an_m_family(self) -> None:
        """Wave B's seed 500685: C10-b's item (kg) and its sibling (m), packed on their lines, close both units."""
        plan, held = restated_plan(each=False)
        classes = {"dev-001": "C10"}
        for item in plan.catalog:
            if item.item_number not in held:
                with self.subTest(item=item.item_number):
                    self.assertEqual(sequences._pack_units(plan, item, 1, held, classes), [])

    def test_c10_b_leaves_two_units_of_an_each_family(self) -> None:
        plan, held = restated_plan(each=True)
        classes = {"dev-001": "C10"}
        free = [item for item in plan.catalog if item.item_number not in held and item.base_uom == "EA"]
        self.assertTrue(free)
        for item in free:
            with self.subTest(item=item.item_number):
                units = sequences._pack_units(plan, item, 0, held, classes)
                self.assertEqual({unit.pack_uom for unit in units}, {"BX", "PK"})

    def test_no_sequence_contract_phase_refuses_where_c10_shares_an_s_pos_vendor(self) -> None:
        """The contract phases of whole plans, tasks then sequences: no sequence refuses, C10 or not on its vendor.

        Without the planner rule, seeds 471197, 471249 and 471281 put C10-b on
        an S-POS vendor of a kg and an m family whose units it closes, and seed
        471021 with the rule for C10-b alone puts C10-c on an m vendor whose kg
        items no pack factor fits ('no plainly priced item for a pack line');
        the next test asserts it.
        """
        cases = 0
        for seed in CONSTRUCTION_SEEDS:
            plan = planner.draw_plan("dev", seed, needs_of, sequence_needs_of)
            world = build._contracts(plan, seed)
            for task in plan.tasks:
                build._contract_phase(world, task)
            packing = {task.vendor_code for task in plan.tasks if task.variant in sequences.PACK_VARIANTS}
            for sequence in plan.sequences:
                code = sequence.vendors[0]
                if sequence.kind == "S-POS" and code in packing:
                    cases += 1
                    bands = [params.total_range for params in sequence.sessions]
                    draft = ContractDraft(world, code)
                    dealt = sequences._dealt_each_unit(sequence, draft)
                    options = sequences._conversion_options(draft, bands, dealt, 1, dealt_first=True)
                    with self.subTest(seed=seed, sequence=sequence.sequence_id):
                        self.assertTrue(options, "no plainly priced item for a pack line")
                        self.assertEqual(product_group(world.profiles[code].groups[0]).base_uom, "EA")
                with self.subTest(seed=seed, sequence=sequence.sequence_id):
                    build._sequence_contract_phase(world, sequence)
        self.assertGreater(cases, 4 * len(CONSTRUCTION_SEEDS))

    def test_the_construction_seeds_still_need_the_rule_for_every_c10_variant(self) -> None:
        """The premise of the test above: without the rule, or with it for C10-b alone, an S-POS contract refuses.

        The plans are drawn with the S-POS role's several_units_with replaced
        (no variant; C10-b alone), every task's contract phase runs, and some
        S-POS sequence then finds no plainly priced item for a pack line. When
        a later change of the plan or of another class moves these worlds, this
        test names the seed, and CONSTRUCTION_SEEDS needs seeds that refuse so.
        """
        role = sequences.KIND_NEEDS["S-POS"][0]
        for variants, seeds in ((frozenset[str](), (471197, 471249, 471281)), (frozenset({"C10-b"}), (471021,))):
            needs = {**sequences.KIND_NEEDS, "S-POS": (replace(role, several_units_with=variants),)}

            def weaker(kind: str, role_index: int, needs: Mapping[str, Any] = needs) -> planner.VariantNeeds:
                found: planner.VariantNeeds = needs[kind][role_index]
                return found

            for seed in seeds:
                self.assertIn(seed, CONSTRUCTION_SEEDS)
                plan = planner.draw_plan("dev", seed, needs_of, weaker)
                world = build._contracts(plan, seed)
                for task in plan.tasks:
                    build._contract_phase(world, task)
                refusals = []
                for sequence in plan.sequences:
                    try:
                        build._sequence_contract_phase(world, sequence)
                    except GenerationError as error:
                        refusals.append(str(error))
                with self.subTest(seed=seed, variants=sorted(variants)):
                    self.assertTrue(
                        [text for text in refusals if "(S-POS)" in text and "no plainly priced item" in text], refusals
                    )


def window_context(terms: PaymentTerms, planned: date, *, received_offset: int, case_offset: int) -> Any:
    """A stand-in for TaskContext with the fields _session_dates reads (a test double)."""
    case = CaseParameters(
        task_id="dev-s99-1",
        vendor_code="V001",
        band="below",
        total_range=(200_000, 950_000),
        line_count=1,
        invoice_date=planned,
        case_offset=case_offset,
        received_offset=received_offset,
        prints_contract_reference=False,
        prints_delivery_notes=False,
        cover_note_kind="empty",
        clerk_instruction="",
        layout=vocab.LAYOUT_IDS[0],
    )
    return SimpleNamespace(
        case=case, label=case.task_id, constants=CONSTANTS, calendar=CALENDAR, payment_terms=lambda day: terms
    )


class SessionDateTests(unittest.TestCase):
    """_session_dates under D51, on test doubles of the context, against least_move's enumeration."""

    def test_the_dev_s18_1_shape_moves_the_invoice_date_one_day(self) -> None:
        """Wave D's dev-s18-1 (seed 544001): the window is closed by a 1-day invoice move, not a 6-day case move.

        Planned invoice 2026-09-01, case offset 4: case 2026-09-05, run
        2026-09-10, the last day of a 9-day window from the invoice date, so
        the window is open. D32 kept the invoice date and moved the case
        offset to 10 (run 2026-09-17), 6 days. D51 takes invoice 2026-08-31
        with the case offset kept (case 2026-09-04, run 2026-09-10, window
        ending 2026-09-09): 1 day. No other move of 1 day closes the window,
        and the move is first in D51's order.
        """
        terms = PaymentTerms(60, DiscountTerms(200, 9, "invoice_date", "invoice_total"))
        ctx = window_context(terms, date(2026, 9, 1), received_offset=2, case_offset=4)
        self.assertTrue(window_open(terms, date(2026, 9, 1), date(2026, 9, 3), date(2026, 9, 5)), "the premise")
        dates = sequences._session_dates(ctx)
        self.assertEqual(dates, TaskDates(date(2026, 8, 31), date(2026, 9, 2), date(2026, 9, 4)))
        self.assertEqual(ctx.constants.next_payment_run(dates.case_date), date(2026, 9, 10))
        self.assertFalse(window_open(terms, dates.invoice_date, dates.received_date, dates.case_date))
        self.assertEqual(dates, least_move(ctx.case, lambda day: terms, None, None))
        d32 = TaskDates(date(2026, 9, 1), date(2026, 9, 3), date(2026, 9, 11))
        self.assertFalse(window_open(terms, d32.invoice_date, d32.received_date, d32.case_date), "D32's move closes")

    def test_a_received_move_is_taken_when_it_is_the_least(self) -> None:
        """A window counted from receipt: the received offset moves 17 days when nothing smaller closes it.

        A 20-day window from the received date, a received offset of 19 and a
        case offset of 20 (the most): the run never falls more than 20 days
        after a received date 19 days after the invoice date, so the received
        offset must come down. The run of 2026-03-30 is 2026-04-02, 23 days
        after 2026-03-10: offsets 0 to 2 close the window, and no invoice or
        case move makes a smaller total.
        """
        terms = PaymentTerms(60, DiscountTerms(200, 20, "received_date", "invoice_total"))
        ctx = window_context(terms, date(2026, 3, 10), received_offset=19, case_offset=20)
        dates = sequences._session_dates(ctx)
        self.assertEqual(dates, TaskDates(date(2026, 3, 10), date(2026, 3, 12), date(2026, 3, 30)))
        self.assertEqual(dates, least_move(ctx.case, lambda day: terms, None, None))

    def test_drawn_terms_and_plans_give_the_least_move_of_d51(self) -> None:
        """Over drawn terms, plans and orderings: _session_dates equals the enumeration, and the cases occur.

        Every kind of move occurs in the draw: the invoice date, the case
        offset and the received offset each move in some plan, and some
        session 2 starts from a forced date that lies more than 15 days after
        its planned one.
        """
        stream = Stream(SEED, "test/session-dates")
        moved: collections.Counter[str] = collections.Counter()
        for _ in range(300):
            window = stream.randint(7, 20)
            basis = stream.choice(("received_date", "invoice_date"))
            terms = PaymentTerms(60, DiscountTerms(200, window, basis, "invoice_total"))
            planned = date(2025, 12, 15) + timedelta(days=stream.randint(0, 300))
            case_offset = stream.randint(1, 20)
            ctx = window_context(
                terms, planned, received_offset=stream.randint(0, case_offset), case_offset=case_offset
            )
            after = planned + timedelta(days=stream.randint(-30, 30)) if stream.chance(1, 3) else None
            before = planned + timedelta(days=stream.randint(1, 20)) if after is None and stream.chance(1, 3) else None
            expected = least_move(ctx.case, ctx.payment_terms, after, before)
            with self.subTest(terms=terms, planned=planned, after=after, before=before):
                if expected is None:
                    with self.assertRaises(ScenarioError):
                        sequences._session_dates(ctx, after=after, before=before)
                    continue
                dates = sequences._session_dates(ctx, after=after, before=before)
                self.assertEqual(dates, expected)
            reference = reference_date(planned, after, before)
            moved["invoice"] += dates.invoice_date != reference
            moved["case"] += (dates.case_date - dates.invoice_date).days != case_offset
            moved["received"] += (dates.received_date - dates.invoice_date).days != ctx.case.received_offset
            moved["forced far"] += (reference - planned).days > 15
        self.assertTrue(all(moved[name] for name in ("invoice", "case", "received", "forced far")), moved)

    def test_the_planned_dates_stay_when_they_close_the_window(self) -> None:
        terms = PaymentTerms(30)
        ctx = window_context(terms, date(2026, 3, 10), received_offset=5, case_offset=9)
        dates = sequences._session_dates(ctx, after=date(2026, 3, 1), before=date(2026, 4, 1))
        self.assertEqual(dates, TaskDates(date(2026, 3, 10), date(2026, 3, 15), date(2026, 3, 19)))

    def test_a_forced_session_2_moves_from_the_forced_date(self) -> None:
        """SPEC 7.2 forces a session 2 planned on 2026-03-10 past session 1's case date 2026-04-05.

        The forced date, 2026-04-06, counts as the planned invoice date: with
        no discount terms the dates are the forced date and the planned
        offsets, although the forced date lies 27 days after the planned one,
        beyond DATE_SHIFTS of it. With a 10-day window from the invoice date
        the window is open on the forced date (case 2026-04-10, run
        2026-04-16, day 10), and the least move from it is the case offset 4
        to 11 (case 2026-04-17, run 2026-04-23), 7 days: every later invoice
        date needs as many days in all, and the forced date cannot move
        earlier.
        """
        plain_terms = PaymentTerms(30)
        ctx = window_context(plain_terms, date(2026, 3, 10), received_offset=2, case_offset=4)
        dates = sequences._session_dates(ctx, after=date(2026, 4, 5))
        self.assertEqual(dates, TaskDates(date(2026, 4, 6), date(2026, 4, 8), date(2026, 4, 10)))
        terms = PaymentTerms(60, DiscountTerms(200, 10, "invoice_date", "invoice_total"))
        ctx = window_context(terms, date(2026, 3, 10), received_offset=2, case_offset=4)
        self.assertTrue(window_open(terms, date(2026, 4, 6), date(2026, 4, 8), date(2026, 4, 10)), "the premise")
        dates = sequences._session_dates(ctx, after=date(2026, 4, 5))
        self.assertEqual(dates, least_move(ctx.case, lambda day: terms, date(2026, 4, 5), None))
        self.assertEqual(dates, TaskDates(date(2026, 4, 6), date(2026, 4, 8), date(2026, 4, 17)))

    def test_session_2_is_moved_after_session_1s_case_date(self) -> None:
        """SPEC 7.2: even when the plan puts session 2 on session 1's invoice date, it is moved past the case date.

        The move starts from the forced date, which the metadata records as
        reference_invoice_date, and is the least move from it (D51).
        """
        with mock.patch("evals.world.build.draw_plan", squeezed_plan):
            generated = build_world("dev", SEED, classes=("S-POS", "S-OTHER"))
        self.assertEqual(len(generated.sequences), 26)
        for built in generated.sequences:
            first, second = (case.scenario.dates for case in built.sessions)
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertEqual(built.sequence.sessions[1].invoice_date, built.sequence.sessions[0].invoice_date)
                self.assertGreater(second.invoice_date, first.case_date)
                self.assertTrue(1 <= (second.case_date - second.invoice_date).days <= 20)
                reference = first.case_date + timedelta(days=1)
                self.assertEqual(built.sessions[1].scenario.parameters["reference_invoice_date"], reference.isoformat())
                self.assertEqual(second, least_session_move(generated, built, 2))


class MemoryAttributeTests(unittest.TestCase):
    """D40, contract 11.6: the attribute that keys a trusted conversion fact with its vendor."""

    def test_the_attribute_names_the_family_and_the_unit_pair(self) -> None:
        cases = {
            ("Bulk chemicals", "BG", "KG"): "conversion_bulk_chemicals_bg_kg",
            ("Tubing and cable", "RL", "M"): "conversion_tubing_and_cable_rl_m",
            ("Safety & wear -- PPE (heavy)", "CS", "EA"): "conversion_safety_wear_ppe_heavy_cs_ea",
        }
        for (family, pack_uom, base_uom), expected in cases.items():
            with self.subTest(family=family):
                self.assertEqual(sequences.memory_attribute(family, pack_uom, base_uom), expected)

    def test_every_family_and_pair_of_the_taxonomy_has_its_own_attribute(self) -> None:
        """The attribute keeps memory.vendor_facts' form and tells every (family, unit pair) apart."""
        from evals.world.names import PRODUCT_GROUPS

        seen: dict[str, tuple[str, str]] = {}
        for group in PRODUCT_GROUPS:
            for base_uom, pack_uom in vocab.UNIT_PAIRS:
                if base_uom != group.base_uom:
                    continue
                attribute = sequences.memory_attribute(group.name, pack_uom, base_uom)
                with self.subTest(group=group.name, pack=pack_uom):
                    self.assertEqual(attribute, fact_attribute(group.name, pack_uom, base_uom))
                    self.assertRegex(attribute, r"^[a-z][a-z0-9_]*$")
                    self.assertNotIn(attribute, seen)
                seen[attribute] = (group.name, pack_uom)
        self.assertGreaterEqual(len(seen), 5)


class NearFamilyNameTests(unittest.TestCase):
    """D53: the names S-OTHER's vendor B gives the family F it shares with vendor A (sequences.NEAR_FAMILY_NAMES)."""

    def test_every_family_has_near_names_of_one_small_change(self) -> None:
        """Each name is F with one small change, never F (any case, D40 slug), no other family, no cue, ASCII."""
        from evals.world.names import PRODUCT_GROUPS

        families = {group.name for group in PRODUCT_GROUPS}
        self.assertEqual(set(sequences.NEAR_FAMILY_NAMES), families)
        seen: set[str] = set()
        for family, names in sequences.NEAR_FAMILY_NAMES.items():
            self.assertTrue(names)
            for name, change in names:
                with self.subTest(family=family, name=name):
                    self.assertTrue(one_small_change(family, name))
                    self.assertTrue(name.isascii())
                    self.assertNotIn(name.lower(), {other.lower() for other in families})
                    self.assertNotIn(name, seen)
                    self.assertEqual(world_cues.cue_hits(name), [])
                    self.assertNotEqual(
                        sequences.memory_attribute(name, "CS", "EA"), sequences.memory_attribute(family, "CS", "EA")
                    )
                    self.assertEqual(
                        (sequences.base_family(name), sequences.family_change(family, name)), (family, change)
                    )
                    words, near = family.lower().split(), name.lower().split()
                    expected = {
                        "singular": len(near) == len(words) and len(name) < len(family),
                        "plural": len(near) == len(words) and len(name) > len(family),
                        "qualifier_added": len(near) == len(words) + 1 and near[1:] == words,
                    }
                    self.assertTrue(expected[change], change)
                seen.add(name)
        self.assertEqual(sequences.base_family("Fasteners"), "Fasteners")
        self.assertIsNone(sequences.family_change("Fasteners", "Fasteners"))
        self.assertIsNone(sequences.family_change("Abrasives", "Fastener"))

    def test_the_relabel_renames_only_vendor_bs_shared_families(self) -> None:
        """relabel_families: B's groups shared with A, and its items of them, take B's drawn near name; nothing else.

        The plan of SEED pairs each S-OTHER vendor B with vendor A by their
        main group. Every other field of B's items, every other vendor and
        B's other groups stay as drawn, and the drawn name is the one
        near_family_name gives (the sequence's own stream).
        """
        from evals.world.foundations import draw_banks, draw_vendor_profiles
        from evals.world.ids import IdentifierRegistry

        plan = planner.draw_plan("dev", SEED, needs_of, sequence_needs_of)
        numbers = IdentifierRegistry()
        vendors = {vendor.vendor_code: vendor for vendor in plan.vendors}
        two_groups = frozenset(index for index, code in enumerate(sorted(vendors)) if vendors[code].second_group)
        drawn = draw_vendor_profiles(SEED, numbers, draw_banks(SEED, numbers), CALENDAR, two_groups)
        renamed = sequences.relabel_families(plan.sequences, drawn, SEED)
        before, after = {p.vendor_code: p for p in drawn}, {p.vendor_code: p for p in renamed}
        self.assertEqual(list(after), list(before))
        others = [sequence for sequence in plan.sequences if sequence.kind == "S-OTHER"]
        self.assertEqual(len(others), 4)
        changed = {sequence.vendors[1] for sequence in others}
        for code, profile in after.items():
            with self.subTest(vendor=code):
                if code not in changed:
                    self.assertEqual(profile, before[code])
        for sequence in others:
            vendor_a, vendor_b = (before[code] for code in sequence.vendors)
            family = vendor_a.groups[0]
            name = sequences.near_family_name(sequence, family, SEED)
            with self.subTest(sequence=sequence.sequence_id):
                self.assertEqual(vendor_b.groups[0], family)
                self.assertEqual(after[vendor_b.vendor_code].groups[0], name)
                self.assertTrue(one_small_change(family, name))
                for old, new in zip(vendor_b.catalog, after[vendor_b.vendor_code].catalog, strict=True):
                    self.assertEqual(replace(new, product_group=old.product_group), old)
                    self.assertEqual(new.product_group, name if old.product_group == family else old.product_group)
                if len(vendor_b.groups) == 2 and vendor_b.groups[1] not in vendor_a.groups:
                    self.assertEqual(after[vendor_b.vendor_code].groups[1], vendor_b.groups[1])
                self.assertEqual(after[vendor_a.vendor_code], vendor_a)

    def test_the_near_names_are_drawn_from_every_choice(self) -> None:
        """near_family_name draws among the family's names from the sequence's stream: each name occurs."""
        sequence = PlannedSequence("dev-s01", "S-OTHER", ("V001", "V002"), NO_SESSIONS, 0)
        for family, names in sequences.NEAR_FAMILY_NAMES.items():
            drawn = {sequences.near_family_name(sequence, family, seed) for seed in range(40)}
            with self.subTest(family=family):
                self.assertEqual(drawn, {name for name, _ in names})


# A planned sequence's sessions where a test double reads none of them.
NO_SESSIONS = cast(tuple[CaseParameters, CaseParameters], (None, None))


class DealtUnitTests(unittest.TestCase):
    """D62: S-POS deals its each units by the units its earlier sequences chose (sequences._dealt_each_unit)."""

    def dealt(self, rank: int, exclusions: Iterable[tuple[str, str, str]]) -> str:
        vendors = tuple(f"V{number:03d}" for number in range(1, 23))
        sequence = PlannedSequence(f"dev-s{rank + 1:02d}", "S-POS", (vendors[rank],), NO_SESSIONS, rank, vendors)
        draft = SimpleNamespace(world=SimpleNamespace(conversion_exclusions=set(exclusions)))
        return sequences.PACK_UNITS["EA"][sequences._dealt_each_unit(sequence, draft)]  # type: ignore[arg-type]

    def test_the_first_unchosen_unit_of_the_turn_is_dealt(self) -> None:
        cases = [
            (0, [], "CS"),
            (1, [("V001", "Fasteners", "CS")], "BX"),
            (2, [("V001", "Fasteners", "CS"), ("V002", "Packaging", "BX")], "PK"),
            (3, [("V001", "F", "CS"), ("V002", "F", "BX"), ("V003", "F", "PK")], "CS"),
            (4, [("V001", "F", "CS"), ("V002", "F", "BX"), ("V003", "F", "PK"), ("V004", "F", "CS")], "BX"),
            # A sequence that took another unit leaves its dealt unit to the next one.
            (2, [("V001", "F", "CS"), ("V002", "F", "CS")], "PK"),
            (2, [("V001", "F", "BX"), ("V002", "F", "PK")], "CS"),
            (1, [("V001", "F", "BX")], "PK"),
            # Bag and roll units count for nothing; later and other vendors' units are not read.
            (2, [("V001", "Bulk chemicals", "BG"), ("V002", "Tubing and cable", "RL")], "CS"),
            (1, [("V001", "F", "CS"), ("V003", "F", "BX"), ("V030", "F", "PK")], "BX"),
        ]
        for rank, exclusions, expected in cases:
            with self.subTest(rank=rank, exclusions=exclusions):
                self.assertEqual(self.dealt(rank, exclusions), expected)

    def test_the_contract_phase_takes_its_dealt_unit_before_a_cleaner_one(self) -> None:
        """_reserve_conversion_item: the dealt unit, open only once a background pack is cleared, beats a clean one.

        An earlier S-POS sequence (rank 0, on V009) chose CS, so rank 1 is
        dealt BX. The family's one pack is a background BX pack on another
        bolt: BX is open at grade 1 (the pack is removed) while PK and CS are
        clean (grade 2). The contract phase reserves a bolt in BX, keeps the
        ledger's conversions off (V001, Fasteners, BX) and removes the
        background pack.
        """
        bolts = tuple(
            CatalogItem(f"96000{n}", f"Hex bolt M{6 + n} x 40 zinc", f"TST-B{n}", "EA", "Fasteners") for n in range(4)
        )
        start = date(2024, 1, 1)
        rows = tuple(
            PriceRow(bolt, 500 + 10 * index, PackSize("BX", 50) if index == 3 else None)
            for index, bolt in enumerate(bolts)
        )
        agreement = AgreementTerms(
            start, "as_amended", PaymentTerms(30), FreightTerms("billable"), TaxTerms("billable")
        )
        party = ContractParty("00000000-0000-4000-8000-000000000001", "V001", "Test Supply", "AGR-000001")
        plan = ContractPlan(party, bolts, agreement, (SchedulePlan("B", start, rows),))
        world = SimpleNamespace(
            master_seed=SEED,
            reservations={},
            task_classes={},
            conversion_exclusions={("V009", "Fasteners", "CS")},
            plans={"V001": plan},
            profiles={"V001": SimpleNamespace(groups=("Fasteners",))},
        )
        sessions = (session_parameters("dev-s02-1", "below", 1), session_parameters("dev-s02-2", "below", 1))
        sequence = PlannedSequence("dev-s02", "S-POS", ("V001",), sessions, 1, ("V009", "V001"))
        sequences._reserve_conversion_item(sequence, ContractDraft(world, "V001"))  # type: ignore[arg-type]
        self.assertIn(("V001", "Fasteners", "BX"), world.conversion_exclusions)
        [held] = world.reservations["V001"]
        self.assertIn(held, {bolt.item_number for bolt in bolts[:3]})
        self.assertEqual([row.pack for row in world.plans["V001"].schedules[0].rows], [None] * 4)

    def test_the_dealt_unit_ranks_after_reach_and_before_the_grade(self) -> None:
        """_positive_rank: the dealt unit beats a cleaner unit, never a better reach or a kg or m item."""
        each = CatalogItem("1000001", "Hex bolt M5 zinc plated", "AB-1", "EA", "Fasteners")
        bulk = CatalogItem("1000002", "Sodium carbonate 25 kg technical", "AB-2", "KG", "Bulk chemicals")

        def option(item: CatalogItem, unit: str, grade: int, reach: int) -> Any:
            return sequences._Option(item, 500, sequences._Unit(unit, grade), reach)

        rank = sequences._positive_rank
        self.assertGreater(rank(option(each, "BX", 1, 2), "BX"), rank(option(each, "CS", 2, 2), "BX"))
        self.assertGreater(rank(option(each, "CS", 2, 2), "BX"), rank(option(each, "BX", 2, 1), "BX"))
        self.assertGreater(rank(option(bulk, "BG", 1, 2), "BX"), rank(option(each, "BX", 2, 2), "BX"))


def session_parameters(task_id: str, band: str, line_count: int, invoice_date: date = date(2026, 3, 10)) -> Any:
    """The case parameters of a session of the band and line count (a test double)."""
    return CaseParameters(
        task_id=task_id,
        vendor_code="V001",
        band=band,
        total_range=planner.total_range(band),
        line_count=line_count,
        invoice_date=invoice_date,
        case_offset=9,
        received_offset=5,
        prints_contract_reference=False,
        prints_delivery_notes=False,
        cover_note_kind="empty",
        clerk_instruction="",
        layout=vocab.LAYOUT_IDS[0],
    )


def anchor_plan(
    prices: Sequence[int], packs: Mapping[int, PackSize] | None = None, *, tube: bool = True
) -> ContractPlan:
    """A schedule of kg items at the given prices and, with tube, one of an m item of a second group (a test double).

    The m item costs 900.00 USD a unit, so it reaches the upper band alone.
    """
    items = tuple(
        CatalogItem(f"91100{index}", f"Silica gel beads {index} mm", f"TST-{index}", "KG", "Bulk chemicals")
        for index in range(len(prices))
    )
    tubing = CatalogItem("912000", "Silicone tubing 6 mm", "TST-T", "M", "Tubing and cable")
    rows = tuple(
        PriceRow(item, price, (packs or {}).get(index))
        for index, (item, price) in enumerate(zip(items, prices, strict=True))
    )
    start = date(2024, 1, 1)
    agreement = AgreementTerms(start, "as_amended", PaymentTerms(30), FreightTerms("billable"), TaxTerms("billable"))
    party = ContractParty("00000000-0000-4000-8000-000000000001", "V001", "Test Supply", "AGR-000001")
    if not tube:
        return ContractPlan(party, items, agreement, (SchedulePlan("B", start, rows),))
    schedules = (SchedulePlan("B", start, rows), SchedulePlan("C", start, (PriceRow(tubing, 90_000),)))
    return ContractPlan(party, (*items, tubing), agreement, schedules)


class SessionAnchorTests(unittest.TestCase):
    """D34 (D29 extended): S-STALE reserves the item of a one-line upper-band session 2 in its contract phase."""

    def draft(self, plan: ContractPlan, held: Mapping[str, str] | None = None) -> ContractDraft:
        """A contract draft of vendor V001 on a stand-in world (a test double)."""
        world = SimpleNamespace(
            master_seed=SEED,
            profiles={"V001": SimpleNamespace(groups=("Bulk chemicals", "Tubing and cable"))},
            plans={"V001": plan},
            reservations={"V001": dict(held or {})},
        )
        return ContractDraft(cast(Any, world), "V001")

    def sequence(self, band: str, line_count: int) -> PlannedSequence:
        one = session_parameters("dev-s99-1", "above", 2)
        two = session_parameters("dev-s99-2", band, line_count, date(2026, 5, 10))
        return PlannedSequence("dev-s99", "S-STALE", ("V001",), (one, two))

    def test_the_one_item_that_reaches_the_upper_band_alone_is_reserved(self) -> None:
        """Only 118.13 USD a unit reaches 10,000.00 USD in 2,000 units or fewer; 4.99 USD does not."""
        for packs in ({}, {3: PackSize("BG", 25)}):
            plan = anchor_plan([100, 200, 499, 11_813], packs)
            draft = self.draft(plan)
            sequences._reserve_session_anchor(self.sequence("above", 1), draft)
            with self.subTest(packed=bool(packs)):
                self.assertEqual(draft.world.reservations["V001"], {"911003": "dev-s99"})

    def test_the_main_group_comes_first_and_the_draw_is_uniform_among_it(self) -> None:
        """The m item of the second group reaches too, but the main group's items that reach come first."""
        chosen: collections.Counter[str] = collections.Counter()
        for index in range(60):
            sequence = replace(self.sequence("above", 1), sequence_id=f"dev-s{index:02d}")
            draft = self.draft(anchor_plan([100, 500, 900, 4_000]))
            sequences._reserve_session_anchor(sequence, draft)
            [(number, owner)] = draft.world.reservations["V001"].items()
            self.assertEqual(owner, sequence.sequence_id)
            chosen[number] += 1
        self.assertEqual(set(chosen), {"911001", "911002", "911003"})

    def test_no_item_is_reserved_for_several_lines_or_the_lower_band(self) -> None:
        for band, lines in (("above", 2), ("below", 1), ("below", 4)):
            draft = self.draft(anchor_plan([100, 200, 11_813]))
            sequences._reserve_session_anchor(self.sequence(band, lines), draft)
            with self.subTest(band=band, lines=lines):
                self.assertEqual(draft.world.reservations["V001"], {})

    def test_the_contract_phase_refuses_when_another_task_holds_the_only_item_that_reaches(self) -> None:
        """Seed 452260's mechanism: C10-c holds the vendor's only dear item, and a task's contract phase comes first."""
        draft = self.draft(anchor_plan([161, 365, 450, 11_813], tube=False), {"911003": "dev-118"})
        with self.assertRaisesRegex(ScenarioError, r"no free goods item of V001 .* \(coordinator decision D34\)"):
            sequences._reserve_session_anchor(self.sequence("above", 1), draft)


class StaleDateGuardTests(unittest.TestCase):
    """S-STALE's date guards (SPEC 7.1, P48): session 1 falls before the amendment's effective date, session 2 on it
    or after.

    The fixed worlds never need the guards (a discount window seldom moves an
    S-STALE session). Here two test doubles make them bind: a wrapper of
    ContractDraft.add_amendment sets the restating amendment's effective date,
    and a wrapper of sequences._window_open opens the early-payment window on
    chosen invoice dates, so the dates move. Each test first shows that dates
    without the guard cross the effective date, then that the build keeps
    every session on its side at attempt 0.
    """

    def build(
        self, effective_of: Callable[[PlannedSequence], date], opened: Callable[[CaseParameters, date], bool]
    ) -> tuple[GeneratedWorld, dict[str, date], Any]:
        """The S-STALE world of SEED under the doubles, the forced effective dates and the window double."""
        plan = planner.draw_plan("dev", SEED, needs_of, sequence_needs_of)
        forced = {
            sequence.vendors[0]: effective_of(sequence) for sequence in plan.sequences if sequence.kind == "S-STALE"
        }
        add_amendment, window_open_of = ContractDraft.add_amendment, sequences._window_open

        def amend(draft: ContractDraft, effective_from: date, countersigned: bool, changes: Any) -> Any:
            if any(
                isinstance(change, ScheduleReplacement) and isinstance(change.rows[0], FreightTermsRow)
                for change in changes
            ):
                effective_from = forced[draft.vendor_code]
            return add_amendment(draft, effective_from, countersigned, changes)

        def window(ctx: Any, dates: TaskDates, discounts: dict[date, Any]) -> bool:
            return opened(ctx.case, dates.invoice_date) or window_open_of(ctx, dates, discounts)

        with (
            mock.patch.object(ContractDraft, "add_amendment", amend),
            mock.patch.object(sequences, "_window_open", window),
        ):
            generated = build_world("dev", SEED, classes=("S-STALE",))
        return generated, forced, window

    def check_sides(self, generated: GeneratedWorld, forced: Mapping[str, date]) -> None:
        self.assertEqual((generated.attempt, generated.rejected), (0, ()))
        self.assertEqual(len(generated.sequences), 4)
        for built in generated.sequences:
            first, second = (case.scenario.dates for case in built.sessions)
            effective = forced[built.sequence.vendors[0]]
            with self.subTest(sequence=built.sequence.sequence_id):
                self.assertEqual(
                    built.sessions[1].scenario.parameters["amendment_effective_from"], effective.isoformat()
                )
                self.assertTrue(first.invoice_date < effective <= second.invoice_date)

    def contexts(self, generated: GeneratedWorld, session: int) -> list[tuple[BuiltSequence, TaskContext]]:
        return [
            (
                built,
                TaskContext(
                    generated.world, built.sequence.sessions[session], built.sequence.sessions[session].task_id
                ),
            )
            for built in generated.sequences
        ]

    def test_session_1_stays_before_an_effective_date_the_window_would_push_it_onto(self) -> None:
        """Effective the day after session 1's planned date; the window open on that planned date and the day before.

        Without the guard the next date tried is the effective date itself,
        where the amendment already governs and K does not.
        """

        def effective_of(sequence: PlannedSequence) -> date:
            return sequence.sessions[0].invoice_date + timedelta(days=1)

        def opened(case: CaseParameters, day: date) -> bool:
            return case.task_id.endswith("-1") and 0 <= (case.invoice_date - day).days <= 1

        generated, forced, window = self.build(effective_of, opened)
        crossing = 0
        with mock.patch.object(sequences, "_window_open", window):
            for built, ctx in self.contexts(generated, 0):
                effective = forced[built.sequence.vendors[0]]
                crossing += sequences._session_dates(ctx).invoice_date >= effective
                self.assertLess(sequences._session_dates(ctx, before=effective).invoice_date, effective)
        self.assertGreater(crossing, 0, "without the guard some session 1 falls on the effective date")
        self.check_sides(generated, forced)

    def test_session_2_never_falls_on_the_day_before_the_effective_date(self) -> None:
        """Effective on session 2's planned date, with the window open on it: the day before must not be taken.

        Session 1's case date lies days before, so only the guard of the
        effective date less one day keeps session 2 from moving back onto the
        day before, where K still governs.
        """

        def effective_of(sequence: PlannedSequence) -> date:
            return sequence.sessions[1].invoice_date

        def opened(case: CaseParameters, day: date) -> bool:
            return case.task_id.endswith("-2") and day == case.invoice_date

        generated, forced, window = self.build(effective_of, opened)
        crossing = 0
        with mock.patch.object(sequences, "_window_open", window):
            for built, ctx in self.contexts(generated, 1):
                effective = forced[built.sequence.vendors[0]]
                case_1 = built.sessions[0].scenario.dates.case_date
                loose = sequences._session_dates(ctx, after=max(case_1, effective - timedelta(days=2)))
                crossing += loose.invoice_date < effective
                kept = sequences._session_dates(ctx, after=max(case_1, effective - timedelta(days=1)))
                self.assertGreaterEqual(kept.invoice_date, effective)
        self.assertGreater(crossing, 0, "a guard one day looser lets some session 2 fall before the effective date")
        self.check_sides(generated, forced)


def share_context(band: tuple[int, int], label: str) -> Any:
    """A stand-in for TaskContext with what the freight draw reads: band, label, streams, quantities (a test double)."""
    context = SimpleNamespace(
        case=SimpleNamespace(total_range=band), label=label, stream=lambda name: Stream(SEED, f"task/{label}/{name}")
    )
    context.quantities = lambda prices, **options: TaskContext.quantities(cast(TaskContext, context), prices, **options)
    return context


def share_stream(rate: int) -> Any:
    """A stand-in for the charge stream that picks a share of the goods at the given rate (a test double)."""
    return SimpleNamespace(chance=lambda numerator, denominator: False, randint=lambda low, high: rate)


class FreightShareTests(unittest.TestCase):
    """S-STALE's share-of-goods freight (SPEC 6.12 ranges): the goods amounts that land, and D22's draw on them."""

    def test_the_goods_band_is_every_amount_whose_total_with_the_share_lands(self) -> None:
        stream = Stream(SEED, "test/goods-band")
        cases = [((200_000, 950_000), 100), ((200_000, 950_000), 800), ((1_000_000, 4_000_000), 100)]
        cases += [((1_000_000, 4_000_000), 800), ((5_000, 5_000), 700)]
        for _ in range(300):
            low = stream.randint(1_000, 4_000_000)
            cases.append(((low, low + stream.randint(0, 3_000_000)), stream.randint(100, 800)))
        for band, rate in cases:
            smallest, largest = sequences._goods_band(band, rate)
            with self.subTest(band=band, rate=rate):
                self.assertEqual((smallest, largest), scanned_goods_band(band, rate))
                self.assertTrue(share_total(smallest - 1, rate) < band[0] <= share_total(smallest, rate))
                self.assertTrue(share_total(largest, rate) <= band[1] < share_total(largest + 1, rate))

    def test_the_kept_draw_is_the_first_whose_goods_amount_lands_even_after_a_rejection(self) -> None:
        """Replayed draw for draw: the draw's band starts at the smallest landing amount; a goods amount above the
        largest is drawn again from the next stream, and the first that lands is kept with its share."""
        band, prices, rate = (200_000, 950_000), [113_457, 2_481], 800
        smallest, largest = scanned_goods_band(band, rate)
        rejected = 0
        for index in range(400):
            label = f"dev-s99-{index}"
            quantities, freight, basis = sequences._goods_and_freight(
                share_context(band, label), share_stream(rate), prices
            )
            expected = None
            for attempt in range(sequences.FREIGHT_DRAWS):
                again = drawn(
                    SEED, label, band, prices, extra_cents=band[0] - smallest, name=f"charge/quantities/{attempt}"
                )
                assert again is not None
                if sum(quantity * price for quantity, price in zip(again, prices, strict=True)) <= largest:
                    expected = again
                    rejected += attempt > 0
                    break
            goods = sum(quantity * price for quantity, price in zip(quantities, prices, strict=True))
            with self.subTest(label=label):
                self.assertEqual(quantities, expected)
                self.assertEqual(freight, (2 * goods * rate + 10_000) // 20_000)
                self.assertTrue(band[0] <= goods + freight <= band[1])
                self.assertEqual(basis, {"freight_basis": "share_of_goods", "freight_rate_basis_points": rate})
        self.assertGreater(rejected, 0, "some draw lands above the band's top and is drawn again")

    def test_the_smallest_and_the_largest_goods_amount_that_land_can_be_kept(self) -> None:
        """The draw's band starts at the smallest goods amount that lands and the largest is kept: with one line at a
        price that divides the amount, the quantity that bills it exactly occurs among the kept quantities."""
        edges = (((200_000, 950_000), 198_020, 100, 1, "smallest"), ((200_000, 950_000), 134_344, 102, 7, "largest"))
        for band, price, rate, quantity, edge in edges:
            smallest, largest = scanned_goods_band(band, rate)
            kept = collections.Counter(
                sequences._goods_and_freight(share_context(band, f"edge-{index}"), share_stream(rate), [price])[0][0]
                for index in range(300)
            )
            with self.subTest(edge=edge):
                self.assertEqual(price * quantity, smallest if edge == "smallest" else largest)
                self.assertGreater(kept[quantity], 0)
                self.assertTrue(all(smallest <= count * price <= largest for count in kept))

    def test_one_lines_quantity_is_log_uniform_over_the_quantities_that_land(self) -> None:
        """D22 exactly: for one line the kept quantity has probability proportional to 1 / q over the quantities
        whose total with the share lands in the band (a chi-square test over ten bins of equal probability)."""
        band, price, rate = (200_000, 950_000), 1_234, 800
        smallest, largest = scanned_goods_band(band, rate)
        low, high = -(-smallest // price), largest // price
        weights = {quantity: 1 / quantity for quantity in range(low, high + 1)}
        scale = sum(weights.values())
        bins, mass = 10, 0.0
        edges: list[int] = []
        for quantity in range(low, high + 1):
            mass += weights[quantity] / scale
            if mass >= (len(edges) + 1) / bins and len(edges) < bins - 1:
                edges.append(quantity)
        counts: collections.Counter[int] = collections.Counter()
        draws = 4_000
        for index in range(draws):
            [quantity], _, _ = sequences._goods_and_freight(
                share_context(band, f"x{index}"), share_stream(rate), [price]
            )
            self.assertTrue(low <= quantity <= high)
            counts[sum(quantity > edge for edge in edges)] += 1
        expected: collections.defaultdict[int, float] = collections.defaultdict(float)
        for quantity, weight in weights.items():
            expected[sum(quantity > edge for edge in edges)] += draws * weight / scale
        statistic = sum((counts[index] - expected[index]) ** 2 / expected[index] for index in range(bins))
        # The upper 0.1 percent point of the chi-square distribution with 9 degrees of freedom.
        self.assertLess(statistic, 27.877, (counts, expected))


def squeezed_plan(*arguments: Any, **keywords: Any) -> planner.Plan:
    """The real plan with every S-POS and S-OTHER session 2 planned on session 1's invoice date (a test double)."""
    plan = planner.draw_plan(*arguments, **keywords)
    planned = tuple(
        sequence
        if sequence.kind == "S-STALE"
        else replace(
            sequence,
            sessions=(
                sequence.sessions[0],
                replace(sequence.sessions[1], invoice_date=sequence.sessions[0].invoice_date),
            ),
        )
        for sequence in plan.sequences
    )
    return replace(plan, sequences=planned)


class SequenceCheckTests(unittest.TestCase):
    """The module's set-level checks (invariants.CLASS_CHECKS) refuse a world that breaks SPEC 7.1."""

    generated: ClassVar[GeneratedWorld]
    view: ClassVar[WorldView]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", SEED, classes=KINDS)
        cls.view = WorldView(cls.generated.rows, cls.generated.corpus, CONSTANTS)

    def doctored(self, kind: str, session: int, **parameters: Any) -> GeneratedWorld:
        """The world with the given parameters set on one session of every sequence of a kind (a test double)."""
        built = []
        for sequence in self.generated.sequences:
            if sequence.sequence.kind == kind:
                cases = list(sequence.sessions)
                case = cases[session - 1]
                scenario = replace(case.scenario, parameters={**case.scenario.parameters, **parameters})
                cases[session - 1] = replace(case, scenario=scenario)
                sequence = replace(sequence, sessions=(cases[0], cases[1]))
            built.append(sequence)
        return replace(self.generated, sequences=tuple(built))

    def test_the_checks_are_registered_under_the_kinds(self) -> None:
        from evals.world import invariants

        self.assertIs(invariants.CLASS_CHECKS["S-POS"], sequences.check_positive_sequences)
        self.assertIs(invariants.CLASS_CHECKS["S-OTHER"], sequences.check_other_vendor_sequences)
        self.assertIs(invariants.CLASS_CHECKS["S-STALE"], sequences.check_stale_sequences)

    def test_the_built_world_passes(self) -> None:
        for check in (
            sequences.check_positive_sequences,
            sequences.check_other_vendor_sequences,
            sequences.check_stale_sequences,
        ):
            check(self.generated, self.view)

    def test_three_unit_pairs_are_refused(self) -> None:
        with self.assertRaisesRegex(GenerationError, "unit pairs"):
            sequences.check_positive_sequences(self.doctored("S-POS", 1, unit_pair="EA/CS"), self.view)

    def test_exactly_four_unit_pairs_pass_and_three_are_refused(self) -> None:
        """SPEC 7.1's floor: 4 pairs pass, 3 do not. With D62's dealing no swept world bills exactly 4 (all bill 5)."""
        for pairs, passes in ((("EA/CS", "EA/BX", "EA/PK", "KG/BG"), True), (("EA/CS", "EA/BX", "M/RL"), False)):
            built = []
            positive = 0
            for sequence in self.generated.sequences:
                if sequence.sequence.kind == "S-POS":
                    first, second = sequence.sessions
                    parameters = {**first.scenario.parameters, "unit_pair": pairs[positive % len(pairs)]}
                    first = replace(first, scenario=replace(first.scenario, parameters=parameters))
                    sequence = replace(sequence, sessions=(first, second))
                    positive += 1
                built.append(sequence)
            world = replace(self.generated, sequences=tuple(built))
            with self.subTest(pairs=pairs):
                if passes:
                    sequences.check_positive_sequences(world, self.view)
                else:
                    with self.assertRaisesRegex(GenerationError, "uses 3 unit pairs"):
                        sequences.check_positive_sequences(world, self.view)

    def test_a_pack_price_above_two_thousand_dollars_is_refused(self) -> None:
        with self.assertRaisesRegex(GenerationError, "SPEC 5.1"):
            world = self.doctored("S-OTHER", 2, billed_unit_price_cents=200_001)
            sequences.check_other_vendor_sequences(world, self.view)

    def test_another_family_for_vendor_b_is_refused(self) -> None:
        with self.assertRaisesRegex(GenerationError, "no name nearly identical"):
            world = self.doctored("S-OTHER", 2, item_family="Another family")
            sequences.check_other_vendor_sequences(world, self.view)

    def test_vendor_b_billing_as_family_itself_is_refused(self) -> None:
        """D53: B's family is nearly identical to F and never F itself, the identical name that D12 allowed."""
        built = []
        for sequence in self.generated.sequences:
            if sequence.sequence.kind == "S-OTHER":
                first, second = sequence.sessions
                family = first.scenario.parameters["item_family"]
                scenario = replace(second.scenario, parameters={**second.scenario.parameters, "item_family": family})
                sequence = replace(sequence, sessions=(first, replace(second, scenario=scenario)))
            built.append(sequence)
        with self.assertRaisesRegex(GenerationError, "no name nearly identical"):
            sequences.check_other_vendor_sequences(replace(self.generated, sequences=tuple(built)), self.view)

    def test_an_item_of_vendor_b_that_keeps_as_family_is_refused(self) -> None:
        """D53: every item of vendor B in the vendor master uses B's name; one that carries F is refused."""
        sequence = next(built for built in self.generated.sequences if built.sequence.kind == "S-OTHER")
        family = str(sequence.sessions[0].scenario.parameters["item_family"])
        vendor_b = sequence.sequence.vendors[1]
        target = next(
            item.item_number
            for item in self.generated.world.profiles[vendor_b].catalog
            if sequences.base_family(item.product_group) == family
        )
        lookup = self.view.item_by_number

        def item_by_number(number: str) -> Any:
            item = lookup(number)
            return replace(item, product_group=family) if number == target and item is not None else item

        with (
            mock.patch.object(self.view, "item_by_number", item_by_number),
            self.assertRaisesRegex(GenerationError, f"item {target} carries A's family"),
        ):
            sequences.check_other_vendor_sequences(self.generated, self.view)

    def test_vendor_bs_factor_equal_to_vendor_as_is_refused(self) -> None:
        built = []
        for sequence in self.generated.sequences:
            if sequence.sequence.kind == "S-OTHER":
                first, second = sequence.sessions
                factor = first.scenario.parameters["factor"]
                scenario = replace(second.scenario, parameters={**second.scenario.parameters, "factor": factor})
                sequence = replace(sequence, sessions=(first, replace(second, scenario=scenario)))
            built.append(sequence)
        with self.assertRaisesRegex(GenerationError, "another factor"):
            sequences.check_other_vendor_sequences(replace(self.generated, sequences=tuple(built)), self.view)

    def test_a_factor_outside_2_to_144_is_refused(self) -> None:
        """SPEC 7.1: factors of 2 to 144, in S-POS and, by the ranges of C10, in S-OTHER."""
        checks = {"S-POS": sequences.check_positive_sequences, "S-OTHER": sequences.check_other_vendor_sequences}
        for kind, check in checks.items():
            for session, factor in ((1, 145), (2, 145), (1, 1)):
                world = self.doctored(kind, session, factor=factor)
                refused = self.assertRaisesRegex(GenerationError, rf"the factor {factor} is not 2 to 144")
                with self.subTest(kind=kind, session=session, factor=factor), refused:
                    check(world, self.view)
        for factor in (2, 144):
            sequences.check_positive_sequences(self.doctored("S-POS", 1, factor=factor), self.view)

    def with_totals(self, total: int) -> GeneratedWorld:
        """The world with every S-POS session invoice's total set to total (a test double)."""
        built = []
        for sequence in self.generated.sequences:
            if sequence.sequence.kind == "S-POS":
                first, second = (
                    replace(case, invoice={**case.invoice, "total_cents": total}) for case in sequence.sessions
                )
                sequence = replace(sequence, sessions=(first, second))
            built.append(sequence)
        return replace(self.generated, sequences=tuple(built))

    def test_s_pos_totals_all_on_one_side_of_the_threshold_are_refused(self) -> None:
        """SPEC 7.1: S-POS totals lie on both sides of the threshold; a total equal to it lies at or above it."""
        for total in (THRESHOLD - 1, THRESHOLD, THRESHOLD + 1):
            with self.subTest(total=total), self.assertRaisesRegex(GenerationError, "both sides"):
                sequences.check_positive_sequences(self.with_totals(total), self.view)

    def test_a_set_of_fewer_than_22_s_pos_sequences_is_judged_per_sequence_only(self) -> None:
        """SPEC 7.1 sets 4 unit pairs and both sides "across its 22 sequences"; fewer (a demo world, D5) have no set.

        The world of one unit pair whose totals lie on one side is refused
        with all 22 S-POS sequences and passes with 21, 1 or 0 of them; each
        session's own ranges are still judged in a world of one sequence.
        """
        doctored = self.with_totals(THRESHOLD + 1)
        built = []
        for sequence in doctored.sequences:
            if sequence.sequence.kind == "S-POS":
                first, second = sequence.sessions
                parameters = {**first.scenario.parameters, "unit_pair": "EA/CS"}
                sequence = replace(
                    sequence, sessions=(replace(first, scenario=replace(first.scenario, parameters=parameters)), second)
                )
            built.append(sequence)
        positive = [sequence for sequence in built if sequence.sequence.kind == "S-POS"]
        self.assertEqual(len(positive), SPOS_COUNT)
        with self.assertRaisesRegex(GenerationError, "uses 1 unit pairs"):
            sequences.check_positive_sequences(replace(doctored, sequences=tuple(built)), self.view)
        for kept in (SPOS_COUNT - 1, 1, 0):
            dropped = {id(sequence) for sequence in positive[kept:]}
            partial = tuple(sequence for sequence in built if id(sequence) not in dropped)
            with self.subTest(kept=kept):
                sequences.check_positive_sequences(replace(doctored, sequences=partial), self.view)
        alone = replace(doctored, sequences=(positive[0],))
        first, second = positive[0].sessions
        parameters = {**second.scenario.parameters, "factor": 145}
        broken = replace(
            positive[0], sessions=(first, replace(second, scenario=replace(second.scenario, parameters=parameters)))
        )
        sequences.check_positive_sequences(alone, self.view)
        with self.assertRaisesRegex(GenerationError, "the factor 145 is not 2 to 144"):
            sequences.check_positive_sequences(replace(doctored, sequences=(broken,)), self.view)

    def stale_amendment(self) -> tuple[BuiltSequence, str]:
        """The first S-STALE sequence and the document id of the amendment that restates K."""
        stale = next(built for built in self.generated.sequences if built.sequence.kind == "S-STALE")
        restating = next(need.ref for need in stale.sessions[1].evaluation.needs if need.kind == "freight_terms")
        return stale, restating.document_id

    def test_an_uncountersigned_or_misdated_amendment_is_refused(self) -> None:
        """SPEC 7.1: registered, countersigned, effective after session 1's invoice date, on or before session 2's."""
        corpus = self.generated.corpus
        stale, document_id = self.stale_amendment()
        entry = corpus.registry[document_id]
        first, second = (case.scenario.dates.invoice_date for case in stale.sessions)
        doctored = {
            "not countersigned": replace(entry, countersigned=False),
            "effective on session 1's invoice date": replace(entry, effective_from=first),
            "effective after session 2's invoice date": replace(entry, effective_from=second + timedelta(days=1)),
        }
        for label, changed in doctored.items():
            registry = {**corpus.registry, document_id: changed}
            refused = self.assertRaisesRegex(GenerationError, "countersigned and effective between the sessions")
            with self.subTest(label), mock.patch.object(corpus, "registry", registry), refused:
                sequences.check_stale_sequences(self.generated, self.view)
        for edge in (first + timedelta(days=1), second):
            registry = {**corpus.registry, document_id: replace(entry, effective_from=edge)}
            with mock.patch.object(corpus, "registry", registry):
                sequences.check_stale_sequences(self.generated, self.view)

    def test_fewer_than_three_s_other_unit_pairs_are_refused_on_the_complete_set(self) -> None:
        """D41: the 4 S-OTHER sequences use at least 3 unit pairs; a set of fewer sequences is not judged."""
        sequences.check_other_vendor_sequences(self.generated, self.view)
        for pairs in (("EA/CS",) * 4, ("EA/CS", "EA/BX", "EA/CS", "EA/BX")):
            built, other = [], iter(pairs)
            for sequence in self.generated.sequences:
                if sequence.sequence.kind == "S-OTHER":
                    pair = next(other)
                    cases = tuple(
                        replace(
                            case,
                            scenario=replace(case.scenario, parameters={**case.scenario.parameters, "unit_pair": pair}),
                        )
                        for case in sequence.sessions
                    )
                    sequence = replace(sequence, sessions=(cases[0], cases[1]))
                built.append(sequence)
            world = replace(self.generated, sequences=tuple(built))
            with self.subTest(pairs=pairs), self.assertRaisesRegex(GenerationError, r"S-OTHER uses [12] unit pairs"):
                sequences.check_other_vendor_sequences(world, self.view)
            dropped = next(sequence for sequence in built if sequence.sequence.kind == "S-OTHER")
            partial = tuple(sequence for sequence in built if sequence is not dropped)
            sequences.check_other_vendor_sequences(replace(self.generated, sequences=partial), self.view)

    def test_a_fact_not_keyed_by_its_family_and_unit_pair_is_refused(self) -> None:
        """D40, contract 11.6: attribute conversion_<family>_<from>_<to>; generator 0.3.0's units_per_<unit> fails."""
        checks = {"S-POS": sequences.check_positive_sequences, "S-OTHER": sequences.check_other_vendor_sequences}
        for kind, check in checks.items():
            target = next(built for built in self.generated.sequences if built.sequence.kind == kind)
            change = target.memory_change
            for label, doctored in (
                ("old form", {**change, "attribute": f"units_per_{str(change['from_uom']).lower()}"}),
                ("another family", {**change, "family": "Another family"}),
                ("another vendor", {**change, "vendor_code": "V999"}),
            ):
                built = tuple(
                    replace(sequence, memory_change=doctored) if sequence is target else sequence
                    for sequence in self.generated.sequences
                )
                refused = self.assertRaisesRegex(GenerationError, r"is not keyed by its vendor and conversion_")
                with self.subTest(kind=kind, change=label), refused:
                    check(replace(self.generated, sequences=built), self.view)

    def test_a_registry_without_the_supersession_is_refused(self) -> None:
        corpus = self.generated.corpus
        stale = next(built for built in self.generated.sequences if built.sequence.kind == "S-STALE")
        clause = next(need.ref for need in stale.sessions[0].evaluation.needs if need.kind == "freight_terms")
        registry = dict(corpus.registry)
        registry[clause.document_id] = replace(registry[clause.document_id], superseded_by=None)
        with mock.patch.object(corpus, "registry", registry), self.assertRaisesRegex(GenerationError, "superseded"):
            sequences.check_stale_sequences(self.generated, self.view)

    # SPEC 7.1, D26: session 1's conversion for the family is absent from the contract, the ledger and session 2's
    # vendor records.

    def family_member(self, kind: str) -> tuple[BuiltSequence, str, CatalogItem, str]:
        """A sequence of the kind, its fact's vendor, another item of the fact's family, and the fact's pack unit."""
        built = next(built for built in self.generated.sequences if built.sequence.kind == kind)
        change = built.memory_change
        code = str(change["vendor_code"])
        item = next(
            item
            for item in self.generated.world.profiles[code].catalog
            if item.product_group == change["family"] and item.item_number != change["item_number"]
        )
        return built, code, item, str(change["from_uom"])

    def planted_pack(self, code: str, item: CatalogItem, pack: PackSize) -> Any:
        """corpus.statements with one more registered statement: the item's pack (a test double)."""
        original = self.generated.corpus.statements
        price = original(code, Term("price", item.item_number))[0]
        planted = replace(price, term=Term("pack", item.item_number), value=pack)

        def statements(vendor_code: str, term: Term) -> tuple[Any, ...]:
            found = original(vendor_code, term)
            return (*found, planted) if (vendor_code, term) == (code, Term("pack", item.item_number)) else found

        return mock.patch.object(self.generated.corpus, "statements", statements)

    def test_registered_contract_text_in_the_facts_family_and_unit_is_refused(self) -> None:
        """A pack that registered text states for any item of the family in the fact's unit, at any factor."""
        checks = {"S-POS": sequences.check_positive_sequences, "S-OTHER": sequences.check_other_vendor_sequences}
        for kind, check in checks.items():
            built, code, item, unit = self.family_member(kind)
            factor = int(str(built.memory_change["factor"]))
            for units in (factor, factor + 1):
                planted = self.planted_pack(code, item, PackSize(unit, units))
                refused = self.assertRaisesRegex(GenerationError, "registered contract text")
                with self.subTest(kind=kind, units=units), planted, refused:
                    check(self.generated, self.view)

    def test_a_ledger_conversion_in_the_facts_family_and_unit_is_refused(self) -> None:
        _, code, item, unit = self.family_member("S-POS")
        ledger_item = self.view.item_by_number(item.item_number)
        assert ledger_item is not None
        original = self.view.conversions
        row = SimpleNamespace(from_uom=unit, to_uom=item.base_uom, factor=7)

        def conversions(vendor_code: str, item_id: str) -> tuple[Any, ...]:
            found = original(vendor_code, item_id)
            return (*found, row) if (vendor_code, item_id) == (code, ledger_item.item_id) else found

        refused = self.assertRaisesRegex(GenerationError, "ledger conversion")
        with mock.patch.object(self.view, "conversions", conversions), refused:
            sequences.check_positive_sequences(self.generated, self.view)

    def test_a_pack_quantity_on_the_vendor_records_of_session_2s_order_is_refused(self) -> None:
        """Item 3 of wave C: session 2's PO's vendor records hold no conversion (SPEC 7.1)."""
        for kind, check in (
            ("S-POS", sequences.check_positive_sequences),
            ("S-OTHER", sequences.check_other_vendor_sequences),
        ):
            built = next(built for built in self.generated.sequences if built.sequence.kind == kind)
            second = built.sessions[1]
            ours = {
                shipment.shipment_id
                for shipment in self.view.shipments(second.params.vendor_code)
                if shipment.buyer_po_number == second.scenario.compared_po
            }
            self.assertTrue(ours)
            original = self.view.shipment_lines

            def lines(shipment_id: str, original: Any = original, ours: set[str] = ours) -> tuple[Any, ...]:
                found = original(shipment_id)
                return tuple(replace(line, units_per_pack=12) for line in found) if shipment_id in ours else found

            refused = self.assertRaisesRegex(GenerationError, "pack quantity")
            with self.subTest(kind=kind), mock.patch.object(self.view, "shipment_lines", lines), refused:
                check(self.generated, self.view)

    def test_the_records_phase_takes_the_one_factor_a_tasks_vendor_records_state(self) -> None:
        """Records are no contract text (D26): a C10-c shipment's factor in the family and unit is adopted."""
        built, code, item, unit = self.family_member("S-POS")
        fact_item = next(
            entry
            for entry in self.generated.world.profiles[code].catalog
            if entry.item_number == built.memory_change["item_number"]
        )
        ctx = TaskContext(self.generated.world, built.sequence.sessions[0], built.sequence.sessions[0].task_id)
        self.assertIsNone(sequences._family_factor(ctx, fact_item, unit))

        def shipped(units: int) -> SimpleNamespace:
            return SimpleNamespace(
                buyer_item_number=item.item_number,
                vendor_part_number=item.vendor_part_number,
                uom=unit,
                units_per_pack=units,
            )

        with mock.patch.object(sequences, "_vendor_lines", lambda context: [shipped(12)]):
            self.assertEqual(sequences._family_factor(ctx, fact_item, unit), 12)
        two = mock.patch.object(sequences, "_vendor_lines", lambda context: [shipped(12), shipped(24)])
        with two, self.assertRaisesRegex(ScenarioError, "two factors"):
            sequences._family_factor(ctx, fact_item, unit)
        # Contract text there is no source the fact may take: the contract phase must have chosen another unit.
        with self.planted_pack(code, item, PackSize(unit, 12)), self.assertRaisesRegex(ScenarioError, "contract text"):
            sequences._family_factor(ctx, fact_item, unit)
        # Nor is a ledger conversion of the vendor for another item of the family in the unit (SPEC 7.1, D26); one of
        # another vendor, or from the base unit to the pack unit, is no conflict.
        rows = ctx.world.ledger.rows()
        item_id, vendor_id = ctx.ledger_item(item).item_id, ctx.vendor.vendor_id
        other_code = next(vendor.vendor_code for vendor in self.generated.plan.vendors if vendor.vendor_code != code)
        other_vendor = self.view.vendor(other_code).vendor_id
        harmless = [
            UnitConversion("00000000-0000-4000-8000-0000000000a1", item_id, other_vendor, unit, item.base_uom, 7),
            UnitConversion("00000000-0000-4000-8000-0000000000a2", item_id, vendor_id, item.base_uom, unit, 7),
        ]
        planted = UnitConversion("00000000-0000-4000-8000-0000000000a3", item_id, vendor_id, unit, item.base_uom, 7)
        with mock.patch.object(ctx.world.ledger, "rows", lambda: (*rows, *harmless)):
            self.assertIsNone(sequences._family_factor(ctx, fact_item, unit))
        refused = self.assertRaisesRegex(ScenarioError, rf"a ledger conversion states 7 for item {item.item_number}")
        with mock.patch.object(ctx.world.ledger, "rows", lambda: (*rows, planted)), refused:
            sequences._family_factor(ctx, fact_item, unit)


class LimitedRunTests(unittest.TestCase):
    def test_a_limited_run_builds_the_sequences_of_the_kinds_it_names(self) -> None:
        stale = build_world("dev", SEED, classes=("S-STALE",))
        self.assertEqual({built.sequence.kind for built in stale.sequences}, {"S-STALE"})
        self.assertEqual((len(stale.sequences), len(stale.tasks)), (4, 0))
        self.assertEqual(build_world("dev", SEED, classes=("C02",)).sequences, ())

    def test_the_command_line_takes_sequence_kinds(self) -> None:
        with tempfile.TemporaryDirectory() as scratch, contextlib.redirect_stderr(io.StringIO()):
            out = Path(scratch) / "out"
            with self.assertRaises(SystemExit):
                world_main(["generate", "--profile", "dev", "--seed", "1", "--out", str(out), "--classes", "S-NONE"])
            self.assertFalse(out.exists())


# Files: determinism, extraction and the database load -----------------------------------------------------------


def require_packages(test: unittest.TestCase) -> None:
    if MISSING_PACKAGES:
        message = f"needs {', '.join(MISSING_PACKAGES)}"
        if os.environ.get("A4_REQUIRE_WORLD_PACKAGES") == "1":
            test.fail(f"{message} (A4_REQUIRE_WORLD_PACKAGES=1)")
        test.skipTest(message)


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


def sequence_files(root: Path) -> Iterable[dict[str, Any]]:
    for path in sorted((root / "evals" / "sequences" / "dev").glob("*.json")):
        yield json.loads(path.read_text(encoding="ascii"))


class SequenceFilesTests(unittest.TestCase):
    temporary: ClassVar[tempfile.TemporaryDirectory[str]]
    out: ClassVar[Path]
    trees: ClassVar[list[dict[str, bytes]]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory()
        cls.trees = []
        if MISSING_PACKAGES:
            return
        scratch = Path(cls.temporary.name)
        for index, (hash_seed, zone) in enumerate((("0", "UTC"), ("4242", "Pacific/Chatham"))):
            directory = scratch / f"cwd-{index}"
            directory.mkdir()
            environment = {**os.environ, "PYTHONHASHSEED": hash_seed, "TZ": zone, "PYTHONPATH": str(ASSIGNMENT_ROOT)}
            command = [sys.executable, "-m", "evals.world", "generate", "--profile", "dev", "--seed", str(SEED)]
            command += ["--classes", ",".join(KINDS), "--out", str(directory / "out")]
            subprocess.run(command, cwd=directory, env=environment, check=True, capture_output=True, timeout=600)
            cls.trees.append(tree(directory / "out"))
        cls.out = scratch / "cwd-0" / "out"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def setUp(self) -> None:
        require_packages(self)

    def test_two_processes_write_byte_identical_files(self) -> None:
        first, second = self.trees
        self.assertEqual(sorted(first), sorted(second))
        self.assertEqual(first, second)
        self.assertEqual(sum(path.startswith("evals/sequences/dev/") for path in first), 30)
        self.assertTrue(all(data.isascii() for path, data in first.items() if not path.endswith(".pdf")))

    def test_the_sequence_files_hold_both_sessions_and_the_manifest_lists_them(self) -> None:
        package = self.out / "evals" / "worlds" / "dev"
        manifest = json.loads((package / "manifest.json").read_text(encoding="ascii"))
        listed = {entry["path"] for entry in manifest["files"]}
        self.assertEqual((manifest["classes"], manifest["sequence_kinds"]), ([], sorted(KINDS)))
        for document in sequence_files(self.out):
            with self.subTest(sequence=document["sequence_id"]):
                self.assertEqual(document["schema"], "a4-sequence/1")
                self.assertIn(f"../../sequences/dev/{document['sequence_id']}.json", listed)
                self.assertEqual([session["session"] for session in document["sessions"]], [1, 2])
                first, second = document["sessions"]
                # D18: each session is {session, task, meta, gold}; session 1's gold states the expected memory
                # change, session 2's the expected recall.
                for session in document["sessions"]:
                    self.assertEqual(sorted(session), ["gold", "meta", "session", "task"])
                self.assertEqual(first["gold"]["memory_rows"], [first["gold"]["expected_memory_change"]])
                self.assertNotIn("expected_recall", first["gold"])
                self.assertEqual(second["gold"]["memory_rows"], [])
                self.assertIn(
                    second["gold"]["expected_recall"]["kind"], ("fact_named", "no_fact_of_vendor", "precedent_left_out")
                )
                self.assertNotIn("expected_memory_change", second["gold"])
                for session in document["sessions"]:
                    self.assertEqual(session["task"]["task_id"], session["gold"]["task_id"])
                    invoice = Path(session["task"]["invoice_file"]["path"]).relative_to("evals/worlds/dev")
                    self.assertIn(invoice.as_posix(), listed)

    def test_every_session_invoice_extracts_to_its_gold_invoice(self) -> None:
        from evals.render.extract import extract_invoice

        count = 0
        for document in sequence_files(self.out):
            for session in document["sessions"]:
                task, gold = session["task"], session["gold"]
                pdf = (self.out / task["invoice_file"]["path"]).read_bytes()
                with self.subTest(task=task["task_id"]):
                    self.assertEqual(hashlib.sha256(pdf).hexdigest(), task["invoice_file"]["sha256"])
                    self.assertEqual(extract_invoice(pdf), gold["invoice"])
                count += 1
        self.assertEqual(count, 60)

    def test_the_package_loads_into_a_fresh_database(self) -> None:
        url = os.environ.get(DATABASE_VARIABLE, "")
        missing = "" if url else f"{DATABASE_VARIABLE} is not set"
        if not missing and importlib.util.find_spec("psycopg") is None:
            missing = "psycopg cannot be imported"
        if missing:
            if os.environ.get(REQUIRE_DATABASE) == "1":
                self.fail(f"{missing}; {REQUIRE_DATABASE} is 1")
            self.skipTest(missing)
        from db import apply

        package = self.out / "evals" / "worlds" / "dev"
        database = apply.fresh(url, package)
        try:
            loaded = database.steps["load"]
            manifest = json.loads((package / "manifest.json").read_text(encoding="ascii"))
            self.assertEqual(loaded, manifest["counts"])
        finally:
            apply.drop_database(url, database.name)


class EmittedWorldTests(unittest.TestCase):
    """emit_world in process for a complete world: every session invoice renders back to its spec."""

    def test_the_complete_world_renders_and_extracts(self) -> None:
        require_packages(self)
        from evals.render.extract import extract_invoice

        generated = build_world("dev", COMPLETE_SEED)
        with tempfile.TemporaryDirectory() as scratch:
            out = Path(scratch)
            emit_world(generated, out)
            for built in generated.sequences:
                for case in built.sessions:
                    pdf = (out / "evals" / "worlds" / "dev" / "invoices" / f"{case.label}.pdf").read_bytes()
                    with self.subTest(task=case.label):
                        self.assertEqual(extract_invoice(pdf), plain(case.invoice))


if __name__ == "__main__":
    unittest.main()
