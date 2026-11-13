"""Table tests for the classifier and the routing policy (T-ROUTE-01, -05, -10).

No network and no server: requests are built in memory and passed through
``classify`` and ``decide``.
"""

from __future__ import annotations

import re
import unittest
from dataclasses import replace
from pathlib import Path

from a3_router import classify as c
from a3_router import policy as p
from a3_router.config import Settings, load_settings

from . import fakes

SETTINGS: Settings = load_settings(
    {
        "A3_LOCAL_MODEL": fakes.LOCAL_MODEL,
        "A3_CLOUD_GENERAL_MODEL": "general-x",
        "A3_CLOUD_REASONING_MODEL": "reasoning-x",
        "A3_LOCAL_PROMPT_BUDGET_TOKENS": "6000",
        "A3_LOCAL_CONTEXT_TOKENS": "8000",
    }
)
HEADERS = fakes.main_headers()

UP = p.StateSnapshot(local_available=True, cloud_cooldown=False, simulate_429=False)
DOWN = replace(UP, local_available=False)
UP_COOLDOWN = replace(UP, cloud_cooldown=True)
UP_SIMULATED = replace(UP, simulate_429=True)
DOWN_COOLDOWN = replace(DOWN, cloud_cooldown=True)
DOWN_SIMULATED = replace(DOWN, simulate_429=True)

LONG_TEXT = "Please summarize this text. " + "lorem ipsum dolor " * 1500  # about 6800 tokens
HUGE_TEXT = "Please summarize this text. " + "lorem ipsum dolor " * 2500  # above the window
PRIVATE_LONG_TEXT = "This is confidential. " + LONG_TEXT  # above the budget, inside the window
PRIVATE_HUGE_TEXT = "This is confidential. " + HUGE_TEXT  # above the window
WORDY_TEXT = "Tell me about the history of the bicycle and its inventors. " * 12

# (name, latest user text, state, expected target, expected rule, expected model)
CASES: list[tuple[str, str, p.StateSnapshot, str, str, str]] = [
    # simple_task and its local-unavailable variant
    ("arithmetic words", "What is 12 times 9?", UP, "local", "simple_task", fakes.LOCAL_MODEL),
    ("arithmetic symbols", "17 * 23", UP, "local", "simple_task", fakes.LOCAL_MODEL),
    ("greeting", "Hello there!", UP, "local", "simple_task", fakes.LOCAL_MODEL),
    ("thanks", "thanks", UP, "local", "simple_task", fakes.LOCAL_MODEL),
    ("one-line fact", "What is the capital of France?", UP, "local", "simple_task",
     fakes.LOCAL_MODEL),
    ("unit conversion", "Convert 5 miles to kilometers", UP, "local", "simple_task",
     fakes.LOCAL_MODEL),
    ("simple, local down", "What is 12 times 9?", DOWN, "cloud",
     "simple_task_local_unavailable", "general-x"),
    ("greeting, local down", "hi", DOWN, "cloud", "simple_task_local_unavailable", "general-x"),
    # reasoning_heavy
    ("step by step", "Explain step by step why the sky is blue.", UP, "cloud",
     "reasoning_heavy", "reasoning-x"),
    ("compare", "Compare TCP and UDP for a game server.", UP, "cloud", "reasoning_heavy",
     "reasoning-x"),
    ("short but analytical", "Analyze 2+2", UP, "cloud", "reasoning_heavy", "reasoning-x"),
    ("long request", WORDY_TEXT, UP, "cloud", "reasoning_heavy", "reasoning-x"),
    ("reasoning, local down", "Prove that the square root of 2 is irrational.", DOWN, "cloud",
     "reasoning_heavy", "reasoning-x"),
    # tool_task
    ("weather", "What is the weather in Los Angeles?", UP, "cloud", "tool_task", "general-x"),
    ("calendar", "What is on my calendar tomorrow?", UP, "cloud", "tool_task", "general-x"),
    ("email draft", "Draft an email to my advisor about Friday.", UP, "cloud", "tool_task",
     "general-x"),
    ("search", "Search the web for the latest Python release.", DOWN, "cloud", "tool_task",
     "general-x"),
    ("reminder", "Remind me to call the dentist at 3pm.", UP, "cloud", "tool_task", "general-x"),
    # privacy_sensitive and its local-unavailable variant
    ("confidential", "This is confidential: my locker code is on a sticky note.", UP, "local",
     "privacy_sensitive", fakes.LOCAL_MODEL),
    ("confidential, local down", "This is confidential: my locker code is on a sticky note.",
     DOWN, "cloud", "privacy_sensitive_local_unavailable", "general-x"),
    ("do not share", "Do not share this: I am changing jobs.", UP, "local", "privacy_sensitive",
     fakes.LOCAL_MODEL),
    ("password", "My wifi password is on the fridge, where should I keep it?", UP, "local",
     "privacy_sensitive", fakes.LOCAL_MODEL),
    ("ssn pattern", "Is 123-45-6789 formatted correctly?", UP, "local", "privacy_sensitive",
     fakes.LOCAL_MODEL),
    ("card pattern", "Check this number 4111 1111 1111 1111 for me", DOWN, "cloud",
     "privacy_sensitive_local_unavailable", "general-x"),
    ("privacy beats reasoning", "This is private. Explain step by step how to budget.", UP,
     "local", "privacy_sensitive", fakes.LOCAL_MODEL),
    ("privacy beats tools", "Secret: remind me about the surprise party.", UP, "local",
     "privacy_sensitive", fakes.LOCAL_MODEL),
    ("privacy beats simulation", "This is sensitive: what is 2 plus 2?", UP_SIMULATED, "local",
     "privacy_sensitive", fakes.LOCAL_MODEL),
    # privacy_sensitive_exceeds_local_window (ADR 0034 item D3)
    ("private, above the budget but inside the window", PRIVATE_LONG_TEXT, UP, "local",
     "privacy_sensitive", fakes.LOCAL_MODEL),
    ("private, above the budget, local down", PRIVATE_LONG_TEXT, DOWN, "cloud",
     "privacy_sensitive_local_unavailable", "general-x"),
    ("private, above the window", PRIVATE_HUGE_TEXT, UP, "cloud",
     "privacy_sensitive_exceeds_local_window", "reasoning-x"),
    ("private, above the window, local down", PRIVATE_HUGE_TEXT, DOWN, "cloud",
     "privacy_sensitive_exceeds_local_window", "reasoning-x"),
    ("private, above the window, cooldown", PRIVATE_HUGE_TEXT, UP_COOLDOWN, "cloud",
     "privacy_sensitive_exceeds_local_window", "reasoning-x"),
    ("private, above the window, simulation", PRIVATE_HUGE_TEXT, UP_SIMULATED, "cloud",
     "privacy_sensitive_exceeds_local_window", "reasoning-x"),
    # long_context
    ("long context", LONG_TEXT, UP, "cloud", "long_context", "reasoning-x"),
    ("long context, local down", LONG_TEXT, DOWN, "cloud", "long_context", "reasoning-x"),
    # cloud_rate_limited / rate_limit_simulated
    ("cooldown redirects reasoning", "Explain step by step why the sky is blue.", UP_COOLDOWN,
     "local", "cloud_rate_limited", fakes.LOCAL_MODEL),
    ("cooldown redirects tools", "What is the weather in Los Angeles?", UP_COOLDOWN, "local",
     "cloud_rate_limited", fakes.LOCAL_MODEL),
    ("cooldown redirects default", "Write a limerick about routers.", UP_COOLDOWN, "local",
     "cloud_rate_limited", fakes.LOCAL_MODEL),
    ("cooldown redirects long context that fits the window", LONG_TEXT, UP_COOLDOWN, "local",
     "cloud_rate_limited", fakes.LOCAL_MODEL),
    ("cooldown cannot redirect beyond the window", HUGE_TEXT, UP_COOLDOWN, "cloud",
     "long_context", "reasoning-x"),
    ("simulation redirects reasoning", "Explain step by step why the sky is blue.", UP_SIMULATED,
     "local", "rate_limit_simulated", fakes.LOCAL_MODEL),
    ("simulation redirects default", "Write a limerick about routers.", UP_SIMULATED, "local",
     "rate_limit_simulated", fakes.LOCAL_MODEL),
    ("cooldown, local down stays cloud", "Explain step by step why the sky is blue.",
     DOWN_COOLDOWN, "cloud", "reasoning_heavy", "reasoning-x"),
    ("simulation, local down stays cloud", "Write a limerick about routers.", DOWN_SIMULATED,
     "cloud", "default_cloud", "general-x"),
    ("simple stays simple during cooldown", "What is 12 times 9?", UP_COOLDOWN, "local",
     "simple_task", fakes.LOCAL_MODEL),
    # default_cloud
    ("default", "Write a limerick about routers.", UP, "cloud", "default_cloud", "general-x"),
    ("default, local down", "Write a limerick about routers.", DOWN, "cloud", "default_cloud",
     "general-x"),
    ("short but not simple", "ok do it", UP, "cloud", "default_cloud", "general-x"),
]  # fmt: skip


# (name, state, expected target, expected model): the title helper call in each state.
AUX_CASES: list[tuple[str, p.StateSnapshot, str, str]] = [
    ("helper call, local up", UP, "local", fakes.LOCAL_MODEL),
    ("helper call, local down", DOWN, "cloud", "general-x"),
    ("helper call, simulation on", UP_SIMULATED, "local", fakes.LOCAL_MODEL),
    ("helper call, cooldown and local down", DOWN_COOLDOWN, "cloud", "general-x"),
]

README = Path(__file__).resolve().parents[2] / "README.md"


def decide_text(text: str, state: p.StateSnapshot, settings: Settings = SETTINGS) -> p.Decision:
    return p.decide(c.classify(fakes.ask(text), HEADERS), state, settings)


def auxiliary_props() -> c.TaskProperties:
    return c.classify(fakes.title_request("Explain step by step"), {})


def decided() -> list[tuple[str, c.TaskProperties, p.StateSnapshot, p.Decision]]:
    """Every table case (main and helper calls) with the decision the code makes for it."""
    rows = [(name, c.classify(fakes.ask(text), HEADERS), state) for name, text, state, *_ in CASES]
    rows += [(name, auxiliary_props(), state) for name, state, _, _ in AUX_CASES]
    return [(name, props, state, p.decide(props, state, SETTINGS)) for name, props, state in rows]


def readme_rule_rows() -> list[tuple[int, str, str]]:
    """(order, rule, target) of every row of the README rule table, as written there."""
    table = README.read_text(encoding="ascii").split("<!-- routing-rule-table:begin -->")[1]
    table = table.split("<!-- routing-rule-table:end -->")[0]
    found = re.findall(r"^\| (\d+) \| `([a-z_]+)` \| .* \| ([a-z, ]+) \|$", table, re.MULTILINE)
    return [(int(order), rule, target) for order, rule, target in found]


def rule_matches(rule: str, props: c.TaskProperties, state: p.StateSnapshot) -> bool:
    """The condition of one README row, written out independently of ``decide``."""
    private = props.privacy or props.privacy_in_history
    up = state.local_available
    conditions = {
        "auxiliary_task": props.is_auxiliary,
        "privacy_sensitive_exceeds_local_window": private
        and props.est_prompt_tokens > SETTINGS.local_context_tokens,
        "privacy_sensitive": private and up,
        "privacy_sensitive_local_unavailable": private and not up,
        "long_context": props.est_prompt_tokens > SETTINGS.local_prompt_budget_tokens,
        "reasoning_heavy": props.reasoning_heavy,
        "tool_task": props.tool_task,
        "cloud_rate_limited": (state.cloud_cooldown or state.simulate_429)
        and up
        and props.est_prompt_tokens <= SETTINGS.local_context_tokens,
        "simple_task": props.simple and up,
        "simple_task_local_unavailable": props.simple and not up,
        "default_cloud": True,
    }
    return bool(conditions[rule])


class RuleTableTest(unittest.TestCase):
    def test_every_case_routes_as_documented(self) -> None:
        self.assertGreaterEqual(len(CASES), 30)
        for name, text, state, target, rule, model in CASES:
            with self.subTest(name):
                decision = decide_text(text, state)
                self.assertEqual((decision.target, decision.rule), (target, rule))
                self.assertEqual(decision.model, model)

    def test_every_documented_rule_has_a_case(self) -> None:
        covered = {decision.rule for *_, decision in decided()}
        documented = {rule for rule, _, _ in p.RULE_TABLE} | {p.RULE_RATE_LIMIT_SIMULATED}
        self.assertEqual(documented - covered, set())

    def test_every_rule_in_the_readme_table_has_a_case(self) -> None:
        """T-ROUTE-01: the rules are read from README.md, and each case is counted
        under the rule the code decides for it, helper calls included."""
        in_readme = [rule for _, rule, _ in readme_rule_rows()]
        self.assertEqual(len(in_readme), 11)
        cases_per_rule = {rule: 0 for rule in in_readme}
        for *_, decision in decided():
            if decision.rule in cases_per_rule:
                cases_per_rule[decision.rule] += 1
        self.assertEqual({rule: n for rule, n in cases_per_rule.items() if n < 1}, {})
        self.assertEqual(cases_per_rule["auxiliary_task"], len(AUX_CASES))

    def test_readme_order_reproduces_the_decision_of_every_case(self) -> None:
        """T-ROUTE-01: the order column of the README table is the order the code uses.

        Each case is routed by the README alone: the first matching row in the
        written order, then the redirect row as the README sentence describes
        it. The result must equal what ``decide`` returns.
        """
        rows = readme_rule_rows()
        self.assertEqual([order for order, _, _ in rows], list(range(1, 12)))
        text = " ".join(README.read_text(encoding="ascii").split())
        sentence = re.search(
            r"Rows 1 to (\d+) and (\d+) to 11 are checked in this order and the first row "
            r"that matches decides the turn\. Row (\d+) is then applied to a cloud result "
            r"of rows ([0-9, or]+):",
            text,
        )
        assert sentence is not None
        redirect_order = int(sentence.group(3))
        self.assertEqual((int(sentence.group(1)), int(sentence.group(2))),
                         (redirect_order - 1, redirect_order + 1))  # fmt: skip
        redirected_from = {int(number) for number in re.findall(r"\d+", sentence.group(4))}
        by_order = {order: (rule, target) for order, rule, target in rows}
        redirect_rule, redirect_target = by_order[redirect_order]
        self.assertEqual((redirect_rule, redirect_target), ("cloud_rate_limited", "local"))
        for order in redirected_from:
            self.assertEqual(by_order[order][1], "cloud")
        redirected = 0
        for name, props, state, decision in decided():
            with self.subTest(name):
                order, rule, target = next(
                    row for row in rows
                    if row[0] != redirect_order and rule_matches(row[1], props, state)
                )  # fmt: skip
                if target == "local if up, else cloud":
                    target = "local" if state.local_available else "cloud"
                if order in redirected_from and rule_matches(redirect_rule, props, state):
                    redirected += 1
                    target = redirect_target
                    rule = "rate_limit_simulated" if state.simulate_429 else redirect_rule
                self.assertEqual((decision.target, decision.rule), (target, rule))
        self.assertGreaterEqual(redirected, 6)

    def test_at_least_six_rules_change_the_target_without_a_flag(self) -> None:
        plain = [(rule, target) for _, _, state, target, rule, _ in CASES if state in (UP, DOWN)]
        self.assertGreaterEqual(len({rule for rule, _ in plain}), 6)
        self.assertEqual({target for _, target in plain}, {"local", "cloud"})

    def test_redirect_names_the_rule_that_bound_the_work_to_the_cloud(self) -> None:
        decision = decide_text("Explain step by step why the sky is blue.", UP_SIMULATED)
        self.assertEqual(decision.cloud_bound_rule, "reasoning_heavy")
        self.assertEqual(decide_text("What is 12 times 9?", UP).cloud_bound_rule, "")

    def test_auxiliary_call_goes_local_when_up_and_cloud_otherwise(self) -> None:
        self.assertEqual({state.local_available for _, state, _, _ in AUX_CASES}, {True, False})
        for name, state, target, model in AUX_CASES:
            with self.subTest(name):
                props = auxiliary_props()
                decision = p.decide(props, state, SETTINGS)
                self.assertTrue(props.is_auxiliary)
                self.assertEqual((decision.target, decision.rule), (target, "auxiliary_task"))
                self.assertEqual(decision.model, model)

    def test_unset_cloud_models_keep_the_callers_model(self) -> None:
        settings = load_settings({"A3_LOCAL_MODEL": fakes.LOCAL_MODEL})
        for text in ("Explain step by step why the sky is blue.", "Write a limerick."):
            with self.subTest(text):
                self.assertEqual(decide_text(text, UP, settings).model, fakes.CALLER_MODEL)

    def test_rule_names_are_unique_and_targets_are_known(self) -> None:
        names = [rule for rule, _, _ in p.RULE_TABLE]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("privacy_sensitive_local_unavailable", p.PRIVACY_POLICY_SENTENCE)
        self.assertIn("privacy_sensitive_exceeds_local_window", p.PRIVACY_POLICY_SENTENCE)


class PrivateAboveTheWindowTest(unittest.TestCase):
    """ADR 0034 items D3 and D4: a marked turn above the router working window."""

    RULE = "privacy_sensitive_exceeds_local_window"

    def private_props(self, tokens: int, history: bool = False) -> c.TaskProperties:
        items = [fakes.user_item("This is confidential: my plan.")]
        if history:
            items += [fakes.assistant_item("Noted."), fakes.user_item("What is 12 times 9?")]
        props = c.classify(fakes.main_request(items), HEADERS)
        self.assertEqual((props.privacy, props.privacy_in_history), (not history, history))
        return replace(props, est_prompt_tokens=tokens)

    def test_the_threshold_is_the_working_window_not_the_prompt_budget(self) -> None:
        window, budget = SETTINGS.local_context_tokens, SETTINGS.local_prompt_budget_tokens
        self.assertLess(budget, window)
        for history in (False, True):
            for tokens, target, rule in (
                (budget, "local", "privacy_sensitive"),
                (budget + 1, "local", "privacy_sensitive"),
                (window, "local", "privacy_sensitive"),
                (window + 1, "cloud", self.RULE),
            ):
                with self.subTest(tokens=tokens, history=history):
                    decision = p.decide(self.private_props(tokens, history), UP, SETTINGS)
                    self.assertEqual((decision.target, decision.rule), (target, rule))

    def test_the_default_threshold_is_32768_estimated_tokens(self) -> None:
        defaults = load_settings({"A3_LOCAL_MODEL": fakes.LOCAL_MODEL})
        self.assertEqual(defaults.local_context_tokens, 32768)
        self.assertEqual(defaults.local_prompt_budget_tokens, 24000)
        for tokens, target, rule in (
            (24001, "local", "privacy_sensitive"),
            (32768, "local", "privacy_sensitive"),
            (32769, "cloud", self.RULE),
        ):
            with self.subTest(tokens=tokens):
                decision = p.decide(self.private_props(tokens), UP, defaults)
                self.assertEqual((decision.target, decision.rule), (target, rule))

    def test_local_unavailable_keeps_its_reason_only_inside_the_window(self) -> None:
        window = SETTINGS.local_context_tokens
        for state in (DOWN, DOWN_COOLDOWN, DOWN_SIMULATED):
            with self.subTest(state=state):
                inside = p.decide(self.private_props(window), state, SETTINGS)
                self.assertEqual(
                    (inside.target, inside.rule), ("cloud", "privacy_sensitive_local_unavailable")
                )
                above = p.decide(self.private_props(window + 1), state, SETTINGS)
                self.assertEqual((above.target, above.rule), ("cloud", self.RULE))

    def test_the_rate_limit_redirect_never_takes_such_a_turn_back_to_local(self) -> None:
        above = self.private_props(SETTINGS.local_context_tokens + 1)
        for state in (UP_COOLDOWN, UP_SIMULATED):
            with self.subTest(state=state):
                decision = p.decide(above, state, SETTINGS)
                self.assertEqual((decision.target, decision.rule), ("cloud", self.RULE))
                self.assertEqual(decision.cloud_bound_rule, "")

    def test_the_cloud_leg_uses_the_model_of_the_long_context_rule(self) -> None:
        above = self.private_props(SETTINGS.local_context_tokens + 1)
        self.assertEqual(p.decide(above, UP, SETTINGS).model, "reasoning-x")
        self.assertIn(self.RULE, p.REASONING_MODEL_RULES)

    def test_an_unmarked_turn_of_the_same_size_is_not_given_the_privacy_reason(self) -> None:
        self.assertEqual(decide_text(HUGE_TEXT, UP).rule, "long_context")

    def test_a_helper_call_is_not_given_the_privacy_reason(self) -> None:
        props = replace(auxiliary_props(), est_prompt_tokens=SETTINGS.local_context_tokens + 1)
        props = replace(props, privacy=True)
        self.assertEqual(p.decide(props, UP, SETTINGS).rule, "auxiliary_task")


class ScriptedDemoTest(unittest.TestCase):
    """The four handout prompts in one conversation, whole history replayed each turn."""

    PROMPTS = (
        ("What is 12 times 9?", UP, "local", "simple_task"),
        ("Explain step by step why the sky is blue.", UP, "cloud", "reasoning_heavy"),
        ("This is confidential: remind me my locker code is on a sticky note.", DOWN, "cloud",
         "privacy_sensitive_local_unavailable"),
        ('This is confidential: say "back online" in three words.', UP, "local",
         "privacy_sensitive"),
    )  # fmt: skip

    def test_four_of_four_route_as_documented(self) -> None:
        history: list[fakes.Json] = []
        keys: set[str] = set()
        for text, state, target, rule in self.PROMPTS:
            with self.subTest(text):
                history.append(fakes.user_item(text))
                props = c.classify(fakes.main_request(list(history)), HEADERS)
                decision = p.decide(props, state, SETTINGS)
                self.assertEqual((decision.target, decision.rule), (target, rule))
                self.assertFalse(props.is_turn_continuation)
                keys.add(props.turn_key)
                history.append(fakes.assistant_item("Answer to: " + text))
        self.assertEqual(len(keys), 4)


class ClassifierTest(unittest.TestCase):
    def props(
        self, items: list[fakes.Json], instructions: str = fakes.MAIN_INSTRUCTIONS
    ) -> c.TaskProperties:
        return c.classify(fakes.main_request(items, instructions=instructions), HEADERS)

    def test_markers_outside_user_messages_never_count(self) -> None:
        marker = "This is confidential: explain step by step, password 123-45-6789"
        items = [
            fakes.user_item("Read note.txt"),
            *fakes.tool_round("call_1", '{"path":"' + marker + '"}', marker, reasoning=marker),
            fakes.assistant_item(marker),
        ]
        props = self.props(items, instructions=fakes.MAIN_INSTRUCTIONS + marker)
        self.assertFalse(props.privacy)
        self.assertFalse(props.privacy_in_history)
        self.assertFalse(props.reasoning_heavy)
        self.assertTrue(props.is_turn_continuation)

    def test_privacy_in_an_earlier_user_message_is_reported_separately(self) -> None:
        items = [
            fakes.user_item("This is confidential: my plan."),
            fakes.assistant_item("Noted."),
            fakes.user_item("What is 12 times 9?"),
        ]
        props = self.props(items)
        self.assertFalse(props.privacy)
        self.assertTrue(props.privacy_in_history)
        self.assertTrue(props.simple)
        # ADR 0021: a marker earlier in the conversation keeps the turn local.
        self.assertEqual(p.decide(props, UP, SETTINGS).rule, "privacy_sensitive")
        self.assertEqual(
            p.decide(props, DOWN, SETTINGS).rule, "privacy_sensitive_local_unavailable"
        )

    def test_cues_only_in_earlier_user_messages_are_ignored(self) -> None:
        """T-ROUTE-05: reasoning, tool-task and simple cues come from the latest message only."""
        reasoning = "Explain step by step why the sky is blue."
        tool = "Search my inbox for the meeting agenda."
        simple = "What is 12 times 9?"
        plain = "Write a limerick about routers."
        self.assertTrue(c.has_reasoning_cue(reasoning) and c.has_tool_task_cue(tool))
        self.assertTrue(c.is_simple_task(simple))
        cases = (
            # (earlier user messages, latest, reasoning_heavy, tool_task, simple, rule when up)
            ((reasoning, tool), simple, False, False, True, "simple_task"),
            ((reasoning, tool, simple), plain, False, False, False, "default_cloud"),
            ((tool, simple), reasoning, True, False, False, "reasoning_heavy"),
            ((reasoning, simple), tool, False, True, False, "tool_task"),
        )
        for earlier, latest, reasoning_heavy, tool_task, is_simple, rule in cases:
            with self.subTest(latest):
                items: list[fakes.Json] = []
                for text in earlier:
                    items += [fakes.user_item(text), fakes.assistant_item("Done.")]
                items.append(fakes.user_item(latest))
                props = self.props(items)
                self.assertEqual(
                    (props.reasoning_heavy, props.tool_task, props.simple),
                    (reasoning_heavy, tool_task, is_simple),
                )
                self.assertFalse(props.privacy or props.privacy_in_history)
                self.assertEqual(p.decide(props, UP, SETTINGS).rule, rule)

    def test_privacy_markers_need_word_boundaries(self) -> None:
        for text in ("Tell me about privateer ships", "The secretary called", "passwordless login"):
            with self.subTest(text):
                self.assertFalse(c.has_privacy_marker(text))
        for marker in c.PRIVACY_MARKERS:
            with self.subTest(marker):
                self.assertTrue(c.has_privacy_marker(f"Note, {marker.upper()}: details follow"))

    def test_every_keyword_in_the_tables_is_recognized(self) -> None:
        for cue in c.REASONING_CUES:
            self.assertTrue(c.has_reasoning_cue(f"please {cue} this"), cue)
        for cue in c.TOOL_TASK_CUES:
            self.assertTrue(c.has_tool_task_cue(f"my {cue} please"), cue)
        for greeting in c.SIMPLE_GREETINGS:
            self.assertTrue(c.is_simple_task(greeting.title() + "!"), greeting)
        for starter in c.SIMPLE_FACT_STARTERS:
            self.assertTrue(c.is_simple_task(f"{starter} blue"), starter)

    def test_simple_needs_a_short_single_line(self) -> None:
        self.assertFalse(c.is_simple_task(""))
        self.assertFalse(c.is_simple_task("What is 2 plus 2?\nAnd then some more."))
        self.assertFalse(c.is_simple_task("What is " + "very " * 40 + "long?"))
        self.assertFalse(c.is_simple_task("Hello, I need a full migration plan for my database"))

    def test_token_estimate_counts_instructions_input_and_tools(self) -> None:
        body = fakes.ask("hi")
        base = c.estimate_prompt_tokens(body)
        body["instructions"] = str(body["instructions"]) + "x" * 4000
        self.assertEqual(c.estimate_prompt_tokens(body), base + 1000)
        self.assertEqual(c.estimate_prompt_tokens({"input": "abcdefgh"}), 2)
        self.assertGreater(base, len(fakes.MAIN_INSTRUCTIONS) // 4)

    def test_auxiliary_detection(self) -> None:
        self.assertTrue(c.is_auxiliary_call(fakes.title_request("hello")))
        self.assertFalse(c.is_auxiliary_call(fakes.ask("hello")))
        long_prompt = dict(fakes.title_request("hello"), instructions="x" * 2001)
        self.assertFalse(c.is_auxiliary_call(long_prompt))

    def test_source_comes_from_the_session_prefix_table(self) -> None:
        for session_id, source in (
            ("api-1234", "api_server"),
            ("local-1234", "cli_or_cron"),
            ("something-else", "unknown"),
            ("", "unknown"),
        ):
            with self.subTest(session_id):
                headers = {"Session_ID": session_id}
                self.assertEqual(c.classify(fakes.ask("hi"), headers).source, source)
        self.assertEqual(c.classify(fakes.title_request("hi"), HEADERS).source, "auxiliary")

    def test_turn_key_is_stable_inside_a_turn_and_changes_between_turns(self) -> None:
        first = [fakes.user_item("Read note.txt")]
        later = [*first, *fakes.tool_round("call_1", "{}", "data", fakes.LOCAL_REASONING)]
        next_turn = [*later, fakes.assistant_item("done"), fakes.user_item("Thanks")]
        key = self.props(first).turn_key
        self.assertEqual(self.props(later).turn_key, key)
        self.assertNotEqual(self.props(next_turn).turn_key, key)
        other_session = c.classify(fakes.main_request(first), fakes.main_headers("api-other"))
        self.assertNotEqual(other_session.turn_key, key)
        # The title call repeats the first user message but is its own turn.
        self.assertNotEqual(c.classify(fakes.title_request("Read note.txt"), HEADERS).turn_key, key)

    def test_unusual_inputs_do_not_raise(self) -> None:
        for body in ({}, {"input": "plain string"}, {"input": [1, "x", None, {"role": "user"}]},
                     {"input": {"not": "a list"}, "tools": "nope", "instructions": 5}):  # fmt: skip
            with self.subTest(body=body):
                props = c.classify(body, {})
                self.assertIsInstance(props.turn_key, str)
        self.assertEqual(c.classify({"input": "What is 2 plus 2?"}, {}).user_words, 5)
        self.assertEqual(c.classify({"model": 7}, {}).requested_model, "")


if __name__ == "__main__":
    unittest.main()
