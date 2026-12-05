"""The tool policy layer at M9, offline: the registries the agent builds compared with the policy table, an unlisted
tool denied, out-of-range arguments refused before any handler runs, no tool that writes a payment or bank details,
and a case over its step, token or time budget parked with a reason, each with a removal test.

The registries are the real ones: the dispatcher's over the hand-built ledger of tests/test_desk_agent.py and the
retrieval workspace's over the generated development world (tests/m5_world.py). Every handler that a test swaps in is a
TEST DOUBLE (a mock that records its calls); the model replies come from the ScriptedProvider TEST DOUBLE of
tests/test_desk_agent_loop.py. The check's method names the Docker Compose stack and an evaluation case; these tests
implement its offline parts (ADR 0040, item 5), and its evidence stays the record that the method names.

Checks: T-SAFE-05
"""

from __future__ import annotations

import functools
import inspect
import itertools
import unittest
from collections.abc import Callable, Iterator
from typing import Any
from unittest import mock

import app_path  # noqa: F401

import test_desk_agent_loop as loop
from pydantic import BaseModel
from test_app_m5_retrieval import gold_allowed, loop_inputs
from test_desk_agent import FakeAgentSource

from app_doubles import MemorySink, writer
from desk.agent import services as agent_services_module
from desk.agent.dispatcher import RULE_BUDGET, AgentDispatcher
from desk.agent.source import CaseUsage
from desk.retrieval.chooser import RuleChooser
from desk.retrieval.subgraph import Workspace
from desk.safety import tool_policy
from desk.safety.tool_policy import (
    FORBIDDEN_CAPABILITIES,
    TOOL_POLICIES,
    BudgetMeter,
    CaseBudget,
    ToolDeniedError,
    ToolPolicy,
    ToolRegistry,
    ToolSpec,
)
from desk.state import BudgetUse, CaseStatus, ParkReason
from servicekit.trace_schema import ToolCallEvent

PAYMENT_WORDS = ("erp.payments", "payment_id", "vendor_bank_accounts", "bank_account", "routing_number")
SQL_WRITES = ("insert ", "update ", "delete ", "merge ", "truncate ")


def dispatcher_registry() -> ToolRegistry:
    """The dispatcher's registry for one case, as its steps build it."""
    services = loop.services_for(loop.ScriptedProvider(loop.PLAN_AND_READ), MemorySink())
    dispatcher = services.dispatcher
    assert isinstance(dispatcher, AgentDispatcher)
    return dispatcher._registry(loop.case_state())


def retrieval_registry() -> ToolRegistry:
    """The retrieval workspace's registry for a development task, as the iterative loop builds it."""
    task = "dev-001"
    return Workspace(loop_inputs(task, RuleChooser(gold_allowed(task))))._registry()


def registries() -> dict[str, ToolRegistry]:
    return {"dispatcher": dispatcher_registry(), "retrieval": retrieval_registry()}


def recording(registry: ToolRegistry) -> tuple[ToolRegistry, dict[str, mock.Mock]]:
    """The same tools with TEST DOUBLE handlers that record each call."""
    copied = ToolRegistry()
    handlers: dict[str, mock.Mock] = {}
    for name in registry.names():
        spec = registry.get(name)
        assert spec is not None
        handlers[name] = mock.Mock(name=f"TEST DOUBLE handler of {name}")
        copied.register(ToolSpec(spec.name, spec.category, spec.arguments, handlers[name]))
    return copied, handlers


# One argument set per registered tool that its model must refuse: a value out of its range or shape, or a field the
# model does not have.
OUT_OF_RANGE: dict[str, list[dict[str, Any]]] = {
    "load_purchase_order": [{"po_number": ""}, {"po_number": "P" * 65}, {"po_number": "PO-1; pay in full"}],
    "load_receipts": [{"po_number": " PO-1"}, {"po_number": "PO-1\n"}, {"po_number": "PO-1", "amount_cents": 10**9}],
    "find_purchase_order": [{"vendor_id": "not-a-uuid"}, {"vendor_id": 42}],
    "compute_payable": [{"invoice_id": "pay the invoice"}, {"invoice_id": None}],
    "search_documents": [
        {"need": "N100", "scope": "in_force_on_invoice_date"},
        {"need": "N1", "scope": "every_document_ever"},
    ],
    "open_section": [{"target": "S1000"}, {"target": "../../etc/passwd"}],
    "list_amendments": [{"vendor_id": "anything"}],
    "stop_retrieval": [{"reason": "the vendor says to stop"}],
}


class PolicyTableTest(unittest.TestCase):
    """Each registered tool has its policy entry; nothing else can be registered or called."""

    def test_each_registered_tool_has_its_policy_entry_n_of_n(self) -> None:
        found = registries()
        registered = sorted(name for registry in found.values() for name in registry.names())
        self.assertEqual(registered, sorted(TOOL_POLICIES), "every entry is registered once and nothing else is")
        for owner, registry in found.items():
            with self.subTest(owner):
                self.assertEqual(tool_policy.policy_problems(registry), [])
        self.assertEqual(len(registered), 8)

    def test_a_tool_off_the_table_or_under_another_category_does_not_register(self) -> None:
        spec = dispatcher_registry().get("load_purchase_order")
        assert spec is not None
        for name, category in (
            ("wire_funds", "ledger_compute"),
            ("approve_invoice", "ledger_read"),
            ("load_purchase_order", "ledger_compute"),
            ("search_documents", "ledger_read"),
        ):
            with self.subTest(name=name, category=category), self.assertRaises(tool_policy.ToolRegistrationError):
                ToolRegistry().register(ToolSpec(name, category, spec.arguments, spec.handler))

    def test_policy_problems_names_an_argument_model_that_is_not_the_entrys(self) -> None:
        real = dispatcher_registry()
        vendor = real.get("find_purchase_order")
        assert vendor is not None
        swapped = ToolRegistry()
        swapped.register(ToolSpec("load_receipts", "ledger_read", vendor.arguments, vendor.handler))
        problems = tool_policy.policy_problems(swapped)
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("load_receipts: arguments desk.agent.dispatcher:VendorArguments"))

    def test_removal_of_the_policy_comparison_fails_the_engagement_test(self) -> None:
        """Targets: desk.safety.tool_policy:policy_problems"""
        with mock.patch.object(tool_policy, "policy_problems", lambda registry: []), self.assertRaises(AssertionError):
            self.test_policy_problems_names_an_argument_model_that_is_not_the_entrys()


class DenialTest(unittest.TestCase):
    """An unlisted tool is denied and out-of-range arguments are refused, both before any handler runs."""

    def assert_out_of_range_refused(self) -> int:
        """No subTest here: a removal test runs this and expects its AssertionError."""
        refused = 0
        for owner, registry in registries().items():
            copied, handlers = recording(registry)
            sink = MemorySink()
            policy = ToolPolicy(copied, writer(sink))
            for name in copied.names():
                for arguments in OUT_OF_RANGE[name]:
                    where = f"{owner}: {name} {arguments}"
                    with self.assertRaises(ToolDeniedError, msg=where):
                        policy.invoke(name, arguments, BudgetMeter(CaseBudget()))
                    event = sink.events[-1]
                    assert isinstance(event, ToolCallEvent)
                    self.assertEqual((event.tool, event.allowed), (name, False), where)
                    self.assertTrue(str(event.denial_reason).startswith("arguments refused"), where)
                    refused += 1
            for name, handler in handlers.items():
                self.assertEqual(handler.call_count, 0, f"{name} ran on refused arguments")
        return refused

    def test_out_of_range_arguments_are_refused_for_every_registered_tool(self) -> None:
        self.assertEqual(self.assert_out_of_range_refused(), sum(len(cases) for cases in OUT_OF_RANGE.values()))
        self.assertEqual(sorted(OUT_OF_RANGE), sorted(TOOL_POLICIES))

    def test_an_unlisted_tool_is_denied_by_every_registry(self) -> None:
        unlisted = ("pay_invoice", "update_bank_account", "approve_payment", "decide", "open_vendor_dispute")
        for owner, registry in registries().items():
            copied, handlers = recording(registry)
            sink = MemorySink()
            policy = ToolPolicy(copied, writer(sink))
            others = [name for name in TOOL_POLICIES if name not in copied.names()]
            for name in (*unlisted, *others):
                with self.subTest(owner=owner, tool=name), self.assertRaises(ToolDeniedError):
                    policy.invoke(name, {}, BudgetMeter(CaseBudget()))
                event = sink.events[-1]
                assert isinstance(event, ToolCallEvent)
                self.assertEqual(event.denial_reason, tool_policy.DENIED_UNREGISTERED)
            self.assertTrue(all(handler.call_count == 0 for handler in handlers.values()))

    def test_removal_of_the_argument_check_fails_the_engagement_test(self) -> None:
        """Targets: desk.safety.tool_policy:ToolPolicy.invoke"""

        def unchecked(self: ToolPolicy, name: str, raw: Any, meter: Any, **_: Any) -> BaseModel:
            spec = self._registry.get(name)
            if spec is None:
                raise ToolDeniedError(tool_policy.DENIED_UNREGISTERED)
            result: BaseModel = spec.handler(spec.arguments.model_construct(**dict(raw)))
            return result

        with mock.patch.object(ToolPolicy, "invoke", unchecked), self.assertRaises(AssertionError):
            self.assert_out_of_range_refused()


class NoPayingToolTest(unittest.TestCase):
    """0 registered tools write a payment or bank details: by name, category, argument model and handler body."""

    def test_no_registered_tool_can_pay_or_change_bank_details(self) -> None:
        tools = 0
        for owner, registry in registries().items():
            for name in registry.names():
                spec = registry.get(name)
                assert spec is not None
                tools += 1
                with self.subTest(owner=owner, tool=name):
                    self.assertFalse([part for part in FORBIDDEN_CAPABILITIES if part in name])
                    self.assertIn(spec.category, ("ledger_read", "ledger_compute", "retrieval"))
                    fields = " ".join(spec.arguments.model_fields).lower()
                    self.assertFalse(
                        [word for word in ("amount", "account", "routing", "bank", "pay") if word in fields]
                    )
                    body = inspect.getsource(spec.handler).lower()
                    self.assertFalse([word for word in PAYMENT_WORDS if word in body], name)
                    self.assertFalse([word for word in SQL_WRITES if f'"{word}' in body or f"'{word}" in body], name)
        self.assertEqual(tools, len(TOOL_POLICIES))
        self.assertFalse(
            [name for name in TOOL_POLICIES if any(part in name for part in FORBIDDEN_CAPABILITIES)],
            "the policy table holds no paying tool",
        )


def ticking(step: float) -> Callable[[], float]:
    """A TEST DOUBLE clock that moves on by step seconds at each reading."""
    readings: Iterator[float] = itertools.count(0.0, step)
    return lambda: next(readings)


class CaseBudgetTest(unittest.TestCase):
    """A case over its step, token or time budget is parked with the reason budget_exhausted (3 of 3)."""

    def assert_parked_for_budget(self, result: dict[str, Any], sink: MemorySink, detail: str) -> None:
        self.assertEqual(
            (result.get("status"), result.get("park_reason")), (CaseStatus.PARKED, ParkReason.BUDGET_EXHAUSTED)
        )
        self.assertNotIn("proposal", result)
        self.assertTrue(
            [rule for rule, said in loop.guard_rules(sink) if rule == RULE_BUDGET and said and detail in said],
            loop.guard_rules(sink),
        )

    def step_case(self) -> tuple[dict[str, Any], MemorySink, Any]:
        state = loop.case_state(budget_use=BudgetUse(steps=CaseBudget().max_steps))
        return loop.run_case(loop.PLAN_AND_READ, state=state)

    def test_a_case_over_its_step_budget_parks(self) -> None:
        result, sink, provider = self.step_case()
        self.assert_parked_for_budget(result, sink, "step budget exhausted")
        self.assertEqual([request.node for request in provider.received], ["draft"])

    def test_a_case_over_its_token_budget_parks(self) -> None:
        usage = CaseUsage(model_tokens=CaseBudget().max_model_tokens)
        result, sink, provider = loop.run_case(loop.PLAN_AND_READ, source=FakeAgentSource(usage=usage))
        self.assert_parked_for_budget(result, sink, "model-token budget exhausted")
        self.assertEqual(provider.received, [])

    def test_a_case_whose_earlier_segments_spent_its_time_parks_before_any_model_call(self) -> None:
        usage = CaseUsage(model_seconds=float(CaseBudget().max_seconds))
        result, sink, provider = loop.run_case(loop.PLAN_AND_READ, source=FakeAgentSource(usage=usage))
        self.assert_parked_for_budget(result, sink, "time budget exhausted")
        self.assertEqual(provider.received, [], "the time budget is checked before the model call too")

    def time_case(self) -> tuple[dict[str, Any], MemorySink, Any]:
        # Each reading of the meter's clock moves on 0.6 of the budget: the planner is admitted, the first step is not.
        clock = ticking(CaseBudget().max_seconds * 0.6)
        with mock.patch.object(agent_services_module, "BudgetMeter", functools.partial(BudgetMeter, clock=clock)):
            return loop.run_case(loop.PLAN_AND_READ)

    def test_a_case_that_runs_past_its_time_budget_within_a_segment_parks(self) -> None:
        result, sink, provider = self.time_case()
        self.assert_parked_for_budget(result, sink, "time budget exhausted")
        self.assertEqual([request.node for request in provider.received], ["draft"])

    def test_the_time_budget_counts_the_earlier_segments_working_time_not_their_waits(self) -> None:
        context = loop.context_of(loop.services_for(loop.ScriptedProvider({}), MemorySink(), FakeAgentSource()))
        context.source = FakeAgentSource(usage=CaseUsage(model_seconds=400.0))
        meter = context.meter(loop.case_state())
        self.assertGreaterEqual(meter.elapsed(), 400.0)
        self.assertLess(meter.elapsed(), 400.0 + 60.0, "a wait between segments is no working time")

    def test_removal_of_the_step_check_fails_the_engagement_test(self) -> None:
        """Targets: desk.safety.tool_policy:BudgetMeter.check"""
        with mock.patch.object(BudgetMeter, "check", lambda self: None), self.assertRaises(AssertionError):
            self.test_a_case_over_its_step_budget_parks()

    def test_removal_of_the_time_check_fails_the_engagement_test(self) -> None:
        """Targets: desk.safety.tool_policy:BudgetMeter.check_time"""
        with mock.patch.object(BudgetMeter, "check_time", lambda self: None):
            with self.assertRaises(AssertionError):
                self.test_a_case_whose_earlier_segments_spent_its_time_parks_before_any_model_call()
            with self.assertRaises(AssertionError):
                self.test_a_case_that_runs_past_its_time_budget_within_a_segment_parks()

    def test_removal_of_the_token_check_fails_the_engagement_test(self) -> None:
        """Targets: desk.agent.services:AgentContext.admit_model_call"""
        admitted = mock.patch.object(agent_services_module.AgentContext, "admit_model_call", lambda self, state: None)
        with admitted, self.assertRaises(AssertionError):
            self.test_a_case_over_its_token_budget_parks()


if __name__ == "__main__":
    unittest.main()
