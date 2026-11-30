"""How desk builds its vendor contact from its configuration (ADR 0091, items 2 and 11).

- A4_VENDOR_BASE_URL and A4_VENDOR_TOKEN_<vendor code> give the directory, the allowlist of vendor agents.
  Each token is registered with the trace redactor, so it never reaches a trace or a frame.
- A4_VENDOR_CONTACT is `a2a` (the default) or `disabled`, the test-only wiring of the A2A ablation (check
  T-A2A-14); the health endpoint names the contact in use.
- A4_PLANNER_DOUBLE set to vendor-dispute is test-only wiring for the Compose checks: the labelled stand-in
  for the planner revision of M4 (desk.vendors.testing), named on the health endpoint.
- A4_A2A_KILL_POINT is test-only wiring of the T-A2A-08 drill: desk's process exits at that point of a send
  (after the intent commit, after send acceptance, after the task id is stored); named on the health endpoint.
- With A4_IDENTITY_MODE google (Cloud Run), each request also carries desk's identity token for the
  counterparty service in X-Serverless-Authorization; under Docker Compose it carries none.

A directory without a base URL or without any token is reported on the health endpoint; a dispute step then
parks its case with evidence_gap, because no vendor is on the allowlist (degrade and report).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from servicekit.pg import Database
from servicekit.redaction import Redactor
from servicekit.settings import Secret
from servicekit.trace import TraceWriter

from ..model_factory import ModelFactory
from ..ports import VendorContact
from .agent_ledger import AgentDisputeLedger, case_vendor_facts
from .capture import FrameRecorder
from .contact import KILL_POINTS, A2AVendorContact, DisabledVendorContact
from .peer import VendorDirectory
from .reader import VendorReplyReader
from .rounds import PostgresRoundStore
from .testing import CREDIT_MEMO_TOPICS, DisputeRevisionDouble
from .testing import LABEL as DISPUTE_DOUBLE_LABEL

if TYPE_CHECKING:
    from ..agent.assess import VendorRecordFacts
    from ..agent.services import AgentContext

MODES = ("a2a", "disabled")
PLANNER_DOUBLE = "vendor-dispute"
CREDIT_MEMO_DOUBLE = "vendor-dispute-credit-memo"
PLANNER_DOUBLES = (PLANNER_DOUBLE, CREDIT_MEMO_DOUBLE)


@dataclass
class VendorLinkConfig:
    directory: VendorDirectory
    mode: str = "a2a"
    transport: Any = None
    problems: list[str] = field(default_factory=list)
    # Test-only wiring: the labelled stand-in for the planner revision that opens a dispute (desk.vendors.testing).
    planner_double: str | None = None
    # Test-only wiring of the T-A2A-08 drill: the point of a send where desk's process exits.
    kill_point: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> VendorLinkConfig:
        problems: list[str] = []
        mode = env.get("A4_VENDOR_CONTACT", "a2a").strip() or "a2a"
        if mode not in MODES:
            problems.append("A4_VENDOR_CONTACT must be a2a or disabled; a2a is used")
            mode = "a2a"
        identity: Callable[[], str | None] | None = None
        base = env.get("A4_VENDOR_BASE_URL", "").strip().rstrip("/")
        if env.get("A4_IDENTITY_MODE", "").strip() == "google" and base:

            def identity() -> str | None:
                from servicekit.identity import GoogleIdentityCredentials

                header = GoogleIdentityCredentials().headers_for(base).get("authorization", "")
                return header.removeprefix("Bearer ") or None

        directory = VendorDirectory.from_env(env, identity_header=identity)
        kill_point = env.get("A4_A2A_KILL_POINT", "").strip() or None
        if kill_point not in (None, *KILL_POINTS):
            problems.append(f"A4_A2A_KILL_POINT must be empty or one of {', '.join(KILL_POINTS)}; it is ignored")
            kill_point = None
        planner_double = env.get("A4_PLANNER_DOUBLE", "").strip() or None
        if planner_double not in (None, *PLANNER_DOUBLES):
            problems.append(f"A4_PLANNER_DOUBLE must be empty or one of {', '.join(PLANNER_DOUBLES)}; it is ignored")
            planner_double = None
        if mode == "a2a" and not directory.base_url:
            problems.append("A4_VENDOR_BASE_URL is absent: no vendor agent can be contacted")
        if mode == "a2a" and not directory.tokens:
            problems.append("no vendor token is configured (A4_VENDOR_TOKEN_<vendor code>)")
        return cls(
            directory=directory, mode=mode, problems=problems, planner_double=planner_double, kill_point=kill_point
        )

    def register_secrets(self, redactor: Redactor) -> None:
        for token in self.directory.tokens.values():
            redactor.register(Secret(token))

    @property
    def label(self) -> str:
        return DisabledVendorContact().label if self.mode == "disabled" else "A2A vendor contact (M7)"

    def health(self) -> dict[str, Any]:
        return {
            "vendor_contact": self.label,
            "vendor_agents_listed": len(self.directory.tokens) if self.directory.base_url else 0,
            "planner_double": DISPUTE_DOUBLE_LABEL if self.planner_double else None,
            "a2a_kill_point": f"test-only wiring: exit {self.kill_point}" if self.kill_point else None,
        }

    def planner(self, planner: Any) -> Any:
        """The planner of the agent wiring, wrapped by the labelled dispute double when the test wiring asks."""
        if self.planner_double is None:
            return planner
        topics = CREDIT_MEMO_TOPICS if self.planner_double == CREDIT_MEMO_DOUBLE else None
        return DisputeRevisionDouble(planner, topics)


def vendor_facts_loader(database: Database | None) -> Callable[[Any], VendorRecordFacts]:
    return lambda case_id: case_vendor_facts(database, case_id)


def vendor_contact_builder(
    config: VendorLinkConfig,
    database: Database | None,
    trace: TraceWriter,
    redactor: Redactor,
    models: ModelFactory | None,
) -> Callable[[AgentContext], VendorContact]:
    """The vendor contact of the agent wiring over its context: the A2A contact, or the ablation's wiring."""

    def build(context: AgentContext) -> VendorContact:
        if config.mode == "disabled":
            return DisabledVendorContact()
        assert database is not None
        return A2AVendorContact(
            directory=config.directory,
            rounds=PostgresRoundStore(database),
            recorder=FrameRecorder(database, trace, redactor),
            reader=VendorReplyReader(models) if models is not None else None,
            ledger=AgentDisputeLedger(context, database),
            trace=trace,
            transport=config.transport,
            kill_point=config.kill_point,
        )

    return build
