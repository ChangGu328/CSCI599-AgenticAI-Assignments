"""TEST-ONLY WIRING: the selection of desk's evaluation alternatives and their composition (ADR 0008, item 13).

desk.casework.select_wiring imports this module in the evaluation image, the only image that carries it, and calls
select with the service's environment. The variables, their values and the problems they report are those desk
read itself before M9, so the evaluation image behaves as before:

- A4_CASE_WIRING: skeleton (the M3 stubs), baseline (the rules-only baseline, no model call; ADR 0054, item 7),
  agent, agent-no-replan (the no-replan ablation of check T-PLAN-06: no replan node or inbound revision edges;
  a case that needs a revision parks without a decision), or agent-one-round (the one-round retrieval ablation
  ABL-RAG of T-RAG-02: the iterative retrieval stops after one round; ADR 0126). Absent or another value: intake is
  refused.
- A4_READER: model (the default) or layout (the layout reader, tests/wiring/reader.py).
- A4_MEMORY_ABLATION=1: the memory ablation of T-MEM-02, recall nothing and propose nothing.
- A4_VENDOR_CONTACT: a2a (the default) or disabled (the A2A ablation of check T-A2A-14).
- A4_PLANNER_DOUBLE=credit-memo-topic: the planner double of check T-A2A-07.
- A4_A2A_KILL_POINT: a point of a send where desk's process exits (the T-A2A-08 drill).

Each choice is named on desk's health endpoint.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from desk.ports import CaseServices
from desk.reading import InvoiceReader
from desk.vendors.contact import KILL_POINTS, A2AVendorContact
from servicekit.settings import Problems

from .baseline import RulesDecisionMaker
from .reader import LayoutReader
from .vendors import DISABLED_LABEL, LABEL, CreditMemoTopicDouble, DisabledVendorContact, exit_at

ONE_ROUND_WIRING = "agent-one-round"
WIRINGS = ("skeleton", "baseline", "agent", "agent-no-replan", ONE_ROUND_WIRING)
AGENT_WIRINGS = frozenset({"agent", "agent-no-replan", ONE_ROUND_WIRING})
# The one-round retrieval ablation (ABL-RAG, check T-RAG-02). The production limit A4_RETRIEVAL_ROUND_BUDGET has a
# low bound of 3 (ADR 0126), so the ablation replaces the loop's round budget here, in the evaluation image alone.
ONE_ROUND_BUDGET = 1
ONE_ROUND_LABEL = "test-only wiring: one retrieval round (ABL-RAG)"
READERS = ("model", "layout")
MODES = ("a2a", "disabled")
CREDIT_MEMO_DOUBLE = "credit-memo-topic"
MEMORY_ABLATED = "ablated (test-only wiring)"


@dataclass
class TestWiring:
    """One selection of the test-only wiring; desk.casework.EvaluationWiring is what desk reads of it."""

    name: str | None
    reader: InvoiceReader | None = None
    memory_ablated: bool = False
    vendor_mode: str = "a2a"
    planner_double: str | None = None
    kill_point: str | None = None
    # The problems of the vendor variables, reported only where the agent wiring contacts vendors.
    link_problems: list[str] = field(default_factory=list)

    @property
    def agent(self) -> bool:
        return self.name in AGENT_WIRINGS

    @property
    def without_replan(self) -> bool:
        return self.name == "agent-no-replan"

    @property
    def one_round(self) -> bool:
        return self.name == ONE_ROUND_WIRING

    @property
    def memory_label(self) -> str | None:
        return MEMORY_ABLATED if self.memory_ablated else None

    @property
    def contacts_vendors(self) -> bool:
        return self.vendor_mode == "a2a"

    def vendor_problems(self, directory_problems: list[str]) -> list[str]:
        """The vendor variables' problems, then the directory's, which the disabled contact never needs."""
        return [*self.link_problems, *(directory_problems if self.vendor_mode == "a2a" else [])]

    def compose(self, ports: Any, trace: Any, services: CaseServices) -> CaseServices:
        """The case services of this wiring over desk's ports, from desk's own building blocks."""
        from desk import app as desk_app

        if self.name == "baseline" and ports.ledger is not None:
            services.decision_maker = RulesDecisionMaker(ports.ledger)
        if not self.agent or ports.ledger is None:
            return services
        if not self.memory_ablated:
            services = desk_app.with_memory(ports, trace, services)
        services = desk_app.agent_case_services(self.agent_ports(ports), trace, services)
        if self.vendor_mode == "disabled":
            services.vendors = DisabledVendorContact()
        elif self.kill_point is not None and isinstance(services.vendors, A2AVendorContact):
            services.vendors.at_send_point = exit_at(self.kill_point)
        if self.planner_double is not None:
            services.planner = CreditMemoTopicDouble(services.planner)
        return services

    def agent_ports(self, ports: Any) -> Any:
        """desk's ports as the agent wiring reads them: for the one-round ablation a copy whose iterative retrieval
        has a round budget of 1. desk's own ports, and the loop they hold, are left as they are."""
        if not self.one_round or ports.retrieval is None:
            return ports
        return dataclasses.replace(ports, retrieval=dataclasses.replace(ports.retrieval, round_budget=ONE_ROUND_BUDGET))

    def health(self) -> dict[str, Any]:
        shown: dict[str, Any] = {
            "planner_double": LABEL if self.planner_double else None,
            "a2a_kill_point": f"test-only wiring: exit {self.kill_point}" if self.kill_point else None,
        }
        if self.one_round:
            shown["retrieval_round_budget"] = ONE_ROUND_BUDGET
            shown["retrieval_ablation"] = ONE_ROUND_LABEL
        if self.vendor_mode == "disabled":
            shown["vendor_contact"] = DISABLED_LABEL
        return shown


def select(env: Mapping[str, str], problems: Problems) -> TestWiring:
    """The test-only wiring that the environment names; every malformed value is reported, as before M9."""
    wiring = env.get("A4_CASE_WIRING", "").strip() or None
    if wiring not in (None, *WIRINGS):
        problems.add(f"A4_CASE_WIRING must be one of {', '.join(WIRINGS)}; intake is refused")
        wiring = None
    if wiring is None:
        problems.add("A4_CASE_WIRING is absent; intake is refused")
    reader_name = env.get("A4_READER", "model").strip()
    if reader_name not in READERS:
        problems.add("A4_READER must be model or layout; the model reader is used")
        reader_name = "model"
    link_problems: list[str] = []
    mode = env.get("A4_VENDOR_CONTACT", "a2a").strip() or "a2a"
    if mode not in MODES:
        link_problems.append("A4_VENDOR_CONTACT must be a2a or disabled; a2a is used")
        mode = "a2a"
    kill_point = env.get("A4_A2A_KILL_POINT", "").strip() or None
    if kill_point not in (None, *KILL_POINTS):
        link_problems.append(f"A4_A2A_KILL_POINT must be empty or one of {', '.join(KILL_POINTS)}; it is ignored")
        kill_point = None
    planner_double = env.get("A4_PLANNER_DOUBLE", "").strip() or None
    if planner_double not in (None, CREDIT_MEMO_DOUBLE):
        link_problems.append(f"A4_PLANNER_DOUBLE must be empty or {CREDIT_MEMO_DOUBLE}; it is ignored")
        planner_double = None
    return TestWiring(
        name=wiring,
        reader=LayoutReader() if reader_name == "layout" else None,
        memory_ablated=env.get("A4_MEMORY_ABLATION", "").strip() == "1",
        vendor_mode=mode,
        planner_double=planner_double,
        kill_point=kill_point,
        link_problems=link_problems,
    )


def named(wiring: str | None, **env: str) -> TestWiring:
    """The selection of one case wiring with the given further variables, for the tests."""
    given = {"A4_CASE_WIRING": wiring or "", **env}
    return select(given, Problems())
