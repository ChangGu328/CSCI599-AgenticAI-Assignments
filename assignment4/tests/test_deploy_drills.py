"""Offline tests of the failure-drill runner (deploy/drills.py) and of deploy/compose_up.py.

Standard library only; nothing here runs Docker or calls a service. The drills' pass conditions are pure
functions, run here on answers that the services gave on the local Compose stack on 2026-11-25 (the
constants marked RECORDED, trimmed to the fields the functions read) and on edited copies of them. The
drill results are the evidence of the checks these tests serve; a mapped test here is never that evidence
(ADR 0040, item 5).
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import compose_up, drills  # noqa: E402
from deploy import tick as tick_driver  # noqa: E402
from deploy.compose_subset import parse  # noqa: E402


def dependencies(**states: str) -> dict[str, dict[str, str | None]]:
    return {
        name.replace("__", ":"): {"state": state, "reason": None if state == "ok" else "recorded reason"}
        for name, state in states.items()
    }


# RECORDED: desk's health while gate was paused (case desk/gate/hang of T-GATE-36).
DESK_GATE_HUNG: dict[str, Any] = {
    "configuration_problems": [],
    "dependencies": {
        "database": {"reason": None, "state": "ok"},
        "gate": {"reason": "probe failed: ReadTimeout", "state": "degraded"},
        "model_provider": {"reason": None, "state": "ok"},
        "secret:database": {"reason": None, "state": "ok"},
        "secret:edge": {"reason": None, "state": "ok"},
        "secret:session": {"reason": None, "state": "ok"},
        "trace": {"reason": None, "state": "ok"},
    },
    "fault_injection": None,
    "process_started_at": "2026-11-25T06:07:10.397384Z",
}
DESK_ALL_OK: dict[str, Any] = copy.deepcopy(DESK_GATE_HUNG)
DESK_ALL_OK["dependencies"]["gate"] = {"reason": None, "state": "ok"}
# RECORDED: gate's health with A4_SESSION_SECRET absent.
GATE_SESSION_ABSENT: dict[str, Any] = {
    "configuration_problems": ["secret A4_SESSION_SECRET is absent"],
    "dependencies": {
        "database": {"reason": None, "state": "ok"},
        "desk": {"reason": None, "state": "ok"},
        "secret:database": {"reason": None, "state": "ok"},
        "secret:edge": {"reason": None, "state": "ok"},
        "secret:session": {"reason": "absent or malformed", "state": "degraded"},
        "trace": {"reason": None, "state": "ok"},
    },
    "process_started_at": "2026-11-25T06:08:12.203133Z",
}
# desk's health with A4_DB_PASSWORD absent: no database settings, so the database probe and the trace store are
# degraded too, each with a reason that names secret:database (the reason rule, deploy.drills.REASON_RULE).
SECRET_REASON = "not configured: secret:database (A4_DB_PASSWORD) is absent or malformed"
DESK_DATABASE_PASSWORD_ABSENT: dict[str, Any] = {
    "dependencies": {
        **dependencies(model_provider="ok", gate="ok", secret__session="ok", secret__edge="ok"),
        "database": {"state": "degraded", "reason": SECRET_REASON},
        "trace": {"state": "degraded", "reason": f"no trace store: the database is {SECRET_REASON}"},
        "secret:database": {"state": "degraded", "reason": "absent or malformed"},
    },
    "process_started_at": "2026-11-25T07:00:00.000000Z",
}
# RECORDED: rows of case desk/database/refuse of T-GATE-37 (bound 8 s).
LOGIN_500: dict[str, Any] = {
    "request": "POST /login",
    "needs_broken": True,
    "http_status": 500,
    "seconds": 0.012,
    "reason": None,
}
QUEUE_503: dict[str, Any] = {
    "request": "GET /",
    "needs_broken": True,
    "http_status": 503,
    "seconds": 0.016,
    "reason": "The case store is unavailable.",
}
HEALTH_200: dict[str, Any] = {
    "request": "GET /health",
    "needs_broken": False,
    "http_status": 200,
    "seconds": 0.05,
    "reason": None,
}
# RECORDED: the intake of case desk/model_provider/http_5xx (model reader with A4_FAULTS).
INTAKE_PARKED: dict[str, Any] = {
    "request": "POST /intake",
    "needs_broken": True,
    "judged_as": "in-flight intake",
    "http_status": 201,
    "seconds": 4.109,
    "reason": None,
    "body": {
        "case_id": "c0ffee00-0000-4000-8000-000000000001",
        "status": "parked",
        "park_reason": "dependency_unavailable",
    },
}
# RECORDED: gate's tick answers in case gate/desk/http_429 of T-GATE-38.
OUTBOX = ("b28745f7-9b03-417d-8156-4c37f9f9e8bc", "9c3f556c-5c1d-4377-ab58-6857018724be")
GATE_TICK_429: dict[str, Any] = {
    "outbox_ids": list(OUTBOX),
    "rows_left_pending": 2,
    "during": {
        "http_status": 200,
        "seconds": 0.029,
        "body": {
            "service": "gate",
            "items": [{"delivered": False, "detail": "desk answered HTTP 429", "outbox_id": o} for o in OUTBOX],
        },
    },
    "pending_at_recovery": list(OUTBOX),
    "late": {"outbox_ids": []},
    "after": {
        "http_status": 200,
        "seconds": 0.101,
        "body": {
            "service": "gate",
            "items": [{"delivered": True, "detail": "desk answered HTTP 200", "outbox_id": o} for o in OUTBOX],
        },
    },
    "after_again": {"http_status": 200, "seconds": 0.005, "body": {"service": "gate", "items": []}},
    "cases": [
        {
            "case_id": "f686b41b-deaa-41a2-acd4-18e0301a6e60",
            "status": "finalized",
            "payments": 1,
            "outbox_delivered": True,
        },
        {
            "case_id": "158fb7ef-d69e-4019-b848-c8a565160336",
            "status": "finalized",
            "payments": 1,
            "outbox_delivered": True,
        },
    ],
}
# RECORDED: gate's tick while the database was stopped.
GATE_TICK_NO_DATABASE: dict[str, Any] = {
    "http_status": 200,
    "seconds": 0.019,
    "body": {"items": [], "note": "the outbox is unavailable: OperationalError", "service": "gate"},
}
# desk's tick answers: the boundary-probe item pending with the error's name, or completed with its statements.
DESK_TICK_PENDING: dict[str, Any] = {
    "http_status": 200,
    "seconds": 3.1,
    "body": {
        "service": "desk",
        "items": [{"item": "boundary_probe", "outcome": "pending", "reason": "OperationalError"}],
    },
}
DESK_TICK_DONE: dict[str, Any] = {
    "http_status": 200,
    "seconds": 0.2,
    "body": {
        "service": "desk",
        "items": [
            {
                "item": "boundary_probe",
                "role": "desk_rw",
                "statements": [{"table": "erp.payments", "outcome": "refused"}],
            }
        ],
    },
}
# RECORDED: case desk/database/hang of T-GATE-39.
SHUTDOWN_DESK_DATABASE_HUNG: dict[str, Any] = {
    "exit_code": 0,
    "exit_seconds": 2.387,
    "unhandled_exceptions": 0,
    "inflight": [
        {
            "label": "case X, waiting for approval",
            "case_id": "5d1d7a4e-0000-4000-8000-000000000002",
            "during": {"status": "open", "park_reason": None, "request_status": "pending"},
            "after": {"status": "finalized"},
        },
        {
            "label": "case Y, its intake in flight at SIGTERM",
            "case_id": None,
            "not_created_reason": "intake answered 503: intake failed: ConnectionTimeout",
        },
    ],
}
# RECORDED: the build table of gate's status page and the list of counterparty's, as headless Chrome dumped them.
GATE_STATUS_DOM = (
    '<table id="build-table">  <tbody><tr><th>Build identifier</th><td data-field="build_id">build-aa677edd3952</td>'
    '</tr>  <tr><th>Revision</th><td data-field="revision">compose-gate</td></tr>  <tr><th>Process start time</th>'
    '<td data-field="process_started_at">2026-11-25T06:06:44.630777Z</td></tr>  <tr><th>Image digest prefix</th>'
    '<td data-field="image_digest_prefix">d500aff77d73</td></tr>  <tr><th>Overall</th><td class="ok">ok</td></tr>'
    "</tbody></table>"
)
COUNTERPARTY_STATUS_DOM = (
    '<dl>      <dt>service</dt><dd data-field="service">counterparty</dd>      <dt>build_id</dt>'
    '<dd data-field="build_id">build-aa677edd3952</dd>      <dt>revision</dt><dd data-field="revision">'
    'compose-counterparty</dd>      <dt>process_started_at</dt><dd data-field="process_started_at">'
    '2026-11-25T06:06:44.519018Z</dd>      <dt>image_digest_prefix</dt><dd data-field="image_digest_prefix">'
    "e42415936402</dd>    </dl>"
)
GATE_IMAGE = "sha256:d500aff77d73" + "0" * 52
IMAGE_IDS = {service: "sha256:" + f"{index}" * 64 for index, service in enumerate(compose_up.DIGEST_SERVICES, start=1)}
GATE_HEALTH: dict[str, Any] = {
    "service": "gate",
    "build_id": "build-aa677edd3952",
    "revision": "compose-gate",
    "process_started_at": "2026-11-25T06:06:44.630777Z",
    "image_digest_prefix": "d500aff77d73",
}


def startup_observation(polls: Sequence[dict[str, Any]], **changes: Any) -> dict[str, Any]:
    observation: dict[str, Any] = {
        "polls": list(polls),
        "pages": [
            {"request": "GET /health", "needs_broken": False, "http_status": 200},
            {"request": "GET /", "needs_broken": False, "http_status": 200},
        ],
        "container": {
            "first": {"started_at": "2026-11-25T06:07:09.9Z", "restart_count": 0, "running": True},
            "after_60s": {"started_at": "2026-11-25T06:07:09.9Z", "restart_count": 0, "running": True},
            "after_60s_seconds": 61.004,
        },
        "restore": {
            "mode": "same process",
            "polls": [
                {
                    "t": 0.0,
                    "http_status": 200,
                    "report": DESK_ALL_OK,
                    "process_started_at": DESK_ALL_OK["process_started_at"],
                }
            ],
        },
    }
    observation.update(changes)
    return observation


def poll(t: float, report: dict[str, Any] | None, status: int | None = 200) -> dict[str, Any]:
    entry: dict[str, Any] = {"t": t, "http_status": status}
    if report is not None:
        entry["report"] = report
        entry["process_started_at"] = report.get("process_started_at")
    return entry


class CaseListTests(unittest.TestCase):
    """Checks: T-GATE-36, T-GATE-37, T-GATE-38, T-GATE-39"""

    def test_each_check_lists_every_service_dependency_and_failure_kind_that_its_method_names(self) -> None:
        startup = drills.startup_cases()
        self.assertEqual(len(startup), 30)
        self.assertEqual(len(drills.request_cases()), 18)
        self.assertEqual(len(drills.tick_cases()), 16)
        self.assertEqual(len(drills.shutdown_cases()), 12)
        ids = {case.case_id for case in startup}
        self.assertIn("desk/secret:edge(edge_tick)/malformed", ids)
        self.assertIn("counterparty/secret:database(database_password)/absent", ids)
        self.assertNotIn("desk/model_provider/http_429", ids, "start-up names refused and hung only")
        self.assertIn("desk/model_provider/http_429", {case.case_id for case in drills.request_cases()})
        self.assertIn("gate/desk/http_5xx", {case.case_id for case in drills.tick_cases()})
        self.assertNotIn("counterparty", {case.service for case in drills.tick_cases()})
        self.assertNotIn("counterparty/database/http_429", {case.case_id for case in drills.request_cases()})
        self.assertEqual({case.kind for case in drills.shutdown_cases()}, {drills.REFUSE, drills.HANG})

    def test_a_case_filter_keeps_the_cases_whose_id_holds_a_text(self) -> None:
        kept = drills.selected(drills.request_cases(), ["gate/desk/"])
        self.assertEqual([case.kind for case in kept], ["refuse", "hang", "http_429", "http_5xx"])
        self.assertEqual(len(drills.selected(drills.request_cases(), [])), 18)

    def test_start_up_cases_with_the_same_break_run_as_one_episode(self) -> None:
        grouped = dict(drills.episodes(drills.startup_cases()))
        self.assertEqual(
            [case.service for case in grouped[("container:db", "refuse")]], ["desk", "gate", "counterparty"]
        )
        self.assertEqual([case.service for case in grouped[("secret:session", "absent")]], ["desk", "gate"])
        self.assertEqual([case.service for case in grouped[("container:gate", "hang")]], ["desk"])
        self.assertEqual(sum(len(group) for group in grouped.values()), 30)

    def test_the_drilled_secrets_are_the_secrets_of_the_compose_file(self) -> None:
        document = parse((ASSIGNMENT_ROOT / "deploy" / "compose" / "compose.yaml").read_text(encoding="utf-8"))
        services = document["services"]
        assert isinstance(services, dict)
        for name in drills.SERVICES:
            with self.subTest(service=name):
                service = services[name]
                assert isinstance(service, dict) and isinstance(service["secrets"], list)
                declared = {item["target"]: item["source"] for item in service["secrets"] if isinstance(item, dict)}
                expected = {mount.target: mount.source for mount in drills.SERVICE_SECRETS[name]}
                expected.update({target: source for source, target in drills.OTHER_MOUNTS[name]})
                self.assertEqual(declared, expected)

    def test_an_absent_secret_is_dropped_and_a_malformed_one_is_mounted_from_a_short_value(self) -> None:
        malformed = Path("/scratch/overrides/malformed-value")
        text = drills.secret_override_text(
            [("desk", "session", drills.ABSENT), ("gate", "edge_tick", drills.MALFORMED)], malformed
        )
        desk, gate = text.split("  gate:\n")
        self.assertIn("secrets: !override", desk)
        self.assertNotIn("A4_SESSION_SECRET", desk)
        for target in ("A4_DB_PASSWORD", "A4_EDGE_SECRET_RESUME", "A4_EDGE_SECRET_TICK", "model-keys.env"):
            self.assertIn(f"target: {target}", desk)
        self.assertIn("- source: drill_malformed\n        target: A4_EDGE_SECRET_TICK", gate)
        self.assertIn('file: "/scratch/overrides/malformed-value"', gate)
        only = drills.secret_override_text([("counterparty", "database_password", drills.ABSENT)], malformed)
        # From M7 counterparty also mounts the vendor tokens and the model key file, which stay.
        self.assertEqual(
            only,
            "services:\n  counterparty:\n    secrets: !override\n"
            "      - source: vendor_tokens\n        target: vendor-tokens.env\n"
            "      - source: model_keys\n        target: model-keys.env\n",
        )
        with self.assertRaises(ValueError):
            drills.secret_override_text([("desk", "session", drills.HANG)], malformed)
        self.assertLess(
            len(drills.MALFORMED_VALUE), min(m.min_length for ms in drills.SERVICE_SECRETS.values() for m in ms)
        )

    def test_the_recorded_timeouts_are_read_from_their_sources(self) -> None:
        timeouts = drills.recorded_timeouts()
        self.assertEqual(set(timeouts), set(drills.TIMEOUT_SOURCES))
        self.assertTrue(all(value > 0 for value in timeouts.values()))
        self.assertEqual(
            drills.read_constant("A = 1\nRESUME_TIMEOUT_SECONDS = 120.0\n", "RESUME_TIMEOUT_SECONDS"), 120.0
        )
        self.assertEqual(drills.read_constant("X: float = 2  # seconds\n", "X"), 2.0)
        with self.assertRaises(LookupError):
            drills.read_constant("OTHER_X = 3\n", "X")
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for path, name, _ in drills.TIMEOUT_SOURCES.values():
                target = root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                existing = target.read_text(encoding="utf-8") if target.exists() else ""
                target.write_text(existing + f"{name} = 4\n", encoding="utf-8")
            planted = drills.recorded_timeouts(root)
        self.assertEqual(set(planted.values()), {4.0})
        self.assertEqual(drills.TIMEOUT_SOURCES[("desk", "model_provider")][1], "CALL_DEADLINE_SECONDS")

    def test_the_tick_deadline_is_the_tick_driver_timeout(self) -> None:
        self.assertEqual(drills.TICK_DEADLINE_SECONDS, tick_driver.TIMEOUT_SECONDS)
        self.assertEqual(drills.EDGE_TOKEN_HEADER, tick_driver.EDGE_TOKEN_HEADER)

    def test_the_placeholder_key_file_names_both_providers_and_holds_no_key(self) -> None:
        text = drills.placeholder_key_text()
        self.assertEqual([line.split("=")[0] for line in text.splitlines()], list(drills.KEY_NAMES))
        self.assertTrue(all(line.endswith("=" + drills.PLACEHOLDER) for line in text.splitlines()))

    def test_the_drill_override_only_points_the_provider_hosts_at_desks_loopback(self) -> None:
        document = parse((ASSIGNMENT_ROOT / "deploy" / "compose" / "compose.drill.yaml").read_text(encoding="utf-8"))
        self.assertEqual(
            document,
            {
                "services": {
                    "desk": {
                        "extra_hosts": ["api.anthropic.com:127.0.0.1", "generativelanguage.googleapis.com:127.0.0.1"]
                    }
                }
            },
        )

    def test_the_runner_refuses_a_result_folder_inside_the_repository_and_missing_sign_in_names(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as printed:
            self.assertEqual(drills.main(["--out", str(ASSIGNMENT_ROOT / "build" / "drills")]), 2)
        self.assertIn("outside the repository", printed.getvalue())
        with (
            tempfile.TemporaryDirectory() as temporary,
            mock.patch.dict("os.environ", {}, clear=True),
            contextlib.redirect_stderr(io.StringIO()) as printed,
        ):
            self.assertEqual(drills.main(["--out", temporary]), 2)
        self.assertIn("A4_HARNESS_CLERK", printed.getvalue())

    def test_secret_values_are_scrubbed_from_results(self) -> None:
        secret = "s" * 12 + "-value"
        text = drills.scrub(json.dumps({"log": f"token {secret} seen", "short": "abc"}), [secret, "abc"])
        self.assertNotIn(secret, text)
        self.assertIn("[redacted]", text)
        self.assertIn("abc", text, "values shorter than eight characters are left alone")


class StartupVerdictTests(unittest.TestCase):
    """Checks: T-GATE-36"""

    def test_a_recorded_case_passes(self) -> None:
        polls = [poll(0.023, None, None), poll(1.028, DESK_GATE_HUNG)]
        verdict = drills.startup_verdict(startup_observation(polls), "gate")
        self.assertTrue(verdict["pass"], verdict["failures"])
        self.assertEqual(verdict["health_match_seconds"], 1.028)
        self.assertEqual(verdict["restored_ok_seconds"], 0.0)

    def test_the_health_report_must_name_the_broken_dependency_and_only_it_within_thirty_seconds(self) -> None:
        self.assertTrue(drills.names_only(GATE_SESSION_ABSENT, "secret:session"))
        self.assertFalse(drills.names_only(GATE_SESSION_ABSENT, "desk"))
        self.assertFalse(drills.names_only(DESK_ALL_OK, "gate"))
        late = [poll(31.0, DESK_GATE_HUNG)]
        verdict = drills.startup_verdict(startup_observation(late), "gate")
        self.assertFalse(verdict["pass"])
        self.assertIn("within 30 s", verdict["failures"][0])

    def test_a_dependency_that_needs_the_broken_one_may_be_degraded_only_when_its_reason_names_it(self) -> None:
        restore = {"mode": "restart", "polls": [poll(2.0, DESK_ALL_OK)]}
        verdict = drills.startup_verdict(
            startup_observation([poll(1.0, DESK_DATABASE_PASSWORD_ABSENT)], restore=restore), "secret:database"
        )
        self.assertTrue(verdict["pass"], verdict["failures"])
        self.assertEqual(verdict["degraded_naming_the_cause"], ["database", "trace"])
        silent = copy.deepcopy(DESK_DATABASE_PASSWORD_ABSENT)
        silent["dependencies"]["trace"]["reason"] = "no trace store; waits for the ledger schema of M2"
        verdict = drills.startup_verdict(startup_observation([poll(1.0, silent)], restore=restore), "secret:database")
        self.assertFalse(verdict["pass"])
        self.assertIn("database, secret:database, trace", verdict["failures"][0])
        self.assertTrue(drills.names_cause("probe failed: database refused", "database"))
        self.assertFalse(drills.names_cause("not configured: secret:database is absent", "database"))
        self.assertFalse(drills.names_cause(None, "database"))

    def test_restarts_a_stopped_container_a_failing_page_and_a_new_process_after_the_restore_fail(self) -> None:
        polls = [poll(1.0, DESK_GATE_HUNG)]
        restarted = startup_observation(polls)
        restarted["container"]["after_60s"] = {
            "started_at": "2026-11-25T06:07:40Z",
            "restart_count": 1,
            "running": True,
        }
        failures = drills.startup_verdict(restarted, "gate")["failures"]
        self.assertTrue(any("restarted 1 times" in text for text in failures))
        self.assertTrue(any("started again" in text for text in failures))
        page = startup_observation(polls, pages=[{"request": "GET /status", "needs_broken": False, "http_status": 503}])
        self.assertIn("GET /status answered 503, not 200", drills.startup_verdict(page, "gate")["failures"])
        skipped = startup_observation(polls, pages=[{"request": "GET /", "needs_broken": True, "skipped": "needs it"}])
        self.assertTrue(drills.startup_verdict(skipped, "gate")["pass"])
        other = dict(DESK_ALL_OK, process_started_at="2026-11-25T06:09:00.000000Z")
        moved = startup_observation(polls, restore={"mode": "same process", "polls": [poll(3.0, other)]})
        self.assertIn(
            "the all-ok report after the restore came from another process",
            drills.startup_verdict(moved, "gate")["failures"],
        )
        restart = startup_observation(polls, restore={"mode": "restart", "polls": [poll(3.0, other)]})
        self.assertTrue(drills.startup_verdict(restart, "gate")["pass"])
        never = startup_observation(polls, restore={"mode": "restart", "polls": [poll(3.0, DESK_GATE_HUNG)]})
        self.assertFalse(drills.startup_verdict(never, "gate")["pass"])
        early = startup_observation(polls)
        early["container"]["after_60s_seconds"] = 59.0
        self.assertFalse(drills.startup_verdict(early, "gate")["pass"])


class RequestTests(unittest.TestCase):
    """Checks: T-GATE-37"""

    def test_a_request_that_needs_the_broken_dependency_must_get_503_with_a_reason(self) -> None:
        self.assertEqual(drills.request_failures(QUEUE_503, baseline_status=200, bound=8.0), [])
        failures = drills.request_failures(LOGIN_500, baseline_status=303, bound=8.0)
        self.assertEqual(
            failures,
            ["POST /login: HTTP 500", "POST /login: needs the broken dependency but answered 500 (reason: None)"],
        )
        silent = dict(QUEUE_503, reason=None)
        self.assertEqual(len(drills.request_failures(silent, baseline_status=200, bound=8.0)), 1)

    def test_a_request_that_does_not_need_it_keeps_its_healthy_baseline_status(self) -> None:
        self.assertEqual(drills.request_failures(HEALTH_200, baseline_status=200, bound=8.0), [])
        self.assertEqual(
            drills.request_failures(HEALTH_200, baseline_status=303, bound=8.0),
            ["GET /health: answered 200, the healthy baseline answered 303"],
        )

    def test_no_answer_and_a_late_answer_fail(self) -> None:
        reset = {
            "request": "GET /",
            "needs_broken": True,
            "http_status": None,
            "seconds": 0.2,
            "error": "RemoteProtocolError",
        }
        self.assertEqual(
            drills.request_failures(reset, baseline_status=200, bound=8.0),
            ["GET /: no answer (RemoteProtocolError) after 0.2 s"],
        )
        late = dict(QUEUE_503, seconds=9.1)
        self.assertEqual(
            drills.request_failures(late, baseline_status=200, bound=8.0), ["GET /: answered after 9.1 s, above 8 s"]
        )

    def test_the_intake_of_a_case_that_needs_the_failing_model_is_judged_as_the_parked_in_flight_case(self) -> None:
        self.assertEqual(drills.request_failures(INTAKE_PARKED, baseline_status=201, bound=305.0), [])
        waiting = copy.deepcopy(INTAKE_PARKED)
        waiting["body"] = {"case_id": "c0ffee00-0000-4000-8000-000000000001", "status": "waiting_approval"}
        self.assertEqual(len(drills.request_failures(waiting, baseline_status=201, bound=305.0)), 1)

    def test_an_in_flight_case_must_not_be_lost_and_must_end_after_recovery(self) -> None:
        held = {
            "label": "case X",
            "case_id": "f686b41b-deaa-41a2-acd4-18e0301a6e60",
            "during": {"status": "open", "held_reason": "the resume waits in gate's outbox after 1 failed deliveries"},
            "after": {"status": "finalized"},
        }
        self.assertEqual(drills.inflight_failures(held), [])
        parked_forever = {
            "label": "case Y",
            "case_id": "c0ffee00-0000-4000-8000-000000000001",
            "during": {"status": "parked", "park_reason": "dependency_unavailable"},
            "after": {"status": "parked", "park_reason": "dependency_unavailable"},
        }
        self.assertEqual(
            drills.inflight_failures(parked_forever),
            ["case Y: did not end after recovery (status parked, dependency_unavailable)"],
        )
        no_reason = dict(parked_forever, during={"status": "parked"}, after={"status": "finalized"})
        self.assertEqual(drills.inflight_failures(no_reason), ["case Y: parked without a reason"])
        refused = {"label": "case Y", "case_id": None, "not_created_reason": "intake answered 503: intake failed"}
        self.assertEqual(drills.inflight_failures(refused), [])
        self.assertEqual(drills.inflight_failures({"label": "case Z", "case_id": None}), ["case Z: lost (no case row)"])
        stuck = dict(held, after={"status": "finalized", "outbox_delivered": False})
        self.assertEqual(
            drills.inflight_failures(stuck), ["case X: its resume is still undelivered in gate's outbox after recovery"]
        )
        vanished = dict(held, during={"status": None})
        self.assertIn("case X: lost (no case row after the failure)", drills.inflight_failures(vanished))

    def test_the_reason_comes_from_the_json_body_or_the_pages_notice(self) -> None:
        self.assertEqual(drills.reason_of("application/json", "", {"error": "unavailable", "reason": "r"}), "r")
        page = '<main><p class="notice" id="reason">The case store is unavailable.</p></main>'
        self.assertEqual(drills.reason_of("text/html; charset=utf-8", page, None), "The case store is unavailable.")
        self.assertIsNone(drills.reason_of("text/html", "<p>nothing</p>", None))
        self.assertIsNone(drills.reason_of("text/plain", "Internal Server Error", None))


class TickTests(unittest.TestCase):
    """Checks: T-GATE-38"""

    def test_desks_tick_keeps_the_probe_pending_with_a_reason_only_while_the_database_is_broken(self) -> None:
        self.assertEqual(drills.desk_tick_failures(DESK_TICK_PENDING, needs_broken=True, deadline=30.0), [])
        self.assertEqual(drills.desk_tick_failures(DESK_TICK_DONE, needs_broken=False, deadline=30.0), [])
        self.assertEqual(len(drills.desk_tick_failures(DESK_TICK_PENDING, needs_broken=False, deadline=30.0)), 1)
        self.assertEqual(len(drills.desk_tick_failures(DESK_TICK_DONE, needs_broken=True, deadline=30.0)), 1)
        empty = {"http_status": 200, "seconds": 0.1, "body": {"service": "desk", "items": []}}
        self.assertEqual(
            drills.desk_tick_failures(empty, needs_broken=False, deadline=30.0),
            ["the tick reported no boundary-probe item"],
        )

    def test_a_tick_must_answer_200_with_an_item_list_within_the_deadline(self) -> None:
        self.assertEqual(drills.tick_answer_failures(GATE_TICK_NO_DATABASE, 30.0), [])
        self.assertEqual(
            drills.tick_answer_failures({"http_status": None, "seconds": 30.0, "error": "ReadTimeout"}, 30.0),
            ["the tick got no answer within 30 s (ReadTimeout)"],
        )
        slow = dict(GATE_TICK_NO_DATABASE, seconds=31.0)
        self.assertEqual(drills.tick_answer_failures(slow, 30.0), ["the tick answered after 31.0 s, above 30 s"])
        self.assertEqual(
            drills.tick_answer_failures({"http_status": 503, "seconds": 0.1, "body": {"error": "x"}}, 30.0),
            ["the tick answered 503", "the tick answer has no item list"],
        )

    def test_a_recorded_gate_case_passes(self) -> None:
        self.assertEqual(drills.gate_tick_failures(GATE_TICK_429, broken="desk", deadline=30.0), [])
        no_database = dict(GATE_TICK_429, during=GATE_TICK_NO_DATABASE)
        self.assertEqual(drills.gate_tick_failures(no_database, broken="database", deadline=30.0), [])
        silent = dict(GATE_TICK_429, during=dict(GATE_TICK_NO_DATABASE, body={"items": [], "service": "gate"}))
        self.assertEqual(
            drills.gate_tick_failures(silent, broken="database", deadline=30.0),
            ["during: the outbox cannot be read and the tick names no reason"],
        )

    def test_a_repeated_delivery_a_second_payment_and_a_row_left_undelivered_fail(self) -> None:
        repeated = copy.deepcopy(GATE_TICK_429)
        repeated["after_again"] = repeated["after"]
        failures = drills.gate_tick_failures(repeated, broken="desk", deadline=30.0)
        self.assertIn("after_again: a delivered row was sent again", failures)
        self.assertIn("a row was reported delivered more than once", failures)
        paid_twice = copy.deepcopy(GATE_TICK_429)
        paid_twice["cases"][0]["payments"] = 2
        self.assertIn(
            "case f686b41b-deaa-41a2-acd4-18e0301a6e60 has 2 payments, not 1",
            drills.gate_tick_failures(paid_twice, broken="desk", deadline=30.0),
        )
        missed = copy.deepcopy(GATE_TICK_429)
        missed["after"]["body"]["items"] = missed["after"]["body"]["items"][:1]
        self.assertIn(
            f"after: outbox row {OUTBOX[1]} was not delivered exactly once by the next tick",
            drills.gate_tick_failures(missed, broken="desk", deadline=30.0),
        )
        unreported = copy.deepcopy(GATE_TICK_429)
        unreported["during"]["body"]["items"] = []
        self.assertEqual(len(drills.gate_tick_failures(unreported, broken="desk", deadline=30.0)), 2)
        nothing = dict(GATE_TICK_429, rows_left_pending=0)
        self.assertIn(
            "no outbox row was left pending by the failure",
            drills.gate_tick_failures(nothing, broken="desk", deadline=30.0),
        )

    def test_a_parked_case_is_pending_while_the_dependency_fails_and_completed_once_after_recovery(self) -> None:
        case = "c0ffee00-0000-4000-8000-000000000009"

        def answer(*items: dict[str, Any]) -> dict[str, Any]:
            return {
                "http_status": 200,
                "seconds": 0.5,
                "body": {"service": "desk", "items": [*DESK_TICK_DONE["body"]["items"], *items]},
            }

        running = {
            "item": "case",
            "case_id": case,
            "outcome": "running",
            "reason": "still running when the budget ended",
        }
        done = {"item": "case", "case_id": case, "from": "open with no live segment", "outcome": "waiting_approval"}
        self.assertEqual(drills.pickup_failures(answer(running), answer(done), answer(), case), [])
        parked = {"item": "case", "case_id": case, "outcome": "parked", "reason": "dependency_unavailable"}
        self.assertEqual(drills.pickup_failures(answer(parked), answer(done), answer(), case), [])
        failures = drills.pickup_failures(answer(), answer(), answer(done), case)
        self.assertEqual(len(failures), 3)
        self.assertEqual(len(drills.case_items(answer(done, running), case)), 2)

    def test_deliveries_are_counted_per_outbox_row(self) -> None:
        counts = drills.delivered_counts([GATE_TICK_429["during"], GATE_TICK_429["after"], GATE_TICK_429["after"]])
        self.assertEqual(counts, {OUTBOX[0]: 2, OUTBOX[1]: 2})


class ShutdownTests(unittest.TestCase):
    """Checks: T-GATE-39"""

    def test_a_recorded_case_passes(self) -> None:
        self.assertEqual(drills.shutdown_failures(SHUTDOWN_DESK_DATABASE_HUNG), [])

    def test_a_late_or_failed_exit_and_an_unhandled_exception_fail(self) -> None:
        late = dict(SHUTDOWN_DESK_DATABASE_HUNG, exit_seconds=120.4)
        self.assertEqual(drills.shutdown_failures(late), ["the process exited after 120.4 s, above 10 s"])
        killed = dict(SHUTDOWN_DESK_DATABASE_HUNG, exit_code=137)
        self.assertEqual(drills.shutdown_failures(killed), ["exit code 137, not 0"])
        never = dict(SHUTDOWN_DESK_DATABASE_HUNG, exit_code=None, exit_seconds=None)
        self.assertEqual(len(drills.shutdown_failures(never)), 2)
        noisy = dict(SHUTDOWN_DESK_DATABASE_HUNG, unhandled_exceptions=1)
        self.assertEqual(drills.shutdown_failures(noisy), ["1 unhandled exceptions in the log"])

    def test_a_parked_case_that_does_not_finish_after_the_next_start_fails(self) -> None:
        parked = copy.deepcopy(SHUTDOWN_DESK_DATABASE_HUNG)
        parked["inflight"][1] = {
            "label": "case Y",
            "case_id": "c0ffee00-0000-4000-8000-000000000003",
            "during": {"status": "parked", "park_reason": "dependency_unavailable"},
            "after": {"status": "parked", "park_reason": "dependency_unavailable"},
        }
        self.assertEqual(
            drills.shutdown_failures(parked),
            ["case Y: did not end after recovery (status parked, dependency_unavailable)"],
        )

    def test_tracebacks_in_a_log_are_counted(self) -> None:
        log = (
            'INFO:     172.18.0.1:57664 - "POST /login HTTP/1.1" 500 Internal Server Error\n'
            "ERROR:    Exception in ASGI application\nTraceback (most recent call last):\n"
            '  File "/app/src/servicekit/web.py", line 112, in password_matches\n'
            "psycopg.OperationalError: connection failed\nINFO:     Finished server process [1]\n"
        )
        self.assertEqual(drills.count_unhandled(log), 1)
        self.assertEqual(drills.count_unhandled("INFO:     Shutting down\n"), 0)


class IdentityTests(unittest.TestCase):
    """Checks: T-GATE-92"""

    def test_the_status_pages_identity_fields_are_read_from_the_dumped_dom(self) -> None:
        self.assertEqual(
            drills.status_fields(GATE_STATUS_DOM), {k: v for k, v in GATE_HEALTH.items() if k != "service"}
        )
        fields = drills.status_fields(COUNTERPARTY_STATUS_DOM)
        self.assertEqual(fields["image_digest_prefix"], "e42415936402")
        self.assertEqual(set(fields), set(drills.IDENTITY_FIELDS))

    def test_the_page_must_equal_the_health_endpoint_and_show_the_running_images_digest_prefix(self) -> None:
        page = drills.status_fields(GATE_STATUS_DOM)
        self.assertEqual(drills.identity_failures(page, GATE_HEALTH, GATE_IMAGE), [])
        self.assertEqual(
            drills.identity_failures(page, dict(GATE_HEALTH, revision="other"), GATE_IMAGE),
            ["the page's revision differs from the health endpoint's"],
        )
        unknown = dict(page, image_digest_prefix="unknown")
        failures = drills.identity_failures(unknown, dict(GATE_HEALTH, image_digest_prefix="unknown"), GATE_IMAGE)
        self.assertEqual(failures, ["the image digest prefix is not that of the container's image"])
        self.assertEqual(len(drills.identity_failures({}, GATE_HEALTH, GATE_IMAGE)), 5)

    def test_after_a_restart_the_page_shows_a_later_start_and_the_same_build(self) -> None:
        before = drills.status_fields(GATE_STATUS_DOM)
        after = dict(before, process_started_at="2026-11-25T06:06:50.597177Z")
        self.assertEqual(drills.restart_failures(before, after), [])
        self.assertEqual(
            drills.restart_failures(before, before), ["the page shows no later process start time after the restart"]
        )
        self.assertEqual(
            drills.restart_failures(before, dict(after, build_id="build-other")),
            ["the build identifier changed across the restart"],
        )


class ComposeUpTests(unittest.TestCase):
    """Checks: T-GATE-92"""

    def fake_runner(self, container_ids: dict[str, str]) -> tuple[list[list[str]], compose_up.Runner]:
        calls: list[list[str]] = []

        def run(arguments: Sequence[str], env: Any) -> tuple[int, str]:
            calls.append(list(arguments))
            if arguments[:3] == ["docker", "image", "inspect"] and "{{.Id}}" in arguments:
                return 0, IMAGE_IDS[arguments[-1].removeprefix("csci599-a4-")] + "\n"
            if arguments[:3] == ["docker", "image", "inspect"]:
                return 0, json.dumps(["PATH=/usr/bin", "A4_BUILD_ID=build-0123456789ab"])
            if arguments[:2] == ["docker", "inspect"]:
                return 0, container_ids[arguments[-1].removeprefix("csci599-a4-").removesuffix("-1")] + "\n"
            if arguments[:2] == ["docker", "compose"]:
                self.assertEqual(env["A4_IMAGE_DIGEST_DESK"], IMAGE_IDS["desk"])
                self.assertEqual(env["A4_BUILD_ID"], "build-0123456789ab")
                self.assertNotIn("A4_FAULTS_DESK", env)
                return 0, ""
            return 1, ""

        return calls, run

    def test_the_stack_starts_with_each_local_image_id_as_its_digest(self) -> None:
        calls, run = self.fake_runner(IMAGE_IDS)
        printed = io.StringIO()
        with mock.patch.dict("os.environ", {"A4_FAULTS_DESK": "database=refuse"}), contextlib.redirect_stdout(printed):
            status = compose_up.main(["--eval", "--drill"], run=run)
        self.assertTrue(json.loads(printed.getvalue())["containers_run_those_images"]["desk"])
        self.assertEqual(status, 0)
        up = next(call for call in calls if call[:2] == ["docker", "compose"])
        self.assertEqual(up[-3:], ["up", "-d", "--no-build"])
        self.assertIn("deploy/compose/compose.drill.yaml", up)

    def test_a_container_that_runs_another_image_fails_the_start(self) -> None:
        _, run = self.fake_runner(dict(IMAGE_IDS, gate="sha256:" + "f" * 64))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(compose_up.main([], run=run), 1)

    def test_the_parsers_accept_only_an_image_id_and_a_safe_build_identifier(self) -> None:
        self.assertEqual(compose_up.parse_image_id(" sha256:" + "a" * 64 + "\n"), "sha256:" + "a" * 64)
        self.assertIsNone(compose_up.parse_image_id("sha256:" + "a" * 63))
        self.assertIsNone(compose_up.parse_image_id("Error: No such image"))
        self.assertEqual(compose_up.build_id_from_env(["A=1", "A4_BUILD_ID=build-1"]), "build-1")
        self.assertIsNone(compose_up.build_id_from_env(["A4_BUILD_ID=has space"]))
        self.assertEqual(compose_up.digest_variable("counterparty"), "A4_IMAGE_DIGEST_COUNTERPARTY")
        env = compose_up.up_environment(
            {"A4_FAULTS_GATE": "desk=hang", "HOME": "/h"}, "b", {"desk": "d"}, "/k", "c" * 40
        )
        self.assertEqual(
            env,
            {
                "HOME": "/h",
                "A4_BUILD_ID": "b",
                "A4_BUILD_COMMIT": "c" * 40,
                "A4_IMAGE_DIGEST_DESK": "d",
                "A4_MODEL_KEY_FILE_HOST": "/k",
            },
        )
        self.assertEqual(
            compose_up.compose_arguments(["a.yaml"], "up"),
            ["docker", "compose", "-p", "csci599-a4", "-f", "a.yaml", "up"],
        )


if __name__ == "__main__":
    unittest.main()
