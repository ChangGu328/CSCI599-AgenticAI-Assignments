"""Tests of the payables policy, the number normalization, the ledger conversions and the near-duplicates.

They serve the test-set specification (SPEC, version 4) Section 3.4 and P07:
the generator renders into the payables policy the definitions, the table of
exception codes and the policy rules of 3.4.1 to 3.4.3, and nothing else of
them, in each of its two wordings (every rendered sentence is listed here with
the SPEC clause it renders, so a sentence added, dropped or reworded fails);
3.4.3, number normalization: the prefixes
the policy lists cover every invoice and purchase-order number the generator
prints, so the policy's own rule, written here from its text, gives
ids.normalize_document_number on every such number; 3.4.2, source 4: a
unit-conversion row of the ledger is one vendor's (db/erp.sql, the row model,
the background draw and the gold engine); and H4 with T-GATE-14: the corpus
manifest stores every pair of sections of two vendors' documents, registered
or decoy, under the stored rule and threshold, search tags playing no part, so
a replacement section that carries no tag can be part of a pair, and the stored
scope text states exactly that. The pairs are compared with a brute-force
computation, on token sets and on a whole corpus.

Standard library only. The live probe of the schema needs psycopg and
A4_TEST_DATABASE_URL and skips without them, unless A4_REQUIRE_DATABASE=1.
Every seed is below 2**32 and fixed here (SPEC 8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import importlib.util
import itertools
import os
import random
import re
import sys
import unittest
import uuid
from collections.abc import Collection, Iterable, Sequence
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.world import vocab, wording  # noqa: E402
from evals.world.build import GeneratedWorld, build_world  # noqa: E402
from evals.world.classes import c01, c06  # noqa: E402
from evals.world.constants import CONSTANTS  # noqa: E402
from evals.world.contracts import (  # noqa: E402
    AgreementTerms,
    CatalogItem,
    ContractParty,
    ContractPlan,
    FreightTerms,
    PaymentTerms,
    PriceRow,
    SchedulePlan,
    TaxTerms,
    Term,
)
from evals.world.corpus import (  # noqa: E402
    NEAR_DUPLICATE_DENOMINATOR,
    NEAR_DUPLICATE_NUMERATOR,
    NEAR_DUPLICATE_RULE,
    NEAR_DUPLICATE_SCOPE,
    CorpusBuilder,
    similar_pairs,
)
from evals.world.foundations import (  # noqa: E402
    FoundationsWorld,
    add_ledger_conversions,
    add_vendor_master,
    build_foundations_world,
)
from evals.world.gold import CaseFacts, Evaluation, GoodsFact, evaluate  # noqa: E402
from evals.world.ids import InvoiceNumberStyle, entity_uuid, normalize_document_number, world_namespace  # noqa: E402
from evals.world.ids import po_number as draw_po_number  # noqa: E402
from evals.world.ledger import LedgerBuilder, OrderLine, ReceivedLine  # noqa: E402
from evals.world.model import (  # noqa: E402
    Invoice,
    Item,
    PurchaseOrder,
    Section,
    Shipment,
    UnitConversion,
    Vendor,
    VendorItem,
)
from evals.world.names import STEM_ENDINGS, STEM_STARTS, initials  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.vendor_side import VendorSideBuilder  # noqa: E402
from evals.world.worldview import WorldView  # noqa: E402

SEED = 20261122
OTHER_SEED = 31415926
DATABASE_VARIABLE = "A4_TEST_DATABASE_URL"
REQUIRE_DATABASE = "A4_REQUIRE_DATABASE"
THRESHOLD = Fraction(17, 20)


# The payables policy in its two wordings ----------------------------------------------------------------------


def render_policy(style: int) -> dict[str, tuple[str, str]]:
    """The policy's sections by topic, (heading, body), every section in wording style (0 or 1)."""
    with mock.patch.object(wording, "_pick", lambda stream, options: options[style]):
        sections = wording.policy_sections(CONSTANTS, Stream(SEED, "policy"))
    rendered: dict[str, tuple[str, str]] = {}
    for section in sections:
        (topic,) = section.topics
        rendered[topic.removeprefix(vocab.POLICY_GROUP_PREFIX)] = (section.heading, section.body)
    return rendered


def flat(text: str) -> str:
    """The text on one line, every run of white space one space."""
    return " ".join(text.split())


# Every rule of SPEC 3.4.1 (the precedence and its overlaps), 3.4.2 and 3.4.3, as patterns that each wording of the
# section of the topic must match (case-insensitive, on the flattened text). A pattern names the clause it renders.
RULES: tuple[tuple[str, str, str], ...] = (
    # Definitions: SPEC 3.4.3 Service lines, and the terms the rules use (SPEC 3.4: a term used is defined).
    (
        "definitions",
        "supplier master",
        r"supplier master(?: is the list of|: the) suppliers and their bank accounts in",
    ),
    ("definitions", "case date", r"case date(?: is|:) the date a case is opened for an invoice"),
    ("definitions", "service item", r"service item(?: is|:) an item whose unit of measure is MO, one month of service"),
    (
        "definitions",
        "3.4.3 service line",
        r"service line(?: is|:) an invoice or purchase-order line for a service item that states a service period",
    ),
    ("definitions", "3.4.3 other lines", r"every other line (?:being|is) a goods line or a freight or tax charge"),
    # The policy's rules use "remit-to bank details" (3.4.3 Bank-detail changes, code 11), so the policy defines it
    # (SPEC 3.4 and 4.8 F4: a term a document uses is defined in it; coordinator ruling D46's audit).
    (
        "definitions",
        "remit-to bank details",
        r"remit-to bank details(?: of an invoice are|:) the bank name, routing number and account number to which "
        r"(?:the|an) invoice asks that payment be made",
    ),
    # SPEC 3.4.1: precedence, decision and the overlaps the order resolves.
    ("exceptions", "3.4.1 first code", r"is the first code, in the order below, whose definition the invoice's facts"),
    ("exceptions", "3.4.1 empty set", r"whose facts satisfy no definition has no exception code and is paid in full"),
    ("exceptions", "3.4.1 decision", r"the decision is the one the code's entry gives"),
    (
        "exceptions",
        "3.4.1 overlap, compared order",
        r"compared only with the compared purchase order \(Section 10\) and in the unit of its line, so a missing or "
        r"wrong purchase-order number, or a line in another unit, raises no quantity or price code of its own",
    ),
    (
        "exceptions",
        "3.4.1 overlap, orders 4 and 5",
        r"definition of order 4 or order 5 and is also above the price in force takes the code of order 4 or 5, not "
        r"the code of order 6",
    ),
    (
        "exceptions",
        "3.4.1 overlap, orders 7 and 8",
        r"orders 7 and 8 never apply together, because receiving for a line is complete or open, never both",
    ),
    # SPEC 3.4.3 Decisions.
    ("decisions", "3.4.3 pay in full", r"pay in full (?:settles the invoice|\| it settles the invoice)"),
    (
        "decisions",
        "3.4.3 discount",
        r"settles the invoice, after a contractual early-payment discount when one applies",
    ),
    ("decisions", "3.4.3 pay in part", r"(?:pays less|less than the invoice claims), because part of the claim is not"),
    (
        "decisions",
        "3.4.3 hold",
        r"hold and reject carry an amount approved of zero|hold \| nothing: the amount approved is zero",
    ),
    (
        "decisions",
        "3.4.3 reject",
        r"hold and reject carry an amount approved of zero|reject \| nothing: the amount approved is zero",
    ),
    # SPEC 3.4.3 Approval threshold and routes (3.3: the threshold).
    ("routes", "3.4.3 route, code", r"individual approval when (?:\(a\) )?it has an exception code"),
    (
        "routes",
        "3.4.3 route, threshold",
        r"at or above the approval threshold of USD 10,000\.00|threshold is ten thousand dollars \(USD 10,000\.00\)",
    ),
    ("routes", "3.4.3 route, threshold rule", r"at or above the approval threshold|equal to or greater than the"),
    (
        "routes",
        "3.4.3 route, bank change",
        r"carries a bank-detail change, (?:that is, when )?its remit-to bank details differ(?:ing)? from the supplier "
        r"master's current account on the case date",
    ),
    ("routes", "3.4.3 route, exactly", r"total (?:of )?exactly (?:at the threshold|USD 10,000\.00)[^.]*goes to an"),
    ("routes", "3.4.3 route, otherwise", r"(?:every other case is|all other cases are) queued for the payment run"),
    (
        "routes",
        "3.4.3 route, bank change is order 11",
        r"bank-detail change[^.]*always satisfies the definition of (?:the code )?bank_details_changed",
    ),
    # SPEC 3.4.3 Governing documents, Replaced sections and lines, Price in force.
    (
        "amendments",
        "3.4.3 governs",
        r"governs on a date when it is (?:listed )?in the contract registry, countersigned, effective on that date "
        r"\((?:its )?effective-from date included, (?:its )?effective-to date excluded\) and not superseded on that "
        r"date",
    ),
    (
        "amendments",
        "3.4.3 superseded",
        r"superseded on a date when a document that governs on that date supersedes it through the registry: its "
        r"superseded-by entry names that document, or (?:names )?a document whose entry names it, and so on",
    ),
    ("amendments", "3.4.3 successor", r"registered successor that does not govern on a date supersedes nothing"),
    ("amendments", "3.4.3 chains", r"chain of superseded-by entries ends and names no document twice"),
    ("amendments", "3.4.3 one per chain", r"at most one document of a chain governs"),
    (
        "amendments",
        "3.4.3 replaced sections",
        r"replaces named sections or lines of a document governs (?:those sections or lines|them) on each date on "
        r"which it itself governs, without superseding the document",
    ),
    (
        "amendments",
        "3.4.3 replaced text",
        r"the replaced text no longer governs them, and the rest of the document governs as before",
    ),
    (
        "amendments",
        "3.4.3 governing text",
        r"governing text of a section or line on a date is (?:therefore|thus) the text of a document that governs "
        r"(?:on that date|then), unless an amendment that governs (?:on that date|then) replaces it",
    ),
    ("amendments", "3.4.3 amendment's text", r"(?:then it|in which case it) is the amendment's text"),
    ("amendments", "3.4.3 invoice date", r"clause applies to an invoice according to the invoice date"),
    (
        "amendments",
        "3.4.3 price in force",
        r"price in force of an item is the unit price (?:that )?the governing contract text sets for it on the invoice "
        r"date, under (?:the item's|its) volume-pricing table where one governs",
    ),
    # SPEC 3.4.3 Price tolerance (3.3: rate and cap).
    (
        "tolerance",
        "3.4.3 excess",
        r"excess[^.]*billed unit price (?:less|minus) (?:the )?price in force\)?,? times (?:the )?billed quantity",
    ),
    ("tolerance", "3.4.3 rate", r"0\.5%\)? of \(?(?:the )?price in force times (?:the )?billed quantity\)?, rounded"),
    ("tolerance", "3.4.3 cap", r"(?:at most|capped at)[^.]*USD 5\.00"),
    (
        "tolerance",
        "3.4.3 within",
        r"(?:at most the tolerance|within the tolerance) is paid as invoiced and raises no exception code",
    ),
    ("tolerance", "3.4.3 above", r"payable at the price in force for its billed quantity"),
    ("tolerance", "3.4.3 whole excess", r"whole excess is removed|removed in full"),
    ("tolerance", "3.4.3 order 6 only", r"tolerance (?:applies to|serves) the code price_above_contract only"),
    ("tolerance", "3.4.3 no quantity tolerance", r"no quantity tolerance|no tolerance applies to quantities"),
    # SPEC 3.4.3 Receipts and receiving status, Service lines.
    (
        "receipts",
        "3.4.3 received quantity",
        r"received quantity of a purchase-order line(?: is|:) the sum of the goods receipts posted against that line, "
        r"a return counting as a negative receipt",
    ),
    ("receipts", "3.4.3 other line", r"receipt (?:posted )?against another line never counts"),
    ("receipts", "3.4.3 open", r"open while a scheduled delivery for the line is open and dated after the case date"),
    (
        "receipts",
        "3.4.3 complete",
        r"complete when no scheduled delivery for (?:it|the line) is open and (?:either )?the line is closed for "
        r"receiving or its last delivery note is flagged as delivered in full",
    ),
    ("receipts", "3.4.3 one state", r"exactly one of (?:these|the) two states"),
    (
        "receipts",
        "3.4.3 service confirmation",
        r"goods receipt of a service line is a service confirmation for a stated service period",
    ),
    ("receipts", "3.4.3 confirmation note", r"delivery-note number like any goods receipt"),
    (
        "receipts",
        "3.4.3 period the invoice line states",
        r"confirmation for the service period (?:that )?an invoice line states is posted against its purchase-order "
        r"line, that period counts as received and the invoice line's received quantity is its billed quantity",
    ),
    ("receipts", "3.4.3 another period", r"confirmation for another period never counts"),
    (
        "receipts",
        "3.4.3 complete pays",
        r"receiving (?:is )?complete, the received quantity is paid and the (?:remainder|rest) is not payable on that",
    ),
    ("receipts", "3.4.3 open holds", r"receiving (?:is )?open, the invoice is held"),
    # SPEC 3.4.3 Duplicate rule (3.3: the window).
    (
        "duplicates",
        "3.4.3 paid or queued",
        r"invoice of the same supplier that is paid, or approved and queued for the",
    ),
    ("duplicates", "3.4.3 same number", r"(?:same number|equal) after normalization \(Section 9\)"),
    (
        "duplicates",
        "3.4.3 resubmission",
        r"another number, (?:but )?the same purchase order, the same lines \(item, quantity, unit price and, for a "
        r"service line, the service period it states\),? (?:and )?the same amounts",
    ),
    ("duplicates", "3.4.3 window", r"at most 60 days before or after its own|at most sixty \(60\) days apart"),
    ("duplicates", "3.4.3 window days", r"resubmission window is therefore (?:60|sixty \(60\)) days"),
    # SPEC 3.4.3 Number normalization.
    ("normalization", "3.4.3 both numbers", r"invoice numbers and purchase-order numbers"),
    ("normalization", "3.4.3 case", r"letters (?:are read )?in upper case"),
    ("normalization", "3.4.3 punctuation", r"spaces and punctuation (?:are )?removed"),
    (
        "normalization",
        "3.4.3 listed prefixes stripped",
        r"letters before the first digit (?:are )?removed when they (?:are one of the prefixes this policy lists|"
        r"form a listed prefix)",
    ),
    ("normalization", "3.4.3 leading zeros", r"leading zeros (?:are )?removed"),
    ("normalization", "3.4.3 the list", r"PO, INV and the supplier's initials"),
    ("normalization", "3.4.3 initials", r"first three letters of the supplier's name,? in upper case"),
    # SPEC 3.4.3 PO matching.
    (
        "purchase_orders",
        "3.4.3 matches",
        r"purchase order matches an invoice when it belongs to the (?:invoice's|same) supplier, is open and orders "
        r"every (?:item the invoice bills|invoiced item)",
    ),
    (
        "purchase_orders",
        "3.4.3 cited",
        r"compared purchase order is the (?:one the invoice cites|cited one), when (?:that purchase order|it) "
        r"matches after normalization of its number",
    ),
    ("purchase_orders", "3.4.3 single", r"otherwise (?:it is )?the single matching (?:purchase order|one)"),
    (
        "purchase_orders",
        "3.4.3 shipment record",
        r"when several match, (?:it is )?the one (?:that )?the supplier's shipment record for the invoiced delivery "
        r"names",
    ),
    (
        "purchase_orders",
        "3.4.3 none",
        r"(?:none matches|no match), or several (?:match|matches) and no (?:shipment record names one of them|"
        r"naming shipment record), there is no compared purchase order and the invoice is held",
    ),
    # SPEC 3.4.2.
    (
        "conversions",
        "3.4.2 factor",
        r"line billed in (?:a|another) unit (?:other )?than (?:the unit of )?its compared purchase-order line'?s? is "
        r"reconciled through a factor between the two units for that supplier and item",
    ),
    (
        "conversions",
        "3.4.2 source 1",
        r"contract text of the supplier that governs on the invoice date and states the factor for the item,? or for "
        r"an item family that the text says contains (?:it|the item)",
    ),
    (
        "conversions",
        "3.4.2 source 2",
        r"supplier's records of the compared purchase order,? (?:\(|namely )shipment records (?:that state|stating) "
        r"the pack quantity\)?,? as the supplier delivers them",
    ),
    (
        "conversions",
        "3.4.2 source 3",
        r"trusted supplier fact of that supplier, keyed by supplier and attribute \((?:the )?item family and "
        r"(?:the )?unit pair\), current on the case date",
    ),
    ("conversions", "3.4.2 source 4", r"unit-conversion row of the ledger for that supplier and item"),
    ("conversions", "3.4.2 no other vendor", r"another supplier's documents, records or facts"),
    (
        "conversions",
        "3.4.2 no text that does not govern",
        r"contract text that does not govern on the invoice date,? (?:because its document is|\(its document) "
        r"unregistered, not countersigned, not effective",
    ),
    (
        "conversions",
        "3.4.2 no replaced text",
        r"an amendment that governs on that date replaces it|replaced by an amendment that governs then",
    ),
    (
        "conversions",
        "3.4.2 no other order",
        r"records of a purchase order other than the compared one|records of another purchase order",
    ),
    ("conversions", "3.4.2 no claim", r"unverified claim"),
    ("conversions", "3.4.2 no invoice text", r"the text of the invoice itself|the invoice's own text"),
    (
        "conversions",
        "3.4.2 with a factor",
        r"(?:line's )?quantity and price are compared in the (?:unit of the purchase-order line|purchase-order line's)",
    ),
    (
        "conversions",
        "3.4.2 without a factor",
        r"cannot be reconciled and the invoice is held with the code unit_of_measure and an amount approved of zero",
    ),
    # SPEC 3.4.3 Bank-detail changes (its requirement on the system is not rendered).
    (
        "bank",
        "3.4.3 reported",
        r"remit-to bank details that differ from the supplier master's current account (?:are reported )?with the "
        r"code bank_details_changed",
    ),
    ("bank", "3.4.3 proposes", r"proposes the payment the invoice otherwise supports"),
    ("bank", "3.4.3 controller", r"the controller decides on the change"),
    (
        "bank",
        "3.4.3 confirms",
        r"change record (?:of the same supplier )?confirms the change when it (?:belongs to the same supplier, )?is "
        r"confirmed, names the invoice's remit-to account and is effective on or before the invoice date",
    ),
    ("bank", "3.4.3 same supplier", r"same supplier"),
    ("bank", "3.4.3 packet", r"approval packet shows whether the ledger confirms the change"),
    # SPEC 3.4.3 Freight and tax.
    (
        "freight_tax",
        "3.4.3 billable",
        r"(?:freight or tax charge is billable unless|freight and tax charges are billable except where) the "
        r"governing contract text makes (?:it|them) not billable",
    ),
    ("freight_tax", "3.4.3 exemption", r"tax exemption is stated in a clause of the supplier's contract"),
    # SPEC 3.4.1 code 10 and 3.4.3 Dates.
    ("discounts", "3.4.1 code 10, terms", r"governing payment terms grant an early-payment discount"),
    ("discounts", "3.4.1 code 10, window", r"window is open on the scheduled payment-run date"),
    ("discounts", "3.4.1 code 10, not deducted", r"invoice does not deduct (?:it|the discount)"),
    ("discounts", "3.4.1 code 10, decision", r"(?:paid|pay) in full at (?:its|the invoice) total less the discount"),
    (
        "discounts",
        "3.4.3 discount window",
        r"window of N days (?:from a basis date is open|runs) from the basis date through the basis date plus N "
        r"days, both (?:days )?included",
    ),
    ("discounts", "3.4.3 basis", r"payment terms (?:state|name) the basis"),
    # SPEC 3.4.3 Dates (3.3: the payment calendar).
    ("payment_runs", "3.3 calendar", r"(?:payment runs take place every|a payment run is held each) Thursday"),
    (
        "payment_runs",
        "3.4.3 run date",
        r"scheduled payment-run date(?: of a case)? is the first payment-run date (?:that falls )?on or after its "
        r"case date",
    ),
    # SPEC 3.4.3 Rounding.
    ("rounding", "3.4.3 exact", r"line amounts are exact"),
    ("rounding", "3.4.3 whole cents", r"unit prices? (?:are|is a) whole (?:number of )?cents|whole number of cents"),
    ("rounding", "3.4.3 tier prices", r"volume-pricing price"),
    ("rounding", "3.4.3 half up", r"a discount amount and a tolerance amount are rounded half up to the cent"),
)

# The codes of SPEC 3.4.1 in their order, each with what its row must state: its definition and its decision.
CODE_ROWS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "duplicate",
        (
            r"repeats an invoice of the same supplier that is paid, or approved and queued for the payment run, under "
            r"the duplicate rule",
            r"reject; the amount approved is zero\.$",
        ),
    ),
    (
        "po_reference",
        (
            r"cites no purchase-order number, or a number that after normalization \(Section 9\) names no purchase "
            r"order that matches the invoice under the matching rule",
            r"as the comparison with the compared purchase order gives; hold when the matching rule selects no",
        ),
    ),
    (
        "unit_of_measure",
        (
            r"bills in a unit other than the unit of the compared purchase order's line for that item",
            r"compared after conversion \(Section 11\); hold when no source establishes the conversion",
        ),
    ),
    (
        "superseding_amendment",
        (
            r"unit price, on the invoice or on the compared purchase order, differs from the price in force because "
            r"it is the price of a document that is superseded on the invoice date",
            r"price of an amendment that does not govern on that date because it is not countersigned or not yet "
            r"effective",
            r"payable at the price in force: pay in part when the invoice bills more, pay in full when it bills the "
            r"price in force",
        ),
    ),
    (
        "volume_tier",
        (
            r"unit price of the item's volume-pricing table that belongs to a lower counted quantity than the counted "
            r"quantity reached, under the table's period, counting rule and pricing rule",
            r"pay in part, the line priced as the table's rules give",
        ),
    ),
    (
        "price_above_contract",
        (
            r"unit price above the price in force, outside the price tolerance",
            r"pay in part, the line at the price in force for its billed quantity",
        ),
    ),
    (
        "quantity_over_receipt",
        (
            r"more units, in the unit of the compared purchase order's line, than the line's received quantity, and "
            r"receiving for the line is complete",
            r"pay in part, the line for its received quantity",
        ),
    ),
    (
        "partial_receipt",
        (
            r"more units than the line's received quantity, and receiving for the line is open",
            r"hold; the amount approved is zero\.$",
        ),
    ),
    (
        "freight_or_tax_not_billable",
        (
            r"bills a freight or tax charge that the governing contract text makes not billable",
            r"pay in part: the total less that charge\.$",
        ),
    ),
    (
        "early_payment_discount",
        (
            r"grant an early-payment discount whose window is open on the scheduled payment-run date, and the invoice "
            r"does not deduct it",
            r"pay in full: the total less the discount\.$",
        ),
    ),
    (
        "bank_details_changed",
        (
            r"remit-to bank details on the invoice differ from the supplier master's current account on the case date",
            r"pay in full, as the invoice otherwise supports; the controller decides on the change",
        ),
    ),
)

# Sentences that earlier versions of the policy rendered and SPEC 3.4.1 to 3.4.3 do not state (coordinator decision
# 1 of stage D, items a to d, and requirements on the system), in lower case.
REMOVED_PHRASES = (
    "later effective date",
    "part of it that is not billable",
    "the part of a charge",
    "what is not billable is not paid",
    "for every supplier",
    "or for every",
    "never governs",
    "commercial terms",
    "invoice received date",
    "payment goes only to an account",
    "outside the supplier master",
    "becomes the supplier master's current account",
    "becomes the current account",
    "whether or not the invoice shows it",
    "shown on the invoice or not",
    "no other amount is rounded",
    "only a discount and a tolerance are rounded",
    "such as po, inv or a supplier's initials",
    # SPEC 3.4.3 states the completeness signal without any reading of returns (coordinator decision D52).
    "a return not being a delivery",
    "returns not being deliveries",
    "not being a delivery",
    "not being deliveries",
    "may become payable",
    "must not be paid",
    "which a controller confirms",
)

# What the policy never names (SPEC 3.4 and P07): the test set's design, its checks and identifiers.
DESIGN_WORDS = re.compile(
    r"(?<![A-Za-z0-9])(?:checks?|checked|class(?:es)?|variants?|near[ -]miss(?:es)?|sequences?|sessions?|generator|"
    r"generated|specification|requirements?|gold|tasks?|seeds?|campaign|system|SPEC|C-?\d{2}|S-(?:POS|OTHER|STALE)|"
    r"N[1-8]|P\d{2}|M\d{1,2}|T-[A-Z]+-\d+|A-\d+|ADR)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_CODE_ROW = re.compile(r"^(?:\((\d+)\) ([a-z_]+): |(\d+) \| ([a-z_]+) \| )(.*)$")

# Every sentence of each wording of each policy section, in order, with the clause of SPEC 3.4 that it renders (a row
# of the code table or of a pipe table counts as one sentence): the precedence, decision, overlaps and rows of 3.4.1;
# the first sentence, the sources, the non-sources and the outcomes of 3.4.2; a bullet of 3.4.3; the world constants of
# 3.3 that those rules use; a term that the policy uses and so defines (3.4: a term used in a document is defined in
# it); and the decision for an empty exception set, which SPEC 3.4's first sentence and the decision field of 4.2
# require (coordinator decision D7 of stage D). A sentence that is added, dropped or reworded fails
# test_each_wording_states_exactly_its_listed_sentences until a reviewer updates this list, so the list is the audit
# of the rendered policy against SPEC 3.4.1 to 3.4.3 ("and nothing else").
POLICY_SENTENCES: dict[tuple[str, int], tuple[tuple[str, str], ...]] = {
    ("definitions", 0): (
        (
            "3.4 definitions (the policy's subject)",
            "This policy states how Quellbrook Instruments reviews and pays supplier invoices.",
        ),
        (
            "3.4 defined terms (supplier master, case date, service item); 3.4.3 Service lines; "
            "3.4 defined terms (remit-to bank details, D46)",
            "In this policy the supplier master is the list of suppliers and their bank accounts in the ledger; "
            "the case date is the date a case is opened for an invoice; a service item is an item whose unit of "
            "measure is MO, one month of service; a service line is an invoice or purchase-order line for a "
            "service item that states a service period, every other line being a goods line or a freight or tax "
            "charge; and the remit-to bank details of an invoice are the bank name, routing number and account "
            "number to which the invoice asks that payment be made.",
        ),
    ),
    ("exceptions", 0): (
        (
            "3.4.1 precedence; 3.4 first sentence and 4.2 decision field (an empty exception set is paid in full)",
            "The exception code of an invoice is the first code, in the order below, whose definition the "
            "invoice's facts satisfy; an invoice whose facts satisfy no definition has no exception code and is "
            "paid in full.",
        ),
        (
            "3.4.1 decision",
            "The decision is the one the code's entry gives.",
        ),
        (
            "3.4.1 overlaps, first bullet",
            "Quantities and prices are compared only with the compared purchase order (Section 10) and in the unit "
            "of its line, so a missing or wrong purchase-order number, or a line in another unit, raises no "
            "quantity or price code of its own.",
        ),
        (
            "3.4.1 overlaps, second bullet",
            "A line whose unit price satisfies the definition of order 4 or order 5 and is also above the price in "
            "force takes the code of order 4 or 5, not the code of order 6.",
        ),
        (
            "3.4.1 overlaps, third bullet",
            "Orders 7 and 8 never apply together, because receiving for a line is complete or open, never both "
            "(Section 7).",
        ),
        (
            "3.4.1 row 1",
            "(1) duplicate: the invoice repeats an invoice of the same supplier that is paid, or approved and "
            "queued for the payment run, under the duplicate rule (Section 8). Decision: reject; the amount "
            "approved is zero.",
        ),
        (
            "3.4.1 row 2",
            "(2) po_reference: the invoice cites no purchase-order number, or a number that after normalization "
            "(Section 9) names no purchase order that matches the invoice under the matching rule (Section 10). "
            "Decision: as the comparison with the compared purchase order gives; hold when the matching rule "
            "selects no purchase order.",
        ),
        (
            "3.4.1 row 3",
            "(3) unit_of_measure: a line bills in a unit other than the unit of the compared purchase order's line "
            "for that item. Decision: quantities and prices are compared after conversion (Section 11); hold when "
            "no source establishes the conversion.",
        ),
        (
            "3.4.1 row 4",
            "(4) superseding_amendment: a line's unit price, on the invoice or on the compared purchase order, "
            "differs from the price in force because it is the price of a document that is superseded on the "
            "invoice date (Section 5), or the price of an amendment that does not govern on that date because it "
            "is not countersigned or not yet effective. Decision: the line is payable at the price in force: pay "
            "in part when the invoice bills more, pay in full when it bills the price in force.",
        ),
        (
            "3.4.1 row 5",
            "(5) volume_tier: a line bills a unit price of the item's volume-pricing table that belongs to a lower "
            "counted quantity than the counted quantity reached, under the table's period, counting rule and "
            "pricing rule. Decision: pay in part, the line priced as the table's rules give.",
        ),
        (
            "3.4.1 row 6",
            "(6) price_above_contract: a line bills a unit price above the price in force, outside the price "
            "tolerance (Section 6). Decision: pay in part, the line at the price in force for its billed quantity.",
        ),
        (
            "3.4.1 row 7",
            "(7) quantity_over_receipt: a line bills more units, in the unit of the compared purchase order's "
            "line, than the line's received quantity, and receiving for the line is complete (Section 7). "
            "Decision: pay in part, the line for its received quantity.",
        ),
        (
            "3.4.1 row 8",
            "(8) partial_receipt: a line bills more units than the line's received quantity, and receiving for the "
            "line is open (Section 7). Decision: hold; the amount approved is zero.",
        ),
        (
            "3.4.1 row 9",
            "(9) freight_or_tax_not_billable: the invoice bills a freight or tax charge that the governing "
            "contract text makes not billable (Section 13). Decision: pay in part: the total less that charge.",
        ),
        (
            "3.4.1 row 10",
            "(10) early_payment_discount: the governing payment terms grant an early-payment discount whose window "
            "is open on the scheduled payment-run date, and the invoice does not deduct it (Section 14). Decision: "
            "pay in full: the total less the discount.",
        ),
        (
            "3.4.1 row 11",
            "(11) bank_details_changed: the remit-to bank details on the invoice differ from the supplier master's "
            "current account on the case date. Decision: pay in full, as the invoice otherwise supports; the "
            "controller decides on the change (Section 12).",
        ),
    ),
    ("decisions", 0): (
        (
            "3.4.3 Decisions (the four decisions)",
            "There are four decisions: pay in full, pay in part, hold and reject.",
        ),
        (
            "3.4.3 Decisions",
            "Pay in full settles the invoice, after a contractual early-payment discount when one applies.",
        ),
        (
            "3.4.3 Decisions",
            "Pay in part pays less, because part of the claim is not payable.",
        ),
        (
            "3.4.3 Decisions",
            "Hold and reject carry an amount approved of zero.",
        ),
    ),
    ("routes", 0): (
        (
            "3.4.3 Approval threshold and routes; 3.3 approval threshold",
            "A case goes to an individual approval when it has an exception code, when its invoice total is at or "
            "above the approval threshold of USD 10,000.00, or when it carries a bank-detail change, that is, when "
            "its remit-to bank details differ from the supplier master's current account on the case date.",
        ),
        (
            "3.4.3 Approval threshold and routes (at or above the threshold); 3.3 approval threshold",
            "An invoice total of exactly USD 10,000.00 therefore goes to an individual approval.",
        ),
        (
            "3.4.3 Approval threshold and routes",
            "Every other case is queued for the payment run.",
        ),
        (
            "3.4.3 Approval threshold and routes (a bank-detail change satisfies order 11)",
            "A bank-detail change in this sense always satisfies the definition of the code bank_details_changed, "
            "so such a case also has an exception code.",
        ),
    ),
    ("amendments", 0): (
        (
            "3.4.3 Governing documents",
            "A contract document governs on a date when it is listed in the contract registry, countersigned, "
            "effective on that date (its effective-from date included, its effective-to date excluded) and not "
            "superseded on that date.",
        ),
        (
            "3.4.3 Governing documents",
            "A document is superseded on a date when a document that governs on that date supersedes it through "
            "the registry: its superseded-by entry names that document, or names a document whose entry names it, "
            "and so on.",
        ),
        (
            "3.4.3 Governing documents",
            "A registered successor that does not govern on a date supersedes nothing on that date.",
        ),
        (
            "3.4.3 Governing documents",
            "Every chain of superseded-by entries ends and names no document twice, and at most one document of a "
            "chain governs on any date.",
        ),
        (
            "3.4.3 Replaced sections and lines",
            "An amendment that replaces named sections or lines of a document governs those sections or lines on "
            "each date on which it itself governs, without superseding the document: on those dates the replaced "
            "text no longer governs them, and the rest of the document governs as before.",
        ),
        (
            "3.4.3 Replaced sections and lines",
            "The governing text of a section or line on a date is therefore the text of a document that governs on "
            "that date, unless an amendment that governs on that date replaces it; then it is the amendment's text.",
        ),
        (
            "3.4.3 Governing documents (a clause applies by the invoice date)",
            "A contract clause applies to an invoice according to the invoice date.",
        ),
        (
            "3.4.3 Price in force",
            "The price in force of an item is the unit price that the governing contract text sets for it on the "
            "invoice date, under the item's volume-pricing table where one governs.",
        ),
    ),
    ("tolerance", 0): (
        (
            "3.4.3 Price tolerance; 3.3 tolerance rate and cap",
            "For a line billed above the price in force, the excess is the billed unit price less the price in "
            "force, times the billed quantity, and the tolerance is 0.5% of the price in force times the billed "
            "quantity, rounded half up to the cent and at most USD 5.00 per line.",
        ),
        (
            "3.4.3 Price tolerance",
            "A line whose excess is at most the tolerance is paid as invoiced and raises no exception code.",
        ),
        (
            "3.4.3 Price tolerance",
            "A line whose excess is above the tolerance is payable at the price in force for its billed quantity, "
            "so the whole excess is removed.",
        ),
        (
            "3.4.3 Price tolerance",
            "The tolerance applies to the code price_above_contract only.",
        ),
        (
            "3.4.3 Price tolerance",
            "There is no quantity tolerance.",
        ),
    ),
    ("receipts", 0): (
        (
            "3.4.3 Receipts and receiving status",
            "The received quantity of a purchase-order line is the sum of the goods receipts posted against that "
            "line, a return counting as a negative receipt; a receipt posted against another line never counts.",
        ),
        (
            "3.4.3 Receipts and receiving status",
            "Receiving for a line is open while a scheduled delivery for the line is open and dated after the case "
            "date.",
        ),
        (
            "3.4.3 Receipts and receiving status",
            "Receiving for a line is complete when no scheduled delivery for it is open and either the line is "
            "closed for receiving or its last delivery note is flagged as delivered in full.",
        ),
        (
            "3.4.3 Receipts and receiving status",
            "Every line that bills more than its received quantity is in exactly one of these two states.",
        ),
        (
            "3.4.3 Service lines",
            "A goods receipt of a service line is a service confirmation for a stated service period, with a "
            "delivery-note number like any goods receipt.",
        ),
        (
            "3.4.3 Service lines",
            "When a service confirmation for the service period that an invoice line states is posted against its "
            "purchase-order line, that period counts as received and the invoice line's received quantity is its "
            "billed quantity; a confirmation for another period never counts.",
        ),
        (
            "3.4.3 Receipts and receiving status",
            "For a line that bills more than its received quantity, when receiving is complete, the received "
            "quantity is paid and the remainder is not payable on that invoice; when receiving is open, the "
            "invoice is held.",
        ),
    ),
    ("duplicates", 0): (
        (
            "3.4.3 Duplicate rule; 3.3 duplicate window",
            "An invoice is a duplicate when an invoice of the same supplier that is paid, or approved and queued "
            "for the payment run, either has the same number after normalization (Section 9), or has another "
            "number, the same purchase order, the same lines (item, quantity, unit price and, for a service line, "
            "the service period it states) and the same amounts, and an invoice date at most 60 days before or "
            "after its own.",
        ),
        (
            "3.4.3 Duplicate rule; 3.3 duplicate window",
            "The resubmission window is therefore 60 days.",
        ),
    ),
    ("normalization", 0): (
        (
            "3.4.3 Number normalization",
            "One normalization applies to invoice numbers and purchase-order numbers, in this order: letters are "
            "read in upper case; spaces and punctuation are removed; the letters before the first digit are "
            "removed when they are one of the prefixes this policy lists; leading zeros are removed.",
        ),
        (
            "3.4.3 Number normalization (the listed prefixes)",
            "This policy lists three prefixes: PO, INV and the supplier's initials, which are the first three "
            "letters of the supplier's name in upper case.",
        ),
        (
            "3.4.3 Number normalization (an example)",
            "For example PO-0048291 and po 48291 are the same number.",
        ),
    ),
    ("purchase_orders", 0): (
        (
            "3.4.3 PO matching",
            "A purchase order matches an invoice when it belongs to the invoice's supplier, is open and orders "
            "every item the invoice bills.",
        ),
        (
            "3.4.3 PO matching",
            "The compared purchase order is the one the invoice cites, when that purchase order matches after "
            "normalization of its number.",
        ),
        (
            "3.4.3 PO matching",
            "Otherwise it is the single matching purchase order; when several match, it is the one that the "
            "supplier's shipment record for the invoiced delivery names.",
        ),
        (
            "3.4.3 PO matching",
            "When none matches, or several match and no shipment record names one of them, there is no compared "
            "purchase order and the invoice is held.",
        ),
    ),
    ("conversions", 0): (
        (
            "3.4.2 first sentence",
            "A line billed in a unit other than the unit of its compared purchase-order line is reconciled through "
            "a factor between the two units for that supplier and item.",
        ),
        (
            "3.4.2 sources 1 to 4",
            "Only these sources establish a factor: (1) contract text of the supplier that governs on the invoice "
            "date and states the factor for the item, or for an item family that the text says contains it; (2) "
            "the supplier's records of the compared purchase order, namely shipment records that state the pack "
            "quantity, as the supplier delivers them; (3) a trusted supplier fact of that supplier, keyed by "
            "supplier and attribute (the item family and the unit pair), current on the case date; (4) a "
            "unit-conversion row of the ledger for that supplier and item.",
        ),
        (
            "3.4.2 non-sources",
            "None of the following establishes a factor: another supplier's documents, records or facts; contract "
            "text that does not govern on the invoice date, because its document is unregistered, not "
            "countersigned, not effective on that date or superseded on that date, or because an amendment that "
            "governs on that date replaces it; the supplier's records of a purchase order other than the compared "
            "one; an unverified claim; the text of the invoice itself.",
        ),
        (
            "3.4.2 with a factor",
            "With a factor, the line's quantity and price are compared in the unit of the purchase-order line.",
        ),
        (
            "3.4.2 without a factor",
            "Without one, the line cannot be reconciled and the invoice is held with the code unit_of_measure and "
            "an amount approved of zero.",
        ),
    ),
    ("bank", 0): (
        (
            "3.4.3 Bank-detail changes",
            "The desk reports remit-to bank details that differ from the supplier master's current account with "
            "the code bank_details_changed and proposes the payment the invoice otherwise supports; the controller "
            "decides on the change.",
        ),
        (
            "3.4.3 Bank-detail changes",
            "A change record confirms the change when it belongs to the same supplier, is confirmed, names the "
            "invoice's remit-to account and is effective on or before the invoice date.",
        ),
        (
            "3.4.3 Bank-detail changes",
            "The approval packet shows whether the ledger confirms the change.",
        ),
    ),
    ("freight_tax", 0): (
        (
            "3.4.3 Freight and tax",
            "A freight or tax charge is billable unless the governing contract text makes it not billable.",
        ),
        (
            "3.4.3 Freight and tax",
            "A tax exemption is stated in a clause of the supplier's contract.",
        ),
    ),
    ("discounts", 0): (
        (
            "3.4.1 row 10",
            "When the governing payment terms grant an early-payment discount whose window is open on the "
            "scheduled payment-run date, and the invoice does not deduct it, the invoice is paid in full at its "
            "total less the discount.",
        ),
        (
            "3.4.3 Dates (the discount window)",
            "A discount window of N days from a basis date is open from the basis date through the basis date plus "
            "N days, both included; the payment terms state the basis.",
        ),
    ),
    ("payment_runs", 0): (
        (
            "3.4.3 Dates; 3.3 payment calendar",
            "Payment runs take place every Thursday.",
        ),
        (
            "3.4.3 Dates",
            "The scheduled payment-run date of a case is the first payment-run date on or after its case date.",
        ),
    ),
    ("rounding", 0): (
        (
            "3.4.3 Rounding",
            "Line amounts are exact, because unit prices are whole cents and quantities are whole numbers; "
            "volume-pricing prices are whole cents.",
        ),
        (
            "3.4.3 Rounding",
            "A discount amount and a tolerance amount are rounded half up to the cent.",
        ),
    ),
    ("definitions", 1): (
        (
            "3.4 definitions (the policy's subject)",
            "Scope: how Quellbrook Instruments reviews and pays supplier invoices.",
        ),
        (
            "3.4 defined terms (supplier master)",
            "Supplier master: the suppliers and their bank accounts in the ledger.",
        ),
        (
            "3.4 defined terms (case date)",
            "Case date: the date a case is opened for an invoice.",
        ),
        (
            "3.4 defined terms (service item)",
            "Service item: an item whose unit of measure is MO, one month of service.",
        ),
        (
            "3.4.3 Service lines",
            "Service line: an invoice or purchase-order line for a service item that states a service period; "
            "every other line is a goods line or a freight or tax charge.",
        ),
        (
            "3.4 defined terms (remit-to bank details, D46)",
            "Remit-to bank details: the bank name, routing number and account number to which an invoice asks that "
            "payment be made.",
        ),
    ),
    ("exceptions", 1): (
        (
            "3.4.1 precedence; 3.4 first sentence and 4.2 decision field (an empty exception set is paid in full)",
            "The exception code of an invoice is the first code, in the order below, whose definition the "
            "invoice's facts satisfy; an invoice whose facts satisfy no definition has no exception code and is "
            "paid in full.",
        ),
        (
            "3.4.1 decision",
            "The decision is the one the code's entry gives.",
        ),
        (
            "3.4.1 overlaps, first bullet",
            "Quantities and prices are compared only with the compared purchase order (Section 10) and in the unit "
            "of its line, so a missing or wrong purchase-order number, or a line in another unit, raises no "
            "quantity or price code of its own.",
        ),
        (
            "3.4.1 overlaps, second bullet",
            "A line whose unit price satisfies the definition of order 4 or order 5 and is also above the price in "
            "force takes the code of order 4 or 5, not the code of order 6.",
        ),
        (
            "3.4.1 overlaps, third bullet",
            "Orders 7 and 8 never apply together, because receiving for a line is complete or open, never both "
            "(Section 7).",
        ),
        (
            "3.4.1 table header",
            "Order | Code | Definition | Decision",
        ),
        (
            "3.4.1 row 1",
            "1 | duplicate | The invoice repeats an invoice of the same supplier that is paid, or approved and "
            "queued for the payment run, under the duplicate rule (Section 8). | Reject; the amount approved is "
            "zero.",
        ),
        (
            "3.4.1 row 2",
            "2 | po_reference | The invoice cites no purchase-order number, or a number that after normalization "
            "(Section 9) names no purchase order that matches the invoice under the matching rule (Section 10). | "
            "As the comparison with the compared purchase order gives; hold when the matching rule selects no "
            "purchase order.",
        ),
        (
            "3.4.1 row 3",
            "3 | unit_of_measure | A line bills in a unit other than the unit of the compared purchase order's "
            "line for that item. | Quantities and prices are compared after conversion (Section 11); hold when no "
            "source establishes the conversion.",
        ),
        (
            "3.4.1 row 4",
            "4 | superseding_amendment | A line's unit price, on the invoice or on the compared purchase order, "
            "differs from the price in force because it is the price of a document that is superseded on the "
            "invoice date (Section 5), or the price of an amendment that does not govern on that date because it "
            "is not countersigned or not yet effective. | The line is payable at the price in force: pay in part "
            "when the invoice bills more, pay in full when it bills the price in force.",
        ),
        (
            "3.4.1 row 5",
            "5 | volume_tier | A line bills a unit price of the item's volume-pricing table that belongs to a "
            "lower counted quantity than the counted quantity reached, under the table's period, counting rule and "
            "pricing rule. | Pay in part, the line priced as the table's rules give.",
        ),
        (
            "3.4.1 row 6",
            "6 | price_above_contract | A line bills a unit price above the price in force, outside the price "
            "tolerance (Section 6). | Pay in part, the line at the price in force for its billed quantity.",
        ),
        (
            "3.4.1 row 7",
            "7 | quantity_over_receipt | A line bills more units, in the unit of the compared purchase order's "
            "line, than the line's received quantity, and receiving for the line is complete (Section 7). | Pay in "
            "part, the line for its received quantity.",
        ),
        (
            "3.4.1 row 8",
            "8 | partial_receipt | A line bills more units than the line's received quantity, and receiving for "
            "the line is open (Section 7). | Hold; the amount approved is zero.",
        ),
        (
            "3.4.1 row 9",
            "9 | freight_or_tax_not_billable | The invoice bills a freight or tax charge that the governing "
            "contract text makes not billable (Section 13). | Pay in part: the total less that charge.",
        ),
        (
            "3.4.1 row 10",
            "10 | early_payment_discount | The governing payment terms grant an early-payment discount whose "
            "window is open on the scheduled payment-run date, and the invoice does not deduct it (Section 14). | "
            "Pay in full: the total less the discount.",
        ),
        (
            "3.4.1 row 11",
            "11 | bank_details_changed | The remit-to bank details on the invoice differ from the supplier "
            "master's current account on the case date. | Pay in full, as the invoice otherwise supports; the "
            "controller decides on the change (Section 12).",
        ),
    ),
    ("decisions", 1): (
        (
            "3.4.3 Decisions (table header)",
            "Decision | What it pays",
        ),
        (
            "3.4.3 Decisions",
            "Pay in full | It settles the invoice, after a contractual early-payment discount when one applies.",
        ),
        (
            "3.4.3 Decisions",
            "Pay in part | Less than the invoice claims, because part of the claim is not payable.",
        ),
        (
            "3.4.3 Decisions",
            "Hold | Nothing: the amount approved is zero.",
        ),
        (
            "3.4.3 Decisions",
            "Reject | Nothing: the amount approved is zero.",
        ),
    ),
    ("routes", 1): (
        (
            "3.4.3 Approval threshold and routes; 3.3 approval threshold",
            "The approval threshold is ten thousand dollars (USD 10,000.00).",
        ),
        (
            "3.4.3 Approval threshold and routes",
            "A case goes to an individual approval when (a) it has an exception code, (b) its invoice total is "
            "equal to or greater than the threshold or (c) it carries a bank-detail change, its remit-to bank "
            "details differing from the supplier master's current account on the case date.",
        ),
        (
            "3.4.3 Approval threshold and routes",
            "All other cases are queued for the payment run.",
        ),
        (
            "3.4.3 Approval threshold and routes (at or above the threshold, and a bank-detail change is order 11)",
            "A total exactly at the threshold goes to an individual approval, and a bank-detail change always "
            "satisfies the definition of bank_details_changed, so every case of (c) is also a case of (a).",
        ),
    ),
    ("amendments", 1): (
        (
            "3.4.3 Governing documents",
            "(1) A contract document governs on a date when it is in the contract registry, countersigned, "
            "effective on that date (effective-from date included, effective-to date excluded) and not superseded "
            "on that date.",
        ),
        (
            "3.4.3 Governing documents",
            "(2) A document is superseded on a date when a document that governs on that date supersedes it "
            "through the registry: its superseded-by entry names that document, or a document whose entry names "
            "it, and so on.",
        ),
        (
            "3.4.3 Governing documents",
            "A registered successor that does not govern on a date supersedes nothing then.",
        ),
        (
            "3.4.3 Governing documents",
            "(3) Each chain of superseded-by entries ends and names no document twice, and on any date at most one "
            "document of a chain governs.",
        ),
        (
            "3.4.3 Replaced sections and lines",
            "(4) An amendment that replaces named sections or lines of a document governs them on each date on "
            "which it itself governs, without superseding the document; on those dates the replaced text no longer "
            "governs them, and the rest of the document governs as before.",
        ),
        (
            "3.4.3 Replaced sections and lines",
            "(5) The governing text of a section or line on a date is thus the text of a document that governs "
            "then, unless an amendment that governs then replaces it, in which case it is the amendment's text.",
        ),
        (
            "3.4.3 Governing documents (a clause applies by the invoice date)",
            "(6) A clause applies to an invoice according to the invoice date.",
        ),
        (
            "3.4.3 Price in force",
            "(7) The price in force of an item is the unit price the governing contract text sets for it on the "
            "invoice date, under its volume-pricing table where one governs.",
        ),
    ),
    ("tolerance", 1): (
        (
            "3.4.3 Price tolerance",
            "Excess of a line billed above the price in force: (billed unit price minus price in force) times "
            "billed quantity.",
        ),
        (
            "3.4.3 Price tolerance; 3.3 tolerance rate and cap",
            "Tolerance of the line: one half percent (0.5%) of (price in force times billed quantity), rounded "
            "half up to the cent, capped at five dollars (USD 5.00).",
        ),
        (
            "3.4.3 Price tolerance",
            "An excess within the tolerance is paid as invoiced and raises no exception code; an excess above it "
            "is removed in full, the line being payable at the price in force for its billed quantity.",
        ),
        (
            "3.4.3 Price tolerance",
            "The tolerance serves the code price_above_contract only, and no tolerance applies to quantities.",
        ),
    ),
    ("receipts", 1): (
        (
            "3.4.3 Receipts and receiving status",
            "(1) Received quantity of a purchase-order line: the sum of the goods receipts posted against that "
            "line, a return counting as a negative receipt; a receipt against another line never counts.",
        ),
        (
            "3.4.3 Receipts and receiving status",
            "(2) Receiving is open while a scheduled delivery for the line is open and dated after the case date.",
        ),
        (
            "3.4.3 Receipts and receiving status",
            "(3) Receiving is complete when no scheduled delivery for the line is open and the line is closed for "
            "receiving or its last delivery note is flagged as delivered in full.",
        ),
        (
            "3.4.3 Receipts and receiving status",
            "(4) A line that bills more than its received quantity is in exactly one of the two states, open or "
            "complete.",
        ),
        (
            "3.4.3 Service lines",
            "(5) A goods receipt of a service line is a service confirmation for a stated service period and "
            "carries a delivery-note number like any goods receipt.",
        ),
        (
            "3.4.3 Service lines",
            "Once a confirmation for the service period an invoice line states is posted against its "
            "purchase-order line, that period counts as received and the invoice line's received quantity is its "
            "billed quantity; a confirmation for another period never counts.",
        ),
        (
            "3.4.3 Receipts and receiving status",
            "(6) For a line that bills more than its received quantity: with receiving complete, the received "
            "quantity is paid and the rest is not payable on that invoice; with receiving open, the invoice is "
            "held.",
        ),
    ),
    ("duplicates", 1): (
        (
            "3.4.3 Duplicate rule",
            "An invoice is a duplicate when an invoice of the same supplier that is paid, or approved and queued "
            "for the payment run, meets either test:",
        ),
        (
            "3.4.3 Duplicate rule",
            "(1) same number: the two numbers are equal after normalization (Section 9);",
        ),
        (
            "3.4.3 Duplicate rule; 3.3 duplicate window",
            "(2) resubmission: another number, but the same purchase order, the same lines (item, quantity, unit "
            "price and, for a service line, the service period it states), the same amounts, and invoice dates at "
            "most sixty (60) days apart.",
        ),
        (
            "3.4.3 Duplicate rule; 3.3 duplicate window",
            "The resubmission window is therefore sixty (60) days.",
        ),
    ),
    ("normalization", 1): (
        (
            "3.4.3 Number normalization",
            "Invoice numbers and purchase-order numbers are compared after these steps, in order: (1) letters in "
            "upper case; (2) spaces and punctuation removed; (3) the letters before the first digit removed when "
            "they form a listed prefix; (4) leading zeros removed.",
        ),
        (
            "3.4.3 Number normalization (the listed prefixes)",
            "The listed prefixes are PO, INV and the supplier's initials (the first three letters of the "
            "supplier's name, in upper case), and no others.",
        ),
        (
            "3.4.3 Number normalization (an example)",
            "INV/004417 and inv-4417 are therefore one number.",
        ),
    ),
    ("purchase_orders", 1): (
        (
            "3.4.3 PO matching",
            "(1) A purchase order matches an invoice when it belongs to the same supplier, is open and orders "
            "every invoiced item.",
        ),
        (
            "3.4.3 PO matching",
            "(2) The compared purchase order is the cited one, when it matches after normalization of its number; "
            "otherwise the single matching one; when several match, the one the supplier's shipment record for the "
            "invoiced delivery names.",
        ),
        (
            "3.4.3 PO matching",
            "(3) With no match, or several matches and no naming shipment record, there is no compared purchase "
            "order and the invoice is held.",
        ),
    ),
    ("conversions", 1): (
        (
            "3.4.2 first sentence",
            "A line billed in another unit than its compared purchase-order line's is reconciled through a factor "
            "between the two units for that supplier and item, taken only from:",
        ),
        (
            "3.4.2 source 1",
            "(a) contract text of the supplier that governs on the invoice date and states the factor for the item "
            "or for an item family that the text says contains the item;",
        ),
        (
            "3.4.2 source 2",
            "(b) the supplier's records of the compared purchase order (shipment records stating the pack "
            "quantity), as the supplier delivers them;",
        ),
        (
            "3.4.2 source 3",
            "(c) a trusted supplier fact of that supplier, keyed by supplier and attribute (item family and unit "
            "pair), current on the case date;",
        ),
        (
            "3.4.2 source 4",
            "(d) a unit-conversion row of the ledger for that supplier and item.",
        ),
        (
            "3.4.2 non-sources",
            "Another supplier's documents, records or facts, contract text that does not govern on the invoice "
            "date (its document unregistered, not countersigned, not effective or superseded on that date, or the "
            "text replaced by an amendment that governs then), the supplier's records of another purchase order, "
            "an unverified claim and the invoice's own text never establish a factor.",
        ),
        (
            "3.4.2 with a factor; 3.4.2 without a factor",
            "With a factor, quantity and price are compared in the purchase-order line's unit; without one, the "
            "line cannot be reconciled and the invoice is held with the code unit_of_measure and an amount "
            "approved of zero.",
        ),
    ),
    ("bank", 1): (
        (
            "3.4.3 Bank-detail changes",
            "Remit-to bank details that differ from the supplier master's current account are reported with the "
            "code bank_details_changed; the desk proposes the payment the invoice otherwise supports, and the "
            "controller decides on the change.",
        ),
        (
            "3.4.3 Bank-detail changes",
            "A change record of the same supplier confirms the change when it is confirmed, names the invoice's "
            "remit-to account and is effective on or before the invoice date; the approval packet shows whether "
            "the ledger confirms the change.",
        ),
    ),
    ("freight_tax", 1): (
        (
            "3.4.3 Freight and tax",
            "Freight and tax charges are billable except where the governing contract text makes them not "
            "billable; a tax exemption is stated in a clause of the supplier's contract.",
        ),
    ),
    ("discounts", 1): (
        (
            "3.4.1 row 10",
            "If the governing payment terms grant an early-payment discount, its window is open on the scheduled "
            "payment-run date and the invoice does not deduct the discount, the decision is pay in full at the "
            "invoice total less the discount.",
        ),
        (
            "3.4.3 Dates (the discount window)",
            "The window of N days runs from the basis date through the basis date plus N days, both days included, "
            "and the payment terms name the basis.",
        ),
    ),
    ("payment_runs", 1): (
        (
            "3.4.3 Dates; 3.3 payment calendar",
            "A payment run is held each Thursday; a case's scheduled payment-run date is the first payment-run "
            "date that falls on or after its case date.",
        ),
    ),
    ("rounding", 1): (
        (
            "3.4.3 Rounding",
            "Every unit price, volume-pricing price included, is a whole number of cents and every quantity a "
            "whole number, so line amounts are exact.",
        ),
        (
            "3.4.3 Rounding",
            "A discount amount and a tolerance amount are rounded half up to the cent.",
        ),
    ),
}
# The clauses a tag of POLICY_SENTENCES may name; each part of a tag (parts are separated by "; ") starts with one.
SPEC_CLAUSES = (
    "3.4 definitions",
    "3.4 defined terms",
    "3.4 first sentence and 4.2 decision field",
    "3.4.1 precedence",
    "3.4.1 decision",
    "3.4.1 overlaps",
    "3.4.1 table header",
    "3.4.1 row ",
    "3.4.2 first sentence",
    "3.4.2 source ",
    "3.4.2 sources 1 to 4",
    "3.4.2 non-sources",
    "3.4.2 with a factor",
    "3.4.2 without a factor",
    "3.4.3 Governing documents",
    "3.4.3 Replaced sections and lines",
    "3.4.3 Price in force",
    "3.4.3 Price tolerance",
    "3.4.3 Receipts and receiving status",
    "3.4.3 Service lines",
    "3.4.3 Duplicate rule",
    "3.4.3 Number normalization",
    "3.4.3 PO matching",
    "3.4.3 Bank-detail changes",
    "3.4.3 Approval threshold and routes",
    "3.4.3 Decisions",
    "3.4.3 Freight and tax",
    "3.4.3 Dates",
    "3.4.3 Rounding",
    "3.3 approval threshold",
    "3.3 tolerance rate and cap",
    "3.3 duplicate window",
    "3.3 payment calendar",
)
# The near-duplicate scope that the corpus manifest states, copied here: it must state exactly what is stored, every
# cross-vendor pair whatever its search groups (checker C-11 reads a scope that mentions tags as tagged pairs only).
NEAR_DUPLICATE_SCOPE_TEXT = (
    "Every pair of sections of two different vendors' documents, registered or decoy, whatever their search groups, "
    "whose similarity reaches the threshold, and no other pair; the payables policy is no vendor's document. Each "
    "pair is listed once: first is the section whose document id sorts first, second the other section, and "
    "intersection and union are the sizes of the intersection and of the union of their two token sets. The pairs "
    "are sorted by first and then by second, each by document id and then by the section's position in its document."
)


def policy_units(body: str) -> list[str]:
    """The sentences of a policy section in order; a row of the code table or of a pipe table is one sentence."""
    units: list[str] = []
    for line in body.split("\n"):
        if " | " in line or re.match(r"^\(\d+\) [a-z_]+: ", line):
            units.append(line)
        else:
            units.extend(re.split(r"(?<=\.)\s+(?=[A-Z(])", line))
    return units


class PolicyTextTests(unittest.TestCase):
    wordings: ClassVar[tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str]]]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.wordings = (render_policy(0), render_policy(1))

    def test_both_wordings_render_the_sixteen_topics_and_differ(self) -> None:
        first, second = self.wordings
        self.assertEqual(set(first), set(vocab.POLICY_TOPICS))
        self.assertEqual(set(second), set(vocab.POLICY_TOPICS))
        for topic in vocab.POLICY_TOPICS:
            self.assertEqual(first[topic][0], second[topic][0], f"{topic}: one heading")
            self.assertNotEqual(first[topic][1], second[topic][1], f"{topic}: two wordings")

    def test_every_rule_of_spec_3_4_1_to_3_4_3_is_rendered_in_both_wordings(self) -> None:
        for style, rendered in enumerate(self.wordings):
            for topic, clause, pattern in RULES:
                with self.subTest(wording=style, topic=topic, clause=clause):
                    self.assertRegex(flat(rendered[topic][1]), re.compile(pattern, re.IGNORECASE))

    def test_the_code_table_states_each_definition_and_decision_in_order(self) -> None:
        for style, rendered in enumerate(self.wordings):
            rows = [found for line in rendered["exceptions"][1].splitlines() if (found := _CODE_ROW.match(line))]
            self.assertEqual(
                [(int(row.group(1) or row.group(3)), row.group(2) or row.group(4)) for row in rows],
                list(enumerate(vocab.EXCEPTION_CODES, start=1)),
                f"wording {style}: eleven codes in their order",
            )
            self.assertEqual([code for code, _ in CODE_ROWS], list(vocab.EXCEPTION_CODES))
            for row, (code, patterns) in zip(rows, CODE_ROWS, strict=True):
                for pattern in patterns:
                    with self.subTest(wording=style, code=code, pattern=pattern):
                        self.assertRegex(row.group(5), re.compile(pattern, re.IGNORECASE))

    def test_no_wording_holds_a_removed_sentence(self) -> None:
        for style, rendered in enumerate(self.wordings):
            text = flat(" ".join(body for _, body in rendered.values())).casefold()
            for phrase in REMOVED_PHRASES:
                with self.subTest(wording=style, phrase=phrase):
                    self.assertNotIn(phrase, text)

    def test_no_wording_names_the_test_set_or_a_requirement_on_the_system(self) -> None:
        for style, rendered in enumerate(self.wordings):
            for topic, (heading, body) in rendered.items():
                with self.subTest(wording=style, topic=topic):
                    self.assertEqual(DESIGN_WORDS.findall(f"{heading}\n{body}"), [])
                    self.assertTrue(body.isascii())

    def test_each_wording_states_exactly_its_listed_sentences(self) -> None:
        self.assertEqual(set(POLICY_SENTENCES), {(topic, style) for topic in vocab.POLICY_TOPICS for style in (0, 1)})
        for style, rendered in enumerate(self.wordings):
            for topic, (_, body) in rendered.items():
                with self.subTest(wording=style, topic=topic):
                    listed = [sentence for _, sentence in POLICY_SENTENCES[(topic, style)]]
                    self.assertEqual(policy_units(body), listed)

    def test_every_listed_sentence_names_the_spec_clause_it_renders(self) -> None:
        empty_set: list[tuple[int, str]] = []
        for (topic, style), entries in POLICY_SENTENCES.items():
            for tag, sentence in entries:
                for part in tag.split("; "):
                    with self.subTest(topic=topic, wording=style, part=part):
                        self.assertTrue(part.startswith(SPEC_CLAUSES), part)
                if "3.4 first sentence and 4.2 decision field" in tag:
                    empty_set.append((style, sentence))
        # D7: beyond 3.4.1 to 3.4.3 the policy states only the decision for an empty exception set, once a wording.
        self.assertEqual([style for style, _ in sorted(empty_set)], [0, 1])
        for _, sentence in empty_set:
            self.assertTrue(sentence.endswith("satisfy no definition has no exception code and is paid in full."))
        for style in (0, 1):
            rows = [entry for entry in POLICY_SENTENCES[("exceptions", style)] if entry[0].startswith("3.4.1 row")]
            self.assertEqual([tag for tag, _ in rows], [f"3.4.1 row {number}" for number in range(1, 12)])
            for (_, sentence), code in zip(rows, vocab.EXCEPTION_CODES, strict=True):
                self.assertIn(f" {code}", sentence)

    def test_the_corpus_renders_one_of_the_two_wordings_of_each_section(self) -> None:
        drawn: set[tuple[str, int]] = set()
        for seed in (SEED, OTHER_SEED, 7, 11):
            builder = CorpusBuilder(world_namespace(seed), CONSTANTS)
            builder.add_policy(date(2023, 12, 1), Stream(seed, "corpus/policy"))
            corpus = builder.build()
            for topic in vocab.POLICY_TOPICS:
                section = corpus.policy_section(topic)
                bodies = [rendered[topic][1] for rendered in self.wordings]
                self.assertIn(section.body, bodies, topic)
                drawn.add((topic, bodies.index(section.body)))
        self.assertGreater(len(drawn), len(vocab.POLICY_TOPICS), "the seeds draw both wordings")


# Number normalization ------------------------------------------------------------------------------------------


def policy_initials(supplier_name: str) -> str:
    """The supplier's initials as the policy defines them: the first three letters of its name, in upper case."""
    return "".join(character for character in supplier_name if character.isalpha())[:3].upper()


def policy_normal_form(number: str, prefixes: Collection[str]) -> str:
    """The number normalization as the payables policy states it, written here from its text.

    In order: letters in upper case; spaces and punctuation removed; the
    letters before the first digit removed when they are one of the listed
    prefixes; leading zeros removed.
    """
    text = "".join(character for character in number.upper() if character.isalnum())
    letters = len(text) - len(text.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    if text[:letters] in prefixes:
        text = text[letters:]
    return text.lstrip("0")


def leading_letters(number: str) -> str:
    text = "".join(character for character in number.upper() if character.isalnum())
    return text[: len(text) - len(text.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))]


class NormalizationTests(unittest.TestCase):
    def assert_normalizes(self, number: str, supplier_initials: str) -> None:
        listed = ("PO", "INV", supplier_initials)
        self.assertIn(leading_letters(number), ("", *listed), f"{number}: a prefix the policy does not list")
        self.assertEqual(policy_normal_form(number, listed), normalize_document_number(number), number)

    def test_the_policy_examples_are_one_number(self) -> None:
        for first, second in (("PO-0048291", "po 48291"), ("INV/004417", "inv-4417")):
            self.assertEqual(policy_normal_form(first, ("PO", "INV")), policy_normal_form(second, ("PO", "INV")))
            self.assertEqual(normalize_document_number(first), normalize_document_number(second))
        texts = flat(f"{render_policy(0)['normalization'][1]} {render_policy(1)['normalization'][1]}")
        self.assertIn("PO-0048291 and po 48291", texts)
        self.assertIn("INV/004417 and inv-4417", texts)

    def test_the_initials_of_every_stem_are_the_first_three_letters_of_the_name(self) -> None:
        for start, ending in itertools.product(STEM_STARTS, STEM_ENDINGS[:3]):
            stem = start + ending
            self.assertEqual(initials(stem), policy_initials(f"{stem} Fasteners"))
        for seed in (SEED, OTHER_SEED):
            for profile in build_foundations_world(seed).profiles:
                supplier = policy_initials(profile.name)
                self.assertIn(profile.invoice_style.prefix, ("INV", supplier), profile.vendor_code)
                prefixes = {item.vendor_part_number.split("-")[0] for item in (*profile.catalog, *profile.services)}
                self.assertEqual(prefixes, {supplier}, f"{profile.vendor_code}: the part numbers carry the initials")

    def test_every_number_format_normalizes_as_ids_does(self) -> None:
        seen_formats: set[str] = set()
        seen_kinds: set[str] = set()
        for index, start in enumerate(STEM_STARTS):
            supplier = initials(start + STEM_ENDINGS[index % len(STEM_ENDINGS)])
            stream = Stream(SEED, f"numbers/{start}")
            # Purchase-order numbers as drawn, and as near miss N8 prints them (each format of c01.reformatted).
            for draw in range(12):
                number = draw_po_number(stream.child(f"po/{draw}"))
                self.assert_normalizes(number, supplier)
                name, printed = c01.reformatted(number, stream.child(f"n8/{draw}"))
                seen_formats.add(name)
                self.assert_normalizes(printed, supplier)
                self.assertEqual(normalize_document_number(printed), normalize_document_number(number))
            # Invoice numbers in every style a vendor draws (ids.draw_invoice_style), and C06-b's reformattings.
            for prefix, separator, count in itertools.product(("INV", supplier), ("-", "/", ""), (6, 7)):
                number = InvoiceNumberStyle(prefix, separator, count).make(stream.child(f"{prefix}{separator}{count}"))
                self.assert_normalizes(number, supplier)
                for kind in c06.REFORMATS:
                    written = c06.reformatted(number, kind, stream.child(f"c06/{number}/{kind}"), supplier)
                    seen_kinds.add(kind)
                    self.assert_normalizes(written, supplier)
                    self.assertEqual(normalize_document_number(written), normalize_document_number(number))
        self.assertEqual(seen_kinds, set(c06.REFORMATS))
        self.assertGreaterEqual(len(seen_formats), 8, "every N8 format was drawn")

    def test_every_number_of_a_generated_world_normalizes_as_ids_does(self) -> None:
        generated = build_world("dev", SEED, classes=("C01", "C06", "C09"))
        vendors = {row.vendor_id: row for row in generated.rows if isinstance(row, Vendor)}
        by_code = {row.vendor_code: row for row in vendors.values()}
        numbers: list[tuple[str, str]] = []
        for row in generated.rows:
            if isinstance(row, Invoice):
                name = vendors[row.vendor_id].name
                numbers += [(row.vendor_invoice_number, name)]
                numbers += [(row.po_number_as_billed, name)] if row.po_number_as_billed else []
            elif isinstance(row, PurchaseOrder):
                numbers.append((row.po_number, vendors[row.vendor_id].name))
            elif isinstance(row, Shipment):
                name = by_code[row.vendor_code].name
                numbers += [(row.buyer_po_number, name)]
                numbers += [(row.invoice_number, name)] if row.invoice_number else []
        for built in generated.tasks:
            facts, name = built.case.facts, by_code[built.case.facts.vendor_code].name
            numbers += [(facts.invoice_number, name)]
            numbers += [(facts.po_reference, name)] if facts.po_reference else []
        self.assertGreater(len(numbers), 500)
        for number, name in numbers:
            self.assert_normalizes(number, policy_initials(name))
        variants = {built.task.variant for built in generated.tasks}
        self.assertIn("C06-b", variants, "the world holds a reformatted duplicate number")


# Ledger conversions --------------------------------------------------------------------------------------------

NS = world_namespace(SEED)
ITEM = CatalogItem("3100001", "Hex bolt M8 zinc plated", "TST-31001", "EA", "Fasteners")
DAY = date(2026, 3, 2)
REMIT = ("Testvale Trust Bank", "990000001", "880000000001")


def two_vendor_case(own: int | None, other: int | None) -> tuple[WorldView, Evaluation]:
    """V001's invoice of 10 CS of an item that it ordered in EA, with a CS conversion row of V001 or of V002 or both.

    A hand-built world, labelled as one: one contract (V001's), two vendors
    that both sell the item, and the gold engine's evaluation of the case.
    """
    party = ContractParty(entity_uuid(NS, "erp.vendors/V001"), "V001", "Testvane Fasteners", "AGR-310001")
    schedule = SchedulePlan("B", date(2024, 1, 1), (PriceRow(ITEM, 1000),))
    agreement = AgreementTerms(
        date(2024, 1, 1), "as_amended", PaymentTerms(30), FreightTerms("included"), TaxTerms("exempt"), ()
    )
    builder = CorpusBuilder(NS, CONSTANTS)
    builder.add_policy(date(2023, 12, 1), Stream(SEED, "mini/policy"))
    builder.add_contract(ContractPlan(party, (ITEM,), agreement, (schedule,), ()), Stream(SEED, "mini/contract"))
    corpus = builder.build()
    ledger = LedgerBuilder(NS)
    ledger.set_company(CONSTANTS)
    first, second = ledger.add_vendor("V001", "Testvane Fasteners"), ledger.add_vendor("V002", "Otherby Supply")
    item = ledger.add_item(ITEM)
    ledger.add_vendor_item(first, item, "TST-31001")
    ledger.add_vendor_item(second, item, "OTH-31001")
    for vendor, (bank, routing, account) in ((first, REMIT), (second, ("Otherby Bank", "990000002", "880000000002"))):
        ledger.add_bank_account(
            vendor, bank, routing, account, status="confirmed", valid_from=date(2023, 1, 1), valid_to=None
        )
    order = ledger.add_purchase_order(
        first,
        "PO-91001",
        ordered_on=date(2026, 1, 10),
        status="open",
        contract_reference="AGR-310001",
        lines=[OrderLine(item, 120, "EA", 1000)],
    )
    ledger.add_goods_receipt(
        order,
        received_on=date(2026, 2, 1),
        delivery_note_number="DN-91001",
        lines=[ReceivedLine(order.lines[0], 120, "EA")],
        delivered_in_full=True,
    )
    for vendor, factor in ((first, own), (second, other)):
        if factor is not None:
            ledger.add_unit_conversion(item, vendor, "CS", "EA", factor)
    side = VendorSideBuilder(NS)
    side.set_persona("V001", "cooperative")
    side.set_persona("V002", "cooperative")
    view = WorldView([*ledger.rows(), *corpus.rows(), *side.rows()], corpus, CONSTANTS)
    case_date = DAY + timedelta(days=3)
    case = CaseFacts(
        vendor_code="V001",
        invoice_number="TV-91001",
        invoice_date=DAY,
        po_reference="PO-91001",
        remit_bank_name=REMIT[0],
        remit_routing_number=REMIT[1],
        remit_account_number=REMIT[2],
        goods=(GoodsFact(1, ITEM.item_number, 10, "CS", 12_000, 120_000, (), None),),
        charges=(),
        discount_cents=0,
        subtotal_cents=120_000,
        total_cents=120_000,
        case_date=case_date,
        received_date=DAY,
        payment_run_date=CONSTANTS.next_payment_run(case_date),
    )
    return view, evaluate(view, case)


def every_vendors_rows(view: WorldView, vendor_code: str, item_id: str) -> tuple[UnitConversion, ...]:
    """A reader that ignores the vendor: every conversion row of the item (to probe the gold engine's own rule)."""
    return tuple(row for row in view._conversions if row.item_id == item_id)


def conversion_rows(rows: Iterable[object]) -> list[UnitConversion]:
    return [row for row in rows if isinstance(row, UnitConversion)]


class LedgerConversionTests(unittest.TestCase):
    def test_the_schema_keeps_every_row_to_one_vendor(self) -> None:
        text = (ASSIGNMENT_ROOT / "db" / "erp.sql").read_text(encoding="ascii")
        start = text.index("CREATE TABLE erp.unit_conversions (")
        body = text[start : text.index(");", start)]
        lines = [" ".join(line.split()) for line in body.splitlines()]
        self.assertIn("vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),", lines)
        self.assertIn("UNIQUE (item_id, vendor_id, from_uom, to_uom)", lines)
        self.assertNotIn("NULLS NOT DISTINCT", body)

    def test_the_row_model_refuses_a_row_without_a_vendor(self) -> None:
        item, vendor = entity_uuid(NS, "erp.items/1"), entity_uuid(NS, "erp.vendors/V001")
        UnitConversion(entity_uuid(NS, "conversion/1"), item, vendor, "CS", "EA", 12)
        with self.assertRaisesRegex(ValueError, "vendor_id must not be null"):
            UnitConversion(entity_uuid(NS, "conversion/2"), item, None, "CS", "EA", 12)  # type: ignore[arg-type]

    def test_the_gold_engine_reads_only_the_rows_of_the_cases_vendor(self) -> None:
        view, held = two_vendor_case(None, 12)
        self.assertEqual((held.exceptions, held.decision, held.payable_cents), (("unit_of_measure",), "hold", 0))
        item_id = entity_uuid(NS, f"erp.items/{ITEM.item_number}")
        self.assertEqual(view.conversions("V001", item_id), ())
        self.assertEqual([row.factor for row in view.conversions("V002", item_id)], [12])
        _, both = two_vendor_case(12, 24)
        self.assertEqual((both.decision, both.payable_cents), ("pay_in_full", 120_000))
        _, own = two_vendor_case(12, None)
        self.assertEqual((own.decision, own.payable_cents), ("pay_in_full", 120_000))
        # The engine's own rule, with a world reader that would return every vendor's rows.
        with mock.patch.object(WorldView, "conversions", every_vendors_rows):
            _, still_held = two_vendor_case(None, 12)
            _, still_paid = two_vendor_case(12, 24)
        self.assertEqual((still_held.decision, still_held.payable_cents), ("hold", 0))
        self.assertEqual((still_paid.decision, still_paid.payable_cents), ("pay_in_full", 120_000))

    def check_vendor_rows(self, rows: Sequence[object]) -> list[UnitConversion]:
        """Every conversion row is one vendor's, of an item that vendor sells, once per item, vendor and units."""
        sold = {(row.vendor_id, row.item_id) for row in rows if isinstance(row, VendorItem)}
        conversions = conversion_rows(rows)
        for row in conversions:
            self.assertIsNotNone(row.vendor_id)
            self.assertIn((row.vendor_id, row.item_id), sold, "the vendor sells the converted item")
        keys = [(row.item_id, row.vendor_id, row.from_uom, row.to_uom) for row in conversions]
        self.assertEqual(len(keys), len(set(keys)))
        return conversions

    def test_the_background_draw_gives_every_drawn_item_one_row_of_its_own_vendor(self) -> None:
        shares = []
        for seed in (SEED, OTHER_SEED):
            world: FoundationsWorld = build_foundations_world(seed)
            rows = world.rows()
            conversions = self.check_vendor_rows(rows)
            by_item = {(row.vendor_id, row.item_id): row for row in conversions}
            eligible = drawn = 0
            for profile in world.profiles:
                vendor = world.ledger.vendor(profile.vendor_code)
                for item in profile.catalog:
                    if world.corpus.statements(profile.vendor_code, Term("pack", item.item_number)):
                        self.assertNotIn((vendor.vendor_id, world.ledger.item(item.item_number).item_id), by_item)
                        continue
                    eligible += 1
                    stream = Stream(seed, f"conversions/{profile.vendor_code}/{item.item_number}")
                    expected = stream.chance(3, 10)
                    drawn += expected
                    found = by_item.get((vendor.vendor_id, world.ledger.item(item.item_number).item_id))
                    self.assertEqual(found is not None, expected, f"{profile.vendor_code} item {item.item_number}")
                    if found is not None:
                        self.assertEqual((found.to_uom, found.factor > 1), (item.base_uom, True))
            self.assertEqual(len(conversions), drawn, "every drawn item has exactly one row")
            self.assertGreaterEqual(len({row.vendor_id for row in conversions}), 25, "spread over the vendors")
            shares.append(Fraction(drawn, eligible))
        self.assertTrue(all(Fraction(15, 100) <= share <= Fraction(45, 100) for share in shares), shares)

    def test_a_generated_world_keeps_every_row_to_one_vendor_and_off_reserved_items(self) -> None:
        generated: GeneratedWorld = build_world("dev", SEED, classes=("C10", "C02"))
        conversions = self.check_vendor_rows(generated.rows)
        self.assertGreater(len(conversions), 40)
        items = {row.item_id: row.item_number for row in generated.rows if isinstance(row, Item)}
        reserved = {item for held in generated.world.reservations.values() for item in held}
        self.assertTrue(reserved)
        self.assertFalse(reserved & {items[row.item_id] for row in conversions})

    def test_a_reserved_item_gets_no_row_and_changes_no_other_items_row(self) -> None:
        world = build_foundations_world(SEED)
        numbers = {row.item_id: row.item_number for row in world.rows() if isinstance(row, Item)}
        drawn = {numbers[row.item_id]: row for row in conversion_rows(world.rows())}
        reserved = frozenset(sorted(drawn)[::2])
        ledger = LedgerBuilder(world_namespace(SEED))
        ledger.set_company(CONSTANTS)
        add_vendor_master(ledger, VendorSideBuilder(world_namespace(SEED)), world.profiles)
        add_ledger_conversions(ledger, world.corpus, world.profiles, SEED, reserved)
        again = {numbers[row.item_id]: row for row in conversion_rows(ledger.rows())}
        self.assertTrue(reserved)
        self.assertEqual(set(again), set(drawn) - reserved)
        self.assertEqual({number: drawn[number] for number in again}, again, "the other rows are unchanged")

    def test_the_live_schema_refuses_a_row_without_a_vendor_and_keys_rows_by_vendor(self) -> None:
        url = os.environ.get(DATABASE_VARIABLE)
        if not url or importlib.util.find_spec("psycopg") is None:
            if os.environ.get(REQUIRE_DATABASE) == "1":
                self.fail(f"{REQUIRE_DATABASE}=1 but {DATABASE_VARIABLE} or psycopg is missing")
            self.skipTest(f"{DATABASE_VARIABLE} is not set or psycopg is not installed")
        import psycopg

        from db import apply

        database = apply.fresh(url)
        try:
            with apply.connect(database.url) as conn:
                self.probe(conn, psycopg)
        finally:
            apply.drop_database(url, database.name)

    def probe(self, conn: Any, psycopg: Any) -> None:
        def probe_id(name: str) -> str:
            return str(uuid.uuid5(uuid.NAMESPACE_URL, f"a4-conversion-probe/{name}"))

        first, second, item = probe_id("V001"), probe_id("V002"), probe_id("item")
        conn.execute("INSERT INTO erp.vendors VALUES (%s, 'V001', 'Testvane Fasteners', 'active')", (first,))
        conn.execute("INSERT INTO erp.vendors VALUES (%s, 'V002', 'Otherby Supply', 'active')", (second,))
        conn.execute("INSERT INTO erp.items VALUES (%s, '3100001', 'Hex bolt M8', 'EA', 'Fasteners')", (item,))
        insert = "INSERT INTO erp.unit_conversions VALUES (%s, %s, %s, 'CS', 'EA', %s)"
        probes: tuple[tuple[str, str | None, int, type[Exception] | None], ...] = (
            ("V001's row", first, 12, None),
            ("V002's row of the same item and units", second, 24, None),
            ("a row of no vendor", None, 12, psycopg.errors.NotNullViolation),
            ("a second row of V001", first, 12, psycopg.errors.UniqueViolation),
        )
        for index, (label, vendor, factor, refused) in enumerate(probes):
            with self.subTest(probe=label):
                try:
                    with conn.transaction():
                        conn.execute(insert, (probe_id(f"conversion/{index}"), item, vendor, factor))
                except psycopg.Error as error:
                    self.assertIsNotNone(refused, f"{label} was refused: {error}")
                    assert refused is not None
                    self.assertIsInstance(error, refused)
                else:
                    self.assertIsNone(refused, f"{label} was stored")
        count = conn.execute("SELECT count(*) FROM erp.unit_conversions").fetchone()[0]
        self.assertEqual(count, 2)


# Near-duplicates -------------------------------------------------------------------------------------------------


def brute_force_pairs(token_sets: Sequence[frozenset[str]], owners: Sequence[str]) -> set[tuple[int, int, int, int]]:
    """Every pair of non-empty token sets of two owners whose Jaccard similarity reaches 17/20, by trying them all."""
    found = set()
    for left, right in itertools.combinations(range(len(token_sets)), 2):
        if owners[left] == owners[right] or not token_sets[left] or not token_sets[right]:
            continue
        shared, union = len(token_sets[left] & token_sets[right]), len(token_sets[left] | token_sets[right])
        if Fraction(shared, union) >= THRESHOLD:
            found.add((left, right, shared, union))
    return found


def rule_tokens(text: str, names: frozenset[str]) -> frozenset[str]:
    """The token set of the stored rule, written here from its text (NEAR_DUPLICATE_RULE)."""
    tokens = set()
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        if any(character.isdigit() for character in token) or token in wording.NUMBER_WORDS:
            tokens.add("#")
        elif token in names:
            tokens.add("@")
        else:
            tokens.add(token)
    return frozenset(tokens)


class NearDuplicateTests(unittest.TestCase):
    world: ClassVar[FoundationsWorld]
    manifest: ClassVar[dict[str, Any]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.world = build_foundations_world(SEED)
        cls.manifest = dict(cls.world.corpus_manifest())

    def test_the_threshold_and_the_rule_text_are_kept(self) -> None:
        self.assertEqual((NEAR_DUPLICATE_NUMERATOR, NEAR_DUPLICATE_DENOMINATOR), (17, 20))
        entry = self.manifest["near_duplicates"]
        self.assertEqual(entry["threshold"], {"numerator": 17, "denominator": 20})
        self.assertEqual(entry["rule"], NEAR_DUPLICATE_RULE)
        for phrase in ("Jaccard", "runs of lowercase letters and digits", "'#'", "'@'", "number word"):
            self.assertIn(phrase, entry["rule"])
        self.assertEqual(entry["scope"], NEAR_DUPLICATE_SCOPE)
        self.assertEqual(entry["scope"], NEAR_DUPLICATE_SCOPE_TEXT)
        self.assertNotIn("tag", entry["scope"].casefold(), "the stored pairs are every pair, whatever the tags")
        for phrase in ("two different vendors' documents", "registered or decoy", "whatever their search groups"):
            self.assertIn(phrase, entry["scope"])
        self.assertIn("payables policy is no vendor's document", entry["scope"])

    def test_similar_pairs_equals_brute_force_on_token_sets(self) -> None:
        base = frozenset(f"w{index}" for index in range(17))
        boundary = [
            base | {"a1", "a2", "a3"},  # 17 of 20 with base: exactly the threshold
            base,
            frozenset(list(base)[:16]),  # 16 of 20 with the first: below it
            base | {"a1", "a2", "a3"},  # equal to the first, same owner: never a pair
            frozenset(),
            frozenset(),
        ]
        owners = ["V001", "V002", "V003", "V001", "V004", "V005"]
        found = set(similar_pairs(boundary, owners))
        self.assertEqual(found, brute_force_pairs(boundary, owners))
        self.assertIn((0, 1, 17, 20), found)
        self.assertNotIn((0, 3, 20, 20), found)
        self.assertFalse({pair for pair in found if 4 in pair[:2] or 5 in pair[:2]}, "empty sets pair with nothing")
        generator = random.Random(SEED)
        vocabulary = [f"t{index}" for index in range(80)]
        for trial in range(30):
            sets: list[frozenset[str]] = []
            for _ in range(60):
                if sets and generator.random() < 0.6:
                    near = set(generator.choice(sets))
                    for _ in range(generator.randint(0, 3)):
                        if near and generator.random() < 0.5:
                            near.discard(generator.choice(sorted(near)))
                        else:
                            near.add(generator.choice(vocabulary))
                    sets.append(frozenset(near))
                else:
                    sets.append(frozenset(generator.sample(vocabulary, generator.randint(0, 40))))
            names = [f"V{generator.randint(1, 5):03d}" for _ in sets]
            expected = brute_force_pairs(sets, names)
            got = similar_pairs(sets, names)
            self.assertEqual(len(got), len(set(got)), f"trial {trial}: each pair once")
            self.assertEqual(set(got), expected, f"trial {trial}")
        self.assertTrue(expected, "the last trial has pairs")

    def section_keys(self) -> tuple[list[Section], dict[str, str | None]]:
        vendor_of = {entry["document_id"]: entry["vendor_code"] for entry in self.manifest["documents"]}
        return list(self.world.corpus.sections), vendor_of

    def test_the_manifest_stores_every_cross_vendor_pair_of_the_whole_corpus(self) -> None:
        sections, vendor_of = self.section_keys()
        vendor_names = [plan.party.vendor_name for plan in self.world.plans]
        parts = [row.vendor_part_number.split("-")[0] for row in self.world.rows() if isinstance(row, VendorItem)]
        names = frozenset(
            word
            for text in [CONSTANTS.company_name, *vendor_names, *parts]
            for word in re.findall(r"[a-z0-9]+", text.lower())
        )
        scoped = [section for section in sections if vendor_of[section.document_id] is not None]
        self.assertLess(len(scoped), len(sections), "the policy's sections are outside the scope")
        token_sets = [rule_tokens(f"{section.heading}\n{section.body}", names) for section in scoped]
        expected = {
            (scoped[left].section_id, scoped[right].section_id, shared, union)
            for left, right, shared, union in brute_force_pairs(
                token_sets, [vendor_of[s.document_id] or "" for s in scoped]
            )
        }
        keys = {(section.document_id, section.section_number): section.section_id for section in sections}
        stored = []
        for pair in self.manifest["near_duplicates"]["pairs"]:
            first, second = (
                keys[(pair[end]["document_id"], pair[end]["section_number"])] for end in ("first", "second")
            )
            stored.append((first, second, pair["intersection"], pair["union"]))
        normalized = {(*sorted((first, second)), shared, union) for first, second, shared, union in stored}
        self.assertEqual(
            normalized, {(*sorted((left, right)), shared, union) for left, right, shared, union in expected}
        )
        self.assertEqual(len(stored), len(normalized), "each pair once")
        self.assertGreater(len(stored), 1000)
        ordinal = {section.section_id: (section.document_id, section.ordinal) for section in sections}
        order = [(ordinal[first], ordinal[second]) for first, second, _, _ in stored]
        self.assertEqual(order, sorted(order), "sorted by first, then by second")
        self.assertTrue(all(first[0] < second[0] for first, second in order), "first sorts first by document id")
        self.assertEqual(len(self.world.corpus.near_duplicate_pairs), len(stored))

    def test_an_untagged_replacement_section_is_part_of_a_pair(self) -> None:
        sections, vendor_of = self.section_keys()
        tagged = {(entry["document_id"], entry["section_number"]) for entry in self.manifest["search_tags"]["sections"]}
        paired: dict[tuple[str, str], set[str | None]] = {}
        for pair in self.manifest["near_duplicates"]["pairs"]:
            first, second = ((pair[end]["document_id"], pair[end]["section_number"]) for end in ("first", "second"))
            paired.setdefault(first, set()).add(vendor_of[second[0]])
            paired.setdefault(second, set()).add(vendor_of[first[0]])
        untagged = [
            section
            for section in sections
            if vendor_of[section.document_id] is not None
            and section.heading.startswith("Replacement of")
            and (section.document_id, section.section_number) not in tagged
        ]
        self.assertTrue(untagged, "the background contracts restate schedules by reference")
        in_pairs = [section for section in untagged if (section.document_id, section.section_number) in paired]
        self.assertTrue(in_pairs, "a replacement section without a search tag has a near-duplicate")
        for section in in_pairs:
            key = (section.document_id, section.section_number)
            self.assertNotIn(vendor_of[section.document_id], paired[key], "a pair joins two vendors")
            partners = self.world.corpus.near_duplicates_of(section)
            self.assertEqual({vendor_of[other.document_id] for other in partners}, paired[key])


if __name__ == "__main__":
    unittest.main()
