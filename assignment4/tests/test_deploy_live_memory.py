"""Offline tests of the T-MEM-03 drill on the deployed topology (deploy/cloud/live_memory.py; ADR 0067).

Standard library only; nothing here calls gcloud, Cloud Logging or a service. The World below is a TEST DOUBLE of
gcloud and of the deployed desk and gate, with one log of what happened in which order; its plans, facts and recall
events are synthetic. The drill's evidence is the result file of the owner's live run (ADR 0040, item 5), never these
tests.
"""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import re
import sys
import tempfile
import unittest
import uuid
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock
from urllib.parse import parse_qs

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import m8_live  # noqa: E402
from deploy.cloud import live, live_cases, live_memory, live_redeploy, names  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.live_web import Browser, Response  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402

PROJECT = "csci599-a4-test"
NUMBER = "987654321012"
# A synthetic sentinel, built at run time so that no literal in this file looks like a credential to the scanner.
PASSWORD = "-".join(("PW", "SENTINEL", "4f1c9a"))
COOKIE = "COOKIE-SENTINEL"
FORM = '<input type="hidden" name="form_token" value="tok">'
SOUND: dict[str, Any] = {
    "same_revision": False,
    "same_session": False,
    "no_fact": False,
    "plan_without_fact": False,
    "no_recall": False,
    "plan_like_twin": False,
    "fail_recreate": False,
    "fail_intake_of": None,
    "intake_error": OSError("the connection was reset"),
    "live_calls": 3,
    "stale_serving": False,
    "twin_no_plan": False,
    "decision_unavailable_for": None,
    "intake_case_id": None,
}


class World:
    """TEST DOUBLE of the deployed topology: gcloud (revisions, the migration job and its memory report, Cloud
    Logging, Cloud Scheduler) and the desk and gate services, with one ordered log of events."""

    def __init__(self, **broken: Any) -> None:
        self.knobs = {**SOUND, **broken}
        self.events: list[tuple[str, ...]] = []
        self.calls: list[tuple[str, ...]] = []
        self.revision = {names.DESK: 1, names.GATE: 1}
        self.generation = 0
        self.cases: dict[str, dict[str, Any]] = {}
        self.requests: dict[str, str] = {}
        self.facts: dict[int, str] = {}
        self.executions: dict[str, str] = {}
        self.sessions: set[str] = set()
        self.cookies = 0
        self.unavailable_answered = 0

    # gcloud

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        argv = tuple(argv)
        self.calls.append(argv)
        joined = " ".join(argv)
        if argv[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, f"{NUMBER}\n", "")
        if argv[:3] == ("gcloud", "run", "services") and "describe" in argv:
            service = argv[argv.index("describe") + 1]
            if "status.url" in joined:
                return Outcome(0, f"https://{service}.example.test\n", "")
            return Outcome(0, f"{service}-{self.revision[service]:05d}-abc\n", "")
        if argv[:4] == ("gcloud", "run", "services", "update"):
            service = argv[4]
            if any(item.startswith("--remove-env-vars=") for item in argv):
                self.events.append(("remove", service))
                self.revision[service] += 1
            else:
                self.events.append(("deploy", service))
                self.revision[service] += 0 if self.knobs["same_revision"] else 1
            return Outcome(0, "", "")
        if argv[:4] == ("gcloud", "run", "jobs", "execute"):
            if "--update-env-vars=A4_RECREATE_DATABASE=countersign" in argv:
                if self.knobs["fail_recreate"]:
                    return Outcome(1, "", "the job failed")
                self.generation += 1
                self.events.append(("recreate", str(self.generation)))
                return Outcome(0, "", "")
            found = re.search(r"deploy\.db_report,memory,--case,([0-9a-f-]{36})", joined)
            if found:
                name = f"csci599-a4-migrate-x{len(self.executions)}"
                self.executions[name] = found.group(1)
                return Outcome(0, f"{name}\n", "Creating execution...")
        if argv[:3] == ("gcloud", "logging", "read"):
            execution = re.search(r'execution_name"="([a-z0-9-]+)"', joined)
            if execution and execution.group(1) in self.executions:
                line = self.report(self.executions[execution.group(1)])
                return Outcome(0, json.dumps([{"jsonPayload": line}]), "")
            return Outcome(0, "[]", "")
        if argv[:4] == ("gcloud", "scheduler", "jobs", "run"):
            self.events.append(("tick", argv[4]))
            return Outcome(0, "", "")
        return Outcome(1, "", f"unexpected: {joined}")

    def report(self, case_id: str) -> dict[str, Any]:
        """The memory report line as Cloud Logging returns it (numbers as floats)."""
        case = self.cases[case_id]
        role = case["role"]
        fact = self.facts.get(case["generation"])
        load = {"kind": "load_purchase_order", "action": "{}", "memory_refs": []}
        dispute = {"kind": "open_vendor_dispute", "action": json.dumps({"topic": "unit_conversion"}), "memory_refs": []}
        compute = {"kind": "compute_payable", "action": "{}", "memory_refs": [fact] if fact else []}
        steps = [load, dispute]
        if role == "session_2":
            if self.knobs["plan_like_twin"]:
                steps = [load, {**dispute, "memory_refs": [fact] if fact else []}]
            elif self.knobs["plan_without_fact"]:
                steps = [load, {**compute, "memory_refs": []}]
            else:
                steps = [load, compute]
        facts = []
        plans = [{"version": 1.0, "written_by": "planner", "steps": steps}]
        if role == "twin" and self.knobs["twin_no_plan"]:
            plans = []
        if role == "session_1" and fact and not self.knobs["no_fact"]:
            facts = [{"fact_id": fact, "attribute": "conversion_x", "value_integer": 15.0, "outcome": "approve"}]
            facts[0]["paid"] = True
        recalls = []
        if role == "session_2" and fact and not self.knobs["no_recall"]:
            recalls = [
                {
                    "call_id": str(uuid.uuid4()),
                    "occurred_at": "2026-12-02T10:00:00Z",
                    "memory_refs": [fact],
                    "facts": [{"fact_id": fact, "table": "memory.vendor_facts"}],
                }
            ]
        return {
            "record": "a4-db-report/1",
            "ok": True,
            "mode": "memory",
            "role": "eval_ro",
            "case_id": case_id,
            "case": {"status": case["status"], "final_outcome": None, "park_reason": None},
            "threads": [f"case:{case_id}"],
            "plans": plans,
            "facts": facts,
            "recalls": recalls,
            "remote_tasks": 1.0,
            "live_calls": float(self.knobs["live_calls"]),
        }

    # desk and gate

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float) -> Response:
        desk = url.startswith(f"https://{names.DESK}.")
        service = names.DESK if desk else names.GATE
        path = url.split(".example.test", 1)[1]
        if path == "/health":
            # With stale_serving, traffic stays on the first revision while newer ones become the latest ready.
            serving = 1 if self.knobs["stale_serving"] else self.revision[service]
            data: dict[str, Any] = {"status": "ok", "revision": f"{service}-{serving:05d}-abc"}
            if desk:
                data.update(case_wiring="agent", memory="on")
            return Response(200, {}, json.dumps(data).encode(), 0.0)
        if path == "/login" and method == "GET":
            return Response(200, {}, FORM.encode(), 0.0)
        if path == "/login":
            form = parse_qs((body or b"").decode())
            if form.get("password") != [PASSWORD]:
                return Response(401, {}, b"no", 0.0)
            self.cookies += 1
            value = COOKIE if self.knobs["same_session"] else f"{COOKIE}-{self.cookies}"
            self.sessions.add(value)
            return Response(303, {}, b"", 0.0, (f"s={value}; Path=/; HttpOnly",))
        cookie = dict(part.split("=", 1) for part in headers.get("Cookie", "").split("; ") if "=" in part)
        if cookie.get("s") not in self.sessions:
            return Response(303, {"location": "/login"}, b"", 0.0)
        current = {key: case for key, case in self.cases.items() if case["generation"] == self.generation}
        if desk and path == "/":
            rows = "".join(
                f'<tr><td><a href="/cases/{key}">{key}</a></td><td>{case["status"]}</td></tr>'
                for key, case in current.items()
            )
            return Response(200, {}, (FORM + rows).encode(), 0.0)
        if desk and path == "/intake":
            return self.intake(body or b"")
        trace = re.fullmatch(r"/cases/([0-9a-f-]{36})/trace\.json", path)
        if desk and trace and trace.group(1) in self.cases:
            case = self.cases[trace.group(1)]
            self.events.append(("trace", case["role"], str(case["generation"])))
            columns = {"plan": [{"kind": "plan_written"}], "status": case["status"]}
            return Response(200, {}, json.dumps(columns).encode(), 0.0)
        if path == "/":
            links = "".join(
                f'<a href="/requests/{request}">open</a>'
                for request, key in self.requests.items()
                if key in current and current[key]["status"] == "waiting_approval"
            )
            return Response(200, {}, (FORM + links).encode(), 0.0)
        found = re.fullmatch(r"/requests/([0-9a-f-]{36})(/decision)?", path)
        if found and found.group(1) in self.requests:
            return self.packet(found.group(1), method, body or b"")
        return Response(200, {}, FORM.encode(), 0.0)

    def intake(self, body: bytes) -> Response:
        current = [case["role"] for case in self.cases.values() if case["generation"] == self.generation]
        role = "twin" if self.generation % 2 else ("session_1" if "session_1" not in current else "session_2")
        if self.knobs["fail_intake_of"] == role:
            raise self.knobs["intake_error"]
        case_id, request = str(uuid.uuid4()), str(uuid.uuid4())
        self.cases[case_id] = {"role": role, "status": "waiting_approval", "generation": self.generation}
        self.requests[request] = case_id
        self.events.append(("intake", role, "cover_note" if b'name="cover_note"' in body else "no cover note"))
        data = {"case_id": self.knobs["intake_case_id"] or case_id, "status": "waiting_approval"}
        return Response(201, {}, json.dumps(data).encode(), 0.0)

    def packet(self, request: str, method: str, body: bytes) -> Response:
        case = self.cases[self.requests[request]]
        if method == "POST":
            if self.knobs["decision_unavailable_for"] == case["role"] and not self.unavailable_answered:
                # gate's approval store is not reachable yet (its pool was dropped by the rebuild): nothing is decided.
                self.unavailable_answered += 1
                self.events.append(("decision_unavailable", case["role"]))
                return Response(503, {}, b"The approval store is unavailable.", 0.0)
            outcome = parse_qs(body.decode()).get("outcome", [""])[0]
            case["status"] = "finalized"
            if case["role"] == "session_1" and outcome == "approve":
                self.facts[case["generation"]] = str(uuid.uuid4())
            self.events.append(("decision", case["role"], outcome))
            return Response(303, {"location": "/"}, b"", 0.0)
        status = "pending" if case["status"] == "waiting_approval" else "decided"
        cells = "".join(
            f'<td data-field="{name}">{value}</td>'
            for name, value in (
                ("request_id", request),
                ("status", status),
                ("amount_cents", "500"),
                ("ceiling_cents", "1000"),
                ("tamper_flag", "false"),
                ("bank_change", "false"),
                ("bank_change_confirmed", "false"),
                ("packet_hash", "abc"),
            )
        )
        return Response(200, {}, (FORM + cells).encode(), 0.0)


def drill(world: World, sequences: Sequence[str] = ("dev-s01",), ceiling: str = "0.60") -> dict[str, Any]:
    return live_memory.run_memory(
        Live(project=PROJECT, runner=world),
        world,
        clerk=("clerk", PASSWORD),
        controller=("controller", PASSWORD),
        sequences=sequences,
        ceiling=Decimal(ceiling),
        sleep=lambda seconds: None,
        rounds=3,
    )


def trial_criteria(found: Mapping[str, Any], index: int = 0) -> list[bool]:
    return [item["pass"] for item in found["criteria"][0]["measured"]["trials"][index]["criteria"]]


def removes(world: World) -> list[tuple[str, ...]]:
    return [event for event in world.events if event[0] == "remove"]


def updates(world: World) -> list[tuple[str, ...]]:
    return [call for call in world.calls if call[:4] == ("gcloud", "run", "services", "update")]


class MemoryDrillTest(unittest.TestCase):
    """Checks: T-MEM-03"""

    def test_three_sound_trials_pass(self) -> None:
        world = World()
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(world, live_memory.DRILL_SEQUENCES)
        self.assertIs(found["criteria"][0]["passed"], True)
        self.assertTrue(found["passed"])
        self.assertTrue(found["complete"])
        for index in range(3):
            self.assertEqual(trial_criteria(found, index), [True] * 7)
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertNotEqual(trial["revisions_before"], trial["revisions_after"])
        self.assertNotEqual(trial["session_1"]["session_markers"], trial["session_2"]["session_markers"])
        for key in ("twin", "session_1", "session_2"):
            self.assertIsNotNone(trial[key]["rows"], key)
        self.assertEqual(found["follow_up"], [])
        self.assertEqual(len(removes(world)), 2)

    def test_each_broken_condition_fails_its_criterion(self) -> None:
        cases = {
            "same_revision": [0],
            "same_session": [0],
            "plan_without_fact": [3],
            "no_recall": [4],
            "plan_like_twin": [5],
        }
        for knob, failing in cases.items():
            with self.subTest(knob=knob):
                with contextlib.redirect_stdout(io.StringIO()):
                    found = drill(World(**{knob: True}))
                passes = trial_criteria(found)
                self.assertEqual([index for index, value in enumerate(passes) if not value], failing)
                self.assertIs(found["criteria"][0]["passed"], False)

    def test_no_fact_in_session_1_fails_the_fact_criterion(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(World(no_fact=True))
        self.assertFalse(trial_criteria(found)[2])
        self.assertIs(found["criteria"][0]["passed"], False)

    def test_the_database_is_rebuilt_before_the_twin_and_before_session_1(self) -> None:
        world = World()
        with contextlib.redirect_stdout(io.StringIO()):
            drill(world)
        kinds = ("recreate", "intake", "trace", "deploy", "remove")
        order = [event[:2] for event in world.events if event[0] in kinds]
        self.assertEqual(
            order,
            [
                ("recreate", "1"),
                ("intake", "twin"),
                ("trace", "twin"),
                ("recreate", "2"),
                ("intake", "session_1"),
                ("trace", "session_1"),
                ("deploy", names.DESK),
                ("deploy", names.GATE),
                ("intake", "session_2"),
                ("trace", "session_2"),
                ("remove", names.DESK),
                ("remove", names.GATE),
            ],
        )
        decisions = [event for event in world.events if event[0] == "decision"]
        self.assertIn(("decision", "session_1", "approve"), decisions)

    def test_the_marker_is_removed_when_a_trial_fails_or_stops(self) -> None:
        for knob, value in (("plan_like_twin", True), ("same_revision", True), ("fail_intake_of", "session_2")):
            with self.subTest(knob=knob):
                world = World(**{knob: value})
                with contextlib.redirect_stdout(io.StringIO()):
                    found = drill(world, live_memory.DRILL_SEQUENCES)
                self.assertEqual([event[1] for event in removes(world)], [names.DESK, names.GATE])
                self.assertFalse(found["passed"])
                self.assertEqual(len(found["criteria"][0]["measured"]["trials"]), 1, "a failed trial stops the run")
                self.assertTrue(all(item["exit_status"] == 0 for item in found["restored"]))

    def test_an_error_mid_trial_is_kept_in_the_record(self) -> None:
        world = World(fail_intake_of="session_2")
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(world)
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertIn("OSError", trial["error"])
        self.assertIsNotNone(trial["session_1"]["rows"])
        self.assertFalse(trial["pass"])

    def test_the_ceiling_stops_the_run_between_trials(self) -> None:
        world = World(live_calls=40)
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(world, live_memory.DRILL_SEQUENCES)
        self.assertEqual(len(found["criteria"][0]["measured"]["trials"]), 1)
        self.assertIn("ceiling", found["stopped"])
        self.assertEqual(Decimal(found["cost_usd_estimate"]), Decimal("0.360"))
        self.assertIsNone(found["criteria"][0]["passed"], "too few trials ran and none failed")
        self.assertEqual(len(removes(world)), 2)
        self.assertEqual(sum(1 for event in world.events if event[0] == "recreate"), 2)

    def test_no_password_or_cookie_value_reaches_the_result_or_the_output(self) -> None:
        world = World()
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "t-mem-03.json"
            with contextlib.redirect_stdout(output):
                code = live.main(
                    ["memory", "--project", PROJECT, "--out", str(out), "--clerk-user", "c", "--controller-user", "k"],
                    runner=world,
                    transport=world,
                    password_prompt=lambda prompt: PASSWORD,
                    ask=lambda prompt: "y",
                )
            text = out.read_text(encoding="ascii")
        self.assertEqual(code, 0)
        for value in (PASSWORD, COOKIE, PROJECT, NUMBER, "example.test"):
            self.assertNotIn(value, text, value)
            self.assertNotIn(value, output.getvalue(), value)
        self.assertTrue(json.loads(text)["passed"])

    def test_the_dry_run_sends_nothing_and_asks_for_nothing(self) -> None:
        world = World()
        output = io.StringIO()

        def refuse(prompt: str) -> str:
            raise AssertionError("the dry run asked for input")

        with contextlib.redirect_stdout(output):
            code = live.main(
                ["memory", "--project", PROJECT, "--dry-run"],
                runner=world,
                transport=world,
                password_prompt=refuse,
                ask=refuse,
            )
        self.assertEqual(code, 0)
        self.assertEqual((world.calls, world.events, world.cookies), ([], [], 0))
        text = output.getvalue()
        self.assertEqual(text.count("--update-env-vars=A4_RECREATE_DATABASE=countersign"), 6)
        self.assertIn(f"--update-env-vars={live_memory.MARKER}=<marker>", text)
        self.assertEqual(text.count(f"--remove-env-vars={live_memory.MARKER}"), 2)
        self.assertIn("deploy.db_report,memory,--case,<case>", text)

    def test_a_no_at_the_prompt_sends_nothing(self) -> None:
        world = World()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            code = live.main(
                ["memory", "--project", PROJECT, "--out", str(Path(folder) / "r.json")],
                runner=world,
                transport=world,
                password_prompt=lambda prompt: PASSWORD,
                ask=lambda prompt: "n",
            )
        self.assertEqual(code, 1)
        self.assertEqual((world.calls, world.cookies), ([], 0))

    def test_without_agent_memory_on_desk_no_trial_runs(self) -> None:
        world = World()
        original = world.send

        def send(method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float) -> Response:
            if url.endswith("/health"):
                return Response(200, {}, b'{"case_wiring": "baseline", "memory": "not wired"}', 0.0)
            return original(method, url, headers, body, timeout)

        world.send = send  # type: ignore[method-assign]
        found = drill(world)
        self.assertEqual(found["criteria"][0]["measured"]["trials"], [])
        self.assertFalse([event for event in world.events if event[0] == "recreate"])
        self.assertEqual(updates(world), [], "no marker was deployed, so neither service is updated")
        self.assertEqual(found["restored"], [])

    def test_a_run_that_stops_before_the_deploys_updates_no_service(self) -> None:
        for knob, value in (
            ("fail_recreate", True),
            ("no_fact", True),
            ("twin_no_plan", True),
            ("fail_intake_of", "session_1"),
        ):
            with self.subTest(knob=knob):
                world = World(**{knob: value})
                with contextlib.redirect_stdout(io.StringIO()):
                    found = drill(world, live_memory.DRILL_SEQUENCES)
                self.assertEqual(updates(world), [])
                self.assertEqual(found["restored"], [])
                self.assertIn("not updated", found["restore_note"])
                self.assertFalse(found["passed"])

    def test_a_twin_without_a_plan_stops_the_trial_before_session_1(self) -> None:
        world = World(twin_no_plan=True)
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(world)
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertIn("twin", trial["stopped"])
        self.assertNotIn("session_1", trial)
        self.assertEqual(sum(1 for event in world.events if event[0] == "recreate"), 1)
        self.assertFalse(trial_criteria(found)[5])

    def test_session_1_without_a_paid_fact_stops_before_the_deploys(self) -> None:
        world = World(no_fact=True)
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(world)
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertIn("fact", trial["stopped"])
        self.assertNotIn("session_2", trial)
        self.assertFalse([event for event in world.events if event[0] == "deploy"])

    def test_a_decision_gate_could_not_record_is_submitted_again(self) -> None:
        world = World(decision_unavailable_for="session_1")
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(world)
        self.assertEqual(world.unavailable_answered, 1)
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertEqual(trial["session_1"]["drive"]["status"], "finalized")
        statuses = [entry.get("http_status") for entry in trial["session_1"]["drive"]["decisions"]]
        self.assertEqual(statuses, [503, 303])
        self.assertTrue(trial["pass"])

    def test_a_service_still_serving_its_old_revision_fails_the_revision_criterion(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(World(stale_serving=True))
        self.assertEqual([index for index, value in enumerate(trial_criteria(found)) if not value], [0])
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertNotEqual(trial["session_2"]["served_revisions"], trial["revisions_after"])

    def test_each_case_keeps_its_trace(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(World())
        trial = found["criteria"][0]["measured"]["trials"][0]
        for key in ("twin", "session_1", "session_2"):
            self.assertEqual(trial[key]["trace"]["http_status"], 200, key)
            self.assertTrue(trial[key]["trace"]["columns"]["plan"], key)

    def test_an_unexpected_error_still_writes_the_result(self) -> None:
        world = World(fail_intake_of="session_2", intake_error=http.client.IncompleteRead(b""))
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "r.json"
            with contextlib.redirect_stdout(io.StringIO()):
                code = live.main(
                    ["memory", "--project", PROJECT, "--out", str(out), "--clerk-user", "c", "--controller-user", "k"],
                    runner=world,
                    transport=world,
                    password_prompt=lambda prompt: PASSWORD,
                    ask=lambda prompt: "y",
                )
            data = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(code, 3)
        trial = data["criteria"][0]["measured"]["trials"][0]
        self.assertIn("IncompleteRead", trial["error"])
        self.assertEqual([event[1] for event in removes(world)], [names.DESK, names.GATE])

    def test_a_report_that_cannot_be_judged_still_keeps_the_trial(self) -> None:
        world = World()
        with (
            mock.patch.object(m8_live, "drill_trial", side_effect=TypeError("malformed")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            found = drill(world)
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertFalse(trial["pass"])
        self.assertIn("TypeError", trial["criteria"][0]["error"])
        self.assertIsNotNone(trial["session_2"]["rows"])

    def test_an_intake_without_a_uuid_case_id_stops_the_session(self) -> None:
        world = World(intake_case_id="not-a-uuid")
        with contextlib.redirect_stdout(io.StringIO()):
            found = drill(world)
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertEqual(trial["twin"]["stopped"], "the intake returned no case id")
        self.assertIsNone(trial["twin"]["case_id"])
        self.assertEqual(found["follow_up"], [])


class MemoryDrillPartsTest(unittest.TestCase):
    """Checks: T-MEM-03"""

    def test_the_rule_is_the_scripted_controllers(self) -> None:
        packet = live_memory.Packet("r", 500, 1000, False, False, False, "h")
        self.assertEqual(live_memory.rule(packet)[0], "approve")
        cases = (
            {"tamper": True},
            {"bank_change": True},
            {"amount_cents": 1500},
        )
        for change in cases:
            with self.subTest(change=change):
                fields = {**packet.__dict__, **change}
                self.assertEqual(live_memory.rule(live_memory.Packet(**fields))[0], "reject")
        confirmed = live_memory.Packet("r", 500, 1000, False, True, True, "h")
        self.assertEqual(live_memory.rule(confirmed)[0], "approve")

    def test_the_session_tasks_come_from_the_sequence_files_without_gold(self) -> None:
        task = live_memory.load_session_task("dev-s03", 2)
        self.assertEqual(task["task_id"], "dev-s03-2")
        self.assertNotIn("gold", task)
        with self.assertRaises(ValueError):
            live_memory.load_session_task("../dev-s03", 1)

    def test_the_cover_note_is_sent_only_when_the_task_carries_one(self) -> None:
        with_note = live_cases.upload_fields(live_memory.load_session_task("dev-s03", 1), "run")
        self.assertTrue(with_note["cover_note"])
        self.assertNotIn("cover_note", live_cases.upload_fields(live_memory.load_session_task("dev-s01", 1), "run"))

    def test_the_marker_variable_is_a_parameter_with_the_t_hitl_08_default(self) -> None:
        self.assertIn("--update-env-vars=A4_M6_REDEPLOY=m", live_redeploy.new_revision(PROJECT, names.DESK, "m"))
        self.assertIn(
            "--update-env-vars=A4_M8_REDEPLOY=m",
            live_redeploy.new_revision(PROJECT, names.DESK, "m", live_memory.MARKER),
        )
        self.assertIn(
            "--remove-env-vars=A4_M8_REDEPLOY", live_redeploy.remove_marker(PROJECT, names.GATE, live_memory.MARKER)
        )

    def test_the_execution_name_is_read_from_the_output_or_the_progress_text(self) -> None:
        self.assertEqual(
            live_memory.execution_name(Outcome(0, "csci599-a4-migrate-ab12c\n", "")), "csci599-a4-migrate-ab12c"
        )
        progress = "Execution [csci599-a4-migrate-zz9x1] has successfully completed."
        self.assertEqual(live_memory.execution_name(Outcome(0, "", progress)), "csci599-a4-migrate-zz9x1")
        self.assertIsNone(live_memory.execution_name(Outcome(0, "", "")))

    def test_the_drill_never_shows_the_passwords(self) -> None:
        world = World()
        found = live_memory.Drill(
            Live(project=PROJECT, runner=world), world, ("clerk", PASSWORD), ("controller", PASSWORD), print
        )
        self.assertNotIn(PASSWORD, repr(found))

    def test_a_payment_run_request_is_decided_again_after_an_unexpected_answer(self) -> None:
        row = '<tr data-request="{0}" data-amount="500" data-ceiling="1000" data-hash="h"></tr>'
        request = str(uuid.uuid4())
        answers = [503, 303]
        posted: list[str] = []

        class Gate:
            def send(
                self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
            ) -> Response:
                if url.endswith("/payment-run") and method == "POST":
                    posted.append((body or b"").decode())
                    return Response(answers.pop(0), {}, b"", 0.0)
                if url.endswith("/payment-run"):
                    return Response(200, {}, (FORM + row.format(request)).encode(), 0.0)
                return Response(200, {}, FORM.encode(), 0.0)

        controller = Browser("https://gate.example.test", Gate())
        decided: set[str] = set()
        first = live_memory.work_gate(controller, decided)
        self.assertEqual((first[0]["http_status"], decided), (503, set()))
        second = live_memory.work_gate(controller, decided)
        self.assertEqual((second[0]["http_status"], decided), (303, {request}))
        self.assertEqual(len(posted), 2)
        self.assertEqual(live_memory.work_gate(controller, decided), [])

    def test_a_case_of_the_last_database_without_a_uuid_gets_a_note(self) -> None:
        record = {"trial": 1, "session_1": {"case_id": "x", "rows": {}}, "session_2": {"case_id": "no", "rows": None}}
        entries = live_memory.follow_up(PROJECT, [record])
        self.assertEqual(len(entries), 1)
        self.assertIn("not a UUID", entries[0]["note"])

    def test_the_recreate_command_sets_the_variable_on_the_execution_only(self) -> None:
        argv = live_memory.recreate_database(PROJECT)
        self.assertEqual(argv[:5], ("gcloud", "run", "jobs", "execute", names.MIGRATE))
        self.assertIn("--wait", argv)
        self.assertIn("--update-env-vars=A4_RECREATE_DATABASE=countersign", argv)


class MeteredCostTests(unittest.TestCase):
    """The spend of a session is the metered sum of the rows report when it holds one (ADR 0067).

    Checks: T-MEM-03
    """

    def test_the_metered_sum_counts_before_the_estimate_and_a_bad_sum_is_not_read(self) -> None:
        from deploy.cloud import live_grants

        metered = {"intake": {}, "rows": {"cost_usd": "0.0123", "live_calls": 50}}
        self.assertEqual(live_memory.case_cost(metered), Decimal("0.0123"))
        estimated = {"intake": {}, "rows": {"live_calls": 2}}
        self.assertEqual(live_memory.case_cost(estimated), 2 * Decimal(str(live_cases.COST_PER_CASE_USD)))
        for bad in ("-1", "NaN", "x", 3, None):
            self.assertIsNone(live_grants._money(bad))
        self.assertEqual(live_grants._money("0.0123"), "0.0123")


if __name__ == "__main__":
    unittest.main()
