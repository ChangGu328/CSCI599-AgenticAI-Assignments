"""Doc tests: the routing section of README.md says what the router code does.

T-ROUTE-01 (the README rule table), T-ROUTE-02 (the log lines of a turn),
T-ROUTE-06 (the policy sentence and the list of cases in which private text
can reach the cloud) and T-ROUTE-08 (the exact switch commands). Each block
of the README that is compared sits between two HTML comment markers.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
import unittest
from pathlib import Path

from a3_router import classify, config, logs, policy, server, service, sources, upstreams
from a3_router.service import RouterService

from .fakes import (
    CLOUD_SERVED,
    LOCAL_SERVED,
    FakeBackend,
    RouterHarness,
    ask,
    main_request,
    tool_round,
    user_item,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from a3_assistant import source_report  # noqa: E402

README = Path(__file__).resolve().parents[2] / "README.md"
REASONING = "Explain step by step why the sky is blue."


def readme_text() -> str:
    return README.read_text(encoding="ascii")


def block(name: str) -> str:
    """The README text between ``<!-- name:begin -->`` and ``<!-- name:end -->``."""
    found = re.findall(rf"<!-- {name}:begin -->\n(.*?)\n<!-- {name}:end -->", readme_text(), re.S)
    if len(found) != 1:
        raise AssertionError(f"README block {name}: expected exactly 1, found {len(found)}")
    return str(found[0])


def flat(text: str) -> str:
    """Collapse line breaks and repeated spaces."""
    return " ".join(text.split())


def table_rows(name: str) -> list[list[str]]:
    """Cells of a Markdown table block, without its header and separator rows."""
    lines = block(name).splitlines()
    return [[cell.strip() for cell in line.strip("|").split(" | ")] for line in lines[2:]]


def list_items(name: str) -> list[str]:
    """The ``- `` items of a list block, each joined into one line."""
    items: list[str] = []
    for line in block(name).splitlines():
        if line.startswith("- "):
            items.append(line[2:])
        else:
            items[-1] += " " + line.strip()
    return [flat(item) for item in items]


def code(word: str) -> str:
    return "`" + word + "`"


class RuleTableDocTest(unittest.TestCase):
    """T-ROUTE-01: the README table is the router's rule table, in priority order."""

    def test_readme_table_equals_the_rule_table_in_order(self) -> None:
        expected = [
            [str(order), code(rule), condition, target]
            for order, (rule, condition, target) in enumerate(policy.RULE_TABLE, 1)
        ]
        self.assertEqual(table_rows("routing-rule-table"), expected)

    def test_readme_names_every_reason_the_router_can_log(self) -> None:
        reasons = {
            value
            for name, value in vars(policy).items()
            if name.startswith("RULE_") and isinstance(value, str)
        }
        in_table = {row[1].strip("`") for row in table_rows("routing-rule-table")}
        self.assertEqual(reasons - in_table, {policy.RULE_RATE_LIMIT_SIMULATED})
        # The one reason without a row of its own is named in the row it belongs to.
        row = table_rows("routing-rule-table")[7]
        self.assertEqual(row[1], code(policy.RULE_CLOUD_RATE_LIMITED))
        self.assertIn(policy.RULE_RATE_LIMIT_SIMULATED, row[2])
        self.assertIn(code(policy.RULE_RATE_LIMIT_SIMULATED), readme_text())

    def test_readme_quotes_the_keyword_tables(self) -> None:
        tables = (
            ("Privacy markers", classify.PRIVACY_MARKERS),
            ("Privacy patterns", tuple(name for name, _ in classify.PRIVACY_PATTERNS)),
            ("Reasoning cues", classify.REASONING_CUES),
            ("Tool-task cues", classify.TOOL_TASK_CUES),
            ("Simple greetings", classify.SIMPLE_GREETINGS),
            ("Simple fact starters", classify.SIMPLE_FACT_STARTERS),
        )
        expected = [f"{label}: " + ", ".join(map(code, words)) + "." for label, words in tables]
        self.assertEqual(list_items("routing-keywords"), expected)

    def test_readme_states_the_classifier_thresholds_in_their_sentences(self) -> None:
        text = flat(readme_text())
        for phrase in (
            f"one line of at most {classify.SIMPLE_MAX_USER_CHARS} characters and "
            f"{classify.SIMPLE_MAX_USER_WORDS} words",
            f"a greeting (at most {classify.SIMPLE_GREETING_MAX_WORDS} words in all)",
            f"A user message longer than {classify.REASONING_LONG_USER_CHARS} characters "
            "counts as reasoning-heavy",
            f"estimated as characters divided by {classify.CHARS_PER_TOKEN}.",
        ):
            self.assertIn(phrase, text)

    def test_readme_says_what_each_privacy_pattern_matches(self) -> None:
        names = [name for name, _ in classify.PRIVACY_PATTERNS]
        self.assertEqual([name for name, _ in classify.PRIVACY_PATTERN_DESCRIPTIONS], names)
        expected = [f"{code(name)}: {text}" for name, text in classify.PRIVACY_PATTERN_DESCRIPTIONS]
        self.assertEqual(list_items("privacy-pattern-descriptions"), expected)
        # The descriptions are true of the patterns: every example they give matches,
        # and the bare pattern name with an underscore is not itself a marker.
        patterns = dict(classify.PRIVACY_PATTERNS)
        examples = {
            "password": ("my password", "two passcodes", "a passphrase"),
            "ssn": ("my ssn", "social security number", "123-45-6789"),
            "credit_card": ("credit card number", "credit card no", "1234567890123",
                            "1234 5678 9012 3456", "1234-5678-9012-3456"),
        }  # fmt: skip
        self.assertEqual(set(examples), set(patterns))
        for name, texts in examples.items():
            for text in texts:
                with self.subTest(name, text=text):
                    self.assertIsNotNone(re.search(patterns[name], text))
                    self.assertTrue(classify.has_privacy_marker(text))
        for text in ("credit_card", "123456789012", "12345678901234567", "passwordless"):
            with self.subTest(text):
                self.assertFalse(classify.has_privacy_marker(text))


class PrivacyPolicyDocTest(unittest.TestCase):
    """T-ROUTE-06: the README policy sentence and case list equal the router's constants."""

    def test_readme_policy_sentence_equals_the_policy_constant(self) -> None:
        self.assertEqual(flat(block("privacy-policy-sentence")), policy.PRIVACY_POLICY_SENTENCE)

    def test_readme_lists_exactly_the_documented_cloud_cases(self) -> None:
        expected = [f"{code(name)}: {text}" for name, text in policy.PRIVATE_TEXT_CLOUD_CASES]
        self.assertEqual(list_items("private-text-cloud-cases"), expected)
        names = [name for name, _ in policy.PRIVATE_TEXT_CLOUD_CASES]
        self.assertEqual(len(names), len(set(names)))

    def test_every_listed_case_is_asserted_by_name_in_the_integration_tests(self) -> None:
        tests = (Path(__file__).parent / "test_integration.py").read_text(encoding="ascii")
        for name, _ in policy.PRIVATE_TEXT_CLOUD_CASES:
            self.assertIn(f"def test_case_{name}", tests)
        asserted = set(re.findall(r"def test_case_(\w+)\(", tests))
        self.assertEqual(asserted, {name for name, _ in policy.PRIVATE_TEXT_CLOUD_CASES})

    def test_readme_explains_the_router_working_window(self) -> None:
        """ADR 0034 items D3 and D4: the threshold, and why it is below the served context."""
        defaults = config.load_settings({})
        window = defaults.local_context_tokens
        modelfile = (README.parent / "laptop" / "gemma4-a3-e2b-mlx.Modelfile").read_text("ascii")
        (served,) = re.findall(r"^PARAMETER num_ctx (\d+)$", modelfile, re.M)
        # "Half" may be written only while it is true of the two numbers.
        self.assertEqual((window, int(served)), (32768, 65536))
        self.assertEqual(2 * window, int(served))
        self.assertLess(defaults.local_prompt_budget_tokens, window)
        text = flat(readme_text())
        for phrase in (
            f"`A3_LOCAL_CONTEXT_TOKENS` (default {window}) is the router working window",
            f"deliberately half of the served context of {served} tokens",
            "room for the reply and for estimate error",
            "It is a setting of the router, not a property of the model",
            f"not the {defaults.local_prompt_budget_tokens} of `A3_LOCAL_PROMPT_BUDGET_TOKENS`",
            f"logged as {code(policy.RULE_PRIVACY_EXCEEDS_LOCAL_WINDOW)}",
            "ADR 0034 items D3 and D4",
        ):
            with self.subTest(phrase):
                self.assertIn(phrase, text)
        # The 32768 is never presented as the context window of the model.
        for wrong in ("local context window", "model's window", "model's context window",
                      "is still sent to the local model", "open owner item D3"):  # fmt: skip
            with self.subTest(wrong):
                self.assertNotIn(wrong, text)
        rows = {row[0].strip("`"): row[2] for row in table_rows("router-settings")}
        self.assertIn("router working window", rows["A3_LOCAL_CONTEXT_TOKENS"])
        self.assertIn(f"half of the served {served}", rows["A3_LOCAL_CONTEXT_TOKENS"])

    def test_the_window_case_names_the_call_that_decides_the_turn(self) -> None:
        """The size is read by the deciding call, which is a later call after a lost route."""
        cases = dict(policy.PRIVATE_TEXT_CLOUD_CASES)
        case = cases["private_turn_exceeds_local_window"]
        self.assertIn("on the call that decides the turn", case)
        self.assertIn("normally the first call of the turn", case)
        self.assertIn("a later call when the route of the turn is no longer remembered", case)
        self.assertIn("a turn that began on the local model can then move to the cloud", case)
        self.assertNotIn("on its first call", case)
        defaults = config.load_settings({})
        text = flat(readme_text())
        for phrase in (
            "The size is read on the call that decides the turn",
            "stays on the local model while the route of the turn is remembered",
            f"`A3_TURN_PIN_TTL_SECONDS` (default {defaults.turn_pin_ttl_seconds:g} s",
            f"`A3_TURN_PIN_MAX_ENTRIES` (default {defaults.turn_pin_max_entries})",
            "not kept across a restart of the proxy",
            "is decided again with the size it has then",
            "under a new `requestId`",
            "has not been decided by the owner",
        ):
            with self.subTest(phrase):
                self.assertIn(phrase, text)
        for wrong in (
            "The size is read once, on the first call of a turn",
            "above the working window on its first call",
        ):
            with self.subTest(wrong):
                self.assertNotIn(wrong, text)

    def test_readme_states_that_a_silent_cloud_leaves_no_time_for_local_on_a_marked_turn(
        self,
    ) -> None:
        """A marked turn is exempt from the first-attempt limit, also when the cloud is first."""
        defaults = config.load_settings({})
        deadline = defaults.total_deadline_seconds
        first_byte = defaults.cloud_first_byte_timeout_seconds
        # The numbers of the README sentence, from the defaults.
        self.assertEqual((deadline, first_byte), (95.0, 60.0))
        self.assertGreater(defaults.stream_idle_timeout_seconds, deadline)
        text = flat(readme_text())
        for phrase in (
            "or its call fails with an error",
            "A cloud call that is accepted and then does not answer is different",
            "also when that first attempt is the cloud",
            f"a non-streamed call waits for the cloud until the {deadline:g} s deadline and "
            "the local model is not tried",
            f"a streamed call gives up on the cloud after {first_byte:g} s "
            "(`A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS`)",
            f"leaves {deadline - first_byte:g} s for the local model",
            "An unmarked `long_context` turn of the same size",
            "has not been decided by the owner (ADR 0034 item D10",
        ):
            with self.subTest(phrase):
                self.assertIn(phrase, text)
        self.assertNotIn("or its call fails, the proxy tries the local model", text)

    def test_the_new_reason_is_a_rule_row_before_the_other_privacy_rows(self) -> None:
        rules = [row[1].strip("`") for row in table_rows("routing-rule-table")]
        self.assertEqual(
            rules[1:4],
            [
                policy.RULE_PRIVACY_EXCEEDS_LOCAL_WINDOW,
                policy.RULE_PRIVACY,
                policy.RULE_PRIVACY_LOCAL_UNAVAILABLE,
            ],
        )
        self.assertEqual(table_rows("routing-rule-table")[1][3], "cloud")

    def test_readme_makes_no_absolute_privacy_claim(self) -> None:
        text = flat(readme_text()).lower()
        for claim in ("never leaves the laptop", "never reaches the cloud", "always stays local"):
            self.assertNotIn(claim, text)


class SimpleLocalNoToolsDocTest(unittest.TestCase):
    """ADR 0034 item T4 option A parts (2) and (3): the README states both."""

    def test_readme_sentence_equals_the_policy_constant(self) -> None:
        self.assertEqual(
            flat(block("simple-local-no-tools")), policy.SIMPLE_LOCAL_NO_TOOLS_SENTENCE
        )
        sentence = policy.SIMPLE_LOCAL_NO_TOOLS_SENTENCE
        self.assertIn(policy.RULE_SIMPLE, sentence)
        self.assertIn("cannot call a tool", sentence)

    def test_readme_states_the_trade_off_and_its_limits(self) -> None:
        text = flat(readme_text())
        for claim in (
            "Trade-off: a `simple_task` turn answered by the local model cannot call a tool",
            "`function_call` or `function_call_output`",
            "with the tool list attached were not measured again",
        ):
            self.assertIn(claim, text)

    def test_warm_up_step_is_one_local_request_with_the_default_model(self) -> None:
        commands = [shlex.split(line) for line in block("laptop-warm-up").splitlines()[1:-1]]
        self.assertEqual(len(commands), 1)
        (command,) = commands
        defaults = config.load_settings({})
        self.assertEqual(command[:2], ["curl", "-sS"])
        self.assertIn(config.DEFAULTS["A3_LOCAL_BASE_URL"] + "/v1/responses", command)
        self.assertTrue(config.DEFAULTS["A3_LOCAL_BASE_URL"].startswith("http://127.0.0.1:"))
        body = json.loads(command[command.index("-d") + 1])
        self.assertEqual(body["model"], defaults.local_model)
        self.assertIsInstance(body["input"], str)
        self.assertNotIn("tools", body)
        text = flat(readme_text())
        self.assertIn("after the laptop starts and before a recording", text)


class CommandsDocTest(unittest.TestCase):
    """T-ROUTE-08: the README gives the exact on, off and run commands."""

    def commands(self) -> list[list[str]]:
        fenced = re.findall(r"```sh\n(.*?)```", readme_text(), re.S)
        return [shlex.split(line) for part in fenced for line in part.splitlines() if line.strip()]

    def test_run_command_starts_the_module_that_exists(self) -> None:
        self.assertIn(["PYTHONPATH=src", "python3", "-m", "a3_router"], self.commands())
        package = README.parent / "src" / "a3_router"
        self.assertTrue((package / "__main__.py").is_file())

    def router_posts(self) -> list[list[str]]:
        """The documented POST commands addressed to the router.

        The README also documents a POST to the run-now operator endpoint, which
        listens on another port and is checked by ``tests/test_run_now_endpoint.py``.
        """
        base = f"http://{config.DEFAULTS['A3_ROUTER_HOST']}:{config.DEFAULTS['A3_ROUTER_PORT']}/"
        return [
            c
            for c in self.commands()
            if c[0] == "curl" and "-X" in c and any(word.startswith(base) for word in c)
        ]

    def test_switch_commands_use_the_default_address_and_the_admin_paths(self) -> None:
        base = f"http://{config.DEFAULTS['A3_ROUTER_HOST']}:{config.DEFAULTS['A3_ROUTER_PORT']}"
        curls = [c for c in self.commands() if c[0] == "curl"]
        posts = self.router_posts()
        self.assertEqual(len(posts), 2)
        for command in posts:
            self.assertEqual(command[command.index("-X") + 1], "POST")
            self.assertIn(base + server.ADMIN_SIMULATE_PATH, command)
        bodies = [json.loads(c[c.index("-d") + 1]) for c in posts]
        self.assertEqual(bodies, [{"on": True}, {"on": False}])
        self.assertIn(["curl", "-sS", base + server.ADMIN_STATE_PATH], curls)
        self.assertIn(["curl", "-sS", base + server.HEALTH_PATH], curls)

    def test_documented_switch_bodies_switch_a_running_router(self) -> None:
        cloud = FakeBackend("cloud-served-model")
        local = FakeBackend("gemma-test:e2b")
        router = RouterHarness(cloud, local)
        for closer in (router.close, cloud.stop, local.stop):
            self.addCleanup(closer)
        posts = self.router_posts()
        on, off = (c[c.index("-d") + 1].encode("ascii") for c in posts)
        headers = {"Content-Type": "application/json"}
        self.assertEqual(
            router.request("POST", server.ADMIN_SIMULATE_PATH, on, headers).status, 200
        )
        result = router.post(ask(REASONING))
        self.assertEqual((result.target, result.rule), ("local", "rate_limit_simulated"))
        self.assertEqual(len(cloud.requests), 0)
        self.assertEqual(
            router.request("POST", server.ADMIN_SIMULATE_PATH, off, headers).status, 200
        )
        result = router.post(ask(REASONING))
        self.assertEqual((result.target, result.rule), ("cloud", "reasoning_heavy"))
        changes = [r["on"] for r in router.logs("state_change") if r["event"] == "simulate_429"]
        self.assertEqual(changes, [True, False])

    def test_flag_file_commands_match_the_setting(self) -> None:
        commands = self.commands()
        starts = [c for c in commands if c[0].startswith("A3_SIMULATE_429_FLAG_FILE=")]
        self.assertEqual(len(starts), 1)
        path = starts[0][0].partition("=")[2]
        self.assertEqual(starts[0][1:], ["PYTHONPATH=src", "python3", "-m", "a3_router"])
        self.assertIn(["touch", path], commands)
        self.assertIn(["rm", path], commands)
        self.assertIn("A3_SIMULATE_429=1", readme_text())


class LogLinesDocTest(unittest.TestCase):
    """ADR 0034 item D1: the README log description equals what the router writes."""

    def test_tool_call_types_are_the_scanner_list(self) -> None:
        listed = [word.strip("`") for word in block("router-client-tool-call-types").split(", ")]
        self.assertEqual(listed, sorted(upstreams.CLIENT_TOOL_CALL_TYPES))
        self.assertNotIn("web_search_call", upstreams.CLIENT_TOOL_CALL_TYPES)

    def test_flush_names_and_the_idle_limit_are_the_code_values(self) -> None:
        defaults = config.load_settings({})
        text = flat(readme_text())
        idle = f"{defaults.turn_idle_flush_seconds:g}"
        self.assertIn(f"for `A3_TURN_IDLE_FLUSH_SECONDS` (default {idle})", text)
        self.assertIn(f"`errorKind` `{service.FLUSH_IDLE}`", text)
        self.assertIn(f"`errorKind` `{service.FLUSH_STOPPING}`", text)
        self.assertIn(f"idle limit plus {service.FLUSH_INTERVAL_MAX_SECONDS:g} s", text)
        self.assertLessEqual(RouterService(defaults).flush_interval_seconds(), 5.0)
        self.assertIn("counts it as `calls_after_turn_closed`", text)
        self.assertNotIn("open owner items D1 and D2", text)

    def test_a_tool_loop_writes_the_lines_the_readme_lists(self) -> None:
        text = flat(readme_text())
        for sentence in (
            "1 `route_decision` line, when the first call of the turn arrives.",
            "1 `model_call` line per upstream call, failed attempts included.",
            "Exactly 1 `route_result` line.",
            "that line has `turnFinal` true",
            "its line has target `held` and `succeeded` false",
            "a `route_result` line with `turnFinal` false, `succeeded` false",
        ):
            self.assertIn(sentence, text)

    def test_the_stated_limits_of_the_one_result_rule_are_in_the_readme(self) -> None:
        """Repair of ADR 0034 item D1: the cases with 2 lines for one user turn are stated."""
        text = flat(readme_text())
        for sentence in (
            "a cloud HTTP 401 on the first call of a turn, a cloud HTTP 401 on a later "
            "call that the caller did not repeat",
            "One user request then shows 2 `requestId` values and 2 `route_result` lines",
            "one user turn shows 2 `route_result` lines with `turnFinal` true under 2 "
            "`requestId` values",
            "A call with the same input as the first call falls under the first limit above",
            f"its line has `errorKind` `{service.ERROR_INTERNAL}`",
            'only when its body says `"status": "completed"`',
            "a turn registered during the stop is closed with `router_stopping` right away",
        ):
            self.assertIn(sentence, text)
        self.assertNotIn("that the caller did not follow with another call", text)
        self.assertNotIn("it does not end the turn in the log", text)
        cloud, local = FakeBackend(CLOUD_SERVED), FakeBackend(LOCAL_SERVED)
        self.addCleanup(cloud.stop)
        self.addCleanup(local.stop)
        router = RouterHarness(cloud, local)
        self.addCleanup(router.close)
        cloud.script += ["tool", "status:500"]
        local.script.append("tool")
        items = [user_item(REASONING)]
        for index in range(3):
            if index:
                items += tool_round(f"call_{index}", "{}", "data")
            router.post(main_request(list(items)))
        kinds = [str(r["kind"]) for r in router.turn_logs()]
        self.assertEqual(kinds, ["route_decision"] + ["model_call"] * 4 + ["route_result"])
        self.assertEqual(len({r["requestId"] for r in router.turn_logs()}), 1)
        calls = router.logs("model_call")
        self.assertEqual([c["callIndex"] for c in calls], [1, 2, 2, 3])
        for name in ("pinned", "stream", "attempt"):
            self.assertTrue(all(name in c for c in calls))
        self.assertEqual([c.get("failover") for c in calls], [False, None, True, False])
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["turnFinal"], outcome["callIndex"]), (True, 3))
        self.assertEqual((outcome["target"], outcome["failover"]), ("local", True))
        self.assertGreaterEqual(int(str(outcome["latencyMs"])), int(str(calls[-1]["latencyMs"])))


class SettingsDocTest(unittest.TestCase):
    def test_settings_table_lists_every_variable_with_its_default(self) -> None:
        rows = table_rows("router-settings")
        listed = [(row[0].strip("`"), row[1]) for row in rows]
        expected = [(name, code(value) if value else "(empty)")
                    for name, value in config.DEFAULTS.items()]  # fmt: skip
        self.assertEqual(listed, expected)

    def test_cloud_model_ids_are_deployment_configuration_not_code_defaults(self) -> None:
        for name in ("A3_CLOUD_GENERAL_MODEL", "A3_CLOUD_REASONING_MODEL"):
            self.assertEqual(config.DEFAULTS[name], "")
            self.assertRegex(readme_text(), rf"`{name}=[A-Za-z0-9.-]+`")
        self.assertIn("Deployment configuration, not code defaults", readme_text())

    def test_socks_value_is_stated_as_deployment_configuration(self) -> None:
        self.assertEqual(config.DEFAULTS["A3_LOCAL_SOCKS5"], "")
        self.assertIn("`A3_LOCAL_SOCKS5=socks5h://127.0.0.1:1055`", readme_text())

    def test_numbers_in_the_prose_equal_the_defaults(self) -> None:
        defaults = config.load_settings({})
        text = flat(readme_text())
        deadline = f"{defaults.total_deadline_seconds:g}"
        limit = f"{config.MAX_TOTAL_DEADLINE_SECONDS:g}"
        self.assertIn(f"(default {deadline}, never above {limit})", text)
        self.assertIn(f"every {defaults.probe_interval_seconds:g} s", text)
        timeout = defaults.probe_timeout_seconds
        self.assertIn(
            f"One probe has {timeout:g} s in all (the setting allows at most "
            f"{config.MAX_PROBE_TIMEOUT_SECONDS:g})",
            text,
        )
        self.assertIn(f"after {defaults.probe_failure_threshold} consecutive failed probes", text)
        retry = defaults.probe_retry_seconds
        self.assertIn(f"runs {retry:g} s after the first failure", text)
        # The window the confirmation rides out, from the same defaults.
        self.assertIn(
            f"which is {retry:g} s after a probe that failed fast and {timeout + retry:g} s "
            f"to {2 * timeout + retry:g} s after the start of a probe that timed out",
            text,
        )
        self.assertEqual((defaults.probe_interval_seconds, timeout, retry), (20.0, 5.0, 3.0))
        self.assertIn("ADR 0034", text)
        fast = defaults.probe_interval_seconds + defaults.probe_retry_seconds
        slow = fast + defaults.probe_failure_threshold * timeout
        self.assertIn(f"{fast:g} s when the probes fail fast", text)
        self.assertIn(f"{slow:g} s when both probes run into the {timeout:g} s timeout", text)
        # The README may call the default numbers inside the bound only while they are.
        self.assertIn("inside the 35 s bound of T-ROUTE-19", text)
        self.assertLessEqual(slow, 35.0)

    def test_first_attempt_limit_is_described_with_its_default(self) -> None:
        defaults = config.load_settings({})
        text = flat(readme_text())
        limit = f"{defaults.first_attempt_max_seconds:g}"
        self.assertIn(f"`A3_FIRST_ATTEMPT_MAX_SECONDS` (default {limit})", text)
        self.assertIn("A turn with a privacy marker keeps the whole deadline", text)
        left = defaults.total_deadline_seconds - defaults.first_attempt_max_seconds
        self.assertIn(f"leaves {left:g} s for the other backend", text)
        # A cut by the limit is not a failure of the local model.
        self.assertIn("does not report local unavailable", text)
        self.assertNotIn(
            "the moment at which private text may leave for the cloud is unchanged", text
        )
        self.assertNotIn("a first local attempt ended this way reports local unavailable", text)
        # A non-streamed reply must be complete inside the limit, on either backend.
        self.assertIn(f"must be complete within those {limit} s", text)
        self.assertIn("and no lower limit is set", text)

    def test_helper_limit_is_described_with_its_defaults(self) -> None:
        """ADR 0034 item D5: the two settings, what the limit does and what it does not."""
        defaults = config.load_settings({})
        text = flat(readme_text())
        tokens = defaults.helper_small_prompt_tokens
        seconds = f"{defaults.helper_small_limit_seconds:g}"
        self.assertEqual((tokens, seconds), (2000, "9"))
        for phrase in (
            f"below `A3_HELPER_SMALL_PROMPT_TOKENS` (default {tokens}) is a small helper call",
            f"must start within `A3_HELPER_SMALL_LIMIT_SECONDS` (default {seconds})",
            "no further backend is asked and the caller gets the synthetic",
            "keeps the total deadline and the first-attempt limit",
            "The limit adds no path to the cloud",
            "does not report local unavailable",
            f"a streamed helper call can return later than {seconds} s",
            f"The numbers {tokens} and {seconds} are proposals accepted by the owner",
            "item D5",
            "7.03 s and 5.88 s",
            "34.39 s and 10.33 s",
            f"leaves {defaults.helper_small_limit_seconds - 7.03:.2f} s of the {seconds} s",
            "a disclosed re-decision, not a pass",
        ):
            with self.subTest(phrase):
                self.assertIn(phrase, text)
        self.assertNotIn("have no time limit of their own. With local", text)
        self.assertNotIn("need the owner. - The proxy sends no keep-alive", text)

    def test_source_labels_in_the_readme_are_the_ones_the_code_writes(self) -> None:
        text = flat(readme_text())
        for prefix, label in classify.SOURCE_SESSION_PREFIXES:
            self.assertRegex(text, re.escape(code(prefix)) + " (is logged )?as " + code(label))
        for label in (classify.SOURCE_AUXILIARY, classify.SOURCE_UNKNOWN):
            self.assertIn(code(label), text)
        # The prefix rule alone never gives "cron" or "cli": the combined label is honest
        # about what the prefix shows. A line reads "cron" only after a plugin report
        # (tests/router/test_sources.py), and the README says which step gave the label.
        labels = {label for _, label in classify.SOURCE_SESSION_PREFIXES}
        self.assertNotIn("cron", labels)
        self.assertNotIn("cli", labels)
        self.assertIn("so the prefix alone gives a combined label", text)
        self.assertIn(
            "the assistant plugin reported the platform of this session",
            flat(block("source-label-steps")),
        )

    def test_source_label_steps_are_the_values_the_code_logs(self) -> None:
        steps = [item.split(":", 1)[0].strip("`") for item in list_items("source-label-steps")]
        expected = [classify.SOURCE_BY_PLUGIN, classify.SOURCE_BY_PREFIX,
                    classify.SOURCE_BY_SHAPE, classify.SOURCE_BY_NONE]  # fmt: skip
        self.assertEqual(steps, expected)
        self.assertIn("sourceBy", logs.DECISION_FIELDS)
        self.assertIn("helperTask", logs.DECISION_FIELDS)

    def test_source_endpoint_text_states_the_limits_of_the_code(self) -> None:
        text = flat(block("source-report-endpoint"))
        defaults = config.load_settings({})
        self.assertIn(f"`POST {sources.SOURCE_REPORT_PATH}`", flat(readme_text()))
        self.assertIn(f"A body above {sources.MAX_REPORT_BYTES} bytes gets HTTP 413", text)
        self.assertIn(
            f"`A3_SOURCE_TABLE_TTL_SECONDS` (default {defaults.source_table_ttl_seconds:g} s",
            text,
        )
        self.assertIn(
            f"`A3_SOURCE_TABLE_MAX_ENTRIES` (default {defaults.source_table_max_entries})", text
        )
        self.assertIn(
            f"waits at most {sources.HELPER_REPORT_TTL_SECONDS:g} s, "
            f"among at most {sources.HELPER_MAX_PENDING}",
            text,
        )
        self.assertIn("at most 32 characters", text)
        self.assertIsNotNone(sources._PLATFORM_RE.fullmatch("a" * 32))
        self.assertIsNone(sources._PLATFORM_RE.fullmatch("a" * 33))
        for label in sorted(sources.RESERVED_LABELS):
            self.assertIn(code(label), text)

    def test_a_refused_and_an_accepted_report_answer_as_the_readme_says(self) -> None:
        cloud, local = FakeBackend(CLOUD_SERVED), FakeBackend(LOCAL_SERVED)
        router = RouterHarness(cloud, local)
        self.addCleanup(cloud.stop)
        self.addCleanup(local.stop)
        self.addCleanup(router.close)
        path, json_type = sources.SOURCE_REPORT_PATH, {"Content-Type": "application/json"}
        report = b'{"kind": "session", "session_id": "local-readme", "platform": "cron"}'
        self.assertEqual(router.request("POST", path, report, json_type).status, 200)
        forwarded = dict(json_type, Forwarded="for=127.0.0.1")
        self.assertEqual(router.request("POST", path, report, forwarded).status, 403)
        self.assertEqual(router.request("POST", path, b"{}", json_type).status, 400)
        big = b" " * (sources.MAX_REPORT_BYTES + 1)
        self.assertEqual(router.request("POST", path, big, json_type).status, 413)
        from_a_page = dict(json_type, Origin="http://page.example")
        self.assertEqual(router.request("POST", path, report, from_a_page).status, 403)
        self.assertEqual(router.request("POST", path, report, {}).status, 415)
        text = flat(block("source-report-endpoint"))
        self.assertIn("carries an `Origin` header gets HTTP 403", text)
        self.assertIn("is not `application/json` gets HTTP 415", text)
        self.assertEqual(
            router.get("/admin/state").json["sourceTable"], {"sessions": 1, "helperPending": 0}
        )

    def test_plugin_text_states_the_values_of_the_plugin_code(self) -> None:
        text = flat(block("source-report-plugin"))
        example = f"http://{config.DEFAULTS['A3_ROUTER_HOST']}:{config.DEFAULTS['A3_ROUTER_PORT']}"
        example += sources.SOURCE_REPORT_PATH
        self.assertIn(f"`{source_report.ENV_URL}` is the address", text)
        self.assertIn(f"for example `{example}`", text)
        self.assertIsNotNone(source_report.parse_address(example))
        self.assertEqual(source_report.DOCUMENTED_PATH, sources.SOURCE_REPORT_PATH)
        self.assertIn(
            f"`{source_report.ENV_TIMEOUT}` (default {source_report.DEFAULT_TIMEOUT_SECONDS:g}, "
            f"kept between {source_report.MIN_TIMEOUT_SECONDS:g} and "
            f"{source_report.MAX_TIMEOUT_SECONDS:g})",
            text,
        )
        self.assertIn(
            f"no report is tried for {source_report.PAUSE_AFTER_TIMEOUT_SECONDS:g} s", text
        )
        self.assertIn("connecting, sending and waiting for the reply head", text)
        self.assertIn("The reply body is not read", text)
        self.assertIn("is connected to only where it resolves to a loopback address", text)
        whole = flat(readme_text())
        for hook in (source_report.HOOK_PRE_API_REQUEST, source_report.HOOK_PRE_AUXILIARY_CALL):
            self.assertIn(code(hook), whole)

    def test_the_readme_does_not_claim_the_live_source_check(self) -> None:
        text = flat(readme_text())
        self.assertIn("No real Hermes session has run with the hooks registered", text)
        self.assertIn("needs that live run and the Telegram bot; it is not met", text)
        self.assertIn("The proxy does not read it", text)
        router_source = "".join(
            path.read_text(encoding="ascii")
            for path in sorted(Path(sources.__file__).parent.glob("*.py"))
        )
        self.assertNotIn("Platform:", router_source)


if __name__ == "__main__":
    unittest.main()
