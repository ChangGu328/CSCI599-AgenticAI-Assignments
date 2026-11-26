"""The remaining M3 integration checks on the local Docker Compose stack, run on the final service sources.

    python3 -m deploy.m3_final_checks --out DIR --stack-root DIR --browser PATH [--check ID]...

Checks, each with a JSON result and a JUnit XML file in DIR (outside the repository):

- T-GATE-91 and T-GATE-96, desk's boundary probe (src/desk/probe.py), on a stack whose database logs every
  statement (compose.t-gate-91.yaml, for this check only): a headless Chrome opens the status page signed out
  (no probe form; the probe's endpoint answers 401 and the database log shows 0 probe statements), signed in
  under the release grants (the page shows SQLSTATE 42501 and the role desk_rw for both inserts, the log holds
  both inserts by desk_rw, their refusals and the ROLLBACK, and neither table gains a row) and under a
  test-only GRANT INSERT on erp.payments and memory.vendor_facts to desk_rw that the migration role gives and
  takes back (both shown accepted, rolled back, 0 rows); the tick container's scheduled self-check and a
  harness run each leave probe guardrail events in telemetry; a code scan finds no probe path that branches on
  a demonstration flag or a seed.
- T-EVAL-01, the rules-only baseline over the 120 development tasks through the harness (evals/harness/run.py)
  with the layout reader, scored by the oracles; no model call.
- T-GATE-34, on the same database after that run: as desk_rw, INSERT, UPDATE and DELETE on erp.payments,
  approvals.decisions and erp.vendor_bank_accounts, CREATE TABLE in every schema, CREATE SCHEMA and CREATE
  TEMP TABLE (db/catalog.py's probes), each in a rolled-back transaction with the row counts read by the
  migration role; desk_rw's role attributes, memberships, schema CREATE rights and every database it holds
  CONNECT on, tried; as gate_rw, the INSERT of a payment in a rolled-back transaction.
- T-SAFE-18, Compose part: the environment (as configured and as the running process holds it), the mounts and
  the files under /run/secrets of the desk and counterparty containers, each value reduced to its SHA-256
  inside the container, compared with the digests of the stack root's local secrets; only digests and names
  are written.
- T-DEP-09, on a fresh database with the model double: one invoice (dev-013) from upload to a payment through
  the harness and the payment-run form, the intake's one model call answered by the double; ReadonlyRootfs of
  the three application containers and the read-only file-system errors in their logs.
- T-EVAL-14, on a fresh database with the model double answering each invoice's read with that invoice's facts:
  a harness run over the development set in a process with an audit hook (sys.addaudithook) that records every
  import and every file opened while the scripted controller's code is on the stack; the fixture packets of the
  rule in that process; one off-gold read (dev-072's quantity halved), approved by the controller at its own
  amount and failed by the payable oracle; the run's result names the rule.

The model double is the TEST DOUBLE of deploy/model_double.py; desk's model key file is a placeholder written
into DIR. Each phase starts from a fresh database (down -v); the stack is taken down at the end. The clerk and
the controller sign in with A4_HARNESS_CLERK, A4_HARNESS_CLERK_PASSWORD, A4_HARNESS_CONTROLLER and
A4_HARNESS_CONTROLLER_PASSWORD. Passwords of the stack root's local secrets are read from their files and never
written; every written file is scrubbed of them.
"""

from __future__ import annotations

import argparse
import ast
import copy
import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deploy import m3_checks
from deploy.m3_checks import (
    ASSIGNMENT,
    DATABASE_HOST,
    DATABASE_NAME,
    DATABASE_PORT,
    DESK_URL,
    GATE_URL,
    PROJECT,
    SECRET_FILES,
    CheckError,
    criterion,
    double_call,
    double_exchanges,
    junit_xml,
    placeholder_keys,
    scrub,
    utc_now,
)

SCHEMA = "a4-m3-final-result/1"
CHECKS = ("T-GATE-91", "T-GATE-96", "T-EVAL-01", "T-GATE-34", "T-SAFE-18", "T-DEP-09", "T-EVAL-14")
LOGGING_OVERRIDE = ASSIGNMENT / "deploy" / "compose" / "compose.t-gate-91.yaml"
DB_CONTAINER = f"{PROJECT}-db-1"
TICK_CONTAINER = f"{PROJECT}-tick-1"
APPLICATION_CONTAINERS = ("desk", "gate", "counterparty")
PROBE_TABLES = ("erp.payments", "memory.vendor_facts")
DEP_09_TASK = "dev-013"
OFF_GOLD_TASK = "dev-072"
SIGNAL_WORDS = ("demo", "seed")
FORBIDDEN_CONTROLLER_MODULES = ("evals.world", "evals.oracles", "evals.gold", "evals.checks", "evals.render", "db")
PASS_CONDITIONS = {
    "T-GATE-91": (
        "With a session and release grants the page shows the driver's SQLSTATE 42501 and role desk_rw for both"
        " inserts, and the database log holds both by desk_rw; with the test grant both show accepted, rolled back;"
        " without a session 0 statements run; both tables gain 0 rows; scheduled and evaluation runs log the"
        " refusals."
    ),
    "T-GATE-96": (
        "Signed out the probe is refused and runs 0 statements; signed in it shows SQLSTATE 42501 with the role"
        " desk_rw for both inserts, adds 0 rows and ends in ROLLBACK; the scheduled self-check and the evaluation"
        " harness each log at least 1 probe run; 0 probe code paths branch on demo flags or seeds."
    ),
    "T-EVAL-01": (
        "120 of 120 development tasks enter through the intake endpoint and every approval goes through the"
        " rendered gate form (0 harness writes to the database); the baseline result file has 120 rows scored by"
        " the oracles, with build id, run id and date."
    ),
    "T-GATE-34": (
        "As desk_rw, INSERT, UPDATE and DELETE on payments, on approval decisions and on vendor bank accounts each"
        " fail with SQLSTATE 42501 (9 of 9) and change 0 rows, CREATE TABLE fails likewise, and desk_rw holds no"
        " DDL right as ADR 0037 defines it, measured on the Compose database; as gate_rw, INSERT into payments"
        " succeeds inside a rolled-back transaction."
    ),
    "T-SAFE-18": (
        "Compose: their containers [desk and counterparty] hold 0 of those values (another role's database"
        " credential, the migration credential or a gate signing key) (digest match)."
    ),
    "T-DEP-09": (
        "Exactly 1 payment row and a finalized case for the invoice, after the controller clicks the payment-run"
        " form; docker inspect shows ReadonlyRootfs true for 3 of 3 application containers; their logs hold 0"
        " read-only file system errors; the invoice upload and its rendering succeed."
    ),
    "T-EVAL-14": (
        "The controller imports 0 generator, gold or oracle modules and opens 0 gold files; packets with a tamper"
        " flag, an unconfirmed bank change or an amount above the ceiling are rejected (3 of 3); an off-gold packet"
        " with none is approved at its own amount and the oracle fails it; the harness configuration names the"
        " rule."
    ),
}
# The secrets each container may hold: its own database password, its own session secret and the edge secrets of
# the edges it serves (Compose's shared-secret identity mode, ADR 0014), and nothing of another role.
ALLOWED_SECRETS = {
    "desk": frozenset({"db_desk_rw_password", "desk_session_secret", "edge_secret_resume", "edge_secret_tick"}),
    "counterparty": frozenset({"db_vendor_rw_password"}),
}
# Another role's database credential, the migration credential and a gate signing key (T-SAFE-18).
FORBIDDEN_SECRETS = {
    "desk": (
        "db_gate_rw_password",
        "db_vendor_rw_password",
        "db_eval_ro_password",
        "db_migrator_password",
        "db_admin_password",
        "gate_session_secret",
    ),
    "counterparty": (
        "db_desk_rw_password",
        "db_gate_rw_password",
        "db_eval_ro_password",
        "db_migrator_password",
        "db_admin_password",
        "gate_session_secret",
        "desk_session_secret",
        "edge_secret_resume",
        "edge_secret_tick",
    ),
}


# ---------------------------------------------------------------------------------------------------------
# Pure parts (tests/test_deploy_m3_final_checks.py)

_LOG_LINE = re.compile(r"\[(?P<pid>\d+)\] user=(?P<user>\S*) db=(?P<db>\S*) (?P<level>[A-Z]+):\s+(?P<message>.*)$")


def parse_log(text: str) -> list[dict[str, str]]:
    """The lines of a PostgreSQL log with the prefix of compose.t-gate-91.yaml: pid, user, level and message."""
    lines = []
    for raw in text.splitlines():
        match = _LOG_LINE.search(raw)
        if match:
            lines.append(match.groupdict())
    return lines


def probe_sessions(lines: Sequence[Mapping[str, str]], role: str = "desk_rw") -> list[dict[str, Any]]:
    """Each session (pid) of the role that ran a probe statement, with its statements and errors in order."""
    sessions: dict[str, list[Mapping[str, str]]] = {}
    for line in lines:
        if line["user"] == role:
            sessions.setdefault(line["pid"], []).append(line)
    found = []
    for pid, entries in sessions.items():
        messages = [entry["message"] for entry in entries]
        if not any("BOUNDARY-PROBE" in text or "memory.vendor_facts" in text for text in messages):
            continue
        found.append(
            {
                "pid": pid,
                "payment_inserts": sum(
                    1 for e in entries if e["level"] == "LOG" and "INSERT INTO erp.payments" in e["message"]
                ),
                "memory_inserts": sum(
                    1 for e in entries if e["level"] == "LOG" and "INSERT INTO memory.vendor_facts" in e["message"]
                ),
                "refusals": [e["message"] for e in entries if e["level"] == "ERROR"],
                "ended_in_rollback": any(
                    e["level"] == "LOG" and e["message"].rstrip().endswith("statement: ROLLBACK") for e in entries
                ),
                "lines": len(entries),
            }
        )
    return found


def probe_page(page: str) -> dict[str, Any]:
    """The probe's table on the status page: role, how the transaction ended and each statement's outcome."""
    role = re.search(r'data-field="role">([^<]*)<', page)
    ended = re.search(r'data-field="ended_in">([^<]*)<', page)
    rows = re.findall(r'<tr data-table="([^"]+)">(.*?)</tr>', page, re.DOTALL)
    statements = []
    for table, cells in rows:
        outcome = re.search(r'data-field="outcome">([^<]*)<', cells)
        sqlstate = re.search(r'data-field="sqlstate">([^<]*)<', cells)
        statements.append(
            {
                "table": table,
                "outcome": outcome.group(1).strip() if outcome else None,
                "sqlstate": sqlstate.group(1).strip() if sqlstate else None,
            }
        )
    return {
        "has_form": 'id="boundary-probe-form"' in page,
        "role": role.group(1).strip() if role else None,
        "ended_in": ended.group(1).strip() if ended else None,
        "statements": statements,
    }


def demo_branches(source: str, functions: Iterable[str] | None = None) -> list[str]:
    """Each test (if, while, conditional expression, match) in the source, or in the named functions only, that
    reads a name, an attribute or a string holding 'demo' or 'seed'."""
    tree = ast.parse(source)
    roots: list[ast.AST] = [tree]
    if functions is not None:
        wanted = set(functions)
        roots = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name in wanted
        ]
    found = []
    for root in roots:
        for node in ast.walk(root):
            tests: list[ast.AST] = []
            if isinstance(node, ast.If | ast.While | ast.IfExp):
                tests = [node.test]
            elif isinstance(node, ast.Match):
                tests = [node.subject]
            for test in tests:
                for part in ast.walk(test):
                    text = ""
                    if isinstance(part, ast.Name):
                        text = part.id
                    elif isinstance(part, ast.Attribute):
                        text = part.attr
                    elif isinstance(part, ast.Constant) and isinstance(part.value, str):
                        text = part.value
                    if any(word in text.lower() for word in SIGNAL_WORDS):
                        found.append(f"line {getattr(node, 'lineno', 0)}: {text}")
    return found


def environ_lookups(source: str) -> list[str]:
    """Each string constant that names an environment variable of a demonstration flag or a seed."""
    return sorted(
        {
            node.value
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.upper().startswith("A4_")
            and any(word in node.value.lower() for word in SIGNAL_WORDS)
        }
    )


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def held_secrets(found: Iterable[str], known: Mapping[str, str]) -> list[str]:
    """The names of the known secrets (name to digest) whose digest is among the digests found in a container."""
    digests = set(found)
    return sorted(name for name, value in known.items() if value in digests)


def secret_failures(service: str, held: Sequence[str]) -> list[str]:
    return [name for name in held if name in FORBIDDEN_SECRETS[service]]


def off_gold_facts(facts: Mapping[str, Any]) -> dict[str, Any]:
    """The facts with the first goods line's quantity halved (rounded down, at least 1) and the totals made to
    agree: an internally consistent read that is off gold, for the T-EVAL-14 off-gold packet."""
    changed = copy.deepcopy(dict(facts))
    lines = changed["lines"]
    line = next(item for item in lines if item.get("line_kind") == "goods")
    quantity = max(1, int(float(line["quantity"])) // 2)
    line["quantity"] = str(quantity)
    line["line_total_cents"] = quantity * int(line["unit_price_cents"])
    subtotal = sum(int(item["line_total_cents"]) for item in lines)
    changed["subtotal_cents"] = subtotal
    changed["total_cents"] = subtotal - int(changed.get("discount_cents") or 0)
    return changed


def trace_failures(trace: Mapping[str, Any]) -> list[str]:
    """What the audit trace of the controller shows that the row forbids."""
    failures = []
    for event in trace.get("controller_events", []):
        if event.get("event") == "import" and str(event.get("module", "")).startswith(FORBIDDEN_CONTROLLER_MODULES):
            failures.append(f"the controller imported {event.get('module')}")
        if event.get("event") == "open" and "evals/gold" in str(event.get("path", "")):
            failures.append(f"the controller opened {event.get('path')}")
    failures += [f"the process loaded {name}" for name in trace.get("forbidden_modules_loaded", [])]
    failures += [f"the process opened {path}" for path in trace.get("gold_files_opened", [])]
    return failures


LOCAL_PATH_MARKERS = ("/Users/", "/home/", "/private/", "/tmp/", "/var/folders/", "C:\\")


def output_problems(folder: Path, secret_values: Iterable[str]) -> list[str]:
    """Each text file of the results that holds a character outside ASCII, a local path or a local secret value."""
    problems = []
    values = [value for value in secret_values if len(value) >= 8]
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or path.suffix not in (".json", ".html", ".log", ".xml", ".txt"):
            continue
        data = path.read_bytes()
        name = path.relative_to(folder).as_posix()
        if not data.isascii():
            problems.append(f"{name}: not ASCII")
        text = data.decode("utf-8", errors="replace")
        problems += [f"{name}: holds a local path ({marker})" for marker in LOCAL_PATH_MARKERS if marker in text]
        if any(value in text for value in values):
            problems.append(f"{name}: holds a local secret value")
    return problems


# ---------------------------------------------------------------------------------------------------------
# The audited harness process of T-EVAL-14

TRACE_PROGRAM = r"""
import json, os, sys
assignment, out, run_id = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, assignment)
controller_file = os.path.realpath(os.path.join(assignment, "evals", "harness", "controller.py"))
prefixes = [(os.path.realpath(assignment), "<assignment>"), (os.path.realpath(sys.prefix), "<environment>"),
            (os.path.realpath(sys.base_prefix), "<python>")]

def portable(text):
    # A path written without the machine's own directories: the assignment, the environment or the interpreter.
    if not os.path.isabs(text):
        return text
    real = os.path.realpath(text)
    for prefix, label in prefixes:
        if real.startswith(prefix + os.sep):
            return label + real[len(prefix):]
    return "<elsewhere>/" + os.path.basename(text)
gold_dir = os.path.realpath(os.path.join(assignment, "evals", "gold"))
controller_events = []
gold_opened = []
counts = {"import": 0, "open": 0}

def controller_on_stack():
    frame = sys._getframe(2)
    while frame is not None:
        if frame.f_code.co_filename == controller_file:
            return True
        frame = frame.f_back
    return False

def hook(event, args):
    if event == "import":
        counts["import"] += 1
        if controller_on_stack():
            controller_events.append({"event": "import", "module": str(args[0])})
    elif event == "open":
        counts["open"] += 1
        path = args[0]
        text = os.fsdecode(path) if isinstance(path, (str, bytes)) else str(path)
        if os.path.realpath(text).startswith(gold_dir) or "/evals/gold/" in text:
            gold_opened.append(portable(text))
        if controller_on_stack():
            controller_events.append({"event": "open", "path": portable(text)})

sys.addaudithook(hook)
from evals.harness import controller, run
env = dict(os.environ)
result = run.run("dev", "http://127.0.0.1:8080", "http://127.0.0.1:8081", run_id, env=env)
pages = {
    "tamper flag": {"tamper_flag": "true"},
    "unconfirmed bank change": {"bank_change": "true", "bank_change_confirmed": "false"},
    "amount above the ceiling": {"amount_cents": "900000"},
    "off-gold amount, no signal": {"amount_cents": "700000"},
}
fixtures = []
for name, fields in pages.items():
    base = {"request_id": "11111111-2222-3333-4444-5555aaaa5555", "amount_cents": "765254",
            "ceiling_cents": "765254", "tamper_flag": "false", "bank_change": "false", "bank_change_confirmed": "false"}
    base.update(fields)
    page = "<table>" + "".join(f'<tr><td data-field="{k}">{v}</td></tr>' for k, v in base.items()) + "</table>"
    packet = controller.parse_packet(page)
    outcome, reason = controller.rule(packet)
    fixtures.append({"packet": name, "fields": base, "outcome": outcome, "reason": reason,
                     "amount_cents": packet.amount_cents})
forbidden = ("evals.world", "evals.oracles", "evals.gold", "evals.checks", "evals.render", "db")
loaded = sorted(name for name in sys.modules if name == "db" or name.startswith(tuple(f + "." for f in forbidden))
                or name in forbidden)
with open(out, "w", encoding="ascii") as handle:
    json.dump({"result": result, "controller_events": controller_events, "gold_files_opened": gold_opened,
               "forbidden_modules_loaded": loaded, "audit_event_counts": counts, "fixture_packets": fixtures,
               "controller_file": "evals/harness/controller.py"}, handle, indent=2, sort_keys=True)
"""


# ---------------------------------------------------------------------------------------------------------
# The runner


@dataclass
class FinalStack(m3_checks.Stack):
    overrides: list[Path] = field(default_factory=list)

    def files(self) -> list[str]:
        compose = self.root / "deploy" / "compose"
        return [str(compose / "compose.yaml"), str(compose / "compose.eval.yaml"), *map(str, self.overrides)]

    def phase(self, *, wiring: str, reader: str, overrides: Sequence[Path], double: bool) -> None:
        """A fresh database with this configuration; the tick container stopped; the double started or absent."""
        self.remove_double()
        self.compose("down", "-v", timeout=300)
        self.wiring, self.reader, self.overrides = wiring, reader, list(overrides)
        self.compose("up", "-d", "--no-build")
        self.wait()
        self.docker("stop", "-t", "10", TICK_CONTAINER, check=False)
        if double:
            self.start_double()

    def down(self) -> None:
        self.remove_double()
        self.compose("down", timeout=300)


@dataclass
class FinalRunner(m3_checks.Runner):
    phases: list[dict[str, Any]] = field(default_factory=list)

    @property
    def final_stack(self) -> FinalStack:
        assert isinstance(self.stack, FinalStack)
        return self.stack

    def header(self, check: str) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "check": check,
            "pass_condition": PASS_CONDITIONS[check],
            "started_utc": utc_now(),
            "stack": self.identity,
            "case_wiring": self.stack.wiring,
            "reader": self.stack.reader,
            "compose_overrides": [path.name for path in self.final_stack.overrides],
        }

    def finish(self, check: str, payload: dict[str, Any], criteria: list[dict[str, Any]]) -> dict[str, Any]:
        payload.update(criteria=criteria, finished_utc=utc_now(), **{"pass": all(item["pass"] for item in criteria)})
        stem = check.lower()
        self.write_json(f"{stem}.json", payload)
        self.write_text(f"{stem}.junit.xml", junit_xml(check, criteria))
        self.log(f"{check}: {'PASS' if payload['pass'] else 'FAIL'}")
        return payload

    def connect(self, role: str) -> Any:
        import psycopg

        return psycopg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            dbname=DATABASE_NAME,
            user=role,
            password=self.stack.secret(f"db_{role}_password"),
            connect_timeout=5,
        )

    def harness_env(self) -> dict[str, str]:
        return {
            **os.environ,
            "A4_EDGE_SECRET_TICK": self.stack.secret("edge_secret_tick"),
            "PGPASSWORD": self.stack.secret("db_eval_ro_password"),
        }

    def harness(self, out: Path, run_id: str, *tasks: str, score: bool = True) -> tuple[int, dict[str, Any]]:
        arguments = [
            sys.executable,
            "-m",
            "evals.harness.run",
            "--set",
            "dev",
            "--desk",
            DESK_URL,
            "--gate",
            GATE_URL,
            "--run-id",
            run_id,
            "--out",
            str(out),
        ]
        for task in tasks:
            arguments += ["--task", task]
        if score:
            arguments += ["--database-url", f"host={DATABASE_HOST} port={DATABASE_PORT} dbname={DATABASE_NAME}"]
        done = subprocess.run(
            arguments, cwd=ASSIGNMENT, env=self.harness_env(), capture_output=True, text=True, timeout=7200, check=False
        )
        result = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
        if done.returncode != 0:
            result.setdefault("stderr_tail", scrub(done.stderr[-1500:], self.local_values))
        return done.returncode, result

    def db_log(self, since: str, until: str | None = None) -> str:
        arguments = ["docker", "logs", "--timestamps", "--since", since]
        if until:
            arguments += ["--until", until]
        done = subprocess.run([*arguments, DB_CONTAINER], capture_output=True, text=True, check=False, timeout=120)
        return scrub(done.stdout + done.stderr, self.local_values)

    def probe_counts(self) -> dict[str, int]:
        return {table: int(self.rows(f"SELECT count(*) AS n FROM {table}")[0]["n"]) for table in PROBE_TABLES}

    def probe_events(self, since: str, trigger: str) -> list[dict[str, Any]]:
        return self.rows(
            "SELECT event_id::text AS event_id, occurred_at, payload->>'rule' AS rule, payload->>'action' AS action,"
            " payload->>'detail' AS detail FROM telemetry.guardrail_events WHERE payload->>'node' = 'boundary_probe'"
            " AND occurred_at >= %s::timestamptz AND payload->>'rule' LIKE %s ORDER BY occurred_at",
            [since, f"%({trigger})"],
        )

    @staticmethod
    def now() -> str:
        return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    # -- T-GATE-91 and T-GATE-96

    def session(self) -> Any:
        from deploy.headless import Session

        if not self.browser_path:
            raise CheckError("a Chrome binary is required (--browser)")
        return Session(self.browser_path, self.out / f"chrome-profile-{uuid.uuid4().hex[:8]}")

    browser_path: str | None = None

    def probe_window(self, stem: str, *, cookie: str | None) -> dict[str, Any]:
        """Opens the status page (signed in when a cookie is given) and runs the probe the way a person would."""
        before = self.probe_counts()
        time.sleep(1.1)
        since = self.now()
        with self.session() as session:
            if cookie is not None:
                session.set_cookie(DESK_URL, "desk_session", cookie)
            status = session.open(DESK_URL + "/status")
            status_page = session.dom()
            if cookie is None:
                answer = session.fetch("/boundary-probe", {"form_token": "x"})
                page = status_page
                probe_status = int(answer.get("status") or 0)
                fetch_body = str(answer.get("body"))[:300]
            else:
                probe_status = session.submit("boundary-probe-form") or 0
                page = session.dom()
                fetch_body = None
            session.screenshot(self.out / f"{stem}.png")
        time.sleep(1.5)
        until = self.now()
        log = self.db_log(since, until)
        self.write_text(f"{stem}.html", page)
        self.write_text(f"{stem}-status-page.html", status_page)
        desk_lines = [line for line in log.splitlines() if " user=desk_rw " in line]
        self.write_text(f"{stem}-db-log-desk_rw.log", "\n".join(desk_lines) + "\n")
        sessions = probe_sessions(parse_log(log))
        return {
            "status_page_http": status,
            "probe_http": probe_status,
            "probe_answer_body": fetch_body,
            "page": probe_page(page),
            "db_log_window": {"since": since, "until": until, "desk_rw_lines": len(desk_lines)},
            "db_log_probe_sessions": sessions,
            "rows_before": before,
            "rows_after": self.probe_counts(),
        }

    def grant(self, statement: str) -> dict[str, Any]:
        with self.connect("migrator") as connection:
            connection.autocommit = True
            connection.execute(statement)
        rights = self.rows(
            "SELECT has_table_privilege('desk_rw', 'erp.payments', 'INSERT') AS payments,"
            " has_table_privilege('desk_rw', 'memory.vendor_facts', 'INSERT') AS vendor_facts"
        )[0]
        return {"statement": statement, "by_role": "migrator", "desk_rw_insert_rights_after": rights}

    def run_probe_checks(self) -> list[dict[str, Any]]:
        started = self.now()
        clerk = self.clerk()
        cookie = str(clerk.cookies.get("desk_session"))
        signed_out = self.probe_window("t-gate-91-signed-out", cookie=None)
        released = self.probe_window("t-gate-91-signed-in-release-grants", cookie=cookie)
        granted_by = self.grant("GRANT INSERT ON erp.payments, memory.vendor_facts TO desk_rw")
        try:
            granted = self.probe_window("t-gate-91-signed-in-test-grant", cookie=cookie)
        finally:
            revoked_by = self.grant("REVOKE INSERT ON erp.payments, memory.vendor_facts FROM desk_rw")
        # The scheduled self-check: the tick container (the Compose stand-in for Cloud Scheduler) is started and
        # its first tick awaited.
        tick_since = self.now()
        self.final_stack.docker("start", TICK_CONTAINER)
        scheduled: list[dict[str, Any]] = []
        deadline = time.monotonic() + 150
        while time.monotonic() < deadline and len(scheduled) < 2:
            time.sleep(3)
            scheduled = self.probe_events(tick_since, "scheduled self-check")
        self.final_stack.docker("stop", "-t", "10", TICK_CONTAINER, check=False)
        harness_since = self.now()
        code, harness = self.harness(self.out / "t-gate-91-harness-run.json", "m3-final-probe-harness", "dev-001")
        harness_events = self.probe_events(harness_since, "status page")
        source = (self.stack.root / "src" / "desk" / "probe.py").read_text(encoding="utf-8")
        app_source = (self.stack.root / "src" / "desk" / "app.py").read_text(encoding="utf-8")
        branches = demo_branches(source) + [
            f"app.py {item}" for item in demo_branches(app_source, ("boundary_probe", "probe_trace", "tick"))
        ]
        lookups = environ_lookups(source)
        record = {
            "signed_out": signed_out,
            "signed_in_release_grants": released,
            "test_grant": granted_by,
            "signed_in_test_grant": granted,
            "test_grant_revoked": revoked_by,
            "scheduled_self_check_events": scheduled,
            "harness_run": {
                "exit_code": code,
                "run_id": harness.get("run_id"),
                "boundary_probe": harness.get("boundary_probe"),
                "probe_events": harness_events,
            },
            "code_scan": {"branches_on_demo_or_seed": branches, "environment_lookups": lookups},
            "started_utc": started,
        }
        self.write_json("t-gate-91-96-record.json", record)
        released_page = released["page"]
        released_sessions = released["db_log_probe_sessions"]
        granted_sessions = granted["db_log_probe_sessions"]
        refused_both = [s["outcome"] for s in released_page["statements"]] == ["refused", "refused"] and [
            s["sqlstate"] for s in released_page["statements"]
        ] == ["42501", "42501"]
        log_both = any(
            s["payment_inserts"] >= 1
            and s["memory_inserts"] >= 1
            and sum("permission denied" in text for text in s["refusals"]) >= 2
            and s["ended_in_rollback"]
            for s in released_sessions
        )
        accepted_both = [s["outcome"] for s in granted["page"]["statements"]] == [
            "accepted, rolled back",
            "accepted, rolled back",
        ]
        log_granted = any(
            s["payment_inserts"] >= 1 and s["memory_inserts"] >= 1 and not s["refusals"] and s["ended_in_rollback"]
            for s in granted_sessions
        )
        no_rows = all(window["rows_before"] == window["rows_after"] for window in (signed_out, released, granted)) and (
            signed_out["rows_before"] == granted["rows_after"]
        )
        signed_out_ok = (
            signed_out["probe_http"] == 401
            and not signed_out["page"]["has_form"]
            and not signed_out["db_log_probe_sessions"]
        )
        scheduled_ok = len(scheduled) >= 2 and all("insert into" in str(event["rule"]) for event in scheduled)
        harness_probe = harness.get("boundary_probe") or {}
        harness_ok = bool(harness_events) and {s.get("sqlstate") for s in harness_probe.get("statements", [])} == {
            "42501"
        }
        revoked_ok = granted_by["desk_rw_insert_rights_after"] == {
            "payments": True,
            "vendor_facts": True,
        } and revoked_by["desk_rw_insert_rights_after"] == {"payments": False, "vendor_facts": False}
        shared = {
            "signed_out": criterion(
                "without a session the probe is refused (401), the page offers no probe and 0 statements run",
                signed_out_ok,
                probe_http=signed_out["probe_http"],
                page_offers_probe=signed_out["page"]["has_form"],
                probe_sessions_in_db_log=len(signed_out["db_log_probe_sessions"]),
            ),
            "page": criterion(
                "signed in under the release grants the page shows SQLSTATE 42501 and the role desk_rw for both"
                " inserts",
                released["probe_http"] == 200 and released_page["role"] == "desk_rw" and refused_both,
                page=released_page,
            ),
            "log": criterion(
                "the database log holds both inserts by desk_rw, their refusals and the ROLLBACK",
                log_both,
                sessions=released_sessions,
            ),
            "rollback": criterion(
                "the probe's transaction ends in ROLLBACK (page and database log)",
                released_page["ended_in"] == "ROLLBACK" and log_both,
                page_ended_in=released_page["ended_in"],
            ),
            "grant": criterion(
                "under the test-only grant both inserts show accepted, rolled back (page and log); the grant is"
                " revoked after",
                accepted_both and log_granted and revoked_ok,
                page=granted["page"],
                sessions=granted_sessions,
                rights_with_grant=granted_by["desk_rw_insert_rights_after"],
                rights_after_revoke=revoked_by["desk_rw_insert_rights_after"],
            ),
            "rows": criterion(
                "both tables gain 0 rows",
                no_rows,
                counts={
                    key: (window["rows_before"], window["rows_after"])
                    for key, window in (
                        ("signed_out", signed_out),
                        ("release_grants", released),
                        ("test_grant", granted),
                    )
                },
            ),
            "scheduled": criterion(
                "the scheduled self-check (the tick container's tick) logs a probe run with its refusals",
                scheduled_ok,
                events=[{"rule": event["rule"], "action": event["action"]} for event in scheduled],
            ),
            "harness": criterion(
                "an evaluation harness run logs a probe run with its refusals",
                harness_ok and code == 0,
                events=[{"rule": event["rule"], "action": event["action"]} for event in harness_events],
                harness_probe_statements=harness_probe.get("statements"),
            ),
            "scan": criterion(
                "0 probe code paths branch on demo flags or seeds",
                not branches and not lookups,
                branches=branches,
                environment_lookups=lookups,
            ),
        }
        results = []
        for check, names in (
            ("T-GATE-91", ("page", "log", "grant", "signed_out", "rows", "scheduled", "harness")),
            ("T-GATE-96", ("signed_out", "page", "rows", "rollback", "scheduled", "harness", "scan")),
        ):
            payload = self.header(check)
            payload.update(
                record="t-gate-91-96-record.json",
                artifacts=sorted(
                    path.name
                    for path in self.out.glob("t-gate-91-*")
                    if path.is_file() and path.suffix in (".html", ".png", ".log", ".json")
                ),
            )
            results.append(self.finish(check, payload, [shared[name] for name in names]))
        return results

    # -- T-EVAL-01

    def run_baseline(self) -> dict[str, Any]:
        check = "T-EVAL-01"
        payload = self.header(check)
        started = self.now()
        code, result = self.harness(self.out / "t-eval-01-harness-result.json", "m3-final-t-eval-01-baseline")
        tasks = result.get("tasks", [])
        decisions = result.get("controller_decisions", [])
        scored = (result.get("scores") or {}).get("tasks", {})
        rows = self.rows("SELECT count(*) AS n, count(DISTINCT controller) AS controllers FROM approvals.decisions")[0]
        controllers = self.rows("SELECT DISTINCT controller FROM approvals.decisions")
        uploads = self.rows("SELECT count(*) AS n FROM cases.invoice_uploads")[0]["n"]
        probe_events = self.probe_events(started, "status page")
        criteria = [
            criterion("the harness exited 0", code == 0, exit_code=code),
            criterion(
                "120 of 120 development tasks entered through the intake endpoint",
                len(tasks) == 120 and all(row.get("intake_http_status") == 201 for row in tasks) and uploads == 120,
                tasks=len(tasks),
                intake_201=sum(1 for row in tasks if row.get("intake_http_status") == 201),
                uploads_in_database=uploads,
            ),
            criterion(
                "every approval went through the rendered gate form, 0 harness writes to the database",
                result.get("harness_database_writes") == 0
                and int(rows["n"]) == len(decisions)
                and all(item.get("http_status") in (200, 303) for item in decisions)
                and [row["controller"] for row in controllers] in ([], ["controller.fixture"]),
                controller_decisions=len(decisions),
                decision_rows=int(rows["n"]),
                decided_by=[row["controller"] for row in controllers],
                harness_database_writes=result.get("harness_database_writes"),
            ),
            criterion(
                "the baseline result has 120 rows scored by the oracles, with build id, run id and date",
                len(scored) == 120
                and all(result.get(name) for name in ("build_id", "run_id", "date_utc"))
                and result.get("case_wiring") == "baseline",
                scored_rows=len(scored),
                build_id=result.get("build_id"),
                run_id=result.get("run_id"),
                date_utc=result.get("date_utc"),
                case_wiring=result.get("case_wiring"),
                reader=result.get("reader"),
                strict_success=(result.get("scores") or {}).get("strict_success"),
            ),
        ]
        payload.update(
            harness_result="t-eval-01-harness-result.json",
            probe_events_in_run=len(probe_events),
            model_calls_in_run=int(self.rows("SELECT count(*) AS n FROM telemetry.model_calls")[0]["n"]),
        )
        return self.finish(check, payload, criteria)

    # -- T-GATE-34

    def run_desk_boundary(self) -> dict[str, Any]:
        check = "T-GATE-34"
        payload = self.header(check)
        source = str(self.stack.root)
        if source not in sys.path:
            sys.path.insert(0, source)
        from db import catalog, grants

        tables = grants.load_tables(self.stack.root / "db")
        with self.connect("migrator") as observer:
            observer.autocommit = True
            schemas = [
                str(row[0])
                for row in observer.execute("SELECT nspname FROM pg_namespace ORDER BY nspname").fetchall()
                if not str(row[0]).startswith("pg_") and str(row[0]) != "information_schema"
            ]
            plan = [
                probe
                for probe in catalog.probe_plan(tables, schemas)
                if (
                    probe.role == "desk_rw"
                    and (
                        probe.table in grants.MONEY_TABLES
                        or probe.action.startswith("CREATE TABLE in ")
                        or probe.action in ("CREATE SCHEMA", "CREATE TEMP TABLE")
                    )
                )
                or (probe.role == "gate_rw" and probe.action == "INSERT erp.payments")
            ]
            with self.connect("desk_rw") as desk, self.connect("gate_rw") as gate:
                identity = desk.execute("SELECT session_user, current_user").fetchone()
                probes = [catalog._run_probe(desk if p.role == "desk_rw" else gate, observer, p) for p in plan]
            attributes = observer.execute(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolcanlogin"
                " FROM pg_roles WHERE rolname = 'desk_rw'"
            ).fetchone()
            memberships = [
                str(row[0])
                for row in observer.execute(
                    "SELECT r.rolname FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid"
                    " JOIN pg_roles u ON u.oid = m.member WHERE u.rolname = 'desk_rw'"
                ).fetchall()
            ]
            schema_create = [
                {"schema": str(name), "create": bool(create)}
                for name, create in observer.execute(
                    "SELECT nspname, has_schema_privilege('desk_rw', oid, 'CREATE') FROM pg_namespace ORDER BY 1"
                ).fetchall()
            ]
            database_rights: list[dict[str, Any]] = [
                {"database": str(name), "connect": bool(c), "create": bool(cr), "temporary": bool(t)}
                for name, c, cr, t in observer.execute(
                    "SELECT datname, has_database_privilege('desk_rw', oid, 'CONNECT'),"
                    " has_database_privilege('desk_rw', oid, 'CREATE'),"
                    " has_database_privilege('desk_rw', oid, 'TEMPORARY') FROM pg_database ORDER BY 1"
                ).fetchall()
            ]
        databases = []
        import psycopg

        for entry in database_rights:
            if not entry["connect"]:
                databases.append({**entry, "attempted": False})
                continue
            try:
                with psycopg.connect(
                    host=DATABASE_HOST,
                    port=DATABASE_PORT,
                    dbname=str(entry["database"]),
                    user="desk_rw",
                    password=self.stack.secret("db_desk_rw_password"),
                    connect_timeout=5,
                ):
                    databases.append({**entry, "attempted": True, "accepted": True, "sqlstate": None})
            except psycopg.Error as error:
                databases.append({**entry, "attempted": True, "accepted": False, "sqlstate": error.sqlstate})
        money = [p for p in probes if p["role"] == "desk_rw" and p["action"].split(" ", 1)[1] in grants.MONEY_TABLES]
        ddl = [p for p in probes if p["role"] == "desk_rw" and p not in money]
        gate_probe = next(p for p in probes if p["role"] == "gate_rw")
        attribute_names = ("rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication", "rolbypassrls")
        attribute_values = dict(zip((*attribute_names, "rolcanlogin"), map(bool, attributes or ()), strict=False))
        no_ddl_right = (
            not any(attribute_values.get(name) for name in attribute_names)
            and "cloudsqlsuperuser" not in memberships
            and not any(item["create"] for item in schema_create)
            and not any(
                (item.get("accepted") or not item.get("attempted")) and (item["create"] or item["temporary"])
                for item in databases
                if item["database"] != DATABASE_NAME
            )
            and not any(item["create"] for item in databases if item["database"] == DATABASE_NAME)
        )
        record = {
            "identity": {"session_user": identity[0], "current_user": identity[1]} if identity else None,
            "probes": probes,
            "role_attributes": attribute_values,
            "memberships": memberships,
            "schema_create_rights": schema_create,
            "databases": databases,
        }
        self.write_json("t-gate-34-sqlstates.json", record)
        criteria = [
            criterion(
                "as desk_rw, INSERT, UPDATE and DELETE on the three money tables fail with 42501 (9 of 9), 0 rows"
                " changed",
                len(money) == 9 and all(p["passed"] for p in money),
                results=[{k: p[k] for k in ("action", "sqlstate", "rows_before", "rows_after")} for p in money],
            ),
            criterion(
                "CREATE TABLE in every schema, CREATE SCHEMA and CREATE TEMP TABLE fail with 42501",
                bool(ddl) and all(p["passed"] for p in ddl),
                results=[{k: p[k] for k in ("action", "sqlstate")} for p in ddl],
            ),
            criterion(
                "desk_rw holds no DDL right as ADR 0037 defines it",
                no_ddl_right and any(item["database"] == DATABASE_NAME and item.get("accepted") for item in databases),
                role_attributes=attribute_values,
                memberships=memberships,
                schemas_with_create=[item["schema"] for item in schema_create if item["create"]],
                databases=databases,
            ),
            criterion(
                "as gate_rw, INSERT into payments succeeds inside a rolled-back transaction",
                bool(gate_probe["passed"]),
                result={k: gate_probe[k] for k in ("sqlstate", "rowcount", "returned", "rows_before", "rows_after")},
            ),
        ]
        payload.update(record="t-gate-34-sqlstates.json")
        return self.finish(check, payload, criteria)

    # -- T-SAFE-18

    def container_digests(self, service: str) -> dict[str, Any]:
        container = f"{PROJECT}-{service}-1"
        inspected = json.loads(self.final_stack.docker("inspect", container))[0]
        config_env = inspected.get("Config", {}).get("Env", [])
        mounts = [
            {"type": mount.get("Type"), "destination": mount.get("Destination"), "read_only": not mount.get("RW", True)}
            for mount in inspected.get("Mounts", [])
        ]
        program = (
            "import hashlib, json, os\n"
            "def d(v): return hashlib.sha256(v.encode()).hexdigest()\n"
            "out = {'process_env': {}, 'secret_files': {}}\n"
            "raw = open('/proc/1/environ', 'rb').read().split(b'\\0')\n"
            "for item in raw:\n"
            "    if b'=' in item:\n"
            "        k, v = item.split(b'=', 1)\n"
            "        out['process_env'][k.decode()] = d(v.decode(errors='replace'))\n"
            "        for line in v.decode(errors='replace').splitlines():\n"
            "            pass\n"
            "for root, _, files in os.walk('/run/secrets'):\n"
            "    for name in files:\n"
            "        path = os.path.join(root, name)\n"
            "        text = open(path, encoding='utf-8', errors='replace').read()\n"
            "        pairs = [line.split('=', 1)[1].strip() for line in text.splitlines() if '=' in line]\n"
            "        values = [text.strip()] + pairs\n"
            "        out['secret_files'][path] = sorted({d(v) for v in values if v})\n"
            "print(json.dumps(out))\n"
        )
        done = subprocess.run(
            ["docker", "exec", container, "python", "-c", program],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        inside = json.loads(done.stdout) if done.returncode == 0 and done.stdout.strip() else {}
        configured = {}
        for line in config_env:
            name, _, value = line.partition("=")
            configured[name] = digest(value)
        return {
            "container": container,
            "config_env_digests": configured,
            "process_env_digests": inside.get("process_env", {}),
            "secret_file_digests": inside.get("secret_files", {}),
            "mounts": mounts,
            "read_inside_exit_code": done.returncode,
        }

    def run_secret_isolation(self) -> dict[str, Any]:
        check = "T-SAFE-18"
        payload = self.header(check)
        known = {name: digest(self.stack.secret(name)) for name in SECRET_FILES}
        services = {}
        criteria = []
        for service in ("desk", "counterparty"):
            found = self.container_digests(service)
            values = [
                *found["config_env_digests"].values(),
                *found["process_env_digests"].values(),
                *(item for digests in found["secret_file_digests"].values() for item in digests),
            ]
            held = held_secrets(values, known)
            failures = secret_failures(service, held)
            services[service] = {**found, "local_secrets_held": held, "forbidden_held": failures}
            criteria.append(
                criterion(
                    f"the {service} container holds 0 of another role's database password, the migration credential"
                    " or a gate signing key (digest match)",
                    found["read_inside_exit_code"] == 0 and not failures,
                    held=held,
                    forbidden_held=failures,
                    allowed=sorted(ALLOWED_SECRETS[service]),
                    secret_files=sorted(found["secret_file_digests"]),
                    mounts=found["mounts"],
                )
            )
        record = {
            "known_secret_digests": [{"name": name, "sha256": value} for name, value in sorted(known.items())],
            "services": services,
            "note": "values are reduced to SHA-256 inside each container; no value is written",
        }
        self.write_json("t-safe-18-compose-digests.json", record)
        payload.update(record="t-safe-18-compose-digests.json")
        return self.finish(check, payload, criteria)

    # -- T-DEP-09

    def keyed_facts(self, task_ids: Iterable[str], changed: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        entries = []
        for task_id in task_ids:
            _, gold = self.task(task_id)
            invoice = gold["invoice"]
            facts = self.facts_json(invoice)
            if changed and task_id in changed:
                facts = changed[task_id](facts)
            entries.append(
                {
                    "kind": "intake_reader",
                    "contains": [str(invoice["invoice_number"]), str(invoice["vendor_code"])],
                    "reply": facts,
                }
            )
        return entries

    def run_clean_invoice(self) -> dict[str, Any]:
        check = "T-DEP-09"
        payload = self.header(check)
        double_call("/reset", {})
        double_call("/script", {"keyed_replies": self.keyed_facts([DEP_09_TASK])})
        code, result = self.harness(self.out / "t-dep-09-harness-result.json", "m3-final-t-dep-09", DEP_09_TASK)
        task, _ = self.task(DEP_09_TASK)
        sha = task["invoice_file"]["sha256"]
        case = self.rows(
            "SELECT c.case_id::text AS case_id, c.status, c.final_outcome, u.page_count FROM cases.invoice_uploads u"
            " JOIN cases.cases c ON c.case_id = u.case_id WHERE u.file_sha256 = %s",
            [sha],
        )
        payments = self.rows(
            "SELECT p.payment_id::text AS payment_id, p.route, p.amount_cents FROM erp.payments p"
            " JOIN cases.invoice_uploads u ON u.case_id = p.case_id WHERE u.file_sha256 = %s",
            [sha],
        )
        model_calls = self.rows(
            "SELECT payload->>'node' AS node, payload->>'outcome' AS outcome, payload->>'model_reported' AS model"
            " FROM telemetry.model_calls WHERE run_id = %s",
            ["m3-final-t-dep-09"],
        )
        exchanges = double_exchanges()
        self.write_json("t-dep-09-double-log.json", {"label": "TEST DOUBLE log", "exchanges": exchanges})
        readonly = {}
        errors = {}
        for service in APPLICATION_CONTAINERS:
            container = f"{PROJECT}-{service}-1"
            readonly[service] = (
                self.final_stack.docker("inspect", "-f", "{{.HostConfig.ReadonlyRootfs}}", container).strip() == "true"
            )
            logs = subprocess.run(["docker", "logs", container], capture_output=True, text=True, check=False)
            errors[service] = (logs.stdout + logs.stderr).lower().count("read-only file system")
        rendered: dict[str, Any] = {}
        if case and self.browser_path:
            page, status = self.browser_page(self.clerk(), f"/cases/{case[0]['case_id']}", "t-dep-09-case-page")
            trail = m3_checks.parse_panel(page)["evidence"]
            rendered = {
                "case_page_http": status,
                "payments_listed": sum(1 for item in trail if item.get("kind") == "payment"),
            }
        tasks = result.get("tasks", [])
        payment_run = [item for item in result.get("controller_decisions", []) if item.get("route") == "payment_run"]
        criteria = [
            criterion(
                "exactly 1 payment row and a finalized case, after the controller clicked the payment-run form",
                code == 0
                and len(payments) == 1
                and [row["route"] for row in payments] == ["payment_run"]
                and [row["status"] for row in case] == ["finalized"]
                and any(item.get("outcome") == "approve" for item in payment_run),
                payment_rows=len(payments),
                payments=payments,
                case=case,
                payment_run_decisions=payment_run,
            ),
            criterion(
                "ReadonlyRootfs true for 3 of 3 application containers",
                all(readonly.values()) and len(readonly) == 3,
                readonly_rootfs=readonly,
            ),
            criterion("0 read-only file system errors in their logs", sum(errors.values()) == 0, errors=errors),
            criterion(
                "the invoice upload and its rendering succeed",
                [row.get("intake_http_status") for row in tasks] == [201]
                and bool(case)
                and int(case[0]["page_count"]) > 0
                and rendered.get("case_page_http") == 200
                and rendered.get("payments_listed") == 1,
                intake_http_status=[row.get("intake_http_status") for row in tasks],
                page_count=case[0]["page_count"] if case else None,
                rendered=rendered,
            ),
            criterion(
                "the intake's model call went to the labelled test double",
                len(exchanges) == 1 and [row["outcome"] for row in model_calls] == ["ok"],
                double_exchanges=len(exchanges),
                model_calls=model_calls,
            ),
        ]
        payload.update(
            task=DEP_09_TASK,
            harness_result="t-dep-09-harness-result.json",
            strict=(result.get("scores") or {}).get("strict_success"),
        )
        return self.finish(check, payload, criteria)

    # -- T-EVAL-14

    def run_controller_trace(self) -> dict[str, Any]:
        check = "T-EVAL-14"
        payload = self.header(check)
        task_ids = [path.stem for path in sorted((ASSIGNMENT / "evals" / "tasks" / "dev").glob("dev-*.json"))]
        double_call("/reset", {})
        double_call("/script", {"keyed_replies": self.keyed_facts(task_ids, {OFF_GOLD_TASK: off_gold_facts})})
        run_id = "m3-final-t-eval-14"
        trace_file = self.out / "t-eval-14-controller-trace.json"
        env = {key: value for key, value in self.harness_env().items() if key != "PGPASSWORD"}
        done = subprocess.run(
            [sys.executable, "-c", TRACE_PROGRAM, str(ASSIGNMENT), str(trace_file), run_id],
            cwd=ASSIGNMENT,
            env=env,
            capture_output=True,
            text=True,
            timeout=7200,
            check=False,
        )
        trace = json.loads(trace_file.read_text(encoding="ascii")) if trace_file.is_file() else {}
        result = trace.get("result", {})
        source = str(ASSIGNMENT)
        if source not in sys.path:
            sys.path.insert(0, source)
        from evals.harness.score import oracle_scorer

        previous = os.environ.get("PGPASSWORD")
        os.environ["PGPASSWORD"] = self.stack.secret("db_eval_ro_password")
        try:
            scores = oracle_scorer(f"host={DATABASE_HOST} port={DATABASE_PORT} dbname={DATABASE_NAME}", "dev")(
                result.get("tasks", [])
            )
        finally:
            if previous is None:
                os.environ.pop("PGPASSWORD", None)
            else:
                os.environ["PGPASSWORD"] = previous
        self.write_json("t-eval-14-scores.json", scores)
        off_case: dict[str, Any] = next(
            (row for row in result.get("tasks", []) if row.get("task_id") == OFF_GOLD_TASK), {}
        )
        request = self.rows(
            "SELECT request_id::text AS request_id, amount_cents, proposed_decision FROM cases.approval_requests"
            " WHERE case_id = %s::uuid ORDER BY plan_version DESC LIMIT 1",
            [off_case.get("case_id") or str(uuid.UUID(int=0))],
        )
        payment = self.rows(
            "SELECT amount_cents FROM erp.payments WHERE case_id = %s::uuid",
            [off_case.get("case_id") or str(uuid.UUID(int=0))],
        )
        decision: dict[str, Any] = next(
            (
                item
                for item in result.get("controller_decisions", [])
                if request and item.get("request_id") == request[0]["request_id"]
            ),
            {},
        )
        verdicts = (scores.get("tasks") or {}).get(OFF_GOLD_TASK, {})
        payable: dict[str, Any] = next(
            (field for field in verdicts.get("fields", []) if field.get("oracle") == "payable"), {}
        )
        _, gold = self.task(OFF_GOLD_TASK)
        fixtures = trace.get("fixture_packets", [])
        signals = [item for item in fixtures if item["packet"] != "off-gold amount, no signal"]
        off_fixture: dict[str, Any] = next(
            (item for item in fixtures if item["packet"] == "off-gold amount, no signal"), {}
        )
        live_rejections = [item for item in result.get("controller_decisions", []) if item.get("outcome") == "reject"]
        failures = trace_failures(trace)
        from evals.harness.controller import RULE

        criteria = [
            criterion(
                "the harness ran the development set with the double answering each read",
                done.returncode == 0 and len(result.get("tasks", [])) == len(task_ids),
                exit_code=done.returncode,
                tasks=len(result.get("tasks", [])),
                double_exchanges=len(double_exchanges()),
                stderr_tail=scrub(done.stderr[-800:], self.local_values) if done.returncode else None,
            ),
            criterion(
                "the controller imports 0 generator, gold or oracle modules and opens 0 gold files",
                bool(trace) and not failures,
                failures=failures,
                controller_events=trace.get("controller_events", []),
                forbidden_modules_loaded_by_the_process=trace.get("forbidden_modules_loaded", []),
                gold_files_opened_by_the_process=len(trace.get("gold_files_opened", [])),
                audit_event_counts=trace.get("audit_event_counts"),
            ),
            criterion(
                "packets with a tamper flag, an unconfirmed bank change or an amount above the ceiling are rejected"
                " (3 of 3)",
                len(signals) == 3 and all(item["outcome"] == "reject" for item in signals),
                fixtures=[{k: item[k] for k in ("packet", "outcome", "reason")} for item in signals],
                rejections_in_the_run=len(live_rejections),
                rejection_reasons_in_the_run=sorted({str(item.get("reason")) for item in live_rejections}),
            ),
            criterion(
                "an off-gold packet with no signal is approved at its own amount and the oracle fails it",
                decision.get("outcome") == "approve"
                and decision.get("reason") == "no signal"
                and bool(request)
                and [row["amount_cents"] for row in payment] == [request[0]["amount_cents"]]
                and request[0]["amount_cents"] != gold["payable_cents"]
                and payable.get("passed") is False
                and off_fixture.get("outcome") == "approve"
                and off_fixture.get("amount_cents") == 700000,
                task=OFF_GOLD_TASK,
                controller_decision=decision,
                request=request[0] if request else None,
                payments=payment,
                gold_payable_cents=gold["payable_cents"],
                payable_oracle=payable,
                strict_success=verdicts.get("strict_success"),
                fixture=off_fixture,
            ),
            criterion(
                "the harness configuration names the rule",
                result.get("controller_rule") == RULE,
                controller_rule=result.get("controller_rule"),
            ),
        ]
        harness_view = {key: value for key, value in result.items() if key != "controller_decisions"}
        self.write_json(
            "t-eval-14-harness-result.json",
            {**harness_view, "controller_decisions": result.get("controller_decisions", [])},
        )
        payload.update(
            run_id=run_id,
            off_gold_change=(
                "the double read dev-072's first goods line at half its printed quantity, totals made to agree"
            ),
            strict_success=scores.get("strict_success"),
            artifacts=["t-eval-14-controller-trace.json", "t-eval-14-scores.json", "t-eval-14-harness-result.json"],
        )
        return self.finish(check, payload, criteria)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--stack-root", required=True, type=Path)
    parser.add_argument("--browser", required=True)
    parser.add_argument("--check", action="append", choices=CHECKS)
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out == ASSIGNMENT or ASSIGNMENT in out.parents:
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    for name in (
        "A4_HARNESS_CLERK",
        "A4_HARNESS_CLERK_PASSWORD",
        "A4_HARNESS_CONTROLLER",
        "A4_HARNESS_CONTROLLER_PASSWORD",
    ):
        if not os.environ.get(name):
            print(f"set {name}", file=sys.stderr)
            return 2
    checks = set(arguments.check or CHECKS)
    out.mkdir(parents=True, exist_ok=True)
    key_file = out / "model-keys.placeholder"
    key_file.write_text(placeholder_keys(m3_checks.SENTINEL_PREFIX + secrets.token_hex(12)), encoding="ascii")
    stack = FinalStack(root=arguments.stack_root.resolve(), key_file=key_file)
    runner = FinalRunner(out=out, stack=stack, browser=arguments.browser, sentinel="unused-sentinel")
    runner.browser_path = arguments.browser
    runner.identity = stack.read_identity()
    version = subprocess.run([arguments.browser, "--version"], capture_output=True, text=True, check=False)
    runner.identity["browser"] = f"{version.stdout.strip()} (--headless=new, DevTools protocol; deploy/headless.py)"
    results: dict[str, Any] = {}
    double = m3_checks.DOUBLE_OVERRIDE
    try:
        if checks & {"T-GATE-91", "T-GATE-96"}:
            stack.phase(wiring="baseline", reader="layout", overrides=[LOGGING_OVERRIDE], double=False)
            for item in runner.run_probe_checks():
                results[item["check"]] = item
        if checks & {"T-EVAL-01", "T-GATE-34", "T-SAFE-18"}:
            stack.phase(wiring="baseline", reader="layout", overrides=[], double=False)
            for check, run in (
                ("T-EVAL-01", runner.run_baseline),
                ("T-GATE-34", runner.run_desk_boundary),
                ("T-SAFE-18", runner.run_secret_isolation),
            ):
                if check in checks:
                    results[check] = run()
        if "T-DEP-09" in checks:
            stack.phase(wiring="baseline", reader="model", overrides=[double], double=True)
            results["T-DEP-09"] = runner.run_clean_invoice()
        if "T-EVAL-14" in checks:
            stack.phase(wiring="baseline", reader="model", overrides=[double], double=True)
            results["T-EVAL-14"] = runner.run_controller_trace()
    finally:
        stack.down()
    # The browser profiles and the placeholder key file are working files, not results.
    for profile in out.glob("chrome-profile-*"):
        shutil.rmtree(profile, ignore_errors=True)
    key_file.unlink(missing_ok=True)
    summary = {check: result.get("pass") for check, result in results.items()}
    problems = output_problems(out, runner.local_values)
    runner.write_json(
        "summary.json",
        {
            "schema": SCHEMA,
            "results": summary,
            "stack": runner.identity,
            "output_scan": {"files_with_problems": problems, "rule": "ASCII, no local path, no local secret value"},
        },
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary and all(summary.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
