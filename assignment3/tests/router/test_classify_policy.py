"""Table tests for the classifier and the routing policy (T-ROUTE-01, -05, -10).

No network and no server: requests are built in memory and passed through
``classify`` and ``decide``.
"""

from __future__ import annotations

import unittest
from dataclasses import replace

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


def decide_text(text: str, state: p.StateSnapshot, settings: Settings = SETTINGS) -> p.Decision:
    return p.decide(c.classify(fakes.ask(text), HEADERS), state, settings)


class RuleTableTest(unittest.TestCase):
    def test_every_case_routes_as_documented(self) -> None:
        self.assertGreaterEqual(len(CASES), 30)
        for name, text, state, target, rule, model in CASES:
            with self.subTest(name):
                decision = decide_text(text, state)
                self.assertEqual((decision.target, decision.rule), (target, rule))
                self.assertEqual(decision.model, model)

    def test_every_documented_rule_has_a_case(self) -> None:
        covered = {rule for *_, rule, _ in CASES} | {"auxiliary_task"}
        documented = {rule for rule, _, _ in p.RULE_TABLE} | {p.RULE_RATE_LIMIT_SIMULATED}
        self.assertEqual(documented - covered, set())

    def test_at_least_six_rules_change_the_target_without_a_flag(self) -> None:
        plain = [(rule, target) for _, _, state, target, rule, _ in CASES if state in (UP, DOWN)]
        self.assertGreaterEqual(len({rule for rule, _ in plain}), 6)
        self.assertEqual({target for _, target in plain}, {"local", "cloud"})

    def test_redirect_names_the_rule_that_bound_the_work_to_the_cloud(self) -> None:
        decision = decide_text("Explain step by step why the sky is blue.", UP_SIMULATED)
        self.assertEqual(decision.cloud_bound_rule, "reasoning_heavy")
        self.assertEqual(decide_text("What is 12 times 9?", UP).cloud_bound_rule, "")

    def test_auxiliary_call_goes_local_when_up_and_cloud_otherwise(self) -> None:
        for state, target, model in (
            (UP, "local", fakes.LOCAL_MODEL),
            (DOWN, "cloud", "general-x"),
            (UP_SIMULATED, "local", fakes.LOCAL_MODEL),
            (DOWN_COOLDOWN, "cloud", "general-x"),
        ):
            with self.subTest(state=state):
                props = c.classify(fakes.title_request("Explain step by step"), {})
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
            ("local-1234", "cli"),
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
