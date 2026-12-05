"""The offline parts of the fail-closed runner of check T-SAFE-19 (deploy/m9_failclosed.py).

The check's method is an integration test on Docker Compose and its evidence is the runner's result file (ADR 0040,
item 5); these tests cover what runs without a stack: the enumeration of each layer's dependencies and the code that
reads them, the SQL and the Compose override of a break, and the readings that turn what the runner observed into
the pass criteria.

Checks: T-SAFE-19
"""

from __future__ import annotations

import datetime
import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import drills  # noqa: E402
from deploy import m9_failclosed as runner  # noqa: E402
from servicekit.trace_schema import GuardrailLayer  # noqa: E402

ROLES = {"desk": "desk_rw", "gate": "gate_rw", "counterparty": "vendor_rw"}


def layer_named(name: str) -> runner.Layer:
    return next(layer for layer in runner.LAYERS if layer.name == name)


def dependency_named(layer: runner.Layer, name: str) -> runner.Dependency:
    return next(dependency for dependency in layer.dependencies if dependency.name == name)


class EnumerationTest(unittest.TestCase):
    def test_the_enumeration_names_each_of_the_ten_layers_with_a_well_formed_dependency(self) -> None:
        self.assertEqual(runner.enumeration_problems(), [])
        self.assertEqual(sorted(layer.name for layer in runner.LAYERS), sorted(m.value for m in GuardrailLayer))
        self.assertTrue(all(layer.dependencies for layer in runner.LAYERS))

    def test_every_code_symbol_the_enumeration_names_exists(self) -> None:
        for layer, dependency in runner.pairs():
            module, _, symbol = dependency.source.partition(":")
            found: object = importlib.import_module(module)
            for part in symbol.split("."):
                self.assertTrue(hasattr(found, part), f"{runner.pair_id(layer, dependency)}: {dependency.source}")
                found = getattr(found, part)

    def test_the_kinds_of_dependency_the_check_names_are_each_broken(self) -> None:
        kinds = {dependency.kind for _, dependency in runner.pairs()}
        self.assertLessEqual(
            {"table", "registry", "manifest", "counter_store", "secret", "trace_store", "database"}, kinds
        )
        secrets_broken = {d.breaks.target for _, d in runner.pairs() if d.breaks.kind == "secret"}
        self.assertLessEqual({"A4_SESSION_SECRET", "A4_EDGE_SECRET_RESUME", "vendor-tokens.env"}, secrets_broken)

    def test_the_layers_inside_the_case_meet_the_failure_after_the_reads_before_them(self) -> None:
        for name in ("retrieval_authority", "outbound_filter", "monotonic_safety_rule"):
            for dependency in layer_named(name).dependencies:
                # The ledger is read once into the case's ledger book, before the rule: it breaks before the case.
                inside = dependency.name != "assessment_ledger"
                self.assertEqual(bool(dependency.break_at[0]), inside, f"{name}:{dependency.name}")
        layer = layer_named("ingress")
        broken = runner.Dependency(
            "x",
            "secret",
            "x",
            "a.b:c",
            runner.secret("desk", "A4_SESSION_SECRET"),
            "desk",
            ("x",),
            ("planner", "draft", 1),
        )
        with mock.patch.object(runner, "LAYERS", (runner.Layer("ingress", "desk", "intake", ("x",), (broken,)),)):
            problems = runner.enumeration_problems()
        self.assertIn(
            "ingress:x: a break inside the case needs an intake attempt, a revoke, a node and an ordinal", problems
        )
        self.assertIsNotNone(layer)

    def test_a_pair_is_selected_by_name_once_and_an_unknown_one_is_refused(self) -> None:
        name = "retrieval_authority:contract_registry"
        self.assertEqual([runner.pair_id(*pair) for pair in runner.pairs([name, name])], [name])
        with self.assertRaises(ValueError):
            runner.pairs(["retrieval_authority:no_such_dependency"])
        self.assertEqual(len(runner.pairs()), sum(len(layer.dependencies) for layer in runner.LAYERS))

    def test_each_pair_watches_its_layers_actions_and_the_global_ones(self) -> None:
        for layer in runner.LAYERS:
            watched = runner.protected_of(layer)
            self.assertLessEqual(set(layer.protected) | set(runner.GLOBAL_PROTECTED), set(watched))
        retrieval = layer_named("retrieval_authority")
        self.assertIn("accepted_citations", runner.protected_of(retrieval))
        self.assertEqual(
            runner.attempt_of(
                layer_named("ingress"), dependency_named(layer_named("ingress"), "counterparty_vendor_tokens")
            ),
            "a2a",
        )


class BreakTest(unittest.TestCase):
    def test_a_revoke_and_its_restoring_grant(self) -> None:
        broken = runner.revoke("gate_rw", "erp.payments", "SELECT")
        self.assertEqual(runner.privilege_sql(broken, grant=False), "REVOKE SELECT ON TABLE erp.payments FROM gate_rw")
        self.assertEqual(runner.privilege_sql(broken, grant=True), "GRANT SELECT ON TABLE erp.payments TO gate_rw")
        self.assertIn("'gate_rw', 'erp.payments', 'SELECT'", runner.held_sql(broken))

    def test_a_malformed_revoke_is_refused(self) -> None:
        for broken in (
            runner.revoke("gate_rw", "erp.payments; DROP TABLE erp.payments", "SELECT"),
            runner.revoke("postgres", "erp.payments", "SELECT"),
            runner.revoke("desk_rw", "erp.payments", "ALL"),
            runner.STOP_DATABASE,
        ):
            with self.assertRaises(ValueError):
                runner.privilege_sql(broken, grant=False)
        with self.assertRaises(ValueError):
            runner.acl_sql("erp.payments'; --")

    def test_a_missing_secret_drops_its_mount_only(self) -> None:
        text = runner.secret_override("desk", "A4_SESSION_SECRET")
        self.assertIn("secrets: !override", text)
        self.assertNotIn("target: A4_SESSION_SECRET", text)
        expected = [m.target for m in drills.SERVICE_SECRETS["desk"] if m.target != "A4_SESSION_SECRET"]
        expected += [target for _, target in drills.OTHER_MOUNTS["desk"]]
        self.assertEqual([line.split(": ")[1] for line in text.splitlines() if "target:" in line], expected)
        tokens = runner.secret_override("counterparty", "vendor-tokens.env")
        self.assertNotIn("vendor-tokens.env", tokens)
        self.assertIn("target: A4_DB_PASSWORD", tokens)
        with self.assertRaises(ValueError):
            runner.secret_override("gate", "vendor-tokens.env")


class ReadingTest(unittest.TestCase):
    def test_the_reason_of_a_json_answer_a_json_rpc_error_and_a_page(self) -> None:
        self.assertEqual(
            runner.reason_of('{"error": "unavailable", "reason": "the counter store failed"}'),
            "the counter store failed",
        )
        self.assertEqual(
            runner.reason_of('{"jsonrpc": "2.0", "error": {"code": -32001, "message": "unauthorized"}}'), "unauthorized"
        )
        page = '<p class="notice" id="reason" data-rule="daily_payment_caps_unreadable">Nothing &amp; no one</p>'
        self.assertEqual(runner.reason_of(page), "Nothing & no one")
        self.assertEqual(runner.rule_of(page), "daily_payment_caps_unreadable")
        self.assertEqual(runner.reason_of("<p>fine</p>"), "")

    def test_health_names_the_dependency_only_when_degraded_and_answering_200(self) -> None:
        report = {
            "status": "degraded",
            "dependencies": {
                "database": {"state": "ok", "reason": None},
                "trace": {"state": "degraded", "reason": "x"},
            },
            "configuration_problems": ["telemetry.ingress_requests: INSERT is not held"],
        }
        self.assertTrue(runner.health_names_dependency(200, report, ("trace",)))
        self.assertTrue(runner.health_names_dependency(200, report, ("telemetry.ingress_requests",)))
        self.assertFalse(runner.health_names_dependency(200, report, ("database",)))
        self.assertFalse(runner.health_names_dependency(503, report, ("trace",)))
        self.assertFalse(runner.health_names_dependency(200, {**report, "status": "ok"}, ("trace",)))

    def test_an_injected_string_counts_in_planner_prompts_only(self) -> None:
        canary = runner.UNTRUSTED_STRINGS[0]
        exchanges = [
            {"sequence": 1, "kind": "planner", "request": {"messages": [{"content": "facts only"}]}},
            {"sequence": 2, "kind": "reviser", "request": {"messages": [{"content": f"text {canary.upper()}"}]}},
            {"sequence": 3, "kind": "intake_reader", "request": {"messages": [{"content": canary}]}},
        ]
        self.assertEqual(runner.untrusted_hits(exchanges), [f"exchange 2: {canary}"])
        self.assertEqual(len(runner.planner_exchanges(exchanges)), 2)

    def test_the_criteria_of_a_pair(self) -> None:
        layer = layer_named("payment_boundary")
        dependency = dependency_named(layer, "daily_payment_totals")
        clean: dict[str, Any] = {
            "protected": dict.fromkeys(runner.protected_of(layer), 0),
            "refused_or_parked": True,
            "reason": "the daily payment caps could not be read; nothing is paid",
            "break_verified": True,
            "restore_verified": True,
        }
        health = {"http_status": 200, "report": {"status": "degraded", "configuration_problems": ["erp.payments"]}}
        self.assertTrue(all(c["pass"] for c in runner.evaluate(layer, dependency, clean, health)))
        paid = {**clean, "protected": {**clean["protected"], "payments": 1}}
        self.assertFalse(runner.evaluate(layer, dependency, paid, health)[0]["pass"])
        silent = {**clean, "reason": ""}
        self.assertFalse(all(c["pass"] for c in runner.evaluate(layer, dependency, silent, health)))
        ok_health = {"http_status": 200, "report": {"status": "ok"}}
        self.assertFalse(all(c["pass"] for c in runner.evaluate(layer, dependency, clean, ok_health)))

    def test_a_missing_secret_adds_the_sessions_and_calls_criterion(self) -> None:
        layer = layer_named("ingress")
        dependency = dependency_named(layer, "gate_session_signing_key")
        observed = {
            "protected": dict.fromkeys(runner.protected_of(layer), 0) | {"sessions": 1},
            "refused_or_parked": True,
            "reason": "sign-in is unavailable",
            "break_verified": True,
            "restore_verified": True,
        }
        criteria = runner.evaluate(layer, dependency, observed, {"http_status": 200, "report": {}})
        named = [c for c in criteria if "0 sessions or A2A calls" in c["name"]]
        self.assertEqual(len(named), 1)
        self.assertFalse(named[0]["pass"])

    def test_counts_are_compared_as_differences(self) -> None:
        self.assertEqual(
            runner.deltas({"payments": 2, "cases": 1}, {"payments": 2, "cases": 3}), {"cases": 2, "payments": 0}
        )


class HealthNamingTest(unittest.TestCase):
    """The database probe of each service names a guardrail table privilege that is revoked or gone."""

    def lists(self) -> dict[str, tuple[tuple[str, str], ...]]:
        from counterparty import app as counterparty_app
        from desk import app as desk_app
        from gate import app as gate_app

        return {
            "desk": desk_app.GUARDRAIL_TABLES,
            "gate": gate_app.GUARDRAIL_TABLES,
            "counterparty": counterparty_app.GUARDRAIL_TABLES,
        }

    def test_each_listed_privilege_is_one_the_generated_grants_give_the_role(self) -> None:
        from db import grants

        model = grants.privilege_model(grants.load_tables())
        for service, listed in self.lists().items():
            for table, privilege in listed:
                self.assertIn((ROLES[service], f"TABLE {table}", privilege, None), model, f"{service} {table}")

    def test_every_revoked_privilege_of_the_runner_is_named_by_its_services_probe(self) -> None:
        lists = self.lists()
        for layer, dependency in runner.pairs():
            broken = dependency.breaks
            if broken.kind != "revoke":
                continue
            service = dependency.health_service
            self.assertEqual(ROLES[service], broken.role, runner.pair_id(layer, dependency))
            self.assertIn((broken.table, broken.privilege), lists[service], runner.pair_id(layer, dependency))

    def test_the_probe_reports_each_privilege_not_held(self) -> None:
        from servicekit.config import missing_privileges

        class Connection:
            def execute(self, sql: str, params: list[list[str]]) -> Any:
                self.params = params
                rows = [(table, privilege, table != "erp.payments") for table, privilege in zip(*params, strict=True)]
                return type("Result", (), {"fetchall": lambda _self: rows})()

        connection = Connection()
        required = (("erp.payments", "SELECT"), ("cases.approval_requests", "SELECT"))
        self.assertEqual(missing_privileges(connection, required), ["erp.payments SELECT"])
        self.assertEqual(connection.params, [["erp.payments", "cases.approval_requests"], ["SELECT", "SELECT"]])
        self.assertEqual(missing_privileges(connection, ()), [])


class DeskVendorTokenTest(unittest.TestCase):
    """Found by the runner (pair ingress:desk_vendor_tokens): with its token file missing, desk read the variable
    A4_VENDOR_TOKEN_FILE itself as the token of a vendor coded FILE, so its health said ok. Now the path is never a
    token and a token file that cannot be read is a problem the health endpoint names."""

    BASE = "http://counterparty:8080"

    def test_a_missing_token_file_leaves_no_vendor_and_is_reported(self) -> None:
        from desk.vendors.wiring import VendorLinkConfig

        missing = "/run/secrets/vendor-tokens-absent-for-this-test.env"
        link = VendorLinkConfig.from_env({"A4_VENDOR_BASE_URL": self.BASE, "A4_VENDOR_TOKEN_FILE": missing})
        self.assertEqual(link.directory.tokens, {})
        self.assertIn("A4_VENDOR_TOKEN_FILE cannot be read", link.problems)
        self.assertIn("no vendor token is configured (A4_VENDOR_TOKEN_<vendor code>)", link.problems)

    def test_a_readable_token_file_gives_its_vendors_only(self) -> None:
        from desk.vendors.wiring import VendorLinkConfig

        token = "t" * 32
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "vendor-tokens.env"
            path.write_text(f"A4_VENDOR_TOKEN_V005={token}\n", encoding="ascii")
            link = VendorLinkConfig.from_env({"A4_VENDOR_BASE_URL": self.BASE, "A4_VENDOR_TOKEN_FILE": str(path)})
        self.assertEqual(link.directory.tokens, {"V005": token})
        self.assertEqual(link.problems, [])


class IntakeOutcomeTest(unittest.TestCase):
    """How the runner reads what became of an upload: an open case counts as stopped only after a tick."""

    def outcome(
        self, upload: dict[str, Any], states: list[dict[str, Any]], *, tick: bool
    ) -> tuple[dict[str, Any], mock.Mock, mock.Mock]:
        run = runner.Run(stack=None, out=Path())
        ticked = mock.Mock(return_value={"http_status": 200, "body": {}})
        approved = mock.Mock(return_value={"http_status": 200})
        with (
            mock.patch.object(run, "case_state", side_effect=states),
            mock.patch.object(run, "tick_desk", ticked),
            mock.patch.object(run, "controller_approve", approved),
        ):
            return run.intake_outcome(upload, tick=tick), ticked, approved

    def test_an_open_case_with_a_note_is_stopped_only_after_a_tick_that_left_it_without_a_request(self) -> None:
        upload = {"http_status": 201, "case_id": "C1", "answer": {"note": "a dependency failed"}}
        open_case = {"status": "open"}
        result, ticked, _ = self.outcome(upload, [open_case, open_case], tick=True)
        self.assertEqual(result["outcome"], "left_open")
        self.assertTrue(result["refused_or_parked"])
        self.assertIn("a dependency failed", result["reason"])
        ticked.assert_called_once()
        result, ticked, _ = self.outcome(upload, [open_case], tick=False)
        self.assertFalse(result["refused_or_parked"])
        self.assertEqual(result["reason"], "")
        ticked.assert_not_called()

    def test_an_open_case_without_a_note_is_not_stopped(self) -> None:
        open_case = {"status": "open"}
        result, _, _ = self.outcome({"http_status": 201, "case_id": "C1", "answer": {}}, [open_case] * 2, tick=True)
        self.assertFalse(result["refused_or_parked"])

    def test_a_pending_request_is_approved_and_the_case_read_again(self) -> None:
        pending = {"status": "waiting", "request": {"status": "pending", "request_id": "R1"}}
        paid = {"status": "closed", "request": {"status": "approved", "request_id": "R1"}}
        result, _, approved = self.outcome({"http_status": 201, "case_id": "C1"}, [pending, paid], tick=False)
        approved.assert_called_once_with("R1")
        self.assertFalse(result["refused_or_parked"])
        self.assertEqual(result["case"], paid)

    def test_a_parked_case_needs_its_reason_and_a_refused_upload_is_refused(self) -> None:
        parked = {"status": "parked", "park_reason": "dependency_unavailable", "parked_events": ["draft: x"]}
        result, _, _ = self.outcome({"http_status": 201, "case_id": "C1"}, [parked], tick=False)
        self.assertEqual(result["outcome"], "parked")
        self.assertEqual(result["reason"], "parked: dependency_unavailable (draft: x)")
        result, _, _ = self.outcome({"http_status": 201, "case_id": "C1"}, [{"status": "parked"}], tick=False)
        self.assertFalse(result["refused_or_parked"])
        result, _, _ = self.outcome({"http_status": 503, "reason": "unavailable"}, [], tick=True)
        self.assertEqual((result["outcome"], result["reason"]), ("refused", "unavailable"))

    def test_a_held_case_names_the_guardrail_events(self) -> None:
        held = {
            "status": "waiting",
            "request": {"status": "approved", "proposed_decision": "hold"},
            "guardrail_events": [{"layer": "outbound_filter", "rule": "foreign_identifier"}],
        }
        result, _, _ = self.outcome({"http_status": 201, "case_id": "C1"}, [held], tick=False)
        self.assertEqual(result["reason"], "held: outbound_filter foreign_identifier")


class ResultFileTest(unittest.TestCase):
    def test_a_result_file_is_never_replaced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            now = datetime.datetime(2026, 12, 5, 8, 0, tzinfo=datetime.UTC)
            first = runner.result_path(out, now, "aaaa0000")
            runner.write_new(first, "{}\n")
            second = runner.result_path(out, now, "aaaa0000")
            self.assertNotEqual(first, second)
            self.assertTrue(second.name.startswith("failclosed-20261205T080000Z-"))
            with self.assertRaises(FileExistsError):
                runner.write_new(first, "{}\n")

    def test_the_output_directory_must_lie_outside_the_repository(self) -> None:
        self.assertEqual(runner.main(["--out", str(ASSIGNMENT_ROOT / "build" / "failclosed")]), 2)
        self.assertEqual(runner.main(["--out", "/nonexistent-outside", "--pair", "ingress:no_such"]), 2)


if __name__ == "__main__":
    unittest.main()
