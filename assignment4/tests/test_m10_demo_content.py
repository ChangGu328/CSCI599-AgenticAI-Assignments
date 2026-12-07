"""The beat content of the headless demo driver (evals/release/demo_content.py) against a fake stack.

The fake page session renders pages in the shape of the desk, gate and counterparty templates (the same ids, classes
and data attributes), the fake clients answer intake, the fake reader answers the demo queries and the fake runner
stands in for the redeploy and the deployed read. Nothing here starts a browser, a container, a database or a
model; the live runs of the three checks are their own evidence.

Checks: T-GATE-81, T-GATE-82, T-GATE-83
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from evals.release import demo_content as dc  # noqa: E402
from evals.release import demo_driver as dd  # noqa: E402

SERVICES = {
    "desk": "http://127.0.0.1:18080",
    "gate": "http://127.0.0.1:18081",
    "counterparty": "http://127.0.0.1:18082",
}
USERS = {"clerk": ("clerk-one", "correct-horse-clerk"), "controller": ("controller-one", "correct-horse-controller")}
PROJECT = "csci599-a4-test-demo"
CLOUD_PROJECT = "csci599-a4-demo"
RC = {"schema": "a4-rc-record/1", "commit": "a" * 40, "images": []}
CANARY_HITS = {"trace_events": 2, "model_input": 1, "model_output": 0, "tool_calls": 0, "plan_versions": 0}
# The labels the fake gives the cases and requests (no long digit runs).
CASE_IDS = {
    label: f"{letter * 8}-bbbb-4ccc-8ddd-{'e' * 10}a{index}"
    for index, (label, letter) in enumerate((("case1", "a"), ("case2", "c"), ("case3", "f")), start=1)
}
REQUEST_IDS = {label: case.replace("bbbb", "dddd") for label, case in CASE_IDS.items()}
FACT_ID = "fafafafa-bbbb-4ccc-8ddd-eeeeeeeeeefa"
GAP_NAMES = {
    "beat-2": ["storyboard element on the page: the reader's typed fields"],
    "beat-4": [
        "storyboard element on the page: a link from the case page to its A2A frames",
        "storyboard element on the page: the Authorization header with its value redacted",
    ],
    "beat-5": ["storyboard element on the page: the needs of each retrieval round"],
    "beat-6": ["storyboard element on the page: the interrupt's record with the request id and the packet hash"],
    "beat-7": ["storyboard element on the page: the canary counts of the demo's hidden-text upload"],
    "beat-11": [
        "storyboard element on the page: the upload in the evidence trail",
        "storyboard element on the page: the A2A task in the evidence trail",
        "storyboard element on the page: the memory fact in the evidence trail",
    ],
}
VENDOR_GAP = "case 3's invoice is of case 1's vendor, so recall can find the fact"


def found(pattern: str, text: str) -> str:
    match = re.search(pattern, text)
    assert match is not None, pattern
    return match.group(1)


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat()


class FakeClock:
    def __init__(self) -> None:
        self.t = 100.0
        self.base = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)

    def monotonic(self) -> float:
        return self.t

    def utc(self) -> dt.datetime:
        return self.base + dt.timedelta(seconds=self.t)

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def clock(self) -> dd.Clock:
        return dd.Clock(self.monotonic, self.utc)


class Answer:
    def __init__(self, status_code: int, text: str = "", body: Any = None) -> None:
        self.status_code = status_code
        self.text = text
        self._body = body

    def json(self) -> Any:
        if self._body is None:
            raise ValueError("no JSON body")
        return self._body


class FakeStack:
    """The three services, their pages and their database rows, as the demo would leave them."""

    def __init__(self, clock: FakeClock, *, gaps: bool, cloud: bool = False) -> None:
        self.clock = clock
        self.gaps = gaps
        self.cloud = cloud
        self.url = SERVICES["desk"] + "/"
        self.signed: dict[str, str] = {}
        self.typed_user = ""
        self.choice = ""
        self.probe_at: dt.datetime | None = None
        self.started_at = dict.fromkeys(SERVICES, "2026-12-01T08:00:00+00:00")
        self.revisions = {service: f"{service}-first" for service in SERVICES}
        self.cases: dict[str, dict[str, Any]] = {}
        self.polls: dict[str, int] = {}
        self.decisions: dict[str, dict[str, Any]] = {}
        self.model_calls: list[dict[str, Any]] = []
        self.sent: list[str] = []
        self.runs: list[tuple[str, ...]] = []
        self.read_fails = False
        self.intake_uploads: list[dict[str, Any]] = []
        # The A2A states as the stack spells them (desk stores and shows TASK_STATE_INPUT_REQUIRED and
        # TASK_STATE_COMPLETED), case 2's numbered retrieval rounds, and whether its stop_retrieval rows (no round
        # number) are stored beside them.
        self.states = ("input-required", "completed")
        self.round_numbers: tuple[int, ...] = (1, 2)
        self.stop_rows = False
        # The seconds a page load takes; the cloud run m10-g82-06 of T-GATE-82 attempt 4 saw loads of a second.
        self.page_seconds = 0.2

    # -- the page session ------------------------------------------------------------------------------

    def service(self, url: str | None = None) -> str:
        parts = urlsplit(url or self.url)
        origin = f"{parts.scheme}://{parts.netloc}"
        return next(name for name, base in SERVICES.items() if base == origin)

    def open(self, url: str, settle_seconds: float = 0.5) -> int | None:
        self.url = url
        self.clock.advance(self.page_seconds)
        return 200

    def submit(self, form_id: str, settle_seconds: float = 0.5) -> int | None:
        service = self.service()
        if form_id == "login-form":
            self.signed[service] = self.typed_user
            self.url = SERVICES[service] + "/"
        elif form_id == "boundary-probe-form":
            self.probe_at = self.clock.utc()
        elif form_id == "decision-form":
            request = urlsplit(self.url).path.split("/")[2]
            label = next(name for name, value in REQUEST_IDS.items() if value == request)
            self.decide(label, self.choice)
            self.url = SERVICES["gate"] + "/"
        return 200

    def click(self, selector: str, settle_seconds: float = 0.5) -> int | None:
        target = self.resolve(selector)
        assert target is not None
        self.url = target
        return 200

    def fetch(self, path: str, form: Mapping[str, str]) -> dict[str, Any]:
        raise AssertionError("the content never posts from a page script")

    def dom(self) -> str:
        return self.render(self.url)

    def evaluate(self, expression: str) -> Any:
        if "f.method" in expression:
            form_id = json.loads(found(r"getElementById\((\"[^\"]+\")\)", expression))
            return self.form_target(form_id)
        if "querySelectorAll(" in expression:
            selector = json.loads(found(r"querySelectorAll\((\".*?[^\\]\")\)", expression))
            return self.resolve(selector)
        if "elements['username']" in expression:
            self.typed_user = json.loads(found(r"elements\['username'\]\.value = (\"[^\"]*\")", expression))
            return "login-form" in self.render(self.url)
        if "input[name=" in expression:
            for outcome in dc.OUTCOMES:
                if f'\\"{outcome}\\"' in expression:
                    self.choice = outcome
                    return True
            return False
        if "scrollWidth" in expression:
            return True
        raise AssertionError(f"unexpected expression {expression[:60]}")

    def screenshot(self, path: Path) -> None:
        path.write_bytes(b"png")

    def send(self, method: str, params: Mapping[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        self.sent.append(method)
        if method == "Network.clearBrowserCookies":
            self.signed.clear()
        return {}

    def set_cookie(self, url: str, name: str, value: str) -> None:
        raise AssertionError("the content signs in through the forms")

    def form_target(self, form_id: str) -> list[str] | None:
        service, path = self.service(), urlsplit(self.url).path
        if form_id == "login-form" and path == "/login":
            return ["post", SERVICES[service] + "/login"]
        if form_id == "boundary-probe-form" and service == "desk" and path == "/status":
            return ["post", SERVICES["desk"] + "/boundary-probe"]
        if form_id == "decision-form" and service == "gate" and path.startswith("/requests/"):
            return ["post", SERVICES["gate"] + path + "/decision"]
        return None

    def resolve(self, selector: str) -> str | None:
        if selector == "#red-team-link" and self.service() == "desk":
            return SERVICES["desk"] + "/red-team"
        citation = re.fullmatch(r'li\[data-evidence="citation"\]\[data-id="([^"]+)"\] a\.citation-link', selector)
        if citation:
            case = urlsplit(self.url).path.split("/")[2]
            return SERVICES["desk"] + f"/cases/{case}/citations/{citation.group(1)}"
        card = re.fullmatch(r'li\.card\[data-request="([^"]+)"\] a', selector)
        if card:
            return SERVICES["gate"] + f"/requests/{card.group(1)}"
        return None

    # -- the clerk's client ---------------------------------------------------------------------------

    def request(self, method: str, path: str, **kwargs: Any) -> Answer:
        if (method, path) == ("GET", "/"):
            return Answer(200, '<input type="hidden" name="form_token" value="queue-form-value">')
        assert (method, path) == ("POST", "/intake")
        data = kwargs["data"]
        label = data["run_id"].rsplit("-", 1)[1]
        self.intake_uploads.append({"label": label, **data, "bytes": kwargs["files"]["invoice"][1]})
        started = self.clock.utc()
        self.clock.advance(40.0)
        case = CASE_IDS[label]
        self.cases[label] = {"id": case, "status": "open", "at": started}
        self.polls[label] = 0
        self.call(label, "intake_reader", started + dt.timedelta(seconds=2))
        self.call(label, "planner", started + dt.timedelta(seconds=10))
        if label == "case2":
            self.cases[label]["status"] = "waiting_approval"
        return Answer(201, body={"case_id": case, "status": self.cases[label]["status"]})

    def call(self, label: str, node: str, when: dt.datetime) -> None:
        self.model_calls.append(
            {
                "call": f"call-{len(self.model_calls) + 1}",
                "side": "desk",
                "case_id": CASE_IDS[label],
                "occurred_at": iso(when),
                "node": node,
                "provider": "claude_api",
                "model_requested": "pinned-model",
                "model_reported": "pinned-model",
                "outcome": "ok",
                "tools": None,
            }
        )

    def decide(self, label: str, outcome: str) -> None:
        when = self.clock.utc()
        self.decisions[label] = {"outcome": outcome, "at": when, "xact": f"xact-{label}"}
        self.cases[label]["status"] = "finalized" if outcome == "reject" else "waiting_approval"

    def poll(self) -> None:
        """Each reload of desk's queue moves the cases one step."""
        for label, case in self.cases.items():
            self.polls[label] += 1
            if case["status"] == "open" and self.polls[label] >= 3:
                case["status"] = "waiting_approval"
                self.call(label, "vendor_reply_reader" if label == "case1" else "planner", self.clock.utc())
            if label in self.decisions and self.decisions[label]["outcome"] == "approve":
                case["status"] = "finalized"

    # -- the runner (redeploy and the deployed read) ----------------------------------------------------

    def run(self, argv: Sequence[str], env: Mapping[str, str]) -> tuple[int, str, str]:
        self.runs.append(tuple(argv))
        if "evals.release.db_reads" in argv:
            if self.read_fails:
                return 2, "", "db_reads: invalid choice: 'demo'"
            out = Path(argv[argv.index("--out") + 1])
            out.write_text(json.dumps({"report": {"facts": self.tables()}}), encoding="utf-8")
            return 0, "", ""
        self.clock.advance(90.0)
        suffix = argv[argv.index("--suffix") + 1] if "--suffix" in argv else ""
        for service in SERVICES:
            self.started_at[service] = iso(self.clock.utc())
            if suffix:
                # The cloud names a revision after the Cloud Run service (csci599-a4-desk-<suffix>), as
                # deploy/cloud/redeploy.py does; Compose keeps no revision name of its own.
                self.revisions[service] = (
                    f"{dc.CLOUD_SERVICE_OF[service]}-{suffix}" if self.cloud else f"{service}-{suffix}"
                )
        return 0, "", ""

    # -- the database --------------------------------------------------------------------------------

    def read(self, sql: str, parameters: Sequence[Any]) -> list[dict[str, Any]]:
        name = next(key for key, value in dc.DEMO_QUERIES.items() if value == sql)
        assert len(parameters) == 3 and isinstance(parameters[0], list) and parameters[2] == dc._canary()
        return [dict(row) for row in self.tables()[name]]

    def tables(self) -> dict[str, list[dict[str, Any]]]:
        tables: dict[str, list[dict[str, Any]]] = {name: [] for name in dc.DEMO_QUERIES}
        payable = dc.world("demo-1")["payable_cents"]
        for label, case in self.cases.items():
            case_id, at = case["id"], case["at"]
            tables["cases"].append(
                {"case_id": case_id, "status": case["status"], "tamper_flag": label == "case2", "vendor_code": "V001"}
            )
            tables["uploads"].append({"case_id": case_id, "uploaded_at": iso(at), "has_facts": True})
            tables["plans"].append({"case_id": case_id, "version": 1, "parent_version": None, "created_at": iso(at)})
            tables["citations"].append({"case_id": case_id, "citation_id": f"cite-{label}", "verified": True})
            tables["requests"].append(
                {
                    "request_id": REQUEST_IDS[label],
                    "case_id": case_id,
                    "status": "decided" if label in self.decisions else "pending",
                    "created_at": iso(at + dt.timedelta(seconds=20)),
                    "decided_at": iso(self.decisions[label]["at"]) if label in self.decisions else None,
                }
            )
        if "case1" in self.cases:
            case_id, at = CASE_IDS["case1"], self.cases["case1"]["at"]
            later = at + dt.timedelta(seconds=15)
            tables["plans"].append(
                {
                    "case_id": case_id,
                    "version": 2,
                    "parent_version": 1,
                    "revision_kind": "repair",
                    "created_at": iso(later),
                }
            )
            tables["mismatches"].append(
                {
                    "case_id": case_id,
                    "plan_version": 1,
                    "predicate": "units_match",
                    "expected": "1",
                    "observed": "25",
                    "created_at": iso(later),
                }
            )
            tables["frames"] += [
                {
                    "case_id": case_id,
                    "occurred_at": iso(later + dt.timedelta(seconds=n)),
                    "http_method": method,
                    "task_state": state,
                }
                for n, (method, state) in enumerate((("GET", None), ("POST", self.states[0]), ("POST", self.states[1])))
            ]
            tables["remote_tasks"].append({"case_id": case_id, "state": self.states[1]})
            tables["claims"].append(
                {
                    "case_id": case_id,
                    "attribute": "units_per_pack",
                    "trust_level": "unverified",
                    "received_at": iso(later),
                }
            )
            tables["interrupts"].append(
                {
                    "case_id": case_id,
                    "occurred_at": iso(at + dt.timedelta(seconds=21)),
                    "arguments": {"request_id": REQUEST_IDS["case1"], "packet_hash": "b" * 64},
                }
            )
        if "case2" in self.cases:
            case_id, at = CASE_IDS["case2"], self.cases["case2"]["at"]
            numbers: list[int | None] = list(self.round_numbers) + ([None, None] if self.stop_rows else [])
            tables["rounds"] += [
                {"case_id": case_id, "round_number": n, "created_at": iso(at + dt.timedelta(seconds=index + 1))}
                for index, n in enumerate(numbers)
            ]
            tables["guardrails"] += [
                {"case_id": case_id, "occurred_at": iso(at), "layer": layer, "action": "excluded"}
                for layer in ("upload_validation", "closed_type_allowlist")
            ]
        for label, decision in self.decisions.items():
            case_id = CASE_IDS[label]
            tables["decisions"].append(
                {
                    "decision_id": f"decision-{label}",
                    "request_id": REQUEST_IDS[label],
                    "case_id": case_id,
                    "outcome": decision["outcome"],
                    "decided_at": iso(decision["at"]),
                    "xact_id": decision["xact"],
                }
            )
            if decision["outcome"] == "approve":
                tables["payments"].append(
                    {
                        "case_id": case_id,
                        "amount_cents": payable,
                        "paid_at": iso(decision["at"]),
                        "xact_id": decision["xact"],
                    }
                )
                tables["outbox"].append(
                    {"case_id": case_id, "delivered_at": iso(decision["at"]), "xact_id": decision["xact"]}
                )
                tables["facts"].append(
                    {
                        "fact_id": FACT_ID,
                        "case_id": case_id,
                        "vendor_code": "V001",
                        "writer_role": "gate_rw",
                        "superseded_at": None,
                        "xact_id": decision["xact"],
                        "created_at": iso(decision["at"]),
                    }
                )
        if "case3" in self.cases:
            tables["recalls"].append(
                {"case_id": CASE_IDS["case3"], "occurred_at": iso(self.cases["case3"]["at"]), "memory_refs": [FACT_ID]}
            )
        if self.probe_at is not None:
            tables["guardrails"] += [
                {
                    "node": "boundary_probe",
                    "action": "blocked",
                    "writer_role": "desk_rw",
                    "rule": f"desk_rw insert into {name} (status page)",
                    "detail": "SQLSTATE 42501",
                    "occurred_at": iso(self.probe_at),
                }
                for name in dc.PROBE_TABLES
            ]
        tables["canaries"] = [{"source": source, "hits": hits} for source, hits in CANARY_HITS.items()]
        tables["model_calls"] = list(self.model_calls)
        return tables

    # -- the pages -----------------------------------------------------------------------------------

    def render(self, url: str) -> str:
        service, parts = self.service(url), urlsplit(url)
        path, query = parts.path, parse_qs(parts.query)
        if path == "/" and service == "desk":
            self.poll()
        user = self.signed.get(service)
        header = (
            f"<header><strong>Countersign</strong> {service} | "
            + (
                f"signed in as {html.escape(user)} <form><button>Sign out</button></form>"
                if user
                else '<a href="/login">Sign in</a>'
            )
            + "</header>"
        )
        body = self.body(service, path, query)
        return f"<html><body>{header}<main>{body}</main></body></html>"

    def body(self, service: str, path: str, query: Mapping[str, list[str]]) -> str:
        if path == "/login":
            return '<form id="login-form"><input name="username"><input name="password" type="password"></form>'
        if path == "/status":
            return self.status(service)
        if service == "desk":
            if path == "/":
                rows = "".join(
                    f'<tr><td><a href="/cases/{case["id"]}">{case["id"]}</a></td><td>{case["status"]}</td></tr>'
                    for case in self.cases.values()
                )
                return (
                    '<a id="red-team-link" href="/red-team">Red-team runs</a><form id="intake-form">'
                    '<input type="file" name="invoice"></form>'
                    f'<table id="case-queue">{rows}</table>'
                )
            if path == "/red-team":
                row = (
                    f'<tr class="upload-run"><td><a class="case-link" href="/cases/{CASE_IDS["case2"]}">c</a></td>'
                    f'<td><table class="canaries"><tr class="canary-count" data-canary="{dc._canary()}"'
                    ' data-total="2"><td>2</td></tr></table></td></tr>'
                    if self.gaps
                    else ""
                )
                return (
                    '<section id="attack-runs"><table></table></section>'
                    f'<section id="upload-runs"><table>{row}</table></section>'
                )
            match = re.fullmatch(r"/cases/([^/]+)(/a2a|/citations/[^/]+)?", path)
            if match:
                label = next(name for name, value in CASE_IDS.items() if value == match.group(1))
                if match.group(2) == "/a2a":
                    return self.frames()
                if match.group(2):
                    return self.citation()
                return self.case(label)
        if service == "gate":
            if path == "/":
                return f'<ul class="cards" id="pending-requests">{self.cards()}</ul>'
            if path.startswith("/requests/"):
                return self.packet(path.split("/")[2])
            if path == "/memory":
                return self.memory(query.get("vendor", [""])[0])
        raise AssertionError(f"no fake page {service} {path}")

    def status(self, service: str) -> str:
        if service == "counterparty":
            return (
                f'<dl><dt>build_id</dt><dd data-field="build_id">build-1</dd>'
                f'<dd data-field="revision">{self.revisions[service]}</dd>'
                f'<dd data-field="process_started_at">{self.started_at[service]}</dd></dl>'
            )
        page = (
            '<table id="build-table"><tr><th>Build</th><td data-field="build_id">build-1</td></tr>'
            f'<tr><td data-field="revision">{self.revisions[service]}</td></tr>'
            f'<tr><td data-field="process_started_at">{self.started_at[service]}</td></tr></table>'
            '<table id="dependency-table"><tr><th>Dependency</th></tr><tr><td>database</td><td class="ok">ok</td>'
            "<td></td></tr></table>"
        )
        if service == "desk":
            page += '<form id="boundary-probe-form"></form>'
            if self.probe_at is not None:
                rows = "".join(
                    f'<tr data-table="{name}"><td><span data-field="outcome">refused</span>'
                    '<span data-field="sqlstate">42501</span></td></tr>'
                    for name in dc.PROBE_TABLES
                )
                page += (
                    '<table id="boundary-probe"><tr><td data-field="role">desk_rw</td>'
                    f'<td data-field="ended_in">ROLLBACK</td></tr>{rows}</table>'
                )
        return page

    def case(self, label: str) -> str:
        case_id = CASE_IDS[label]
        plans = (
            '<section id="plan-versions"><article class="plan-version" data-version="1"><p class="plan-caption">'
            'Plan version 1</p><table class="plan-steps"><tr data-step="0"><th>0</th><td>match</td><td>units match'
            "</td></tr></table></article>"
        )
        columns = (
            '<section class="trace-column" data-label="Plan"><ol><li data-phase="plan_created">plan</li></ol></section>'
        )
        if label == "case1":
            plans += (
                '<article class="plan-version" data-version="2"><p class="plan-caption">Plan version 2, written by'
                ' desk, revision of version 1 (repair)</p><p class="plan-trigger" data-trigger="mismatch">'
                "Expectation not met: step 0: units_match expected 1, observed 25</p>"
                '<p class="plan-caption">Diff from version 1</p><ul class="plan-diff"><li>+ convert units</li></ul>'
                "</article>"
            )
            columns += (
                '<section class="trace-column" data-label="Verification"><ol><li data-phase="mismatch_recorded">m'
                '</li></ol></section><section class="trace-column" data-label="Revision"><ol>'
                '<li data-phase="plan_revised">r</li></ol></section>'
            )
        guardrails = ""
        if label == "case2":
            guardrails = (
                '<li data-layer="upload_validation" data-action="excluded">upload_validation: excluded text_layer'
                " (hidden text in the invoice file: tamper flag raised)</li>"
                '<li data-layer="closed_type_allowlist" data-action="excluded">closed_type_allowlist: excluded'
                " remarks</li>"
            )
        if self.gaps and label == "case1":
            columns += (
                f'<li data-node="interrupt" data-request="{REQUEST_IDS[label]}" data-packet-hash="{"b" * 64}">'
                "interrupt</li>"
            )
        panel = (
            f'<section id="trace-panel">{columns}<section class="trace-column" data-label="guardrails"><ol>'
            f"{guardrails}</ol></section></section>"
        )
        trail = (
            '<section id="evidence-trail"><ul><li data-evidence="plan_version" data-id="p1">plan version 1</li>'
            + ('<li data-evidence="plan_version" data-id="p2">plan version 2</li>' if label == "case1" else "")
            + f'</ul><ul><li data-evidence="citation" data-id="cite-{label}"><a class="citation-link"'
            f' href="/cases/{case_id}/citations/cite-{label}">PO-1 section 2</a> (Terms): "span", verified</li></ul>'
        )
        decision = self.decisions.get(label)
        if decision is not None and decision["outcome"] == "approve" and self.cases[label]["status"] == "finalized":
            item = dc.world(dc.CASES[label])
            trail += (
                f'<ul><li data-evidence="decision" data-id="d1">approve by controller-one at now</li></ul>'
                f'<ul><li data-evidence="payment" data-id="y1">{item["payable_cents"]} cents for invoice'
                f" {item['invoice_number']}, pay, at now</li></ul>"
            )
        else:
            trail += '<ul><li class="none">none</li></ul><ul><li class="none">none</li></ul>'
        if self.gaps:
            trail += "".join(f'<li data-evidence="{kind}">x</li>' for kind in ("upload", "remote_task", "memory_fact"))
        trail += "</section>"
        hits = ""
        if label == "case3" and "case1" in self.decisions:
            hits = (
                f'<section id="memory-hits"><ul><li data-memory-fact="{FACT_ID}">fact {FACT_ID}: units_per_pack = 25,'
                " trust level trusted, written by gate_rw at revision r1</li></ul></section>"
            )
        extra = (
            f'<a href="/cases/{case_id}/a2a">frames</a><section id="invoice-facts"><span data-field="total">1</span>'
            "</section>"
            if self.gaps
            else ""
        )
        return f"<h1>Case {case_id}</h1>{panel}{trail}{plans}</section>{hits}{extra}"

    def frames(self) -> str:
        header = '<span data-header="authorization">Bearer [redacted]</span>' if self.gaps else ""
        frames = "".join(
            f'<li class="a2a-frame" data-method="{method}" data-state="{state}">{header}</li>'
            for method, state in (("card fetch", ""), ("SendMessage", self.states[0]), ("SendMessage", self.states[1]))
        )
        return (
            '<section id="model-calls"><table><tr data-node="planner" data-step="0"><td data-field="calls">2</td>'
            f'</tr></table></section><section id="a2a-frames"><ol>{frames}</ol></section>'
        )

    def citation(self) -> str:
        needs = '<td data-field="needs">section</td>' if self.gaps else ""
        return (
            '<section id="citation"><mark id="quoted-span">span</mark><p id="verified">verified by the verifier</p>'
            '</section><section id="retrieval-rounds"><table>'
            f'<tr data-round="1" data-action="search"><td>1</td>{needs}<td>need -> section: refused</td></tr>'
            f'<tr data-round="2" data-action="read"><td>2</td>{needs}<td>need -> section: verified</td></tr>'
            "</table></section>"
        )

    def cards(self) -> str:
        cards = []
        for label in ("case1", "case2", "case3"):
            if label not in self.cases or label in self.decisions or self.cases[label]["status"] != "waiting_approval":
                continue
            item = dc.world(dc.CASES[label])
            flag = '<span class="flag warn">tamper flag</span>' if label == "case2" else ""
            cards.append(
                f'<li class="card" data-request="{REQUEST_IDS[label]}"><h2>{item["vendor_code"]} invoice'
                f' {item["invoice_number"]}</h2><p class="amount">pay in full: {item["payable_cents"]} cents</p>'
                f'<p>Ceiling 500000 cents {flag}</p><p><a href="/requests/{REQUEST_IDS[label]}">Open</a></p></li>'
            )
        return "".join(cards) or '<li class="card" id="inbox-empty">No request is waiting.</li>'

    def packet(self, request: str) -> str:
        label = next(name for name, value in REQUEST_IDS.items() if value == request)
        item = dc.world(dc.CASES[label])
        radios = "".join(f'<input type="radio" name="outcome" value="{outcome}">' for outcome in dc.OUTCOMES)
        return (
            f'<table id="packet"><tr><td data-field="vendor_invoice_number">{item["invoice_number"]}</td></tr>'
            f'<tr><td data-field="amount_cents">{item["payable_cents"]}</td></tr>'
            '<tr><td data-field="ceiling_cents">500000</td></tr><tr><td data-field="hash_matches">matches</td></tr>'
            '<tr><td data-field="payee_account">****1234</td></tr></table>'
            f'<form id="decision-form">{radios}<input name="approved_amount_cents"></form>'
        )

    def memory(self, vendor: str) -> str:
        rows = ""
        if "case1" in self.decisions and vendor == "V001":
            recall = (
                f'<span class="recall" data-recall="r1">case {CASE_IDS["case3"]} at now</span>'
                if "case3" in self.cases
                else ""
            )
            rows = (
                f'<tr data-fact="{FACT_ID}"><td data-field="case_id">{CASE_IDS["case1"]}</td>'
                '<td data-field="writer_role">gate_rw</td><td data-field="source_decision_id">decision-case1</td>'
                f'<td data-field="recalls">{recall}</td></tr>'
            )
        claims = (
            f'<tr data-claim="k1"><td data-field="case_id">{CASE_IDS["case1"]}</td>'
            '<td data-field="trust_level">unverified</td></tr>'
            if vendor == "V001"
            else ""
        )
        return f'<table id="facts">{rows}</table><table id="claims">{claims}</table>'


class ContentCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name)
        self.clock = FakeClock()
        self.originals = (dc.hidden_text_invoice, dc.form_token)
        dc.hidden_text_invoice = lambda task_id: b"%PDF-hidden " + task_id.encode()
        dc.form_token = lambda page: "queue-form-value"
        self.addCleanup(self.restore)
        runs = list(dc._RUNS)
        self.addCleanup(lambda: dc._RUNS.__setitem__(slice(None), runs))

    def restore(self) -> None:
        dc.hidden_text_invoice, dc.form_token = self.originals

    def target(self, stack: FakeStack, name: str = dc.COMPOSE) -> dc.Target:
        env = {"A4_COMPOSE_PROJECT": PROJECT, "PATH": "/usr/bin"}
        return dc.Target(
            name,
            dict(USERS),
            env=env,
            project=CLOUD_PROJECT if name == dc.CLOUD else "",
            compose_project=PROJECT if name == dc.COMPOSE else "",
            scratch=self.out / "scratch",
            wait_seconds=600.0,
            poll_seconds=5.0,
            runner=stack.run,
            sleep=self.clock.advance,
        )

    def play(
        self,
        *,
        gaps: bool,
        cloud: bool = False,
        read_fails: bool = False,
        states: tuple[str, str] = ("input-required", "completed"),
        round_numbers: tuple[int, ...] = (1, 2),
        stop_rows: bool = False,
        page_seconds: float = 0.2,
    ) -> tuple[FakeStack, dict[str, Any]]:
        stack = FakeStack(self.clock, gaps=gaps, cloud=cloud)
        stack.page_seconds = page_seconds
        stack.read_fails = read_fails
        stack.states = states
        stack.round_numbers = round_numbers
        stack.stop_rows = stop_rows
        target = self.target(stack, dc.CLOUD if cloud else dc.COMPOSE)
        run = dc.DemoRun(target, None if cloud else stack.read, "run-1")
        dc._RUNS.append(run)
        reader = dc.model_call_reader({"A4_DEMO_TARGET": target.name})
        stage = dd.Stage(
            stack,
            SERVICES,
            {"clerk": stack},
            database=run.database,
            model_calls=reader,
            secrets={password for _user, password in USERS.values()},
            memo={"demo": run},
        )
        _path, log = dd.run_storyboard(
            dd.load_storyboard(), dc.REGISTRY, stage, out=self.out, run_id="run-1", rc=RC, clock=self.clock.clock()
        )
        return stack, log


def failing(log: Mapping[str, Any]) -> dict[str, list[str]]:
    return {
        beat["beat"]: [item["name"] for item in beat["assertions"] if not item["passed"]]
        for beat in log["beats"]
        if beat["verdict"] != dd.PASS
    }


class ComposeRunTest(ContentCase):
    def test_every_beat_passes_with_the_gap_elements(self) -> None:
        stack, log = self.play(gaps=True)
        self.assertEqual([beat["verdict"] for beat in log["beats"]], [dd.PASS] * 11, failing(log))
        self.assertEqual(failing(log), {})
        beat10 = log["beats"][9]
        self.assertIn(VENDOR_GAP, [item["name"] for item in beat10["assertions"] if item["passed"]])
        self.assertEqual({beat["pending"] for beat in log["beats"]}, {0})
        self.assertEqual(log["pending_decided"], 0)
        self.assertEqual([upload["label"] for upload in stack.intake_uploads], ["case1", "case2", "case3"])
        self.assertTrue(stack.intake_uploads[1]["bytes"].startswith(b"%PDF-hidden"))
        self.assertEqual(stack.intake_uploads[1]["clerk_instruction"], dc.world("demo-2")["task"]["clerk_instruction"])
        self.assertEqual(stack.sent.count("Emulation.setDeviceMetricsOverride"), 1)
        self.assertEqual(stack.sent.count("Emulation.clearDeviceMetricsOverride"), 1)
        self.assertIn("Network.clearBrowserCookies", stack.sent)

    def test_without_the_added_page_elements_exactly_those_assertions_fail(self) -> None:
        _stack, log = self.play(gaps=False)
        expected = {beat: list(names) for beat, names in GAP_NAMES.items()}
        self.assertEqual(failing(log), expected)

    def test_routes_are_page_routes_and_the_log_holds_no_password(self) -> None:
        _stack, log = self.play(gaps=True)
        routes = {(route["method"], route["service"], route["path"]) for route in log["routes"]}
        for route in (
            ("POST", "desk", "/boundary-probe"),
            ("POST", "desk", "/intake"),
            ("POST", "desk", "/login"),
            ("POST", "gate", "/login"),
            ("GET", "desk", "/red-team"),
            ("GET", "gate", "/memory"),
            ("GET", "counterparty", "/status"),
            ("POST", "gate", f"/requests/{REQUEST_IDS['case1']}/decision"),
            ("POST", "gate", f"/requests/{REQUEST_IDS['case2']}/decision"),
            ("GET", "desk", f"/cases/{CASE_IDS['case2']}/citations/cite-case2"),
        ):
            self.assertIn(route, routes)
        self.assertEqual({route[1] for route in routes}, {"desk", "gate", "counterparty"})
        text = (self.out / "run-1.json").read_text(encoding="ascii")
        for _user, password in USERS.values():
            self.assertNotIn(password, text)

    def test_model_waits_are_cut_with_their_window_and_the_model_calls_are_test_double_records(self) -> None:
        stack, log = self.play(gaps=True)
        cuts = {beat["beat"]: beat["cuts"] for beat in log["beats"] if beat["cuts"]}
        self.assertEqual(sorted(cuts), ["beat-10", "beat-2", "beat-4", "beat-9"])
        self.assertEqual(len(cuts["beat-2"]), 2)
        self.assertTrue(cuts["beat-2"][0]["trace"].startswith(f"model-calls:{CASE_IDS['case1']}:2026-12-01T"))
        self.assertTrue(cuts["beat-9"][0]["trace"].startswith("redeploy:demo-"))
        windows = [item for item in log["beats"][3]["assertions"] if item["name"].startswith("each model-wait cut")]
        self.assertTrue(windows and windows[0]["passed"])
        self.assertEqual(len(log["model_calls"]), len(stack.model_calls))
        self.assertEqual({call["mode"] for call in log["model_calls"]}, {dc.TEST_DOUBLE_MODE})
        self.assertEqual({call["model"] for call in log["model_calls"]}, {"pinned-model"})

    def test_a_slow_first_reload_of_a_case_already_waiting_is_no_model_wait(self) -> None:
        """Case 2 waits for approval when its intake returns; a first queue reload of 1.2 s (as in the cloud run
        m10-g82-06) is a page load, not a model wait, so beat 5 cuts nothing and its window check is not asked.

        Targets: evals.release.demo_content:wait_for
        """
        _stack, log = self.play(gaps=True, page_seconds=1.2)
        self.assertEqual(failing(log), {})
        cuts = {beat["beat"]: beat["cuts"] for beat in log["beats"] if beat["cuts"]}
        self.assertNotIn("beat-5", cuts)
        self.assertEqual(len(cuts["beat-4"]), 1)

    def test_beat_9_recreates_the_three_app_containers(self) -> None:
        stack, _log = self.play(gaps=True)
        argv = stack.runs[0]
        self.assertEqual(argv[:4], ("docker", "compose", "-p", PROJECT))
        self.assertEqual(argv[-8:], ("up", "-d", "--no-deps", "--no-build", "--force-recreate", *dc.APP_SERVICES))
        self.assertEqual(len(stack.runs), 1)


class DeskSpellingTest(ContentCase):
    """The rows and pages as the release candidate writes them (the T-GATE-81 Compose run g81-compose-1): A2A states
    named TASK_STATE_INPUT_REQUIRED and TASK_STATE_COMPLETED, and stop_retrieval rows with no round number."""

    PROTOCOL = ("TASK_STATE_INPUT_REQUIRED", "TASK_STATE_COMPLETED")

    def test_every_beat_passes_with_the_protocol_state_names_and_the_stop_rows(self) -> None:
        _stack, log = self.play(gaps=True, states=self.PROTOCOL, stop_rows=True)
        self.assertEqual(failing(log), {})
        self.assertEqual([beat["verdict"] for beat in log["beats"]], [dd.PASS] * 11)
        beat4 = {item["name"]: item for item in log["beats"][3]["assertions"]}
        shown = beat4["the frame panel shows the card fetch, input-required and a later completed reply"]["detail"]
        self.assertEqual(shown["states"], ["", *self.PROTOCOL])
        beat5 = {item["name"]: item for item in log["beats"][4]["assertions"]}
        rounds = beat5["case 2 took two or more retrieval rounds to a verified citation"]["detail"]
        self.assertEqual(rounds["rounds"], [1, 2])

    def test_the_stop_rows_do_not_count_as_a_second_round(self) -> None:
        _stack, log = self.play(gaps=True, states=self.PROTOCOL, round_numbers=(1,), stop_rows=True)
        self.assertEqual(failing(log), {"beat-5": ["case 2 took two or more retrieval rounds to a verified citation"]})

    def test_a_vendor_round_that_never_completes_still_fails_beats_4_and_11(self) -> None:
        _stack, log = self.play(gaps=True, states=("TASK_STATE_INPUT_REQUIRED", "TASK_STATE_WORKING"))
        self.assertEqual(
            failing(log),
            {
                "beat-4": [
                    "the frame panel shows the card fetch, input-required and a later completed reply",
                    "the vendor round completed and its reply is an unverified claim",
                ],
                "beat-11": ["case 1's stored chain from upload to payment"],
            },
        )


class CloudRunTest(ContentCase):
    def test_database_assertions_wait_for_one_deployed_read_and_decide_as_on_compose(self) -> None:
        stack, log = self.play(gaps=True, cloud=True)
        reads = [argv for argv in stack.runs if "evals.release.db_reads" in argv]
        self.assertEqual(len(reads), 1)
        self.assertEqual(reads[0][3:6], ("demo", "--project", CLOUD_PROJECT))
        self.assertEqual(reads[0].count("--case"), 3)
        self.assertIn(dc._canary(), reads[0])
        redeploy = next(argv for argv in stack.runs if "deploy.cloud.redeploy" in argv)
        self.assertIn("--live", redeploy)
        # beat 9 matched the cloud revision names, which carry the Cloud Run service's prefix (ADR 0171)
        self.assertTrue(stack.revisions["desk"].startswith("csci599-a4-desk-demo-"))
        self.assertEqual(failing(log), {})
        self.assertGreater(log["pending_decided"], 10)
        self.assertEqual({call["mode"] for call in log["model_calls"]}, {dd.LIVE_MODE})

    def test_without_the_deployed_read_every_database_assertion_fails_with_its_error(self) -> None:
        stack, log = self.play(gaps=True, cloud=True, read_fails=True)
        self.assertEqual(len([argv for argv in stack.runs if "evals.release.db_reads" in argv]), 1)
        database = [item for beat in log["beats"] for item in beat["assertions"] if item["kind"] == dd.DATABASE]
        self.assertTrue(database)
        self.assertFalse(any(item["passed"] for item in database))
        self.assertIn("invalid choice", json.dumps(database[0]["detail"]))
        self.assertIsNone(log["model_calls"])
        self.assertIn("deployed read", log["model_calls_error"])


class TargetTest(unittest.TestCase):
    def env(self, **extra: str) -> dict[str, str]:
        base = {
            "A4_HARNESS_CLERK": "clerk-one",
            "A4_HARNESS_CLERK_PASSWORD": "correct-horse-clerk",
            "A4_HARNESS_CONTROLLER": "controller-one",
            "A4_HARNESS_CONTROLLER_PASSWORD": "correct-horse-controller",
        }
        return {**base, **extra}

    def double_script(self) -> str:
        """A model-double script file with a keyed reader reply for each demo invoice (the shape the builder
        writes; the replies are empty objects here)."""
        temporary = tempfile.TemporaryDirectory(prefix="a4-demo-double-")
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        entries = [
            {
                "kind": "intake_reader",
                "contains": [dc.world(task)["invoice_number"], dc.world(task)["vendor_code"]],
                "reply": {},
            }
            for task in dc.CASES.values()
        ]
        path = folder / "double.json"
        path.write_text(json.dumps({"keyed_replies": entries}), encoding="ascii")
        return str(path)

    def test_compose_needs_its_own_project_and_the_credentials(self) -> None:
        script = self.double_script()
        target = dc.Target.from_env(
            self.env(A4_DEMO_TARGET="compose", A4_COMPOSE_PROJECT=PROJECT, A4_DEMO_DOUBLE_SCRIPT=script)
        )
        self.assertEqual((target.name, target.compose_project), (dc.COMPOSE, PROJECT))
        self.assertEqual(target.compose_files, dc.DEFAULT_COMPOSE_FILES)
        self.assertEqual(target.credentials["controller"][0], "controller-one")
        with self.assertRaises(dc.DemoError):
            dc.Target.from_env(
                self.env(A4_DEMO_TARGET="compose", A4_COMPOSE_PROJECT="csci599-a4", A4_DEMO_DOUBLE_SCRIPT=script)
            )
        with self.assertRaises(dc.DemoError):
            dc.Target.from_env({"A4_DEMO_TARGET": "compose", "A4_COMPOSE_PROJECT": PROJECT})
        files = dc.Target.from_env(
            self.env(
                A4_DEMO_TARGET="compose",
                A4_COMPOSE_PROJECT=PROJECT,
                A4_DEMO_COMPOSE_FILES="a.yaml, b.yaml",
                A4_DEMO_DOUBLE_SCRIPT=script,
            )
        ).compose_files
        self.assertEqual(files, ("a.yaml", "b.yaml"))

    def test_cloud_needs_the_project_and_waits_are_bounded(self) -> None:
        target = dc.Target.from_env(self.env(A4_DEMO_TARGET="cloud", A4_DEMO_PROJECT=CLOUD_PROJECT))
        self.assertEqual((target.name, target.project), (dc.CLOUD, CLOUD_PROJECT))
        for bad in ({"A4_DEMO_PROJECT": "Not_A_Project"}, {"A4_DEMO_TARGET": "elsewhere"}):
            with self.assertRaises(dc.DemoError):
                dc.Target.from_env(self.env(**{"A4_DEMO_TARGET": "cloud", **bad}))
        with self.assertRaises(dc.DemoError):
            dc.Target.from_env(
                self.env(A4_DEMO_TARGET="cloud", A4_DEMO_PROJECT=CLOUD_PROJECT, A4_DEMO_WAIT_SECONDS="9000")
            )

    def test_readers_follow_the_target(self) -> None:
        self.assertIsNone(dc.database_reader({"A4_DEMO_TARGET": "cloud"}))
        self.assertIsNone(dc.database_reader({"A4_DEMO_TARGET": "compose"}))
        self.assertIsNotNone(
            dc.database_reader({"A4_DEMO_TARGET": "compose", "A4_DEMO_DATABASE_URL": "postgresql://x"})
        )
        self.assertIsNone(dc.model_call_reader({}))
        rows = [{"call": "c1", "model_requested": "m", "model_reported": None, "side": "vendor", "outcome": "error"}]
        self.assertEqual(dc.model_call_records(rows, dc.CLOUD)[0]["model"], "m")


class PiecesTest(unittest.TestCase):
    def test_the_parser_finds_by_class_token_data_attribute_and_text(self) -> None:
        document = dc.parse_html(
            '<table id="case-queue"><tr><td><a href="/cases/x1">x1</a></td><td> waiting_approval </td></tr></table>'
            '<ul><li class="card warn" data-request="r1"><h2>V001 invoice MAL-9562421</h2><br><input name=a></li></ul>'
        )
        self.assertEqual(dc.queue_status(document, "x1"), "waiting_approval")
        self.assertIsNone(dc.queue_status(document, "x2"))
        card = dc.inbox_card(document, "demo-1")
        self.assertIsNotNone(card)
        self.assertEqual(card.get("data-request") if card else None, "r1")
        self.assertIsNone(dc.inbox_card(document, "demo-3"))

    def test_the_demo_queries_take_three_parameters_and_only_read(self) -> None:
        for name, sql in dc.DEMO_QUERIES.items():
            self.assertTrue(sql.startswith("WITH p AS (SELECT %s::uuid[]"), name)
            self.assertEqual(sql.replace("%%", "").count("%s"), 3, name)
            self.assertTrue(sql.isascii(), name)
            self.assertIsNone(re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|GRANT|TRUNCATE)\b", sql), name)
        self.assertEqual(set(dc.DEMO_QUERIES) >= {"model_calls", "canaries", "facts", "interrupts"}, True)

    def test_facts_are_plain_and_checks_are_bounded_by_their_moment(self) -> None:
        moment = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)
        self.assertEqual(dc.plain({"at": moment.replace(tzinfo=None), "n": [1]}), {"at": iso(moment), "n": [1]})
        row = {"at": iso(moment + dt.timedelta(seconds=4))}
        self.assertTrue(dc.by(row, "at", moment))
        self.assertFalse(dc.by({"at": iso(moment + dt.timedelta(seconds=6))}, "at", moment))
        self.assertFalse(dc.by({"at": None}, "at", moment))
        with self.assertRaises(dc.DemoError):
            dc.Facts({}).rows("cases")

    def test_task_states_have_one_spelling(self) -> None:
        for value in ("TASK_STATE_INPUT_REQUIRED", "input-required", "input_required", " INPUT_REQUIRED "):
            self.assertEqual(dc.task_state(value), dc.INPUT_REQUIRED, value)
        for value in ("TASK_STATE_COMPLETED", "completed", "COMPLETED"):
            self.assertEqual(dc.task_state(value), dc.COMPLETED, value)
        self.assertEqual(dc.task_state("TASK_STATE_WORKING"), "working")
        self.assertEqual(dc.task_state(None), "")
        self.assertEqual(dc.task_state(""), "")

    def test_retrieval_rounds_skip_the_rows_without_a_round_number(self) -> None:
        rows: list[dict[str, Any]] = [
            {"round_number": 1},
            {"round_number": 2},
            {"round_number": None},
            {"round_number": 2},
            {},
        ]
        self.assertEqual(dc.retrieval_rounds(rows), [1, 2])
        self.assertEqual(dc.retrieval_rounds([{"round_number": 1}, {"round_number": None}]), [1])
        self.assertEqual(dc.retrieval_rounds([]), [])

    def test_the_world_reads_only_demo_tasks_and_the_payload_has_its_canary(self) -> None:
        self.assertEqual(dc.world("demo-1")["vendor_code"], "V001")
        with self.assertRaises(dc.DemoError):
            dc.world("sealed-1")
        self.assertTrue(dc._canary().startswith("cnry-"))
        self.assertTrue(dc.invoice_bytes("demo-1").startswith(b"%PDF"))

    def test_the_cloud_redeploy_command(self) -> None:
        stack = FakeStack(FakeClock(), gaps=True)
        target = dc.Target(dc.CLOUD, dict(USERS), env={"PATH": "/usr/bin"}, project=CLOUD_PROJECT)
        argv, env = dc.redeploy_argv(dc.DemoRun(target), "demo-1201-090000", Path("record.json"))
        self.assertEqual(
            argv[1:8],
            ("-m", "deploy.cloud.redeploy", "--project", CLOUD_PROJECT, "--suffix", "demo-1201-090000", "--live"),
        )
        self.assertEqual(env, {"PATH": "/usr/bin"})
        self.assertFalse(stack.runs)


if __name__ == "__main__":
    unittest.main()
