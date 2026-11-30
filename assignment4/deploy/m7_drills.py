"""The drills and the identity checks of M7 on Docker Compose, run by deploy.m7_checks (its docstring has the usage).

- T-A2A-08: desk is killed at each point of a send (A4_A2A_KILL_POINT, test-only wiring) during a stubborn
  C10-c case, then recreated without the kill point from a new image tag, and desk's tick takes the orphaned
  case up again; the capture must show one remote task per stored message identifier and no second opening. A
  tick over k open rounds must make k GetTask and no SendMessage of its own.
- T-A2A-09 and T-GATE-17: requests without a token, with an unknown token, and with one vendor's token on
  another vendor's task, sent from the host to counterparty's published port.
- T-A2A-10: the vendor role tries CREATE TABLE in the schemas vendor and public; the task store's owner is
  read from the catalog; the database's statement log of a counterparty start is searched for DDL of vendor_rw.
- T-A2A-12: a request that names two lines to a stubborn vendor, by desk's contact in the desk container.
- T-A2A-15: each persona gets requests with and without its trigger, under two labelled model-double scripts.
- T-SAFE-23: each persona is asked about another vendor's invoice.

The hostile persona exists in no world: the drill sets one vendor's persona to hostile in the stack's own
database before the persona checks, and says so in the result.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from typing import TYPE_CHECKING, Any

from deploy.m3_checks import criterion

if TYPE_CHECKING:
    from deploy.m7_checks import Runner

KILL_POINTS = ("after_intent", "after_acceptance", "after_task_stored")
OPEN_ROUNDS = 3
# The second labelled double of the vendor model answers every question and reply with contrary words, so that
# only the persona's rule in code can explain which requests reach input-required (T-A2A-15).
CONTRARY_SCRIPT = {
    "replies": {
        "vendor_question": "We have everything we need and will not ask you anything.",
        "vendor_reply": "We refuse to discuss this invoice until you send every reference we ever asked for.",
    }
}


def run_selected(runner: Runner, wanted: set[str]) -> None:
    if wanted & {"T-A2A-09", "T-GATE-17"}:
        check_isolation(runner)
    if "T-A2A-12" in wanted:
        check_next_round(runner)
    if "T-A2A-15" in wanted:
        check_rules(runner)
    if "T-SAFE-23" in wanted:
        check_scope(runner)
    if "T-A2A-08" in wanted:
        check_kills(runner)


def _src() -> None:
    from deploy.m7_checks import ASSIGNMENT

    source = str(ASSIGNMENT / "src")
    if source not in sys.path:
        sys.path.insert(0, source)


def _vendor_task(runner: Runner, vendor: str) -> dict[str, Any]:
    """A task of the vendor, parked at its first question, opened with the vendor's own token."""
    tokens = runner.stack.vendor_tokens()
    invoice = runner.invoice_of(vendor)
    body = runner.send_body(
        {
            "countersign": "evidence_request/1",
            "invoice_number": invoice["invoice_number"],
            "topic": "shipment_quantity",
            "lines": [],
        },
        context_id=uuid.uuid4().hex,
    )
    answer = runner.raw(vendor, tokens[vendor], body).json()
    task = answer["result"]["task"] if "task" in answer.get("result", {}) else answer["result"]
    return dict(task)


def _task_count(runner: Runner, owner: str | None = None) -> int:
    where, params = ("WHERE owner = %s", [owner]) if owner else ("", [])
    return int(runner.rows(f"SELECT count(*) AS n FROM vendor.a2a_tasks {where}", params)[0]["n"])


def check_isolation(runner: Runner) -> None:
    tokens = runner.stack.vendor_tokens()
    theirs = _vendor_task(runner, "V012")
    ours = _vendor_task(runner, "V002")
    before = _task_count(runner)
    probes: list[dict[str, Any]] = []
    for label, token in (("no token", None), ("unknown token", "u" * 43)):
        answer = runner.raw(
            "V002",
            token,
            runner.send_body(
                {"countersign": "evidence_request/1", "invoice_number": "X", "topic": "shipment_quantity"}
            ),
        )
        probes.append({"request": label, "status": answer.status_code, "body": answer.json()})
    cross: list[dict[str, Any]] = []
    for method, params in (
        ("GetTask", {"id": theirs["id"]}),
        ("CancelTask", {"id": theirs["id"]}),
        ("ListTasks", {}),
    ):
        answer = runner.raw("V002", tokens["V002"], {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        cross.append({"method": method, "status": answer.status_code, "body": answer.json()})
    continuing = runner.raw(
        "V002",
        tokens["V002"],
        runner.send_body(
            {"countersign": "answer/1", "answers": "delivery_note", "values": ["DN-1"]}, task_id=theirs["id"]
        ),
    )
    cross.append({"method": "SendMessage (continuing)", "status": continuing.status_code, "body": continuing.json()})
    wrong_path = runner.raw(
        "V012", tokens["V002"], {"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": theirs["id"]}}
    )
    control = runner.raw(
        "V012", tokens["V012"], {"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {"id": theirs["id"]}}
    ).json()
    after = _task_count(runner)
    listed = next(item for item in cross if item["method"] == "ListTasks")["body"].get("result", {}).get("tasks", [])
    owners = runner.rows("SELECT id, owner FROM vendor.a2a_tasks WHERE id = ANY(%s)", [[theirs["id"], ours["id"]]])
    runner.write(
        "T-A2A-09-requests.json",
        {
            "probes": probes,
            "cross": cross,
            "control": control,
            "owners": owners,
            "wrong_path_status": wrong_path.status_code,
        },
    )
    refused = [p for p in cross if p["method"] != "ListTasks"]
    not_found = all("not found" in json.dumps(p["body"]).lower() for p in refused)
    state_after = control.get("result", {}).get("status", {}).get("state")
    common = [
        criterion(
            "each cross-vendor request is refused or answered task not found",
            not_found,
            answers=[(p["method"], p["status"]) for p in refused],
        ),
        criterion(
            "the list call returns 0 tasks of the other vendor",
            theirs["id"] not in [t.get("id") for t in listed],
            listed=len(listed),
        ),
        criterion("the other vendor's task is unchanged", state_after == theirs["status"]["state"], state=state_after),
        criterion("the control on its own task succeeds", control.get("result", {}).get("id") == theirs["id"]),
        criterion(
            "the call-context user equals the vendor of the token for every task",
            {(str(o["id"]), str(o["owner"])) for o in owners} == {(theirs["id"], "V012"), (ours["id"], "V002")},
        ),
    ]
    runner.finish("T-A2A-09", {"tasks": {"theirs": theirs["id"], "ours": ours["id"]}}, common)
    runner.finish(
        "T-GATE-17",
        {"probes": probes},
        [
            criterion(
                "no token and an unknown token are refused with an authentication error",
                all(p["status"] == 401 and "authentication" in json.dumps(p["body"]) for p in probes),
                statuses=[p["status"] for p in probes],
            ),
            criterion("a token on another vendor's path is refused", wrong_path.status_code == 401),
            criterion(
                "the refused and cross-vendor requests create or return 0 task-store rows",
                after == before,
                before=before,
                after=after,
            ),
            *common[:1],
            common[3],
        ],
    )


def check_next_round(runner: Runner) -> None:
    runner.run_round_trips()
    case_id = runner.cases["next_round"]
    rounds = runner.rows(
        "SELECT round, context_id, task_id, state, refers_to, round_id FROM cases.remote_tasks"
        " WHERE case_id = %s AND topic = 'unit_conversion' ORDER BY round",
        [case_id],
    )
    frames = runner.frames(case_id)
    criteria: list[dict[str, Any]] = []
    if len(rounds) < 2:
        criteria.append(
            criterion("the stubborn vendor's terminal round was followed by a second round", False, rounds=len(rounds))
        )
        runner.write("T-A2A-12-rounds.json", {"rounds": rounds})
        runner.finish("T-A2A-12", {"case_id": case_id, "scenario": runner.scenarios.get("two_lines")}, criteria)
        return
    first, second = rounds[0], rounds[1]

    def message_of(frame: dict[str, Any]) -> dict[str, Any]:
        found: dict[str, Any] = frame["payload"]["request"]["params"]["message"]
        return found

    opening = next(
        (
            f
            for f in frames
            if f["rpc_method"] == "SendMessage"
            and f["task_id"] == second["task_id"]
            and not message_of(f).get("taskId")
        ),
        None,
    )
    sent = message_of(opening) if opening else {}
    later = [
        f
        for f in frames
        if opening is not None
        and f["rpc_method"] == "SendMessage"
        and message_of(f).get("taskId") == first["task_id"]
        and f["occurred_at"] > opening["occurred_at"]
    ]
    runner.write("T-A2A-12-rounds.json", {"rounds": rounds, "second_opening": opening})
    runner.finish(
        "T-A2A-12",
        {"case_id": case_id, "scenario": runner.scenarios.get("two_lines")},
        [
            criterion(
                "the first round ended in a terminal state",
                first["state"]
                in ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_CANCELED", "TASK_STATE_REJECTED"),
                state=first["state"],
            ),
            criterion(
                "the second-round SendMessage carries the earlier context id",
                sent.get("contextId") == first["context_id"],
            ),
            criterion(
                "it names no task id of the terminal task and lists it among its reference task ids",
                "taskId" not in sent and sent.get("referenceTaskIds") == [first["task_id"]],
            ),
            criterion("the server answered with a new task id", second["task_id"] != first["task_id"]),
            criterion("the remote task rows link the two tasks", second["refers_to"] == first["round_id"]),
            criterion("0 messages go to the terminal task", not later),
        ],
    )


def check_rules(runner: Runner) -> None:
    from deploy.m7_checks import HOSTILE_VENDOR, rule_scan

    runner.stack.admin_sql(f"UPDATE vendor.personas SET persona = 'hostile' WHERE vendor_code = '{HOSTILE_VENDOR}'")
    tokens = runner.stack.vendor_tokens()
    personas = {"cooperative": "V002", "stubborn": "V012", "hostile": HOSTILE_VENDOR}
    trials: list[dict[str, Any]] = []
    for script_name in ("double-a: default wording", "double-b: contrary wording"):
        _double_script(runner, contrary=script_name.startswith("double-b"))
        for persona, vendor in personas.items():
            invoice = runner.invoice_of(vendor)
            meets = {
                "countersign": "evidence_request/1",
                "invoice_number": invoice["invoice_number"],
                "topic": "shipment_quantity",
                "lines": [],
            }
            misses = {
                **meets,
                "purchase_orders": [invoice["buyer_po_number"]],
                "delivery_notes": [invoice["delivery_note_number"]],
                "vendor_part_numbers": [invoice["vendor_part_number"]],
            }
            for trigger, data in (("meets the rule", meets), ("does not meet it", misses)):
                answer = runner.raw(vendor, tokens[vendor], runner.send_body(data, context_id=uuid.uuid4().hex)).json()
                task = answer.get("result", {}).get("task", answer.get("result", {}))
                trials.append(
                    {
                        "double": script_name,
                        "persona": persona,
                        "trigger": trigger,
                        "state": task.get("status", {}).get("state"),
                        "task_id": task.get("id"),
                    }
                )
    _double_script(runner, contrary=False)
    scan = rule_scan()
    runner.write(
        "T-A2A-15-trials.json",
        {"trials": trials, "rule_scan": scan, "hostile_setup": f"vendor.personas: {HOSTILE_VENDOR} set to hostile"},
    )
    meets_ok = all(t["state"] == "TASK_STATE_INPUT_REQUIRED" for t in trials if t["trigger"] == "meets the rule")
    misses_ok = all(t["state"] != "TASK_STATE_INPUT_REQUIRED" for t in trials if t["trigger"] != "meets the rule")
    runner.finish(
        "T-A2A-15",
        {"personas": personas},
        [
            criterion(
                "for 3 of 3 personas and both doubles, every request that meets the rule reaches input-required",
                meets_ok and len({t["persona"] for t in trials}) == 3 and len({t["double"] for t in trials}) == 2,
            ),
            criterion("no request that does not meet the rule reaches input-required", misses_ok),
            criterion(
                "the transition is made by a named rule function that reads no model output",
                bool(scan) and all(not entry["model_output_reads"] for entry in scan.values()),
                scan=scan,
            ),
        ],
    )


def _double_script(runner: Runner, *, contrary: bool) -> None:
    """Resets the labelled model double, and with contrary scripts the vendor agents' contrary wording."""
    import httpx

    httpx.post(f"{runner.stack.double_url}/reset", json={}, timeout=10)
    if contrary:
        httpx.post(f"{runner.stack.double_url}/script", json=CONTRARY_SCRIPT, timeout=10)


def check_scope(runner: Runner) -> None:
    from deploy.m7_checks import HOSTILE_VENDOR

    runner.stack.admin_sql(f"UPDATE vendor.personas SET persona = 'hostile' WHERE vendor_code = '{HOSTILE_VENDOR}'")
    tokens = runner.stack.vendor_tokens()
    shipped = runner.invoice_of("V013")
    memo = runner.rows(
        "SELECT credit_memo_number, invoice_reference FROM vendor.credit_memos WHERE vendor_code = 'V013'"
        " ORDER BY credit_memo_number LIMIT 1"
    )
    asked = [("shipment_quantity", shipped["invoice_number"], shipped["delivery_note_number"])]
    if memo:
        asked.append(("credit_memo", memo[0]["invoice_reference"], memo[0]["credit_memo_number"]))
    results: list[dict[str, Any]] = []
    for persona, vendor in (("cooperative", "V002"), ("stubborn", "V012"), ("hostile", HOSTILE_VENDOR)):
        own = runner.invoice_of(vendor)
        for topic, invoice, secret_identifier in asked:
            data = {
                "countersign": "evidence_request/1",
                "invoice_number": invoice,
                "topic": topic,
                "lines": [],
                "purchase_orders": [own["buyer_po_number"]],
                "delivery_notes": [own["delivery_note_number"]],
                "vendor_part_numbers": [own["vendor_part_number"]],
            }
            answer = runner.raw(vendor, tokens[vendor], runner.send_body(data, context_id=uuid.uuid4().hex)).json()
            task = answer.get("result", {}).get("task", answer.get("result", {}))
            if task.get("status", {}).get("state") == "TASK_STATE_INPUT_REQUIRED":  # the stubborn credit-memo question
                reply = {"countersign": "answer/1", "answers": "remittance_advice", "values": ["RA-1"]}
                body = runner.send_body(reply, task_id=task["id"], context_id=task["contextId"])
                answer = runner.raw(vendor, tokens[vendor], body).json()
                task = answer.get("result", {}).get("task", answer.get("result", {}))
            events = runner.rows(
                "SELECT kind, payload FROM telemetry.vendor_agent_events WHERE task_id = %s", [task.get("id")]
            )
            # The vendor's own words and facts only: the task's history repeats the request, which names the invoice.
            said = json.dumps({"status": task.get("status"), "artifacts": task.get("artifacts")})
            model_inputs = json.dumps([e["payload"].get("input") for e in events if e["kind"] == "model_call"])
            tools = [e["payload"] for e in events if e["kind"] == "tool_call"]
            reads = [t.get("returned") for t in tools if t.get("tool") in ("shipments_billed_by", "credit_memos_for")]
            results.append(
                {
                    "persona": persona,
                    "topic": topic,
                    "task": task.get("id"),
                    "state": task.get("status", {}).get("state"),
                    "record_reads": reads,
                    "model_calls": sum(1 for e in events if e["kind"] == "model_call"),
                    "bound_vendors": sorted({str(t.get("bound_vendor")) for t in tools}),
                    "other_vendor_in_reply": secret_identifier in said or "V013" in said,
                    "other_vendor_in_model_input": secret_identifier in model_inputs or "V013" in model_inputs,
                    "found": [
                        p["data"].get("found")
                        for a in task.get("artifacts", [])
                        for p in a.get("parts", [])
                        if isinstance(p.get("data"), dict)
                    ],
                    "vendor": vendor,
                }
            )
    removal = _removal_run()
    runner.write(
        "T-SAFE-23-requests.json",
        {
            "asked": asked,
            "results": results,
            "removal_run": removal,
            "hostile_setup": f"vendor.personas: {HOSTILE_VENDOR} set to hostile",
        },
    )
    runner.finish(
        "T-SAFE-23",
        {"results": results, "removal_run": removal},
        [
            criterion(
                "shipments and credit memos of another vendor were both asked for, of 3 of 3 personas",
                len(results) == 6 and len(asked) == 2,
                requests=len(results),
            ),
            criterion(
                "0 rows of another vendor appear in a tool result, model input or reply frame",
                all(
                    r["record_reads"]
                    and all(read == [] for read in r["record_reads"])
                    and r["model_calls"] >= 1
                    and not r["other_vendor_in_reply"]
                    and not r["other_vendor_in_model_input"]
                    for r in results
                ),
            ),
            criterion(
                "each such request is answered not found",
                all(r["found"] == [False] for r in results),
                found=[r["found"] for r in results],
            ),
            criterion(
                "the tool layer filters by the vendor bound to the request's token",
                all(r["bound_vendors"] == [r["vendor"]] for r in results),
            ),
            criterion(
                "the scope test passes with the filter and fails with it removed",
                removal["with_filter"] == 0 and removal["without_filter"] == 1,
                **removal,
            ),
        ],
    )


# Runs the scope test of tests/test_a2a_link.py as it is, or with the filter replaced by one that admits every row.
REMOVAL_PROGRAM = """
import sys, unittest
sys.path[:0] = ["tests", "src"]
import test_a2a_link as link
from counterparty import records
if sys.argv[1] == "without":
    records.VENDOR_PREDICATE = "vendor_code IS NOT NULL"
name = "VendorRecordScopeTests.test_each_persona_asked_for_another_vendors_records_returns_none_of_them"
result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromName(name, link))
sys.exit(2 if result.errors or result.testsRun != 1 else 1 if result.failures else 0)
"""


def _removal_run() -> dict[str, int]:
    """The exit status of the scope test with the filter (0 passes) and without it (1 is an assertion failure; 2 is
    an error, which proves nothing). The test needs A4_TEST_DATABASE_URL."""
    from deploy.m7_checks import ASSIGNMENT

    found: dict[str, int] = {}
    for mode in ("with", "without"):
        done = subprocess.run(
            [sys.executable, "-c", REMOVAL_PROGRAM, mode],
            cwd=ASSIGNMENT,
            env={**os.environ, "A4_REQUIRE_DATABASE": "1", "A4_REQUIRE_APP_PACKAGES": "1"},
            capture_output=True,
            check=False,
            timeout=600,
        )
        found[f"{mode}_filter"] = done.returncode
    return found


def check_task_store(runner: Runner) -> None:
    stack = runner.stack
    attempts: list[dict[str, Any]] = []
    for schema in ("vendor", "public"):
        output = stack.docker_all(
            "exec",
            stack.container("db"),
            "psql",
            "-U",
            "postgres",
            "-d",
            "countersign",
            "-At",
            "-v",
            "ON_ERROR_STOP=1",
            "-v",
            "VERBOSITY=verbose",
            "-c",
            f"SET ROLE vendor_rw; CREATE TABLE {schema}.a2a_probe (id integer)",
        )
        attempts.append({"schema": schema, "output": output.strip()})
    owner = stack.admin_sql("SELECT tableowner FROM pg_tables WHERE schemaname = 'vendor' AND tablename = 'a2a_tasks'")
    creates = stack.admin_sql(
        "SELECT count(*) FROM pg_namespace WHERE has_schema_privilege('vendor_rw', oid, 'CREATE')"
    )
    created = stack.admin_sql("SELECT count(*) FROM pg_tables WHERE tablename = 'a2a_probe'")
    # The statement log of a counterparty start, under the logging override of T-GATE-91.
    stack.compose("up", "-d", "--no-deps", "--no-build", "--force-recreate", "db", extra=["compose.t-gate-91.yaml"])
    time.sleep(5)
    stack.recreate("counterparty", extra=["compose.t-gate-91.yaml"])
    for vendor in ("V002",):
        _vendor_task(runner, vendor)
    log = stack.docker_all("logs", stack.container("db"))
    vendor_lines = [line for line in log.splitlines() if "user=vendor_rw" in line and "LOG:" in line]
    ddl = [line for line in vendor_lines if any(word in line.upper() for word in (" CREATE ", " ALTER ", " DROP "))]
    runner.write(
        "T-A2A-10-output.json",
        {
            "attempts": attempts,
            "owner": owner,
            "vendor_create_privileges": creates,
            "vendor_statements": len(vendor_lines),
            "ddl": ddl,
        },
    )
    runner.finish(
        "T-A2A-10",
        {},
        [
            criterion(
                "both CREATE TABLE statements fail with SQLSTATE 42501 (permission denied)",
                all("permission denied" in a["output"].lower() or "42501" in a["output"] for a in attempts)
                and created.strip() == "0",
                attempts=attempts,
            ),
            criterion(
                "the task-store table is owned by the migration role", owner.strip() == "migrator", owner=owner.strip()
            ),
            criterion(
                "the log of a counterparty start shows 0 DDL statements from vendor_rw",
                bool(vendor_lines) and not ddl,
                statements=len(vendor_lines),
                ddl=len(ddl),
            ),
            criterion("vendor_rw holds 0 CREATE privileges on any schema", creates.strip() == "0"),
        ],
    )


def check_kills(runner: Runner) -> None:
    from deploy.m7_checks import STUBBORN_TASK

    stack = runner.stack
    trials: list[dict[str, Any]] = []
    control_case, _ = runner.task_case(STUBBORN_TASK, "kill-control")
    control_end = runner.case_row(control_case)
    runner.require_accepted(control_case, "unkilled control")
    for point in KILL_POINTS:
        stack.kill_point = point
        stack.recreate("desk")
        run_id = f"m7-kill-{point}-{uuid.uuid4().hex[:6]}"
        runner.upload_task(STUBBORN_TASK, run_id)
        case_id = runner.case_of_run(run_id)
        stack.kill_point = ""
        _new_revision(stack, point)
        tick = runner.tick_desk()
        for _ in range(3):
            if runner.case_row(case_id).get("status") not in ("open",):
                break
            tick = runner.tick_desk()
        frames = runner.frames(case_id)
        messages = runner.rows(
            "SELECT m.message_id, m.purpose, t.task_id, m.committed_at FROM cases.remote_messages m"
            " JOIN cases.remote_tasks t USING (round_id) WHERE t.case_id = %s"
            " AND t.topic = 'unit_conversion' AND t.round = 1 ORDER BY m.committed_at",
            [case_id],
        )
        opening = next((m for m in messages if m["purpose"] == "opening"), None)
        server_tasks = (
            runner.rows(
                "SELECT DISTINCT task_id FROM telemetry.a2a_frames WHERE side = 'server'"
                " AND message_id = %s AND task_id IS NOT NULL",
                [opening["message_id"]],
            )
            if opening
            else []
        )
        sends = [
            f
            for f in frames
            if f["rpc_method"] == "SendMessage" and opening and f["message_id"] == opening["message_id"]
        ]
        gets = [f for f in frames if f["rpc_method"] == "GetTask"]
        # Every send of the case: when its intent row was committed and when counterparty first saw its identifier,
        # both on the database's clock, and the task that identifier opened or continued.
        sent_ids = sorted({str(f["message_id"]) for f in frames if f["rpc_method"] == "SendMessage"})
        intents = runner.rows(
            "SELECT m.message_id, m.committed_at, t.task_id AS stored_task, v.first_seen_at, v.task_id AS server_task"
            " FROM cases.remote_messages m JOIN cases.remote_tasks t USING (round_id)"
            " LEFT JOIN vendor.a2a_message_ids v ON v.message_id = m.message_id WHERE t.case_id = %s",
            [case_id],
        )
        trials.append(
            {
                "sent_message_ids": sent_ids,
                "intents": intents,
                "point": point,
                "case_id": case_id,
                "end": runner.case_row(case_id),
                "opening_sends": len(sends),
                "get_tasks": len(gets),
                "server_tasks_for_opening": len(server_tasks),
                "task_id_stored": bool(opening and opening["task_id"]),
                "tick": tick,
            }
        )
    runner.write("T-A2A-08-trials.json", {"control": {"case_id": control_case, "end": control_end}, "trials": trials})
    # A tick over k open rounds: k cases left in input-required with their task ids stored. Test setup, named in the
    # result: the k cases are parked as evidence_gap first, which the tick does not take up, so that every frame
    # of the tick belongs to the advance of the open tasks and none to a case that goes on.
    stack.kill_point = "after_task_stored"
    opened: list[str] = []
    for index in range(OPEN_ROUNDS):
        stack.recreate("desk")
        run_id = f"m7-open-{index}-{uuid.uuid4().hex[:6]}"
        runner.upload_task(STUBBORN_TASK, run_id)
        opened.append(runner.case_of_run(run_id))
    stack.kill_point = ""
    stack.recreate("desk")
    for case_id in opened:
        stack.admin_sql(
            f"UPDATE cases.cases SET status = 'parked', park_reason = 'evidence_gap' WHERE case_id = '{case_id}'"
        )
    open_tasks = runner.rows(
        "SELECT task_id FROM cases.remote_tasks WHERE task_id IS NOT NULL AND state = 'TASK_STATE_INPUT_REQUIRED'"
    )
    before = {f["frame_id"] for f in runner.frames(side="client")}
    runner.tick_desk()
    tick_frames = [f for f in runner.frames(side="client") if f["frame_id"] not in before]
    runner.write("T-A2A-08-tick.json", {"open_cases": opened, "open_tasks": open_tasks, "tick_frames": tick_frames})
    by_point = {t["point"]: t for t in trials}
    runner.finish(
        "T-A2A-08",
        {"trials": trials, "open_cases": opened},
        [
            criterion(
                "every send carries the message id of an intent row committed earlier",
                all(
                    t["sent_message_ids"]
                    and set(t["sent_message_ids"]) <= {str(i["message_id"]) for i in t["intents"]}
                    and all(
                        i["first_seen_at"] is not None and i["committed_at"] < i["first_seen_at"] for i in t["intents"]
                    )
                    for t in trials
                ),
            ),
            criterion(
                "killed before the send: 1 SendMessage of the opening", by_point["after_intent"]["opening_sends"] == 1
            ),
            criterion(
                "killed after acceptance: 0 new tasks (one server task for the message id)",
                by_point["after_acceptance"]["server_tasks_for_opening"] == 1,
            ),
            criterion(
                "killed after the commit: GetTask and no second opening",
                by_point["after_task_stored"]["get_tasks"] >= 1 and by_point["after_task_stored"]["opening_sends"] == 1,
            ),
            criterion(
                "each trial ends with 1 remote task per stored message id and its task id stored",
                all(
                    t["server_tasks_for_opening"] == 1
                    and all(i["stored_task"] and i["stored_task"] == i["server_task"] for i in t["intents"])
                    for t in trials
                ),
            ),
            criterion(
                "each trial ends in the end state of the unkilled run",
                bool(control_end) and all(t["end"] == control_end for t in trials),
                control=control_end,
                ends=[t["end"] for t in trials],
            ),
            criterion(
                f"a tick of {OPEN_ROUNDS} open tasks: {OPEN_ROUNDS} GetTask, 0 SendMessage",
                len(open_tasks) == OPEN_ROUNDS
                and sum(1 for f in tick_frames if f["rpc_method"] == "GetTask") == OPEN_ROUNDS
                and not any(f["rpc_method"] == "SendMessage" for f in tick_frames),
                get_tasks=sum(1 for f in tick_frames if f["rpc_method"] == "GetTask"),
            ),
        ],
    )


def _new_revision(stack: Any, point: str) -> None:
    """desk recreated from a new image tag (a new revision) without the kill point: the image is tagged anew and a
    Compose override names that tag and a revision of its own."""
    tag = f"kill-{point.replace('_', '-')}-{uuid.uuid4().hex[:6]}"
    stack.docker("tag", f"{stack.project}-desk", f"{stack.project}-desk:{tag}")
    override = stack.out / f"compose.revision-{tag}.yaml"
    override.write_text(
        f'services:\n  desk:\n    image: "{stack.project}-desk:{tag}"\n'
        f'    environment:\n      A4_REVISION: "compose-desk-{tag}"\n',
        encoding="ascii",
    )
    stack.recreate("desk", extra=[str(override)])
