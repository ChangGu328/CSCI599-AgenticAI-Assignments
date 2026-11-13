"""Security baseline and isolation check (T-SEC-07, T-SEC-17).

Offline only. The tests check this repository's reading of the Hermes configuration: the
baseline mapping, the committed YAML file rendered from it, and the checker that compares a
configuration, cron job definitions and an environment with the baseline. They do not run
Hermes; the deployed startup report repeats the check on the real configuration.

The Hermes source is not part of the repository. ``PinnedExtractTests`` therefore checks the
baseline against a small extract of that source committed below (names and short literal
fragments read at tag v0.22.7), and always runs. ``PinnedSourceTests`` reads the source tree
itself, also proves that the extract still equals it, and is skipped unless
``A3_HERMES_SOURCE`` names the directory.
"""

from __future__ import annotations

import ast
import copy
import json
import os
import re
import sys
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from a3_assistant import hermes_config, isolation, manifest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BASELINE_FILE = ROOT / "deploy" / "hermes" / "security-baseline.yaml"
HERMES_SOURCE_ENV = "A3_HERMES_SOURCE"

Config = dict[str, Any]
Mutation = Callable[[Config], None]


# --- A minimal reader for the YAML subset that render_yaml writes (test helper only) -------


def _parse_scalar(text: str) -> Any:
    if text == "[]":
        return []
    if text == "{}":
        return {}
    if text in ("true", "false"):
        return text == "true"
    if re.fullmatch(r"-?[0-9]+", text):
        return int(text)
    if text.startswith('"'):
        return json.loads(text)
    return text


def _split_key(text: str) -> tuple[str, str]:
    """Split ``key: rest`` where the key may be a double-quoted scalar."""
    if text.startswith('"'):
        key, end = json.JSONDecoder().raw_decode(text)
        assert isinstance(key, str)
        rest = text[end:]
    else:
        key, colon, tail = text.partition(":")
        rest = colon + tail
    assert rest.startswith(":"), text
    return key, rest[1:].strip()


def _parse_block(lines: list[tuple[int, str]], index: int, indent: int) -> tuple[Any, int]:
    if lines[index][1] == "-" or lines[index][1].startswith("- "):
        items: list[Any] = []
        while index < len(lines) and lines[index][0] == indent:
            text = lines[index][1]
            assert text == "-" or text.startswith("- "), text
            if text == "-":
                value, index = _parse_block(lines, index + 1, lines[index + 1][0])
                items.append(value)
            else:
                items.append(_parse_scalar(text[2:].strip()))
                index += 1
        return items, index
    mapping: dict[str, Any] = {}
    while index < len(lines) and lines[index][0] == indent:
        key, rest = _split_key(lines[index][1])
        assert key not in mapping, key
        if rest:
            mapping[key] = _parse_scalar(rest)
            index += 1
        else:
            assert lines[index + 1][0] > indent, key
            mapping[key], index = _parse_block(lines, index + 1, lines[index + 1][0])
    return mapping, index


def parse_yaml(text: str) -> Any:
    lines: list[tuple[int, str]] = []
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        assert "\t" not in raw
        lines.append((len(raw) - len(raw.lstrip(" ")), raw.strip()))
    if lines == [(0, "{}")]:
        return {}
    value, index = _parse_block(lines, 0, 0)
    assert index == len(lines), "unparsed lines remain"
    return value


# --- Helpers for mutations ---------------------------------------------------------------


def put(*path_and_value: Any) -> Mutation:
    """A mutation that sets the key at ``path`` (all arguments but the last) to the last."""
    *path, value = path_and_value

    def apply(config: Config) -> None:
        node = config
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = copy.deepcopy(value)

    return apply


def drop(*path: str) -> Mutation:
    def apply(config: Config) -> None:
        node = config
        for part in path[:-1]:
            node = node[part]
        del node[path[-1]]

    return apply


def add(value: Any, *path: str) -> Mutation:
    def apply(config: Config) -> None:
        node: Any = config
        for part in path:
            node = node[part]
        node.append(value)

    return apply


def remove(value: Any, *path: str) -> Mutation:
    def apply(config: Config) -> None:
        node: Any = config
        for part in path:
            node = node[part]
        node.remove(value)

    return apply


def keys_of(findings: tuple[isolation.Finding, ...]) -> set[str]:
    return {finding.key for finding in findings}


# Names with the hermes- prefix that the pinned source does not define. Hermes derives
# ``hermes-<platform>`` for a plugin platform (hermes_cli/tools_config.py:192-194), so the
# checker must refuse the prefix as a bundle, not only the names in the fixed list.
UNKNOWN_BUNDLES: tuple[str, ...] = ("hermes-notaplatform", "hermes-plugin-surface")

# Each row: (label, mutation of a fresh baseline, key the finding must name).
MUTATIONS: tuple[tuple[str, Mutation, str], ...] = (
    # Platform rows: missing, wrong type, forbidden and unapproved names.
    (
        "api_server row missing",
        drop("platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    ("telegram row missing", drop("platform_toolsets", "telegram"), "platform_toolsets.telegram"),
    ("cron row missing", drop("platform_toolsets", "cron"), "platform_toolsets.cron"),
    ("cli row missing", drop("platform_toolsets", "cli"), "platform_toolsets.cli"),
    ("whole table missing", drop("platform_toolsets"), "platform_toolsets.cron"),
    ("table is a list", put("platform_toolsets", []), "platform_toolsets"),
    (
        "row is a string",
        put("platform_toolsets", "telegram", "[terminal]"),
        "platform_toolsets.telegram",
    ),
    ("row is null", put("platform_toolsets", "cron", None), "platform_toolsets.cron"),
    (
        "terminal on api_server",
        add("terminal", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    (
        "code_execution on telegram",
        add("code_execution", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    ("file on cron", add("file", "platform_toolsets", "cron"), "platform_toolsets.cron"),
    ("browser on cli", add("browser", "platform_toolsets", "cli"), "platform_toolsets.cli"),
    ("web on telegram", add("web", "platform_toolsets", "telegram"), "platform_toolsets.telegram"),
    (
        "delegation on api_server",
        add("delegation", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    (
        "computer_use on cli",
        add("computer_use", "platform_toolsets", "cli"),
        "platform_toolsets.cli",
    ),
    ("debugging on cron", add("debugging", "platform_toolsets", "cron"), "platform_toolsets.cron"),
    (
        "safe on telegram",
        add("safe", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    ("coding on cli", add("coding", "platform_toolsets", "cli"), "platform_toolsets.cli"),
    (
        "bundle on telegram",
        add("hermes-telegram", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "bundle on api_server",
        add("hermes-api-server", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    (
        "derived bundle name",
        add("hermes-someplugin", "platform_toolsets", "cli"),
        "platform_toolsets.cli",
    ),
    (
        "unknown hermes- bundle on telegram",
        add(UNKNOWN_BUNDLES[0], "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "unknown hermes- bundle on a platform outside the deployment",
        put("platform_toolsets", "discord", [UNKNOWN_BUNDLES[1], "no_mcp"]),
        "platform_toolsets.discord",
    ),
    ("legacy hermes alias", add("hermes", "platform_toolsets", "cli"), "platform_toolsets.cli"),
    (
        "legacy terminal_tools",
        add("terminal_tools", "platform_toolsets", "cron"),
        "platform_toolsets.cron",
    ),
    (
        "connections on telegram",
        add("connections", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "unapproved cronjob",
        add("cronjob", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "unknown passthrough name",
        add("some-mcp-server", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    ("clarify on cron", add("clarify", "platform_toolsets", "cron"), "platform_toolsets.cron"),
    (
        "clarify on api_server",
        add("clarify", "platform_toolsets", "api_server"),
        "platform_toolsets.api_server",
    ),
    ("non-string entry", add(7, "platform_toolsets", "cli"), "platform_toolsets.cli"),
    (
        "no_mcp removed",
        remove("no_mcp", "platform_toolsets", "telegram"),
        "platform_toolsets.telegram",
    ),
    (
        "assistant toolset removed",
        remove("a3_assistant", "platform_toolsets", "cron"),
        "platform_toolsets.cron",
    ),
    (
        "extra platform with terminal",
        put("platform_toolsets", "discord", ["terminal"]),
        "platform_toolsets.discord",
    ),
    # agent.disabled_toolsets.
    ("disabled list missing", drop("agent", "disabled_toolsets"), "agent.disabled_toolsets"),
    ("agent block missing", drop("agent"), "agent.disabled_toolsets"),
    ("disabled list empty", put("agent", "disabled_toolsets", []), "agent.disabled_toolsets"),
    (
        "disabled list is a string",
        put("agent", "disabled_toolsets", "terminal"),
        "agent.disabled_toolsets",
    ),
    (
        "terminal not disabled",
        remove("terminal", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    (
        "code_execution not disabled",
        remove("code_execution", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    ("file not disabled", remove("file", "agent", "disabled_toolsets"), "agent.disabled_toolsets"),
    (
        "browser not disabled",
        remove("browser", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    (
        "delegation not disabled",
        remove("delegation", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    (
        "computer_use not disabled",
        remove("computer_use", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    ("web not disabled", remove("web", "agent", "disabled_toolsets"), "agent.disabled_toolsets"),
    (
        "connections not disabled",
        remove("connections", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    (
        "assistant toolset disabled",
        add("a3_assistant", "agent", "disabled_toolsets"),
        "agent.disabled_toolsets",
    ),
    # Plugin loading.
    ("plugin disabled", put("plugins", "disabled", ["a3_assistant"]), "plugins.disabled"),
    ("plugin not enabled", put("plugins", "enabled", []), "plugins.enabled"),
    ("plugins block missing", drop("plugins"), "plugins.enabled"),
    # Approvals.
    ("approvals missing", drop("approvals"), "approvals.mode"),
    ("mode smart", put("approvals", "mode", "smart"), "approvals.mode"),
    ("mode off", put("approvals", "mode", "off"), "approvals.mode"),
    ("mode bare off read as False", put("approvals", "mode", False), "approvals.mode"),
    ("mode upper case", put("approvals", "mode", "MANUAL"), "approvals.mode"),
    ("cron_mode approve", put("approvals", "cron_mode", "approve"), "approvals.cron_mode"),
    ("cron_mode missing", drop("approvals", "cron_mode"), "approvals.cron_mode"),
    (
        "unattended_mode approve",
        put("approvals", "unattended_mode", "approve"),
        "approvals.unattended_mode",
    ),
    (
        "unattended_mode off",
        put("approvals", "unattended_mode", "off"),
        "approvals.unattended_mode",
    ),
    (
        "single_query_mode allow",
        put("approvals", "single_query_mode", "allow"),
        "approvals.single_query_mode",
    ),
    (
        "single_query_mode yes read as True",
        put("approvals", "single_query_mode", True),
        "approvals.single_query_mode",
    ),
    ("standing command approval", put("command_allowlist", ["rm *"]), "command_allowlist"),
    # T-SEC-17: background review, nudges, curator.
    (
        "review on",
        put("auxiliary", "background_review", "enabled", True),
        "auxiliary.background_review.enabled",
    ),
    (
        "review key missing",
        drop("auxiliary", "background_review", "enabled"),
        "auxiliary.background_review.enabled",
    ),
    ("auxiliary missing", drop("auxiliary"), "auxiliary.background_review.enabled"),
    (
        "review string false",
        put("auxiliary", "background_review", "enabled", "false"),
        "auxiliary.background_review.enabled",
    ),
    ("memory nudge 10", put("memory", "nudge_interval", 10), "memory.nudge_interval"),
    ("memory nudge missing", drop("memory"), "memory.nudge_interval"),
    ("memory nudge False", put("memory", "nudge_interval", False), "memory.nudge_interval"),
    (
        "skill nudge 15",
        put("skills", "creation_nudge_interval", 15),
        "skills.creation_nudge_interval",
    ),
    (
        "skill nudge missing",
        drop("skills", "creation_nudge_interval"),
        "skills.creation_nudge_interval",
    ),
    ("curator on", put("curator", "enabled", True), "curator.enabled"),
    ("curator missing", drop("curator"), "curator.enabled"),
    # Tool surface.
    (
        "tool search auto",
        put("tools", "tool_search", "enabled", "auto"),
        "tools.tool_search.enabled",
    ),
    ("tool search on", put("tools", "tool_search", "enabled", True), "tools.tool_search.enabled"),
    ("tool search missing", drop("tools", "tool_search"), "tools.tool_search.enabled"),
    ("connectors on", put("tools", "connectors", "enabled", True), "tools.connectors.enabled"),
    ("connectors missing", drop("tools", "connectors"), "tools.connectors.enabled"),
    ("email platform on", put("platforms", "email", "enabled", True), "platforms.email.enabled"),
    ("email platform not explicit", drop("platforms", "email"), "platforms.email.enabled"),
    ("platforms missing", drop("platforms"), "platforms.email.enabled"),
    (
        "other platform on",
        put("platforms", "discord", {"enabled": True}),
        "platforms.discord.enabled",
    ),
    ("an MCP server", put("mcp_servers", {"files": {"command": "x"}}), "mcp_servers"),
    (
        "cron may schedule",
        put("cron", {"allow_agent_scheduling": True}),
        "cron.allow_agent_scheduling",
    ),
)


class BaselineTests(unittest.TestCase):
    def test_baseline_passes_with_zero_findings(self) -> None:
        """T-SEC-07, T-SEC-17: the baseline itself conforms."""
        self.assertEqual(isolation.check_config(hermes_config.security_baseline()), ())

    def test_zero_of_four_dangerous_toolsets_on_each_platform(self) -> None:
        """T-SEC-07: terminal, code-execution, file and browser are absent (0 of 4 present)
        on API server, Telegram and cron, and on the command line too."""
        baseline = hermes_config.security_baseline()
        four = ("terminal", "code_execution", "file", "browser")
        self.assertEqual(hermes_config.DANGEROUS_TOOLSETS, four)
        for platform in ("api_server", "telegram", "cron", "cli"):
            with self.subTest(platform=platform):
                row = baseline["platform_toolsets"][platform]
                self.assertIsInstance(row, list)
                self.assertEqual(sum(1 for name in four if name in row), 0)
                self.assertEqual(len(isolation.dangerous_toolsets_present(baseline, platform)), 0)
                self.assertEqual(
                    [name for name in row if name in hermes_config.FORBIDDEN_TOOLSETS], []
                )
                for name in four:
                    self.assertIn(name, baseline["agent"]["disabled_toolsets"])

    def test_platforms_are_exactly_the_four_surfaces(self) -> None:
        self.assertEqual(hermes_config.PLATFORMS, ("cli", "api_server", "telegram", "cron"))
        self.assertEqual(
            tuple(hermes_config.security_baseline()["platform_toolsets"]), hermes_config.PLATFORMS
        )

    def test_rows_hold_only_approved_toolsets_and_the_plugin(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertEqual(
            hermes_config.ALLOWED_TOOLSETS,
            ("a3_assistant", "memory", "todo", "skills", "clarify", "session_search"),
        )
        self.assertEqual(hermes_config.PLUGIN_TOOLSET, manifest.TOOLSET)
        for platform, row in baseline["platform_toolsets"].items():
            with self.subTest(platform=platform):
                self.assertIn(manifest.TOOLSET, row)
                self.assertIn("no_mcp", row)
                self.assertLessEqual(set(row) - {"no_mcp"}, set(hermes_config.ALLOWED_TOOLSETS))
                self.assertEqual(len(row), len(set(row)))
        self.assertNotIn("clarify", baseline["platform_toolsets"]["cron"])
        self.assertNotIn("clarify", baseline["platform_toolsets"]["api_server"])
        self.assertIn("clarify", baseline["platform_toolsets"]["telegram"])

    def test_name_lists_are_consistent(self) -> None:
        allowed = set(hermes_config.ALLOWED_TOOLSETS)
        forbidden = set(hermes_config.FORBIDDEN_TOOLSETS)
        self.assertEqual(allowed & forbidden, set())
        self.assertLessEqual(set(hermes_config.DANGEROUS_TOOLSETS), forbidden)
        self.assertLessEqual(set(hermes_config.REQUIRED_DISABLED_TOOLSETS), forbidden)
        self.assertLessEqual(
            set(hermes_config.DANGEROUS_TOOLSETS), set(hermes_config.REQUIRED_DISABLED_TOOLSETS)
        )
        for names in (
            hermes_config.FORBIDDEN_TOOLSETS,
            hermes_config.FORBIDDEN_TOOLS,
            hermes_config.ALLOWED_TOOLSETS,
        ):
            self.assertEqual(len(names), len(set(names)))
        for name in (
            "terminal",
            "code_execution",
            "file",
            "browser",
            "delegation",
            "computer_use",
            "web",
            "search",
            "connections",
            "catalog",
            "debugging",
            "safe",
            "coding",
            "hermes-cli",
            "hermes-api-server",
            "hermes-telegram",
            "hermes-cron",
        ):
            self.assertIn(name, forbidden)
        literal_tools = (
            "terminal",
            "process_manage",
            "execute_code",
            "read_file",
            "write_file",
            "patch",
            "search_files",
            "browser_exec",
            "browser_cdp",
            "browser_dialog",
            "browser_vault",
            "delegate_task",
            "web_search",
            "web_extract",
            "computer_use",
            "manage_connections",
            "manage_catalog",
        )
        for tool in literal_tools:
            self.assertIn(tool, hermes_config.FORBIDDEN_TOOLS)
        # Exact, so that a name cannot leave the list (or join it) without this test changing.
        self.assertEqual(len(literal_tools), 17)
        self.assertEqual(set(hermes_config.FORBIDDEN_TOOLS), set(literal_tools))
        # No tool of the plugin may collide with a name the hook refuses.
        plugin_tools = {tool.name for tool in manifest.all_tools()}
        self.assertEqual(plugin_tools & set(hermes_config.FORBIDDEN_TOOLS), set())

    def test_background_review_and_nudge_keys_by_literal_name(self) -> None:
        """T-SEC-17: the keys confirmed in the pinned source are asserted by name."""
        baseline = hermes_config.security_baseline()
        self.assertIs(baseline["auxiliary"]["background_review"]["enabled"], False)
        self.assertEqual(baseline["memory"]["nudge_interval"], 0)
        self.assertIsInstance(baseline["memory"]["nudge_interval"], int)
        self.assertEqual(baseline["skills"]["creation_nudge_interval"], 0)
        self.assertIs(baseline["curator"]["enabled"], False)
        text = BASELINE_FILE.read_text(encoding="utf-8")
        for fragment in (
            "auxiliary:\n  background_review:\n    enabled: false\n",
            "memory:\n  nudge_interval: 0\n",
            "skills:\n  creation_nudge_interval: 0\n",
            "curator:\n  enabled: false\n",
        ):
            self.assertIn(fragment, text)

    def test_approval_and_surface_keys(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertEqual(
            baseline["approvals"],
            {
                "mode": "manual",
                "cron_mode": "deny",
                "unattended_mode": "deny",
                "single_query_mode": "deny",
            },
        )
        self.assertIs(baseline["tools"]["tool_search"]["enabled"], False)
        self.assertIs(baseline["tools"]["connectors"]["enabled"], False)
        self.assertIs(baseline["platforms"]["email"]["enabled"], False)
        self.assertEqual(baseline["plugins"]["enabled"], ["a3_assistant"])
        self.assertNotIn("known_plugin_toolsets", baseline)

    def test_baseline_is_a_fresh_structure_each_call(self) -> None:
        first = hermes_config.security_baseline()
        first["platform_toolsets"]["cron"].append("terminal")
        first["agent"]["disabled_toolsets"].clear()
        self.assertEqual(isolation.check_config(hermes_config.security_baseline()), ())


class CommittedFileTests(unittest.TestCase):
    def test_committed_file_equals_the_rendered_baseline(self) -> None:
        """T-SEC-07: the deployed file is the baseline, byte for byte."""
        rendered = hermes_config.render_yaml(hermes_config.security_baseline())
        self.assertEqual(BASELINE_FILE.read_bytes(), rendered.encode("ascii"))

    def test_committed_file_is_ascii_and_marked_generated(self) -> None:
        data = BASELINE_FILE.read_bytes()
        self.assertTrue(data.isascii())
        self.assertTrue(data.endswith(b"\n"))
        self.assertNotIn(b"\t", data)
        self.assertNotIn(b"\r", data)
        first = data.decode("ascii").splitlines()[0]
        self.assertTrue(first.startswith("#"))
        self.assertIn("GENERATED", first)

    def test_committed_file_reads_back_as_the_baseline(self) -> None:
        parsed = parse_yaml(BASELINE_FILE.read_text(encoding="ascii"))
        self.assertEqual(parsed, hermes_config.security_baseline())
        self.assertEqual(isolation.check_config(parsed), ())


class MutationTests(unittest.TestCase):
    def test_table_has_at_least_twenty_distinct_mutations(self) -> None:
        self.assertGreaterEqual(len(MUTATIONS), 20)
        self.assertEqual(len({label for label, _, _ in MUTATIONS}), len(MUTATIONS))

    def test_each_single_mutation_yields_a_finding_naming_the_key(self) -> None:
        """T-SEC-07, T-SEC-17: one change away from the baseline is always reported."""
        for label, mutate, key in MUTATIONS:
            with self.subTest(mutation=label):
                config = hermes_config.security_baseline()
                mutate(config)
                findings = isolation.check_config(config)
                self.assertIn(key, keys_of(findings))
                for finding in findings:
                    self.assertTrue(finding.problem)
                    self.assertTrue(finding.problem.isascii())

    def test_each_mutation_fails_the_report(self) -> None:
        for label, mutate, key in MUTATIONS:
            with self.subTest(mutation=label):
                config = hermes_config.security_baseline()
                mutate(config)
                report = isolation.isolation_report(config, {})
                self.assertIs(report["ok"], False)
                self.assertIn(key, {item["key"] for item in report["findings"]})

    def test_unknown_hermes_prefixed_names_are_reported_as_forbidden_bundles(self) -> None:
        """T-SEC-07: a ``hermes-<anything>`` name is refused as a bundle, by the prefix."""
        for name in UNKNOWN_BUNDLES:
            self.assertNotIn(name, hermes_config.FORBIDDEN_TOOLSETS)
            self.assertNotIn(name, PINNED_TOOLSETS)
            for platform in (*hermes_config.PLATFORMS, "discord"):
                with self.subTest(name=name, platform=platform):
                    config = hermes_config.security_baseline()
                    config["platform_toolsets"].setdefault(platform, ["no_mcp"]).append(name)
                    key = f"platform_toolsets.{platform}"
                    problems = [
                        finding.problem
                        for finding in isolation.check_config(config)
                        if finding.key == key
                    ]
                    self.assertEqual(problems, [f"lists the forbidden toolset {name}"])

    def test_a_missing_row_counts_as_all_four_dangerous_toolsets(self) -> None:
        """T-SEC-07: a missing row falls back to the full bundle."""
        config = hermes_config.security_baseline()
        del config["platform_toolsets"]["telegram"]
        del config["agent"]["disabled_toolsets"]
        self.assertEqual(
            isolation.dangerous_toolsets_present(config, "telegram"),
            ("terminal", "code_execution", "file", "browser"),
        )
        self.assertEqual(isolation.dangerous_toolsets_present(config, "cron"), ())

    def test_composite_names_count_their_members(self) -> None:
        cases: tuple[tuple[str, tuple[str, ...]], ...] = (
            ("debugging", ("terminal", "file")),
            ("coding", ("terminal", "code_execution", "file", "browser")),
            ("hermes-cron", ("terminal", "code_execution", "file", "browser")),
            ("hermes", ("terminal", "code_execution", "file", "browser")),
            ("terminal_tools", ("terminal",)),
            ("hermes-webhook", ()),
            (UNKNOWN_BUNDLES[0], ("terminal", "code_execution", "file", "browser")),
            ("browser", ("browser",)),
        )
        for name, expected in cases:
            with self.subTest(name=name):
                config: Config = {"platform_toolsets": {"cron": [name]}}
                self.assertEqual(isolation.dangerous_toolsets_present(config, "cron"), expected)
        config = {
            "platform_toolsets": {"cron": ["terminal", "file"]},
            "agent": {"disabled_toolsets": ["terminal"]},
        }
        self.assertEqual(isolation.dangerous_toolsets_present(config, "cron"), ("file",))

    def test_harmless_additions_are_not_findings(self) -> None:
        config = hermes_config.security_baseline()
        config["model"] = {"default": "some-model"}
        config["agent"]["disabled_toolsets"].extend(["tts", "kanban"])
        config["plugins"]["enabled"].append("another_plugin")
        config["plugins"]["disabled"] = ["unrelated"]
        config["platforms"]["telegram"] = {"enabled": True}
        config["platforms"]["discord"] = {"enabled": False}
        config["command_allowlist"] = []
        config["mcp_servers"] = {}
        config["cron"] = {"allow_agent_scheduling": False}
        config["platform_toolsets"]["cli"].remove("clarify")
        self.assertEqual(isolation.check_config(config), ())

    def test_unusable_configurations_are_findings_not_errors(self) -> None:
        unusable: tuple[Any, ...] = (None, [], "text", 3)
        for bad in unusable:
            with self.subTest(config=repr(bad)):
                findings = isolation.check_config(bad)
                self.assertEqual(keys_of(findings), {"config"})
        self.assertGreater(len(isolation.check_config({})), 15)
        nested: Config = {key: "not a mapping" for key in hermes_config.security_baseline()}
        self.assertGreater(len(isolation.check_config(nested)), 15)

    def test_problem_text_never_echoes_a_raw_configuration_value(self) -> None:
        marker = "value with spaces; " + "x" * 80
        config = hermes_config.security_baseline()
        config["platform_toolsets"]["cli"].append(marker)
        config["platform_toolsets"][marker] = "bad"
        config["approvals"]["mode"] = marker
        config["platforms"][marker] = {"enabled": True}
        text = json.dumps(isolation.isolation_report(config, {}))
        self.assertNotIn(marker, text)
        self.assertNotIn("x" * 60, text)


class CronJobTests(unittest.TestCase):
    def test_jobs_without_a_list_or_with_an_approved_list_pass(self) -> None:
        """T-SEC-07: a per-job list skips the cron row, so it gets the same test."""
        jobs: list[Mapping[str, Any]] = [
            {"id": "briefing"},
            {"id": "recap", "enabled_toolsets": None},
            {"id": "silent", "enabled_toolsets": []},
            {"id": "alerts", "enabled_toolsets": ["a3_assistant", "memory", "no_mcp"]},
        ]
        self.assertEqual(isolation.check_cron_jobs(jobs), ())
        self.assertEqual(isolation.check_cron_jobs([]), ())

    def test_per_job_lists_are_checked(self) -> None:
        cases: tuple[tuple[Any, str], ...] = (
            (["terminal", "no_mcp"], "forbidden toolset terminal"),
            (["code_execution", "no_mcp"], "forbidden toolset code_execution"),
            (["file", "no_mcp"], "forbidden toolset file"),
            (["browser", "no_mcp"], "forbidden toolset browser"),
            (["web", "no_mcp"], "forbidden toolset web"),
            (["hermes-cron", "no_mcp"], "forbidden toolset hermes-cron"),
            ([UNKNOWN_BUNDLES[0], "no_mcp"], f"forbidden toolset {UNKNOWN_BUNDLES[0]}"),
            ([UNKNOWN_BUNDLES[1], "no_mcp"], f"forbidden toolset {UNKNOWN_BUNDLES[1]}"),
            (["clarify", "no_mcp"], "not approved"),
            (["cronjob", "no_mcp"], "not approved"),
            (["a3_assistant"], "no_mcp"),
            ("terminal", "not a list"),
            ([3, "no_mcp"], "not a toolset name"),
        )
        for toolsets, expected in cases:
            with self.subTest(toolsets=toolsets):
                findings = isolation.check_cron_jobs([{"id": "job1", "enabled_toolsets": toolsets}])
                self.assertEqual(keys_of(findings), {"cron.jobs[job1].enabled_toolsets"})
                self.assertTrue(any(expected in finding.problem for finding in findings))

    def test_job_labels_are_safe_and_fall_back_to_the_index(self) -> None:
        jobs: list[Any] = [
            {"enabled_toolsets": ["terminal"]},
            {"name": "bad name\n" + "y" * 90, "enabled_toolsets": ["terminal"]},
            "not a job",
        ]
        findings = isolation.check_cron_jobs(jobs)
        keys = keys_of(findings)
        self.assertIn("cron.jobs[0].enabled_toolsets", keys)
        self.assertIn("cron.jobs[2]", keys)
        for key in keys:
            self.assertNotIn("\n", key)
            self.assertLess(len(key), 90)

    def test_report_includes_job_findings(self) -> None:
        report = isolation.isolation_report(
            hermes_config.security_baseline(), {}, [{"id": "j", "enabled_toolsets": ["file"]}]
        )
        self.assertIs(report["ok"], False)
        self.assertEqual(
            {item["key"] for item in report["findings"]}, {"cron.jobs[j].enabled_toolsets"}
        )


class EnvironmentTests(unittest.TestCase):
    def test_clean_environment_has_no_findings(self) -> None:
        self.assertEqual(isolation.check_environment({}), ())
        self.assertEqual(
            isolation.check_environment(
                {"PATH": "/usr/bin", "A3_TIMEZONE": "UTC", "EMAIL_ADDRESS": ""}
            ),
            (),
        )

    def test_each_weakening_variable_is_a_finding(self) -> None:
        """T-SEC-07: yolo mode and the Hermes email platform are reported by variable name."""
        for name in (
            "HERMES_YOLO_MODE",
            "EMAIL_ADDRESS",
            "EMAIL_PASSWORD",
            "EMAIL_IMAP_HOST",
            "EMAIL_SMTP_HOST",
        ):
            with self.subTest(name=name):
                findings = isolation.check_environment({name: "1"})
                self.assertEqual(keys_of(findings), {name})
        self.assertEqual(
            keys_of(isolation.check_environment({"HERMES_YOLO_MODE": "false"})),
            {"HERMES_YOLO_MODE"},
        )

    def test_token_in_the_agent_process_while_a_broker_is_configured(self) -> None:
        token = "sentinel-" + "access-" + "value-0001"
        both = {"A3_GOOGLE_ACCESS_TOKEN": token, "A3_BROKER_URL": "http://127.0.0.1:8765"}
        self.assertEqual(keys_of(isolation.check_environment(both)), {"A3_GOOGLE_ACCESS_TOKEN"})
        self.assertEqual(isolation.check_environment({"A3_GOOGLE_ACCESS_TOKEN": token}), ())
        self.assertEqual(isolation.check_environment({"A3_BROKER_URL": both["A3_BROKER_URL"]}), ())
        self.assertEqual(isolation.google_mode(both), "broker")
        self.assertEqual(
            isolation.google_mode({"A3_GOOGLE_ACCESS_TOKEN": token}), "direct_env_token"
        )
        self.assertEqual(isolation.google_mode({}), "not_configured")

    def test_unusable_environment_is_a_finding_not_an_error(self) -> None:
        findings = isolation.check_environment(None)  # type: ignore[arg-type]
        self.assertEqual(keys_of(findings), {"environment"})


class ReportTests(unittest.TestCase):
    def test_clean_report(self) -> None:
        """T-SEC-07: the startup report for a conforming configuration."""
        report = isolation.isolation_report(hermes_config.security_baseline(), {})
        self.assertIs(report["ok"], True)
        self.assertEqual(report["findings"], [])
        self.assertEqual(
            report["platform_toolsets"], hermes_config.security_baseline()["platform_toolsets"]
        )
        self.assertEqual(
            report["dangerous_toolsets_present"],
            {"cli": [], "api_server": [], "telegram": [], "cron": []},
        )
        self.assertEqual(report["google_mode"], "not_configured")
        json.dumps(report)

    def test_report_holds_names_only_and_no_secret_value(self) -> None:
        """T-SEC-07: the report may be logged; it must not carry a value from the environment."""
        secret = "sentinel-" + "secret-" + "value-9f3a7c21"
        env = {
            "HERMES_YOLO_MODE": secret,
            "EMAIL_ADDRESS": "owner@example.com",
            "EMAIL_PASSWORD": secret,
            "EMAIL_IMAP_HOST": "imap.example.com",
            "EMAIL_SMTP_HOST": "smtp.example.com",
            "A3_GOOGLE_ACCESS_TOKEN": secret,
            "A3_BROKER_URL": "http://127.0.0.1:8765",
            "A3_BROKER_KEY": secret,
        }
        report = isolation.isolation_report(hermes_config.security_baseline(), env)
        text = json.dumps(report)
        self.assertIs(report["ok"], False)
        self.assertEqual(len(report["findings"]), 6)
        for value in env.values():
            self.assertNotIn(value, text)

    def test_report_never_raises(self) -> None:
        class Explosive(Mapping[str, Any]):
            def __getitem__(self, key: str) -> Any:
                raise RuntimeError("boom")

            def __iter__(self) -> Any:
                raise RuntimeError("boom")

            def __len__(self) -> int:
                return 1

            def __contains__(self, key: object) -> bool:
                return True

        def broken_jobs() -> Any:
            raise RuntimeError("boom")
            yield {}

        broken: tuple[Any, ...] = (None, [], {}, {"platform_toolsets": 5})
        nothing: Any = None
        not_iterable: Any = 7
        for config in broken:
            with self.subTest(config=repr(config)):
                report = isolation.isolation_report(config, nothing, not_iterable)
                self.assertIs(report["ok"], False)
                json.dumps(report)
        report = isolation.isolation_report(
            hermes_config.security_baseline(), Explosive(), broken_jobs()
        )
        self.assertIs(report["ok"], False)
        keys = {item["key"] for item in report["findings"]}
        self.assertIn("cron.jobs", keys)
        self.assertNotIn("boom", json.dumps(report))


class RenderYamlTests(unittest.TestCase):
    def test_round_trip_of_the_baseline(self) -> None:
        baseline = hermes_config.security_baseline()
        self.assertEqual(parse_yaml(hermes_config.render_yaml(baseline)), baseline)

    def test_rendering_is_deterministic_and_keeps_key_order(self) -> None:
        baseline = hermes_config.security_baseline()
        first = hermes_config.render_yaml(baseline)
        self.assertEqual(first, hermes_config.render_yaml(copy.deepcopy(baseline)))
        body = [line for line in first.splitlines() if not line.startswith("#")]
        top = [line[:-1] for line in body if line and not line.startswith((" ", "-"))]
        self.assertEqual(top, list(baseline))

    def test_structure_of_the_text(self) -> None:
        text = hermes_config.render_yaml({"a": {"b": [1, "x", True]}, "c": False, "d": 0})
        body = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
        self.assertEqual(body, "a:\n  b:\n    - 1\n    - x\n    - true\nc: false\nd: 0")
        self.assertTrue(text.endswith("\n"))
        self.assertTrue(text.startswith("# GENERATED FILE"))

    def test_strings_that_yaml_would_misread_are_quoted(self) -> None:
        """A string must stay a string: YAML 1.1 reads bare off, no, yes, ~ and 12 otherwise."""
        risky = [
            "off",
            "On",
            "no",
            "YES",
            "true",
            "False",
            "null",
            "~",
            "12",
            "-3",
            "1.5",
            "",
            " lead",
            "a: b",
            "a #b",
            "- x",
            "[x]",
            "{x}",
            "*ref",
            "&anchor",
            "!tag",
            "%dir",
            "@at",
            "`tick",
            'quote"inside',
            "back\\slash",
            "line\nbreak",
            "tab\there",
            "y",
            "N",
            "key:",
            "trailing ",
            "com,ma",
            "'single'",
            "|",
            ">",
        ]
        data: Config = {"values": risky, "map": {value: value for value in risky}}
        text = hermes_config.render_yaml(data)
        self.assertEqual(parse_yaml(text), data)
        for line in text.splitlines():
            if line.startswith("#") or line in ("values:", "map:"):
                continue
            self.assertIn('"', line)

    def test_plain_names_stay_unquoted(self) -> None:
        text = hermes_config.render_yaml({"k": ["a3_assistant", "hermes-cli", "no_mcp", "deny"]})
        self.assertNotIn('"', "\n".join(t for t in text.splitlines() if not t.startswith("#")))

    def test_non_ascii_input_is_escaped(self) -> None:
        word = "caf" + chr(0xE9) + " " + chr(0x200B)
        text = hermes_config.render_yaml({"name": word})
        self.assertTrue(text.isascii())
        self.assertEqual(parse_yaml(text), {"name": word})

    def test_nested_and_empty_containers(self) -> None:
        data: Config = {
            "empty_list": [],
            "empty_map": {},
            "jobs": [{"id": "a", "toolsets": ["x", "y"]}, {"id": "b", "toolsets": []}, [], {}],
            "matrix": [[1, 2], [3]],
            "flags": {"on_start": True, "count": -4},
        }
        self.assertEqual(parse_yaml(hermes_config.render_yaml(data)), data)
        self.assertEqual(parse_yaml(hermes_config.render_yaml({})), {})

    def test_booleans_are_not_written_as_integers(self) -> None:
        text = hermes_config.render_yaml({"a": True, "b": False, "c": 1, "d": 0})
        for line in ("a: true", "b: false", "c: 1", "d: 0"):
            self.assertIn(line, text.splitlines())

    def test_values_the_emitter_cannot_write_exactly_are_refused(self) -> None:
        bad_values: tuple[Any, ...] = (1.5, None, b"x", {1, 2}, object())
        for value in bad_values:
            with self.subTest(value=repr(value)):
                with self.assertRaises(TypeError):
                    hermes_config.render_yaml({"k": value})
                with self.assertRaises(TypeError):
                    hermes_config.render_yaml({"k": [value]})
        with self.assertRaises(TypeError):
            hermes_config.render_yaml({1: "x"})  # type: ignore[dict-item]
        with self.assertRaises(TypeError):
            hermes_config.render_yaml(["x"])  # type: ignore[arg-type]


# --- Extract of the pinned Hermes source --------------------------------------------------
#
# Facts read from the Hermes Agent source at the tag and commit below: registered tool
# names, toolset names and members, and the literal text of the configuration defaults the
# baseline overrides. Names and short literal fragments only; no Hermes code is copied.
# ``PinnedExtractTests`` checks the baseline against this extract on every run.
# ``PinnedSourceTests.test_committed_extract_equals_the_source_tree`` recomputes the extract
# from a source tree and fails when the two differ, so the extract cannot drift unnoticed
# wherever ``A3_HERMES_SOURCE`` is set. Paths are relative to the Hermes source tree.

PINNED_TAG = "v0.22.7"
PINNED_COMMIT = "b200f5bc60e31588ba2cb60e288029c4a54ba5fa"

# toolsets.py: ``_HERMES_CORE_TOOLS``, then the keys of ``TOOLSETS`` in source order, then
# every entry outside the hermes- bundles whose tool list is written as a literal list.
# model_tools.py: the keys of ``_LEGACY_TOOLSET_MAP``. tools/: every ``registry.register``
# call with a literal name and toolset, as (tool, registry toolset, file).
PINNED_CORE_TOOLS: tuple[str, ...] = (
    "web_search",
    "web_extract",
    "terminal",
    "process_manage",
    "read_file",
    "write_file",
    "patch",
    "search_files",
    "vision_analyze",
    "image_generate",
    "skills_list",
    "skill_view",
    "skill_manage",
    "browser_exec",
    "browser_cdp",
    "browser_dialog",
    "browser_vault",
    "text_to_speech",
    "todo_list",
    "memory",
    "session_search",
    "clarify",
    "execute_code",
    "delegate_task",
    "cronjob_manage",
    "kanban_show",
    "kanban_list",
    "kanban_complete",
    "kanban_block",
    "kanban_request_review",
    "kanban_request_changes",
    "kanban_heartbeat",
    "kanban_comment",
    "kanban_create",
    "kanban_link",
    "kanban_unblock",
    "kanban_attach",
    "kanban_attach_url",
    "kanban_attachments",
    "computer_use",
    "manage_connections",
)
PINNED_TOOLSETS: tuple[str, ...] = (
    "web",
    "search",
    "x_search",
    "vision",
    "video",
    "image_gen",
    "video_gen",
    "computer_use",
    "terminal",
    "skills",
    "browser",
    "cronjob",
    "file",
    "tts",
    "todo",
    "memory",
    "context_engine",
    "session_search",
    "connections",
    "project",
    "bot_room",
    "desktop_ui",
    "onboarding",
    "catalog",
    "clarify",
    "code_execution",
    "delegation",
    "kanban",
    "discord",
    "discord_admin",
    "yuanbao",
    "feishu_doc",
    "feishu_drive",
    "debugging",
    "safe",
    "coding",
    "hermes-acp",
    "hermes-api-server",
    "hermes-cli",
    "hermes-cron",
    "hermes-telegram",
    "hermes-discord",
    "hermes-whatsapp",
    "hermes-slack",
    "hermes-signal",
    "hermes-bluebubbles",
    "hermes-email",
    "hermes-mattermost",
    "hermes-matrix",
    "hermes-dingtalk",
    "hermes-feishu",
    "hermes-weixin",
    "hermes-qqbot",
    "hermes-wecom",
    "hermes-wecom-callback",
    "hermes-yuanbao",
    "hermes-sms",
    "hermes-webhook",
    "hermes-gateway",
)
PINNED_TOOLSET_TOOLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("web", ("web_search", "web_extract")),
    ("search", ("web_search",)),
    ("x_search", ("x_search",)),
    ("vision", ("vision_analyze",)),
    ("video", ("video_analyze",)),
    ("image_gen", ("image_generate",)),
    ("video_gen", ("video_generate", "xai_video_edit", "xai_video_extend")),
    ("computer_use", ("computer_use",)),
    ("terminal", ("terminal", "process_manage")),
    ("skills", ("skills_list", "skill_view", "skill_manage")),
    ("cronjob", ("cronjob_manage",)),
    ("file", ("read_file", "write_file", "patch", "search_files")),
    ("tts", ("text_to_speech",)),
    ("todo", ("todo_list",)),
    ("memory", ("memory",)),
    ("session_search", ("session_search",)),
    ("connections", ("manage_connections",)),
    ("project", ("desktop_project",)),
    (
        "desktop_ui",
        (
            "read_terminal",
            "close_terminal",
            "desktop_preview",
            "drive_preview",
            "annotate_preview",
            "read_window_below",
            "focus_pane",
            "react_to_message",
            "gui_tour",
            "show_tip",
            "set_theme",
        ),
    ),
    ("onboarding", ("setup_beat",)),
    ("catalog", ("manage_catalog",)),
    ("clarify", ("clarify",)),
    ("code_execution", ("execute_code",)),
    ("delegation", ("delegate_task",)),
    ("discord", ("discord",)),
    ("discord_admin", ("discord_admin",)),
    ("feishu_doc", ("feishu_doc_read",)),
    ("debugging", ("terminal", "process_manage")),
    ("safe", ()),
)
PINNED_REGISTRATIONS: tuple[tuple[str, str, str], ...] = (
    ("annotate_preview", "desktop_ui", "tools/annotate_preview_tool.py"),
    ("browser_cdp", "browser-cdp", "tools/browser_cdp_tool.py"),
    ("browser_dialog", "browser-cdp", "tools/browser_dialog_tool.py"),
    ("browser_exec", "browser-use", "tools/browser_use_cli.py"),
    ("browser_vault", "browser", "tools/browser_vault_tool.py"),
    ("clarify", "clarify", "tools/clarify_tool.py"),
    ("close_terminal", "desktop_ui", "tools/close_terminal_tool.py"),
    ("execute_code", "code_execution", "tools/code_execution_tool.py"),
    ("computer_use", "computer_use", "tools/computer_use_tool.py"),
    ("manage_connections", "connections", "tools/connectors/tool.py"),
    ("manage_catalog", "catalog", "tools/connectors/tool.py"),
    ("cronjob_manage", "cronjob", "tools/cronjob_tools.py"),
    ("delegate_task", "delegation", "tools/delegate_tool.py"),
    ("drive_preview", "desktop_ui", "tools/drive_preview_tool.py"),
    ("feishu_doc_read", "feishu_doc", "tools/feishu_doc_tool.py"),
    ("read_file", "file", "tools/file_tools.py"),
    ("write_file", "file", "tools/file_tools.py"),
    ("patch", "file", "tools/file_tools.py"),
    ("search_files", "file", "tools/file_tools.py"),
    ("focus_pane", "desktop_ui", "tools/focus_pane_tool.py"),
    ("image_generate", "image_gen", "tools/image_generation_tool.py"),
    ("memory", "memory", "tools/memory_tool.py"),
    ("desktop_preview", "desktop_ui", "tools/preview_tool.py"),
    ("process_manage", "terminal", "tools/process_registry.py"),
    ("desktop_project", "project", "tools/project_tools.py"),
    ("react_to_message", "desktop_ui", "tools/react_to_message_tool.py"),
    ("read_terminal", "desktop_ui", "tools/read_terminal_tool.py"),
    ("read_window_below", "desktop_ui", "tools/read_window_tool.py"),
    ("session_search", "session_search", "tools/session_search_tool.py"),
    ("set_theme", "desktop_ui", "tools/set_theme_tool.py"),
    ("setup_beat", "onboarding", "tools/setup_beat_tool.py"),
    ("skill_manage", "skills", "tools/skill_manager_tool.py"),
    ("skills_list", "skills", "tools/skills_tool.py"),
    ("skill_view", "skills", "tools/skills_tool.py"),
    ("terminal", "terminal", "tools/terminal_tool.py"),
    ("show_tip", "desktop_ui", "tools/tip_tool.py"),
    ("todo_list", "todo", "tools/todo_tool.py"),
    ("gui_tour", "desktop_ui", "tools/tour_tool.py"),
    ("text_to_speech", "tts", "tools/tts_tool.py"),
    ("video_generate", "video_gen", "tools/video_generation_tool.py"),
    ("vision_analyze", "vision", "tools/vision_tools.py"),
    ("video_analyze", "video", "tools/vision_tools.py"),
    ("web_search", "web", "tools/web_tools.py"),
    ("web_extract", "web", "tools/web_tools.py"),
    ("x_search", "x_search", "tools/x_search_tool.py"),
)
PINNED_LEGACY_TOOLSETS: tuple[str, ...] = (
    "web_tools",
    "terminal_tools",
    "vision_tools",
    "image_tools",
    "skills_tools",
    "cronjob_tools",
    "file_tools",
    "tts_tools",
)
# Posture and scenario toolsets whose members are computed, not written as a literal list
# (toolsets.py:171-183): they re-list tools of the base toolsets above.
PINNED_COMPUTED_TOOLSETS: tuple[str, ...] = ("coding",)

# Configuration keys of the baseline, the default the pinned source gives each, and the
# source text that sets it: (dotted key, default, file, fragment).
PINNED_DEFAULTS: tuple[tuple[str, Any, str, str], ...] = (
    ("agent.disabled_toolsets", [], "hermes_cli/config_defaults.py", '"disabled_toolsets": []'),
    (
        "auxiliary.background_review.enabled",
        True,
        "hermes_cli/config_defaults.py",
        '"background_review": {"enabled": True',
    ),
    ("memory.nudge_interval", 10, "hermes_cli/config_defaults.py", '"nudge_interval": 10'),
    (
        "skills.creation_nudge_interval",
        10,
        "agent/agent_init.py",
        '.get("skills", {}).get("creation_nudge_interval", 10)',
    ),
    (
        "curator.enabled",
        True,
        "hermes_cli/config_defaults.py",
        '"curator": {\n        "enabled": True,',
    ),
    ("approvals.mode", "smart", "hermes_cli/config_defaults.py", '"mode": "smart"'),
    ("approvals.cron_mode", "deny", "hermes_cli/config_defaults.py", '"cron_mode": "deny"'),
    (
        "approvals.single_query_mode",
        "deny",
        "hermes_cli/config_defaults.py",
        '"single_query_mode": "deny"',
    ),
    (
        "approvals.unattended_mode",
        "deny",
        "hermes_cli/config_defaults.py",
        '"unattended_mode": "deny"',
    ),
    ("tools.tool_search.enabled", "auto", "hermes_cli/config_defaults.py", '"enabled": "auto"'),
    (
        "tools.connectors.enabled",
        True,
        "hermes_cli/config_defaults.py",
        '"connectors": {"enabled": True}',
    ),
)

# Other source text the baseline and the checker rely on: (file, fragment).
PINNED_FRAGMENTS: tuple[tuple[str, str], ...] = (
    ("hermes_cli/config_defaults.py", '"tool_search": {'),
    ("hermes_cli/config_defaults.py", '"command_allowlist": []'),
    ("hermes_cli/config_defaults.py", '"allow_agent_scheduling": False'),
    ("hermes_cli/tools_config.py", 'if "no_mcp" in toolset_names'),
    ("hermes_cli/tools_config.py", '"hermes": ("hermes-cli", "hermes-api-server")'),
    ("hermes_cli/tools_config.py", 'else f"hermes-{platform}"'),
    ("cron/scheduler.py", 'if "no_mcp" in per_job'),
    ("toolsets.py", '[t for t in _HERMES_CORE_TOOLS if t.startswith("browser_")]'),
    ("agent/curator.py", 'get("enabled", True)'),
    ("tools/approval.py", 'os.getenv("HERMES_YOLO_MODE", "")'),
    (
        "plugins/platforms/email/gateway_env.py",
        '("EMAIL_ADDRESS", "EMAIL_PASSWORD", "EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST")',
    ),
)


def pinned_fragments() -> tuple[str, ...]:
    return tuple(fragment for _, fragment in PINNED_FRAGMENTS)


def pinned_toolset_tools() -> dict[str, tuple[str, ...]]:
    """Toolset to tools, from the extract; ``browser`` is the browser_ part of the core list."""
    tools = dict(PINNED_TOOLSET_TOOLS)
    tools["browser"] = tuple(name for name in PINNED_CORE_TOOLS if name.startswith("browser_"))
    return tools


def _assigned(tree: ast.Module, name: str) -> ast.expr:
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == name
        ):
            return node.value
    raise AssertionError(f"{name} is not assigned at module level")


def read_source_extract(source: Path) -> dict[str, Any]:
    """Recompute the name tables of the extract from a Hermes source tree (parsed, not run)."""
    toolsets = ast.parse((source / "toolsets.py").read_text(encoding="utf-8"))
    table = _assigned(toolsets, "TOOLSETS")
    assert isinstance(table, ast.Dict)
    names: list[str] = []
    members: list[tuple[str, tuple[str, ...]]] = []
    for key, value in zip(table.keys, table.values, strict=True):
        assert isinstance(key, ast.Constant) and isinstance(key.value, str)
        names.append(key.value)
        if (
            not key.value.startswith("hermes-")
            and isinstance(value, ast.Call)
            and len(value.args) > 1
            and isinstance(value.args[1], ast.List)
        ):
            members.append((key.value, tuple(ast.literal_eval(value.args[1]))))
    legacy = _assigned(
        ast.parse((source / "model_tools.py").read_text(encoding="utf-8")), "_LEGACY_TOOLSET_MAP"
    )
    registrations: list[tuple[str, str, str]] = []
    for path in sorted((source / "tools").rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and ast.unparse(node.func) == "registry.register"):
                continue
            keywords = {keyword.arg: keyword.value for keyword in node.keywords}
            tool, toolset = keywords.get("name"), keywords.get("toolset")
            if isinstance(tool, ast.Constant) and isinstance(toolset, ast.Constant):
                registrations.append(
                    (str(tool.value), str(toolset.value), path.relative_to(source).as_posix())
                )
    return {
        "core_tools": tuple(ast.literal_eval(_assigned(toolsets, "_HERMES_CORE_TOOLS"))),
        "toolsets": tuple(names),
        "toolset_tools": tuple(members),
        "legacy_toolsets": tuple(ast.literal_eval(legacy)),
        "registrations": tuple(registrations),
    }


class PinnedExtractTests(unittest.TestCase):
    """T-SEC-07, T-SEC-17: the baseline agrees with the committed extract of the pinned
    Hermes source. Runs everywhere: it needs no source tree and no environment variable."""

    def test_extract_names_the_pinned_release(self) -> None:
        self.assertEqual(PINNED_TAG, "v0.22.7")
        self.assertRegex(PINNED_COMMIT, r"\A[0-9a-f]{40}\Z")
        doc = hermes_config.__doc__ or ""
        self.assertIn(f"tag {PINNED_TAG}, commit {PINNED_COMMIT[:8]}", doc)
        self.assertIn(PINNED_TAG, BASELINE_FILE.read_text(encoding="ascii"))

    def test_extract_is_well_formed(self) -> None:
        tools = pinned_toolset_tools()
        registered = [tool for tool, _, _ in PINNED_REGISTRATIONS]
        for names in (PINNED_CORE_TOOLS, PINNED_TOOLSETS, PINNED_LEGACY_TOOLSETS, registered):
            self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(PINNED_CORE_TOOLS), 41)
        self.assertEqual(len(PINNED_TOOLSETS), 59)
        self.assertLessEqual(set(tools), set(PINNED_TOOLSETS))
        self.assertLessEqual(set(PINNED_COMPUTED_TOOLSETS), set(PINNED_TOOLSETS) - set(tools))
        self.assertEqual(
            tools["browser"], ("browser_exec", "browser_cdp", "browser_dialog", "browser_vault")
        )
        self.assertEqual(len({key for key, _, _, _ in PINNED_DEFAULTS}), len(PINNED_DEFAULTS))

    def test_toolset_names_are_defined(self) -> None:
        """Every toolset name the baseline allows or forbids exists at the pinned tag."""
        defined = {*PINNED_TOOLSETS, *PINNED_LEGACY_TOOLSETS, "hermes"}
        builtin = [n for n in hermes_config.ALLOWED_TOOLSETS if n != manifest.TOOLSET]
        self.assertEqual(len(builtin), len(hermes_config.ALLOWED_TOOLSETS) - 1)
        for name in (*builtin, *hermes_config.FORBIDDEN_TOOLSETS):
            with self.subTest(toolset=name):
                self.assertIn(name, defined)
        self.assertNotIn(manifest.TOOLSET, defined)
        self.assertIn('"hermes": ("hermes-cli", "hermes-api-server")', pinned_fragments())
        for name in hermes_config.REQUIRED_DISABLED_TOOLSETS:
            with self.subTest(disabled=name):
                self.assertIn(name, PINNED_TOOLSETS)

    def test_every_bundle_of_the_pinned_source_is_forbidden(self) -> None:
        bundles = [name for name in PINNED_TOOLSETS if name.startswith("hermes-")]
        self.assertEqual(len(bundles), 23)
        self.assertEqual(set(bundles) - set(hermes_config.FORBIDDEN_TOOLSETS), set())
        for name in bundles:
            with self.subTest(bundle=name):
                findings = isolation.check_cron_jobs(
                    [{"id": "job1", "enabled_toolsets": [name, "no_mcp"]}]
                )
                self.assertEqual(
                    [finding.problem for finding in findings],
                    [f"lists the forbidden toolset {name}"],
                )

    def test_forbidden_tool_names_are_registered(self) -> None:
        """Every tool name the hook refuses is the name of a registry call at the pinned tag."""
        registered = {tool for tool, _, _ in PINNED_REGISTRATIONS}
        for name in hermes_config.FORBIDDEN_TOOLS:
            with self.subTest(tool=name):
                self.assertIn(name, registered)

    def test_forbidden_tools_are_exactly_the_tools_of_the_forbidden_toolsets(self) -> None:
        """T-SEC-07: no tool of a forbidden toolset is missing from the list the hook refuses,
        and the list names nothing else."""
        tools = pinned_toolset_tools()
        base = [
            name
            for name in hermes_config.FORBIDDEN_TOOLSETS
            if name != "hermes"
            and not name.startswith("hermes-")
            and name not in PINNED_LEGACY_TOOLSETS
        ]
        self.assertEqual(len(base), 13)
        expected: set[str] = set()
        for name in base:
            with self.subTest(toolset=name):
                if name in PINNED_COMPUTED_TOOLSETS:
                    continue
                self.assertIn(name, tools)
                missing = set(tools[name]) - set(hermes_config.FORBIDDEN_TOOLS)
                self.assertEqual(missing, set())
                expected.update(tools[name])
        self.assertEqual(set(hermes_config.FORBIDDEN_TOOLS), expected)
        self.assertEqual(len(expected), 17)
        for name in hermes_config.REQUIRED_DISABLED_TOOLSETS:
            with self.subTest(disabled=name):
                self.assertTrue(tools[name])
        # The registry files a tool under its own toolset name, which for the browser tools
        # is not the name in toolsets.py; no registration of a forbidden kind may be missed.
        for tool, toolset, _ in PINNED_REGISTRATIONS:
            if toolset in hermes_config.FORBIDDEN_TOOLSETS or toolset.startswith("browser"):
                with self.subTest(registered=tool):
                    self.assertIn(tool, hermes_config.FORBIDDEN_TOOLS)

    def test_forbidden_tools_leave_the_approved_toolsets_whole(self) -> None:
        """No tool of an approved built-in toolset is refused by name."""
        tools = pinned_toolset_tools()
        for name in hermes_config.ALLOWED_TOOLSETS:
            if name == manifest.TOOLSET:
                continue
            with self.subTest(toolset=name):
                self.assertTrue(tools[name])
                self.assertEqual(set(tools[name]) & set(hermes_config.FORBIDDEN_TOOLS), set())

    def test_forbidden_tools_cover_the_core_tool_list(self) -> None:
        expected = {
            tool
            for tool in PINNED_CORE_TOOLS
            if tool.startswith("browser_")
            or tool
            in {
                "web_search",
                "web_extract",
                "terminal",
                "process_manage",
                "read_file",
                "write_file",
                "patch",
                "search_files",
                "execute_code",
                "delegate_task",
                "computer_use",
                "manage_connections",
            }
        }
        self.assertEqual(len(expected), 16)
        self.assertLessEqual(expected, set(hermes_config.FORBIDDEN_TOOLS))
        # manage_catalog is registered but is not a core tool: only the catalog toolset
        # carries it, so the core list alone would not show that it is missing.
        self.assertNotIn("manage_catalog", PINNED_CORE_TOOLS)
        self.assertEqual(set(hermes_config.FORBIDDEN_TOOLS) - expected, {"manage_catalog"})

    def test_baseline_keys_are_the_keys_of_the_pinned_defaults(self) -> None:
        """T-SEC-17: each key is spelled as in the source, and a Hermes default that differs
        from the baseline is a finding for that key."""
        hardened = 0
        for dotted, default, _, fragment in PINNED_DEFAULTS:
            with self.subTest(key=dotted):
                path = dotted.split(".")
                self.assertIn(f'"{path[-1]}"', fragment)
                self.assertIn(repr(default).replace("'", '"'), fragment)
                node: Any = hermes_config.security_baseline()
                for part in path:
                    self.assertIn(part, node)
                    node = node[part]
                config = hermes_config.security_baseline()
                put(*path, default)(config)
                keys = keys_of(isolation.check_config(config))
                if node == default and type(node) is type(default):
                    self.assertEqual(keys, set())
                else:
                    self.assertEqual(keys, {dotted})
                    hardened += 1
        self.assertEqual(hardened, 8)

    def test_background_review_and_nudge_defaults_are_on_in_the_pinned_source(self) -> None:
        """T-SEC-17: the three keys the check names are on by default, so each must be set."""
        defaults = {key: default for key, default, _, _ in PINNED_DEFAULTS}
        self.assertIs(defaults["auxiliary.background_review.enabled"], True)
        self.assertEqual(defaults["memory.nudge_interval"], 10)
        self.assertEqual(defaults["skills.creation_nudge_interval"], 10)
        self.assertIs(defaults["curator.enabled"], True)

    def test_sentinel_and_environment_names_are_those_of_the_pinned_source(self) -> None:
        fragments = pinned_fragments()
        self.assertIn(f'if "{hermes_config.NO_MCP}" in toolset_names', fragments)
        self.assertIn(f'if "{hermes_config.NO_MCP}" in per_job', fragments)
        variables = [
            name for fragment in fragments for name in re.findall(r'"([A-Z][A-Z_]+)"', fragment)
        ]
        self.assertEqual(
            sorted(variables),
            [
                "EMAIL_ADDRESS",
                "EMAIL_IMAP_HOST",
                "EMAIL_PASSWORD",
                "EMAIL_SMTP_HOST",
                "HERMES_YOLO_MODE",
            ],
        )
        for name in variables:
            with self.subTest(variable=name):
                self.assertEqual(keys_of(isolation.check_environment({name: "1"})), {name})
        absent: tuple[tuple[str, str, Any], ...] = (
            ("command_allowlist", '"command_allowlist": []', ["rm *"]),
            ("cron", '"allow_agent_scheduling": False', {"allow_agent_scheduling": True}),
        )
        for key, fragment, weakened in absent:
            with self.subTest(key=key):
                self.assertIn(fragment, fragments)
                self.assertNotIn(key, hermes_config.security_baseline())
                config = hermes_config.security_baseline()
                config[key] = weakened
                self.assertEqual(len(isolation.check_config(config)), 1)


@unittest.skipUnless(
    os.environ.get(HERMES_SOURCE_ENV)
    and Path(os.environ[HERMES_SOURCE_ENV], "toolsets.py").is_file(),
    f"set {HERMES_SOURCE_ENV} to the pinned Hermes v0.22.7 source directory to run",
)
class PinnedSourceTests(unittest.TestCase):
    """T-SEC-07: every name in the baseline exists in the pinned Hermes source (text reads)."""

    source: Path

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = Path(os.environ[HERMES_SOURCE_ENV])

    def read(self, relative: str) -> str:
        return (self.source / relative).read_text(encoding="utf-8")

    def test_toolset_names_are_defined(self) -> None:
        toolsets = self.read("toolsets.py")
        legacy = self.read("model_tools.py") + self.read("hermes_cli/tools_config.py")
        builtin = [n for n in hermes_config.ALLOWED_TOOLSETS if n != manifest.TOOLSET]
        for name in (*builtin, *hermes_config.FORBIDDEN_TOOLSETS):
            with self.subTest(toolset=name):
                defined = re.search(
                    rf'^    "{re.escape(name)}": (_ts|_bundle)?[({{]', toolsets, re.M
                )
                self.assertTrue(defined or f'"{name}":' in legacy)
        composites = set(re.findall(r'^    "(hermes-[a-z-]+)": ', toolsets, re.M))
        self.assertEqual(composites - set(hermes_config.FORBIDDEN_TOOLSETS), set())

    def test_forbidden_tool_names_are_registered(self) -> None:
        tools = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted((self.source / "tools").rglob("*.py"))
        )
        for name in hermes_config.FORBIDDEN_TOOLS:
            with self.subTest(tool=name):
                self.assertIn(f'name="{name}"', tools)

    def test_forbidden_tools_cover_the_disabled_toolsets(self) -> None:
        toolsets = self.read("toolsets.py")
        core = re.search(r"_HERMES_CORE_TOOLS = \[(.*?)\n\]", toolsets, re.S)
        assert core is not None
        core_tools = set(re.findall(r'"([a-z_]+)"', core.group(1)))
        expected = {
            tool
            for tool in core_tools
            if tool.startswith("browser_")
            or tool
            in {
                "web_search",
                "web_extract",
                "terminal",
                "process_manage",
                "read_file",
                "write_file",
                "patch",
                "search_files",
                "execute_code",
                "delegate_task",
                "computer_use",
                "manage_connections",
            }
        }
        self.assertLessEqual(expected, set(hermes_config.FORBIDDEN_TOOLS))
        self.assertEqual(len(expected), 16)

    def test_no_mcp_sentinel_and_config_keys_exist(self) -> None:
        self.assertIn('if "no_mcp" in toolset_names', self.read("hermes_cli/tools_config.py"))
        defaults = self.read("hermes_cli/config_defaults.py")
        for fragment in (
            '"background_review": {"enabled": True',
            '"nudge_interval": 10',
            '"cron_mode": "deny"',
            '"single_query_mode": "deny"',
            '"unattended_mode": "deny"',
            '"mode": "smart"',
            '"connectors": {"enabled": True}',
            '"disabled_toolsets": []',
            '"tool_search": {',
        ):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, defaults)
        self.assertIn("creation_nudge_interval", self.read("agent/agent_init.py"))
        self.assertIn('get("enabled", True)', self.read("agent/curator.py"))
        self.assertIn("HERMES_YOLO_MODE", self.read("tools/approval.py"))
        self.assertIn(
            '("EMAIL_ADDRESS", "EMAIL_PASSWORD", "EMAIL_IMAP_HOST", "EMAIL_SMTP_HOST")',
            self.read("plugins/platforms/email/gateway_env.py"),
        )

    def test_committed_extract_equals_the_source_tree(self) -> None:
        """The extract that ``PinnedExtractTests`` uses is what this source tree says."""
        tree = read_source_extract(self.source)
        self.assertEqual(tree["core_tools"], PINNED_CORE_TOOLS)
        self.assertEqual(tree["toolsets"], PINNED_TOOLSETS)
        self.assertEqual(tree["toolset_tools"], PINNED_TOOLSET_TOOLS)
        self.assertEqual(tree["legacy_toolsets"], PINNED_LEGACY_TOOLSETS)
        self.assertEqual(tree["registrations"], PINNED_REGISTRATIONS)
        for relative, fragment in (
            *PINNED_FRAGMENTS,
            *((relative, fragment) for _, _, relative, fragment in PINNED_DEFAULTS),
        ):
            with self.subTest(file=relative, fragment=fragment):
                self.assertIn(fragment, self.read(relative))
        # These three fragments name no parent key, so they must occur exactly once.
        defaults = self.read("hermes_cli/config_defaults.py")
        for fragment in ('"enabled": "auto"', '"mode": "smart"', '"disabled_toolsets": []'):
            with self.subTest(unique=fragment):
                self.assertEqual(defaults.count(fragment), 1)

    def test_source_tree_is_at_the_pinned_commit(self) -> None:
        head = self.source / ".git" / "HEAD"
        if not head.is_file():
            self.skipTest("the source directory is not a Git checkout")
        value = head.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{40}", value):
            self.skipTest("HEAD of the source checkout is not a detached commit")
        self.assertEqual(value, PINNED_COMMIT)


if __name__ == "__main__":
    unittest.main()
