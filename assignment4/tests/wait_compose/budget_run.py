"""T-PLAN-10: physically restart a single isolated Compose desk between two revisions on the dedicated local DB.

Run --preflight before --run. No build, pull, third-party provider, deployment or existing stack restart. The
production graph owns the budget. The fixture double requests the same real failing step on every revision.
The saved observations can be checked independently with tests/m4_budget_contract.py, without Docker.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "tests")]

from budget_service import checkpoint, fixture_database  # noqa: E402
from m4_budget_contract import BudgetEvidenceError, verify  # noqa: E402
from run import ADMIN, IMAGE, DrillError, docker, lookup_oid, preflight, require  # noqa: E402
from worker import CLERK, LOGIN, TICK, source_digest, token  # noqa: E402

from db import apply  # noqa: E402
from evals.harness.web import upload  # noqa: E402
from servicekit.identity import EDGE_TOKEN_HEADER, hash_password  # noqa: E402

PROJECT = "csci599-a4-m4-budget10"
OWNER = "org.csci599.m4-budget-owner"
TASK = "dev-040"
HERE = Path(__file__).resolve().parent


class IsolatedDesk:
    def __init__(self, name: str) -> None:
        self.name = name
        self.owner = uuid.uuid4().hex

    def compose(self, *args: str) -> str:
        env = {
            **os.environ,
            "A4_WAIT_IMAGE": IMAGE,
            "A4_BUDGET_FIXTURE_DB": self.name,
            "A4_BUDGET_RUN_OWNER": self.owner,
        }
        result = subprocess.run(
            [
                "docker",
                "compose",
                "-p",
                PROJECT,
                "-f",
                str(HERE / "compose.yaml"),
                "-f",
                str(HERE / "compose.budget.yaml"),
                *args,
            ],
            env=env,
            text=True,
            capture_output=True,
            timeout=90,
            check=False,
        )
        require(result.returncode == 0, f"fixture compose {args[0]} exited {result.returncode}")
        return result.stdout.strip()

    def ids(self) -> list[str]:
        return docker("ps", "--no-trunc", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}").splitlines()

    def inspect(self) -> dict[str, Any]:
        ids = self.ids()
        require(len(ids) == 1, "expected one dedicated desk container")
        ident = ids[0]
        label = docker("inspect", "--format", f'{{{{index .Config.Labels "{OWNER}"}}}}', ident)
        require(label == self.owner, "wrong container owner; do not restart or remove it")
        row = docker("inspect", "--format", "{{.Id}}|{{.Image}}|{{.State.StartedAt}}|{{.State.Pid}}", ident).split("|")
        return {"id": row[0], "image": row[1], "started_at": row[2], "host_pid": int(row[3])}

    def ready_client(self) -> httpx.Client:
        binding = self.compose("port", "desk", "8080")
        require(re.fullmatch(r"127\.0\.0\.1:[0-9]+", binding), "desk must publish only on loopback")
        client = httpx.Client(base_url=f"http://{binding}", timeout=60, trust_env=False, follow_redirects=False)
        try:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                try:
                    page = client.get("/login", timeout=1)
                except httpx.TransportError:
                    # Docker can accept then close a forwarded socket before uvicorn is listening.
                    # Retry only this idempotent readiness GET, never the intake, tick or sign-in POST.
                    page = None
                if page is not None and page.status_code == 200:
                    auth = client.post(
                        "/login", data={"form_token": token(page.text), "username": CLERK, "password": LOGIN}
                    )
                    require(auth.status_code == 303, "synthetic clerk login refused")
                    return client
                time.sleep(0.1)
            ident = self.inspect()["id"]
            status = docker("inspect", "--format", "{{.State.Status}} {{.State.ExitCode}}", ident)
            diagnostics = docker("logs", "--tail", "4", ident)
            marker = re.search(r"^BUDGET_FIXTURE_START_FAILURE ([A-Za-z]+) ([A-Z0-9]{5}|none)$", diagnostics, re.M)
            detail = f"; {marker[1]} ({marker[2]})" if marker else ""
            raise DrillError(f"fixture desk did not serve HTTP before the deadline ({status}{detail})")
        except BaseException:
            client.close()
            raise

    def cleanup(self) -> None:
        if self.ids():
            self.inspect()  # Includes exited containers. Never adopt or stop an unexpected instance.
            self.compose("down", "--timeout", "8")
        require(not self.ids(), "owned desk container survived teardown")
        for resource in ("network", "volume"):
            require(
                not docker(resource, "ls", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"),
                f"fixture {resource} remains",
            )


def setup(conn: Any) -> None:
    with conn.transaction():
        conn.execute("CREATE SCHEMA budget_fixture")
        conn.execute(
            "CREATE TABLE budget_fixture.boots(process text PRIMARY KEY, desk_sha256 text NOT NULL, "
            "checkpoint jsonb, at timestamptz NOT NULL DEFAULT clock_timestamp())"
        )
        conn.execute(
            "CREATE TABLE budget_fixture.entries(case_id uuid NOT NULL REFERENCES cases.cases, process text "
            "NOT NULL REFERENCES budget_fixture.boots, action text NOT NULL, used integer NOT NULL, "
            "limit_revisions integer NOT NULL, steps integer NOT NULL, limit_steps integer NOT NULL, "
            "plan_version integer NOT NULL, mismatch_id uuid NOT NULL REFERENCES cases.mismatches, "
            "at timestamptz NOT NULL DEFAULT clock_timestamp())"
        )
        conn.execute("CREATE UNIQUE INDEX one_pause ON budget_fixture.entries(case_id) WHERE action='pause'")
        conn.execute("GRANT USAGE ON SCHEMA budget_fixture TO desk_rw")
        conn.execute("GRANT INSERT(process,desk_sha256,checkpoint) ON budget_fixture.boots TO desk_rw")
        conn.execute(
            "GRANT SELECT, INSERT(case_id,process,action,used,limit_revisions,steps,limit_steps,plan_version,"
            "mismatch_id) ON budget_fixture.entries TO desk_rw"
        )
        conn.execute(
            "INSERT INTO cases.clerk_users(username,password_hash) VALUES (%s,%s)", (CLERK, hash_password(LOGIN))
        )


def rows_and_trace(conn: Any, case: uuid.UUID, run_id: str) -> dict[str, Any]:
    versions = conn.execute(
        "SELECT version,parent_version AS parent,caused_by::text AS trigger,written_by,plan "
        "FROM cases.plan_versions WHERE case_id=%s ORDER BY version",
        (case,),
    ).fetchall()
    for row in versions:
        row["steps"] = [
            {"index": s["index"], "kind": s["action"]["kind"], "expects": s["expects"]}
            for s in row.pop("plan")["steps"]
        ]
    misses = conn.execute(
        "SELECT mismatch_id::text AS id,plan_version,step_index,predicate,expected,observed,source,"
        "detected_by,to_jsonb(evidence_ids) AS evidence_ids FROM cases.mismatches "
        "WHERE case_id=%s ORDER BY plan_version,created_at",
        (case,),
    ).fetchall()
    receipts = conn.execute(
        "SELECT call_id::text AS id,(payload->'result'->>'lines_compared')::int AS compared, "
        "(payload->'result'->>'lines_covered')::int AS covered FROM telemetry.tool_calls "
        "WHERE case_id=%s AND run_id=%s AND writer_role='desk_rw' AND payload->>'tool'='load_receipts' "
        "AND payload->>'node'='dispatch' AND payload->>'allowed'='true' ORDER BY occurred_at,call_id",
        (case, run_id),
    ).fetchall()
    effects = conn.execute(
        "SELECT (SELECT count(*) FROM approvals.decisions WHERE case_id=%s) AS decisions,"
        "(SELECT count(*) FROM cases.approval_requests WHERE case_id=%s) AS approval_requests,"
        "(SELECT count(*) FROM erp.payments WHERE case_id=%s) AS payments",
        (case, case, case),
    ).fetchone()
    trace = conn.execute(
        "SELECT event_id::text,occurred_at,payload->>'phase' AS phase,payload->>'node' AS node,"
        "(payload->>'plan_version')::int AS version,(payload->>'step_index')::int AS step_index,"
        "payload->>'summary' AS summary FROM telemetry.trace_events WHERE case_id=%s AND run_id=%s "
        "AND writer_role='desk_rw' AND kind='case_event' AND payload->>'phase' IN "
        "('plan_created','plan_revised','mismatch_recorded','case_parked','case_verified') "
        "ORDER BY occurred_at,event_id",
        (case, run_id),
    ).fetchall()
    return {
        "versions": versions,
        "mismatches": misses,
        "receipt_observations": receipts,
        "effects": effects,
        "trace": trace,
        "case_row": conn.execute(
            "SELECT status,park_reason,final_outcome FROM cases.cases WHERE case_id=%s", (case,)
        ).fetchone(),
    }


def tick_items(client: httpx.Client, case: uuid.UUID) -> list[dict[str, Any]]:
    response = client.post("/internal/tick", headers={EDGE_TOKEN_HEADER: TICK})
    require(response.status_code == 200, "normal tick did not return HTTP 200")
    return [item for item in response.json()["items"] if item.get("case_id") == str(case)]


def exercise(conn: Any, desk: IsolatedDesk, r: dict[str, Any]) -> None:
    db = fixture_database(desk.name, in_container=False)
    run_id = "budget10-" + uuid.uuid4().hex
    task = json.loads((ROOT / "evals/tasks/dev" / f"{TASK}.json").read_bytes())
    pdf = (ROOT / task["invoice_file"]["path"]).read_bytes()
    require(hashlib.sha256(pdf).hexdigest() == task["invoice_file"]["sha256"], "invoice digest changed")
    r.update(
        task=TASK,
        run_id=run_id,
        invoice_sha256=task["invoice_file"]["sha256"],
        desk_sha256=source_digest(ROOT / "src/desk"),
    )
    desk.compose("up", "--detach", "--no-deps", "--no-build", "--pull", "never", "desk")
    r["stage"] = "awaiting initial HTTP readiness"
    with closing(desk.ready_client()) as client:
        r["stage"] = "submitting the single fixture invoice"
        intake = upload(
            client, pdf, {"clerk_instruction": "Please reconcile the receipts.", "run_id": run_id, **task["upload"]}
        )
        require(
            (intake.get("http_status"), intake.get("status")) == (201, "open"), "case did not pause at normal intake"
        )
        case = uuid.UUID(intake["case_id"])
    r.update(case_id=str(case), intake_http_status=201, before=checkpoint(db, case), containers=[desk.inspect()])
    require(
        r["before"]["next_nodes"] == ["replan"] and r["before"]["budget_use"]["revisions"] == 1,
        "did not persist one revision before restart",
    )
    # Restart ONLY the owned desk. The new service records its own startup checkpoint before accepting HTTP.
    r["stage"] = "restarting the owned desk service"
    desk.compose("restart", "--no-deps", "--timeout", "8", "desk")
    with closing(desk.ready_client()) as client:
        r["stage"] = "reading the new process checkpoint before tick"
        r["containers"].append(desk.inspect())
        r["after_restart_before_tick"] = checkpoint(db, case)
        r["boots"] = conn.execute(
            "SELECT process,desk_sha256,at,checkpoint FROM budget_fixture.boots ORDER BY at"
        ).fetchall()
        require(
            len(r["boots"]) == 2 and r["boots"][1]["checkpoint"] == r["before"] == r["after_restart_before_tick"],
            "checkpoint differed before the new service resumed; no tick issued",
        )
        r["stage"] = "resuming and reading terminal case history"
        items = tick_items(client, case)
        require(len(items) == 1, "expected one resumed case")
        r["tick"] = items[0]
        r["final"] = checkpoint(db, case)
        page = client.get(f"/cases/{case}")
        panel = client.get(f"/cases/{case}/trace.json")
        require(page.status_code == panel.status_code == 200, "clerk cannot read the case history")
        columns = panel.json()["columns"]
        parks = [e["summary"] for e in columns["Revision"] if e["phase"] == "case_parked"]
        require(len(parks) == 1 and parks[0] in page.text, "no unique budget escalation on the case page")
        r["case_view"] = {
            "mismatch_summaries": [e["summary"] for e in columns["Verification"] if e["phase"] == "mismatch_recorded"],
            "mismatches_in_html": page.text.count('data-phase="mismatch_recorded"'),
            "park_summary": parks[0],
        }
        r["second_tick_case_items"] = tick_items(client, case)
        r["after_idle_tick"] = checkpoint(db, case)
    r["reviser_entries"] = conn.execute(
        "SELECT process,action,used,limit_revisions,steps,limit_steps,plan_version,"
        "mismatch_id::text FROM budget_fixture.entries WHERE case_id=%s ORDER BY at",
        (case,),
    ).fetchall()
    require(r["reviser_entries"], "no observed planner calls")
    r["limits"] = {
        "revisions": r["reviser_entries"][0]["limit_revisions"],
        "steps": r["reviser_entries"][0]["limit_steps"],
    }
    r.update(rows_and_trace(conn, case, run_id))
    r["stage"] = "checking terminal evidence"
    verify(r)
    r["stage"] = "terminal evidence verified"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--preflight", action="store_true")
    modes.add_argument("--run", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    plan = preflight(args.database, project=PROJECT)
    for resource in ("network", "volume"):
        require(
            not docker(resource, "ls", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"),
            "fixture project already has resources",
        )
    desk = IsolatedDesk(args.database)
    desk.compose("config", "--quiet")
    print("Preflight:", json.dumps(plan, sort_keys=True), flush=True)
    if args.preflight:
        return 0
    if args.out is None or args.out.exists() or not args.out.parent.is_dir():
        parser.error("supply a new report path in an existing directory")
    obs = {"image_id": plan["image_id"]}
    report: dict[str, Any] = {
        "schema": "a4-exit-check/1",
        "check_id": "T-PLAN-10",
        "passed": False,
        "preflight": plan,
        "mode": "Physical Compose desk restart with a labelled planner double; real PostgreSQL and HTTP",
        "observations": obs,
    }
    try:
        fresh = apply.fresh(ADMIN, ROOT / "evals/worlds/dev", name=args.database)
        oid = lookup_oid(args.database)
        try:
            with psycopg.connect(fresh.url, autocommit=True, row_factory=dict_row) as conn:
                setup(conn)
                exercise(conn, desk, obs)
        finally:
            desk.cleanup()
            require(
                oid is not None and lookup_oid(args.database) == oid, "scratch ownership changed; not dropping database"
            )
            apply.drop_database(ADMIN, args.database)
            require(lookup_oid(args.database) is None, "scratch database survived teardown")
            report["cleanup"] = "Owned desk removed, project empty, preflighted scratch database absent."
        report["passed"] = True
    except Exception as error:
        # A failed assertion, exporter or infrastructure step is still a failed attempt with an exit code.
        # Preserve sanitized diagnostics only; never echo a provider, request or SQL exception body.
        report["failure"] = str(error) if isinstance(error, (DrillError, BudgetEvidenceError)) else type(error).__name__
    report["observed_at_utc"] = datetime.now(UTC).isoformat()
    with args.out.open("x", encoding="ascii") as f:
        f.write(json.dumps(report, indent=2, sort_keys=True, default=str, ensure_ascii=True) + "\n")
    if not report["passed"]:
        print("FAIL T-PLAN-10:", report["failure"], file=sys.stderr)
        return 1
    print("PASS T-PLAN-10: checkpoint survived restart; revision cap enforced, full mismatch history, no decision.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (DrillError, apply.ApplyError, OSError, psycopg.Error, subprocess.SubprocessError) as error:
        print(
            "Preflight failed:", str(error) if isinstance(error, DrillError) else type(error).__name__, file=sys.stderr
        )
        raise SystemExit(1) from None
