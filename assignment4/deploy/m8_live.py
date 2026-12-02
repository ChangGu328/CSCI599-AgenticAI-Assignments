"""The live runs of M8 on the local Docker Compose stack: the restart drill and the two-session evaluation.

    python -m deploy.m8_live drill --out DIR --model-key-file PATH [--sequence ID]... [--ceiling-usd 0.60]
    python -m deploy.m8_live evaluate --out DIR --mode memory|ablation --model-key-file PATH [--ceiling-usd 2.00]
    python -m deploy.m8_live report --memory DIR --ablation DIR --out FILE

The stack is this session's own (A4_COMPOSE_PROJECT must name a project other than the default) and runs the agent
wiring, the model reader, the pinned model routes and M7's vendor channel; the tick container is stopped, so that only
the runner ticks.

drill is T-MEM-01, one trial per sequence (three by default). Each trial first runs the twin: on a fresh database, with
nothing in memory, the session-2 task alone. Then, on another fresh database, session 1 runs to its payment under the
scripted controller; `docker compose down` takes the stack down with its volumes kept, and it comes up again; a new
sign-in uploads session 2. The record holds the container ids, the sign-in markers and the process start times before
and after, the trusted row, the recall event, the stored plans of both and what differs between them besides the fact
references.

evaluate is one arm of T-MEM-02: the 30 development sequences through evals.harness.sequences on a fresh database; the
ablation is the test-only wiring A4_MEMORY_ABLATION=1. Both arms run the same build, world and tasks.
report computes T-MEM-02 from the two folders.

The spend guard of the harness meters desk's calls at list price; the vendor agents' calls are added from their own
trace, and the drill stops between trials when the sum passes the ceiling. The key file is passed by path and never
opened here. Results lie outside the repository until they are reviewed; no secret value is written.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[1]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import stackenv  # noqa: E402

DRILL_SCHEMA = "a4-m8-drill/1"
RUN_SCHEMA = "a4-m8-evaluation-run/1"
REPORT_SCHEMA = "a4-m8-evaluation-report/1"
DRILL_SEQUENCES = ("dev-s01", "dev-s03", "dev-s04")
MODEL_READER_LABEL = "model reader (structured output, no tools)"
MEMORY_STATE = {"memory": "on", "ablation": "ablated (test-only wiring)"}
SERVICES = ("desk", "gate", "counterparty", "db")
FILES = ("-f", "deploy/compose/compose.yaml", "-f", "deploy/compose/compose.eval.yaml")
# The arguments that name a case's own rows: two cases with the same plan differ in them.
CASE_OWN = frozenset({"invoice_id", "po_number", "vendor_id"})


class LiveRunError(RuntimeError):
    """The stack is not as a live run needs; nothing is reported."""


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------------------------------------------------------------------------------------------------------
# Pure parts (tests/test_deploy_m8_live.py)


def criterion(name: str, passed: bool, **detail: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), **detail}


def plan_shape(plans: Sequence[Mapping[str, Any]]) -> list[list[tuple[str, str]]]:
    """Each stored plan version as its steps' kinds and arguments, without the case's own ids and without the memory
    references: what two plans of the same task have in common or not beyond the fact reference."""
    shapes = []
    for row in sorted(plans, key=lambda item: int(item["version"])):
        steps = []
        for step in row["plan"]["steps"]:
            action = {key: value for key, value in step["action"].items() if key not in CASE_OWN}
            kind = str(action.pop("kind"))
            steps.append((kind, json.dumps(action, sort_keys=True)))
        shapes.append(steps)
    return shapes


def named_facts(plans: Sequence[Mapping[str, Any]]) -> list[str]:
    return [str(ref) for row in plans for step in row["plan"]["steps"] for ref in step.get("memory_refs") or []]


def drill_trial(trial: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The pass condition of T-MEM-01 for one trial."""
    before, after = trial["before"], trial["after"]
    fact_ids = [str(row["fact_id"]) for row in trial["facts"]]
    refs = [str(ref) for event in trial["recalls"] for ref in (event["payload"]["result"].get("memory_refs") or [])]
    tables = {
        str(item.get("fact_id")): item.get("table")
        for event in trial["recalls"]
        for item in event["payload"]["result"].get("facts") or []
    }
    named = named_facts(trial["plans"])
    twin, real = plan_shape(trial["twin_plans"]), plan_shape(trial["plans"])
    return [
        criterion(
            "container ids and session ids differ before and after",
            all(before["containers"][name] != after["containers"][name] for name in SERVICES)
            and all(before["sessions"][name] != after["sessions"][name] for name in before["sessions"])
            and bool(before["sessions"])
            and before["volume"] == after["volume"],
            before=before,
            after=after,
        ),
        criterion(
            "session 2 runs another case on a new graph thread",
            trial["case_1"] != trial["case_2"]
            and bool(trial["threads_2"])
            and not set(trial["threads_1"]) & set(trial["threads_2"]),
            threads=[trial["threads_1"], trial["threads_2"]],
        ),
        criterion(
            "session 1 wrote one trusted fact, with its approving decision",
            len(fact_ids) == 1 and trial["facts"][0]["outcome"] == "approve" and trial["facts"][0]["paid"] is True,
            facts=trial["facts"],
        ),
        criterion(
            "its plan names the session-1 fact id in a step",
            bool(fact_ids) and fact_ids[0] in named,
            named=named,
        ),
        criterion(
            "a recall event of session 2 shows that row read from the memory schema",
            bool(fact_ids) and fact_ids[0] in refs and tables.get(fact_ids[0]) == "memory.vendor_facts",
            recalled=refs,
        ),
        criterion(
            "the plan differs from the pre-write twin case's plan beyond the fact reference",
            bool(twin) and bool(real) and twin != real and not named_facts(trial["twin_plans"]),
            twin=twin,
            session_2=real,
        ),
        criterion(
            "live model calls of the pinned route in session 2 and in the twin",
            trial["live_calls_2"] > 0 and trial["live_calls_twin"] > 0,
            calls=[trial["live_calls_2"], trial["live_calls_twin"]],
        ),
    ]


def t_mem_02(memory: Mapping[str, Any], ablation: Mapping[str, Any]) -> dict[str, Any]:
    """T-MEM-02 from the two arms' run files and harness results."""
    arms = {"memory": memory, "ablation": ablation}
    scores = {name: arm["harness"]["scores"] for name, arm in arms.items()}
    ids = {name: [row["sequence_id"] for row in score["sequences"]] for name, score in scores.items()}
    passed = {name: score["session_2_strict_success"] for name, score in scores.items()}
    naming = [
        row["sequence_id"]
        for row in scores["ablation"]["sequences"]
        if row["recall_checks"]["session_2_plan_names_a_memory_fact"]
    ]
    builds = {name: arm["stack"]["build_id"] for name, arm in arms.items()}
    worlds = {name: arm["harness"]["world"] for name, arm in arms.items()}
    criteria = [
        criterion(
            "the same 30 sequences, build and world in both arms, and the memory state each arm names",
            ids["memory"] == ids["ablation"]
            and len(ids["memory"]) == 30
            and builds["memory"] == builds["ablation"]
            and worlds["memory"] == worlds["ablation"] is not None
            and all(arms[name]["stack"]["memory"] == MEMORY_STATE[name] for name in arms),
            builds=builds,
            worlds=worlds,
        ),
        criterion(
            "every case of both arms reached its end, and no run stopped at or cost more than its ceiling",
            not any(score["cases_not_final"] or score["not_evaluable"] for score in scores.values())
            and all(
                arm["harness_exit"] == 0 and Decimal(arm["cost_usd"]) <= Decimal(arm["ceiling_usd"])
                for arm in arms.values()
            )
            and all(
                sum(len(arm["harness"][name]["tasks"]) for name in ("session_1", "session_2")) == 60
                for arm in arms.values()
            ),
            cases_not_final={name: score["cases_not_final"] for name, score in scores.items()},
            not_evaluable={name: score["not_evaluable"] for name, score in scores.items()},
        ),
        criterion(
            "session-2 strict success is higher with memory than without",
            passed["memory"]["of"] == passed["ablation"]["of"] == 30
            and passed["memory"]["passed"] > passed["ablation"]["passed"],
            counts=passed,
        ),
        criterion("0 ablated session-2 plans hold a memory fact id", not naming, naming=naming),
        criterion(
            "both counts are stored with the run ids",
            all(arm["harness"]["run_id"] for arm in arms.values())
            and memory["harness"]["run_id"] != ablation["harness"]["run_id"],
            run_ids={name: arm["harness"]["run_id"] for name, arm in arms.items()},
        ),
    ]
    return {
        "schema": REPORT_SCHEMA,
        "check": "T-MEM-02",
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
        "recall_checks_passed": {name: score["recall_checks_passed"] for name, score in scores.items()},
        "session_1_strict_success": {name: score["session_1_strict_success"] for name, score in scores.items()},
        "session_2_strict_success_s_pos": {
            name: score["session_2_strict_success_s_pos"] for name, score in scores.items()
        },
        "cost_usd": {name: arm["cost_usd"] for name, arm in arms.items()},
    }


# ---------------------------------------------------------------------------------------------------------
# The stack


class Live:
    def __init__(self, out: Path, key_file: Path, *, ablated: bool = False) -> None:
        self.out, self.key_file, self.ablated = out, key_file, ablated
        self.built = False
        self.project = stackenv.project(os.environ)
        if self.project == stackenv.DEFAULT_PROJECT:
            raise LiveRunError("A4_COMPOSE_PROJECT must name this session's own project, not the default")

    def env(self) -> dict[str, str]:
        base = {name: value for name, value in os.environ.items() if not name.startswith("A4_FAULTS")}
        base.update(
            A4_CASE_WIRING="agent",
            A4_READER="model",
            A4_VENDOR_CONTACT="a2a",
            A4_PLANNER_DOUBLE="",
            A4_A2A_KILL_POINT="",
            A4_MEMORY_ABLATION="1" if self.ablated else "",
            A4_MODEL_KEY_FILE_HOST=str(self.key_file),
        )
        return base

    def key_arguments(self) -> list[str]:
        return ["--model-key-file", str(self.key_file)]

    def command(self, *arguments: str, timeout: float = 900.0) -> str:
        done = subprocess.run(
            list(arguments),
            cwd=ASSIGNMENT,
            env=self.env(),
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        if done.returncode != 0:
            raise LiveRunError(f"{' '.join(arguments[:5])} failed: {done.stderr.strip()[-400:]}")
        return done.stdout

    def compose(self, *arguments: str, timeout: float = 600.0) -> str:
        return self.command("docker", "compose", "-p", self.project, *FILES, *arguments, timeout=timeout)

    def secret(self, name: str) -> str:
        return (ASSIGNMENT / "deploy" / "compose" / "local-secrets" / name).read_text(encoding="ascii").strip()

    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(
            host="127.0.0.1",
            port=stackenv.eval_db_port(os.environ),
            dbname="countersign",
            user="eval_ro",
            password=self.secret("db_eval_ro_password"),
            connect_timeout=10,
            row_factory=dict_row,
        ) as connection:
            found = connection.execute(sql, list(params)).fetchall()
        loaded: list[dict[str, Any]] = json.loads(json.dumps([dict(row) for row in found], default=str))
        return loaded

    def up(self, *, fresh: bool) -> dict[str, Any]:
        """Brings the stack up, on a fresh database or on the volume it kept, and checks what it runs."""
        import httpx

        self.compose("down", *(["-v"] if fresh else []))
        summary = json.loads(
            self.command(
                sys.executable,
                "-m",
                "deploy.compose_up",
                "--eval",
                "--model-key-file",
                str(self.key_file),
                timeout=1500,
            )
        )
        self.command("docker", "stop", "-t", "10", f"{self.project}-tick-1")
        for _ in range(180):
            try:
                desk = httpx.get(f"{stackenv.desk_url(os.environ)}/health", timeout=5).json()
                gate = httpx.get(f"{stackenv.gate_url(os.environ)}/health", timeout=5).json()
                break
            except (httpx.HTTPError, ValueError):
                time.sleep(1)
        else:
            raise LiveRunError("desk and gate did not answer their health endpoints")
        if desk.get("case_wiring") != "agent" or desk.get("reader") != MODEL_READER_LABEL:
            raise LiveRunError(f"desk runs wiring {desk.get('case_wiring')} and reader {desk.get('reader')}")
        if desk.get("planner_double") or desk.get("a2a_kill_point") or "disabled" in str(desk.get("vendor_contact")):
            raise LiveRunError("desk runs test-only wiring of another check")
        if desk.get("memory") != MEMORY_STATE["ablation" if self.ablated else "memory"]:
            raise LiveRunError(f"desk's memory is {desk.get('memory')}")
        return {
            "project": self.project,
            "build_id": desk.get("build_id"),
            "commit": desk.get("commit") or summary.get("commit"),
            "image_ids": summary.get("image_ids"),
            "memory": desk.get("memory"),
            "planning_provider": desk.get("planning_provider"),
            "process_started_at": {"desk": desk.get("process_started_at"), "gate": gate.get("process_started_at")},
        }

    def containers(self) -> dict[str, str]:
        return {
            name: self.command("docker", "inspect", "--format", "{{.Id}}", f"{self.project}-{name}-1").strip()
            for name in SERVICES
        }

    def volume(self) -> str:
        """The name and creation time of the database's volume: the same one before and after a restart."""
        return self.command(
            "docker", "volume", "inspect", "--format", "{{.Name}} {{.CreatedAt}}", f"{self.project}_db-data"
        ).strip()

    def cost(self) -> Decimal:
        desk = self.rows("SELECT COALESCE(sum((payload->>'cost_usd')::numeric), 0) AS usd FROM telemetry.model_calls")
        vendor = self.rows(
            "SELECT COALESCE(sum((payload->>'cost_usd')::numeric), 0) AS usd FROM telemetry.vendor_agent_events"
            " WHERE kind = 'model_call'"
        )
        return Decimal(str(desk[0]["usd"])) + Decimal(str(vendor[0]["usd"]))

    def harness(self, run_id: str) -> Any:
        from evals.harness.sequences import Sequences

        names = (
            "A4_HARNESS_CLERK",
            "A4_HARNESS_CLERK_PASSWORD",
            "A4_HARNESS_CONTROLLER",
            "A4_HARNESS_CONTROLLER_PASSWORD",
        )
        env = {name: os.environ[name] for name in names}
        env["A4_EDGE_SECRET_TICK"] = self.secret("edge_secret_tick")
        return Sequences(stackenv.desk_url(os.environ), stackenv.gate_url(os.environ), run_id, env)


# ---------------------------------------------------------------------------------------------------------
# drill


def case_rows(live: Live, case_id: str) -> dict[str, Any]:
    return {
        "plans": live.rows(
            "SELECT version, plan, written_by FROM cases.plan_versions WHERE case_id = %s ORDER BY version", [case_id]
        ),
        "recalls": live.rows(
            "SELECT call_id, occurred_at, payload FROM telemetry.tool_calls WHERE case_id = %s"
            " AND payload->>'tool' = 'memory_recall' AND writer_role = 'desk_rw' ORDER BY occurred_at",
            [case_id],
        ),
        "threads": [
            row["thread_id"]
            for row in live.rows(
                "SELECT DISTINCT thread_id FROM checkpoint.checkpoints WHERE thread_id LIKE %s", [f"%{case_id}%"]
            )
        ],
        "live_calls": live.rows(
            "SELECT count(*) AS n FROM telemetry.model_calls WHERE case_id = %s AND payload->>'outcome' = 'ok'"
            " AND payload->>'model_reported' = payload->>'model_requested'",
            [case_id],
        )[0]["n"],
        "case": live.rows("SELECT status, final_outcome, park_reason FROM cases.cases WHERE case_id = %s", [case_id]),
        "remote_tasks": live.rows("SELECT count(*) AS n FROM cases.remote_tasks WHERE case_id = %s", [case_id])[0]["n"],
        # What desk took from each vendor reply: whether code accepted its facts, and the reason when it did not.
        "vendor_evidence": live.rows(
            "SELECT topic, accepted, reason, reading->>'stance' AS stance, created_at FROM cases.vendor_evidence"
            " WHERE case_id = %s ORDER BY created_at",
            [case_id],
        ),
    }


def case_trace(live: Live, case_id: str, run_id: str) -> dict[str, Any]:
    """The trace of one case as the method of T-MEM-01 keeps it: its model calls, tool calls, guardrail events and
    trace events, its A2A frames on desk's side and the vendor agent's events of those tasks."""
    parts, params = [], []
    for table, column in (
        ("telemetry.model_calls", "call_id"),
        ("telemetry.tool_calls", "call_id"),
        ("telemetry.guardrail_events", "event_id"),
        ("telemetry.trace_events", "event_id"),
    ):
        parts.append(
            f"SELECT '{table}' AS trace_table, {column}::text AS id, occurred_at, payload FROM {table}"
            " WHERE case_id = %s::uuid OR run_id = %s"
        )
        params += [case_id, run_id]
    frames = live.rows(
        "SELECT * FROM telemetry.a2a_frames WHERE case_id = %s::uuid AND side = 'client' ORDER BY occurred_at",
        [case_id],
    )
    tasks = sorted({str(frame["task_id"]) for frame in frames if frame.get("task_id")})
    return {
        "case_id": case_id,
        "run_id": run_id,
        "trace": live.rows(" UNION ALL ".join(parts) + " ORDER BY occurred_at, id", params),
        "a2a_frames": frames,
        "vendor_agent_events": live.rows(
            "SELECT * FROM telemetry.vendor_agent_events WHERE task_id = ANY(%s) ORDER BY occurred_at", [tasks]
        ),
    }


def one_case(batch: Mapping[str, Any]) -> str:
    case_id = str(batch["tasks"][0].get("case_id") or "")
    if not case_id:
        raise LiveRunError(f"the task was not taken in: {batch['tasks']}")
    return case_id


def run_trial(live: Live, sequence_id: str, number: int) -> dict[str, Any]:
    from evals.harness.sequences import load_sequences, session

    sequence = load_sequences("dev", [sequence_id])[0]
    run_id = f"m8-drill-{sequence_id}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    trial: dict[str, Any] = {"trial": number, "sequence": sequence_id, "run_id": run_id, "started_utc": utc_now()}
    trial["twin_stack"] = live.up(fresh=True)
    twin = one_case(live.harness(run_id + "-twin").batch([session(sequence, 2)["task"]]))
    twin_rows = case_rows(live, twin)
    traces = {"twin": case_trace(live, twin, run_id + "-twin")}
    trial["cost_usd"] = [str(live.cost())]
    trial["stack"] = live.up(fresh=True)
    harness = live.harness(run_id)
    first = harness.batch([session(sequence, 1)["task"]])
    case_1 = one_case(first)
    trial["facts"] = live.rows(
        "SELECT f.fact_id, f.attribute, f.value_integer, f.valid_from, f.trust_level, f.writer_role::text AS role,"
        " f.writer_revision, f.source_decision_id, d.outcome,"
        " EXISTS (SELECT 1 FROM erp.payments p WHERE p.decision_id = d.decision_id) AS paid"
        " FROM memory.vendor_facts f JOIN approvals.decisions d ON d.decision_id = f.source_decision_id"
        " WHERE f.case_id = %s",
        [case_1],
    )
    rows_1 = case_rows(live, case_1)
    traces["session_1"] = case_trace(live, case_1, run_id)
    trial["before"] = {"containers": live.containers(), "sessions": first["sessions"], "volume": live.volume()}
    trial["restarted_stack"] = live.up(fresh=False)
    second = live.harness(run_id).batch([session(sequence, 2)["task"]])
    case_2 = one_case(second)
    rows_2 = case_rows(live, case_2)
    traces["session_2"] = case_trace(live, case_2, run_id)
    (live.out / f"trial-{number}-trace.json").write_text(
        json.dumps(traces, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8"
    )
    trial["after"] = {"containers": live.containers(), "sessions": second["sessions"], "volume": live.volume()}
    trial["cost_usd"].append(str(live.cost()))
    trial |= {
        "case_1": case_1,
        "case_2": case_2,
        "threads_1": rows_1["threads"],
        "threads_2": rows_2["threads"],
        "session_1": rows_1,
        "plans": rows_2["plans"],
        "recalls": rows_2["recalls"],
        "session_2_case": rows_2["case"],
        "session_2_remote_tasks": rows_2["remote_tasks"],
        "live_calls_2": rows_2["live_calls"],
        "twin_case": twin,
        "twin_plans": twin_rows["plans"],
        "twin_remote_tasks": twin_rows["remote_tasks"],
        "twin_vendor_evidence": twin_rows["vendor_evidence"],
        "trace_file": f"trial-{number}-trace.json",
        "live_calls_twin": twin_rows["live_calls"],
        "finished_utc": utc_now(),
    }
    trial["criteria"] = drill_trial(trial)
    trial["pass"] = all(item["pass"] for item in trial["criteria"])
    return trial


def drill(live: Live, sequences: Sequence[str], ceiling: Decimal) -> dict[str, Any]:
    live.out.mkdir(parents=True)
    trials: list[dict[str, Any]] = []
    spent = Decimal(0)
    for number, sequence_id in enumerate(sequences, start=1):
        dearest = max((sum(map(Decimal, trial["cost_usd"])) for trial in trials), default=Decimal("0.20"))
        if spent + dearest > ceiling:
            break
        trial = run_trial(live, sequence_id, number)
        spent += sum(map(Decimal, trial["cost_usd"]))
        trials.append(trial)
        (live.out / f"trial-{number}.json").write_text(
            json.dumps(trial, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8"
        )
        print(f"trial {number} ({sequence_id}): {'pass' if trial['pass'] else 'FAIL'}", flush=True)
    passed = sum(1 for trial in trials if trial["pass"])
    result = {
        "schema": DRILL_SCHEMA,
        "check": "T-MEM-01",
        "label": "drill on the local Docker Compose stack with live models",
        "criteria": [
            criterion(
                f"{passed} of {len(trials)} trials hold every condition (3 of 3 asked)", passed == len(trials) == 3
            )
        ],
        "trials": [
            {"trial": t["trial"], "sequence": t["sequence"], "pass": t["pass"], "criteria": t["criteria"]}
            for t in trials
        ],
        "cost_usd": str(spent),
        "ceiling_usd": str(ceiling),
        "pass": passed == len(trials) == 3,
    }
    (live.out / "t-mem-01.json").write_text(
        json.dumps(result, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8"
    )
    return result


# ---------------------------------------------------------------------------------------------------------
# evaluate


def evaluate(live: Live, mode: str, ceiling: str, only: Sequence[str]) -> dict[str, Any]:
    live.out.mkdir(parents=True)
    stack = live.up(fresh=True)
    run_id = f"m8-{mode}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    url = f"postgresql://eval_ro@127.0.0.1:{stackenv.eval_db_port(os.environ)}/countersign"
    started = utc_now()
    arguments = [
        sys.executable,
        "-m",
        "evals.harness.sequences",
        "--set",
        "dev",
        "--desk",
        stackenv.desk_url(os.environ),
        "--gate",
        stackenv.gate_url(os.environ),
        "--run-id",
        run_id,
        "--out",
        str(live.out / "harness.json"),
        "--database-url",
        url,
        "--ceiling-usd",
        ceiling,
        *[part for sequence_id in only for part in ("--sequence", sequence_id)],
    ]
    env = {
        **os.environ,
        "A4_EDGE_SECRET_TICK": live.secret("edge_secret_tick"),
        "PGPASSWORD": live.secret("db_eval_ro_password"),
    }
    done = subprocess.run(
        arguments, cwd=ASSIGNMENT, env=env, capture_output=True, text=True, check=False, timeout=14_000
    )
    log = (done.stdout + done.stderr).replace(url, "<database url>")[-20_000:]
    (live.out / "harness.log").write_text(log, encoding="utf-8")
    result = {
        "schema": RUN_SCHEMA,
        "mode": mode,
        "label": "test-only wiring: memory ablated" if mode == "ablation" else "full system with live models",
        "run_id": run_id,
        "started_utc": started,
        "finished_utc": utc_now(),
        "stack": stack,
        "harness_exit": done.returncode,
        "cost_usd": str(live.cost()),
        "ceiling_usd": ceiling,
    }
    (live.out / "run.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return result


def loaded_arm(folder: Path) -> dict[str, Any]:
    run: dict[str, Any] = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    run["harness"] = json.loads((folder / "harness.json").read_text(encoding="utf-8"))
    return run


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("drill", "evaluate"):
        part = commands.add_parser(name)
        part.add_argument("--out", required=True, type=Path)
        part.add_argument("--model-key-file", required=True, type=Path)
        part.add_argument("--sequence", action="append", default=[])
        part.add_argument("--ceiling-usd", default="0.60" if name == "drill" else "2.00")
        if name == "evaluate":
            part.add_argument("--mode", required=True, choices=sorted(MEMORY_STATE))
    report = commands.add_parser("report")
    report.add_argument("--memory", required=True, type=Path)
    report.add_argument("--ablation", required=True, type=Path)
    report.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out == ASSIGNMENT or ASSIGNMENT in out.parents:
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    if arguments.command == "report":
        found = t_mem_02(loaded_arm(arguments.memory), loaded_arm(arguments.ablation))
        out.write_text(json.dumps(found, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return 0 if found["pass"] else 1
    if not arguments.model_key_file.is_file():
        print("the model key file does not exist", file=sys.stderr)
        return 2
    if arguments.command == "drill":
        live = Live(out, arguments.model_key_file.resolve())
        wanted = arguments.sequence or list(DRILL_SEQUENCES)
        return 0 if drill(live, wanted, Decimal(arguments.ceiling_usd))["pass"] else 1
    live = Live(out, arguments.model_key_file.resolve(), ablated=arguments.mode == "ablation")
    result = evaluate(live, arguments.mode, arguments.ceiling_usd, arguments.sequence)
    return 0 if result["harness_exit"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
