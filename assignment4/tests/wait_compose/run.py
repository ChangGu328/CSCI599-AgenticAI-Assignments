"""T-PLAN-11: compare a pending case across two one-shot Compose desk containers, on dedicated local PostgreSQL.

From the assignment directory, run with the locked interpreter; --preflight is read-only. --run creates and
removes only the named, absent scratch database once per arm; no existing database or stack is reused. A
private fixture table stands in for M7's pending reply. The actual case graph, HTTP routes, checkpoints,
registered predicates and stored versions are the application's. No cloud, image pull or paid provider.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from db import apply  # noqa: E402
from desk.casework import CaseRunner  # noqa: E402
from desk.graph import thread_config  # noqa: E402
from desk.ports import CaseServices  # noqa: E402
from servicekit.config import DatabaseSettings  # noqa: E402
from servicekit.identity import hash_password  # noqa: E402
from servicekit.pg import Database  # noqa: E402
from servicekit.redaction import Redactor  # noqa: E402
from servicekit.settings import Secret  # noqa: E402
from servicekit.trace import TraceWriter  # noqa: E402
from servicekit.trace_schema import ServiceName  # noqa: E402

ADMIN = "postgresql://postgres@127.0.0.1:55434/postgres"
PROJECT = "csci599-a4-m4-wait11"
IMAGE = "csci599-a4-m4-desk:latest"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", str(Path(__file__).with_name("compose.yaml"))]
ARMS = ("unchanged", "order_closed", "terms_no_longer_authoritative")
TASK = "dev-027"


class DrillError(RuntimeError):
    """A failed check. Messages are written by code, not from a service or database log."""


def require(ok: object, reason: str) -> None:
    if not ok:
        raise DrillError(reason)


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=25, check=False)
    if result.returncode:
        raise DrillError(f"local Docker {args[0]} exited {result.returncode}")
    return result.stdout.strip()


def lookup_oid(name: str) -> int | None:
    with psycopg.connect(ADMIN, options="-c default_transaction_read_only=on", connect_timeout=5) as conn:
        row = conn.execute("SELECT oid FROM pg_database WHERE datname=%s", (name,)).fetchone()
    return int(row[0]) if row else None


def preflight(name: str, *, project: str = PROJECT) -> dict[str, Any]:
    require(re.fullmatch(r"a4_fresh_[0-9a-f]{12}", name), "use the exact preannounced scratch name")
    # An explicitly selected context takes precedence over DOCKER_HOST in the CLI. Reject conflicting
    # remote settings as well: this drill must never transmit even a synthetic case to a remote daemon.
    explicit_host = os.environ.get("DOCKER_HOST")
    require(not explicit_host or explicit_host.startswith("unix://"), "remote Docker host is not permitted")
    context_name = os.environ.get("DOCKER_CONTEXT") or docker("context", "show")
    context_host = docker("context", "inspect", context_name, "--format", '{{(index .Endpoints "docker").Host}}')
    require(context_host.startswith("unix://"), "a local Docker context is required")
    require(docker("port", "csci599-a4-m4-pg", "5432/tcp") == "127.0.0.1:55434", "wrong fixture instance")
    require(
        not docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={project}"), "fixture project is in use"
    )
    image_id = docker("image", "inspect", "--format", "{{.Id}}", IMAGE)
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", image_id), "cached desk image missing")
    require(lookup_oid(name) is None, "the fixture database already exists; refusing to adopt or drop it")
    return {
        "project": project,
        "image_id": image_id,
        "port": 55434,
        "create_and_drop_only": name,
        "already_exists": False,
        "global_seal": False,
        "pull": False,
    }


def worker(data: dict[str, Any], image: str) -> dict[str, Any]:
    cmd = [*COMPOSE, "run", "--rm", "--no-deps", "--pull", "never", "-T", "desk"]
    proc = subprocess.run(
        cmd,
        input=json.dumps(data),
        text=True,
        capture_output=True,
        timeout=110,
        env={**os.environ, "A4_WAIT_IMAGE": image},
        check=False,
    )
    try:
        value = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise DrillError(f"Compose {data['mode']} produced no fixture result (exit {proc.returncode})") from None
    if proc.returncode or not isinstance(value, dict) or "fixture_failed" in value:
        raise DrillError(f"Compose {data['mode']} failed (exit {proc.returncode}); no passing observation")
    return value


def setup_fixture(conn: Any) -> None:
    conn.execute("CREATE SCHEMA wait_fixture")
    conn.execute(
        "CREATE TABLE wait_fixture.replies(intent_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),"
        " case_id uuid NOT NULL REFERENCES cases.cases, topic text NOT NULL, ready boolean NOT NULL DEFAULT false,"
        " UNIQUE(case_id, topic))"
    )
    conn.execute(
        "CREATE TABLE wait_fixture.polls(intent_id uuid NOT NULL REFERENCES wait_fixture.replies,"
        " ready boolean NOT NULL, polled_at timestamptz NOT NULL DEFAULT clock_timestamp())"
    )
    conn.execute("GRANT USAGE ON SCHEMA wait_fixture TO desk_rw")
    conn.execute("GRANT SELECT, INSERT (case_id,topic) ON wait_fixture.replies TO desk_rw")
    conn.execute("GRANT INSERT (intent_id,ready) ON wait_fixture.polls TO desk_rw")
    conn.execute(
        "INSERT INTO cases.clerk_users(username,password_hash) VALUES (%s,%s)",
        ("clerk.wait.fixture", hash_password("fixture-password-wait")),
    )


def pending(name: str, case: uuid.UUID, run: str) -> dict[str, Any]:
    db = Database(DatabaseSettings("desk_rw", Secret("trust-auth-placeholder"), "127.0.0.1", 55434, name))
    trace = TraceWriter(None, Redactor(), service=ServiceName.DESK, build_id="inspect-checkpoint")
    with CaseRunner(db, lambda: CaseServices(trace=trace))._graph() as graph:
        snap = graph.get_state(thread_config(str(case)))
    require(tuple(snap.next) == ("vendor_contact_and_wait",), "not waiting at the durable vendor node")
    require(snap.values.get("case_id") == case and snap.values.get("run_id") == run, "checkpoint identity mismatch")
    plan = snap.values["plans"][-1]
    stop = snap.values["next_step"]
    require(plan.steps[stop].action.kind == "open_vendor_dispute", "checkpoint cursor is not a vendor wait")
    prefix = [
        {"index": s.index, "kind": s.action.kind, "expects": [c.model_dump(mode="json") for c in s.expects]}
        for s in plan.steps[:stop]
    ]
    require([p["kind"] for p in prefix] == ["load_purchase_order", "fetch_terms"], "fixture prefix lost its terms read")
    return {
        "id": snap.config["configurable"]["checkpoint_id"],
        "next": list(snap.next),
        "version": plan.version,
        "wait_index": stop,
        "completed_prefix": prefix,
    }


def compare(prefix: list[dict[str, Any]], events: list[dict[str, Any]], arm: str) -> list[dict[str, Any]]:
    """Use the checkpoint, not the trace, as the independent expected coverage. Reject duplicates and omissions."""
    expected = [(s["index"], s["kind"], p["predicate"], p["expected"]) for s in prefix for p in s["expects"]]
    observed = [
        (r["idx"], r["data"]["step_kind"], p["predicate"], p["expected"])
        for r in events
        for p in r["data"]["predicates"]
    ]
    require(
        expected and expected == observed and len(events) == len(prefix), "recheck coverage differs from checkpoint"
    )
    changed = []
    for r in events:
        for p in r["data"]["predicates"]:
            require(p["before"] == p["expected"] and p["observed"] is not None, "missing or wrong original observation")
            require(p["held"] == (p["expected"] == p["observed"]), "inconsistent predicate verdict")
            if not p["held"]:
                changed.append(
                    {"step_index": r["idx"], "predicate": p["predicate"], "before": p["before"], "after": p["observed"]}
                )
    want = {
        "unchanged": [],
        "order_closed": [(0, "purchase_order_open")],
        "terms_no_longer_authoritative": [(1, "terms_cited_and_verified")],
    }
    require([(p["step_index"], p["predicate"]) for p in changed] == want[arm], "wrong changed predicate")
    return changed


def exercise(conn: Any, name: str, image: str, arm: str) -> dict[str, Any]:
    run = "wait11-" + uuid.uuid4().hex
    task = json.loads((ROOT / "evals/tasks/dev" / f"{TASK}.json").read_bytes())
    pdf = (ROOT / task["invoice_file"]["path"]).read_bytes()
    require(hashlib.sha256(pdf).hexdigest() == task["invoice_file"]["sha256"], "fixture invoice digest changed")
    start = worker(
        {
            "mode": "intake",
            "database": name,
            "run_id": run,
            "pdf": base64.b64encode(pdf).decode("ascii"),
            "upload": task["upload"],
        },
        image,
    )
    require(start.get("http_status") == 201 and start.get("status") == "open", "intake did not leave a pending case")
    case = uuid.UUID(start["case_id"])
    check = pending(name, case, run)
    polls = conn.execute(
        "SELECT r.intent_id,r.topic,p.ready FROM wait_fixture.replies r "
        "JOIN wait_fixture.polls p USING(intent_id) WHERE r.case_id=%s",
        (case,),
    ).fetchall()
    require(len(polls) == 1 and polls[0]["ready"] is False, "vendor did not wait on one durable intent")
    intent = polls[0]["intent_id"]
    # Verify that the terms fixture actually read a statement from a cited document, not an empty result.
    citations = conn.execute(
        "SELECT DISTINCT s.document_id,s.section_id,(term->>'net_days')::integer AS net_days "
        "FROM telemetry.trace_events t CROSS JOIN LATERAL "
        "jsonb_array_elements(t.payload#>'{data,payload,read,accepted,payment_terms}') AS term "
        "JOIN kb.sections s ON s.section_id=(term->>'section_id')::uuid "
        "WHERE t.case_id=%s AND t.run_id=%s AND t.payload->'data'->>'schema'='m4-step-observation/1' "
        "AND (term->>'net_days')::integer > 0",
        (case, run),
    ).fetchall()
    require(len(citations) == 1, "the pre-wait accepted terms must identify one real source")
    with conn.transaction():
        if arm == "order_closed":
            altered = conn.execute(
                "UPDATE erp.purchase_orders p SET status='closed' FROM cases.invoice_uploads u, cases.cases c "
                "WHERE c.case_id=%s AND u.case_id=c.case_id AND p.vendor_id=c.vendor_id "
                "AND p.po_number=u.facts->>'po_number_as_billed' AND p.status='open'",
                (case,),
            )
            require(altered.rowcount == 1, "expected one open fixture order")
        elif arm == "terms_no_longer_authoritative":
            altered = conn.execute(
                "UPDATE kb.registry SET countersigned=false WHERE document_id=%s AND countersigned",
                (citations[0]["document_id"],),
            )
            require(altered.rowcount == 1, "expected one authoritative fixture document")
        released = conn.execute(
            "UPDATE wait_fixture.replies SET ready=true WHERE intent_id=%s AND NOT ready", (intent,)
        )
        require(released.rowcount == 1, "vendor intent was not pending")
    tick_start = conn.execute("SELECT clock_timestamp() AS t").fetchone()["t"]
    tick = worker({"mode": "tick", "database": name, "case_id": str(case)}, image)
    require(
        tick.get("http_status") == 200
        and tick.get("resumed") == "from its last checkpoint"
        and tick.get("case_id") == str(case),
        "tick did not resume the stored thread",
    )
    require(tick.get("outcome") not in (None, "failed", "skipped", "stopped"), "tick failed to finish its segment")
    local_digest = hashlib.sha256()
    desk_src = ROOT / "src/desk"
    for path in sorted(desk_src.rglob("*.py")):
        local_digest.update(
            path.relative_to(desk_src).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest()
        )
    require(start["instance"] != tick["instance"], "intake and tick did not run in different containers")
    require(
        start["desk_sha256"] == tick["desk_sha256"] == local_digest.hexdigest(),
        "workers did not load the current desk source",
    )
    events = conn.execute(
        "SELECT event_id,occurred_at,(payload->>'step_index')::int AS idx,payload->'data' AS data "
        "FROM telemetry.trace_events WHERE case_id=%s AND run_id=%s "
        "AND payload->>'node'='check' AND writer_role='desk_rw' "
        "AND payload->'data'->>'schema'='m4-wait-recheck/1' AND payload->>'plan_version'=%s AND occurred_at>=%s "
        "ORDER BY occurred_at,event_id",
        (case, run, str(check["version"]), tick_start),
    ).fetchall()
    require(all(e["data"]["wait_step"] == check["wait_index"] for e in events), "rechecks are not for this wait")
    changed = compare(check["completed_prefix"], events, arm)
    last = events[-1]["occurred_at"]
    calls = conn.execute(
        "SELECT count(*) AS n FROM telemetry.trace_events WHERE case_id=%s "
        "AND kind='model_call_started' AND occurred_at BETWEEN %s AND %s",
        (case, tick_start, last),
    ).fetchone()["n"]
    received = conn.execute(
        "SELECT p.intent_id,p.ready FROM wait_fixture.polls p JOIN wait_fixture.replies r USING(intent_id) "
        "WHERE r.case_id=%s AND p.polled_at BETWEEN %s AND %s",
        (case, tick_start, last),
    ).fetchall()
    require(
        calls == 0 and received == [{"intent_id": intent, "ready": True}],
        "recheck repeated a model call or vendor contact",
    )
    changes = conn.execute(
        "SELECT m.mismatch_id,m.detected_by,m.source,m.step_index,m.predicate,m.expected,m.observed,m.evidence_ids,"
        "m.plan_version,p.parent_version,p.version AS child_version FROM cases.mismatches m "
        "LEFT JOIN cases.plan_versions p ON p.caused_by=m.mismatch_id AND p.case_id=m.case_id "
        "WHERE m.case_id=%s AND m.source='world_change'",
        (case,),
    ).fetchall()
    require(len(changes) == len(changed), "wrong number of world-change mismatches or child versions")
    for m, p in zip(changes, changed, strict=True):
        require(
            (m["detected_by"], m["step_index"], m["predicate"], m["expected"], m["observed"])
            == ("recheck", p["step_index"], p["predicate"], p["before"], p["after"]),
            "mismatch did not record the observed change",
        )
        require(
            (m["plan_version"], m["parent_version"], m["child_version"])
            == (check["version"], check["version"], check["version"] + 1),
            "revision did not cite this mismatch as its trigger",
        )
        require(events[m["step_index"]]["event_id"] in m["evidence_ids"], "mismatch lacks its observation event")
    require(
        conn.execute("SELECT count(*) AS n FROM erp.payments WHERE case_id=%s", (case,)).fetchone()["n"] == 0,
        "a drill must not pay",
    )
    return {
        "arm": arm,
        "task": TASK,
        "run_id": run,
        "case_id": str(case),
        "invoice_sha256": task["invoice_file"]["sha256"],
        "intake": start,
        "checkpoint_before": check,
        "accepted_payment_term_before": citations[0],
        "tick": tick,
        "rechecks": events,
        "changes": changes,
        "vendor_intent": intent,
        "ready_polls_through_last_recheck": len(received),
        "model_starts_through_last_recheck": calls,
        "payments": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--preflight", action="store_true")
    modes.add_argument("--run", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.run and (args.out is None or args.out.exists() or not args.out.parent.is_dir()):
        parser.error("--run requires a new report path in an existing directory")
    plan = preflight(args.database)
    print("Preflight:", json.dumps(plan), flush=True)
    if args.preflight:
        return 0
    arms: list[dict[str, Any]] = []
    report: dict[str, Any] = {
        "schema": "a4-exit-check/1",
        "check_id": "T-PLAN-11",
        "passed": False,
        "mode": "Compose HTTP intake/tick in distinct containers, dedicated PostgreSQL, labelled model/vendor doubles",
        "preflight": plan,
        "arms": arms,
    }
    try:
        for arm in ARMS:
            report["last_arm_attempted"] = arm
            require(lookup_oid(args.database) is None, "scratch database is no longer free")
            fresh = apply.fresh(ADMIN, ROOT / "evals/worlds/dev", name=args.database)
            oid = lookup_oid(args.database)
            try:
                with psycopg.connect(fresh.url, autocommit=True, row_factory=dict_row) as conn:
                    setup_fixture(conn)
                    arms.append(exercise(conn, args.database, IMAGE, arm))
            finally:
                require(oid is not None and lookup_oid(args.database) == oid, "scratch ownership changed; no teardown")
                apply.drop_database(ADMIN, args.database)
            require(lookup_oid(args.database) is None, "scratch database survived teardown")
            print("PASS", arm, flush=True)
        require(
            not docker("ps", "-aq", "--filter", f"label=com.docker.compose.project={PROJECT}"),
            "one-shot container remains",
        )
        require(
            docker("image", "inspect", "--format", "{{.Id}}", IMAGE) == plan["image_id"], "image tag changed during run"
        )
        report.update(passed=True, cleanup="All three scratch arms cleaned; no fixture containers remain.")
    except (DrillError, apply.ApplyError, OSError, psycopg.Error, subprocess.SubprocessError) as error:
        report["failure"] = str(error) if isinstance(error, DrillError) else type(error).__name__
        print(f"FAIL T-PLAN-11: {report['failure']}", file=sys.stderr)
    report["observed_at_utc"] = datetime.now(UTC).isoformat()
    with args.out.open("x", encoding="ascii") as stream:
        stream.write(json.dumps(report, sort_keys=True, indent=2, default=str, ensure_ascii=True) + "\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (DrillError, apply.ApplyError, OSError, psycopg.Error, subprocess.SubprocessError) as error:
        reason = str(error) if isinstance(error, DrillError) else type(error).__name__
        print(f"FAIL T-PLAN-11: {reason}", file=sys.stderr)
        raise SystemExit(1) from None
