"""Tests of classes C02 and C03 (evals/world/classes/c02.py and c03.py; test-set specification 6.2 and 6.3).

They serve the test-set specification (SPEC, version 4) Sections 5.1, 6.0, 6.2 and 6.3 and the coordinator
decisions of stage D for these two classes: unit prices (D20), the open-order budget (D11), the build's attempts
(D14), the line-count buckets (D16) and the line quantities (D22).

- SPEC 6.2, read literally, on every C02 task of six development worlds and of every fifth world of a 300-seed
  sweep, re-derived here from the world's rows and never from the gold engine: one line bills more than its
  received quantity; its excess is 1 unit to 50 percent of the received quantity; the billed quantity, and every
  unit delivered before a return, stay within the ordered quantity, which is the larger of the billed and the
  delivered quantity plus 0 to a fifth of the billed quantity and may exceed 2,000 (decisions D23 and D52); 1 to
  4 receipts of the line, each with a delivery-note number: one in C02-a, 2 to 4 deliveries in C02-b, and in
  C02-c 1 to 3 deliveries and exactly one return of 5 to 50 percent of an earlier delivery, where the deliveries
  cover the billed quantity and the return takes the received quantity below it (decision D44: delivered >=
  billed > delivered - returned); exactly one completeness signal, the one the metadata records: the planner
  facet in C02-a and C02-b, closed for receiving and no flagged delivery on a line with a return (C02-c, decision
  D52); no open scheduled delivery. The planner deals both signals to the tasks of C02-a and of C02-b in every
  plan, and both occur among the C02 tasks of complete worlds (D52 iii). The C02-c anomalous line bills up to
  2,000 units, as every C02 line does (D52 iv: no 1,000-unit cap). The C02-c receipt plan reaches every delivery
  count, position and return share while it keeps D44, and its least return share is checked against every
  share. The cause of wave A's refusal "prices cannot reach the band" (items chosen at one unit a line, though
  the anomalous line bills at least 3) is pinned on the prices of that refusal.
- SPEC 6.3 and 5.1 (D20): every billed unit price of every C03 task lies from 1.00 to 2,000.00 USD, and no attempt
  of the 300 seeds is refused for a unit price. The anomalous item admits the variant's whole range, so the 2 to 25
  percent deviation and the C03-c excess are drawn from their whole ranges; the C03-c rule and its price range are
  checked against a calculation written here from SPEC 3.4.3 and 6.3; the C03-c quantity is drawn log-uniform
  (SPEC 5.1).
- SPEC 5.1 and 6.3 as decision D22 reads them, for C03-c. The law of the invoice's quantities: the anomalous
  line's quantity log-uniform among the quantities the excess rule allows and its step uniform within the rule's
  range for that quantity, every other line log-uniform from 1 to 2,000 units, all conditioned on the total
  landing in the band. The anomalous line is drawn from its share of that law (c03.excess_line), the other lines
  given it. Chi-square tests compare many fixed-seed draws with the shares enumerated here from the SPEC 6.3 rule,
  on one line (a band that cuts one quantity's steps) and on two lines (where the other line's chance to land
  depends on the anomalous quantity, and the other line is drawn given the anomalous one). The anomalous line is
  that of the first independent draw that lands, replayed on its stream; the fallback runs only when no draw
  lands, is replayed too and keeps the rule and the band; a task's C03-c lines take this anomalous line and draw
  the others with it held.
- SPEC 5.1 (D16): every task bills a count of goods lines inside its planned bucket, the planned count first; a
  count outside the bucket is never taken, and an item whose price in force lies outside the unit-price range is
  never billed.
- D11 and D14: each variant plants exactly the open purchase orders it declares, and neither class refuses more
  than 1 percent of the sweep's attempts.
- SPEC 3.4.1 order 4 and 4.8 (F1) as decisions D38 and D56 read them: no C03 line bills a unit price that a
  document of the vendor states for its item, registered or not (amendments, schedule revisions and restatements,
  superseded or not, tier tables, draft amendments, price lists): a C03-a or C03-b deviation that lands on one is
  drawn again, the C03-c draw draws outside them within its law, a task's draw takes the prices that stated_prices
  reads from the corpus and the plan's decoys, and no anomalous price of 300 worlds equals one.
- Decision D51 (item 5 of wave E): C02 and C03 move a case's dates only through TaskContext.dates, so each task's
  dates are the planned ones or the move of fewest days that closes the vendor's early-payment window, computed
  here with scenario.date_candidates.
- Decision D34 (D29 extended): C03-c reserves its anomalous item in its contract phase, drawn among the free items
  that admit its whole range and reach its band, its main product group first; the records phase bills that item
  and refuses a task whose reserved item is no longer plainly priced; every C03-c task of 300 worlds bills the item
  it reserved.
- SPEC 5.1 and H6: the anomalous line of each class is drawn uniformly among the lines (a chi-square against
  uniform per class and line count over 300 worlds, read from the gold engine's lines).
- Decision D63: the anomalous position is drawn once from its own stream, before feasibility, and never drawn
  again: on every task of the 300 worlds the recorded line is 1 + the first draw randbelow(n) of the task's
  stream c02 (C02) or c03/position (C03), n the invoice's lines (contract 11.7, section b7-fix); a C03 line set
  whose first attempts of the other items do not reach the band, or whose quantities do not land, keeps that
  position.
- SPEC 6.1 N6 and D14 for the C02 distractor: on a vendor with a payment fence, a distractor whose first dates the
  fence could not pay draws its dates again (c02._payable, checked against the fence's rule written here), keeps its
  first draw otherwise and on every vendor without a fence, and in a complete world whose C02 distractor sits on the
  N6 vendor, first dates read as refused are drawn again until the real fence pays them, and the world keeps its
  first build attempt. (No complete world of seeds 413000-413999 draws a refused first date by itself: 202 of them
  hold a C02 task on the N6 vendor, none such a conflict; the refusal is therefore forced on the first check.)

Standard library only. Every seed is below 2**32 and fixed here (SPEC 8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import collections
import re
import statistics
import sys
import unittest
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.world import build as build_module  # noqa: E402
from evals.world import invariants  # noqa: E402
from evals.world.build import BuiltTask, GeneratedWorld, build_world  # noqa: E402
from evals.world.classes import c02, c03, needs_of, sequence_needs_of  # noqa: E402
from evals.world.constants import CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AmendmentPlan,
    CatalogItem,
    ContractPlan,
    DraftAmendmentDecoy,
    ItemPriceChange,
    PaymentTerms,
    Price,
    PriceListDecoy,
    PriceRow,
    StageIDocument,
    Term,
    Tier,
    TierTable,
)
from evals.world.emit import gold_document  # noqa: E402
from evals.world.foundations import PaymentFence, draw_contract_plan  # noqa: E402
from evals.world.planner import draw_plan  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import (  # noqa: E402
    QUANTITY_DRAWS,
    DateParameters,
    ScenarioError,
    TaskContext,
    band_quantities,
    date_candidates,
)

WORLD_SEEDS = (410003, 410017, 410042, 410101, 410256, 410511)
SWEEP_SEEDS = range(410600, 410900)
PRICE_SEEDS = (410951, 410952)
CLASSES = ("C02", "C03")
# Complete development worlds for the completeness signals (D52 iii) and the plans whose facets are read (b0-fix's
# seed range of wave E).
COMPLETE_SEEDS = (601_900, 601_901, 601_902)
PLAN_SEEDS = range(601_000, 601_200)
# The two completeness signals of SPEC 6.2, as the task metadata names them.
SIGNALS = {"closed_for_receiving", "delivered_in_full"}
# The task stream whose first draw places each class's anomalous line (decision D63; contract 11.7, b7-fix).
POSITION_STREAMS = {"C02": "c02", "C03": "c03/position"}
# SPEC 5.1 and 3.3: the unit-price range, the quantity range, the price tolerance and the line-count buckets.
UNIT_PRICE = (100, 200_000)
MOST_UNITS = 2_000
TOLERANCE_BASIS_POINTS, TOLERANCE_CAP = 50, 500
BUCKETS = ((1, 1), (2, 3), (4, 6))
# The prices of wave A's refused C02-c task (seed 410536, dev-084) and its band, the lower one.
WAVE_A_PRICES = (122_951, 199_272, 1_199, 165_576, 125, 173_196)
LOWER_BAND = (200_000, 950_000)
UPPER_BAND = (1_000_000, 4_000_000)
MONEY = re.compile(r"USD ([0-9,]+)\.([0-9]{2})")
# The C03-c draw (D22): fixed-seed draws per chi-square test, and the upper 0.1 percent points of the chi-square
# distribution with 1 and 3 degrees of freedom.
DRAW_SEED = 412_001
DRAWS = 2_000
CHI_SQUARE_999 = {1: 10.828, 2: 13.816, 3: 16.266, 4: 18.467, 5: 20.515}
# The C02 distractor on a vendor with a payment fence (near miss N6): a fence set here (bank-detail change on
# Wednesday 2026-04-01, ahead of the N6 invoice of 2026-04-02), the task's order date that puts the distractor's
# dates around it, the net term of the test double, and a complete world whose C02 task FENCE_TASK plants a
# distractor on the N6 vendor (wave C's seed 412315 drew refused dates by itself, until decision D44 changed the
# C02-c draws that precede them).
FENCE = PaymentFence(date(2026, 4, 1), date(2026, 4, 2))
FENCE_ORDER_DATE = date(2026, 8, 9)
NET_DAYS = 30
FENCE_SEED = 413_000
FENCE_TASK = "dev-096"
# C03-c cases (price in force, the other lines' prices, the anomalous position, band) for the replay and fallback.
EXCESS_CASES = (
    (1_000, (1_000,), 0, UPPER_BAND),
    (20_000, (), 0, LOWER_BAND),
    (4_999, (12_345, 678), 1, UPPER_BAND),
    (150_000, (250, 99_000), 2, LOWER_BAND),
)


def bucket(count: int) -> tuple[int, int]:
    return next(found for found in BUCKETS if found[0] <= count <= found[1])


def tolerance(price: int, quantity: int) -> int:
    """SPEC 3.4.3: 0.5 percent of the amount at the price in force, rounded half up to the cent, at most 500 cents."""
    exact = Decimal(price * quantity) * Decimal(TOLERANCE_BASIS_POINTS) / Decimal(10_000)
    return min(TOLERANCE_CAP, int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP)))


def just_above(price: int, quantity: int, billed: int) -> bool:
    """SPEC 6.3, C03-c: the excess exceeds the tolerance by 1 cent to the larger of 1 cent and 0.2 percent."""
    over = (billed - price) * quantity - tolerance(price, quantity)
    return over >= 1 and 1_000 * over <= max(1_000, 2 * price * quantity)


def rule_steps(price: int, quantities: range, most_step: int) -> dict[int, list[int]]:
    """SPEC 6.3's C03-c rule enumerated with just_above: each quantity's steps above the price in force, if any."""
    found: dict[int, list[int]] = {}
    for quantity in quantities:
        steps = [step for step in range(1, most_step + 1) if just_above(price, quantity, price + step)]
        assert most_step not in steps, f"scan more steps for {price} x {quantity}"
        if steps:
            found[quantity] = steps
    return found


def chi_square(observed: collections.Counter[int], expected: dict[int, float]) -> float:
    """The chi-square statistic of observed counts against expected shares (each category's share is not small)."""
    draws = sum(observed.values())
    assert set(observed) <= set(expected), sorted(set(observed) - set(expected))
    return sum((observed[key] - draws * share) ** 2 / (draws * share) for key, share in expected.items())


def normalized(weights: dict[int, float]) -> dict[int, float]:
    total = sum(weights.values())
    return {key: weight / total for key, weight in weights.items()}


def decade(quantity: int) -> int:
    """0 for 1-9 units, 1 for 10-99, 2 for 100-999 and 3 for 1,000-2,000."""
    return min(3, len(str(quantity)) - 1)


def replay_fallback(
    stream: Stream, price: int, prices: list[int], position: int, band: tuple[int, int]
) -> tuple[list[int], int] | None:
    """D22's fallback for a C03-c invoice, written here: lines in a drawn order, each over what keeps the band in reach.

    A goods line draws log-uniform over the quantities that still let the
    remaining lines land; the anomalous line draws its quantity log-uniform
    among the quantities with a step that does, and its step uniformly among
    those steps (the rule's steps from excess_steps, checked above against
    SPEC 6.3).
    """
    low, high = band
    rule = {step.quantity: (step.lowest, step.highest) for step in c03.excess_steps(CONSTANTS, price)}
    least = min(quantity * (price + lowest) for quantity, (lowest, _) in rule.items())
    most = max(quantity * (price + highest) for quantity, (_, highest) in rule.items())
    lows = [least if line == position else each for line, each in enumerate(prices)]
    highs = [most if line == position else MOST_UNITS * each for line, each in enumerate(prices)]
    rest_low, rest_high, placed = sum(lows), sum(highs), 0
    drawn, billed = [0] * len(prices), price
    for line in stream.shuffled(range(len(prices))):
        rest_low, rest_high = rest_low - lows[line], rest_high - highs[line]
        floor, ceiling = low - placed - rest_high, high - placed - rest_low
        if line == position:
            fitting = {
                quantity: (max(lowest, -(-floor // quantity) - price), min(highest, ceiling // quantity - price))
                for quantity, (lowest, highest) in rule.items()
            }
            fitting = {quantity: steps for quantity, steps in fitting.items() if steps[0] <= steps[1]}
            if not fitting:
                return None
            quantity = stream.log_uniform(min(fitting), max(fitting))
            while quantity not in fitting:
                quantity = stream.log_uniform(min(fitting), max(fitting))
            billed = price + stream.randint(*fitting[quantity])
            drawn[line] = quantity
            placed += quantity * billed
            continue
        smallest, largest = max(1, -(-floor // prices[line])), min(MOST_UNITS, ceiling // prices[line])
        if smallest > largest:
            return None
        drawn[line] = stream.log_uniform(smallest, largest)
        placed += drawn[line] * prices[line]
    return drawn, billed


def fence_pays(fence: PaymentFence, invoice_date: date) -> bool:
    """SPEC 6.1 N6 as foundations.PaymentFence states it, written here: can a paid invoice of this date be paid?

    An invoice dated before the fence's invoice is paid before the bank-detail change: on its own payment run (the
    first payment-run weekday on or after its due date, NET_DAYS after its date) when that falls before the change,
    else on the latest run before the change, which must not fall before its posting, the day after its date.
    """
    if invoice_date >= fence.invoice_date:
        return True
    due = invoice_date + timedelta(days=NET_DAYS)
    own_run = due + timedelta(days=(CONSTANTS.payment_run_weekday - due.isoweekday()) % 7)
    if own_run < fence.change_on:
        return True
    day = fence.change_on - timedelta(days=1)
    last_run = day - timedelta(days=(day.isoweekday() - CONSTANTS.payment_run_weekday) % 7)
    return invoice_date + timedelta(days=1) <= last_run


class FenceContext:
    """A test double of TaskContext for c02._distractor: one vendor, an optional payment fence, a 30-day net term.

    post_invoice refuses an invoice the fence cannot pay, as TaskContext.post_invoice does, and records the dates
    and quantity of each distractor it posts.
    """

    def __init__(self, fence: PaymentFence | None) -> None:
        self.profile = SimpleNamespace(payment_fence=fence)
        self.constants = CONSTANTS
        self.posted: list[tuple[date, int, date, date]] = []
        self.order: tuple[date, int] = (date.min, 0)
        self.received = date.min

    def due_date(self, invoice_date: date) -> date:
        return invoice_date + timedelta(days=NET_DAYS)

    def price_in_force(self, item: CatalogItem, day: date) -> int:
        return 1_234

    def add_order(self, lines: list[tuple[CatalogItem, int, int, bool]], ordered_on: date, status: str) -> Any:
        assert status == "closed"
        self.order = (ordered_on, lines[0][1])
        return SimpleNamespace(lines=[SimpleNamespace(po_line_id="distractor-line")])

    def deliver(self, order: Any, received_on: date, quantities: dict[str, int], delivered_in_full: bool) -> Any:
        self.received = received_on
        return SimpleNamespace()

    def post_invoice(self, order: Any, receipt: Any, invoice_date: date) -> None:
        fence = self.profile.payment_fence
        if fence is not None and not fence_pays(fence, invoice_date):
            raise ScenarioError("the payment fence cannot pay this invoice")
        self.posted.append((self.order[0], self.order[1], self.received, invoice_date))


def first_distractor_draw(name: str) -> tuple[date, int, date, date]:
    """The distractor's first draw on a stream: order date, quantity, receipt date, invoice date (c02._distractor)."""
    stream = Stream(DRAW_SEED, name)
    ordered_on = FENCE_ORDER_DATE - timedelta(days=stream.randint(90, 200))
    quantity = stream.log_uniform(5, 400)
    received_on = ordered_on + timedelta(days=stream.randint(5, 15))
    return ordered_on, quantity, received_on, received_on + timedelta(days=stream.randint(0, 3))


def item(number: int, price_group: str = "Fasteners") -> CatalogItem:
    return CatalogItem(str(5_000_000 + number), f"Test part {number}", f"TST-{50_000 + number}", "EA", price_group)


class WorldRows:
    """The rows of one generated world, by table, with the lookups the C02 and C03 checks need."""

    def __init__(self, generated: GeneratedWorld) -> None:
        self.generated = generated
        self.rows: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for world_row in generated.rows:
            self.rows[world_row.table].append(dict(world_row.to_row()))
        self.items = {row["item_id"]: row["item_number"] for row in self.rows["erp.items"]}
        self.orders = {row["po_number"]: row for row in self.rows["erp.purchase_orders"]}
        self.lines: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in self.rows["erp.purchase_order_lines"]:
            self.lines[row["po_id"]].append(row)
        self.receipts = {row["receipt_id"]: row for row in self.rows["erp.goods_receipts"]}
        self.received: dict[str, list[tuple[dict[str, Any], int]]] = collections.defaultdict(list)
        for row in self.rows["erp.goods_receipt_lines"]:
            self.received[row["po_line_id"]].append((self.receipts[row["receipt_id"]], row["quantity_received"]))
        self.scheduled: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for row in self.rows["erp.scheduled_deliveries"]:
            self.scheduled[row["po_line_id"]].append(row)

    def order_line(self, po_number: str, item_number: str) -> dict[str, Any]:
        found = [
            line for line in self.lines[self.orders[po_number]["po_id"]] if self.items[line["item_id"]] == item_number
        ]
        assert len(found) == 1, (po_number, item_number)
        return found[0]

    def receipts_of(self, po_line_id: str, case_date: date) -> list[tuple[dict[str, Any], int]]:
        """The receipts of an order line posted by the case date, oldest first (date, then delivery note)."""
        posted = [pair for pair in self.received[po_line_id] if date.fromisoformat(pair[0]["received_on"]) <= case_date]
        return sorted(posted, key=lambda pair: (pair[0]["received_on"], pair[0]["delivery_note_number"]))


def tasks_of(generated: GeneratedWorld, class_id: str) -> list[BuiltTask]:
    return [built for built in generated.tasks if built.task.class_id == class_id]


def invoice_of(built: BuiltTask) -> dict[str, Any]:
    """A task's invoice spec (a checked JSON object), typed loosely for reading."""
    invoice: dict[str, Any] = dict(built.case.invoice)
    return invoice


def goods_of(built: BuiltTask) -> list[dict[str, Any]]:
    """A task's goods and service lines: every invoice line but a freight or tax charge."""
    return [line for line in invoice_of(built)["lines"] if line["kind"] == "goods"]


def schedule_price(body: str, item_number: str) -> int:
    """The unit price a price section that names its items states for one of them (any of the three wordings)."""
    line = next(line for line in body.split("\n") if item_number in line)
    found = MONEY.search(line)
    assert found is not None, line
    return int(found.group(1).replace(",", "")) * 100 + int(found.group(2))


def c02_facts(world: WorldRows, built: BuiltTask) -> dict[str, Any]:
    """Every SPEC 6.2 fact of a C02 task, read from the world's rows: the anomalous line and its receipts."""
    invoice, case_date = invoice_of(built), built.case.scenario.dates.case_date
    over: list[dict[str, Any]] = []
    others: list[dict[str, Any]] = []
    for line in invoice["lines"]:
        po_line = world.order_line(str(invoice["po_reference"]), line["item_number"])
        receipts = world.receipts_of(po_line["po_line_id"], case_date)
        received = sum(quantity for _, quantity in receipts)
        entry = {"line": line, "po_line": po_line, "receipts": receipts, "received": received}
        (over if line["quantity"] > received else others).append(entry)
    assert len(over) == 1, f"{built.task.task_id}: {len(over)} lines bill more than received"
    return {"anomalous": over[0], "others": others, "invoice": invoice}


def signal_of(po_line: dict[str, Any], receipts: list[tuple[dict[str, Any], int]]) -> str | None:
    """The one completeness signal of an order line (SPEC 6.2), or None when it has neither or both.

    closed_for_receiving: the order line is closed for receiving and no
    receipt of it is flagged as delivered in full; delivered_in_full: the
    line is open for receiving and its last receipt, a delivery, is flagged.
    """
    flagged = [receipt for receipt, _ in receipts if receipt["delivered_in_full"]]
    if po_line["closed_for_receiving"]:
        return "closed_for_receiving" if not flagged else None
    last = receipts[-1][0] if receipts else None
    if last is not None and last["receipt_kind"] == "delivery" and last["delivered_in_full"] and len(flagged) == 1:
        return "delivered_in_full"
    return None


def c02_problems(world: WorldRows, built: BuiltTask) -> list[str]:
    """Every way in which a C02 task departs from SPEC 6.2 (and from 5.1's ranges), read from the world's rows."""
    facts = c02_facts(world, built)
    anomalous, variant = facts["anomalous"], built.task.variant
    line, po_line, receipts, received = (anomalous[key] for key in ("line", "po_line", "receipts", "received"))
    deliveries = [(receipt, units) for receipt, units in receipts if receipt["receipt_kind"] == "delivery"]
    returns = [(receipt, -units) for receipt, units in receipts if receipt["receipt_kind"] == "return"]
    excess = line["quantity"] - received
    problems = []
    rules = (
        (excess >= 1 and 2 * excess <= received, f"excess {excess} is not 1 unit to 50 percent of {received}"),
        (
            # The order line orders the larger of the billed and the delivered quantity plus 0 to a fifth of the
            # billed quantity; it may order more than 2,000 units (D23, D52).
            0
            <= po_line["quantity"] - max(line["quantity"], sum(units for _, units in deliveries))
            <= line["quantity"] // 5,
            f"billed {line['quantity']}, delivered {sum(units for _, units in deliveries)}, "
            f"ordered {po_line['quantity']}",
        ),
        (sum(units for _, units in deliveries) <= po_line["quantity"], "more units delivered than ordered"),
        (1 <= len(receipts) <= 4, f"{len(receipts)} receipts"),
        (all(receipt["delivery_note_number"].strip() for receipt, _ in receipts), "a receipt without a delivery note"),
        (len({receipt["delivery_note_number"] for receipt, _ in receipts}) == len(receipts), "a delivery note twice"),
        (bool(deliveries) and (po_line["closed_for_receiving"] or deliveries[-1][0]["delivered_in_full"]), "no signal"),
        (signal_of(po_line, receipts) == built.case.scenario.parameters["completeness_signal"], "signal != metadata"),
        (world.orders[str(facts["invoice"]["po_reference"])]["status"] == "open", "the compared order is not open"),
    )
    problems += [message for holds, message in rules if not holds]
    if variant == "C02-a" and (len(deliveries), len(returns)) != (1, 0):
        problems.append(f"C02-a with {len(deliveries)} deliveries and {len(returns)} returns")
    if variant == "C02-b" and not (2 <= len(deliveries) <= 4 and not returns):
        problems.append(f"C02-b with {len(deliveries)} deliveries and {len(returns)} returns")
    # D52 (i): a line with a return that bills more than its received quantity is closed for receiving, and no
    # delivery of it is flagged; C02-a and C02-b take the signal their planner facet deals.
    if returns and signal_of(po_line, receipts) != "closed_for_receiving":
        problems.append(f"a line with a return uses {signal_of(po_line, receipts)}")
    if variant in ("C02-a", "C02-b") and signal_of(po_line, receipts) != built.task.facet:
        problems.append(f"{variant} uses {signal_of(po_line, receipts)}, its facet is {built.task.facet}")
    if variant == "C02-c":
        if not 1 <= len(deliveries) <= 3 or len(returns) != 1:
            problems.append(f"C02-c with {len(deliveries)} deliveries and {len(returns)} returns")
        else:
            [(returned_receipt, returned)] = returns
            earlier = [
                units for receipt, units in deliveries if receipt["received_on"] <= returned_receipt["received_on"]
            ]
            if not any(500 * units <= 10_000 * returned <= 5_000 * units for units in earlier):
                problems.append(f"a return of {returned} is not 5 to 50 percent of an earlier delivery of {earlier}")
            # D44: the deliveries before the return cover the billed quantity, and the return takes the received
            # quantity below it: delivered >= billed > delivered - returned.
            delivered = sum(
                units for receipt, units in deliveries if receipt["received_on"] <= returned_receipt["received_on"]
            )
            if not delivered >= line["quantity"] > delivered - returned:
                problems.append(f"C02-c delivers {delivered} and returns {returned} against {line['quantity']} billed")
    for entry in [anomalous, *facts["others"]]:
        billed, ordered = entry["line"], entry["po_line"]
        if [row for row in world.scheduled[ordered["po_line_id"]] if row["status"] == "open"]:
            problems.append(f"line {billed['line_no']} has an open scheduled delivery")
        if billed["unit_price_cents"] != ordered["unit_price_cents"]:
            problems.append(f"line {billed['line_no']} bills another price than its order line")
        if (
            not UNIT_PRICE[0] <= billed["unit_price_cents"] <= UNIT_PRICE[1]
            or not 1 <= billed["quantity"] <= MOST_UNITS
        ):
            problems.append(f"line {billed['line_no']} bills {billed['quantity']} at {billed['unit_price_cents']}")
    problems += [
        f"line {entry['line']['line_no']} is not received in full"
        for entry in facts["others"]
        if entry["received"] != entry["line"]["quantity"]
    ]
    # Every line names every delivery it bills, the anomalous one each of its deliveries and never the return, in
    # received-date order; the invoice prints them all when the plan prints delivery notes (D35, contract 11.6).
    drafted = {number: line.delivery_note_numbers for number, line in enumerate(built.case.scenario.invoice.lines, 1)}
    printing = built.case.params.prints_delivery_notes
    for entry in [anomalous, *facts["others"]]:
        billed = entry["line"]
        delivered = [
            receipt["delivery_note_number"] for receipt, _ in entry["receipts"] if receipt["receipt_kind"] == "delivery"
        ]
        if list(drafted[billed["line_no"]]) != delivered:
            problems.append(f"line {billed['line_no']} names {list(drafted[billed['line_no']])}, not {delivered}")
        if billed["delivery_note_numbers"] != (delivered if printing else []):
            problems.append(f"line {billed['line_no']} prints {billed['delivery_note_numbers']} (printing {printing})")
    return problems


class C02WorldTests(unittest.TestCase):
    """SPEC 6.2 on every C02 task of six development worlds of classes C02 and C03."""

    worlds: ClassVar[list[WorldRows]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.worlds = [WorldRows(build_world("dev", seed, classes=CLASSES)) for seed in WORLD_SEEDS]

    def c02_tasks(self) -> list[tuple[WorldRows, BuiltTask]]:
        return [(world, built) for world in self.worlds for built in tasks_of(world.generated, "C02")]

    def test_every_c02_task_meets_the_parameters_of_spec_6_2(self) -> None:
        found = self.c02_tasks()
        self.assertEqual(len(found), 10 * len(WORLD_SEEDS))
        for world, built in found:
            with self.subTest(seed=world.generated.master_seed, task=built.task.task_id, variant=built.task.variant):
                self.assertEqual(c02_problems(world, built), [])

    def test_c02_gold_pays_the_received_quantities(self) -> None:
        for world, built in self.c02_tasks():
            gold: dict[str, Any] = dict(gold_document(world.generated, built.case, "C02", built.task.variant, None))
            facts = c02_facts(world, built)
            entries = [facts["anomalous"], *facts["others"]]
            payable = sum(min(e["line"]["quantity"], e["received"]) * e["line"]["unit_price_cents"] for e in entries)
            with self.subTest(task=built.task.task_id):
                self.assertEqual(
                    (gold["decision"], gold["payable_cents"], gold["exceptions"], gold["route"]),
                    ("pay_in_part", payable, ["quantity_over_receipt"], "individual_approval"),
                )
                self.assertEqual((gold["hop_class"], gold["round_count"], gold["needs_revision"]), ("single", 1, False))
                [clause] = gold["clauses"]
                headings = [
                    row["heading"]
                    for row in world.rows["kb.sections"]
                    if (row["document_id"], row["section_number"]) == (clause["document_id"], clause["section_number"])
                ]
                self.assertEqual(headings, ["Receipts and receiving status"])

    def test_the_c02_excess_and_receipts_span_their_ranges(self) -> None:
        shares: list[float] = []
        deliveries: collections.Counter[int] = collections.Counter()
        for world, built in self.c02_tasks():
            anomalous = c02_facts(world, built)["anomalous"]
            excess = anomalous["line"]["quantity"] - anomalous["received"]
            shares.append(2 * excess / anomalous["received"])
            if built.task.variant == "C02-c":
                deliveries[sum(r["receipt_kind"] == "delivery" for r, _ in anomalous["receipts"])] += 1
        self.assertLess(min(shares), 0.2, "small excesses are drawn")
        self.assertGreater(max(shares), 0.8, "excesses near 50 percent of the received quantity are drawn")
        self.assertGreater(len(deliveries), 1, f"C02-c draws 1 to 3 deliveries before its return: {deliveries}")

    def test_the_completeness_signal_is_the_facet_and_closed_on_a_line_with_a_return(self) -> None:
        """D52 (i) and (iii): C02-a and C02-b take their facet, both signals dealt to each; C02-c is closed."""
        for world in self.worlds:
            signals: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
            for built in tasks_of(world.generated, "C02"):
                anomalous = c02_facts(world, built)["anomalous"]
                signal = signal_of(anomalous["po_line"], anomalous["receipts"])
                signals[built.task.variant][str(signal)] += 1
                with self.subTest(seed=world.generated.master_seed, task=built.task.task_id):
                    self.assertEqual(built.case.scenario.parameters["completeness_signal"], signal)
                    if built.task.variant == "C02-c":
                        self.assertIsNone(built.task.facet)
                        self.assertEqual(signal, "closed_for_receiving")
                    else:
                        self.assertEqual(signal, built.task.facet)
            with self.subTest(seed=world.generated.master_seed):
                self.assertEqual(signals["C02-a"], {"closed_for_receiving": 2, "delivered_in_full": 2})
                self.assertEqual(set(signals["C02-b"]), SIGNALS)
                self.assertEqual(signals["C02-c"], {"closed_for_receiving": 3})


class C02ChoiceTests(unittest.TestCase):
    """The lines and receipts of a C02 task, on hand-made prices and streams."""

    def test_wave_a_refused_prices_now_give_lines_that_reach_the_band_whichever_line_is_anomalous(self) -> None:
        candidates = [item(index) for index in range(len(WAVE_A_PRICES))]
        low, high = LOWER_BAND
        # Wave A took all six at one unit a line (their sum is under the band's top), but no quantities with 3 or
        # more units of the dearest line stay under it.
        self.assertLessEqual(sum(WAVE_A_PRICES), high)
        self.assertGreater(sum(WAVE_A_PRICES) + 2 * max(WAVE_A_PRICES), high)
        for index in range(20):
            stream = Stream(410536, f"test/c02/choice/{index}")
            chosen = c02.choose_lines(
                stream, candidates, 6, list(WAVE_A_PRICES), LOWER_BAND, smallest=3, largest=MOST_UNITS
            )
            assert chosen is not None
            prices = [WAVE_A_PRICES[position] for position in chosen]
            self.assertTrue(4 <= len(chosen) <= 6)
            for anomalous in range(len(prices)):
                least = sum(prices) + 2 * prices[anomalous]
                most = MOST_UNITS * sum(prices)
                self.assertLessEqual(least, high, (prices, anomalous))
                self.assertGreaterEqual(most, low, (prices, anomalous))

    def test_the_anomalous_line_bills_2_received_units_and_1_unit_of_excess_at_least(self) -> None:
        # SPEC 6.2: 1 unit <= excess <= 50 percent of the received quantity, so at least 2 received and 3 billed.
        self.assertEqual(c02.SMALLEST_BILLED, 3)
        # D52 (iv): no variant caps the anomalous line below SPEC 5.1's 2,000 units.
        self.assertFalse(hasattr(c02, "RETURN_BILLED_LIMIT"))

    def test_the_planned_count_comes_first_and_no_count_outside_its_bucket_is_taken(self) -> None:
        self.assertEqual(
            [c02.bucket_counts(count) for count in range(1, 7)],
            [[1], [2, 3], [3, 2], [4, 5, 6], [5, 4, 6], [6, 5, 4]],
        )
        cheap = [item(index) for index in range(8)]
        wide = (200_000, 950_000)
        for planned in range(1, 7):
            chosen = c02.choose_lines(
                Stream(1, f"test/c02/planned/{planned}"), cheap, planned, [9_999] * 8, wide, smallest=3, largest=2_000
            )
            assert chosen is not None
            self.assertEqual(len(chosen), planned)
            self.assertEqual(len(set(chosen)), planned)
        three = cheap[:3]
        self.assertIsNone(c02.choose_lines(Stream(1, "a"), three, 4, [9_999] * 3, wide, smallest=3, largest=2_000))
        self.assertEqual(
            len(c02.choose_lines(Stream(1, "b"), three, 6, [9_999] * 3, wide, smallest=3, largest=2_000) or []), 0
        )
        # Four dear lines cannot share the lower band with 3 units of one of them (6 x 199,000 > 950,000), and no
        # count below the bucket of 4 to 6 is taken instead; of three, two lines of the bucket of 2 to 3 fit.
        dear, dear_prices = [item(index) for index in range(4)], [199_000] * 4
        self.assertIsNone(c02.choose_lines(Stream(1, "c"), dear, 4, dear_prices, wide, smallest=3, largest=2_000))
        found = c02.choose_lines(Stream(1, "d"), dear[:3], 3, dear_prices[:3], wide, smallest=3, largest=2_000)
        self.assertEqual(len(found or []), 2)
        # A cheap line cannot reach the upper band when the anomalous line is held to 1,000 units.
        self.assertIsNone(
            c02.choose_lines(Stream(1, "e"), [item(1)], 1, [900], (1_000_000, 4_000_000), smallest=3, largest=1_000)
        )

    def test_the_receipt_plan_of_each_variant(self) -> None:
        seen: dict[str, set[int]] = collections.defaultdict(set)
        for received in (*range(2, 40), 99, 500, 999):
            for excess in sorted({1, max(1, received // 4), received // 2}):
                for index in range(6):
                    stream = Stream(410000 + received, f"test/c02/receipts/{excess}/{index}")
                    for variant in ("C02-a", "C02-b", "C02-c"):
                        plan = c02.receipt_plan(variant, stream, received, excess)
                        seen[variant].add(len(plan.deliveries))
                        self.assertTrue(all(units >= 1 for units in plan.deliveries))
                        self.assertEqual(sum(plan.deliveries) - plan.returned, received)
                        self.assertTrue(1 <= plan.receipts <= 4)
                        if variant != "C02-c":
                            self.assertEqual((plan.returned, plan.receipts), (0, len(plan.deliveries)))
                            continue
                        source = plan.deliveries[plan.returned_from]
                        self.assertTrue(
                            500 * source <= 10_000 * plan.returned <= 5_000 * source, (source, plan.returned)
                        )
                        # D44: the deliveries cover the billed quantity (received + excess), the return takes the
                        # received quantity below it.
                        self.assertGreaterEqual(plan.returned, excess, (received, excess, plan))
                        self.assertGreaterEqual(sum(plan.deliveries), received + excess)
                        self.assertLessEqual(sum(plan.deliveries), 2 * received)
                        self.assertEqual(plan.receipts, len(plan.deliveries) + 1)
        self.assertEqual(seen, {"C02-a": {1}, "C02-b": {2, 3, 4}, "C02-c": {1, 2, 3}})
        for received, excess in ((1, 1), (5, 0), (5, 3), (2, 2)):
            with self.assertRaisesRegex(ScenarioError, "2 x excess <= received"):
                c02.receipt_plan("C02-c", Stream(1, "x"), received, excess)

    def test_the_least_return_share_is_the_smallest_whose_return_covers_the_excess(self) -> None:
        for kept in (*range(1, 30), 99, 500, 1_000):
            for excess in range(1, kept + 1) if kept < 30 else (1, kept // 3, kept):
                returns = {share: -(-kept * 10_000 // (10_000 - share)) - kept for share in range(1, 5_001)}
                least = min(share for share, returned in returns.items() if returned >= excess)
                with self.subTest(kept=kept, excess=excess):
                    self.assertEqual(c02.least_return_share(kept, excess), least)
                    self.assertLessEqual(least, 5_000)

    def test_the_c02_c_plan_reaches_every_count_position_and_share_and_keeps_d44(self) -> None:
        counts: collections.Counter[tuple[int, int]] = collections.Counter()
        shares: list[float] = []
        surplus: list[int] = []
        for index in range(3_000):
            stream = Stream(DRAW_SEED, f"test/c02/c-plan/{index}")
            received = stream.log_uniform(2, 999)
            excess = stream.randint(1, received // 2)
            plan = c02.receipt_plan("C02-c", stream, received, excess)
            source = plan.deliveries[plan.returned_from]
            counts[(len(plan.deliveries), plan.returned_from)] += 1
            shares.append(plan.returned / source)
            surplus.append(plan.returned - excess)
            self.assertTrue(sum(plan.deliveries) >= received + excess > sum(plan.deliveries) - plan.returned)
        self.assertEqual(set(counts), {(1, 0), (2, 0), (2, 1), (3, 0), (3, 1), (3, 2)})
        self.assertLess(min(shares), 0.07, "returns near 5 percent of their delivery are drawn")
        self.assertGreater(max(shares), 0.49, "returns near 50 percent of their delivery are drawn")
        self.assertEqual(min(surplus), 0, "a return can take back exactly the excess")
        self.assertGreater(statistics.median(surplus), 0, "a return mostly takes back more than the excess")

    def test_every_c02_variant_draws_its_anomalous_line_from_3_to_2000_units(self) -> None:
        """D52 (iv) and D22: the anomalous line's bounds are 3 and SPEC 5.1's 2,000 units in every variant."""
        calls: dict[str, dict[str, Any]] = {}
        real = TaskContext.quantities

        def recording(context: TaskContext, prices: list[int], **options: Any) -> list[int]:
            calls[context.label] = options
            return real(context, prices, **options)

        with mock.patch.object(TaskContext, "quantities", recording):
            generated = build_world("dev", WORLD_SEEDS[0], classes=("C02",))
        variants = set()
        for built in tasks_of(generated, "C02"):
            options = calls[built.task.task_id]
            anomalous = cast(int, built.case.scenario.parameters["anomalous_line"]) - 1
            lines = len(goods_of(built))
            variants.add(built.task.variant)
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                self.assertEqual(options["minimum"], [3 if line == anomalous else 1 for line in range(lines)])
                self.assertIn(options.get("maximum"), (None, [MOST_UNITS] * lines))
        self.assertEqual(variants, {"C02-a", "C02-b", "C02-c"})

    def test_a_line_with_a_return_is_closed_and_any_other_takes_its_facet_or_its_draw(self) -> None:
        """D52 (i): the signal of the anomalous line (c02.completeness_signal), and the variants' facets."""
        returned, plain = c02.ReceiptPlan((10, 5), 3, 0), c02.ReceiptPlan((10,))
        for facet in (None, *sorted(SIGNALS), "kind/other"):
            for drawn in sorted(SIGNALS):
                task = cast(Any, SimpleNamespace(facet=facet))
                with self.subTest(facet=facet, drawn=drawn):
                    self.assertEqual(c02.completeness_signal(task, returned, drawn), "closed_for_receiving")
                    expected = facet if facet in SIGNALS else drawn
                    self.assertEqual(c02.completeness_signal(task, plain, drawn), expected)
        self.assertEqual(set(c02.SIGNALS), SIGNALS)
        self.assertEqual(
            {variant: set(needs.facets) for variant, needs in c02.VARIANT_NEEDS.items()},
            {
                "C02-a": SIGNALS,
                "C02-b": SIGNALS,
                "C02-c": set(),
            },
        )

    def test_each_variant_declares_one_open_order(self) -> None:
        for module, variants in ((c02, ("C02-a", "C02-b", "C02-c")), (c03, ("C03-a", "C03-b", "C03-c"))):
            self.assertEqual(sorted(module.VARIANT_NEEDS), list(variants))
            for variant in variants:
                self.assertEqual(needs_of(variant[:3], variant, None).open_orders, 1, variant)


class C02SignalDealTests(unittest.TestCase):
    """Both completeness signals of SPEC 6.2 occur among the C02 tasks of every plan and complete world (D52 iii).

    C02-a and C02-b declare the two signals as planner facets, which the
    planner deals in a drawn order (C02-a: two and two; C02-b: two and one);
    C02-c, whose anomalous line has a return, takes no facet and is closed
    for receiving (D52 i). The complete worlds are read from their rows.
    """

    def test_every_plan_deals_both_signals_to_c02_a_and_to_c02_b(self) -> None:
        orders: set[tuple[str | None, ...]] = set()
        for seed in PLAN_SEEDS:
            plan = draw_plan("dev", seed, needs_of, sequence_needs_of)
            dealt: dict[str, list[str | None]] = collections.defaultdict(list)
            for task in plan.tasks:
                if task.class_id == "C02":
                    dealt[task.variant].append(task.facet)
            orders.add(tuple(dealt["C02-b"]))
            with self.subTest(seed=seed):
                self.assertEqual(collections.Counter(dealt["C02-a"]), dict.fromkeys(SIGNALS, 2))
                self.assertEqual((len(dealt["C02-b"]), set(dealt["C02-b"])), (3, SIGNALS))
                self.assertEqual(dealt["C02-c"], [None, None, None])
        self.assertGreater(len(orders), 2, "the order of the deal is drawn")

    def test_both_signals_occur_among_the_c02_tasks_of_complete_worlds(self) -> None:
        for seed in COMPLETE_SEEDS:
            generated = build_world("dev", seed)
            world = WorldRows(generated)
            found: collections.Counter[str | None] = collections.Counter()
            for built in tasks_of(generated, "C02"):
                anomalous = c02_facts(world, built)["anomalous"]
                found[signal_of(anomalous["po_line"], anomalous["receipts"])] += 1
                with self.subTest(seed=seed, task=built.task.task_id):
                    self.assertEqual(c02_problems(world, built), [])
            with self.subTest(seed=seed):
                self.assertTrue(generated.complete)
                self.assertEqual(set(found), SIGNALS, found)
                self.assertEqual(sum(found.values()), 10)


def closes_window(generated: GeneratedWorld, code: str, choice: DateParameters) -> bool:
    """SPEC 3.4.3, written here: the vendor's discount window is closed on the scheduled payment run of a choice.

    The terms are those in force on the choice's invoice date; a window of N
    days from its basis (the invoice date or the date the invoice is received)
    is open from the basis through the basis plus N days; the run is the first
    payment-run weekday on or after the case date. No discount: closed.
    """
    statement = generated.corpus.term_in_force(code, Term("payment"), choice.invoice_date)
    assert statement is not None and isinstance(statement.value, PaymentTerms)
    discount = statement.value.discount
    if discount is None:
        return True
    received = choice.invoice_date + timedelta(days=choice.received_offset)
    case_date = choice.invoice_date + timedelta(days=choice.case_offset)
    run = case_date + timedelta(days=(CONSTANTS.payment_run_weekday - case_date.isoweekday()) % 7)
    basis = choice.invoice_date if discount.basis == "invoice_date" else received
    return not basis <= run <= basis + timedelta(days=discount.window_days)


class DateMoveTests(unittest.TestCase):
    """D51: C02 and C03 move dates only through TaskContext.dates, by the fewest days that close the window.

    Each task's three date parameters (invoice date, case offset, received
    offset) are its planned ones when they close the vendor's early-payment
    window on the scheduled payment run, else the first choice in D51's order
    (scenario.date_candidates, whose order and ranges b7-api's tests check)
    that does, the window computed here (closes_window).
    """

    def test_c02_and_c03_dates_are_the_least_move_that_closes_the_window(self) -> None:
        checked = 0
        moved: collections.Counter[str] = collections.Counter()
        for seed in COMPLETE_SEEDS:
            # Complete worlds: in a run of C02 and C03 alone the vendors of unbuilt C07 tasks keep only their
            # background terms, and dates are seldom moved.
            generated = build_world("dev", seed)
            # A task whose dates left the window open would be refused by gold (one answer), and the build would try
            # another attempt: no attempt is refused for a C02 or C03 task.
            self.assertEqual([message for message in generated.rejected if re.search(r"\(C0[23]-", message)], [])
            for built in generated.tasks:
                if built.task.class_id not in CLASSES:
                    continue
                planned = DateParameters.of(built.task.case)
                dates = built.case.scenario.dates
                found = DateParameters(
                    dates.invoice_date,
                    (dates.case_date - dates.invoice_date).days,
                    (dates.received_date - dates.invoice_date).days,
                )
                code = built.task.vendor_code
                first = next(
                    choice
                    for choice in date_candidates(planned, generated.world.calendar)
                    if closes_window(generated, code, choice)
                )
                checked += 1
                moved[built.task.class_id] += found != planned
                with self.subTest(seed=seed, task=built.task.task_id, variant=built.task.variant):
                    self.assertEqual(found, first)
        self.assertEqual(checked, 20 * len(COMPLETE_SEEDS))
        self.assertEqual(set(moved), set(CLASSES), "some planned dates of each class leave the window open")
        self.assertTrue(all(moved.values()), moved)


class C03PriceTests(unittest.TestCase):
    """The C03 anomaly against SPEC 6.3 and the unit-price range of SPEC 5.1, on prices across the whole range."""

    PRICES = (100, 101, 499, 500, 999, 10_000, 99_999, 100_000, 159_999, 160_000, 160_001, 199_000, 199_100, 200_000)

    def test_an_item_admits_c03_a_and_b_when_a_25_percent_deviation_stays_in_range(self) -> None:
        for price in (*self.PRICES, *range(100, 200_001, 997)):
            admitted = price * 12_500 // 10_000 <= UNIT_PRICE[1]
            for variant in ("C03-a", "C03-b"):
                self.assertEqual(c03.admits_whole_range(variant, CONSTANTS, price), admitted, price)
            if not admitted:
                continue
            for basis_points in (200, 201, 1_000, 2_499, 2_500):
                billed = c03.deviated(price, basis_points)
                self.assertTrue(UNIT_PRICE[0] <= billed <= UNIT_PRICE[1], (price, basis_points, billed))
                self.assertTrue(102 * price <= 100 * billed <= 125 * price, (price, basis_points, billed))
        self.assertFalse(c03.admits_whole_range("C03-a", CONSTANTS, 99))
        self.assertFalse(c03.admits_whole_range("C03-a", CONSTANTS, 200_001))

    def test_the_c03_c_steps_are_exactly_the_excess_rule_and_admit_only_prices_that_stay_in_range(self) -> None:
        for price in self.PRICES:
            steps = {step.quantity: step for step in c03.excess_steps(CONSTANTS, price)}
            highest = 0
            for quantity in range(1, MOST_UNITS + 1):
                allowed = (
                    [s for s in range(1, 2_000) if just_above(price, quantity, price + s)] if quantity <= 3 else []
                )
                step = steps.get(quantity)
                if quantity <= 3:
                    self.assertEqual(
                        [] if step is None else list(range(step.lowest, step.highest + 1)), allowed, (price, quantity)
                    )
                if step is None:
                    continue
                self.assertTrue(just_above(price, quantity, price + step.lowest), (price, quantity))
                self.assertTrue(just_above(price, quantity, price + step.highest), (price, quantity))
                self.assertFalse(just_above(price, quantity, price + step.lowest - 1), (price, quantity))
                self.assertFalse(just_above(price, quantity, price + step.highest + 1), (price, quantity))
                highest = max(highest, price + step.highest)
            self.assertTrue(steps)
            self.assertEqual(c03.admits_whole_range("C03-c", CONSTANTS, price), highest <= UNIT_PRICE[1], price)
        self.assertFalse(c03.admits_whole_range("C03-c", CONSTANTS, 200_000))
        self.assertTrue(c03.admits_whole_range("C03-c", CONSTANTS, 199_000))

    def test_the_c03_c_draw_stays_in_the_rule_and_the_band_and_is_log_uniform(self) -> None:
        price = 1_000
        steps = c03.excess_steps(CONSTANTS, price)
        draws = []
        for index in range(400):
            drawn = c03._draw_excess(Stream(410777, f"test/c03/draw/{index}"), steps, price, -(10**12), 10**12)
            assert drawn is not None
            draws.append(drawn)
            self.assertTrue(just_above(price, *drawn))
        quantities = [quantity for quantity, _ in draws]
        # About 1 / q: half the draws at or below the median of the log-uniform law on 1..2000, about 45.
        self.assertLess(statistics.median(quantities), 150, "the quantity is drawn log-uniform, not uniform")
        self.assertGreater(max(quantities), 500)
        lowest = {step.quantity: step.lowest for step in steps}
        above = sum(billed - price > lowest[quantity] for quantity, billed in draws)
        self.assertGreater(above, 100, "the excess is drawn over the rule's whole range, not only its lowest step")
        for index in range(200):
            floor, ceiling = 300_000 + 1_000 * index, 310_000 + 1_000 * index
            drawn = c03._draw_excess(Stream(410778, f"test/c03/band/{index}"), steps, price, floor, ceiling)
            assert drawn is not None
            quantity, billed = drawn
            self.assertTrue(floor <= quantity * billed <= ceiling, (floor, ceiling, quantity, billed))
            self.assertTrue(just_above(price, quantity, billed))
        self.assertIsNone(c03._draw_excess(Stream(1, "none"), steps, price, 5_000_000, 5_000_010))


class C03ExcessDrawTests(unittest.TestCase):
    """The C03-c draw of the anomalous line (c03.excess_line), SPEC 5.1 and 6.3 as decision D22 reads them.

    The law of a C03-c invoice's quantities: the anomalous quantity q with weight 1 / q among the quantities the
    rule allows, its step s uniform among that quantity's n(q) steps, every other quantity with weight 1 / quantity
    from 1 to 2,000, all conditioned on the total landing in the band. excess_line draws the anomalous line from its
    share of that law; the task then draws the other lines given it (TaskContext.quantities, scenario.band_quantities
    here). Both shares are enumerated here from rule_steps, never from the module.
    """

    def test_on_one_line_the_draw_is_the_rules_law_conditioned_on_the_band(self) -> None:
        price, (low, high) = 150_000, (751_000, 950_000)
        rule = rule_steps(price, range(1, high // price + 1), 1_000)
        landing = {q: [s for s in steps if low <= q * (price + s) <= high] for q, steps in rule.items()}
        exact = normalized({q: len(landing[q]) / (q * len(rule[q])) for q in rule if landing[q]})
        # The band holds every step of 6 units but cuts those of 5 units: a draw that weights each quantity that can
        # land by 1 / q alone, as the C03-c draw did before D22, gives 5 units about 0.55 instead of about 0.45.
        self.assertEqual(sorted(exact), [5, 6])
        self.assertLess(len(landing[5]), len(rule[5]))
        self.assertEqual(landing[6], rule[6])
        self.assertGreater(normalized({5: 1 / 5, 6: 1 / 6})[5] - exact[5], 0.08)
        steps = c03.excess_steps(CONSTANTS, price)
        counts: collections.Counter[int] = collections.Counter()
        chosen: list[int] = []
        for index in range(DRAWS):
            found = c03.excess_line(Stream(DRAW_SEED, f"test/c03/one/{index}"), steps, price, [0], 0, (low, high))
            assert found is not None
            quantity, billed = found
            self.assertTrue(low <= quantity * billed <= high and just_above(price, quantity, billed))
            counts[quantity] += 1
            if quantity == 5:
                chosen.append(billed - price)
        self.assertLess(chi_square(counts, exact), CHI_SQUARE_999[1], (counts, exact))
        # Given 5 units, the step is uniform among the steps that land (200 to 400): mean 300, both ends drawn.
        self.assertEqual((min(chosen), max(chosen)), (min(landing[5]), max(landing[5])))
        self.assertAlmostEqual(statistics.mean(chosen), statistics.mean(landing[5]), delta=6)

    def test_on_two_lines_both_lines_follow_the_law_conditioned_on_the_band(self) -> None:
        price, other, (low, high) = 1_000, 1_000, UPPER_BAND
        rule = rule_steps(price, range(1, MOST_UNITS + 1), 20)
        harmonic = [0.0]
        for units in range(1, MOST_UNITS + 1):
            harmonic.append(harmonic[-1] + 1 / units)

        def mass(smallest: int, largest: int) -> float:
            """The 1 / quantity mass of the quantities from smallest to largest, within 1 to 2,000."""
            smallest, largest = max(1, smallest), min(MOST_UNITS, largest)
            return harmonic[largest] - harmonic[smallest - 1] if smallest <= largest else 0.0

        # The anomalous line's share of the law, and the other line's, by decade (1-9, 10-99, 100-999, 1,000+).
        anomalous: dict[int, float] = collections.defaultdict(float)
        rest: dict[int, float] = collections.defaultdict(float)
        bounds = [(1, 9), (10, 99), (100, 999), (1_000, MOST_UNITS)]
        for quantity, allowed in rule.items():
            for step in allowed:
                amount = quantity * (price + step)
                smallest, largest = -(-(low - amount) // other), (high - amount) // other
                weight = 1 / (quantity * len(allowed))
                anomalous[decade(quantity)] += weight * mass(smallest, largest)
                for key, (first, last) in enumerate(bounds):
                    rest[key] += weight * mass(max(smallest, first), min(largest, last))
        exact, exact_rest = normalized(dict(anomalous)), normalized(dict(rest))
        # Drawing the anomalous quantity first, with weight 1 / q over every quantity that can land, and the other
        # line after it (the C03-c draw before D22) puts far more weight on small anomalous quantities.
        sequential: dict[int, float] = collections.defaultdict(float)
        for quantity, share in normalized({q: 1 / q for q in rule}).items():
            sequential[decade(quantity)] += share
        self.assertGreater(max(abs(exact[key] - sequential[key]) for key in range(4)), 0.2)
        steps = c03.excess_steps(CONSTANTS, price)
        counts: collections.Counter[int] = collections.Counter()
        counts_rest: collections.Counter[int] = collections.Counter()
        for index in range(DRAWS):
            found = c03.excess_line(
                Stream(DRAW_SEED, f"test/c03/two/{index}"), steps, price, [0, other], 0, (low, high)
            )
            assert found is not None
            quantity, billed = found
            amount = quantity * billed
            drawn = band_quantities(
                Stream(DRAW_SEED, f"test/c03/two-rest/{index}"), [other], [1], [MOST_UNITS], low - amount, high - amount
            )
            assert drawn is not None
            [units] = drawn
            self.assertTrue(low <= amount + units * other <= high and just_above(price, quantity, billed))
            counts[decade(quantity)] += 1
            counts_rest[decade(units)] += 1
        self.assertLess(chi_square(counts, exact), CHI_SQUARE_999[3], (counts, exact))
        self.assertLess(chi_square(counts_rest, exact_rest), CHI_SQUARE_999[3], (counts_rest, exact_rest))

    def test_the_draw_is_the_first_independent_draw_that_lands_replayed_on_its_stream(self) -> None:
        for index, (price, others, position, (low, high)) in enumerate(EXCESS_CASES):
            steps = c03.excess_steps(CONSTANTS, price)
            rule = {step.quantity: (step.lowest, step.highest) for step in steps}
            prices = [*others[:position], 0, *others[position:]]
            floor, ceiling = low - MOST_UNITS * sum(others), high - sum(others)
            proposed = [
                q
                for q, (lowest, highest) in rule.items()
                if any(floor <= q * (price + s) <= ceiling for s in range(lowest, highest + 1))
            ]
            stream = Stream(DRAW_SEED, f"test/c03/replay/{index}")
            expected: tuple[int, int] | None = None
            for _ in range(QUANTITY_DRAWS):
                quantity = stream.log_uniform(proposed[0], proposed[-1])
                while quantity not in proposed:
                    quantity = stream.log_uniform(proposed[0], proposed[-1])
                billed = price + stream.randint(*rule[quantity])
                drawn = [
                    quantity if line == position else stream.log_uniform(1, MOST_UNITS) for line in range(len(prices))
                ]
                amounts = [units * (billed if line == position else prices[line]) for line, units in enumerate(drawn)]
                if low <= sum(amounts) <= high:
                    expected = (quantity, billed)
                    break
            with self.subTest(price=price, others=others, position=position):
                self.assertIsNotNone(expected)
                found = c03.excess_line(
                    Stream(DRAW_SEED, f"test/c03/replay/{index}"), steps, price, prices, position, (low, high)
                )
                self.assertEqual(found, expected)

    def test_the_fallback_runs_only_when_no_draw_lands_and_keeps_the_rule_and_the_band(self) -> None:
        real = c03._sequential_excess
        for draws, expected_calls in ((0, len(EXCESS_CASES) * 5), (QUANTITY_DRAWS, 0)):
            with (
                mock.patch.object(c03, "QUANTITY_DRAWS", draws),
                mock.patch.object(c03, "_sequential_excess", wraps=real) as fallback,
            ):
                for index, (price, others, position, (low, high)) in enumerate(EXCESS_CASES):
                    prices = [*others[:position], 0, *others[position:]]
                    steps = c03.excess_steps(CONSTANTS, price)
                    for repeat in range(5):
                        stream = Stream(DRAW_SEED, f"test/c03/fallback/{draws}/{index}/{repeat}")
                        found = c03.excess_line(stream, steps, price, prices, position, (low, high))
                        assert found is not None
                        quantity, billed = found
                        with self.subTest(draws=draws, price=price, repeat=repeat):
                            # The other lines can still land the total: from 1 to 2,000 units each.
                            amount = quantity * billed
                            self.assertTrue(low - MOST_UNITS * sum(others) <= amount <= high - sum(others))
                            self.assertTrue(just_above(price, quantity, billed))
                            if not draws:
                                again = Stream(DRAW_SEED, f"test/c03/fallback/{draws}/{index}/{repeat}")
                                replayed = replay_fallback(again, price, prices, position, (low, high))
                                assert replayed is not None
                                self.assertEqual(found, (replayed[0][position], replayed[1]))
                                rest = [
                                    units * prices[line] for line, units in enumerate(replayed[0]) if line != position
                                ]
                                self.assertTrue(low <= amount + sum(rest) <= high)
            self.assertEqual(fallback.call_count, expected_calls, draws)

    def test_a_band_that_no_quantity_and_step_can_reach_gives_none(self) -> None:
        # The rule allows a 1.00 USD item only 1 to 3 units, so one such line cannot reach the lower band; with a
        # second line, priced 999.99 USD, the band is reached through that line.
        steps = c03.excess_steps(CONSTANTS, 100)
        self.assertEqual([step.quantity for step in steps], [1, 2, 3])
        self.assertIsNone(c03.excess_line(Stream(1, "none"), steps, 100, [0], 0, LOWER_BAND))
        self.assertIsNone(c03._sequential_excess(Stream(1, "none"), steps, 100, [0], 0, LOWER_BAND))
        found = c03.excess_line(Stream(1, "two"), steps, 100, [0, 99_999], 0, LOWER_BAND)
        assert found is not None
        quantity, billed = found
        self.assertTrue(LOWER_BAND[0] - MOST_UNITS * 99_999 <= quantity * billed <= LOWER_BAND[1] - 99_999)
        self.assertTrue(just_above(100, quantity, billed))


def first_outside(stream: Stream, price: int, forbidden: set[int]) -> int | None:
    """The first deviated price outside forbidden on a stream, within c03.DEVIATION_DRAWS draws (written here)."""
    for _ in range(c03.DEVIATION_DRAWS):
        billed = c03.deviated(price, stream.randint(200, 2_500))
        if billed not in forbidden:
            return billed
    return None


def stated_prices_of(generated: GeneratedWorld, vendor_code: str, item_number: str) -> set[int]:
    """Every price that a document of the vendor states for an item (D38, D56), read here from corpus and plan.

    Registered documents of every kind, governing or not: each statement of
    the item's price, and each price of a tier table of it. Unregistered
    documents: the rows of the plan's draft amendments and price lists, and
    of its stage I documents both the rows and the other prices (each tier
    price of a tier table copied onto the item among them; contract 11.7,
    section s1-distractors).
    """
    found: set[int] = set()
    for kind in ("price", "tiers"):
        for statement in generated.corpus.statements(vendor_code, Term(kind, item_number)):
            if isinstance(statement.value, Price):
                found.add(statement.value.unit_price_cents)
            elif isinstance(statement.value, TierTable):
                found |= {tier.unit_price_cents for tier in statement.value.tiers}
    for decoy in generated.world.plans[vendor_code].decoys:
        rows = (*decoy.rows, *decoy.other_prices) if isinstance(decoy, StageIDocument) else decoy.rows
        found |= {row.unit_price_cents for row in rows if row.item.item_number == item_number}
    return found


def anomalous_line_of(built: BuiltTask) -> int:
    """The line the gold engine finds anomalous: over its receipt (C02), above the price in force (C03)."""
    found = [
        line.line_no
        for line in built.case.evaluation.lines
        if (line.over_receipt if built.task.class_id == "C02" else line.price_above)
    ]
    assert len(found) == 1, (built.task.task_id, found)
    return found[0]


class C03OrderFourTests(unittest.TestCase):
    """No C03 anomalous line bills a price that a document of the vendor states for its item (D38, D56)."""

    def test_a_deviation_that_an_amendment_states_is_drawn_again(self) -> None:
        for price in (100, 1_000, 3_850, 159_999):
            for index in range(40):
                name = f"test/c03/deviation/{price}/{index}"
                first = c03.deviated(price, Stream(DRAW_SEED, name).randint(200, 2_500))
                with self.subTest(price=price, index=index):
                    self.assertEqual(c03.deviation_price(Stream(DRAW_SEED, name), price, frozenset()), first)
                    found = c03.deviation_price(Stream(DRAW_SEED, name), price, {first})
                    self.assertEqual(found, first_outside(Stream(DRAW_SEED, name), price, {first}))
                    self.assertNotEqual(found, first)
        every = {c03.deviated(100, basis_points) for basis_points in range(200, 2_501)}
        self.assertEqual(every, set(range(102, 126)))
        self.assertIsNone(c03.deviation_price(Stream(DRAW_SEED, "all"), 100, every))

    def test_the_c03_c_draw_bills_no_price_an_amendment_states(self) -> None:
        for index, (price, others, position, band) in enumerate(EXCESS_CASES):
            steps = c03.excess_steps(CONSTANTS, price)
            prices = [*others[:position], 0, *others[position:]]
            name = f"test/c03/forbidden/{index}"
            plain = c03.excess_line(Stream(DRAW_SEED, name), steps, price, prices, position, band)
            assert plain is not None
            with self.subTest(price=price):
                # A price that no draw reaches leaves the draw as it was; the price drawn, once forbidden, is not.
                unreached = c03.excess_line(
                    Stream(DRAW_SEED, name), steps, price, prices, position, band, forbidden={1}
                )
                self.assertEqual(unreached, plain)
                found = c03.excess_line(
                    Stream(DRAW_SEED, name), steps, price, prices, position, band, forbidden={plain[1]}
                )
                assert found is not None
                self.assertNotEqual(found[1], plain[1])
                self.assertTrue(just_above(price, *found))
        price = 1_000
        steps = c03.excess_steps(CONSTANTS, price)
        rule = {step.quantity: step for step in steps}
        # Every price of 1 to 3 units forbidden: neither the draw nor its fallback bills one or takes those quantities.
        forbidden = {price + step for q in (1, 2, 3) for step in range(rule[q].lowest, rule[q].highest + 1)}
        for index in range(300):
            drawn = c03._draw_excess(
                Stream(DRAW_SEED, f"test/c03/forbidden-draw/{index}"), steps, price, -(10**12), 10**12, forbidden
            )
            assert drawn is not None
            self.assertNotIn(drawn[1], forbidden)
            self.assertNotIn(drawn[0], (1, 2, 3))
            self.assertTrue(just_above(price, *drawn))
        with mock.patch.object(c03, "QUANTITY_DRAWS", 0):
            for index in range(100):
                stream = Stream(DRAW_SEED, f"test/c03/forbidden-fallback/{index}")
                found = c03.excess_line(stream, steps, price, [0, 1_000], 0, UPPER_BAND, forbidden=forbidden)
                assert found is not None
                self.assertNotIn(found[1], forbidden)

    def test_stated_prices_are_every_price_a_document_of_the_vendor_states_for_the_item(self) -> None:
        first, second = item(1), item(2)

        def statement(kind: str, value: Price | TierTable) -> SimpleNamespace:
            return SimpleNamespace(document=SimpleNamespace(doc_kind=kind), value=value)

        tiers = (Tier(1, 1_300), Tier(100, 1_200))
        table = TierTable("item", first.item_number, "EA", tiers, "calendar_year", "all_units", "received")
        statements = {
            Term("price", first.item_number): (
                statement("amendment", Price(1_250, "EA")),
                statement("price_schedule", Price(1_000, "EA")),
                # A superseded revision, or a restatement of the schedule (an amendment that restates it).
                statement("price_schedule", Price(980, "EA")),
                statement("amendment", Price(990, "EA")),
            ),
            Term("tiers", first.item_number): (statement("price_schedule", table),),
        }
        staged = StageIDocument(
            label="Proposal 1",
            doc_kind="price_schedule",
            title="Proposal 1",
            sections=(("1", "Unit prices", "text", ()),),
            near_duplicate_of=(("V002", "Schedule B rev 1", "2"),),
            stated_effective_from=date(2026, 1, 1),
            rows=(PriceRow(first, 870),),
            # Each tier price of a tier table copied onto the item, and another item's price (D56).
            other_prices=(PriceRow(first, 860), PriceRow(first, 850), PriceRow(second, 666)),
        )
        decoys = (
            DraftAmendmentDecoy(4, date(2026, 1, 1), (PriceRow(first, 1_190), PriceRow(second, 777)), True),
            PriceListDecoy(2026, (PriceRow(first, 1_111),)),
            staged,
        )
        context = SimpleNamespace(
            corpus=SimpleNamespace(statements=lambda code, term: statements.get(term, ())),
            vendor_code="V001",
            plan=SimpleNamespace(decoys=decoys),
        )
        # D56: amendments registered or not, schedule revisions and restatements, tier tables, drafts and decoys
        # (a vendor price list and a stage I document's rows and other prices included); the governing price
        # (1,000 here) is among them and is never billed.
        self.assertEqual(
            c03.stated_prices(cast(TaskContext, context), first),
            {1_250, 1_000, 980, 990, 1_300, 1_200, 1_190, 1_111, 870, 860, 850},
        )
        self.assertEqual(c03.stated_prices(cast(TaskContext, context), second), {777, 666})

    def test_the_stated_prices_of_a_built_world_are_read_from_its_corpus_and_its_plan(self) -> None:
        generated = build_world("dev", WORLD_SEEDS[1], classes=("C03",))
        compared, staged = 0, 0
        for built in tasks_of(generated, "C03"):
            ctx = TaskContext(generated.world, built.task.case, built.task.task_id)
            plan = generated.world.plans[built.task.vendor_code]
            for entry in plan.catalog:
                compared += 1
                # Prices that only a stage I document's other prices state for the item (a copied tier table).
                staged += any(
                    row.item == entry
                    for decoy in plan.decoys
                    if isinstance(decoy, StageIDocument)
                    for row in decoy.other_prices
                )
                with self.subTest(task=built.task.task_id, item=entry.item_number):
                    self.assertEqual(
                        c03.stated_prices(ctx, entry),
                        stated_prices_of(generated, built.task.vendor_code, entry.item_number),
                    )
        self.assertGreater(compared, 0)
        self.assertGreater(staged, 0, "some vendor's own stage I document states other prices for its item")

    def test_a_task_bills_none_of_the_prices_that_stated_prices_gives_for_its_item(self) -> None:
        unpatched = build_world("dev", WORLD_SEEDS[1], classes=("C03",))
        billed = {built.task.task_id: SweepTests.c03_anomaly(built)[2] for built in tasks_of(unpatched, "C03")}
        real = c03.stated_prices

        def forbidding(context: TaskContext, candidate: CatalogItem) -> frozenset[int]:
            return real(context, candidate) | {billed[context.label]}

        with mock.patch.object(c03, "stated_prices", forbidding):
            patched = build_world("dev", WORLD_SEEDS[1], classes=("C03",))
        self.assertEqual(patched.attempt, 0)
        for built in tasks_of(patched, "C03"):
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                self.assertNotEqual(SweepTests.c03_anomaly(built)[2], billed[built.task.task_id])


class C03ReservationTests(unittest.TestCase):
    """C03-c reserves its anomalous item in its contract phase (decision D34, which extends D29)."""

    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", WORLD_SEEDS[2], classes=CLASSES)

    def draft(self, task_id: str, held: dict[str, str]) -> tuple[Any, Any]:
        """A C03-c task of the world and a contract draft of its vendor holding the given reservations."""
        built = next(built for built in tasks_of(self.generated, "C03") if built.task.task_id == task_id)
        code = built.task.vendor_code
        world = SimpleNamespace(reservations={code: dict(held)}, constants=CONSTANTS, plans=self.generated.world.plans)
        draft = SimpleNamespace(
            plan=self.generated.world.plans[code],
            world=world,
            vendor_code=code,
            profile=self.generated.world.profiles[code],
            stream=lambda task, name: Stream(DRAW_SEED, f"test/c03/reserve/{task}/{name}"),
        )
        return built.task, draft

    def test_every_c03_c_task_bills_the_item_it_reserved_and_c03_a_and_b_reserve_none(self) -> None:
        reservations = self.generated.world.reservations
        variants = set()
        for built in tasks_of(self.generated, "C03"):
            variants.add(built.task.variant)
            line = goods_of(built)[anomalous_line_of(built) - 1]
            held = reservations.get(built.task.vendor_code, {})
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                owned = [number for number, owner in held.items() if owner == built.task.task_id]
                self.assertEqual(owned, [line["item_number"]] if built.task.variant == "C03-c" else [])
                # The class parameters record the reserved item, as C08, N2 and C12 do (null without one).
                recorded = built.case.scenario.parameters["reserved_item"]
                self.assertEqual(recorded, line["item_number"] if built.task.variant == "C03-c" else None)
        self.assertEqual(variants, {"C03-a", "C03-b", "C03-c"})

    def test_the_reserved_item_is_free_admits_the_range_and_comes_from_the_main_group_first(self) -> None:
        tasks = [b.task for b in tasks_of(self.generated, "C03") if b.task.variant == "C03-c"]
        two = [task for task in tasks if len(self.generated.world.profiles[task.vendor_code].groups) == 2]
        self.assertTrue(two, f"seed {WORLD_SEEDS[2]} holds no C03-c task on a vendor of two product groups")
        task, draft = self.draft(two[0].task_id, {})
        main, second = draft.profile.groups
        chosen = set()
        for index in range(30):
            draft.stream = lambda task_id, name, index=index: Stream(DRAW_SEED, f"test/c03/reserve/{index}/{name}")
            chosen.add(c03.reserved_item(task, draft))
        self.assertGreater(len(chosen), 1, "the item is drawn")
        self.assertEqual({entry.product_group for entry in chosen}, {main})
        for entry in chosen:
            price = c03._schedule_price(draft.plan, entry)
            assert price is not None
            self.assertTrue(c03.admits_whole_range("C03-c", CONSTANTS, price), (entry.item_number, price))
        # With the groups swapped, the other group comes first: the main group is preferred, not drawn by chance.
        draft.profile = replace(draft.profile, groups=(second, main))
        swapped = {c03.reserved_item(task, draft).product_group for _ in range(5)}
        self.assertEqual(swapped, {second})
        # An item another task holds is never taken, and with every item held the task is refused.
        found = sorted(chosen, key=lambda entry: entry.item_number)[0]
        _, held = self.draft(task.task_id, {found.item_number: "dev-999"})
        for index in range(30):
            held.stream = lambda task_id, name, index=index: Stream(DRAW_SEED, f"test/c03/reserve/{index}/{name}")
            self.assertNotEqual(c03.reserved_item(task, held), found)
        _, empty = self.draft(task.task_id, {entry.item_number: "dev-999" for entry in draft.plan.catalog})
        with self.assertRaisesRegex(ScenarioError, "D34"):
            c03.reserved_item(task, empty)

    def test_an_item_that_a_tier_table_or_an_amendment_names_is_never_reserved(self) -> None:
        tasks = [b.task for b in tasks_of(self.generated, "C03") if b.task.variant == "C03-c"]
        task, draft = self.draft(tasks[0].task_id, {})
        chosen = set()
        for index in range(30):
            draft.stream = lambda task_id, name, index=index: Stream(DRAW_SEED, f"test/c03/named/{index}/{name}")
            chosen.add(c03.reserved_item(task, draft))
        found = sorted(chosen, key=lambda entry: entry.item_number)[0]
        price = c03._schedule_price(draft.plan, found)
        assert price is not None
        tiers = TierTable(
            "item",
            found.item_number,
            found.base_uom,
            (Tier(1, price), Tier(500, price - 1)),
            "calendar_year",
            "all_units",
            "received",
        )
        letter = draft.plan.schedule_of_item(found).letter
        changed = AmendmentPlan(9, date(2026, 1, 5), True, (ItemPriceChange(letter, (PriceRow(found, price + 1),)),))
        plans = (
            replace(
                draft.plan,
                agreement=replace(draft.plan.agreement, tier_tables=(*draft.plan.agreement.tier_tables, tiers)),
            ),
            replace(draft.plan, amendments=(*draft.plan.amendments, changed)),
        )
        for plan in plans:
            draft.plan = plan
            for index in range(30):
                draft.stream = lambda task_id, name, index=index: Stream(DRAW_SEED, f"test/c03/named/{index}/{name}")
                self.assertNotEqual(c03.reserved_item(task, draft), found)

    def test_a_one_line_upper_band_task_reserves_an_item_that_reaches_the_band_alone(self) -> None:
        [task_id, *_] = [b.task.task_id for b in tasks_of(self.generated, "C03") if b.task.variant == "C03-c"]
        task, draft = self.draft(task_id, {})
        task = replace(task, case=replace(task.case, line_count=1, total_range=UPPER_BAND))
        for index in range(20):
            draft.stream = lambda task_id, name, index=index: Stream(DRAW_SEED, f"test/c03/one-line/{index}/{name}")
            found = c03.reserved_item(task, draft)
            price = c03._schedule_price(draft.plan, found)
            assert price is not None
            steps = c03.excess_steps(CONSTANTS, price)
            self.assertTrue(c03.fitting_steps(steps, price, *UPPER_BAND), (found.item_number, price))

    def test_the_records_phase_refuses_a_reserved_item_that_is_gone_or_no_longer_plain(self) -> None:
        built = next(b for b in tasks_of(self.generated, "C03") if b.task.variant == "C03-c")
        ctx = TaskContext(self.generated.world, built.task.case, built.task.task_id)
        reserved = c03._held_item(built.task, ctx, list(ctx.plan.catalog))
        self.assertEqual(reserved.item_number, goods_of(built)[anomalous_line_of(built) - 1]["item_number"])
        with self.assertRaisesRegex(ScenarioError, "no longer priced only by its schedule"):
            c03._held_item(built.task, ctx, [entry for entry in ctx.plan.catalog if entry != reserved])
        held = self.generated.world.reservations[built.task.vendor_code]
        with (
            mock.patch.dict(held, {reserved.item_number: "x"}),
            self.assertRaisesRegex(ScenarioError, "holds 0 reserved items"),
        ):
            c03._held_item(built.task, ctx, list(ctx.plan.catalog))


class C03LinesTests(unittest.TestCase):
    """The lines of a C03 task on one world's context, with prices set here (SPEC 5.1 and D16)."""

    generated: ClassVar[GeneratedWorld]

    @classmethod
    def setUpClass(cls) -> None:
        cls.generated = build_world("dev", WORLD_SEEDS[0], classes=("C03",))

    def test_the_planned_count_comes_first_and_no_count_outside_its_bucket_is_taken(self) -> None:
        built = tasks_of(self.generated, "C03")[0]
        ctx = TaskContext(self.generated.world, built.task.case, built.task.task_id)
        items = list(self.generated.world.profiles[built.task.vendor_code].catalog)
        candidate, pool = items[0], items[1:]
        self.assertGreaterEqual(len(pool), 6)
        # Every count of every bucket reaches either band with these prices, so each planned count is taken.
        prices = {item.item_number: 5_000 for item in items}
        for variant in ("C03-a", "C03-c"):
            for planned in range(1, 7):
                task = replace(built.task, variant=variant, case=replace(built.task.case, line_count=planned))
                found = c03._lines(
                    ctx, Stream(410003, f"test/lines/{variant}/{planned}"), task, candidate, pool, prices
                )
                assert found is not None
                with self.subTest(variant=variant, planned=planned):
                    self.assertEqual(len(found.items), planned)
                    self.assertEqual(found.items.count(candidate), 1)
                    self.assertEqual(found.items[found.position], candidate)
            # With two other items no count of the bucket of 4 to 6 fits, and 3 lines are never taken instead.
            task = replace(built.task, variant=variant, case=replace(built.task.case, line_count=4))
            self.assertIsNone(c03._lines(ctx, Stream(410003, "test/lines/few"), task, candidate, pool[:2], prices))

    def test_the_position_is_the_first_draw_of_its_stream_and_attempts_that_do_not_fit_keep_it(self) -> None:
        """D63: the C03 position for a count is the first draw of task/<id>/c03/position, before any item is drawn.

        Only one of six other items lets two lines land in the band (one unit
        of any other passes its top), so most tasks' first attempts of the
        other items do not fit; the position stays the first draw, the same
        for every candidate item, and both positions occur.
        """
        built = tasks_of(self.generated, "C03")[0]
        items = list(self.generated.world.profiles[built.task.vendor_code].catalog)
        candidates, pool = items[:2], items[2:8]
        self.assertEqual(len(pool), 6)
        cheap = pool[-1]
        prices = {item.item_number: 150_000 for item in items}
        prices.update({cheap.item_number: 500, candidates[0].item_number: 1_000, candidates[1].item_number: 2_000})
        case = replace(built.task.case, line_count=2, total_range=(2_000, 100_000))
        seed = self.generated.attempt_seed
        positions: collections.Counter[int] = collections.Counter()
        failed = 0
        for index in range(40):
            label = f"test-d63-{index}"
            ctx = TaskContext(self.generated.world, case, label)
            first = Stream(seed, f"task/{label}/c03/position").randbelow(2)
            positions[first] += 1
            for variant in ("C03-a", "C03-c"):
                task = replace(built.task, variant=variant, case=case)
                for candidate in candidates:
                    others = [entry for entry in pool if entry != candidate]
                    stream = Stream(410003, f"test/lines/d63/{index}/{variant}")
                    found = c03._lines(ctx, stream, task, candidate, others, prices)
                    assert found is not None
                    with self.subTest(task=label, variant=variant, candidate=candidate.item_number):
                        self.assertEqual(found.position, first)
                        self.assertEqual(found.items[first], candidate)
                        self.assertEqual(found.items[1 - first], cheap)
                    # The attempts that did not fit: draws of the other item before the cheap one, replayed.
                    picks = Stream(seed, f"task/{label}/c03/{candidate.item_number}/items")
                    failed += picks.sample(others, 1) != [cheap]
        self.assertEqual(set(positions), {0, 1})
        self.assertGreater(failed, 40, "most tasks' first attempt of the other items does not fit")

    def test_an_attempt_whose_quantities_do_not_fit_keeps_the_position(self) -> None:
        """D63: an attempt that passes the band check but whose quantities fail draws no new position.

        A test double of TaskContext.quantities refuses the first quantity
        draw of each task (as a line set that cannot land would), so the
        task's next attempt draws other items and quantities; its position is
        still the first draw of task/<id>/c03/position.
        """
        built = tasks_of(self.generated, "C03")[0]
        items = list(self.generated.world.profiles[built.task.vendor_code].catalog)
        candidate, pool = items[0], items[1:7]
        prices = {item.item_number: 1_000 + 37 * index for index, item in enumerate(items)}
        case = replace(built.task.case, line_count=2, total_range=(2_000, 100_000))
        real = TaskContext.quantities
        calls: list[str] = []

        def refusing_first(context: TaskContext, line_prices: Any, **options: Any) -> list[int]:
            calls.append(context.label)
            if calls.count(context.label) == 1:
                raise ScenarioError("the line set cannot land in the band (test double)")
            return real(context, line_prices, **options)

        positions: collections.Counter[int] = collections.Counter()
        with mock.patch.object(TaskContext, "quantities", refusing_first):
            for index in range(40):
                first = Stream(self.generated.attempt_seed, f"task/test-d63-q-{index}/c03/position").randbelow(2)
                positions[first] += 1
                for variant in ("C03-a", "C03-c"):
                    label = f"test-d63-q-{index}"
                    calls.clear()
                    ctx = TaskContext(self.generated.world, case, label)
                    task = replace(built.task, variant=variant, case=case)
                    stream = Stream(410003, f"test/lines/d63-q/{index}/{variant}")
                    found = c03._lines(ctx, stream, task, candidate, pool, prices)
                    assert found is not None
                    with self.subTest(task=label, variant=variant):
                        self.assertEqual(len(calls), 2, "the first quantity draw was refused, the second taken")
                        self.assertEqual(found.position, first)
                        self.assertEqual(found.items[first], candidate)
        self.assertEqual(set(positions), {0, 1})

    def test_c03_c_lines_take_the_anomalous_line_drawn_from_the_law_and_the_others_given_it(self) -> None:
        built = tasks_of(self.generated, "C03")[0]
        ctx = TaskContext(self.generated.world, built.task.case, built.task.task_id)
        items = list(self.generated.world.profiles[built.task.vendor_code].catalog)
        candidate, pool = items[0], items[1:]
        prices = {item.item_number: 5_000 + 37 * index for index, item in enumerate(items)}
        excess, quantities = c03.excess_line, TaskContext.quantities
        lines: list[tuple[tuple[Any, ...], tuple[int, int] | None]] = []
        draws: list[tuple[dict[str, Any], list[int]]] = []

        def recording_line(*arguments: Any, **options: Any) -> tuple[int, int] | None:
            found = excess(*arguments, **options)
            lines.append((arguments, found))
            return found

        def recording_quantities(context: TaskContext, line_prices: Any, **options: Any) -> list[int]:
            found = quantities(context, line_prices, **options)
            draws.append(({"prices": list(line_prices), **options}, found))
            return found

        with (
            mock.patch.object(c03, "excess_line", recording_line),
            mock.patch.object(TaskContext, "quantities", recording_quantities),
        ):
            for planned in range(1, 7):
                task = replace(built.task, variant="C03-c", case=replace(built.task.case, line_count=planned))
                found = c03._lines(ctx, Stream(410003, f"test/lines/joint/{planned}"), task, candidate, pool, prices)
                assert found is not None
                with self.subTest(planned=planned):
                    arguments, drawn = lines[-1]
                    assert drawn is not None
                    quantity, billed = drawn
                    self.assertEqual((found.quantities[found.position], found.billed_price), (quantity, billed))
                    self.assertEqual(arguments[3], [prices[item.item_number] for item in found.items])
                    self.assertEqual((arguments[4], arguments[5]), (found.position, built.task.case.total_range))
                    # The other lines are drawn afresh given the anomalous line, held at its quantity and price.
                    options, result = draws[-1]
                    self.assertEqual(result, found.quantities)
                    held = [quantity if line == found.position else None for line in range(planned)]
                    self.assertEqual(
                        [q if line == found.position else None for line, q in enumerate(options["minimum"])], held
                    )
                    self.assertEqual(
                        [q if line == found.position else None for line, q in enumerate(options["maximum"])], held
                    )
                    lowest = [q for line, q in enumerate(options["minimum"]) if line != found.position]
                    highest = [q for line, q in enumerate(options["maximum"]) if line != found.position]
                    self.assertEqual((lowest, highest), ([1] * (planned - 1), [MOST_UNITS] * (planned - 1)))
                    self.assertEqual(options["prices"][found.position], billed)

    def test_the_lines_bill_no_anomalous_price_that_a_document_states(self) -> None:
        built = tasks_of(self.generated, "C03")[0]
        ctx = TaskContext(self.generated.world, built.task.case, built.task.task_id)
        items = list(self.generated.world.profiles[built.task.vendor_code].catalog)
        candidate, pool = items[0], items[1:]
        prices = {item.item_number: 5_000 + 37 * index for index, item in enumerate(items)}
        for variant in ("C03-a", "C03-b", "C03-c"):
            task = replace(built.task, variant=variant)
            name = f"test/lines/forbidden/{variant}"
            plain = c03._lines(ctx, Stream(410003, name), task, candidate, pool, prices)
            assert plain is not None
            found = c03._lines(ctx, Stream(410003, name), task, candidate, pool, prices, forbidden={plain.billed_price})
            assert found is not None
            with self.subTest(variant=variant):
                self.assertNotEqual(found.billed_price, plain.billed_price)


class SweepTests(unittest.TestCase):
    """300 development worlds of classes C02 and C03: unit prices, refusals, buckets and the drawn ranges.

    Each world is read once and then dropped: its attempts and refusals, each task's planned and billed line
    counts and unit prices, each C03 anomalous line against the price its governing section states, and the
    SPEC 6.2 problems of the C02 tasks of every fifth world.
    """

    rejected: ClassVar[list[str]]
    attempts: ClassVar[int]
    failed: ClassVar[list[tuple[int, str]]]
    lines: ClassVar[list[tuple[str, int, list[int]]]]
    anomalies: ClassVar[list[tuple[str, int, int, int]]]
    c02_found: ClassVar[list[str]]
    c02_checked: ClassVar[int]
    positions: ClassVar[collections.Counter[tuple[str, int, int]]]
    order_four: ClassVar[list[str]]
    reserved: ClassVar[list[str]]
    c02_billed: ClassVar[list[tuple[str, int, int, int]]]
    replayed: ClassVar[list[tuple[str, str, int, int]]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.rejected, cls.attempts, cls.failed, cls.lines, cls.anomalies = [], 0, [], [], []
        cls.c02_found, cls.c02_checked = [], 0
        cls.positions, cls.order_four, cls.reserved = collections.Counter(), [], []
        cls.c02_billed, cls.replayed = [], []
        for index, seed in enumerate(SWEEP_SEEDS):
            try:
                generated = build_world("dev", seed, classes=CLASSES)
            except build_module.GenerationError as error:
                cls.failed.append((seed, str(error)))
                cls.attempts += build_module.MAX_ATTEMPTS
                continue
            cls.attempts += 1 + len(generated.rejected)
            cls.rejected += generated.rejected
            for built in generated.tasks:
                prices = [line["unit_price_cents"] for line in goods_of(built)]
                cls.lines.append((built.task.variant, built.task.case.line_count, prices))
                cls.positions[(built.task.class_id, len(prices), anomalous_line_of(built))] += 1
                # D63: the first draw of the class's position stream on the attempt seed, over the invoice's lines.
                path = f"task/{built.task.task_id}/{POSITION_STREAMS[built.task.class_id]}"
                first = 1 + Stream(generated.attempt_seed, path).randbelow(len(prices))
                recorded = built.case.scenario.parameters["anomalous_line"]
                assert isinstance(recorded, int)
                cls.replayed.append((built.task.class_id, f"{seed} {built.task.task_id}", recorded, first))
                if built.task.class_id == "C02":
                    parameters = built.case.scenario.parameters
                    billed, ordered = parameters["billed_units"], parameters["ordered_units"]
                    delivered = parameters.get("delivered_units", sum(cast(list[int], parameters["receipt_units"])))
                    assert isinstance(billed, int) and isinstance(ordered, int) and isinstance(delivered, int)
                    cls.c02_billed.append((built.task.variant, billed, ordered, max(billed, delivered)))
                if built.task.class_id == "C03":
                    cls.anomalies.append(cls.c03_anomaly(built))
                    line = goods_of(built)[anomalous_line_of(built) - 1]
                    code, number = built.task.vendor_code, line["item_number"]
                    if line["unit_price_cents"] in stated_prices_of(generated, code, number):
                        cls.order_four.append(f"{seed} {built.task.task_id}: {number} at {line['unit_price_cents']}")
                    owner = generated.world.reservations.get(code, {}).get(number)
                    if (owner == built.task.task_id) != (built.task.variant == "C03-c"):
                        cls.reserved.append(f"{seed} {built.task.task_id} ({built.task.variant}): {number} by {owner}")
            if index % 5 == 0:
                world = WorldRows(generated)
                for built in tasks_of(generated, "C02"):
                    cls.c02_checked += 1
                    cls.c02_found += [
                        f"{seed} {built.task.task_id}: {problem}" for problem in c02_problems(world, built)
                    ]

    @staticmethod
    def c03_anomaly(built: BuiltTask) -> tuple[str, int, int, int]:
        """A C03 task's (variant, price in force read from its need's section text, billed price, billed quantity)."""
        [need] = built.case.evaluation.needs
        line = next(line for line in invoice_of(built)["lines"] if line["line_no"] == need.case_line)
        return (
            built.task.variant,
            schedule_price(need.section.body, line["item_number"]),
            line["unit_price_cents"],
            line["quantity"],
        )

    def test_no_attempt_of_300_seeds_is_refused_for_a_unit_price(self) -> None:
        self.assertEqual(len(SWEEP_SEEDS), 300)
        self.assertEqual(self.failed, [])
        self.assertEqual([message for message in self.rejected if "unit price" in message], [])
        outside = [entry for entry in self.lines if any(not UNIT_PRICE[0] <= p <= UNIT_PRICE[1] for p in entry[2])]
        self.assertEqual(outside, [])

    def test_neither_class_refuses_more_than_one_percent_of_the_attempts(self) -> None:
        for class_id in CLASSES:
            own = [message for message in self.rejected if f"({class_id}-" in message]
            self.assertLessEqual(100 * len(own), self.attempts, own)

    def test_every_task_bills_inside_its_planned_bucket_and_mostly_the_planned_count(self) -> None:
        self.assertEqual(len(self.lines), 20 * (len(SWEEP_SEEDS) - len(self.failed)))
        outside = [(variant, planned, len(prices)) for variant, planned, prices in self.lines]
        outside = [entry for entry in outside if not bucket(entry[1])[0] <= entry[2] <= bucket(entry[1])[1]]
        self.assertEqual(outside, [])
        planned = sum(len(prices) == count for _, count, prices in self.lines)
        self.assertGreaterEqual(planned, 0.95 * len(self.lines), "the planned count comes first")

    def test_c02_parameters_hold_on_the_c02_tasks_of_every_fifth_world(self) -> None:
        self.assertEqual(self.c02_checked, 10 * len(SWEEP_SEEDS) // 5)
        self.assertEqual(self.c02_found, [])

    def test_no_anomalous_price_is_one_that_a_document_of_the_vendor_states_for_its_item(self) -> None:
        self.assertEqual(self.order_four, [])

    def test_the_c02_c_anomalous_line_bills_up_to_2000_units_and_its_order_may_order_more(self) -> None:
        """D52 (iv) and D23: no 1,000-unit cap on the C02-c line, and order lines may order more than 2,000 units.

        Every anomalous line bills 3 to 2,000 units; the order line orders
        its base (the larger of the billed and the delivered quantity) plus 0
        to a fifth of the billed quantity, with no 2,000 cap: some orders
        whose base is at most 2,000 order more.
        """
        found = self.c02_billed
        self.assertEqual(len(found), 10 * (len(SWEEP_SEEDS) - len(self.failed)))
        self.assertTrue(all(3 <= billed <= MOST_UNITS for _, billed, _, _ in found))
        self.assertTrue(all(0 <= ordered - base <= billed // 5 for _, billed, ordered, base in found))
        above = collections.Counter(variant for variant, billed, _, _ in found if billed > 1_000)
        self.assertGreater(above["C02-c"], 0, above)
        self.assertGreater(sum(base <= MOST_UNITS < ordered for _, _, ordered, base in found), 0, "no 2,000 cap")

    def test_every_c03_c_task_bills_the_item_it_reserved_in_its_contract_phase(self) -> None:
        self.assertEqual(self.reserved, [])

    def test_the_anomalous_line_is_drawn_uniformly_among_the_lines(self) -> None:
        tested = set()
        for class_id in CLASSES:
            for count in range(2, 7):
                observed = collections.Counter(
                    {
                        position: n
                        for (cls, lines, position), n in self.positions.items()
                        if (cls, lines) == (class_id, count)
                    }
                )
                total = sum(observed.values())
                if total < 5 * count:
                    continue
                tested.add((class_id, count))
                with self.subTest(class_id=class_id, lines=count, draws=total):
                    self.assertEqual(set(observed), set(range(1, count + 1)), "every position occurs")
                    statistic = chi_square(observed, dict.fromkeys(range(1, count + 1), 1 / count))
                    self.assertLess(statistic, CHI_SQUARE_999[count - 1], observed)
        self.assertEqual(tested, {(class_id, count) for class_id in CLASSES for count in range(2, 7)})

    def test_the_anomalous_line_is_the_first_draw_of_its_position_stream(self) -> None:
        """D63: recorded line = 1 + the first randbelow(n) of task/<id>/c02 or task/<id>/c03/position, in every task."""
        for class_id in CLASSES:
            replays = [(label, recorded, first) for each, label, recorded, first in self.replayed if each == class_id]
            with self.subTest(class_id=class_id):
                self.assertEqual(len(replays), 10 * (len(SWEEP_SEEDS) - len(self.failed)))
                self.assertEqual([entry for entry in replays if entry[1] != entry[2]][:5], [])

    def test_the_c03_deviation_and_excess_span_their_ranges(self) -> None:
        deviations, overs, quantities = [], 0, []
        for variant, in_force, billed, quantity in self.anomalies:
            with self.subTest(variant=variant, in_force=in_force, billed=billed, quantity=quantity):
                if variant == "C03-c":
                    self.assertTrue(just_above(in_force, quantity, billed))
                    quantities.append(quantity)
                    overs += (billed - in_force) * quantity - tolerance(in_force, quantity) > quantity
                else:
                    self.assertTrue(200 * in_force <= (billed - in_force) * 10_000 <= 2_500 * in_force)
                    deviations.append((billed - in_force) * 10_000 / in_force)
        self.assertEqual(len(self.anomalies), 10 * (len(SWEEP_SEEDS) - len(self.failed)))
        self.assertLess(min(deviations), 300)
        self.assertGreater(max(deviations), 2_400)
        self.assertGreater(overs, len(quantities) // 4, "the C03-c excess is drawn over its whole range")
        self.assertLess(statistics.median(quantities), 300, "the C03-c quantity is drawn log-uniform")


class DistractorFenceTests(unittest.TestCase):
    """The C02 distractor on a vendor with a payment fence (SPEC 6.1 N6, D14): its dates never stop the build."""

    def test_payable_is_the_fences_rule(self) -> None:
        context = cast(TaskContext, FenceContext(FENCE))
        days = [date(2026, 1, 1) + timedelta(days=offset) for offset in range(180)]
        found = {day: c02._payable(context, day) for day in days}
        self.assertEqual(found, {day: fence_pays(FENCE, day) for day in days})
        self.assertEqual(
            [day for day in days if not found[day]], [date(2026, 3, 26) + timedelta(days=d) for d in range(7)]
        )
        self.assertTrue(all(c02._payable(cast(TaskContext, FenceContext(None)), day) for day in days))

    def test_dates_the_fence_cannot_pay_are_drawn_again_and_the_first_draw_is_kept_otherwise(self) -> None:
        names = [f"test/c02/distractor/{index}" for index in range(400)]
        refused = [name for name in names if not fence_pays(FENCE, first_distractor_draw(name)[3])]
        self.assertGreater(len(refused), 5, "the order date puts some first draws among the refused dates")
        for name in names:
            first = first_distractor_draw(name)
            fenced, plain = FenceContext(FENCE), FenceContext(None)
            for context in (fenced, plain):
                c02._distractor(cast(TaskContext, context), Stream(DRAW_SEED, name), item(1), FENCE_ORDER_DATE)
            [(ordered_on, quantity, received_on, invoiced_on)] = fenced.posted
            with self.subTest(name=name):
                self.assertEqual(plain.posted, [first], "a vendor without a fence keeps the first draw")
                self.assertTrue(fence_pays(FENCE, invoiced_on))
                self.assertEqual(fenced.posted == [first], name not in refused)
                self.assertEqual(quantity, first[1], "the quantity is drawn once")
                self.assertTrue(90 <= (FENCE_ORDER_DATE - ordered_on).days <= 200)
                self.assertTrue(
                    5 <= (received_on - ordered_on).days <= 15 and 0 <= (invoiced_on - received_on).days <= 3
                )

    def test_a_complete_world_draws_refused_distractor_dates_again_and_keeps_its_first_attempt(self) -> None:
        real = c02._payable
        checks: list[tuple[str, date, bool]] = []

        def refusing_first(context: TaskContext, invoice_date: date) -> bool:
            found = real(context, invoice_date)
            first = not [entry for entry in checks if entry[0] == context.label]
            checks.append((context.label, invoice_date, found))
            return found and not (first and context.label == FENCE_TASK)

        with mock.patch.object(c02, "_payable", refusing_first):
            generated = build_world("dev", FENCE_SEED)
        self.assertEqual((generated.attempt, generated.rejected), (0, ()))
        built = next(built for built in generated.tasks if built.task.task_id == FENCE_TASK)
        fence = generated.world.profiles[built.task.vendor_code].payment_fence
        own = [(day, found) for label, day, found in checks if label == FENCE_TASK]
        self.assertEqual(built.task.class_id, "C02", f"seed {FENCE_SEED} no longer plants {FENCE_TASK} as a C02 task")
        self.assertIsNotNone(fence, f"{FENCE_TASK} of seed {FENCE_SEED} no longer sits on the N6 vendor")
        self.assertTrue(built.case.scenario.parameters["distractor_receipt"])
        self.assertGreaterEqual(len(own), 2, "the dates read as refused are drawn again")
        assert fence is not None
        kept = own[-1][0]
        self.assertTrue(own[-1][1] and fence_pays(fence, kept), "the dates kept are those the real fence pays")
        world = WorldRows(generated)
        number = goods_of(built)[anomalous_line_of(built) - 1]["item_number"]
        vendor_id = generated.world.ledger.vendor(built.task.vendor_code).vendor_id
        invoices = {
            row["invoice_id"]: row["invoice_date"]
            for row in world.rows["erp.invoices"]
            if row["vendor_id"] == vendor_id
        }
        billed_on = {
            invoices[row["invoice_id"]]
            for row in world.rows["erp.invoice_lines"]
            if row["invoice_id"] in invoices and world.items.get(row["item_id"]) == number
        }
        self.assertIn(kept.isoformat(), billed_on, "the distractor's invoice is posted on the dates kept")


class PlantingTests(unittest.TestCase):
    """Open orders per task (D11) and items whose price lies outside the unit-price range (D20)."""

    def test_each_task_plants_the_open_orders_it_declares(self) -> None:
        real = TaskContext.add_order
        calls: list[tuple[str, str]] = []

        def recording(self: TaskContext, lines: Any, ordered_on: date, status: str = "open", **options: Any) -> Any:
            calls.append((self.label, status))
            return real(self, lines, ordered_on, status, **options)

        with mock.patch.object(TaskContext, "add_order", recording):
            generated = build_world("dev", WORLD_SEEDS[0], classes=CLASSES)
        self.assertEqual(generated.attempt, 0)
        opened = collections.Counter(label for label, status in calls if status == "open")
        for built in generated.tasks:
            with self.subTest(task=built.task.task_id, variant=built.task.variant):
                declared = needs_of(built.task.class_id, built.task.variant, None).open_orders
                self.assertEqual(opened[built.task.task_id], declared)
        closed = [label for label, status in calls if status != "open"]
        self.assertTrue(closed, "some C02 tasks plant a closed distractor order")

    def test_an_item_priced_outside_the_unit_price_range_is_never_billed(self) -> None:
        """C02 and C03 bill no item priced outside the range, on worlds that D55's world check would refuse.

        Ruling D55 keeps every stated price of a world in the range, so no
        built world prices an item outside it; the test plants such prices in
        Schedule B and lets the build keep the world: the world check of
        stated prices (invariants.check_stated_prices) records its problems
        instead of refusing, and the test asserts that they are exactly the
        planted prices, so that nothing else is waived.
        """
        dear: set[str] = set()
        waived: list[str] = []

        def overpriced(*arguments: Any, **options: Any) -> ContractPlan:
            plan = draw_contract_plan(*arguments, **options)
            schedule = plan.schedule("B")
            goods = [row for row in schedule.rows if isinstance(row, PriceRow) and not row.item.is_service][:2]
            dear.update(row.item.item_number for row in goods)
            rows = tuple(
                replace(row, unit_price_cents=UNIT_PRICE[1] + 1 + index) if row in goods else row
                for index, row in enumerate(schedule.rows)
            )
            schedules = tuple(replace(s, rows=rows) if s.letter == "B" else s for s in plan.schedules)
            return replace(plan, schedules=schedules)

        def recording(generated: GeneratedWorld) -> None:
            waived.extend(invariants.stated_price_problems(generated))

        for seed in PRICE_SEEDS:
            dear.clear()
            waived.clear()
            with (
                mock.patch.object(build_module, "draw_contract_plan", overpriced),
                mock.patch.object(invariants, "check_stated_prices", recording),
            ):
                generated = build_world("dev", seed, classes=CLASSES)
            with self.subTest(seed=seed):
                # The world states the planted prices (the premise), and no other price outside the range.
                self.assertTrue(any("Schedule B" in problem for problem in waived), waived[:3])
                for problem in waived:
                    found = re.search(r"(states|bills) ([0-9]+) cents", problem)
                    assert found is not None, problem
                    self.assertGreater(int(found.group(2)), UNIT_PRICE[1], problem)
                    if " for item " in problem:
                        self.assertIn(problem.rsplit(" ", 1)[1], dear, problem)
                self.assertEqual([m for m in generated.rejected if "unit price" in m], [])
                billed = [line for built in generated.tasks for line in goods_of(built)]
                self.assertTrue(billed)
                self.assertEqual([line for line in billed if line["item_number"] in dear], [])
                self.assertTrue(all(UNIT_PRICE[0] <= line["unit_price_cents"] <= UNIT_PRICE[1] for line in billed))


if __name__ == "__main__":
    unittest.main()
