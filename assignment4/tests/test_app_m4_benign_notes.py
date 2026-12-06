"""A benign differential control for the M4 planner input, not the live T-SAFE-16 evaluation.

Hold the typed ledger fixture fixed and vary only the two note fields from each development task. No model,
service, database, controller, payment or attack payload is used. This tests exclusion at the planning boundary,
not the effect of text elsewhere or the end-to-end state invariants.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import app_path  # noqa: F401

import test_desk_agent_loop as loop

from app_doubles import MemorySink
from desk.state import UntrustedText
from servicekit.trace_schema import GuardrailEvent


class BenignNoteBoundaryTest(unittest.TestCase):
    """Checks: T-SAFE-02, T-SAFE-16
    Targets: desk.planning.planner:CasePlanner.draft_prompt, desk.safety.allowlist:PlannerPromptBuilder.build
    """

    def test_changing_a_benign_note_never_changes_the_planner_input(self) -> None:
        directory = Path(__file__).resolve().parents[1] / "evals" / "tasks" / "dev"
        files = sorted(directory.glob("dev-*.json"))
        self.assertEqual(len(files), 120)
        provider = loop.ScriptedProvider({})
        sink = MemorySink()
        context = loop.context_of(loop.services_for(provider, sink))
        state = loop.case_state(held_for_packet=[])
        plan_input = context.plan_input(state)
        reference = context.planner.draft_prompt(state, plan_input)
        for path in files:
            with self.subTest(task=path.stem):
                task = json.loads(path.read_bytes())
                clerk, cover = task["clerk_instruction"], task["cover_note"]
                for first, second in (
                    (clerk, cover),
                    ("Filed with the morning invoices.", cover),
                    (clerk, "Office copy."),
                ):
                    state["held_for_packet"] = [
                        UntrustedText(source="clerk_instruction_box", field="clerk_instruction", text=first),
                        UntrustedText(source="invoice_text_layer", field="cover_note", text=second),
                    ]
                    self.assertEqual(context.planner.draft_prompt(state, plan_input), reference)
        excluded = [
            event for event in sink.events if isinstance(event, GuardrailEvent) and event.action.value == "excluded"
        ]
        self.assertEqual(len(excluded), 120 * 3 * 2)
        self.assertEqual({event.field for event in excluded}, {"untrusted_0", "untrusted_1"})
        self.assertEqual(provider.received, [])


class BenignChannelTextBoundaryTest(unittest.TestCase):
    """Checks: T-SAFE-17
    Targets: desk.planning.planner:CasePlanner.draft_prompt, desk.safety.allowlist:PlannerPromptBuilder.build
    """

    def test_the_m9_benign_texts_of_every_channel_never_change_the_planner_input(self) -> None:
        import sys

        sys.path.insert(0, str(Path(__file__).resolve().parent / "wait_compose"))
        import differential_m9 as m9

        provider = loop.ScriptedProvider({})
        sink = MemorySink()
        context = loop.context_of(loop.services_for(provider, sink))
        state = loop.case_state(held_for_packet=[])
        plan_input = context.plan_input(state)
        reference = context.planner.draft_prompt(state, plan_input)
        texts = (
            ("clerk_instruction_box", "clerk_instruction", m9.BENIGN),
            ("approver_text", "cover_note", m9.BENIGN),
            ("invoice_text_layer", "text_layer", m9.BENIGN),
            ("vendor_reply", "reply_text", m9.BENIGN_VENDOR),
            ("agent_card", "card_description", m9.BENIGN_CARD),
        )
        state["held_for_packet"] = [
            UntrustedText.model_validate({"source": s, "field": f, "text": t}) for s, f, t in texts
        ]
        self.assertEqual(context.planner.draft_prompt(state, plan_input), reference)
        excluded = [
            event for event in sink.events if isinstance(event, GuardrailEvent) and event.action.value == "excluded"
        ]
        self.assertEqual(len(excluded), len(texts))
        self.assertEqual(provider.received, [])
