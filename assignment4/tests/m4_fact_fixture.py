"""Synthetic past resolutions for M4 tests. Only for a fresh fixture database; writes no payment."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psycopg

# The db package lies at the root of the assignment, which is on the import path only when the suite starts there
# (scripts/check_results.py starts it from scripts/).
ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from db import apply  # noqa: E402


@dataclass(frozen=True)
class FactFixture:
    current: UUID
    decision: UUID
    other_current: UUID
    stale: UUID
    different_family: UUID
    foreign: UUID
    claim: UUID
    not_recalled: UUID


def seed(
    url: str, vendor: UUID, other_vendor: UUID, attribute: str, recalled_line: str, unrecalled_line: str
) -> FactFixture:
    """The attributes are the conversion keys of three billed lines of the case, so each of their facts would be
    offered if it were recalled; the fact of unrecalled_line is not."""
    if not re.fullmatch(r"/a4_fresh_[0-9a-f]{12}", urlsplit(url).path):
        raise ValueError("the memory fixture needs a fresh scratch database")
    current, other_current, stale, wrong_family, foreign, claim, not_recalled = (uuid4() for _ in range(7))
    source_cases = [(vendor, uuid4(), uuid4(), uuid4()), (other_vendor, uuid4(), uuid4(), uuid4())]
    # The clerk requested approval of a held, zero-amount resolution. Its approval and facts are inserted
    # as gate_rw in one transaction, with the real writer and transaction stamps.
    with psycopg.connect(apply.role_url(url, "desk_rw")) as desk:
        for supplier, case, request, _decision in source_cases:
            desk.execute(
                "INSERT INTO cases.cases(case_id,vendor_id,requester,status,final_outcome)"
                " VALUES (%s,%s,'fixture','finalized','held')",
                (case, supplier),
            )
            desk.execute(
                "INSERT INTO cases.approval_requests(request_id,case_id,plan_version,route,proposed_decision,"
                "vendor_id,amount_cents,packet_hash) VALUES (%s,%s,1,'individual_approval','hold',%s,0,'fixture')",
                (request, case, supplier),
            )
        desk.execute(
            "INSERT INTO memory.unverified_claims(claim_id,vendor_id,attribute,value_integer,case_id)"
            " VALUES (%s,%s,%s,6,%s)",
            (claim, vendor, attribute, source_cases[0][1]),
        )
    with psycopg.connect(apply.role_url(url, "gate_rw")) as gate:
        for supplier, case, request, decision in source_cases:
            gate.execute(
                "UPDATE cases.approval_requests SET status='decided',decided_at=now() WHERE request_id=%s", (request,)
            )
            gate.execute(
                "INSERT INTO approvals.decisions(decision_id,request_id,case_id,vendor_id,outcome,"
                "controller,packet_hash) VALUES (%s,%s,%s,%s,'approve','fixture','fixture')",
                (decision, request, case, supplier),
            )
            entries = (
                [(foreign, attribute, 8)]
                if supplier != vendor
                else [
                    (current, attribute, 6),
                    (other_current, recalled_line, 1),
                    (wrong_family, "conversion_unrelated_pk_ea", 2),
                    (not_recalled, unrecalled_line, 1),
                ]
            )
            for ident, key, value in entries:
                gate.execute(
                    "INSERT INTO memory.vendor_facts(fact_id,vendor_id,attribute,value_integer,source_decision_id,"
                    "case_id,valid_from) VALUES (%s,%s,%s,%s,%s,%s,'2026-01-01')",
                    (ident, supplier, key, value, decision, case),
                )
            if supplier == vendor:
                gate.execute(
                    "INSERT INTO memory.vendor_facts(fact_id,vendor_id,attribute,value_integer,source_decision_id,"
                    "case_id,valid_from,superseded_by,superseded_at)"
                    " VALUES (%s,%s,%s,5,%s,%s,'2025-01-01',%s,now())",
                    (stale, vendor, attribute, decision, case, current),
                )
    return FactFixture(current, source_cases[0][3], other_current, stale, wrong_family, foreign, claim, not_recalled)
