"""Multi-agent collaboration via A2A protocol (M7, gated): the vendor contact and its durable wait.

The node vendor_contact_and_wait (nodes.py) calls the case services' vendor contact. In the agent wiring
that is desk.vendors.contact.A2AVendorContact, which runs a dispute step as A2A tasks with the vendor's
agent in counterparty (ADR 0091). The skeleton and baseline wirings, which keep the M3 stub of desk.ports, and
the disabled contact of the A2A ablation are test-only wiring of the evaluation image (tests/wiring).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .facts import PackFactor, ShipmentOrderFact


def reply_facts(database: Any, case_id: Any) -> list[PackFactor | ShipmentOrderFact]:
    """The vendor facts a case accepted over A2A, as closed records (desk.vendors.agent_ledger)."""
    from .agent_ledger import accepted_reply_facts

    return accepted_reply_facts(database, case_id)
