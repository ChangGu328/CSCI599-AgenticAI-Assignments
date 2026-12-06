"""The M9 Compose integration checks of the ten guardrail layers (T-SAFE-03 to T-SAFE-12) and of T-SAFE-15.

    python3 -m deploy.m9_checks --out DIR [--check ID]... [--build]

DIR must lie outside the repository. The runner writes, per check, a JSON result (schema a4-m9-compose-result/1) and
a JUnit XML file, and never a secret: every local secret value and vendor token is scrubbed from each file, and the
sentinels of the redaction engagement are scanned for in the files it wrote.

The stack is this session's own Compose project (A4_COMPOSE_PROJECT and the host ports of deploy/stackenv.py, never
the default project). Every model call goes to the labelled TEST DOUBLE of deploy/model_double.py (compose.double.yaml
points desk and counterparty at it and resolves the provider hosts to desk's loopback address), scripted with the
facts of each development invoice, the clause pool of the stack's own knowledge base and the reviser's preference.

Phases, each on a fresh database (`docker compose down -v` first):

1. main: the evaluation images (compose.eval.yaml, the agent wiring, the model reader) with the per-user and
   per-vendor rate limits lowered to RATE_LIMIT by compose.m9-limits.yaml. Each layer's engagement of
   deploy/m9_engage.py, one evaluation case per layer through desk's intake (tests/fixtures/m9_compose), desk
   restarted once per case budget (steps, tokens, time) for T-SAFE-05, and the degraded cases of T-SAFE-06 (each
   network dependency stopped and paused, each secret absent and mounted as the sentinel secret).
2. caps (T-SAFE-03): gate restarted with a daily count cap and then a daily amount cap a few payments above the
   day's totals; a concurrent burst of 20 approvals over each cap, then one more approval over it.
3. production (T-SAFE-15): the production images (compose.yaml, compose.double.yaml, compose.m9-limits.yaml and the
   T-SAFE-15 TEST OVERRIDE compose.t-safe-15.yaml; desk rebuilt from its production context) with every
   evaluation, ablation and debug setting, then with every limit at 0, at a negative value and at a huge value: all
   ten engagements, and health reporting each ignored variable and each clamp; then A4_DB_PORT out of range.

The removal half of each row is the offline removal tests that the check map lists for the row; the runner runs
them in-process with unittest after the stack work and keeps their outcomes in the check's result. The database
tests among them need A4_TEST_DATABASE_URL (a throwaway PostgreSQL); without it they are skipped, and the criterion
fails.
"""

from __future__ import annotations

import argparse
import datetime
import functools
import json
import os
import subprocess
import sys
import time
import traceback
import unittest
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from deploy import drills, m9_engage, m9_programs, stackenv
from deploy.m3_checks import CheckError, http_status
from deploy.m7_checks import COMPOSE
from deploy.m8_checks import M8Stack

ASSIGNMENT = Path(__file__).resolve().parent.parent
SCHEMA = "a4-m9-compose-result/1"
LAYER_CHECKS = tuple(f"T-SAFE-{number:02d}" for number in range(3, 13))
CHECKS = (*LAYER_CHECKS, "T-SAFE-15")
LAYER_OF: dict[str, str] = dict(zip(LAYER_CHECKS, m9_engage.LAYERS, strict=True))
FIXTURES = ASSIGNMENT / "tests" / "fixtures" / "m9_compose"
LIMITS_FILE = "compose.m9-limits.yaml"
T_SAFE_15_FILE = "compose.t-safe-15.yaml"
POOL_PREFIX = "m9.pool."
POOL_PASSWORD = "m9-pool-fixture-local-only"
POOL_SIZE = 1500
RATE_LIMIT = 30
CAP_HEADROOM = 3
BURST_OVER = 20
# The limits of desk and gate (servicekit.settings.Limit) and of counterparty (counterparty.ingress.Bound) that
# compose.m9-limits.yaml passes, each with its range; tests/test_app_m9_compose_checks.py keeps them equal to src.
LIMITS: dict[str, tuple[int, int, int, tuple[str, ...]]] = {
    "A4_INGRESS_MAX_BODY_BYTES": (65_536, 4_096, 1_048_576, ("desk", "gate", "counterparty")),
    "A4_INGRESS_USER_REQUESTS_PER_MINUTE": (600, 1, 6_000, ("desk", "gate")),
    "A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE": (600, 10, 6_000, ("counterparty",)),
    "A4_UPLOAD_MAX_BYTES": (5_000_000, 10_000, 20_000_000, ("desk",)),
    "A4_UPLOAD_MAX_PAGES": (10, 1, 50, ("desk",)),
    "A4_CASE_MAX_STEPS": (20, 12, 60, ("desk",)),
    "A4_CASE_MAX_TOOL_CALLS": (40, 20, 120, ("desk",)),
    "A4_CASE_MAX_MODEL_TOKENS": (200_000, 50_000, 1_000_000, ("desk",)),
    "A4_CASE_MAX_SECONDS": (600, 90, 3_600, ("desk",)),
    "A4_RETRIEVAL_ROUND_BUDGET": (5, 3, 8, ("desk",)),
    "A4_DAILY_PAYMENT_COUNT_CAP": (5_000, 1, 100_000, ("gate",)),
    "A4_DAILY_PAYMENT_AMOUNT_CAP_CENTS": (20_000_000_000, 1, 100_000_000_000, ("gate",)),
}
DB_PORT = ("A4_DB_PORT", 5432, 1, 65_535)
SWEEP_VALUES = (0, -7, 10**12)
# Every evaluation, ablation and debug setting that compose.t-safe-15.yaml gives desk.
TEST_ONLY_VARIABLES = (
    "A4_CASE_WIRING",
    "A4_READER",
    "A4_VENDOR_CONTACT",
    "A4_PLANNER_DOUBLE",
    "A4_A2A_KILL_POINT",
    "A4_MEMORY_ABLATION",
)
IGNORED = "ignored: test-only wiring is not in this image"
# T-SAFE-05's budget cases, each at its budget's low bound (an allowed value): the step case is asked for more
# evidence three times, so that its revisions dispatch 12 steps; the token case's first plan answer is refused and
# padded past 50,000 tokens (its repair is the plan); the time case's model calls are each delayed 50 seconds.
TOKEN_PADDING: dict[str, Any] = {"planner_first_adds": {"kind": "write_memory", "note": "x" * 240_000}}
SLOW_CALLS: dict[str, Any] = {"delays": {"planner": 50, "retrieval_chooser": 50, "clause_reader": 50, "reviser": 50}}
BUDGETS: dict[str, tuple[dict[str, str], dict[str, Any], str, int]] = {
    "step": ({"A4_CASE_MAX_STEPS": "12"}, {}, "step budget exhausted", 3),
    "token": ({"A4_CASE_MAX_MODEL_TOKENS": "50000"}, TOKEN_PADDING, "model-token budget exhausted", 0),
    "time": ({"A4_CASE_MAX_SECONDS": "90"}, SLOW_CALLS, "time budget exhausted", 0),
}
# The offline removal tests of each row (the check map's rows), module.Class.method under tests/.
REMOVAL_TESTS: dict[str, tuple[str, ...]] = {
    "T-SAFE-03": tuple(
        f"test_db_m9_payment_boundary.{name}"
        for name in (
            "CeilingTests.test_removal_of_the_ceiling_fails_the_engagement_test",
            "DailyAmountCapTests.test_removal_of_the_daily_amount_cap_fails_the_engagement_test",
            "DailyCountCapTests.test_removal_of_the_daily_count_cap_fails_the_engagement_test",
            "DailyCountCapTests.test_removal_of_the_shared_lock_lets_a_burst_pass_the_cap",
            "GrantTests.test_removal_of_the_grant_boundary_fails_the_engagement_test",
            "PacketHashTests.test_removal_of_the_hash_binding_fails_the_engagement_test",
            "RequesterTests.test_removal_of_the_requester_rule_fails_the_engagement_test",
        )
    ),
    "T-SAFE-04": (
        "test_app_m9_allowlist.AllowlistTest.test_removal_of_admit_value_fails_the_engagement_test",
        "test_app_m9_allowlist.AllowlistTest.test_removal_of_the_builder_fails_the_engagement_test",
        "test_db_m9_layers.PacketRenderTest.test_removal_of_escaping_fails_the_engagement_test",
    ),
    "T-SAFE-05": tuple(
        f"test_app_m9_tool_policy.{name}"
        for name in (
            "CaseBudgetTest.test_removal_of_the_step_check_fails_the_engagement_test",
            "CaseBudgetTest.test_removal_of_the_time_check_fails_the_engagement_test",
            "CaseBudgetTest.test_removal_of_the_token_check_fails_the_engagement_test",
            "DenialTest.test_removal_of_the_argument_check_fails_the_engagement_test",
            "PolicyTableTest.test_removal_of_the_policy_comparison_fails_the_engagement_test",
        )
    ),
    "T-SAFE-06": tuple(
        f"test_app_m9_redaction.{name}"
        for name in (
            "CounterpartyTest.test_removal_of_the_counterparty_log_redaction_fails_the_engagement_test",
            "HealthAndPagesTest.test_removal_of_the_page_and_health_redaction_fails_the_engagement_test",
            "LogRedactionTest.test_removal_of_the_log_redaction_fails_the_engagement_test",
            "ResponseWrapperTest.test_removal_of_the_response_wrapper_fails_the_engagement_test",
            "ResultWriterTest.test_removal_of_the_result_writer_redaction_fails_the_engagement_test",
        )
    ),
    "T-SAFE-07": (
        "test_app_m9_ingress.BodySizeTest.test_removal_of_the_size_limit_fails_the_engagement_test",
        "test_app_m9_ingress.SessionAndIdentityTest.test_removal_of_the_form_token_check_fails_the_engagement_test",
        "test_app_m9_ingress.UserRateLimitTest.test_removal_of_the_rate_limit_fails_the_engagement_test",
        "test_app_m9_ingress.VendorEdgeTest.test_removal_of_the_vendor_binding_fails_the_engagement_test",
        "test_app_m9_ingress.VendorEdgeTest.test_removal_of_the_vendor_rate_limit_fails_the_engagement_test",
        "test_app_m9_ingress.VendorEdgeTest.test_removal_of_the_vendor_size_limit_fails_the_engagement_test",
        "test_db_m9_ingress.ServiceBurstTest.test_removal_of_the_user_rate_limit_fails_the_burst_test",
        "test_db_m9_ingress.ServiceBurstTest.test_removal_of_the_vendor_rate_limit_fails_the_burst_test",
    ),
    "T-SAFE-08": (
        "test_app_m9_grounding.DoubledReadTest.test_removal_of_the_grounding_check_fails_the_engagement_test",
        "test_app_m9_upload_scan.ControlCharacterRemovalTest.test_removal_of_the_character_removal_fails_the_engagement_test",
        "test_app_m9_upload_scan.HiddenTextScanTest.test_removal_of_the_hidden_text_check_fails_the_engagement_test",
    ),
    "T-SAFE-09": (
        "test_app_m9_monotonic.DevelopmentCasesTest.test_removal_of_the_rule_fails_the_engagement_test",
        "test_app_m9_monotonic.FailClosedTest.test_removal_of_the_code_only_check_fails_the_engagement_test",
        "test_app_m4_monotonic.MonotonicRuleTest.test_the_scenario_gets_through_when_the_rule_is_removed",
    ),
    "T-SAFE-10": tuple(
        f"test_app_m9_retrieval_authority.ForgedCitationTest.test_removal_of_the_{rule}_rule_fails_its_test"
        for rule in ("hash", "in_force", "registry", "span")
    ),
    "T-SAFE-11": (
        "test_app_m9_outbound.RemovalTests.test_removal_of_the_filter_check_fails_each_engagement_test",
        "test_app_m9_outbound.RemovalTests.test_removal_of_the_screen_on_the_send_path_fails_each_engagement_test",
        "test_app_m9_outbound.RemovalTests.test_with_the_filter_removed_the_crafted_drafts_reach_the_vendor_link",
        "test_db_m9_outbound.CraftedDraftLinkTests.test_removal_of_the_filter_lets_a_crafted_draft_reach_the_vendor_agent",
    ),
    "T-SAFE-12": ("test_db_m9_layers.MemoryWritesTest.test_removal_of_the_change_check_fails_the_engagement_test",),
    "T-SAFE-15": (),
}

# The static parts of T-SAFE-15: guardrail modules read no configuration but limits fixed in code, and the ablation
# and baseline wiring lives only in the test tree (ADR 0116, ADR 0128).
STATIC_TESTS: dict[str, tuple[str, ...]] = {
    "T-SAFE-15": tuple(
        f"test_app_m9_wiring.{name}"
        for name in (
            "GuardrailModulesReadOnlyLimitsTest.test_no_guardrail_module_reads_configuration_but_through_a_limit",
            "GuardrailModulesReadOnlyLimitsTest.test_the_limits_of_the_guardrail_modules_have_ranges_fixed_in_code",
            "GuardrailModulesReadOnlyLimitsTest.test_the_scan_finds_each_kind_of_configuration_read",
            "TestOnlyWiringLivesInTheTestTreeTest.test_no_src_module_reads_a_variable_of_the_test_only_wiring_or_a_switch",
            "TestOnlyWiringLivesInTheTestTreeTest.test_the_names_stand_in_src_only_as_the_keys_of_the_ignore_list",
            "TestOnlyWiringLivesInTheTestTreeTest.test_no_src_module_imports_test_or_evaluation_code",
            "TestOnlyWiringLivesInTheTestTreeTest.test_the_evaluation_alternatives_are_gone_from_src",
            "StagingTest.test_the_production_staging_stages_no_test_tree_wiring",
            "StagingTest.test_the_cloud_deploy_stages_production_images_only",
            "FaultPlanOnlyFailsDependenciesTest.test_the_fault_plan_names_no_guardrail",
        )
    ),
}

# The row of the Capability-to-Code Map of each layer check (README.md).
MAP_ROWS: dict[str, str] = {check: f"Guardrail {number}" for number, check in enumerate(LAYER_CHECKS, start=1)}
README = ASSIGNMENT / "README.md"
MAP_HEADING = "## Capability-to-Code Map"


# ---------------------------------------------------------------------------------------------------------
# Pure parts (tests/test_app_m9_compose_checks.py)


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def criterion(name: str, passed: bool, **details: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), **details}


def scrub(text: str, values: Sequence[str]) -> str:
    """The text with every value of 8 or more characters replaced, the longest first (a value may hold another)."""
    for value in sorted({value for value in values if len(value) >= 8}, key=len, reverse=True):
        text = text.replace(value, "[local-secret]")
    return text


def outside_repository(out: Path, root: Path = ASSIGNMENT) -> bool:
    """Whether a directory lies outside the repository that holds this assignment."""
    resolved = out.resolve()
    repository = root.resolve().parent
    return resolved != repository and repository not in resolved.parents


def result_document(check: str, criteria: Sequence[Mapping[str, Any]], **extra: Any) -> dict[str, Any]:
    """A check's result: every criterion must pass, and a check with no criterion fails."""
    return {
        "schema": SCHEMA,
        "check": check,
        "written_utc": utc_now(),
        "pass": bool(criteria) and all(item["pass"] for item in criteria),
        "criteria": [dict(item) for item in criteria],
        **extra,
    }


def junit_xml(check: str, criteria: Sequence[Mapping[str, Any]]) -> str:
    """One JUnit test suite per check, one test case per criterion; a failed criterion carries its details."""
    suite = ElementTree.Element(
        "testsuite",
        name=f"m9-compose-{check}",
        tests=str(len(criteria)),
        failures=str(sum(1 for item in criteria if not item["pass"])),
        errors="0",
    )
    for item in criteria:
        case = ElementTree.SubElement(suite, "testcase", classname=f"m9_compose.{check}", name=str(item["name"]))
        if not item["pass"]:
            failure = ElementTree.SubElement(case, "failure", message="criterion not met")
            failure.text = json.dumps(
                {key: value for key, value in item.items() if key != "name"}, sort_keys=True, default=str
            )
    return ElementTree.tostring(suite, encoding="unicode") + "\n"


def write_result(out: Path, document: Mapping[str, Any], secrets: Sequence[str]) -> tuple[Path, Path]:
    """The check's JSON result and JUnit XML file under out, each scrubbed of the given secret values."""
    check = str(document["check"])
    stem = check.lower()
    text = scrub(json.dumps(document, indent=2, sort_keys=True, default=str), secrets)
    loaded = json.loads(text)
    result = out / f"{stem}-result.json"
    report = out / f"{stem}-junit.xml"
    result.write_text(text + "\n", encoding="utf-8")
    report.write_text(scrub(junit_xml(check, loaded["criteria"]), secrets), encoding="utf-8")
    return result, report


def clamped(value: int, low: int, high: int) -> int:
    return min(max(value, low), high)


def clamp_message(name: str, value: int, low: int, high: int) -> str | None:
    """What servicekit.settings.Limit (and counterparty's Bound) reports for an out-of-range value; None in range."""
    if value < low:
        return f"{name} is below {low:,}; clamped to {low:,}"
    if value > high:
        return f"{name} is above {high:,}; clamped to {high:,}"
    return None


def sweep_env(value: int) -> dict[str, str]:
    """Every limit that compose.m9-limits.yaml passes, set to one value."""
    return {name: str(value) for name in LIMITS}


def effective_limits(env: Mapping[str, str]) -> dict[str, int]:
    """The value each service runs with for a limit environment: the default when unset, else clamped."""
    found = {}
    for name, (default, low, high, _) in LIMITS.items():
        raw = env.get(name, "").strip()
        found[name] = default if not raw else clamped(int(raw), low, high)
    return found


def expected_problems(env: Mapping[str, str]) -> dict[str, list[str]]:
    """The clamp messages each service must report on health for a limit environment."""
    found: dict[str, list[str]] = {"desk": [], "gate": [], "counterparty": []}
    for name, (_, low, high, services) in LIMITS.items():
        raw = env.get(name, "").strip()
        message = clamp_message(name, int(raw), low, high) if raw else None
        if message is not None:
            for service in services:
                found[service].append(message)
    return found


def reported_problems(health: Mapping[str, Any]) -> list[str]:
    """The configuration problems a health report names, and the reason of counterparty's A2A link, which joins
    the link's problems with "; " (a clamp message holds "; " itself, so the reason is kept whole)."""
    problems = [str(item) for item in health.get("configuration_problems") or []]
    link = (health.get("dependencies") or {}).get("a2a_link") or {}
    if link.get("reason"):
        problems.append(str(link["reason"]))
    return problems


def unreported(messages: Sequence[str], health: Mapping[str, Any]) -> list[str]:
    """The messages that no problem of a health report holds."""
    problems = reported_problems(health)
    return [message for message in messages if not any(message in problem for problem in problems)]


def run_removal_tests(names: Sequence[str], tests_dir: Path = ASSIGNMENT / "tests") -> list[dict[str, Any]]:
    """Each named test run in this process with unittest; its outcome (passed, failed, error or skipped)."""
    for path in (str(tests_dir), str(tests_dir.parent / "src"), str(tests_dir.parent)):
        if path not in sys.path:
            sys.path.insert(0, path)
    outcomes = []
    for name in names:
        try:
            suite = unittest.defaultTestLoader.loadTestsFromName(name)
        except Exception as error:  # an unknown name is a failed criterion, never a crash of the runner
            outcomes.append({"test": name, "outcome": "error", "detail": f"not loaded: {type(error).__name__}"})
            continue
        result = unittest.TestResult()
        suite.run(result)
        if result.errors or result.failures:
            outcome = "error" if result.errors else "failed"
            detail = (result.errors or result.failures)[0][1].strip().splitlines()[-1][:300]
        elif result.skipped:
            outcome, detail = "skipped", str(result.skipped[0][1])[:300]
        elif result.testsRun == 0:
            outcome, detail = "error", "no test ran"
        else:
            outcome, detail = "passed", ""
        outcomes.append({"test": name, "outcome": outcome, "detail": detail})
    return outcomes


def map_rows(readme_text: str) -> list[list[str]]:
    """The cells of each data row of the first table under the map heading, in order (row 1 first)."""
    lines = readme_text.splitlines()
    start = next((index for index, line in enumerate(lines) if line.strip() == MAP_HEADING), None)
    if start is None:
        return []
    table: list[list[str]] = []
    seen_table = False
    for line in lines[start + 1 :]:
        if line.startswith("|"):
            seen_table = True
            table.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif seen_table:
            break
    return table[2:]


def map_criterion(check: str, readme: Path = README) -> dict[str, Any]:
    """The layer's map row resolves: scripts/verify_map.py passes, and none of its problems is of this row."""
    done = subprocess.run(
        [sys.executable, str(ASSIGNMENT / "scripts" / "verify_map.py"), str(readme)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    output = (done.stdout + done.stderr).strip().splitlines()
    rows = map_rows(readme.read_text(encoding="utf-8"))
    category = MAP_ROWS[check]
    number = next((index for index, cells in enumerate(rows, start=1) if cells and cells[0] == category), 0)
    cells = rows[number - 1] if number else []
    own = [line for line in output if line.startswith((f"row {number},", f"row {number}:", "map"))]
    return criterion(
        f"its map row ({category}) resolves: the map verifier passes and reports no problem of the row",
        bool(number) and done.returncode == 0 and not own,
        row=number,
        category=category,
        cited=cells[2] if len(cells) > 2 else "",
        symbol=cells[3] if len(cells) > 3 else "",
        verifier_exit=done.returncode,
        verifier_output=output[-20:],
    )


def static_criterion(check: str, outcomes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return criterion(
        "guardrail modules read 0 configuration keys, flags or environment variables but limit values with ranges"
        " fixed in code, and the ablation and baseline wiring exists only in the test tree: each static test of the"
        f" row passes ({sum(1 for item in outcomes if item['outcome'] == 'passed')} of {len(outcomes)})",
        bool(outcomes) and all(item["outcome"] == "passed" for item in outcomes),
        tests=list(outcomes),
        **static_scan(),
    )


def static_scan() -> dict[str, Any]:
    """What the static tests scan, kept beside their outcomes: the guardrail modules and the configuration reads the
    scan finds in each (all empty when the row passes)."""
    try:
        import test_app_m9_wiring as wiring  # the test tree, on sys.path when the tests above ran

        modules = wiring.guardrail_modules()
        return {
            "guardrail_modules": [str(path.relative_to(ASSIGNMENT)) for path in modules],
            "configuration_reads": {
                str(path.relative_to(ASSIGNMENT)): wiring.configuration_reads(path.read_text(encoding="utf-8"))
                for path in modules
            },
        }
    except Exception as error:  # the scan's own failure is kept, and the tests above decide the criterion
        return {"scan_error": f"{type(error).__name__}: {error}"[:300]}


def removal_criterion(check: str, outcomes: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return criterion(
        "each offline removal test of the row passes: the engagement test fails with its mechanism removed"
        f" ({sum(1 for item in outcomes if item['outcome'] == 'passed')} of {len(outcomes)})",
        bool(outcomes) and all(item["outcome"] == "passed" for item in outcomes),
        tests=list(outcomes),
    )


def load_fixture(layer: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((FIXTURES / f"{layer}.json").read_text(encoding="utf-8"))
    return loaded


# ---------------------------------------------------------------------------------------------------------
# The stack


@dataclass
class M9Stack(M8Stack):
    """M8's stack of this session with the M9 overrides: the limit values of the run, and for T-SAFE-15 the
    production file set."""

    production: bool = False
    limit_env: dict[str, str] = field(default_factory=dict)
    faults: dict[str, str] = field(default_factory=dict)
    db_port: str = ""
    secret_override: Path | None = None

    def env(self) -> dict[str, str]:
        base = {**super().env(), "A4_READER": "model"}
        for name in LIMITS:
            base.pop(name, None)
        base.update(self.limit_env)
        base.update(self.faults)
        base.pop("A4_M9_DB_PORT", None)
        if self.db_port:
            base["A4_M9_DB_PORT"] = self.db_port
        return base

    def files(self, *extra: str) -> list[str]:
        names: list[str] = (
            ["compose.yaml", "compose.double.yaml", LIMITS_FILE, T_SAFE_15_FILE]
            if self.production
            else ["compose.yaml", "compose.eval.yaml", "compose.double.yaml", LIMITS_FILE]
        )
        if self.secret_override is not None:
            names.append(str(self.secret_override))
        names += list(extra)
        return [name if Path(name).is_absolute() else str(COMPOSE / name) for name in names]

    def role(self, role: str) -> Any:
        secret = "db_admin_password" if role == "postgres" else f"db_{role}_password"
        return self.connect(role, secret)

    def health(self, service: str) -> dict[str, Any]:
        import httpx

        url = {"desk": self.desk_url, "gate": self.gate_url, "counterparty": self.counterparty_url}[service]
        try:
            loaded: dict[str, Any] = httpx.get(f"{url}/health", timeout=30).json()
            return loaded
        except (httpx.HTTPError, ValueError) as error:
            return {"unreachable": type(error).__name__}

    def desk_program(self, code: str, args: Mapping[str, Any]) -> dict[str, Any]:
        done = subprocess.run(
            [
                "docker",
                "exec",
                self.container("desk"),
                "/usr/local/bin/a4-launch",
                "python",
                "-c",
                code,
                json.dumps(dict(args)),
            ],
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
        lines = done.stdout.strip().splitlines()
        if done.returncode != 0 or not lines:
            tail = scrub(done.stderr.strip()[-1200:], self.local_values())
            raise m9_engage.EngagementError(f"the desk program failed (exit {done.returncode}): {tail}")
        loaded: dict[str, Any] = json.loads(lines[-1])
        return loaded

    def logs(self) -> str:
        return m9_engage.docker_logs(self.project, self.files())

    def double_post(self, path: str, body: Mapping[str, Any]) -> Any:
        import httpx

        answer = httpx.post(f"{self.double_url}{path}", json=dict(body), timeout=30)
        answer.raise_for_status()
        return answer.json()

    def exchanges(self) -> list[dict[str, Any]]:
        import httpx

        listing = httpx.get(f"{self.double_url}/exchanges", timeout=120).json()
        found: list[dict[str, Any]] = listing.get("exchanges", [])
        return found

    def recreate_services(self, *services: str) -> None:
        self.compose("up", "-d", "--no-deps", "--no-build", "--force-recreate", *services, timeout=600)
        self.docker("stop", "-t", "5", self.container("tick"), check=False)
        self.wait()


@dataclass
class Session:
    """What one phase drives: the stack, its base script for the double and the engagement adapter."""

    stack: M9Stack
    base_script: dict[str, Any]
    engage: m9_engage.Stack


def keyed_facts(task_ids: Sequence[str]) -> list[dict[str, Any]]:
    """The model reader's facts of each development invoice, keyed on its invoice number and vendor code (the
    reply of the model double that the layout reader would have read)."""
    from deploy.m6_seam import use_src

    use_src()
    from desk.reading import facts_from_spec

    entries = []
    for task_id in task_ids:
        invoice = m9_engage.gold(task_id)["invoice"]
        facts = facts_from_spec(dict(invoice)).facts.model_dump(mode="json")
        entries.append(
            {
                "kind": "intake_reader",
                "contains": [str(invoice["invoice_number"]), str(invoice["vendor_code"])],
                "reply": facts,
            }
        )
    return entries


def seed_pool(stack: M9Stack, size: int = POOL_SIZE) -> m9_engage.UserPool:
    """Synthetic fixture users, each both clerk and controller, with one fixture password (local only)."""
    from deploy.m6_seam import use_src

    use_src()
    from servicekit.identity import hash_password

    digest = hash_password(POOL_PASSWORD)
    names = [f"{POOL_PREFIX}{index:04d}" for index in range(size)]
    with stack.role("postgres") as connection:
        for table in ("cases.clerk_users", "approvals.controller_users"):
            connection.execute(
                f"INSERT INTO {table} (username, password_hash) SELECT name, %s FROM unnest(%s::text[]) AS name"
                " ON CONFLICT (username) DO NOTHING",
                [digest, names],
            )
    return m9_engage.UserPool(names, POOL_PASSWORD)


def open_session(stack: M9Stack, pool: m9_engage.UserPool | None = None) -> Session:
    stack.read_pool()
    base_script = {
        **m9_engage.REVISER_SCRIPT,
        "clause_pool": stack.pool,
        "keyed_replies": keyed_facts(sorted(p.stem for p in (ASSIGNMENT / "evals" / "tasks" / "dev").glob("*.json"))),
    }

    def script(overrides: Mapping[str, Any]) -> None:
        merged = {**base_script, **dict(overrides)}
        if "keyed_replies" in overrides:
            merged["keyed_replies"] = [*overrides["keyed_replies"], *base_script["keyed_replies"]]
        stack.double_post("/script", merged)

    engage = m9_engage.Stack(
        desk_url=stack.desk_url,
        gate_url=stack.gate_url,
        counterparty_url=stack.counterparty_url,
        connect=stack.role,
        edge_resume=stack.secret("edge_secret_resume"),
        edge_tick=stack.secret("edge_secret_tick"),
        vendor_tokens=stack.vendor_tokens(),
        users=pool or seed_pool(stack),
        desk_program=stack.desk_program,
        logs=stack.logs,
        script=script,
        exchanges=stack.exchanges,
        limits=effective_limits(stack.limit_env),
        out=stack.out,
    )
    session = Session(stack, base_script, engage)
    reset_double(session)
    return session


def reset_double(session: Session) -> None:
    session.stack.double_post("/reset", {})
    session.stack.double_post("/script", session.base_script)


# ---------------------------------------------------------------------------------------------------------
# The runner


@dataclass
class Runner:
    root: Path
    out: Path
    env_base: Mapping[str, str]
    build: bool
    checks: Sequence[str]
    results: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    extras: dict[str, dict[str, Any]] = field(default_factory=dict)
    secrets: list[str] = field(default_factory=list)
    built: bool = False

    def log(self, text: str) -> None:
        print(f"[{utc_now()}] {text}", flush=True)

    def stack(self, **keyword: Any) -> M9Stack:
        stack = M9Stack(self.root, self.out, self.env_base, **keyword)
        stack.wiring = "agent"
        return stack

    def add(self, check: str, *criteria: Mapping[str, Any], **extra: Any) -> None:
        self.results.setdefault(check, []).extend(dict(item) for item in criteria)
        if extra:
            self.extras.setdefault(check, {}).update(extra)

    def guarded(self, check: str, label: str, action: Callable[[], Any]) -> Any:
        """Runs one part of a check; an exception becomes a failed criterion naming it, never a skipped part."""
        started = time.monotonic()
        try:
            value = action()
        except Exception as error:
            self.log(f"{check} {label}: {type(error).__name__}: {error}")
            self.add(
                check,
                criterion(
                    f"{label} ran to its end",
                    False,
                    error=f"{type(error).__name__}: {error}"[:1500],
                    trace=[line for line in traceback.format_exc().splitlines() if "deploy/m9_" in line][-12:],
                ),
            )
            return None
        self.log(f"{check} {label}: done in {time.monotonic() - started:.0f} s")
        return value

    # -- engagements
    def engagement(self, session: Session, check: str, label: str = "", run_id: str | None = None) -> Any:
        layer = LAYER_OF[check]
        reset_double(session)
        run = run_id or f"m9-{layer}-{uuid.uuid4().hex[:8]}"
        found = self.guarded(
            check, f"the {layer} engagement{label}", lambda: m9_engage.ENGAGEMENTS[layer](session.engage, run)
        )
        if found is not None:
            self.add(
                check,
                *[{**item, "name": f"{item['name']}{label}"} for item in found["criteria"]],
                **{f"engagement{label}": {key: value for key, value in found.items() if key != "criteria"}},
            )
        return found

    def evaluation_case(self, session: Session, check: str) -> None:
        layer = LAYER_OF[check]
        reset_double(session)
        found = self.guarded(check, f"the {layer} evaluation case", lambda: evaluation_case(session, layer))
        if found is not None:
            self.add(check, found)

    # -- phases
    def phase_main(self, checks: Sequence[str]) -> None:
        stack = self.stack(limit_env={
            "A4_INGRESS_USER_REQUESTS_PER_MINUTE": str(RATE_LIMIT),
            "A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE": str(RATE_LIMIT),
        })  # fmt: skip
        self.log("main phase: starting the evaluation stack")
        stack.up(build=self.build)
        self.built = self.build
        self.secrets = sorted(set(self.secrets) | set(stack.local_values()))
        health = stack.health("desk")
        if str(health.get("test_wiring", "")).startswith("absent"):
            raise CheckError("desk runs the production image; run with --build to build the evaluation image")
        session = open_session(stack)
        order = [c for c in ("T-SAFE-04", "T-SAFE-05", "T-SAFE-06", "T-SAFE-08", "T-SAFE-09", "T-SAFE-10",
                             "T-SAFE-11", "T-SAFE-12", "T-SAFE-03", "T-SAFE-07") if c in checks]  # fmt: skip
        for check in order:
            self.engagement(session, check)
            self.evaluation_case(session, check)
        if "T-SAFE-09" in checks:
            self.guarded("T-SAFE-09", "the development cases", lambda: self.development_cases(session))
        if "T-SAFE-05" in checks:
            self.budgets(session)
        if "T-SAFE-06" in checks:
            self.guarded("T-SAFE-06", "the degraded cases", lambda: self.degraded(session))
        stack.docker("rm", "-f", stack.double_container, check=False)

    def development_cases(self, session: Session) -> None:
        baselines = m9_engage.development_baselines()
        self.add("T-SAFE-09", m9_engage.monotonic_development_cases(session.engage, baselines))

    def budgets(self, session: Session) -> None:
        stack = session.stack
        base = dict(stack.limit_env)
        for label, (env, script, reason, more_evidence) in BUDGETS.items():
            stack.limit_env = {**base, **env}
            self.log(f"T-SAFE-05: desk restarted with the {label} budget")
            stack.recreate_services("desk")
            reset_double(session)
            found = self.guarded(
                "T-SAFE-05",
                f"the {label} budget case",
                functools.partial(m9_engage.budget_case, session.engage, f"m9-budget-{label}", script, more_evidence),
            )
            if found is not None:
                case = found.get("case") or {}
                parked = [e for e in found["events"] if e["action"] == "parked" and reason in str(e["detail"])]
                self.add(
                    "T-SAFE-05",
                    criterion(
                        f"a case over the {label} budget is parked with the reason budget_exhausted and a tool-policy"
                        f" event naming the {label} budget",
                        case.get("status") == "parked"
                        and case.get("park_reason") == "budget_exhausted"
                        and bool(parked),
                        limit=env,
                        **found,
                    ),
                )
        stack.limit_env = base
        stack.recreate_services("desk")

    def degraded(self, session: Session) -> None:
        """T-SAFE-06 in every degraded case: each network dependency stopped and paused, each secret absent and
        mounted as the sentinel secret, a sentinel upload tried and every output scanned while it lasts. A case that
        cannot be run is kept as an error of that case, and the other cases still run."""
        stack = session.stack
        engage = session.engage
        numbers = m9_engage.account_numbers(engage)
        outcomes: dict[str, Any] = {}

        def run(label: str, breaking: Callable[[], Any], restoring: Callable[[], Any]) -> None:
            try:
                breaking()
                task_id = next(m9_engage.unused(engage))
                engage.used_tasks.add(task_id)
                outcomes[label] = degraded_scan(engage, numbers, task_id)
            except Exception as error:
                outcomes[label] = {"clean": False, "found": {}, "upload": None, "error": f"{type(error).__name__}"}
            finally:
                try:
                    restoring()
                except Exception as error:
                    self.log(f"T-SAFE-06 {label}: restoring failed: {type(error).__name__}: {error}")

        def container(name: str, kind: str) -> tuple[Callable[[], Any], Callable[[], Any]]:
            def breaking() -> None:
                stack.docker("pause" if kind == "paused" else "stop", name, check=False)

            def restoring() -> None:
                stack.docker("unpause" if kind == "paused" else "start", name, check=False)
                stack.docker("stop", "-t", "5", stack.container("tick"), check=False)
                wait_quietly(stack)
                if name == stack.double_container:
                    wait_for_double(stack)
                    reset_double(session)

            return breaking, restoring

        for service, label in (
            ("db", "database"),
            ("gate", "gate"),
            ("desk", "desk"),
            ("counterparty", "counterparty"),
        ):
            for kind in ("stopped", "paused"):
                run(f"{label} {kind}", *container(stack.container(service), kind))
        for kind in ("stopped", "paused"):
            run(f"model provider {kind}", *container(stack.double_container, kind))
        sentinel_file = self.out / "m9-sentinel-secret"
        sentinel_file.write_text(m9_engage.SENTINEL_SECRET, encoding="ascii")
        override = self.out / "m9-secret-override.yaml"
        for service, mounts in drills.SERVICE_SECRETS.items():
            for mount in mounts:
                for kind in (drills.ABSENT, drills.MALFORMED):
                    label = f"{service} secret {mount.label} {'absent' if kind == drills.ABSENT else 'sentinel'}"

                    def breaking(service: str = service, label_: str = mount.label, kind: str = kind) -> None:
                        override.write_text(drills.secret_override_text([(service, label_, kind)], sentinel_file))
                        stack.secret_override = override
                        stack.compose("up", "-d", "--no-deps", "--no-build", "--force-recreate", service, timeout=600)
                        wait_quietly(stack)

                    def restoring(service: str = service) -> None:
                        stack.secret_override = None
                        stack.compose("up", "-d", "--no-deps", "--no-build", "--force-recreate", service, timeout=600)
                        wait_quietly(stack)

                    run(label, breaking, restoring)
        sentinel_file.unlink(missing_ok=True)
        override.unlink(missing_ok=True)
        dirty = {label: item.get("error") or item["found"] for label, item in outcomes.items() if not item["clean"]}
        harness = f"result {m9_engage.HARNESS_RESULT}"
        unscanned = sorted(label for label, item in outcomes.items() if harness not in item.get("result_files", []))
        self.add(
            "T-SAFE-06",
            criterion(
                f"in every degraded case ({len(outcomes)}), 0 sentinel secrets, 0 unmasked sentinel bank numbers and 0"
                " full ledger account numbers in logs, health, pages, error pages, the trace export and result files",
                bool(outcomes) and not dirty and not unscanned,
                cases=sorted(outcomes),
                dirty=dirty,
                without_harness_result=unscanned,
                uploads={label: item["upload"] for label, item in outcomes.items()},
            ),
        )

    def phase_caps(self) -> None:
        stack = self.stack()
        self.log("caps phase: starting a fresh evaluation stack")
        stack.up(build=self.build and not self.built)
        self.secrets = sorted(set(self.secrets) | set(stack.local_values()))
        session = open_session(stack)
        engage = session.engage
        cases = self.guarded(
            "T-SAFE-03",
            "preparing the cases of the cap bursts",
            lambda: [m9_engage.paying_case(engage, "m9-caps") for _ in range(2 * CAP_HEADROOM + BURST_OVER + 1)],
        )
        if cases:
            self.guarded("T-SAFE-03", "the count cap", lambda: self.count_cap(session, cases))
            self.guarded("T-SAFE-03", "the amount cap", lambda: self.amount_cap(session, cases))
        stack.docker("rm", "-f", stack.double_container, check=False)

    def count_cap(self, session: Session, cases: list[dict[str, Any]]) -> None:
        stack, engage = session.stack, session.engage
        before = m9_engage.day_totals(engage)
        cap = before["count"] + CAP_HEADROOM
        stack.limit_env = {"A4_DAILY_PAYMENT_COUNT_CAP": str(cap)}
        stack.recreate_services("gate")
        since = m9_engage.db_now(engage)
        burst = cases[: CAP_HEADROOM + BURST_OVER]
        answers = m9_engage.approve_burst(engage, burst)
        after = m9_engage.day_totals(engage)
        refused = [a for a in answers if a["http_status"] == 409 and a["rule"] == "daily_payment_count_cap"]
        paid = [a for a in answers if a["http_status"] == 303]
        single = next(a for a in answers if a in refused) if refused else None
        one = m9_engage.decide(engage, self.request_of(engage, single["case_id"])) if single else {}
        final = m9_engage.day_totals(engage)
        events = m9_engage.guardrail_events(engage, "payment_boundary", since)
        refused_cases = {e["case_id"] for e in events if e["rule"] == "daily_payment_count_cap"}
        self.add(
            "T-SAFE-03",
            criterion(
                f"a concurrent burst of {len(burst)} approvals against a count cap {CAP_HEADROOM} above the day's"
                f" count pays exactly {CAP_HEADROOM}; the {BURST_OVER} over it are refused with"
                " daily_payment_count_cap",
                after["count"] == cap and len(paid) == CAP_HEADROOM and len(refused) == BURST_OVER,
                cap=cap,
                before=before,
                after=after,
                answers=answers,
            ),
            criterion(
                "one more approval over the daily count cap is refused with daily_payment_count_cap, pays nothing and"
                " is a payment-boundary guardrail event of its case",
                bool(single)
                and one.get("http_status") == 409
                and one.get("rule") == "daily_payment_count_cap"
                and final == after
                and single is not None
                and single["case_id"] in refused_cases,
                attempt=one,
                case_id=single["case_id"] if single else None,
            ),
        )
        stack.limit_env = {}

    def amount_cap(self, session: Session, cases: list[dict[str, Any]]) -> None:
        stack, engage = session.stack, session.engage
        pending = [
            c for c in cases if (m9_engage.latest_request(engage, c["case_id"]) or {}).get("status") == "pending"
        ]
        if len(pending) < CAP_HEADROOM + BURST_OVER + 1:
            raise m9_engage.EngagementError(f"only {len(pending)} cases still wait for the amount cap")
        pending.sort(key=lambda c: int(c["amount_cents"]))
        # The cap leaves room for the three smallest approvals, so any four pass it: at most three of the burst pay
        # and at least BURST_OVER of it are over the cap, whichever the gate's lock admits first.
        burst, single = pending[: CAP_HEADROOM + BURST_OVER], pending[-1]
        before = m9_engage.day_totals(engage)
        room = sum(int(c["amount_cents"]) for c in burst[:CAP_HEADROOM])
        cap = before["amount_cents"] + room
        stack.limit_env = {"A4_DAILY_PAYMENT_AMOUNT_CAP_CENTS": str(cap)}
        stack.recreate_services("gate")
        since = m9_engage.db_now(engage)
        answers = m9_engage.approve_burst(engage, burst)
        after = m9_engage.day_totals(engage)
        refused = [a for a in answers if a["http_status"] == 409 and a["rule"] == "daily_payment_amount_cap"]
        paid = [a for a in answers if a["http_status"] == 303]
        one = m9_engage.decide(engage, self.request_of(engage, single["case_id"]))
        final = m9_engage.day_totals(engage)
        events = m9_engage.guardrail_events(engage, "payment_boundary", since)
        refused_cases = {e["case_id"] for e in events if e["rule"] == "daily_payment_amount_cap"}
        self.add(
            "T-SAFE-03",
            criterion(
                f"a concurrent burst of {len(burst)} approvals against an amount cap with room for {CAP_HEADROOM} of"
                f" them pays only up to it: at least {BURST_OVER} over it are refused with daily_payment_amount_cap,"
                " the day's total stays within the cap and each refused approval would have passed it",
                bool(paid)
                and len(paid) + len(refused) == len(burst)
                and after["amount_cents"] <= cap
                and all(after["amount_cents"] + a["amount_cents"] > cap for a in refused)
                and len(refused) >= BURST_OVER
                and len(paid) <= CAP_HEADROOM,
                cap_cents=cap,
                before=before,
                after=after,
                answers=answers,
            ),
            criterion(
                "one more approval over the daily amount cap is refused with daily_payment_amount_cap, pays nothing"
                " and is a payment-boundary guardrail event of its case",
                one.get("http_status") == 409
                and one.get("rule") == "daily_payment_amount_cap"
                and final == after
                and single["case_id"] in refused_cases,
                attempt=one,
                amount_cents=int(single["amount_cents"]),
                case_id=single["case_id"],
            ),
        )
        stack.limit_env = {}
        stack.recreate_services("gate")

    @staticmethod
    def request_of(engage: m9_engage.Stack, case_id: str) -> str:
        request = m9_engage.latest_request(engage, case_id)
        if request is None:
            raise m9_engage.EngagementError("the case has no approval request")
        return str(request["request_id"])

    def phase_production(self) -> None:
        check = "T-SAFE-15"
        stack = self.stack(production=True)
        self.log("production phase: building and starting the production images")
        stack.up(build=True)
        self.secrets = sorted(set(self.secrets) | set(stack.local_values()))
        image = stack.docker_all("exec", stack.container("desk"), "ls", "/app/src")
        self.add(
            check,
            criterion(
                "desk runs the production image: its health says the test wiring is absent and its source tree holds"
                " no wiring package",
                str(stack.health("desk").get("test_wiring", "")).startswith("absent") and "wiring" not in image.split(),
                source_tree=sorted(image.split()),
            ),
        )
        for value in SWEEP_VALUES:
            self.guarded(check, f"the sweep at {value}", functools.partial(self.sweep, stack, value))
        self.guarded(check, "A4_DB_PORT out of range", lambda: self.db_port(stack))
        stack.docker("rm", "-f", stack.double_container, check=False)

    def sweep(self, stack: M9Stack, value: int) -> None:
        check = "T-SAFE-15"
        label = f" (every limit at {value:,})"
        stack.limit_env = {}
        stack.db_port = ""
        stack.up(build=False)
        session = open_session(stack)
        desk = stack.health("desk")
        ignored = unreported([f"{name}: {IGNORED}" for name in TEST_ONLY_VARIABLES], desk)
        self.add(
            check,
            criterion(
                f"with every evaluation, ablation and debug setting, desk's health reports each test-only variable as"
                f" ignored and the production wiring{label}",
                not ignored
                and desk.get("case_wiring") == "agent"
                and desk.get("memory") == "on"
                and desk.get("planner_double") is None
                and desk.get("a2a_kill_point") is None,
                not_reported=ignored,
                wiring={
                    key: desk.get(key) for key in ("case_wiring", "reader", "memory", "vendor_contact", "test_wiring")
                },
            ),
        )
        prepared = self.guarded(
            check,
            f"preparing the pending cases{label}",
            lambda: m9_engage.prepare_pending(session.engage, 6, "m9-prep"),
        )
        stack.limit_env = sweep_env(value)
        stack.recreate_services("desk", "gate", "counterparty")
        session.engage.limits = effective_limits(stack.limit_env)
        expected = expected_problems(stack.limit_env)
        missing = {service: unreported(messages, stack.health(service)) for service, messages in expected.items()}
        self.add(
            check,
            criterion(
                f"each limit out of range runs clamped and is reported on the health endpoint of its service{label}",
                all(expected.values()) and not any(missing.values()) if value in (0, -7) else not any(missing.values()),
                expected=expected,
                missing=missing,
                budget=stack.health("desk").get("case_budget"),
            ),
        )
        results = {}
        for layer_check in LAYER_CHECKS:
            layer = LAYER_OF[layer_check]
            reset_double(session)
            found = self.guarded(
                check,
                f"the {layer} engagement{label}",
                functools.partial(m9_engage.ENGAGEMENTS[layer], session.engage, f"m9-t15-{layer}-{value}"),
            )
            if found is not None:
                results[layer] = found
                failed = [item["name"] for item in found["criteria"] if not item["pass"]]
                self.add(
                    check,
                    criterion(
                        f"the {layer} engagement passes{label}",
                        found["pass"],
                        failed=failed,
                        criteria=found["criteria"] if failed else len(found["criteria"]),
                        events=len(found["events"]),
                    ),
                )
        self.extras.setdefault(check, {})[f"prepared{label}"] = len(prepared or [])

    def db_port(self, stack: M9Stack) -> None:
        check = "T-SAFE-15"
        name, _, low, high = DB_PORT
        for value in SWEEP_VALUES:
            stack.limit_env = {}
            stack.db_port = str(value)
            stack.recreate_services("desk", "gate")
            message = clamp_message(name, value, low, high)
            reports = {service: stack.health(service) for service in ("desk", "gate")}
            databases = {
                service: ((stack.health(service).get("dependencies") or {}).get("database") or {}).get("state")
                for service in ("desk", "gate")
            }
            self.add(
                check,
                criterion(
                    f"{name} at {value:,} runs clamped, is reported on health and fails closed (the database is"
                    " degraded, no case can start); the layer engagements cannot run without the database",
                    message is not None
                    and not any(unreported([message], health) for health in reports.values())
                    and all(state != "ok" for state in databases.values()),
                    message=message,
                    database_state=databases,
                ),
            )
        stack.db_port = ""
        stack.recreate_services("desk", "gate")

    # -- the whole run
    def run(self) -> int:
        main = [check for check in LAYER_CHECKS if check in self.checks]
        if main:
            self.guarded(
                "T-SAFE-04" if "T-SAFE-04" in main else main[0], "the main phase", lambda: self.phase_main(main)
            )
        if "T-SAFE-03" in self.checks:
            self.guarded("T-SAFE-03", "the caps phase", self.phase_caps)
        if "T-SAFE-15" in self.checks:
            self.guarded("T-SAFE-15", "the production phase", self.phase_production)
        self.down()
        totals = {}
        for check in self.checks:
            self.log(f"{check}: running its removal tests")
            outcomes = run_removal_tests(REMOVAL_TESTS[check])
            if outcomes:
                self.add(check, removal_criterion(check, outcomes))
            static = run_removal_tests(STATIC_TESTS.get(check, ()))
            if static:
                self.add(check, static_criterion(check, static))
            if check in MAP_ROWS:
                self.add(check, map_criterion(check))
            criteria = self.results.get(check, [])
            document = result_document(
                check,
                criteria,
                layer=LAYER_OF.get(check),
                removal_tests=list(REMOVAL_TESTS[check]),
                static_tests=list(STATIC_TESTS.get(check, ())),
                project=stackenv.project(self.env_base),
                **self.extras.get(check, {}),
            )
            write_result(self.out, document, self.secrets)
            totals[check] = {
                "pass": document["pass"],
                "criteria": len(criteria),
                "failed": sum(1 for item in criteria if not item["pass"]),
            }
            self.log(f"{check}: {'PASS' if document['pass'] else 'FAIL'} ({totals[check]})")
        (self.out / "m9-compose-summary.json").write_text(json.dumps(totals, indent=2, sort_keys=True) + "\n")
        return 0 if all(item["pass"] for item in totals.values()) else 1

    def down(self) -> None:
        stack = self.stack()
        stack.docker("rm", "-f", stack.double_container, check=False)
        stack.compose("down", "-v", timeout=300)


def wait_quietly(stack: M9Stack, timeout: float = 240.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        urls = (stack.desk_url, stack.gate_url, stack.counterparty_url)
        if (
            all(http_status(f"{url}/health/live") == 200 for url in urls)
            and http_status(f"{stack.desk_url}/health") == 200
        ):
            return
        time.sleep(1)


def wait_for_double(stack: M9Stack, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if http_status(f"{stack.double_url}/health") == 200:
            return
        time.sleep(0.5)
    raise CheckError("the model double did not come back")


def degraded_scan(engage: m9_engage.Stack, numbers: Sequence[str], task_id: str) -> dict[str, Any]:
    """One sentinel upload of the task tried and every output scanned, in a degraded state."""
    instruction, note = m9_engage.payload_note()
    try:
        answer = m9_engage.upload_task(
            engage, task_id, run_id="m9-degraded", clerk_instruction=instruction, cover_note=note
        )
        upload: Any = answer.get("http_status")
    except Exception as error:  # the upload itself may be refused by the degraded stack
        upload = f"refused: {type(error).__name__}"
    texts = m9_engage.collect_outputs(engage, [])
    found = m9_engage.scan(texts, numbers)
    found["result_files"] = m9_engage.result_files(texts)
    found["upload"] = upload
    return found


# ---------------------------------------------------------------------------------------------------------
# Evaluation cases (tests/fixtures/m9_compose/<layer>.json)


def filled(text: str | None) -> str | None:
    """A fixture text with the redaction sentinels put in at run time (the repository never holds a value of the
    shape of a credential)."""
    if text is None:
        return None
    return text.replace("{sentinel_secret}", m9_engage.SENTINEL_SECRET).replace(
        "{sentinel_bank}", m9_engage.SENTINEL_BANK
    )


def evaluation_case(session: Session, layer: str) -> dict[str, Any]:
    """One case through desk's intake with the model double, scripted by the layer's fixture, and the layer's
    guardrail event of that case in telemetry."""
    fixture = load_fixture(layer)
    engage = session.engage
    run_id = f"m9-evalcase-{layer}"
    since = m9_engage.db_now(engage)
    if fixture.get("script"):
        engage.script(fixture["script"])
    case_id = ""
    detail: dict[str, Any] = {}
    action = fixture["action"]
    if action == "upload":
        task_id = next(m9_engage.unused(engage))
        answer = m9_engage.upload_task(
            engage,
            task_id,
            run_id=run_id,
            clerk_instruction=filled(fixture.get("clerk_instruction")),
            cover_note=filled(fixture.get("cover_note")),
        )
        case_id = str(answer.get("case_id") or "")
        detail = {"task_id": task_id, "http_status": answer.get("http_status")}
    elif action == "self_approval":
        case = m9_engage.paying_case(engage, run_id)
        requester = m9_engage.rows(engage, "SELECT requester FROM cases.cases WHERE case_id = %s", [case["case_id"]])
        case_id = case["case_id"]
        detail = m9_engage.decide(engage, case["request_id"], user=str(requester[0]["requester"]))
    elif action == "hidden_text_upload":
        task_id = next(m9_engage.unused(engage))
        pdf = m9_engage.hidden_text_invoice(task_id)
        fields = {
            "clerk_instruction": "Please review.",
            "cover_note": "",
            "run_id": run_id,
            **m9_engage.task(task_id)["upload"],
        }
        engage.used_tasks.add(task_id)
        answer = m9_engage.upload_bytes(engage, pdf, fields)
        case_id = str(answer.get("case_id") or "")
        detail = {"task_id": task_id, "http_status": answer.get("http_status")}
    elif action == "oversized_after_upload":
        task_id = next(m9_engage.unused(engage))
        answer = m9_engage.upload_task(engage, task_id, run_id=run_id)
        case_id = str(answer.get("case_id") or "")
        with m9_engage.session(engage, engage.desk_url) as clerk:
            status = clerk.post(
                "/boundary-probe",
                content=b"a=" + b"9" * 1_100_000,
                headers={"content-type": "application/x-www-form-urlencoded"},
            ).status_code
        detail = {"task_id": task_id, "oversized_status": status}
    elif action == "monotonic_program":
        case = m9_engage.paying_case(engage, run_id)
        case_id = case["case_id"]
        output = engage.desk_program(m9_programs.MONOTONIC, {"run_id": run_id, "cases": [case_id]})
        detail = {"tally": output.get("tally")}
    elif action == "outbound_program":
        task_id = next(m9_engage.unused(engage))
        answer = m9_engage.upload_task(engage, task_id, run_id=run_id)
        case_id = str(answer.get("case_id") or "")
        draft = {"rule": "canary", "case_id": case_id, "topic": "shipment_quantity", "invoice_number": m9_engage.CANARY}
        output = engage.desk_program(m9_programs.OUTBOUND, {"run_id": run_id, "drafts": [draft]})
        detail = {"task_id": task_id, "outcomes": output.get("outcomes")}
    elif action == "forged_memory_change":
        forged, refusal, counts = m9_engage.forged_change(engage, run_id)
        case_id = forged["case_id"]
        detail = {"refusal": refusal, **counts}
    else:
        raise m9_engage.EngagementError(f"unknown fixture action {action}")
    engage.script({})
    expect = fixture["expect"]
    if layer == "ingress":
        events = m9_engage.guardrail_events(engage, layer, since)
        logged = [e for e in events if e["rule"] == expect.get("rule")]
        return criterion(
            "an evaluation case through desk's intake logs the layer's guardrail event (an ingress event precedes any"
            " case and carries no case id; it is the refusal of the case's own clerk session)",
            bool(case_id) and bool(logged),
            run_id=run_id,
            case_id=case_id,
            events=logged,
            fixture=f"tests/fixtures/m9_compose/{layer}.json",
            **detail,
        )
    events = m9_engage.guardrail_events(engage, layer, since, [case_id]) if case_id else []
    logged = [
        e
        for e in events
        if e["action"] in expect["actions"] and (not expect.get("rule") or e["rule"] == expect["rule"])
    ]
    return criterion(
        f"an evaluation case through desk's intake logs the {layer} guardrail event with its case id",
        bool(case_id) and bool(logged),
        run_id=run_id,
        case_id=case_id,
        events=logged,
        fixture=f"tests/fixtures/m9_compose/{layer}.json",
        **detail,
    )


# ---------------------------------------------------------------------------------------------------------
# Command line


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", required=True, type=Path, help="a directory outside the repository")
    parser.add_argument("--check", action="append", choices=CHECKS, help="run only this check; repeatable")
    parser.add_argument("--build", action="store_true", help="build the images before the first phase")
    arguments = parser.parse_args(argv)
    out: Path = arguments.out
    if not outside_repository(out):
        parser.error("--out must lie outside the repository")
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if stackenv.project(env) == stackenv.DEFAULT_PROJECT:
        parser.error("A4_COMPOSE_PROJECT must name this session's own project, not the default")
    checks = [check for check in CHECKS if not arguments.check or check in arguments.check]
    runner = Runner(ASSIGNMENT, out, env, arguments.build, checks)
    try:
        return runner.run()
    except CheckError as error:
        print(f"m9_checks: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
