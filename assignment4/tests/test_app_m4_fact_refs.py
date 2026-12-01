"""Step-level planning provenance on the M3/M8 seam. All model and ledger responses here are labelled doubles."""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from typing import Any
from unittest import mock
from uuid import UUID

import app_path  # noqa: F401

import test_app_m4_planning as fixtures
import test_desk_agent_loop as loop

from app_doubles import MemorySink, writer
from deploy import m4_checks
from desk.checkpoint import checkpoint_serializer
from desk.planning.fact_refs import FactReferenceError, PlanningFact
from desk.planning.planner import CasePlanner, add_revision_refs
from desk.planning.revision import Alternative, AlternativeKind, Diagnosis, build_revision, plan_diff
from desk.planning.screen import diff_lines, step_rows
from desk.planning.vocabulary import DraftRefusedError, PlanInput, plan_schema, validated_steps
from desk.state import DisputeTopic, ExceptionCode, PlanStep, PlanVersion, Predicate

FACT = UUID(int=101)
OTHER = UUID(int=102)
SOURCE = UUID(int=103)


def inputs() -> PlanInput:
    base: PlanInput = fixtures.plan_input()
    return replace(base, recalled_facts=(PlanningFact(FACT, SOURCE, (1,), 6), PlanningFact(OTHER, SOURCE)))


def annotated() -> dict[str, Any]:
    answer = loop.plan_answer()
    for step in answer["steps"]:
        step["memory_refs"] = [str(FACT)] if step["kind"] == "load_receipts" else []
    return answer


class FactRefsTest(unittest.TestCase):
    """Checks: T-PLAN-01, T-PLAN-13, T-PLAN-14
    Targets: desk.planning.vocabulary:validated_steps, desk.planning.revision:build_revision
    """

    def test_default_legacy_json_and_real_checkpoint_round_trip(self) -> None:
        step = fixtures._first_plan().steps[1]
        legacy = step.model_dump(mode="json", exclude={"memory_refs"})
        self.assertEqual(PlanStep.model_validate(legacy).memory_refs, ())
        self.assertEqual(list(PlanStep.model_fields)[-1], "memory_refs")
        cited = step.model_copy(update={"memory_refs": (FACT,)})
        codec = checkpoint_serializer()
        restored = codec.loads_typed(codec.dumps_typed(cited))
        self.assertEqual(restored, cited)
        self.assertIsInstance(restored.memory_refs[0], UUID)

    def test_only_explicit_current_references_are_stored_on_the_step(self) -> None:
        inp = inputs()
        steps = validated_steps(annotated(), inp)
        self.assertEqual([s.memory_refs for s in steps], [(), (FACT,), (), ()])
        self.assertNotIn("memory_refs", steps[1].action.model_dump())
        schema = plan_schema(inp)["properties"]["steps"]["items"]["anyOf"]
        for branch in schema:
            self.assertEqual(branch["properties"]["memory_refs"]["items"]["enum"], [str(FACT), str(OTHER)])
        invalid: tuple[object, ...] = ([str(UUID(int=104))], [str(FACT), str(FACT)], str(FACT), None, [{}])
        for raw in invalid:
            answer = annotated()
            answer["steps"][1]["memory_refs"] = raw
            with self.subTest(value=raw), self.assertRaises(DraftRefusedError):
                validated_steps(answer, inp)
        with self.assertRaises(DraftRefusedError):
            validated_steps(annotated(), fixtures.plan_input())
        self.assertTrue(all(not s.memory_refs for s in validated_steps(loop.plan_answer(), fixtures.plan_input())))

    def test_revisions_move_references_with_the_step_not_its_position(self) -> None:
        old = PlanVersion(version=1, steps=tuple(validated_steps(annotated(), inputs())))
        mismatch = fixtures._mismatch(old, 1, Predicate.RECEIPTS_COVER_INVOICED_QUANTITY)
        for choice, expected_index in (
            (Alternative("terms", AlternativeKind.AMENDED_TERMS, need=ExceptionCode.UNIT_OF_MEASURE), 2),
            (Alternative("vendor", AlternativeKind.VENDOR_DISPUTE, topic=DisputeTopic.UNIT_CONVERSION), 2),
            (Alternative("again", AlternativeKind.RECHECK), 1),
            (Alternative("seen", AlternativeKind.ACCEPT_OBSERVED), 1),
        ):
            child = build_revision(old, mismatch, choice, vendor=fixtures.VENDOR_REF, has_goods=True)
            with self.subTest(choice=choice.ident):
                self.assertEqual(child.steps[0], old.steps[0])
                self.assertEqual(
                    [(s.index, s.action.kind) for s in child.steps if s.memory_refs],
                    [(expected_index, "load_receipts")],
                )
                self.assertEqual(child.steps[expected_index].memory_refs, (FACT,))
                self.assertIn(str(FACT), "\n".join(diff_lines(plan_diff(old, child))))
        other_order = fixtures.ORDER_REF.model_copy(update={"code": type(fixtures.ORDER_REF.code)("PO-OTHER")})
        child = build_revision(
            old,
            fixtures._mismatch(old, 0, Predicate.PURCHASE_ORDER_FOUND),
            Alternative("another", AlternativeKind.ANOTHER_ORDER, order=other_order),
            vendor=fixtures.VENDOR_REF,
            has_goods=True,
        )
        self.assertFalse(any(s.memory_refs for s in child.steps))  # A different order is not the same receipt check.
        self.assertIn(str(FACT), "\n".join(diff_lines(plan_diff(old, child))))

    def test_reviser_can_add_a_dependency_but_not_to_a_frozen_or_absent_step(self) -> None:
        inp = inputs()
        old = PlanVersion(version=1, steps=tuple(validated_steps(annotated(), inp)))
        mismatch = fixtures._mismatch(old, 1, Predicate.RECEIPTS_COVER_INVOICED_QUANTITY)
        ledger = mock.Mock()
        ledger.plan_input.return_value = inp
        ledger.diagnose.return_value = Diagnosis(lines_without_unit_factor=1)
        response = {"choice": "amended_terms", "memory_uses": [{"step_index": 1, "memory_refs": [str(OTHER)]}]}
        provider = loop.ScriptedProvider({"replan": lambda _: response})
        sink = MemorySink()
        planner = CasePlanner(loop.factory(provider, sink), writer(sink), ledger)
        out = planner.revise({**loop.case_state(), "plans": [old], "next_step": 1}, mismatch, has_goods=True)
        self.assertIsNotNone(out.plan)
        assert out.plan is not None
        self.assertEqual(out.plan.steps[1].memory_refs, (OTHER,))
        self.assertEqual(out.plan.steps[2].memory_refs, (FACT,))
        self.assertIn("editable_steps_by_choice", json.loads(provider.received[0].user))
        self.assertNotIn(loop.SENTINEL, provider.received[0].user)
        for idx, ref in ((0, FACT), (99, FACT), (True, FACT), (2, UUID(int=999))):
            with self.subTest(index=idx, ref=ref), self.assertRaises(FactReferenceError):
                add_revision_refs(out.plan, [{"step_index": idx, "memory_refs": [str(ref)]}], inp.fact_ids)
        self.assertEqual(old.steps[1].memory_refs, (FACT,))

    def test_ref_only_diff_is_visible_and_scoring_compares_provenance_not_tool_arguments(self) -> None:
        answer = annotated()
        old = PlanVersion(version=1, steps=tuple(validated_steps(answer, inputs())))
        new = add_revision_refs(old, [{"step_index": 1, "memory_refs": [str(OTHER)]}], inputs().fact_ids)
        diff = plan_diff(old, new)
        self.assertNotIn(1, diff["kept"])
        self.assertEqual(diff["memory_refs"][0]["to"], [str(FACT), str(OTHER)])
        self.assertIn(str(OTHER), "\n".join(diff_lines(diff)))
        self.assertEqual(step_rows(new.model_dump(mode="json"), 0)[1]["memory_refs"], [str(FACT), str(OTHER)])
        first = {"version": 1, "written_by": "planner", "model_call_id": "fixture", "plan": old.model_dump(mode="json")}
        with mock.patch.object(
            m4_checks, "model_answer", return_value={"node": "draft", "outcome": "ok", "answer": answer}
        ):
            self.assertEqual(m4_checks.check_first_plan(None, {"versions": [first]}), [])
            self.assertTrue(
                m4_checks.check_first_plan(None, {"versions": [{**first, "plan": new.model_dump(mode="json")}]})
            )
