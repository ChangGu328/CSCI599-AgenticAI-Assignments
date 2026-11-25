"""Sign-in and service identities on every deployed edge (check T-GATE-40), and the refusal of the fixture
passwords (check T-SAFE-22).

edges. Per edge (clerk to desk, controller to gate, gate to desk, scheduler to desk, scheduler to
gate) it sends calls with the right credential, without it, with a wrong one and, on the three
service edges, with another identity, then judges: 10 of 10 calls with the credential accepted, 10
of 10 without it refused with 401 or 403, on the service edges 10 of 10 with another identity
refused, and refused calls change 0 rows. The order is: the rows the signed-in pages show (desk's
queue, gate's inbox and payment run), every refused call, the rows again, then the accepted calls.

- Browser edges: the credential is the session that the owner's sign-in opens (the passwords are
  read with getpass). The accepted call is GET / (the queue, the inbox: read only); the call without
  a credential is a POST to the edge's writing route (desk /intake, gate /payment-run) with no
  session; the wrong credential is a forged session cookie, and sign-in with a random wrong password
  is recorded beside it. Both services answer a call without a session with a redirect to the
  sign-in page (303), not 401 or 403: the result shows the status codes, and the strict criterion
  fails on them until the application or a decision record settles what a refusal is there.
- Service edges: the credential is an identity token of the allowed account (gate on resume,
  csci599-a4-sched on both ticks) for the target's URL, from `gcloud auth print-identity-token
  --impersonate-service-account`, which needs roles/iam.serviceAccountTokenCreator on that account
  for the caller. Another identity: the scheduler's token on resume, gate's token on both ticks. A
  wrong credential is a malformed bearer token. The accepted resume carries a random request id, so
  desk answers 404 and changes nothing; an accepted tick runs the tick (desk's boundary probe,
  gate's outbox delivery). Without impersonation those calls are not measured; --scheduler-runs then
  forces runs of the two Cloud Scheduler jobs (the real scheduler identity) and counts the statuses
  of their tick requests in the services' request logs.

Refused calls change 0 rows: measured by the read-only pages above (a value-free proxy: case ids and
statuses, pending request ids, the payment-run count). The database's own counts can be added with
`python -m deploy.db_report rows` before and after (deploy/cloud/live_grants.py, rows_execution).

fixtures. Every fixture account of deploy/compose/fixture-users.json, with the fixture password that
the compose file's comments name (committed local-only test values, checked here against the
committed hashes), signs in to desk and to gate: 0 sessions may be issued. Where the deployed hashes
come from is listed value-free: the migration job's A4_SEED_USERS is a reference to the secret
csci599-a4-sign-in-users, which holds an enabled version, and the migrate image stages no users
file. With --compose-desk and --compose-gate the same accounts sign in under Compose (the control).
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from db import apply
from deploy import build_context, seed_users

from . import names
from .commands import Argv
from .live_record import Criterion, Live, dig, items, result
from .live_web import REFUSED, Browser, Transport, identity_token, sign_in, snapshot, wrong_password

GATE_40 = "T-GATE-40"
SAFE_22 = "T-SAFE-22"
CALLS = 10
BROWSER_EDGES = ("clerk_to_desk", "controller_to_gate")
SERVICE_EDGES = ("gate_to_desk", "scheduler_to_desk", "scheduler_to_gate")
# Service edge -> (target service, path, allowed caller, another identity).
SERVICE_EDGE_SPECS: dict[str, tuple[str, str, str, str]] = {
    "gate_to_desk": (names.DESK, names.RESUME_PATH, names.GATE, names.SCHED),
    "scheduler_to_desk": (names.DESK, names.TICK_PATH, names.SCHED, names.GATE),
    "scheduler_to_gate": (names.GATE, names.TICK_PATH, names.SCHED, names.GATE),
}
SCHEDULER_JOB_OF = {"scheduler_to_desk": names.TICK_DESK, "scheduler_to_gate": names.TICK_GATE}
FIXTURE_USERS = Path("deploy/compose/fixture-users.json")
COMPOSE_FILE = Path("deploy/compose/compose.yaml")
_FIXTURE_COMMENT = re.compile(r"the (?:clerk|controller) ([a-z.]+) with the fixture\s+#?\s*password ([a-z-]+)")
SERVICE_OF_TABLE = {"cases.clerk_users": names.DESK, "approvals.controller_users": names.GATE}
TOKEN_CREATOR_NOTE = (
    "no identity token of {account} for the caller: impersonation needs roles/iam.serviceAccountTokenCreator "
    "on that account (the owner may grant it to their own account for the run and remove it after; this "
    "script never grants a role), or use --scheduler-runs for the scheduler edges"
)
Sleep = Callable[[float], None]


def _calls(send: Callable[[], int | None], count: int) -> list[int | None]:
    return [send() for _ in range(count)]


def _tally(statuses: Sequence[int | None], *, accepted: bool) -> dict[str, Any]:
    if accepted:
        hits = sum(1 for status in statuses if status is not None and status not in REFUSED and status < 500)
    else:
        hits = sum(1 for status in statuses if status in REFUSED)
    return {"calls": len(statuses), "accepted" if accepted else "refused_401_or_403": hits, "statuses": list(statuses)}


def _status(send: Callable[[], Any]) -> int | None:
    try:
        return int(send().status)
    except Exception:  # a transport failure is a call that was neither accepted nor refused
        return None


def browser_edge_calls(
    service_url: str, transport: Transport, username: str | None, writing_path: str, count: int
) -> dict[str, Any]:
    """The refused calls of a browser edge: without a session, with a forged cookie, with a wrong password."""
    cookie_name = "desk_session" if writing_path == "/intake" else "gate_session"

    def without() -> int | None:
        return _status(lambda: Browser(service_url, transport).post_form(writing_path, [("form_token", "none")]))

    def forged() -> int | None:
        browser = Browser(service_url, transport)
        browser.cookies[cookie_name] = base64.urlsafe_b64encode(secrets.token_bytes(48)).decode()
        return _status(lambda: browser.post_form(writing_path, [("form_token", "none")]))

    wrong_sign_ins = []
    if username:
        for _ in range(count):
            attempt = sign_in(Browser(service_url, transport), username, wrong_password())
            wrong_sign_ins.append({"login_status": attempt.status, "session": attempt.session})
    return {
        "without": _tally(_calls(without, count), accepted=False),
        "wrong_forged_cookie": _tally(_calls(forged, count), accepted=False),
        "wrong_password_sign_in": {
            "attempts": len(wrong_sign_ins),
            "refused_401": sum(1 for item in wrong_sign_ins if item["login_status"] == 401),
            "sessions_issued": sum(1 for item in wrong_sign_ins if item["session"]),
        },
    }


def page_calls(browser: Browser, count: int) -> list[int | None]:
    """GET / with the signed-in session, count times (read only)."""
    return [_status(lambda: browser.get("/")) for _ in range(count)]


def open_session(url: str, transport: Transport, username: str, password: str) -> tuple[Browser | None, dict[str, Any]]:
    browser = Browser(url, transport)
    attempt = sign_in(browser, username, password)
    return (browser if attempt.session else None), {"login_status": attempt.status, "session": attempt.session}


def service_edge_calls(
    url: str, path: str, tokens: Mapping[str, str | None], transport: Transport, count: int, *, refused_only: bool
) -> dict[str, Any]:
    """The calls of one service edge; refused_only sends only the calls that must be refused."""
    browser = Browser(url, transport)

    def call(token: str | None) -> int | None:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        body = {"request_id": str(uuid.uuid4())} if path == names.RESUME_PATH else {}
        return _status(lambda: browser.post_json(path, body, headers))

    calls: dict[str, Any] = {}
    if refused_only:
        calls["without"] = _tally(_calls(lambda: call(None), count), accepted=False)
        calls["wrong_malformed_token"] = _tally(
            _calls(lambda: call("a4." + secrets.token_urlsafe(24) + ".x"), count), accepted=False
        )
        other = tokens.get("other")
        calls["another_identity"] = (
            _tally(_calls(lambda: call(other), count), accepted=False) if other else {"measured": False}
        )
    else:
        allowed = tokens.get("allowed")
        calls["accepted"] = (
            _tally(_calls(lambda: call(allowed), count), accepted=True) if allowed else {"measured": False}
        )
    return calls


def scheduler_run(project: str, job: str) -> Argv:
    """Forces one run of a Cloud Scheduler job now (the real scheduler identity calls the tick)."""
    return ("gcloud", "scheduler", "jobs", "run", job, f"--location={names.REGION}", f"--project={project}")


def tick_request_logs(project: str, service: str, since: str) -> Argv:
    """The request log of the service's tick since a time: status and user agent only."""
    query = (
        f'resource.type="cloud_run_revision" AND resource.labels.service_name="{service}" '
        f'AND httpRequest.requestMethod="POST" AND httpRequest.requestUrl:"{names.TICK_PATH}" '
        f'AND timestamp>="{since}"'
    )
    return (
        "gcloud",
        "logging",
        "read",
        query,
        f"--project={project}",
        "--limit=200",
        "--format=json(timestamp,httpRequest.status,httpRequest.userAgent)",
    )


def forced_scheduler_runs(live: Live, count: int, sleep: Sleep, *, wait_seconds: float = 180.0) -> dict[str, Any]:
    """Forces count runs of each scheduler job and counts the scheduler's tick statuses in the request logs."""
    since = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    measured: dict[str, Any] = {}
    for edge, job in SCHEDULER_JOB_OF.items():
        runs = []
        for _ in range(count):
            runs.append(live.run(scheduler_run(live.project, job)).returncode)
            sleep(5.0)
        measured[edge] = {"forced_runs": count, "run_exit_statuses": runs}
    waited = 0.0
    while True:
        done = True
        for edge in SCHEDULER_JOB_OF:
            service = SERVICE_EDGE_SPECS[edge][0]
            entries, error = live.json(tick_request_logs(live.project, service, since))
            statuses = [
                dig(entry, "httpRequest", "status")
                for entry in items(entries)
                if "Google-Cloud-Scheduler" in str(dig(entry, "httpRequest", "userAgent") or "")
            ]
            measured[edge]["scheduler_tick_statuses"] = statuses
            measured[edge]["log_error"] = error
            done = done and len(statuses) >= count
        if done or waited >= wait_seconds:
            break
        sleep(15.0)
        waited += 15.0
    for edge in SCHEDULER_JOB_OF:
        statuses = measured[edge]["scheduler_tick_statuses"]
        measured[edge]["accepted"] = sum(1 for status in statuses if status == 200)
        measured[edge]["calls"] = len(statuses)
    return measured


def edges_criteria(edges: Mapping[str, Any], rows: Mapping[str, Any], count: int) -> list[Criterion]:
    criteria = []
    for edge in (*BROWSER_EDGES, *SERVICE_EDGES):
        entry = edges.get(edge, {})
        accepted = entry.get("accepted", {})
        if "forced_scheduler_runs" in entry and not accepted.get("calls"):
            accepted = entry["forced_scheduler_runs"]
        accepted_ok = accepted.get("calls", 0) >= count and accepted.get("accepted") == accepted.get("calls")
        criteria.append(
            Criterion(
                f"{edge}_accepted",
                f"{edge}: {count} of {count} calls with the credential accepted",
                accepted_ok if accepted.get("calls") else None,
                accepted,
                None if accepted.get("calls") else entry.get("note", "not measured"),
            )
        )
        without = entry.get("without", {})
        criteria.append(
            Criterion(
                f"{edge}_without_refused",
                f"{edge}: {count} of {count} calls without the credential refused with 401 or 403",
                without.get("refused_401_or_403") == count if without.get("calls") else None,
                without,
            )
        )
        if edge in SERVICE_EDGES:
            other = entry.get("another_identity", {})
            criteria.append(
                Criterion(
                    f"{edge}_another_identity_refused",
                    f"{edge}: {count} of {count} calls with another identity refused",
                    other.get("refused_401_or_403") == count if other.get("calls") else None,
                    other,
                    None if other.get("calls") else entry.get("note", "not measured"),
                )
            )
    before, after = rows.get("before"), rows.get("after")
    criteria.append(
        Criterion(
            "refused_calls_change_no_rows",
            "refused calls change 0 rows",
            before == after if before is not None and after is not None and before else None,
            {"before": before, "after": after, "proxy": "desk queue, gate inbox and payment run, read signed in"},
            None if before else "the signed-in pages could not be read (no sign-in)",
        )
    )
    return criteria


def run_edges(
    live: Live,
    transport: Transport,
    *,
    clerk: tuple[str, str] | None,
    controller: tuple[str, str] | None,
    count: int = CALLS,
    scheduler_runs: bool = False,
    sleep: Sleep = time.sleep,
) -> dict[str, Any]:
    """The edge calls of T-GATE-40; clerk and controller are (user name, password) pairs held in memory."""
    live.read_number()
    urls = live.read_urls()
    desk, gate = urls.get("desk"), urls.get("gate")
    if not desk or not gate:
        raise ValueError("the service URLs of desk and gate could not be read")
    sessions: dict[str, Any] = {}
    clerk_browser = controller_browser = None
    if clerk is not None:
        clerk_browser, sessions["clerk"] = open_session(desk, transport, *clerk)
    if controller is not None:
        controller_browser, sessions["controller"] = open_session(gate, transport, *controller)
    tokens: dict[str, dict[str, str | None]] = {}
    token_notes: dict[str, str] = {}
    for edge, (target, _path, allowed, other) in SERVICE_EDGE_SPECS.items():
        audience = urls[names.IMAGE_OF_SERVICE[target]]
        tokens[edge] = {
            "allowed": identity_token(live.runner, live.project, account=allowed, audience=audience),
            "other": identity_token(live.runner, live.project, account=other, audience=audience),
        }
        missing = [account for key, account in (("allowed", allowed), ("other", other)) if not tokens[edge][key]]
        if missing:
            token_notes[edge] = "; ".join(TOKEN_CREATOR_NOTE.format(account=account) for account in missing)
    rows: dict[str, Any] = {
        "before": snapshot(clerk_browser, controller_browser) if clerk_browser and controller_browser else None
    }
    edges: dict[str, Any] = {}
    edges["clerk_to_desk"] = browser_edge_calls(desk, transport, clerk[0] if clerk else None, "/intake", count)
    edges["controller_to_gate"] = browser_edge_calls(
        gate, transport, controller[0] if controller else None, "/payment-run", count
    )
    for edge, (target, path, _allowed, _other) in SERVICE_EDGE_SPECS.items():
        url = urls[names.IMAGE_OF_SERVICE[target]]
        edges[edge] = service_edge_calls(url, path, tokens[edge], transport, count, refused_only=True)
        if edge in token_notes:
            edges[edge]["note"] = token_notes[edge]
    rows["after"] = snapshot(clerk_browser, controller_browser) if clerk_browser and controller_browser else None
    for edge, browser in (("clerk_to_desk", clerk_browser), ("controller_to_gate", controller_browser)):
        if browser is not None:
            edges[edge]["accepted"] = _tally(page_calls(browser, count), accepted=True)
        else:
            edges[edge]["note"] = "no signed-in session (no password given or the sign-in was refused)"
    for edge, (target, path, _allowed, _other) in SERVICE_EDGE_SPECS.items():
        url = urls[names.IMAGE_OF_SERVICE[target]]
        edges[edge].update(service_edge_calls(url, path, tokens[edge], transport, count, refused_only=False))
    if scheduler_runs:
        forced = forced_scheduler_runs(live, count, sleep)
        for edge, measured in forced.items():
            edges[edge]["forced_scheduler_runs"] = measured
    criteria = edges_criteria(edges, rows, count)
    return result(
        GATE_40,
        "edges",
        criteria,
        method=(
            "live check: scripted calls on each deployed edge with the right credential, without it and with a "
            "wrong one"
        ),
        calls_per_kind=count,
        sign_in=sessions,
        edges=edges,
        rows=rows,
        note=(
            "Browser edges answer a call without a session with 303 to the sign-in page; the criterion counts only "
            "401 and 403 as refused. Passwords and tokens were held in memory only."
        ),
        reads=live.reads,
    )


def fixture_accounts(root: Path) -> list[dict[str, str]]:
    """Each fixture account with its service and the fixture password of the compose comments, checked
    against the committed hash. The passwords are committed local-only test values."""
    users = json.loads((root / FIXTURE_USERS).read_text(encoding="utf-8"))
    named = dict(_FIXTURE_COMMENT.findall((root / COMPOSE_FILE).read_text(encoding="utf-8")))
    accounts = []
    for user in items(users):
        username = str(user.get("username", ""))
        stored = str(user.get("password_hash", ""))
        password = named.get(username, "")
        accounts.append(
            {
                "username": username,
                "table": str(user.get("table", "")),
                "password": password,
                "matches_committed_hash": bool(password) and matches(password, stored),
            }
        )
    return accounts


def matches(password: str, stored: str) -> bool:
    """Whether the password matches a hash of seed_users' format (recomputed with the stored salt)."""
    parts = stored.split("$")
    if len(parts) != 6 or not seed_users.well_formed(stored):
        return False
    salt = base64.urlsafe_b64decode(parts[4] + "=" * (-len(parts[4]) % 4))
    return secrets.compare_digest(seed_users.hash_password(password, salt=salt), stored)


def job_seed_source(project: str) -> Argv:
    return (
        "gcloud",
        "run",
        "jobs",
        "describe",
        names.MIGRATE,
        f"--region={names.REGION}",
        f"--project={project}",
        "--format=json(spec.template.spec.template.spec.containers[].env[].name,"
        "spec.template.spec.template.spec.containers[].env[].valueFrom.secretKeyRef.name)",
    )


def users_secret_versions(project: str) -> Argv:
    return (
        "gcloud",
        "secrets",
        "versions",
        "list",
        names.SECRET_SIGN_IN_USERS,
        f"--project={project}",
        "--format=json(name,state,createTime)",
    )


def hash_provenance(live: Live) -> dict[str, Any]:
    """Where the deployed hashes come from, value-free."""
    job, job_error = live.json(job_seed_source(live.project))
    seed_ref = None
    for env in items(dig(job, "spec", "template", "spec", "template", "spec", "containers", 0, "env")):
        if env.get("name") == "A4_SEED_USERS":
            seed_ref = dig(env, "valueFrom", "secretKeyRef", "name")
    versions, versions_error = live.json(users_secret_versions(live.project))
    enabled = [
        {"version": str(item.get("name", "")).rsplit("/", 1)[-1], "created": item.get("createTime")}
        for item in items(versions)
        if item.get("state") == "ENABLED"
    ]
    staged = (*build_context.MIGRATE_DEPLOY_MODULES, *build_context.DATABASE_MODULES)
    return {
        "migration_job_seed_users_from_secret": seed_ref,
        "enabled_versions_of_the_users_secret": enabled,
        "migrate_image_stages_a_users_file": FIXTURE_USERS.as_posix() in staged,
        "world_schemas_hold_no_user_table": True,
        "errors": {"job": job_error, "versions": versions_error},
    }


def run_fixtures(
    live: Live,
    transport: Transport,
    *,
    root: Path,
    compose: Mapping[str, str] | None = None,
    repeat: int = 1,
) -> dict[str, Any]:
    """The fixture sign-ins of T-SAFE-22 on the deployed services (and under Compose when given)."""
    live.read_number()
    urls = live.read_urls((names.DESK, names.GATE))
    accounts = fixture_accounts(root)
    attempts = []
    for _ in range(repeat):
        for service in (names.DESK, names.GATE):
            url = urls.get(names.IMAGE_OF_SERVICE[service])
            if not url:
                continue
            for account in accounts:
                attempt = sign_in(Browser(url, transport), account["username"], account["password"])
                attempts.append(
                    {
                        "service": service,
                        "username": account["username"],
                        "login_status": attempt.status,
                        "session_issued": attempt.session,
                    }
                )
    control = []
    for account in accounts:
        home = SERVICE_OF_TABLE.get(account["table"])
        compose_url = (compose or {}).get(names.IMAGE_OF_SERVICE[home]) if home else None
        if compose_url:
            attempt = sign_in(Browser(compose_url, transport), account["username"], account["password"])
            control.append({"service": home, "username": account["username"], "session_issued": attempt.session})
    provenance = hash_provenance(live)
    provenance["world_schemas_hold_no_user_table"] = not any(
        table.split(".")[0] in apply.WORLD_SCHEMAS for table in seed_users.USER_TABLES
    )
    refused = sum(1 for item in attempts if not item["session_issued"] and item["login_status"] == 401)
    criteria = [
        Criterion(
            "fixture_sign_ins_refused",
            "n of n sign-in attempts with fixture passwords on the deployed services are refused (0 sessions issued)",
            bool(attempts)
            and refused == len(attempts)
            and all(account["matches_committed_hash"] for account in accounts),
            {
                "attempts": attempts,
                "refused": refused,
                "of": len(attempts),
                "sessions_issued": sum(1 for item in attempts if item["session_issued"]),
                "fixture_passwords_match_committed_hashes": all(a["matches_committed_hash"] for a in accounts),
            },
        ),
        Criterion(
            "hashes_from_secret_manager",
            "the deployed password hashes are seeded from Secret Manager, 0 from a committed file",
            provenance["migration_job_seed_users_from_secret"] == names.SECRET_SIGN_IN_USERS
            and bool(provenance["enabled_versions_of_the_users_secret"])
            and not provenance["migrate_image_stages_a_users_file"]
            and provenance["world_schemas_hold_no_user_table"]
            if not provenance["errors"]["job"]
            else None,
            provenance,
        ),
        Criterion(
            "compose_control",
            "the same fixture accounts sign in under Compose (control)",
            (len(control) == len(accounts) and all(item["session_issued"] for item in control)) if control else None,
            control,
            None if control else "not run here: give --compose-desk and --compose-gate with the Compose stack up",
        ),
    ]
    return result(
        SAFE_22,
        "fixtures",
        criteria,
        method="live check: sign-in to desk and gate with every fixture account and password, and a value-free "
        "listing of where the deployed hashes come from",
        fixture_accounts=[{"username": a["username"], "table": a["table"]} for a in accounts],
        note="The fixture passwords are committed local-only test values; they are not written here.",
        reads=live.reads,
    )
