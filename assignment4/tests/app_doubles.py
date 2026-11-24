"""Test doubles and fixtures of the application tests. Every class here is a TEST DOUBLE: none is live
evidence, none makes a network call, and the values are synthetic."""

from __future__ import annotations

import datetime
import decimal
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

import app_path  # noqa: F401  (puts src/ on the import path)

from desk.model_factory import ModelRequest, ProviderFailureError, ProviderReply, Route, ToolCallRequest
from desk.state import InvoiceFacts, InvoiceLine, LedgerCode, LineKind
from servicekit.identity import hash_password
from servicekit.redaction import Redactor
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName, TraceEvent

TEST_BUILD_ID = "test-build-0001"
# Synthetic secrets of the lengths the services require; never real values.
SESSION_SECRET = "s" * 40
EDGE_SECRET_RESUME = "r" * 40
EDGE_SECRET_TICK = "t" * 40
SENTINEL_SECRET = "sentinel-secret-value-7f3a9c"
FIXTURE_PASSWORD = "fixture-password-only"


class MemorySink:
    """TEST DOUBLE trace sink: keeps the appended events in a list."""

    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    def append(self, event: TraceEvent) -> None:
        self.events.append(event)


class FailingSink:
    """TEST DOUBLE trace sink whose every append fails."""

    def append(self, event: TraceEvent) -> None:
        raise OSError("the trace store is down")


class MemoryTraceReader:
    """TEST DOUBLE case trace reader over a MemorySink."""

    def __init__(self, sink: MemorySink) -> None:
        self.sink = sink

    def events_for(self, case_id: uuid.UUID) -> Sequence[TraceEvent]:
        return [event for event in self.sink.events if event.case_id == case_id]


class FakeUsers:
    """TEST DOUBLE user directory with one synthetic user."""

    def __init__(self, username: str = "clerk.fixture", password: str = FIXTURE_PASSWORD) -> None:
        self._hashes = {username: hash_password(password)}

    def password_hash(self, username: str) -> str | None:
        return self._hashes.get(username)


def writer(sink: MemorySink | None = None, redactor: Redactor | None = None) -> TraceWriter:
    return TraceWriter(
        sink if sink is not None else MemorySink(),
        redactor or Redactor(),
        service=ServiceName.DESK,
        build_id=TEST_BUILD_ID,
    )


@dataclass
class StubProvider:
    """TEST DOUBLE provider adapter: answers with provider-shaped usage and the route's model id.

    failures lists outcomes to raise before answering, one per call, as ProviderFailureError objects.
    """

    provider: str = "claude_api"
    input_tokens: int = 1200
    output_tokens: int = 300
    model_reported: str | None = None
    failures: list[ProviderFailureError] = field(default_factory=list)
    received: list[ModelRequest] = field(default_factory=list)

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        self.received.append(request)
        if self.failures:
            raise self.failures.pop(0)
        return ProviderReply(
            model_reported=self.model_reported if self.model_reported is not None else route.model,
            text=None,
            tool_calls=(ToolCallRequest("load_purchase_order", {"po_number": "PO-1001"}),),
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            stop="tool_use",
        )


def sample_facts(po_number: str | None = "PO-1001") -> InvoiceFacts:
    return InvoiceFacts(
        vendor_code=LedgerCode("V-0001"),
        vendor_invoice_number=LedgerCode("INV-2026-0042"),
        invoice_date=datetime.date(2026, 11, 2),
        due_date=datetime.date(2026, 12, 2),
        po_number_as_billed=LedgerCode(po_number) if po_number else None,
        currency="USD",
        lines=(
            InvoiceLine(
                line_number=1,
                item_number=LedgerCode("IT-77"),
                quantity=decimal.Decimal("12"),
                unit=LedgerCode("CASE"),
                unit_price_cents=4_250,
                line_total_cents=51_000,
                line_kind=LineKind.GOODS,
            ),
        ),
        subtotal_cents=51_000,
        discount_cents=0,
        total_cents=51_000,
        bank_details_changed=False,
    )


def service_env(**overrides: str) -> dict[str, str]:
    """A complete Compose-style environment of synthetic values for one service."""
    env = {
        "A4_BUILD_ID": TEST_BUILD_ID,
        "A4_REVISION": "test-revision-1",
        "A4_IMAGE_DIGEST": "sha256:" + "ab" * 32,
        "A4_DB_USER": "desk_rw",
        "A4_DB_PASSWORD": "db-password-fixture",
        "A4_DB_HOST": "127.0.0.1",
        "A4_DB_PORT": "1",
        "A4_SESSION_SECRET": SESSION_SECRET,
        "A4_COOKIE_SECURE": "0",
        "A4_IDENTITY_MODE": "shared-secret",
        "A4_EDGE_SECRET_RESUME": EDGE_SECRET_RESUME,
        "A4_EDGE_SECRET_TICK": EDGE_SECRET_TICK,
        "A4_GATE_URL": "http://127.0.0.1:1",
        "A4_DESK_URL": "http://127.0.0.1:1",
        "ANTHROPIC_API_KEY": "fixture-claude-key-not-real",
        "GEMINI_API_KEY": "fixture-gemini-not-a-key",
    }
    env.update(overrides)
    return env
