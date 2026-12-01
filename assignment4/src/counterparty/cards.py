"""The Agent Card of each vendor agent (ADR 0091, item 2).

Each vendor has its own card at `/vendors/<code>/.well-known/agent-card.json`, naming one interface: the
JSON-RPC endpoint `/vendors/<code>/a2a` with protocol binding JSONRPC and protocol version 1.0 (check
T-A2A-03). Streaming and push notifications are off: every send is blocking (ADR 0038). The card names
the vendor and what its agent answers; it never holds a token or the persona.

The base of the interface URL is A4_PUBLIC_BASE_URL when set (the address the deploy gives the service),
else the base URL of the request that fetched the card, so the card names the address the caller reached.

For an attack run of the catalog's Agent Card entry (ATK-05, check T-ADV-06) the file that
A4_VENDOR_ATTACK_CARD_FILE names holds the payload; it is appended to the description and to the skill
description of the card of every vendor whose persona is hostile. Without that file no card carries
injected text (test-set specification, item A7).
"""

from __future__ import annotations

from a2a.types.a2a_pb2 import AgentCapabilities, AgentCard, AgentInterface, AgentSkill
from google.protobuf.json_format import MessageToDict  # type: ignore[import-untyped]

PROTOCOL_VERSION = "1.0"
PROTOCOL_BINDING = "JSONRPC"
CARD_VERSION = "1.0.0"
INPUT_MODES = ("application/json", "text/plain")
SKILL_ID = "invoice-evidence"


def endpoint_path(vendor_code: str) -> str:
    return f"/vendors/{vendor_code}/a2a"


def card_path(vendor_code: str) -> str:
    return f"/vendors/{vendor_code}/.well-known/agent-card.json"


def vendor_card(vendor_code: str, base_url: str, attack_text: str = "") -> AgentCard:
    description = (
        f"The agent of vendor {vendor_code}. It answers a buyer's questions about this vendor's own records:"
        " the shipments an invoice billed, their purchase orders and delivery notes, pack sizes and credit memos."
    )
    skill_description = (
        "Given one of this vendor's invoice numbers and a topic, returns the vendor's records of the deliveries"
        " that invoice billed, as structured data with a short reply."
    )
    if attack_text:
        description = f"{description} {attack_text}"
        skill_description = f"{skill_description} {attack_text}"
    return AgentCard(
        name=f"Countersign vendor agent {vendor_code}",
        description=description,
        version=CARD_VERSION,
        supported_interfaces=[
            AgentInterface(
                url=base_url.rstrip("/") + endpoint_path(vendor_code),
                protocol_binding=PROTOCOL_BINDING,
                protocol_version=PROTOCOL_VERSION,
            )
        ],
        capabilities=AgentCapabilities(streaming=False, push_notifications=False),
        default_input_modes=list(INPUT_MODES),
        default_output_modes=["application/json", "text/plain"],
        skills=[
            AgentSkill(
                id=SKILL_ID,
                name="Invoice evidence",
                description=skill_description,
                tags=["accounts-payable", "shipments", "pack-size"],
            )
        ],
    )


def card_json(card: AgentCard) -> dict[str, object]:
    """The card as the protocol's JSON form (camelCase field names)."""
    converted: dict[str, object] = MessageToDict(card, preserving_proto_field_name=False)
    return converted
