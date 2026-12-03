"""The M8 integration checks on the local Docker Compose stack (no model provider is called).

    python3 -m deploy.m8_checks --out DIR [--part baseline|agent]... [--check ID]... --browser PATH [--build]

The stack is this session's own, under the project and host ports that deploy/stackenv.py reads (A4_COMPOSE_PROJECT
must name a project other than the default), built from the assignment tree the module runs in. Each part starts from
a fresh database, stops the tick container and writes a JSON result per check into DIR, which must lie outside the
repository, with the DOM and a screenshot of every page the headless browser opened.

- baseline (desk's rules-only baseline and the layout reader, which make no model call): T-MEM-04, T-MEM-07, T-MEM-11
  and T-PLAN-15;
- agent (the agent wiring with M7's vendor channel, every model call answered by the labelled model double, the pinned
  embedder): T-MEM-06, T-MEM-08, T-MEM-09, T-MEM-10, T-MEM-12 and T-GATE-19.

T-MEM-04 reads `docker inspect` of the running stack: ReadonlyRootfs of desk, gate and counterparty, the named volumes
of every container (only the database mounts one), and a write to the root file system in each of the three
application containers, which must fail. The other checks are the functions of deploy/m8_seam.py.

No secret value is written; the runner reads the local secrets into its connections only.
"""

from __future__ import annotations

import argparse
import datetime
import importlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deploy import m6_seam, m8_seam
from deploy.m3_checks import CheckError, scrub
from deploy.m7_checks import M7Stack

ASSIGNMENT = Path(__file__).resolve().parent.parent
APPLICATION_SERVICES = ("desk", "gate", "counterparty")
DATABASE_SERVICE = "db"
DEFAULT_PROJECT = "csci599-a4"
EROFS = 30
WRITE_PROBE = "\n".join(
    (
        "import sys",
        "try:",
        "    open('/a4-m8-root-write-probe', 'w').write('x')",
        "except OSError as error:",
        "    print(type(error).__name__, error.errno)",
        "    sys.exit(3)",
        "print('written')",
    )
)


def project(env: Mapping[str, str]) -> str:
    """The project of the stack to inspect; a name that this build cannot honor is refused, never replaced."""
    try:
        stackenv = importlib.import_module("deploy.stackenv")
    except ModuleNotFoundError as error:
        if error.name != "deploy.stackenv":
            raise
        wanted = env.get("A4_COMPOSE_PROJECT", "")
        if wanted and wanted != DEFAULT_PROJECT:
            raise RuntimeError(f"this build runs only project {DEFAULT_PROJECT}, not {wanted}") from None
        return DEFAULT_PROJECT
    return str(stackenv.project(env))


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def docker(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    done = subprocess.run(["docker", *arguments], capture_output=True, text=True, check=False, timeout=120)
    if check and done.returncode != 0:
        raise RuntimeError(f"docker {' '.join(arguments[:3])} failed: {done.stderr.strip()[-300:]}")
    return done


def containers(name: str) -> dict[str, str]:
    """The containers of the project, stopped ones included, by Compose service name."""
    listed = docker("ps", "-a", "--filter", f"label=com.docker.compose.project={name}", "--format", "{{json .}}")
    found = {}
    for line in listed.stdout.splitlines():
        row = json.loads(line)
        labels = dict(item.split("=", 1) for item in str(row.get("Labels", "")).split(",") if "=" in item)
        service = labels.get("com.docker.compose.service")
        if service:
            found[service] = str(row["Names"])
    return found


def volumes_of(name: str) -> list[str]:
    """The named volumes that Compose made for the project."""
    listed = docker("volume", "ls", "--filter", f"label=com.docker.compose.project={name}", "--format", "{{.Name}}")
    return sorted(listed.stdout.split())


def mounts_of(container: str) -> list[dict[str, Any]]:
    inspected = json.loads(docker("inspect", container).stdout)[0]
    return [
        {
            "type": mount.get("Type"),
            "name": mount.get("Name"),
            "destination": mount.get("Destination"),
            "read_write": mount.get("RW"),
        }
        for mount in inspected.get("Mounts") or []
    ]


def read_only_root(container: str) -> bool:
    inspected = json.loads(docker("inspect", container).stdout)[0]
    return bool(inspected.get("HostConfig", {}).get("ReadonlyRootfs"))


def write_attempt(container: str) -> dict[str, Any]:
    # As root, so that the answer is the file system's and not the permission of an unprivileged user.
    done = docker("exec", "-u", "0", container, "python", "-c", WRITE_PROBE, check=False)
    words = done.stdout.split()
    read_only = done.returncode == 3 and words[-1:] == [str(EROFS)]
    return {"exit_status": done.returncode, "output": done.stdout.strip()[-200:], "refused": read_only}


def check_t_mem_04(env: Mapping[str, str]) -> dict[str, Any]:
    name = project(env)
    running = containers(name)
    services: dict[str, dict[str, Any]] = {}
    for service, container in sorted(running.items()):
        services[service] = {
            "container": container,
            "mounts": mounts_of(container),
            "read_only_root": read_only_root(container),
        }
    for service in APPLICATION_SERVICES:
        if service in services:
            services[service]["root_write"] = write_attempt(services[service]["container"])
    named = [
        (service, mount["name"])
        for service, entry in services.items()
        for mount in entry["mounts"]
        if mount["type"] == "volume"
    ]
    volumes = volumes_of(name)
    criteria = [
        {
            "criterion": "ReadonlyRootfs is true for desk, gate and counterparty",
            "passed": all(services.get(s, {}).get("read_only_root") is True for s in APPLICATION_SERVICES),
        },
        {
            "criterion": "the only named volume is mounted by the PostgreSQL service",
            "passed": bool(named)
            and all(service == DATABASE_SERVICE for service, _ in named)
            and volumes == sorted({volume for _, volume in named}),
        },
        {
            "criterion": "a write to the root file system fails in 3 of 3 application containers",
            "passed": sum(1 for s in APPLICATION_SERVICES if services.get(s, {}).get("root_write", {}).get("refused"))
            == 3,
        },
    ]
    return {
        "schema": "a4-m8-check/1",
        "check": "T-MEM-04",
        "method": "integration test: docker inspect of the running Compose stack and a write attempt in each "
        "application container",
        "project": name,
        "run_utc": utc_now(),
        "services": services,
        "project_volumes": volumes,
        "named_volumes": [{"service": service, "volume": volume} for service, volume in named],
        "criteria": criteria,
        "passed": all(item["passed"] for item in criteria),
    }


CHECKS = {"T-MEM-04": check_t_mem_04}
PARTS: dict[str, tuple[str, ...]] = {
    "baseline": ("T-MEM-04", "T-MEM-07", "T-MEM-11", "T-PLAN-15"),
    "agent": ("T-MEM-06", "T-MEM-08", "T-MEM-09", "T-MEM-10", "T-MEM-12", "T-GATE-19"),
}
LABELS = {
    "baseline": "integration test on the local Docker Compose stack; baseline wiring and layout reader, no model call",
    "agent": "integration test on the local Docker Compose stack; agent wiring, every model call answered by the"
    " labelled model double (deploy/model_double.py), never live",
}
CLERK = ("clerk.fixture", "fixture-clerk-local-only")
CONTROLLER = ("controller.fixture", "fixture-controller-local-only")
BROWSER = "headless Chrome over the DevTools protocol (deploy/headless.py), 1280 by 1000 CSS pixels"


@dataclass
class M8Stack(M7Stack):
    """M7's stack of one session, with the wiring of the part."""

    wiring: str = "agent"
    pool: list[dict[str, Any]] = field(default_factory=list)

    def env(self) -> dict[str, str]:
        return {**super().env(), "A4_CASE_WIRING": self.wiring}

    @contextmanager
    def connect(self, user: str, secret: str) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        from deploy import stackenv

        with psycopg.connect(
            host="127.0.0.1",
            port=stackenv.eval_db_port(self.env_base),
            dbname="countersign",
            user=user,
            password=self.secret(secret),
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=10,
        ) as connection:
            yield connection

    def admin(self) -> Any:
        return self.connect("postgres", "db_admin_password")

    def seam(self) -> m6_seam.Stack:
        return m6_seam.Stack(
            desk_url=self.desk_url,
            gate_url=self.gate_url,
            admin=self.admin,
            role=lambda name: self.connect(name, f"db_{name}_password"),
            edge_resume=self.secret("edge_secret_resume"),
            edge_tick=self.secret("edge_secret_tick"),
            clerk=CLERK,
            controllers=(CONTROLLER,),
            clerk_only=CLERK,
        )

    def script(self, script: Mapping[str, Any]) -> None:
        self.script_double({"clause_pool": self.pool, **script})

    def read_pool(self) -> None:
        """What the clause reader's double states: the prices and payment terms that the sections of the stack's own
        knowledge base print, read by the fixture of the differential injection test (tests/wait_compose)."""
        m6_seam.use_src()
        sys.path.insert(0, str(ASSIGNMENT / "tests" / "wait_compose"))
        from benign_terms import statements
        from differential_service import clause_answer

        from desk.model_factory import ModelRequest

        with self.connect("eval_ro", "db_eval_ro_password") as connection:
            sections = connection.execute("SELECT section_id::text AS id, heading, body FROM kb.sections").fetchall()
        schema = {
            "type": "object",
            "properties": {"item_prices": {"type": "array"}, "payment_terms": {"type": "array"}},
            "required": ["item_prices", "payment_terms"],
        }
        self.pool = []
        for section in sections:
            body = str(section["body"])
            block = (
                f'<untrusted_evidence section_id="{section["id"]}" document="x" document_kind="x" section="1"'
                f' heading="{section["heading"]}">\n{body}</untrusted_evidence>'
            )
            asked = "".join(f"{number}; item\n" for number in sorted(set(re.findall(r"\b\d{7}\b", body))))
            request = ModelRequest(system="", user=asked + block, node="retrieval", output_schema=schema)
            prices = clause_answer(request).get("item_prices") or []
            terms = statements(block)
            if prices or terms:
                self.pool.append({"item_prices": prices, "payment_terms": terms})

    def image_ids(self) -> dict[str, str]:
        found = {}
        for service in (*APPLICATION_SERVICES, DATABASE_SERVICE):
            found[service] = self.docker("inspect", "--format", "{{.Image}}", self.container(service)).strip()
        return found


class BrowserPages:
    """Pages of gate in a headless browser, signed in as the controller on the rendered form; keeps every DOM."""

    def __init__(self, page: Any, gate_url: str, out: Path, prefix: str, kept: list[str]) -> None:
        self._page = page
        self._gate = gate_url
        self._out = out
        self._prefix = prefix
        self.kept = kept
        page.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": 1280, "height": 1000, "deviceScaleFactor": 1, "mobile": False},
        )
        page.open(f"{gate_url}/login")
        page.evaluate(
            "(function () { const f = document.getElementById('login-form');"
            f" f.elements['username'].value = {json.dumps(CONTROLLER[0])};"
            f" f.elements['password'].value = {json.dumps(CONTROLLER[1])}; return true; }})()"
        )
        page.submit("login-form")

    def open(self, path: str, label: str) -> str:
        status = self._page.open(f"{self._gate}{path}")
        if status != 200:
            raise CheckError(f"the browser got HTTP {status} for {label}")
        document = str(self._page.dom())
        name = f"{self._prefix}-{label}"
        (self._out / f"{name}.html").write_text(document, encoding="utf-8")
        self._page.screenshot(self._out / f"{name}.png")
        self.kept.append(f"{name}.html")
        return document


def killed_approval(stack: M8Stack, seam: m6_seam.Stack, case_id: str, table: str, condition: str) -> dict[str, Any]:
    """Approves a pending case on gate's form and kills gate while a short-lived drill trigger sleeps inside the named
    statement; the rows of the case right after the kill, and whether the kill fell inside that statement."""
    from deploy.m6_checks import background, drill_trigger, until, waiting_on

    request = m8_seam.pending_request(seam, case_id)
    client = m6_seam.signed_in(seam.gate_url, seam.controllers[0])
    page = client.get(f"/requests/{request}").text
    compose: Any = stack
    with drill_trigger(compose, table, condition):
        background(lambda: m6_seam.submit(client, request, "approve", page=page))
        waited = until(lambda: waiting_on(compose, "gate_rw", "Timeout"))
        stack.docker("kill", "--signal", "KILL", stack.container("gate"))
        until(lambda: not waiting_on(compose, "gate_rw", "Timeout"), timeout=30)
        rows = m8_seam.written(seam, case_id)
        kept = m8_seam.decision_rows(seam, case_id)
        status = (m6_seam.latest_request(seam, case_id) or {}).get("status")
    client.close()
    stack.docker("start", stack.container("gate"))
    stack.wait()
    return {
        "case_id": case_id,
        "killed_inside_the_statement": waited,
        "written": rows,
        "rows": kept,
        "request_status": status,
    }


def check_t_mem_08(stack: M8Stack, seam: m6_seam.Stack) -> dict[str, Any]:
    """Provenance: bad inserts as gate_rw, and gate killed before and after the commit of an approving decision."""
    approved = m8_seam.start_session(seam, "dev-s07", 1)
    status, _ = m8_seam.approve(seam, approved)
    other = m8_seam.start_session(seam, "dev-s09", 1)
    source = m6_seam.one(
        seam,
        "SELECT decision_id::text AS decision_id, vendor_id::text AS vendor_id FROM approvals.decisions"
        " WHERE case_id = %s",
        [approved],
    )
    assert source is not None
    other_vendor = (
        m6_seam.one(seam, "SELECT vendor_id::text AS id FROM cases.cases WHERE case_id = %s", [other]) or {}
    )["id"]
    before = m8_seam.table_counts(seam, m8_seam.TRUSTED)
    sql = (
        "INSERT INTO memory.vendor_facts (fact_id, vendor_id, attribute, value_integer, valid_from,"
        " source_decision_id, case_id) VALUES (gen_random_uuid(), %s, 'conversion_probe_rl_m', 9, '2026-01-01', %s, %s)"
    )
    precedent = (
        "INSERT INTO memory.precedents (precedent_id, vendor_id, exception_code, decision, document_id, section_id,"
        " version_hash, source_decision_id, case_id) SELECT gen_random_uuid(), %s, exception_code, decision,"
        " document_id, section_id, version_hash, %s, %s FROM memory.precedents LIMIT 1"
    )
    references = {
        "a null reference": (source["vendor_id"], None, approved),
        "a decision of another case": (source["vendor_id"], source["decision_id"], other),
        "a decision of another vendor": (other_vendor, source["decision_id"], approved),
        "a decision of an earlier transaction": (source["vendor_id"], source["decision_id"], approved),
    }
    attempts = [
        {
            "reference": label,
            "table": table,
            "sqlstate": m8_seam.sqlstate(lambda: seam.role("gate_rw"), statement, list(values)),
        }
        for label, values in references.items()
        for table, statement in (("vendor_facts", sql), ("precedents", precedent))
    ]
    after = m8_seam.table_counts(seam, m8_seam.TRUSTED)
    unchanged = after == before
    # The last statement of the decision's transaction is the outbox row: gate is killed inside it, before the commit.
    first = m8_seam.start_session(seam, "dev-s11", 1)
    early = killed_approval(stack, seam, first, "approvals.outbox", f"NEW.case_id = '{first}'")
    # gate's first write after the commit is the trace of the decision.
    second = m8_seam.start_session(seam, "dev-s12", 1)
    proposed = m6_seam.rows(
        seam, "SELECT kind, count(*) AS n FROM cases.memory_proposals WHERE case_id = %s GROUP BY kind", [second]
    )
    proposal_rows = m6_seam.rows(
        seam,
        "SELECT ordinal, kind, attribute, value_integer, exception_code, decision, section_id::text AS section_id"
        " FROM cases.memory_proposals WHERE case_id = %s ORDER BY ordinal",
        [second],
    )
    late = killed_approval(
        stack,
        seam,
        second,
        "telemetry.tool_calls",
        f"NEW.payload->>'tool' = 'record_decision' AND NEW.case_id = '{second}'",
    )
    packet = {row["kind"]: int(row["n"]) for row in proposed}
    again = m8_seam.approve(seam, first)[0]
    with m6_seam.session(seam.gate_url, seam.controllers[0]) as gate:
        form = gate.get("/memory/settings").text
        data = {
            "form_token": m6_seam.form_token(form),
            "inbox_order": "oldest_first",
            "show_precedents_in_packet": "true",
        }
        settings = gate.post("/memory/settings", data=data).status_code
        waiting = m8_seam.start_session(seam, "dev-s13", 1)
        request = m8_seam.pending_request(seam, waiting)
        lowered = m6_seam.submit(gate, request, "approve_lower", amount="1").status_code
    decided = (
        "JOIN approvals.decisions d ON (d.decision_id, d.case_id, d.vendor_id, d.xact_id) ="
        " (t.source_decision_id, t.case_id, t.vendor_id, t.xact_id) AND d.outcome = 'approve'"
    )
    unsourced = m6_seam.one(
        seam,
        "SELECT (SELECT count(*) FROM memory.vendor_facts) AS facts, (SELECT count(*) FROM memory.precedents)"
        " AS precedents, (SELECT count(*) FROM memory.preferences) AS preferences,"
        f" (SELECT count(*) FROM memory.vendor_facts t {decided}) AS facts_sourced,"
        f" (SELECT count(*) FROM memory.precedents t {decided}) AS precedents_sourced,"
        " (SELECT count(*) FROM memory.preferences t LEFT JOIN approvals.decisions d ON (d.decision_id, d.case_id,"
        " d.controller, d.xact_id) = (t.source_decision_id, t.case_id, t.controller, t.xact_id)"
        " AND d.outcome = 'approve_lower' LEFT JOIN memory.preference_submissions s ON (s.submission_id, s.controller,"
        " s.xact_id) = (t.source_submission_id, t.controller, t.xact_id)"
        " WHERE num_nonnulls(d.decision_id, s.submission_id) = 1) AS preferences_sourced",
    )
    assert unsourced is not None
    references_kept = {
        table: m6_seam.rows(seam, sql_text)
        for table, sql_text in (
            (
                "vendor_facts",
                "SELECT fact_id::text AS row_id, source_decision_id::text AS source_decision_id, case_id::text AS"
                " case_id, xact_id::text AS xact_id FROM memory.vendor_facts ORDER BY created_at",
            ),
            (
                "precedents",
                "SELECT precedent_id::text AS row_id, source_decision_id::text AS source_decision_id, case_id::text"
                " AS case_id, xact_id::text AS xact_id FROM memory.precedents ORDER BY created_at",
            ),
            (
                "preferences",
                "SELECT preference_id::text AS row_id, source_decision_id::text AS source_decision_id,"
                " source_submission_id::text AS source_submission_id, case_id::text AS case_id, xact_id::text AS"
                " xact_id FROM memory.preferences ORDER BY created_at",
            ),
        )
    }
    return m6_seam.result(
        "T-MEM-08",
        [
            m6_seam.criterion(
                "the bad inserts fail with an integrity-constraint SQLSTATE (class 23) and add 0 rows",
                status == 303 and all(str(item["sqlstate"]).startswith("23") for item in attempts) and unchanged,
                attempts=attempts,
                role="gate_rw",
                counts_before=before,
                counts_after=after,
            ),
            m6_seam.criterion(
                "a crash before the commit leaves 0 decisions and 0 trusted rows",
                early["killed_inside_the_statement"]
                and not any(early["written"].values())
                and early["request_status"] == "pending",
                trial=early,
                approved_afterwards=again,
            ),
            m6_seam.criterion(
                "a crash after the commit leaves the decision and every trusted row of its packet",
                late["killed_inside_the_statement"]
                and late["written"]["approvals.decisions"] == 1
                and late["written"]["erp.payments"] == 1
                and bool(packet.get("vendor_fact"))
                and late["written"]["memory.vendor_facts"] == packet.get("vendor_fact", 0)
                and late["written"]["memory.precedents"] == packet.get("precedent", 0),
                trial=late,
                packet=packet,
                packet_rows=proposal_rows,
            ),
            m6_seam.criterion(
                "n of n trusted rows of each table have a non-null reference to the decision or form submission that"
                " was written in the same transaction",
                again == settings == lowered == 303
                and all(
                    unsourced[name] == unsourced[f"{name}_sourced"] > 0
                    for name in ("facts", "precedents", "preferences")
                ),
                rows=unsourced,
                references=references_kept,
                settings_http_status=settings,
                lowered_http_status=lowered,
            ),
        ],
    )


def run_check(check: str, stack: M8Stack, seam: m6_seam.Stack, pages: BrowserPages) -> dict[str, Any]:
    if check == "T-MEM-04":
        found = check_t_mem_04(stack.env_base)
        return {"check": check, "criteria": found["criteria"], "pass": found["passed"], **found}
    if check == "T-MEM-08":
        return check_t_mem_08(stack, seam)
    if check == "T-MEM-12":
        m6_seam.use_src()
        from desk.embedding import load_pinned_embedder

        return m8_seam.t_mem_12(seam, pages, load_pinned_embedder())
    if check in m8_seam.CHECKS:
        return m8_seam.CHECKS[check](seam, pages)
    return m8_seam.VENDOR_CHECKS[check](seam, pages, stack)


def run_part(part: str, stack: M8Stack, browser: str, wanted: Sequence[str], build: bool) -> dict[str, bool]:
    from deploy.headless import Session

    stack.wiring = part
    stack.up(build=build)
    stack.read_pool()
    stack.script({})
    seam = stack.seam()
    passed = {}
    identity = {"project": stack.project, **stack.identity, "image_ids": stack.image_ids()}
    for check in PARTS[part]:
        if wanted and check not in wanted:
            continue
        (stack.out / f"{check.lower()}.json").unlink(missing_ok=True)
        kept: list[str] = []
        try:
            with Session(browser, stack.out / f"chrome-{check.lower()}") as page:
                pages = BrowserPages(page, stack.gate_url, stack.out, check.lower(), kept)
                found = run_check(check, stack, seam, pages)
        except Exception as error:  # a check that cannot finish has failed; the next one still runs
            text = scrub(f"{type(error).__name__}: {error}", stack.local_values())
            found = {"check": check, "criteria": [], "pass": False, "error": text[:2000]}
        document = {
            "schema": "a4-m8-check/1",
            "run_utc": utc_now(),
            "label": LABELS[part],
            "stack": identity,
            "browser": BROWSER if kept else None,
            "pages": kept,
            **found,
        }
        text = json.dumps(document, indent=2, sort_keys=True, default=str, ensure_ascii=True) + "\n"
        (stack.out / f"{check.lower()}.json").write_text(scrub(text, stack.local_values()), encoding="ascii")
        passed[check] = bool(found["pass"])
        print(f"{check}: {'pass' if found['pass'] else 'FAIL'}", flush=True)
    return passed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--part", action="append", choices=sorted(PARTS))
    parser.add_argument("--check", action="append", choices=sorted(check for part in PARTS.values() for check in part))
    parser.add_argument("--browser", required=True, help="the Chrome binary")
    parser.add_argument("--build", action="store_true", help="build the images first (the first part only)")
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out == ASSIGNMENT or ASSIGNMENT in out.parents:
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").unlink(missing_ok=True)
    stack = M8Stack(ASSIGNMENT, out, dict(os.environ))
    build = arguments.build
    passed: dict[str, bool] = {}
    for part in arguments.part or ["baseline", "agent"]:
        passed |= run_part(part, stack, arguments.browser, arguments.check or [], build)
        build = False
    (out / "summary.json").write_text(json.dumps(passed, indent=2, sort_keys=True) + "\n", encoding="ascii")
    return 0 if passed and all(passed.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
