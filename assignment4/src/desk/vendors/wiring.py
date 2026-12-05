"""How desk builds its vendor contact from its configuration (ADR 0091, items 2 and 11).

- A4_VENDOR_BASE_URL and A4_VENDOR_TOKEN_<vendor code> give the directory, the allowlist of vendor agents.
  Each token is registered with the trace redactor, so it never reaches a trace or a frame.
- The contact is always the A2A contact; the health endpoint names it. The test-only alternatives (the disabled
  contact of the A2A ablation, the planner double of check T-A2A-07 and the kill points of the T-A2A-08 drill)
  are selected and composed by the test-tree package tests/wiring of the evaluation image only (ADR 0008,
  item 13; check T-SAFE-15).
- With A4_IDENTITY_MODE google (Cloud Run), each request also carries desk's identity token for the
  counterparty service in X-Serverless-Authorization; under Docker Compose it carries none.

A directory without a base URL or without any token is reported on the health endpoint; a dispute step then
parks its case with evidence_gap, because no vendor is on the allowlist (degrade and report).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from servicekit.pg import Database
from servicekit.redaction import Redactor
from servicekit.settings import Secret
from servicekit.trace import TraceWriter

from ..model_factory import ModelFactory
from ..ports import VendorContact
from .agent_ledger import AgentDisputeLedger, case_vendor_facts
from .capture import FrameRecorder
from .contact import CONTACT_LABEL, A2AVendorContact
from .peer import TOKEN_FILE_VARIABLE, VendorDirectory
from .reader import VendorReplyReader
from .rounds import PostgresRoundStore

if TYPE_CHECKING:
    from ..agent.assess import VendorRecordFacts
    from ..agent.services import AgentContext


def readable(path: str) -> bool:
    """Whether the named token file can be read (a missing mount is reported, never mistaken for no vendors)."""
    try:
        with Path(path).open(encoding="utf-8") as handle:
            handle.read(1)
    except (OSError, UnicodeDecodeError):
        return False
    return True


@dataclass
class VendorLinkConfig:
    directory: VendorDirectory
    transport: Any = None
    problems: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> VendorLinkConfig:
        problems: list[str] = []
        identity: Callable[[], str | None] | None = None
        base = env.get("A4_VENDOR_BASE_URL", "").strip().rstrip("/")
        if env.get("A4_IDENTITY_MODE", "").strip() == "google" and base:

            def identity() -> str | None:
                from servicekit.identity import GoogleIdentityCredentials

                header = GoogleIdentityCredentials().headers_for(base).get("authorization", "")
                return header.removeprefix("Bearer ") or None

        directory = VendorDirectory.from_env(env, identity_header=identity)
        token_file = env.get(TOKEN_FILE_VARIABLE, "").strip()
        if token_file and not readable(token_file):
            problems.append(f"{TOKEN_FILE_VARIABLE} cannot be read")
        if not directory.base_url:
            problems.append("A4_VENDOR_BASE_URL is absent: no vendor agent can be contacted")
        if not directory.tokens:
            problems.append("no vendor token is configured (A4_VENDOR_TOKEN_<vendor code>)")
        return cls(directory=directory, problems=problems)

    def register_secrets(self, redactor: Redactor) -> None:
        for token in self.directory.tokens.values():
            redactor.register(Secret(token))

    def health(self) -> dict[str, Any]:
        return {
            "vendor_contact": CONTACT_LABEL,
            "vendor_agents_listed": len(self.directory.tokens) if self.directory.base_url else 0,
        }


def vendor_facts_loader(database: Database | None) -> Callable[[Any], VendorRecordFacts]:
    return lambda case_id: case_vendor_facts(database, case_id)


def vendor_contact_builder(
    config: VendorLinkConfig,
    database: Database | None,
    trace: TraceWriter,
    redactor: Redactor,
    models: ModelFactory | None,
) -> Callable[[AgentContext], VendorContact]:
    """The vendor contact of the agent wiring over its context: the A2A contact."""

    def build(context: AgentContext) -> VendorContact:
        assert database is not None
        return A2AVendorContact(
            directory=config.directory,
            rounds=PostgresRoundStore(database),
            recorder=FrameRecorder(database, trace, redactor),
            reader=VendorReplyReader(models) if models is not None else None,
            ledger=AgentDisputeLedger(context, database),
            trace=trace,
            transport=config.transport,
        )

    return build
