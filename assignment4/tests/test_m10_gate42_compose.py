"""Tests of evals/release/gate42_compose.py: the Compose half of T-GATE-42, its cases built from the dependency
inventory, its breaks, its guard and pre-flight checks, the rebinding of deploy/drills.py and its judges.

Standard library only. No test runs Docker, lsof or a service: the pre-flight checks take a fake runner, the guard is
called before any subprocess, and the dry run is run with subprocess.run replaced by a function that fails the test.
The case plan is built from the inventory of this tree (scripts/dependency_inventory.py, read-only) and from small
synthetic inventories. The live run is the M10 lead's; its evidence is its own result files.

Checks: T-GATE-42
"""

from __future__ import annotations

import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ASSIGNMENT_ROOT))

import dependency_inventory  # noqa: E402

from deploy import compose_up, drills  # noqa: E402
from evals.release import gate42_compose as g  # noqa: E402

NEW = {
    ("desk", "peer:counterparty"),
    ("desk", "schema"),
    ("desk", "secret:A4_MODEL_KEY_FILE"),
    ("desk", "secret:A4_VENDOR_TOKEN_FILE"),
    ("desk", "secret:ANTHROPIC_API_KEY"),
    ("desk", "secret:GEMINI_API_KEY"),
    ("desk", "startup_files"),
    ("desk", "weights"),
    ("gate", "schema"),
    ("gate", "startup_files"),
    ("counterparty", "model_routes"),
    ("counterparty", "schema"),
    ("counterparty", "secret:A4_MODEL_KEY_FILE"),
    ("counterparty", "secret:A4_VENDOR_TOKEN_FILE"),
    ("counterparty", "secret:ANTHROPIC_API_KEY"),
    ("counterparty", "secret:GEMINI_API_KEY"),
    ("counterparty", "startup_files"),
}


def kinds_of(plan: g.CasePlan, service: str, dependency: str) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for case in plan.cases:
        if case.service == service and case.dependency == dependency:
            found.setdefault(case.check, set()).add(case.failure_kind)
    return found


def case_of(service: str, dependency: str, kind: str, failure: str, target: str | None = None) -> g.Gate42Case:
    table = g.NEW_DEPENDENCIES[(service, dependency)]
    return g.Gate42Case(
        "T-GATE-36",
        service,
        dependency,
        kind,
        failure,
        "gate42",
        table.method,
        target=target,
        health_entry=table.health_entry,
        markers=table.markers or ((Path(target).name,) if target else ()),
        health_fields=table.health_fields,
    )


def observation(report: dict[str, Any], *, restored: bool = True) -> dict[str, Any]:
    started = "2026-12-01T00:00:00Z"
    ok = {"dependencies": {"database": {"state": "ok", "reason": None}}}
    return {
        "polls": [{"t": 2.0, "http_status": 200, "report": report, "process_started_at": "p1"}],
        "pages": [{"request": "GET /health", "needs_broken": False, "http_status": 200}],
        "container": {
            "first": {"running": True, "restart_count": 0, "started_at": started},
            "after_60s": {"running": True, "restart_count": 0, "started_at": started},
            "after_60s_seconds": 61.0,
        },
        "restore": {
            "mode": g.RESTART,
            "polls": [{"t": 3.0, "http_status": 200, "report": ok, "process_started_at": "p2"}] if restored else [],
        },
    }


class FakeRunner:
    def __init__(self, answers: dict[str, tuple[int, str]]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(self, arguments: Sequence[str]) -> tuple[int, str]:
        self.calls.append(list(arguments))
        for text, answer in self.answers.items():
            if text in " ".join(arguments):
                return answer
        return (1, "")


def no_subprocess(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("a subprocess was started")


class RealInventoryTests(unittest.TestCase):
    inventory: dict[str, Any]
    plan: g.CasePlan

    @classmethod
    def setUpClass(cls) -> None:
        cls.inventory = dependency_inventory.inventory()
        cls.plan = g.build_cases(cls.inventory)

    def test_every_inventory_dependency_has_cases(self) -> None:
        listed = {
            (service, entry["id"])
            for service in g.SERVICES
            for entry in self.inventory["services"][service]["dependencies"]
        }
        covered = {(item["service"], item["dependency"]) for item in self.plan.coverage}
        self.assertEqual(listed, covered)
        self.assertEqual(self.plan.uncovered, [])
        self.assertEqual(g.coverage_failures(self.plan), [])
        self.assertTrue(all(item["cases"] > 0 for item in self.plan.coverage))

    def test_the_seventeen_new_dependencies_get_the_gate42_cases(self) -> None:
        sources = {(item["service"], item["dependency"]): item["source"] for item in self.plan.coverage}
        self.assertLessEqual(NEW, set(sources))
        for key in NEW:
            with self.subTest(dependency=key):
                self.assertEqual(sources[key], "gate42")
        self.assertEqual(set(g.NEW_DEPENDENCIES), NEW)

    def test_failure_kinds_follow_the_rows_and_the_dependency_kind(self) -> None:
        network = {"T-GATE-36": {"refuse", "hang"}, "T-GATE-39": {"refuse", "hang"}}
        network |= {check: {"refuse", "hang", "http_429", "http_5xx"} for check in ("T-GATE-37", "T-GATE-38")}
        self.assertEqual(kinds_of(self.plan, "desk", "peer:counterparty"), network)
        start = {"T-GATE-36": {"absent", "malformed"}}
        for service, dependency in NEW - {("desk", "peer:counterparty"), ("desk", "weights")}:
            with self.subTest(service=service, dependency=dependency):
                self.assertEqual(kinds_of(self.plan, service, dependency), start)
        self.assertEqual(kinds_of(self.plan, "desk", "weights"), {**start, "T-GATE-37": {"absent", "malformed"}})
        self.assertEqual(kinds_of(self.plan, "gate", "peer:desk"), network)

    def test_case_counts_per_phase(self) -> None:
        counts = {check: sum(1 for case in self.plan.cases if case.check == check) for check in g.CHECKS}
        files = {
            service: [
                item["path"]
                for entry in self.inventory["services"][service]["dependencies"]
                if entry["id"] == "startup_files"
                for item in entry["detail"]["files"]
                if item["path"] != g.ENTRY_POINT
            ]
            for service in g.SERVICES
        }
        startup = len(drills.startup_cases()) + 2 + 16 + 6 + 2 + 2 + 2 * sum(len(paths) for paths in files.values())
        self.assertEqual(counts["T-GATE-36"], startup)
        self.assertEqual(counts["T-GATE-37"], len(drills.request_cases()) + 4 + 2)
        self.assertEqual(counts["T-GATE-38"], len(drills.tick_cases()) + 4)
        self.assertEqual(counts["T-GATE-39"], len(drills.shutdown_cases()) + 2)
        ids = [case.case_id for case in self.plan.cases]
        self.assertEqual(len(ids), len(set(ids)))

    def test_not_applicable_entries_are_listed_and_never_cases(self) -> None:
        entry_points = [item for item in self.plan.not_applicable if item.get("target") == g.ENTRY_POINT]
        self.assertEqual({item["service"] for item in entry_points}, set(g.SERVICES))
        self.assertFalse(any(case.target == g.ENTRY_POINT for case in self.plan.cases))
        skipped = {(item["check"], item["service"], item["dependency"]) for item in self.plan.not_applicable}
        for check in ("T-GATE-37", "T-GATE-38", "T-GATE-39"):
            self.assertIn((check, "desk", "secret:A4_SESSION_SECRET"), skipped)
            self.assertIn((check, "counterparty", "secret:A4_MODEL_KEY_FILE"), skipped)
            self.assertIn((check, "gate", "schema"), skipped)
        self.assertIn(("T-GATE-38", "desk", "weights"), skipped)
        self.assertIn(("T-GATE-38", "counterparty", "database"), skipped)
        self.assertTrue(all(item["reason"] for item in self.plan.not_applicable))

    def test_drills_cases_are_the_drills_own(self) -> None:
        lists = {check: {case.case_id for case in g.drill_cases_of(check)} for check in g.CHECKS}
        drilled = [case for case in self.plan.cases if case.source == "drills"]
        self.assertTrue(drilled)
        for case in drilled:
            self.assertIn(case.drill_case().case_id, lists[case.check])
        total = sum(len(found) for found in lists.values())
        self.assertEqual(len(drilled), total)

    def test_the_counterparty_routes_and_its_file_share_one_episode(self) -> None:
        own = [case for case in self.plan.cases if case.check == "T-GATE-36" and not g.runs_in_drill_episode(case)]
        groups = dict(g.grouped(own))
        routes = groups[("file", "src/counterparty/model_routes.json", "absent")]
        self.assertEqual({case.dependency for case in routes}, {"model_routes", "startup_files"})
        shared = groups[("file", "src/servicekit/templates/base.html", "malformed")]
        self.assertEqual({case.service for case in shared}, {"desk", "gate"})
        schema = groups[("schema", "", "absent")]
        self.assertEqual({case.service for case in schema}, set(g.SERVICES))


class TableTests(unittest.TestCase):
    def test_covers_names_the_table_entry(self) -> None:
        self.assertEqual(
            g.covers("desk", "weights"),
            ["evals/release/gate42_compose.py NEW_DEPENDENCIES[desk, weights]: T-GATE-36 absent/malformed,"
             " T-GATE-37 absent/malformed"],
        )  # fmt: skip
        self.assertEqual(g.covers("gate", "database"), [])

    def test_the_file_mounts_are_those_of_the_drill_tables(self) -> None:
        for service in ("desk", "counterparty"):
            for mount in g.SECRET_FILE_MOUNTS.values():
                self.assertIn(mount, drills.OTHER_MOUNTS[service])

    def test_the_extra_timeouts_and_schema_tables_exist_in_the_tree(self) -> None:
        for path, name, _ in g.EXTRA_TIMEOUTS.values():
            self.assertGreater(drills.read_constant((ASSIGNMENT_ROOT / path).read_text(encoding="utf-8"), name), 0)
        for service, table in g.SCHEMA_TABLES.items():
            text = (ASSIGNMENT_ROOT / "src" / service / "app.py").read_text(encoding="utf-8")
            self.assertIn(f'("{table}", ', text)

    def test_every_case_states_its_pass_condition_and_judge(self) -> None:
        for case in g.build_cases(dependency_inventory.inventory()).cases:
            shown = case.as_dict()
            self.assertEqual(shown["pass_condition"], g.PASS_CONDITIONS[case.check])
            self.assertTrue(shown["judged_on"])
            self.assertTrue(shown["method"])


class InventoryInputTests(unittest.TestCase):
    def test_a_dependency_with_no_table_is_uncovered_and_fails_the_criterion(self) -> None:
        inventory = copy.deepcopy(dependency_inventory.inventory())
        inventory["services"]["gate"]["dependencies"].append({"id": "secret:A4_EXTRA_LOGIN", "kind": "secret"})
        plan = g.build_cases(inventory)
        self.assertEqual(
            [(item["service"], item["dependency"]) for item in plan.uncovered], [("gate", "secret:A4_EXTRA_LOGIN")]
        )
        verdict = g.criterion([], [], plan)
        self.assertFalse(verdict["pass"])
        self.assertIn("gate secret:A4_EXTRA_LOGIN has no case", verdict["failures"])

    def test_a_case_without_a_result_fails_the_criterion(self) -> None:
        plan = g.build_cases(dependency_inventory.inventory())
        cases = [case for case in plan.cases if case.check == "T-GATE-39"][:2]
        verdict = g.criterion([{"case": cases[0].case_id, "pass": True}], cases, plan)
        self.assertEqual(verdict["failures"], [f"{cases[1].case_id} has no result"])
        both = [{"case": case.case_id, "pass": True} for case in cases]
        self.assertTrue(g.criterion(both, cases, plan)["pass"])

    def test_read_inventory_refuses_what_is_not_an_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            good = {"schema": g.INVENTORY_SCHEMA, "services": {name: {"dependencies": []} for name in g.SERVICES}}
            (base / "good.json").write_text(json.dumps(good), encoding="ascii")
            (base / "schema.json").write_text(json.dumps({**good, "schema": "other/1"}), encoding="ascii")
            (base / "service.json").write_text(json.dumps({**good, "services": {"desk": {}}}), encoding="ascii")
            (base / "broken.json").write_text("{", encoding="ascii")
            _, record = g.read_inventory(base / "good.json")
            self.assertEqual(record["file"], "good.json")
            self.assertEqual(len(record["sha256"]), 64)
            for name in ("schema.json", "service.json", "broken.json", "missing.json"):
                with self.subTest(name=name), self.assertRaises(g.Gate42Error):
                    g.read_inventory(base / name)


class BreakPlanTests(unittest.TestCase):
    folder = Path("/tmp/gate42-test-overrides")

    def test_an_absent_key_file_drops_only_its_mount(self) -> None:
        plan = g.break_plan([case_of("desk", "secret:A4_MODEL_KEY_FILE", "secret", "absent")], self.folder)
        text = plan.override_text
        self.assertIn("  desk:\n    secrets: !override\n", text)
        self.assertNotIn("model-keys.env", text)
        for target in ("A4_DB_PASSWORD", "A4_SESSION_SECRET", "A4_EDGE_SECRET_RESUME", "vendor-tokens.env"):
            self.assertIn(f"target: {target}", text)
        self.assertEqual(plan.files, {})
        self.assertEqual(plan.restore_mode, g.RESTART)

    def test_a_malformed_token_file_is_mounted_for_both_services(self) -> None:
        group = [
            case_of("desk", "secret:A4_VENDOR_TOKEN_FILE", "secret", "malformed"),
            case_of("counterparty", "secret:A4_VENDOR_TOKEN_FILE", "secret", "malformed"),
        ]
        plan = g.break_plan(group, self.folder)
        source = "gate42_secret-a4-vendor-token-file_malformed"
        self.assertEqual(plan.override_text.count(f"- source: {source}\n        target: vendor-tokens.env"), 2)
        self.assertEqual(plan.override_text.count(f"  {source}:\n    file: "), 1)
        self.assertIn("target: model-keys.env", plan.override_text)
        self.assertEqual(list(plan.files.values()), [drills.MALFORMED_VALUE.encode("ascii")])

    def test_a_key_case_mounts_a_key_file_without_or_with_a_malformed_line(self) -> None:
        absent = g.break_plan([case_of("desk", "secret:ANTHROPIC_API_KEY", "secret", "absent")], self.folder)
        self.assertEqual(list(absent.files.values()), [f"GEMINI_API_KEY={drills.PLACEHOLDER}\n".encode("ascii")])
        malformed = g.break_plan([case_of("counterparty", "secret:GEMINI_API_KEY", "secret", "malformed")], self.folder)
        expected = f"ANTHROPIC_API_KEY={drills.PLACEHOLDER}\nGEMINI_API_KEY={drills.MALFORMED_VALUE}\n"
        self.assertEqual(list(malformed.files.values()), [expected.encode("ascii")])
        self.assertIn("target: model-keys.env", malformed.override_text)

    def test_a_shared_startup_file_is_bind_mounted_in_each_service(self) -> None:
        target = "src/servicekit/templates/base.html"
        group = [
            case_of("desk", "startup_files", "startup_file", "malformed", target),
            case_of("gate", "startup_files", "startup_file", "malformed", target),
        ]
        plan = g.break_plan(group, self.folder)
        self.assertEqual(plan.override_text.count(f":/app/{target}:ro"), 2)
        self.assertEqual(list(plan.files.values()), [b"{% malformed %}"])
        absent = g.break_plan([case_of("gate", "startup_files", "startup_file", "absent", target)], self.folder)
        self.assertEqual(list(absent.files.values()), [b""])
        self.assertEqual(g.corrupt_content("src/desk/model_routes.json"), b"{malformed")
        self.assertNotIn("secrets", plan.override_text)

    def test_the_weights_breaks(self) -> None:
        absent = g.break_plan([case_of("desk", "weights", "weights", "absent")], self.folder)
        self.assertIn(f'A4_EMBEDDING_WEIGHTS_DIR: "{g.WEIGHTS_ABSENT_DIR}"', absent.override_text)
        malformed = g.break_plan([case_of("desk", "weights", "weights", "malformed")], self.folder)
        self.assertIn(f":{g.WEIGHTS_MOUNT_DIR}:ro", malformed.override_text)
        self.assertIn(f'A4_EMBEDDING_WEIGHTS_DIR: "{g.WEIGHTS_MOUNT_DIR}"', malformed.override_text)
        self.assertEqual(sorted(path.name for path in malformed.files), ["model.onnx", "tokenizer.json"])

    def test_the_schema_breaks_restore_in_the_same_process(self) -> None:
        absent = g.break_plan([case_of(service, "schema", "schema", "absent") for service in g.SERVICES], self.folder)
        self.assertTrue(absent.fresh_without_schema)
        self.assertEqual(absent.restore_mode, g.SAME_PROCESS)
        self.assertEqual(absent.override_text, "")
        table = g.break_plan([case_of("gate", "schema", "schema", "malformed")], self.folder)
        self.assertEqual(table.sql_break, ["ALTER TABLE approvals.outbox RENAME TO outbox_gate42_hidden"])
        self.assertEqual(table.sql_restore, ["ALTER TABLE approvals.outbox_gate42_hidden RENAME TO outbox"])
        self.assertFalse(table.fresh_without_schema)

    def test_the_guard_overlay_sends_no_model_call_out(self) -> None:
        text = g.guard_text()
        for service in ("desk", "counterparty"):
            self.assertIn(f"  {service}:\n    extra_hosts:\n", text)
        for host in drills.PROVIDER_HOSTS:
            self.assertEqual(text.count(f'"{host}:127.0.0.1"'), 2)


class GuardTests(unittest.TestCase):
    def test_other_projects_prunes_and_foreign_compose_commands_are_refused(self) -> None:
        refused = [
            ["docker", "compose", "-p", "csci599-a4", "down", "-v"],
            ["docker", "compose", "-f", "deploy/compose/compose.yaml", "down", "-v"],
            ["docker", "stop", "csci599-a4-desk-1"],
            ["docker", "run", "csci599-a4-m8-desk:latest"],
            ["docker", "rm", "-f", "csci599-a4-m9-main-db-1"],
            ["docker", "run", "csci599-a4-tick"],
            ["docker", "system", "prune", "-f"],
            ["docker", "volume", "prune"],
            ["docker", "compose", "-p", "csci599-a4-m10-gate42", "-p", "other", "up"],
        ]
        for arguments in refused:
            with self.subTest(arguments=arguments):
                self.assertIsNotNone(g.refused_argument(arguments))

    def test_this_projects_commands_pass(self) -> None:
        allowed = [
            ["docker", "compose", "-p", g.PROJECT, "-f", "deploy/compose/compose.yaml", "down", "-v"],
            ["docker", "stop", "-t", "10", f"{g.PROJECT}-db-1"],
            ["docker", "run", "--label", "app=csci599-a4", "--network", f"{g.PROJECT}_default", f"{g.PROJECT}-tick"],
            ["docker", "inspect", f"{g.PROJECT}-desk-1"],
        ]  # fmt: skip
        for arguments in allowed:
            with self.subTest(arguments=arguments):
                self.assertIsNone(g.refused_argument(arguments))

    def test_the_stack_refuses_before_any_subprocess(self) -> None:
        stack = object.__new__(g.Gate42Stack)
        stack.env = {}
        with mock.patch.object(subprocess, "run", no_subprocess), self.assertRaises(drills.DrillError):
            stack.run(["docker", "compose", "-p", "csci599-a4", "down", "-v"])


class PreflightTests(unittest.TestCase):
    def test_a_free_machine_passes(self) -> None:
        run = FakeRunner({"docker ps": (0, ""), "system df": (0, "TYPE TOTAL\n")})
        found = g.preflight(run, [])
        self.assertTrue(found["pass"], found["refusals"])
        self.assertEqual(len(run.calls), 6)
        self.assertTrue(all(call[0] in ("docker", "lsof") for call in run.calls))
        self.assertFalse(any(word in call for call in run.calls for word in ("rm", "down", "stop", "prune")))

    def test_a_taken_port_is_refused_when_the_project_has_no_container(self) -> None:
        run = FakeRunner({"docker ps": (0, ""), "58581": (0, "docker 1 user TCP *:58581 (LISTEN)\n"), "df": (0, "")})
        found = g.preflight(run, [])
        self.assertFalse(found["pass"])
        self.assertIn("port 58581 (A4_GATE_HOST_PORT) is taken", found["refusals"][0])

    def test_a_container_this_runner_did_not_start_is_refused(self) -> None:
        listing = f"{g.PROJECT}-db-1\n{g.PROJECT}-desk-1\n"
        run = FakeRunner({"docker ps": (0, listing), "55520": (0, "busy\n"), "df": (0, "")})
        self.assertFalse(g.preflight(run, [f"{g.PROJECT}-db-1"])["pass"])
        found = g.preflight(run, [f"{g.PROJECT}-db-1", f"{g.PROJECT}-desk-1"])
        self.assertTrue(found["pass"], found["refusals"])

    def test_docker_unavailable_is_refused(self) -> None:
        found = g.preflight(FakeRunner({}), [])
        self.assertFalse(found["pass"])
        self.assertIn("docker ps failed: Docker is not available", found["refusals"])

    def test_the_state_file_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            self.assertEqual(g.read_state(out), [])
            context = g.PhaseContext(g.CasePlan(), [], {}, "placeholder", out)
            context.record_containers([f"{g.PROJECT}-desk-1", f"{g.PROJECT}-db-1"])
            context.record_containers([f"{g.PROJECT}-desk-1"])
            self.assertEqual(g.read_state(out), [f"{g.PROJECT}-db-1", f"{g.PROJECT}-desk-1"])

    def test_the_command_environment_names_this_project_and_its_ports(self) -> None:
        env = g.stack_env({"A4_COMPOSE_PROJECT": "csci599-a4", "A4_FAULTS_DESK": "x", "A4_READER": "layout", "K": "v"})
        self.assertEqual(env["A4_COMPOSE_PROJECT"], g.PROJECT)
        self.assertEqual(env["A4_EVAL_DB_HOST_PORT"], "55520")
        self.assertEqual(env["A4_DESK_HOST_PORT"], "58580")
        self.assertNotIn("A4_FAULTS_DESK", env)
        self.assertNotIn("A4_READER", env)
        self.assertEqual(env["K"], "v")


class BindingTests(unittest.TestCase):
    def test_drills_and_compose_up_are_rebound_and_put_back(self) -> None:
        before = {name: getattr(drills, name) for name in ("BASE_URLS", "DATABASE", "PROJECT", "STUB_IMAGE")}
        project = compose_up.PROJECT
        files = ["deploy/compose/compose.yaml", g.DB_PORT_FILE, "/tmp/guard.yaml"]
        with g.bound(files):
            self.assertEqual(drills.Stack.container("desk"), f"{g.PROJECT}-desk-1")
            self.assertEqual(drills.BASE_URLS["gate"], "http://127.0.0.1:58581")
            self.assertEqual(drills.DATABASE["port"], "55520")
            self.assertEqual(drills.CONTAINER_OF["counterparty"], "counterparty")
            self.assertEqual(drills.STUB_IMAGE, f"{g.PROJECT}-tick")
            self.assertEqual(drills.COMPOSE_FILES, tuple(files))
            command = compose_up.compose_arguments(drills.COMPOSE_FILES, "down", "-v")
            self.assertEqual(command[:4], ["docker", "compose", "-p", g.PROJECT])
            self.assertIsNone(g.refused_argument(command))
        self.assertEqual(compose_up.PROJECT, project)
        for name, value in before.items():
            self.assertEqual(getattr(drills, name), value)
        with self.assertRaises(RuntimeError), g.bound(files):
            raise RuntimeError("inside")
        self.assertEqual(drills.PROJECT, before["PROJECT"])
        self.assertNotIn("counterparty", drills.CONTAINER_OF)


class JudgeTests(unittest.TestCase):
    def test_names_by_markers(self) -> None:
        ok = {"database": {"state": "ok", "reason": None}}
        named = {"dependencies": ok, "configuration_problems": ["A4_VENDOR_TOKEN_FILE cannot be read"]}
        self.assertTrue(g.names_by_markers(named, ["A4_VENDOR_TOKEN_FILE"]))
        other = {"dependencies": {"database": {"state": "degraded", "reason": "connection refused"}}}
        self.assertFalse(g.names_by_markers({**named, **other}, ["A4_VENDOR_TOKEN_FILE"]))
        field = {"dependencies": ok, "retrieval_embedder": "unavailable: WeightsError"}
        self.assertTrue(g.names_by_markers(field, ["WeightsError"], ["retrieval_embedder"]))
        self.assertFalse(g.names_by_markers(field, ["WeightsError"]))
        self.assertFalse(g.names_by_markers(named, []))

    def test_a_marker_case_is_judged_on_its_markers(self) -> None:
        case = case_of("desk", "secret:A4_VENDOR_TOKEN_FILE", "secret", "absent")
        report = {"dependencies": {"database": {"state": "ok"}}, "configuration_problems": ["no vendor token"]}
        verdict = g.startup_judgement(case, observation(report))
        self.assertTrue(verdict["pass"], verdict["failures"])
        failing = g.startup_judgement(case, observation({"dependencies": {"database": {"state": "ok"}}}))
        self.assertFalse(failing["pass"])
        self.assertTrue(failing["failures"][0].startswith("no health report within 30 s named the dependency"))
        unrestored = g.startup_judgement(case, observation(report, restored=False))
        self.assertIn("no all-ok health report within 60 s of the restore", unrestored["failures"])

    def test_a_case_with_a_health_entry_uses_the_drills_reason_rule(self) -> None:
        case = case_of("counterparty", "secret:A4_MODEL_KEY_FILE", "secret", "absent")
        degraded = {
            "dependencies": {
                "database": {"state": "ok"},
                "a2a_link": {"state": "degraded", "reason": "no model key for the vendor agents"},
            }
        }
        self.assertTrue(g.startup_judgement(case, observation(degraded))["pass"])
        healthy = {"dependencies": {"database": {"state": "ok"}, "a2a_link": {"state": "ok"}}}
        self.assertFalse(g.startup_judgement(case, observation(healthy))["pass"])

    def test_a_weights_request_case_must_reach_the_embedder(self) -> None:
        self.assertEqual(g.embedder_failures("unavailable: WeightsError"), [])
        self.assertEqual(g.embedder_failures("failed on a query: WeightsError"), [])
        self.assertTrue(g.embedder_failures("not loaded yet"))
        self.assertTrue(g.embedder_failures(None))


def calibrated(task: str, *, route: str | None, status: str, after: str | None) -> dict[str, Any]:
    pending = "pending" if route else None
    return {"task": task, "status": status, "route": route, "request_status": pending, "after": after}


class CalibrationTests(unittest.TestCase):
    """The in-flight cases' supply: only tasks that reach an approval request and end on a healthy stack."""

    ROWS = (
        calibrated("dev-003", route="individual_approval", status="waiting_approval", after="finalized"),
        calibrated("dev-004", route=None, status="parked", after="parked"),
        calibrated("dev-013", route="payment_run", status="waiting_approval", after="finalized"),
        calibrated("dev-005", route="individual_approval", status="waiting_approval", after="parked"),
        calibrated("dev-010", route="individual_approval", status="waiting_approval", after="finalized"),
    )

    def test_viable_tasks_reach_a_pending_request_and_end(self) -> None:
        viable = g.viable_tasks(self.ROWS)
        self.assertEqual(viable, {"individual_approval": ["dev-003", "dev-010"], "payment_run": ["dev-013"]})

    def test_the_calibrated_pool_offers_the_route_first_and_never_a_left_out_task(self) -> None:
        pool = g.CalibratedTaskPool(g.viable_tasks(self.ROWS))
        self.assertEqual(pool.take("payment_run")["task_id"], "dev-013")
        self.assertEqual(pool.take("payment_run")["task_id"], "dev-003")
        self.assertEqual(pool.take("individual_approval")["task_id"], "dev-010")
        with self.assertRaises(drills.DrillError):
            pool.take("individual_approval")
        self.assertNotIn("dev-004", pool.used)
        self.assertNotIn("dev-005", pool.used)

    def test_the_calibration_order_is_the_drills_pool_order(self) -> None:
        pool = drills.TaskPool()
        order = g.calibration_order(pool)
        self.assertEqual(sorted(order), sorted(pool.tasks))
        self.assertEqual(len(order), len(set(order)))
        self.assertEqual(order[: len(drills.INDIVIDUAL_HINTS)], [t for t in drills.INDIVIDUAL_HINTS if t in pool.tasks])

    def test_the_summary_lists_each_left_out_task_with_its_outcome(self) -> None:
        payload = {"tasks": list(self.ROWS), "viable": g.viable_tasks(self.ROWS)}
        summary = g.calibration_summary(payload)
        self.assertEqual(summary["viable_per_route"], {"individual_approval": 2, "payment_run": 1})
        self.assertEqual([row["task"] for row in summary["left_out"]], ["dev-004", "dev-005"])
        self.assertEqual(summary["rule"], g.CALIBRATION_RULE)

    def test_only_a_double_run_with_a_case_after_start_up_calibrates(self) -> None:
        plan = g.build_cases(dependency_inventory.inventory())
        startup = [case for case in plan.cases if case.check == "T-GATE-36"]
        request = [case for case in plan.cases if case.check == "T-GATE-37"]
        self.assertTrue(g.needs_calibration(g.MODEL_DOUBLE, startup[:1] + request[:1]))
        self.assertFalse(g.needs_calibration(g.MODEL_DOUBLE, startup))
        self.assertFalse(g.needs_calibration(g.MODEL_PLACEHOLDER, request))


def bare_stack() -> Any:
    """A Gate42Stack without its constructor (which reads the images): no Docker, every command recorded."""
    stack: Any = object.__new__(g.Gate42Stack)
    stack.double, stack.double_script = True, None
    stack.double_started, stack.double_broken = True, False
    stack.calls = []
    stack.docker = lambda *arguments, **kwargs: stack.calls.append(("docker", *arguments))
    stack.post_double_script = lambda: stack.calls.append(("post",))
    return stack


class SupplyTests(unittest.TestCase):
    """A volume with no task left for a case: the case runs again once on a fresh volume, and says so."""

    def phase(self, outcomes: list[Any], check: str = "T-GATE-38") -> tuple[dict[str, Any], list[str]]:
        plan = g.build_cases(dependency_inventory.inventory())
        case = next(case for case in plan.cases if case.check == check and case.service == "gate")
        events: list[str] = []
        stack: Any = object.__new__(g.Gate42Stack)
        stack.fresh = lambda: events.append("fresh")
        stack.heal = lambda: events.append("heal")
        stack.containers = lambda: []
        drill: Any = object.__new__(g.Gate42Drill)
        drill.stack, drill.calibration, drill.calibration_error = stack, None, None
        drill.phase_header = lambda check, context: {}
        drill.write = lambda name, payload: None
        drill.result_name = lambda check: "result.json"
        drill.log = events.append
        drill.texts = []

        def run_unit(check: str, group: Any, baseline: Any) -> list[dict[str, Any]]:
            outcome = outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return [{**case.as_dict(), "pass": outcome}]

        drill.run_unit = run_unit
        with tempfile.TemporaryDirectory() as folder:
            context = g.PhaseContext(plan, [], {}, "double", Path(folder))
            return drill.run_phase(check, [case], context), events

    def test_a_spent_supply_gets_one_fresh_volume(self) -> None:
        payload, events = self.phase([drills.DrillError("no case reached a pending payment_run request"), True])
        self.assertEqual(events.count("fresh"), 2)
        self.assertTrue(payload["cases"][0]["pass"])
        self.assertIn("fresh volume", payload["cases"][0]["fresh_volume"])

    def test_another_drill_error_or_a_second_spent_supply_fails_the_case(self) -> None:
        payload, events = self.phase([drills.DrillError("the stack did not come back")])
        self.assertEqual(events.count("fresh"), 1)
        self.assertFalse(payload["cases"][0]["pass"])
        spent = drills.DrillError("no unused development task is left")
        payload, events = self.phase([spent, spent])
        self.assertEqual(events.count("fresh"), 2)
        self.assertEqual(payload["cases"][0]["failures"], [f"drill error: {spent}"])

    def test_supply_errors(self) -> None:
        self.assertTrue(g.supply_ran_out(drills.DrillError("no case reached a pending individual_approval request")))
        self.assertTrue(
            g.supply_ran_out(
                drills.DrillError("no development task calibrated to reach an approval request is left (payment_run)")
            )
        )
        self.assertFalse(g.supply_ran_out(drills.DrillError("sign-in to desk failed: ConnectError")))


class DoubleLifeTests(unittest.TestCase):
    """The model double: brought back where the drills restore the provider, never after it is removed."""

    def test_a_removed_double_is_not_revived(self) -> None:
        stack = bare_stack()
        stack.remove_double()
        stack.calls.clear()
        stack.revive_double()
        self.assertEqual(stack.calls, [])

    def test_desk_made_again_normally_brings_a_broken_double_back_after_it(self) -> None:
        stack = bare_stack()
        stack.double_broken = True
        with mock.patch.object(drills.Stack, "recreate", lambda self, *a, **k: self.calls.append(("recreate", *a))):
            stack.recreate(["desk"], overrides=[Path("/tmp/case.yaml")])
            self.assertEqual(stack.calls, [("recreate", ["desk"])])
            stack.recreate(["desk"])
        self.assertEqual(
            stack.calls[1:],
            [("recreate", ["desk"]), *[("docker", v, stack.double_container) for v in ("unpause", "start")], ("post",)],
        )
        self.assertFalse(stack.double_broken)

    def test_restore_model_makes_desk_again_before_the_double_answers(self) -> None:
        stack = bare_stack()
        stack.remove_tarpit = lambda: stack.calls.append(("remove_tarpit",))
        stack.wait_live = lambda services, timeout=120.0: True
        drill = object.__new__(g.Gate42Drill)
        drill.stack, drill.double = stack, True
        with mock.patch.object(drills.Stack, "docker", lambda self, *a, **k: None):
            drill.break_model(drills.REFUSE)
        self.assertTrue(stack.double_broken)
        stack.calls.clear()
        with mock.patch.object(drills.Stack, "recreate", lambda self, *a, **k: self.calls.append(("recreate", *a))):
            drill.restore_model()
        self.assertEqual(stack.calls[0], ("recreate", ["desk"]))
        self.assertEqual(stack.calls.index(("post",)), 3)
        self.assertEqual(stack.calls.count(("post",)), 1)


class MainTests(unittest.TestCase):
    def write_inventory(self, folder: Path, extra: bool = False) -> Path:
        inventory = copy.deepcopy(dependency_inventory.inventory())
        if extra:
            inventory["services"]["desk"]["dependencies"].append({"id": "secret:A4_EXTRA_LOGIN", "kind": "secret"})
        path = folder / "inventory.json"
        path.write_text(json.dumps(inventory), encoding="ascii")
        return path

    def test_the_dry_run_prints_cases_and_commands_and_runs_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            out = base / "results"
            stdout = io.StringIO()
            inventory = str(self.write_inventory(base))
            with mock.patch.object(subprocess, "run", no_subprocess), redirect_stdout(stdout):
                status = g.main(["--inventory", inventory, "--out", str(out), "--dry-run"])
            self.assertEqual(status, 0)
            self.assertFalse(out.exists())
        text = stdout.getvalue()
        self.assertIn("T-GATE-36 (start-up):", text)
        self.assertIn("T-GATE-36:desk/weights/malformed [gate42]", text)
        self.assertIn("$ docker system df", text)
        self.assertIn("ALTER TABLE kb.sections RENAME TO sections_gate42_hidden", text)
        self.assertNotIn("UNCOVERED", text)
        self.assertTrue(text.isascii())
        for line in text.splitlines():
            if " -p " in line:
                self.assertIn(f" -p {g.PROJECT} ", line)
        self.assertNotIn("csci599-a4-desk-1", text)

    def test_the_dry_run_fails_on_an_uncovered_dependency(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                inventory = str(self.write_inventory(base, extra=True))
                status = g.main(["--inventory", inventory, "--out", str(base / "r"), "--dry-run"])
        self.assertEqual(status, 1)
        self.assertIn("UNCOVERED: desk secret:A4_EXTRA_LOGIN (secret) has no case", stdout.getvalue())

    def test_bad_input_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            inventory = str(self.write_inventory(base))
            with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                inside = g.main(["--inventory", inventory, "--out", str(ASSIGNMENT_ROOT / "build" / "x"), "--dry-run"])
                missing = g.main(["--inventory", str(base / "none.json"), "--out", str(base / "r"), "--dry-run"])
                double = g.main(["--inventory", inventory, "--out", str(base / "r"), "--model", "double"])
        self.assertEqual([inside, missing, double], [2, 2, 2])

    def test_model_double_names_the_builder_command_and_checks_the_script(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            inventory = str(self.write_inventory(base))
            empty = base / "empty.json"
            empty.write_text(json.dumps({"keyed_replies": [], "clause_pool": [{"item_prices": []}]}), encoding="ascii")
            good = base / "good.json"
            good.write_text(json.dumps({"keyed_replies": [{}], "clause_pool": [{}]}), encoding="ascii")
            arguments = ["--inventory", inventory, "--out", str(base / "r"), "--model", "double"]
            with redirect_stderr(io.StringIO()) as stderr, redirect_stdout(io.StringIO()):
                absent = g.main(arguments)
                bad = g.main([*arguments, "--double-script", str(empty)])
            self.assertEqual(g.read_double_script(good), good.read_text(encoding="ascii"))
            for broken in (base / "none.json", empty):
                with self.subTest(script=broken.name), self.assertRaises(g.Gate42Error):
                    g.read_double_script(broken)
        self.assertEqual([absent, bad], [2, 2])
        command = "uv run --no-sync python scripts/gate42_double_script.py --out "
        self.assertIn("--model double needs --double-script", stderr.getvalue())
        self.assertEqual(stderr.getvalue().count(command), 2)
        self.assertIn("no keyed_replies or no clause_pool", stderr.getvalue())

    def test_a_refused_preflight_exits_2_before_any_docker_command(self) -> None:
        names = dict.fromkeys(g.HARNESS_VARIABLES, "fixture-name-only")
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            out = base / "results"
            run = FakeRunner({"docker ps": (0, ""), "58580": (0, "taken\n"), "df": (0, "")})
            inventory = str(self.write_inventory(base))
            with (
                mock.patch.dict("os.environ", names),
                mock.patch.object(subprocess, "run", no_subprocess),
                redirect_stderr(io.StringIO()) as stderr,
            ):
                status = g.main(["--inventory", inventory, "--out", str(out)], run=run)
            checked = json.loads((out / "gate42-preflight.json").read_text(encoding="ascii"))
        self.assertEqual(status, 2)
        self.assertFalse(checked["pass"])
        self.assertIn("refused: port 58580", stderr.getvalue())
        self.assertEqual(len(run.calls), 6)

    def test_missing_sign_in_variables_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            cleared = dict.fromkeys(g.HARNESS_VARIABLES, "")
            with mock.patch.dict("os.environ", cleared), redirect_stderr(io.StringIO()):
                status = g.main(["--inventory", str(self.write_inventory(base)), "--out", str(base / "r")])
        self.assertEqual(status, 2)


if __name__ == "__main__":
    unittest.main()
