"""Tests of the live checks that call the deployed services (deploy/cloud/live_web.py, live_edges.py,
live_cases.py and live_kill.py), offline.

Standard library only. The services are a fake transport that imitates desk's and gate's sign-in, pages,
intake, payment run, health and internal edges in memory; gcloud is a scripted fake runner whose identity
tokens are synthetic strings shaped like tokens; desk's revisions and traffic are a fake Cloud Run state
behind that runner; the clock and the sleep are fakes. All of them are test
doubles, never evidence of a live run: the evidence of these checks is the result file that each
subcommand writes against the deployed services (ADR 0040, item 5). A sentinel password and the synthetic
tokens show that no secret reaches a result.
"""

from __future__ import annotations

import base64
import contextlib
import io
import json
import secrets
import sys
import tempfile
import threading
import unittest
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy.cloud import live, live_cases, live_edges, live_kill, live_web, names  # noqa: E402
from deploy.cloud.live_record import Live, leaks, write_result  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402

PROJECT = "example-proj-123"
NUMBER = "123456789012"
CLERK = ("clerk.owner", "Sentinel-Clerk-Password-4711")
CONTROLLER = ("controller.owner", "Sentinel-Controller-Password-4712")
COMPOSE = {"desk": "http://127.0.0.1:8080", "gate": "http://127.0.0.1:8081"}
DIGESTS = {image: "sha256:" + (f"{index:x}" * 64)[:64] for index, image in enumerate(names.IMAGES, start=10)}
BUILD = "build-0123456789ab"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
FORM_TOKEN = "fake-queue-form-token"


def url_of(image: str) -> str:
    return f"https://csci599-a4-{image}-x7y8z9-uc.a.run.app"


def token_for(account: str, audience: str) -> str:
    """A synthetic identity token: three dot-separated parts, the middle one naming account and audience."""
    middle = base64.urlsafe_b64encode(f"{account}|{audience}".encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{middle}.c2lnbmF0dXJl"


def decode(token: str) -> tuple[str, str] | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        account, _, audience = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)).decode().partition("|")
    except (ValueError, UnicodeDecodeError):
        return None
    return account, audience


class FakeClock:
    """A test double for the clock and the sleep: sleeping moves the clock."""

    def __init__(self) -> None:
        self.moment = datetime(2026, 11, 26, 10, 1, 30, tzinfo=UTC)

    def now(self) -> datetime:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.moment += timedelta(seconds=seconds)


class FakeServices:
    """A test double for desk, gate and counterparty behind one transport, in memory."""

    def __init__(
        self,
        clock: FakeClock | None = None,
        *,
        tick_resumes: bool = True,
        zombie: bool = False,
        processing_seconds: float = 2.0,
        users: Mapping[str, Mapping[str, str]] | None = None,
        behaviors: Sequence[str] = (),
    ) -> None:
        self.clock = clock or FakeClock()
        self.tick_resumes = tick_resumes
        self.zombie = zombie
        self.processing_seconds = processing_seconds
        self.users = dict(
            users or {url_of("desk"): {CLERK[0]: CLERK[1]}, url_of("gate"): {CONTROLLER[0]: CONTROLLER[1]}}
        )
        self.sessions: dict[str, dict[str, Any]] = {}
        self.cases: dict[str, dict[str, Any]] = {}
        self.requests: dict[str, str] = {}  # pending payment-run request -> case
        self.kills: list[datetime] = []
        self.sent: list[tuple[str, str, Mapping[str, str], bytes | None]] = []
        # Replace mode: tag URL -> the revision behind it, what each tagged upload does, deletions.
        self.tag_hosts: dict[str, str] = {}
        self.behaviors = list(behaviors)
        self.deleted: dict[str, threading.Event] = {}
        self.intake_received = threading.Event()
        self.fail_tag_sign_in = False

    def deletion(self, revision: str) -> threading.Event:
        return self.deleted.setdefault(revision, threading.Event())

    def revision_deleted(self, revision: str) -> None:
        """Called by the fake Cloud Run: the instance ends; a drained request still ends its case later."""
        self.kills.append(self.clock.now())
        for case in self.cases.values():
            if case.get("revision") == revision and case.get("drain") and case["status"] == "open":
                case["close_at"] = self.clock.now() + timedelta(seconds=10)
        self.deletion(revision).set()

    # Helpers.
    def _session(self, headers: Mapping[str, str], name: str) -> tuple[str, dict[str, Any]] | None:
        for part in headers.get("Cookie", "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == name and value in self.sessions:
                return value, self.sessions[value]
        return None

    def _new_session(self, user: str | None = None) -> tuple[str, dict[str, Any]]:
        key = secrets.token_hex(8)
        self.sessions[key] = {"user": user, "form_token": secrets.token_hex(8)}
        return key, self.sessions[key]

    def _answer(self, status: int, body: Any = b"", cookies: Sequence[str] = ()) -> live_web.Response:
        data = body if isinstance(body, bytes) else (json.dumps(body) if not isinstance(body, str) else body).encode()
        return live_web.Response(status, {}, data, 0.001, tuple(cookies))

    def _footer(self, service: str) -> str:
        image = names.IMAGE_OF_SERVICE[service]
        return (
            f'<footer>Build <span id="build-id">{BUILD}</span>, commit <span id="commit">{COMMIT}</span>, '
            f'revision <span id="revision">{service}-00002-abc</span>, '
            f'image <span id="image-digest-prefix">{DIGESTS[image][7:19]}</span></footer>'
        )

    def _resume_open_cases(self) -> None:
        for case in self.cases.values():
            if case.get("close_at") is not None and self.clock.now() >= case["close_at"] and case["status"] == "open":
                case["status"] = "waiting_approval"
        if not self.kills:
            return
        tick = live_cases.next_tick_after(self.kills[-1])
        if self.tick_resumes and self.clock.now() >= tick:
            for case in self.cases.values():
                if case["status"] == "open":
                    case["status"] = "waiting_approval"

    # The transport.
    def send(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> live_web.Response:
        self.sent.append((method, url, dict(headers), body))
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        path = parts.path
        service = {
            url_of("desk"): names.DESK,
            url_of("gate"): names.GATE,
            url_of("counterparty"): names.COUNTERPARTY,
            COMPOSE["desk"]: names.DESK,
            COMPOSE["gate"]: names.GATE,
            **dict.fromkeys(self.tag_hosts, names.DESK),
        }[base]
        revision = self.tag_hosts.get(base)
        if revision is not None and self.fail_tag_sign_in and path == "/login":
            raise RuntimeError("the tag URL failed")
        cookie = "desk_session" if service == names.DESK else "gate_session"
        if path == names.HEALTH_PATH:
            if service == names.COUNTERPARTY and not headers.get("Authorization", "").startswith("Bearer eyJ"):
                return self._answer(403, "Forbidden")
            image = names.IMAGE_OF_SERVICE[service]
            return self._answer(
                200,
                {
                    "status": "ok",
                    "build_id": BUILD,
                    "commit": COMMIT,
                    "revision": f"{service}-00002-abc",
                    "image_digest_prefix": DIGESTS[image][7:19],
                },
            )
        if path in (names.TICK_PATH, names.RESUME_PATH):
            return self._internal(service, path, base, headers)
        found = self._session(headers, cookie)
        if path == "/login" and method == "GET":
            key, session = found or self._new_session()
            page = f'<form><input type="hidden" name="form_token" value="{session["form_token"]}"></form>'
            return self._answer(200, page, [f"{cookie}={key}; path=/; Max-Age=1209600; httponly"])
        if path == "/login" and method == "POST":
            form = dict(parse_qsl((body or b"").decode()))
            if found is None or form.get("form_token") != found[1]["form_token"]:
                return self._answer(403, "the form expired")
            users = self.users.get(url_of("desk") if revision is not None else base, {})
            if users.get(form.get("username", "")) != form.get("password") or not form.get("password"):
                return self._answer(401, "unknown user or wrong password")
            key, _ = self._new_session(form["username"])
            self.sessions.pop(found[0], None)
            return self._answer(303, "", [f"{cookie}={key}; path=/; httponly"])
        if found is None or not found[1]["user"]:
            return self._answer(303, "")
        session = found[1]
        if service == names.DESK and path == "/" and method == "GET":
            self._resume_open_cases()
            rows = "".join(
                f'<tr><td><a href="/cases/{case}">{case}</a></td><td>{data["status"]}</td></tr>'
                for case, data in self.cases.items()
            )
            upload_form = f'<form><input type="hidden" name="form_token" value="{FORM_TOKEN}"></form>'
            return self._answer(200, f'{upload_form}<table id="case-queue">{rows}</table>{self._footer(service)}')
        if service == names.DESK and path == "/intake":
            # Like desk, the fake refuses an intake without the queue page's form token.
            if f'name="form_token"\r\n\r\n{FORM_TOKEN}\r\n'.encode() not in (body or b""):
                return self._answer(403, {"error": "refused", "reason": "form token"})
            case = str(uuid.uuid4())
            if revision is not None:
                return self._tagged_intake(case, revision)
            if timeout < self.processing_seconds:
                self.cases[case] = {"status": "finalized" if self.zombie else "open"}
                self.kills.append(self.clock.now())
                raise live_web.KilledError("no answer")
            self.cases[case] = {"status": "waiting_approval"}
            request = str(uuid.uuid4())
            self.requests[request] = case
            return self._answer(201, {"case_id": case, "status": "waiting_approval"})
        if service == names.GATE and path == "/" and method == "GET":
            return self._answer(
                200, f"<p>Payment run ({len(self.requests)} pending)</p><table></table>{self._footer(service)}"
            )
        if service == names.GATE and path == "/payment-run" and method == "GET":
            rows = "".join(
                f'<tr data-request="{request}" data-amount="100" data-tamper="false" data-hash="packet-hash">'
                for request in self.requests
            )
            return self._answer(
                200, f'<table>{rows}</table><input type="hidden" name="form_token" value="{session["form_token"]}">'
            )
        if service == names.GATE and path == "/payment-run" and method == "POST":
            pairs = parse_qsl((body or b"").decode())
            if dict(pairs).get("form_token") != session["form_token"]:
                return self._answer(403, "the form expired")
            for key, value in pairs:
                ticked, _, digest = value.partition(":")
                if key == "request_id" and ticked in self.requests and digest == "packet-hash":
                    self.cases[self.requests.pop(ticked)]["status"] = "finalized"
            return self._answer(303, "")
        return self._answer(404, "not found")

    def _tagged_intake(self, case: str, revision: str) -> live_web.Response:
        """An upload to the old revision behind its tag URL, which the kill deletes."""
        behavior = self.behaviors.pop(0) if self.behaviors else "orphan"
        if behavior == "finish":
            self.cases[case] = {"status": "waiting_approval", "revision": revision}
            self.intake_received.set()
            return self._answer(201, {"case_id": case, "status": "waiting_approval"})
        if behavior in ("orphan", "drain"):
            self.cases[case] = {"status": "open", "revision": revision, "drain": behavior == "drain"}
        self.intake_received.set()
        self.deletion(revision).wait(5.0)
        raise ConnectionResetError("the instance ended")

    def _internal(self, service: str, path: str, base: str, headers: Mapping[str, str]) -> live_web.Response:
        scheme, _, token = headers.get("Authorization", "").partition(" ")
        if scheme != "Bearer" or not token:
            return self._answer(401, {"error": "refused", "reason": "no identity token"})
        claims = decode(token)
        allowed = {
            (names.DESK, names.RESUME_PATH): names.GATE,
            (names.DESK, names.TICK_PATH): names.SCHED,
            (names.GATE, names.TICK_PATH): names.SCHED,
        }[(service, path)]
        if claims is None or claims[1] != base:
            return self._answer(403, {"error": "refused", "reason": "not valid for this service"})
        if claims[0] != names.service_account_email(allowed, PROJECT):
            return self._answer(403, {"error": "refused", "reason": "the caller is not allowed"})
        if path == names.RESUME_PATH:
            return self._answer(404, {"error": "not found"})
        return self._answer(200, {"service": service, "items": []})


class FakeCloudRun:
    """A test double for desk's revisions and traffic on Cloud Run, answering the commands of live_kill."""

    def __init__(
        self,
        services: FakeServices,
        *,
        marker: str | None = None,
        fail: str | None = None,
        switch_moves: bool = True,
    ) -> None:
        self.services = services
        self.revisions = ["csci599-a4-desk-00001-aaa"]
        self.created = 1
        self.traffic: list[dict[str, Any]] = [
            {"revisionName": self.revisions[0], "percent": 100, "latestRevision": True}
        ]
        self.marker = marker
        self.markers: list[str | None] = [marker]
        self.fail = fail
        self.switch_moves = switch_moves

    def _serving(self) -> str:
        return next(str(entry["revisionName"]) for entry in self.traffic if entry["percent"] == 100)

    def _new(self, marker: str | None) -> str:
        self.created += 1
        name = f"csci599-a4-desk-{self.created:05d}-r{self.created}"
        self.revisions.append(name)
        self.marker = marker
        self.markers.append(marker)
        return name

    def _flag(self, argv: Sequence[str], prefix: str) -> str:
        return next(item.removeprefix(prefix) for item in argv if item.startswith(prefix))

    def answer(self, argv: Sequence[str]) -> Outcome | None:
        joined = " ".join(argv)
        if self.fail and self.fail in joined:
            return Outcome(1, "", "ERROR: (gcloud.run) refused by the fake")
        command = tuple(argv[:4])
        if command == ("gcloud", "run", "services", "describe") and "status.traffic" in joined:
            status = {
                "traffic": [dict(entry) for entry in self.traffic],
                "latestCreatedRevisionName": self.revisions[-1],
                "latestReadyRevisionName": self.revisions[-1],
            }
            return Outcome(0, json.dumps({"status": status}), "")
        if command == ("gcloud", "run", "services", "update") and "--no-traffic" in argv:
            serving = self._serving()
            self._new(self._flag(argv, f"--update-env-vars={live_kill.MARKER}="))
            self.traffic = [{"revisionName": serving, "percent": 100}]
            return Outcome(0, "", "")
        if command == ("gcloud", "run", "services", "update") and f"--remove-env-vars={live_kill.MARKER}" in argv:
            latest = any(entry.get("latestRevision") for entry in self.traffic)
            name = self._new(None)
            if latest:
                self.traffic = [{"revisionName": name, "percent": 100, "latestRevision": True}]
            return Outcome(0, "", "")
        if command == ("gcloud", "run", "services", "update-traffic") and "--to-latest" in argv:
            self.traffic = [{"revisionName": self.revisions[-1], "percent": 100, "latestRevision": True}]
            return Outcome(0, "", "")
        if command == ("gcloud", "run", "services", "update-traffic"):
            new = self._flag(argv, "--to-revisions=").removesuffix("=100")
            tag, _, old = self._flag(argv, "--set-tags=").partition("=")
            if self.switch_moves:
                url = f"https://{tag}---csci599-a4-desk-x7y8z9-uc.a.run.app"
                self.traffic = [
                    {"revisionName": new, "percent": 100},
                    {"revisionName": old, "percent": 0, "tag": tag, "url": url},
                ]
                self.services.tag_hosts[url] = old
            return Outcome(0, "", "")
        if command == ("gcloud", "run", "revisions", "delete"):
            revision = argv[4]
            if any(entry["revisionName"] == revision and entry["percent"] > 0 for entry in self.traffic):
                return Outcome(1, "", "ERROR: (gcloud.run.revisions.delete) the revision serves traffic")
            self.services.intake_received.wait(5.0)
            self.services.intake_received.clear()
            self.revisions.remove(revision)
            self.traffic = [entry for entry in self.traffic if entry["revisionName"] != revision]
            self.services.revision_deleted(revision)
            return Outcome(0, "", "")
        return None


def gcloud_answer(
    *, impersonation: bool = True, cloud: FakeCloudRun | None = None
) -> Callable[[Sequence[str]], Outcome]:
    """The scripted gcloud: project number, URLs, listings, identity tokens and logs (and desk's revisions)."""

    def answer(argv: Sequence[str]) -> Outcome:
        joined = " ".join(argv)
        hit = cloud.answer(argv) if cloud is not None else None
        if hit is not None:
            return hit
        if "projectNumber" in joined:
            return Outcome(0, NUMBER, "")
        if "print-identity-token" in joined:
            account = next(
                (item.split("=", 1)[1] for item in argv if item.startswith("--impersonate-service-account=")), None
            )
            audience = next((item.split("=", 1)[1] for item in argv if item.startswith("--audiences=")), "")
            if account is None:
                return Outcome(0, token_for("user", "gcloud") + "\n", "")
            if not impersonation:
                return Outcome(1, "", "ERROR: (gcloud.auth.print-identity-token) PERMISSION_DENIED: getOpenIdToken")
            return Outcome(0, token_for(account, audience) + "\n", "")
        if "value(status.url)" in joined:
            service = argv[4]
            return Outcome(0, url_of(names.IMAGE_OF_SERVICE[service]) + "\n", "")
        if "run services list" in joined:
            return Outcome(0, json.dumps(services_listing()), "")
        if "docker images list" in joined:
            return Outcome(
                0,
                json.dumps(
                    [{"package": f"x/{image}", "version": digest, "tags": [BUILD]} for image, digest in DIGESTS.items()]
                ),
                "",
            )
        if "scheduler jobs run" in joined:
            return Outcome(0, "", "")
        if "logging read" in joined and "internal/tick" in joined:
            entries = [
                {
                    "timestamp": "2026-11-26T10:05:00Z",
                    "httpRequest": {"status": 200, "userAgent": "Google-Cloud-Scheduler"},
                }
            ] * 10
            return Outcome(0, json.dumps(entries), "")
        if "jobs describe" in joined:
            env = [
                {"name": "A4_WORLD"},
                {"name": "A4_SEED_USERS", "valueFrom": {"secretKeyRef": {"name": names.SECRET_SIGN_IN_USERS}}},
            ]
            return Outcome(
                0,
                json.dumps({"spec": {"template": {"spec": {"template": {"spec": {"containers": [{"env": env}]}}}}}}),
                "",
            )
        if "versions list" in joined:
            return Outcome(
                0,
                json.dumps(
                    [
                        {
                            "name": "projects/x/secrets/y/versions/1",
                            "state": "ENABLED",
                            "createTime": "2026-11-25T06:00:00Z",
                        }
                    ]
                ),
                "",
            )
        return Outcome(1, "", f"no fake answer for {joined}")

    return answer


class FakeRunner:
    """A test double for the command runner that records each command."""

    def __init__(self, answer: Callable[[Sequence[str]], Outcome]) -> None:
        self.answer = answer
        self.calls: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        self.calls.append(tuple(argv))
        return self.answer(argv)


def image_reference(service: str) -> str:
    image = names.IMAGE_OF_SERVICE[service]
    return f"x/{image}@{DIGESTS[image]}"


def services_listing() -> list[dict[str, Any]]:
    return [
        {
            "metadata": {"name": service},
            "spec": {
                "template": {
                    "spec": {
                        "timeoutSeconds": 300,
                        "containers": [
                            {
                                "image": image_reference(service),
                                "env": [{"name": "A4_BUILD_COMMIT", "value": COMMIT}],
                            }
                        ],
                    }
                }
            },
            "status": {"latestReadyRevisionName": f"{service}-00002-abc"},
        }
        for service in names.SERVICES
    ]


def by_id(record: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    return {criterion["id"]: criterion for criterion in record["criteria"]}


def written(record: Mapping[str, Any], live_check: Live) -> str:
    with tempfile.TemporaryDirectory() as directory:
        return write_result(Path(directory) / "result.json", record, live_check)


class WebTests(unittest.TestCase):
    """The HTTP pieces shared by the checks that call the deployed services.

    Checks: T-GATE-40, T-SAFE-22, T-GATE-33, T-DEP-03
    """

    def test_cookies_are_kept_per_browser_and_dropped_when_the_service_deletes_them(self) -> None:
        self.assertEqual(live_web._cookie("desk_session=abc; path=/; httponly"), ("desk_session", "abc", False))
        self.assertTrue(live_web._cookie("desk_session=null; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT")[2])
        self.assertTrue(live_web._cookie("gate_session=; Max-Age=0")[2])

    def test_sign_in_opens_a_session_only_with_the_right_password(self) -> None:
        services = FakeServices()
        right = live_web.sign_in(live_web.Browser(url_of("desk"), services), *CLERK)
        wrong = live_web.sign_in(live_web.Browser(url_of("desk"), services), CLERK[0], live_web.wrong_password())
        self.assertEqual((right.status, right.session), (303, True))
        self.assertEqual((wrong.status, wrong.session), (401, False))

    def test_the_multipart_body_holds_the_fields_and_the_file(self) -> None:
        body, content_type = live_web.multipart({"run_id": "r-1"}, "invoice", "invoice.pdf", b"%PDF-1.4 x")
        boundary = content_type.split("boundary=", 1)[1]
        self.assertTrue(body.endswith(f"--{boundary}--\r\n".encode()))
        self.assertIn(b'name="run_id"\r\n\r\nr-1', body)
        self.assertIn(b"%PDF-1.4 x", body)

    def test_the_page_parsers_read_the_rendered_templates(self) -> None:
        case = str(uuid.uuid4())
        request = str(uuid.uuid4())
        self.assertEqual(
            live_web.queue_cases(f'<tr><td><a href="/cases/{case}">{case}</a></td><td>waiting_approval</td></tr>'),
            {case: "waiting_approval"},
        )
        self.assertEqual(
            live_web.inbox(f'Payment run (3 pending) <tr data-request="{request}">'),
            {"pending": [request], "payment_run_pending": 3},
        )
        self.assertEqual(
            live_web.payment_run_rows(f'<tr data-request="{request}" data-amount="5">'), {request: {"amount": "5"}}
        )
        self.assertEqual(
            live_web.footer(
                '<span id="build-id">b-1</span> <span id="commit">c-1</span> <span id="revision">r-1</span> '
                '<span id="image-digest-prefix">abc</span>'
            ),
            {"build_id": "b-1", "commit": "c-1", "revision": "r-1", "image_digest_prefix": "abc"},
        )

    def test_a_password_is_read_without_echo_and_never_empty(self) -> None:
        self.assertEqual(live_web.ask_password(lambda prompt: "typed", who="clerk"), "typed")
        with self.assertRaises(ValueError):
            live_web.ask_password(lambda prompt: "", who="clerk")

    def test_an_identity_token_must_have_the_shape_of_one(self) -> None:
        runner = FakeRunner(lambda argv: Outcome(0, "not-a-token\n", ""))
        self.assertIsNone(live_web.identity_token(runner, PROJECT, account=names.GATE, audience=url_of("desk")))
        good = FakeRunner(gcloud_answer())
        token = live_web.identity_token(good, PROJECT, account=names.GATE, audience=url_of("desk"))
        self.assertEqual(decode(str(token)), (names.service_account_email(names.GATE, PROJECT), url_of("desk")))
        self.assertIn("--include-email", good.calls[0])


class EdgesTests(unittest.TestCase):
    """Sign-in and the service identities on every deployed edge.

    Checks: T-GATE-40
    """

    def run_edges(self, **options: Any) -> tuple[dict[str, Any], Live, FakeServices]:
        services = FakeServices()
        impersonation = options.pop("impersonation", True)
        live_check = Live(PROJECT, FakeRunner(gcloud_answer(impersonation=impersonation)))
        record = live_edges.run_edges(
            live_check, services, clerk=CLERK, controller=CONTROLLER, sleep=lambda seconds: None, **options
        )
        return record, live_check, services

    def test_service_edges_pass_and_browser_edges_answer_303_where_401_or_403_is_required(self) -> None:
        record, _, _ = self.run_edges()
        criteria = by_id(record)
        for edge in live_edges.SERVICE_EDGES:
            for kind in ("accepted", "without_refused", "another_identity_refused"):
                self.assertTrue(criteria[f"{edge}_{kind}"]["passed"], f"{edge}_{kind}")
        for edge in live_edges.BROWSER_EDGES:
            self.assertTrue(criteria[f"{edge}_accepted"]["passed"], edge)
            self.assertFalse(criteria[f"{edge}_without_refused"]["passed"], edge)
            self.assertEqual(criteria[f"{edge}_without_refused"]["measured"]["statuses"], [303] * 10)
        self.assertTrue(criteria["refused_calls_change_no_rows"]["passed"])
        self.assertEqual(record["edges"]["clerk_to_desk"]["wrong_password_sign_in"]["refused_401"], 10)
        self.assertEqual(record["edges"]["gate_to_desk"]["accepted"]["statuses"], [404] * 10)
        self.assertFalse(record["passed"])

    def test_no_password_or_token_reaches_the_result(self) -> None:
        record, live_check, services = self.run_edges()
        text = written(record, live_check)
        for secret in (CLERK[1], CONTROLLER[1], "eyJhbGciOiJub25lIn0"):
            self.assertNotIn(secret, text)
        self.assertEqual(leaks(text, PROJECT, NUMBER), [])
        self.assertTrue(any(headers.get("Authorization") for _, _, headers, _ in services.sent))

    def test_without_impersonation_the_service_edges_are_not_measured(self) -> None:
        record, _, _ = self.run_edges(impersonation=False)
        criteria = by_id(record)
        self.assertIsNone(criteria["gate_to_desk_accepted"]["passed"])
        self.assertIn("roles/iam.serviceAccountTokenCreator", criteria["gate_to_desk_accepted"]["note"])
        self.assertTrue(criteria["gate_to_desk_without_refused"]["passed"])
        self.assertIsNone(criteria["scheduler_to_gate_another_identity_refused"]["passed"])

    def test_forced_scheduler_runs_measure_the_tick_edges_without_impersonation(self) -> None:
        record, live_check, _ = self.run_edges(impersonation=False, scheduler_runs=True)
        criteria = by_id(record)
        self.assertTrue(criteria["scheduler_to_desk_accepted"]["passed"])
        self.assertTrue(criteria["scheduler_to_gate_accepted"]["passed"])
        self.assertIsNone(criteria["gate_to_desk_accepted"]["passed"])
        runs = [command for command in live_check.runner.calls if command[:4] == ("gcloud", "scheduler", "jobs", "run")]  # type: ignore[attr-defined]
        self.assertEqual(len(runs), 20)


class FixturesTests(unittest.TestCase):
    """The deployed services refuse the committed fixture passwords.

    Checks: T-SAFE-22
    """

    def test_fixture_sign_ins_are_refused_deployed_and_accepted_under_compose(self) -> None:
        accounts = live_edges.fixture_accounts(ASSIGNMENT_ROOT)
        self.assertEqual(len(accounts), 2)
        self.assertTrue(all(account["matches_committed_hash"] for account in accounts))
        compose_users = {
            COMPOSE["desk"]: {a["username"]: a["password"] for a in accounts if a["table"] == "cases.clerk_users"},
            COMPOSE["gate"]: {
                a["username"]: a["password"] for a in accounts if a["table"] == "approvals.controller_users"
            },
        }
        services = FakeServices(
            users={
                url_of("desk"): {CLERK[0]: CLERK[1]},
                url_of("gate"): {CONTROLLER[0]: CONTROLLER[1]},
                **compose_users,
            }
        )
        live_check = Live(PROJECT, FakeRunner(gcloud_answer()))
        record = live_edges.run_fixtures(live_check, services, root=ASSIGNMENT_ROOT, compose=COMPOSE)
        criteria = by_id(record)
        self.assertTrue(record["passed"], criteria)
        self.assertEqual(criteria["fixture_sign_ins_refused"]["measured"]["of"], 4)
        self.assertEqual(criteria["fixture_sign_ins_refused"]["measured"]["sessions_issued"], 0)
        text = written(record, live_check)
        for account in accounts:
            self.assertNotIn(account["password"], text)

    def test_a_deployed_fixture_hash_fails_the_check(self) -> None:
        accounts = live_edges.fixture_accounts(ASSIGNMENT_ROOT)
        leaked = {url_of("desk"): {accounts[0]["username"]: accounts[0]["password"]}, url_of("gate"): {}}
        record = live_edges.run_fixtures(
            Live(PROJECT, FakeRunner(gcloud_answer())), FakeServices(users=leaked), root=ASSIGNMENT_ROOT
        )
        criteria = by_id(record)
        self.assertFalse(criteria["fixture_sign_ins_refused"]["passed"])
        self.assertEqual(criteria["fixture_sign_ins_refused"]["measured"]["sessions_issued"], 1)
        self.assertIsNone(criteria["compose_control"]["passed"])

    def test_the_hash_provenance_is_listed_value_free(self) -> None:
        runner = FakeRunner(gcloud_answer())
        provenance = live_edges.hash_provenance(Live(PROJECT, runner))
        self.assertEqual(provenance["migration_job_seed_users_from_secret"], names.SECRET_SIGN_IN_USERS)
        self.assertFalse(provenance["migrate_image_stages_a_users_file"])
        self.assertTrue(all("access" not in " ".join(command) for command in runner.calls))


class EndToEndTests(unittest.TestCase):
    """One clean invoice through desk and gate on the deployed topology.

    Checks: T-GATE-33
    """

    def test_the_invoice_is_paid_and_every_page_shows_the_build(self) -> None:
        services = FakeServices()
        live_check = Live(PROJECT, FakeRunner(gcloud_answer()))
        record = live_cases.run_e2e(
            live_check, services, clerk=CLERK, controller=CONTROLLER, sleep=lambda seconds: None
        )
        criteria = by_id(record)
        self.assertTrue(criteria["pages_show_build"]["passed"], criteria["pages_show_build"])
        self.assertTrue(criteria["health_shows_build"]["passed"], criteria["health_shows_build"])
        payment = criteria["one_payment_row_and_finalized_case"]
        self.assertIsNone(payment["passed"])
        self.assertEqual(payment["measured"]["case_status"], "finalized")
        self.assertIn("deploy.db_report,rows,--case,", record["follow_up"])
        self.assertEqual(record["steps"]["new_payment_run_requests"], 1)
        text = written(record, live_check)
        self.assertNotIn(CLERK[1], text)
        self.assertNotIn(CONTROLLER[1], text)

    def test_the_rows_report_settles_the_payment_count(self) -> None:
        case = str(uuid.uuid4())
        report = {
            "record": "a4-db-report/1",
            "ok": True,
            "mode": "rows",
            "case_id": case,
            "case": {"status": "finalized", "payments": 1, "decisions": 1},
            "totals": {"erp.payments": 1},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "rows.json"
            path.write_text(json.dumps(report), encoding="ascii")
            record = live_cases.run_rows(Live(PROJECT, FakeRunner(gcloud_answer())), case_id=case, rows_file=path)
            self.assertTrue(record["passed"])
            report["case"] = {"status": "finalized", "payments": 2}
            path.write_text(json.dumps(report), encoding="ascii")
            self.assertFalse(
                live_cases.run_rows(Live(PROJECT, FakeRunner(gcloud_answer())), case_id=case, rows_file=path)["passed"]
            )

    def test_a_refused_sign_in_sends_no_upload(self) -> None:
        services = FakeServices(users={url_of("desk"): {}, url_of("gate"): {}})
        record = live_cases.run_e2e(
            Live(PROJECT, FakeRunner(gcloud_answer())), services, clerk=CLERK, controller=CONTROLLER
        )
        self.assertFalse(any(url.endswith("/intake") for _, url, _, _ in services.sent))
        self.assertIsNone(by_id(record)["pages_show_build"]["passed"])


class A9Tests(unittest.TestCase):
    """Gate A-9 on the deployed skeleton: segment timings and the resume of killed requests.

    Checks: T-DEP-03
    """

    def run_a9(self, services: FakeServices, clock: FakeClock, **options: Any) -> dict[str, Any]:
        options.setdefault("kill_mode", "disconnect")
        with tempfile.TemporaryDirectory() as directory:
            tasks = live_cases.default_a9_tasks(6)
            reference = Path(directory) / "reference.json"
            reference.write_text(
                json.dumps({"tasks": [{"task_id": task, "intake_status": "waiting_approval"} for task in tasks]}),
                encoding="ascii",
            )
            return live_cases.run_a9(
                Live(PROJECT, FakeRunner(gcloud_answer())),
                services,
                clerk=CLERK,
                tasks=tasks,
                segments=3,
                kills=2,
                max_kill_attempts=3,
                reference=reference,
                sleep=clock.sleep,
                clock=clock.now,
                **options,
            )

    def test_segments_under_the_timeout_and_orphaned_cases_resumed_by_the_next_tick_pass(self) -> None:
        clock = FakeClock()
        record = self.run_a9(FakeServices(clock), clock)
        criteria = by_id(record)
        self.assertTrue(criteria["segments_under_timeout"]["passed"], criteria["segments_under_timeout"])
        self.assertEqual(criteria["segments_under_timeout"]["measured"]["desk_timeout_seconds"], 300)
        resumed = criteria["killed_cases_resumed"]
        self.assertTrue(resumed["passed"], resumed)
        self.assertEqual(resumed["measured"]["orphaned"], 2)
        self.assertTrue(all(row["orphan"] for row in resumed["measured"]["attempts"]))
        self.assertEqual(len(resumed["measured"]["tick"]["scheduler_ticks"]), 10)

    def test_a_tick_that_resumes_nothing_fails_the_second_criterion(self) -> None:
        clock = FakeClock()
        record = self.run_a9(FakeServices(clock, tick_resumes=False), clock)
        criteria = by_id(record)
        self.assertTrue(criteria["segments_under_timeout"]["passed"])
        self.assertFalse(criteria["killed_cases_resumed"]["passed"])

    def test_a_segment_that_finishes_despite_the_kill_does_not_count(self) -> None:
        clock = FakeClock()
        record = self.run_a9(FakeServices(clock, zombie=True), clock)
        resumed = by_id(record)["killed_cases_resumed"]
        self.assertIsNone(resumed["passed"])
        self.assertTrue(
            all(row["kind"].startswith("finished before the kill") for row in resumed["measured"]["attempts"])
        )

    def test_the_next_tick_is_the_next_five_minute_boundary(self) -> None:
        moment = datetime(2026, 11, 26, 10, 1, 30, tzinfo=UTC)
        self.assertEqual(live_cases.next_tick_after(moment), datetime(2026, 11, 26, 10, 5, tzinfo=UTC))
        self.assertEqual(
            live_cases.next_tick_after(datetime(2026, 11, 26, 10, 5, tzinfo=UTC)),
            datetime(2026, 11, 26, 10, 10, tzinfo=UTC),
        )

    def test_a9_needs_distinct_tasks_and_keeps_the_e2e_invoices_apart(self) -> None:
        tasks = live_cases.default_a9_tasks(30)
        self.assertEqual(len(set(tasks)), 30)
        self.assertFalse(set(tasks) & set(live_cases.E2E_TASKS))
        with self.assertRaises(ValueError):
            live_cases.run_a9(Live(PROJECT, FakeRunner(gcloud_answer())), FakeServices(), clerk=CLERK, tasks=tasks[:5])


class ReplaceKillTests(unittest.TestCase):
    """Gate A-9 with kills by instance replacement: new revision, traffic switch, tag, deletion, restore.

    Checks: T-DEP-03
    """

    def run_replace(
        self, services: FakeServices, cloud: FakeCloudRun, clock: FakeClock, **options: Any
    ) -> tuple[dict[str, Any], FakeRunner]:
        runner = FakeRunner(gcloud_answer(cloud=cloud))
        with tempfile.TemporaryDirectory() as directory:
            tasks = live_cases.default_a9_tasks(6)
            reference = Path(directory) / "reference.json"
            reference.write_text(
                json.dumps({"tasks": [{"task_id": task, "intake_status": "waiting_approval"} for task in tasks]}),
                encoding="ascii",
            )
            record = live_cases.run_a9(
                Live(PROJECT, runner),
                services,
                clerk=CLERK,
                tasks=tasks,
                segments=3,
                kills=2,
                max_kill_attempts=3,
                reference=reference,
                sleep=clock.sleep,
                clock=clock.now,
                **options,
            )
        return record, runner

    def revision_commands(self, runner: FakeRunner) -> list[tuple[str, ...]]:
        kinds = (("services", "update"), ("services", "update-traffic"), ("revisions", "delete"))
        return [command for command in runner.calls if command[:2] == ("gcloud", "run") and command[2:4] in kinds]

    def test_kills_that_orphan_are_resumed_by_the_tick_and_one_that_finished_does_not_count(self) -> None:
        clock = FakeClock()
        services = FakeServices(clock, behaviors=["finish", "orphan", "orphan"])
        cloud = FakeCloudRun(services, marker="probe-2")
        record, runner = self.run_replace(services, cloud, clock)
        resumed = by_id(record)["killed_cases_resumed"]
        self.assertTrue(resumed["passed"], resumed)
        attempts = resumed["measured"]["attempts"]
        self.assertEqual(len(attempts), 3)
        self.assertTrue(attempts[0]["kind"].startswith("finished before the kill"))
        self.assertFalse(attempts[0].get("orphan", False))
        self.assertEqual([row["kind"] for row in attempts[1:]], [live_cases.OPEN_AFTER_KILL] * 2)
        self.assertTrue(all(row["orphan"] and row["end_status"] == "waiting_approval" for row in attempts[1:]))
        self.assertEqual(attempts[1]["outcome"], {"answered": False, "error": "ConnectionResetError"})
        self.assertEqual(resumed["measured"]["finished_before_the_kill"], 1)
        # Every revision is recorded: 3 created and deleted by the kills, 1 created by the cleanup.
        actions = [(row["action"], row["attempt"]) for row in record["revisions"]]
        self.assertEqual(actions.count(("created", None)), 1)
        self.assertEqual(sum(1 for action, _ in actions if action == "deleted"), 3)
        self.assertEqual(
            record["restore"],
            {"latest_routing_restored": True, "marker_removed": True, "serving_after": cloud.revisions[-1]},
        )
        self.assertIsNone(cloud.marker)
        self.assertEqual(cloud.revisions, ["csci599-a4-desk-00004-r4", "csci599-a4-desk-00005-r5"])
        text = written(record, Live(PROJECT, runner, number=NUMBER, urls={"desk": url_of("desk")}))
        self.assertEqual(leaks(text, PROJECT, NUMBER), [])
        self.assertNotIn(CLERK[1], text)

    def test_the_commands_run_in_order_and_the_restore_comes_last(self) -> None:
        clock = FakeClock()
        services = FakeServices(clock, behaviors=["orphan", "orphan"])
        record, runner = self.run_replace(services, FakeCloudRun(services), clock)
        commands = self.revision_commands(runner)
        run_id = record["run_id"]
        tag = live_kill.tag_name(run_id, 1)
        first, second = "csci599-a4-desk-00001-aaa", "csci599-a4-desk-00002-r2"
        where = (f"--region={names.REGION}", f"--project={PROJECT}")
        self.assertEqual(
            commands[:3],
            [
                (
                    "gcloud",
                    "run",
                    "services",
                    "update",
                    names.DESK,
                    "--no-traffic",
                    f"--update-env-vars=A4_A9_KILL={run_id}-1",
                    *where,
                ),
                (
                    "gcloud",
                    "run",
                    "services",
                    "update-traffic",
                    names.DESK,
                    f"--to-revisions={second}=100",
                    f"--set-tags={tag}={first}",
                    *where,
                ),
                ("gcloud", "run", "revisions", "delete", first, *where, "--quiet"),
            ],
        )
        self.assertEqual(
            commands[-2:],
            [
                ("gcloud", "run", "services", "update-traffic", names.DESK, "--to-latest", *where),
                ("gcloud", "run", "services", "update", names.DESK, "--remove-env-vars=A4_A9_KILL", *where),
            ],
        )
        steps = [step["step"] for step in record["revision_steps"]]
        self.assertEqual(
            steps[:3],
            [
                "create a revision without traffic",
                "move the traffic and tag the old revision",
                "delete the old revision",
            ],
        )
        # Each traffic read comes before the step that depends on it.
        describes = [index for index, command in enumerate(runner.calls) if "status.traffic" in " ".join(command)]
        deletes = [index for index, command in enumerate(runner.calls) if command[2:4] == ("revisions", "delete")]
        self.assertTrue(all(any(d < delete for d in describes) for delete in deletes))
        self.assertTrue(live_kill.tag_name(run_id, 1).startswith("a9kill-"))

    def test_a_drained_request_and_a_kill_before_the_case_opened_are_not_orphans(self) -> None:
        clock = FakeClock()
        services = FakeServices(clock, behaviors=["drain", "early", "orphan"])
        record, _ = self.run_replace(services, FakeCloudRun(services), clock)
        attempts = by_id(record)["killed_cases_resumed"]["measured"]["attempts"]
        self.assertEqual(attempts[0]["kind"], live_cases.OPEN_AFTER_KILL)
        self.assertFalse(attempts[0]["orphan"])  # it left open 20 seconds after the kill, before any tick
        self.assertEqual(attempts[1]["kind"], "killed before a case opened")
        self.assertTrue(attempts[2]["orphan"])
        criterion = by_id(record)["killed_cases_resumed"]
        self.assertFalse(criterion["passed"])  # 1 orphan of the 2 required
        self.assertEqual(criterion["measured"]["orphaned"], 1)

    def test_the_restore_runs_in_a_finally_when_the_run_stops_with_an_exception(self) -> None:
        clock = FakeClock()
        services = FakeServices(clock, behaviors=["orphan"])
        services.fail_tag_sign_in = True
        cloud = FakeCloudRun(services, marker="probe-2")
        runner = FakeRunner(gcloud_answer(cloud=cloud))
        with self.assertRaises(RuntimeError):
            live_cases.run_a9(
                Live(PROJECT, runner),
                services,
                clerk=CLERK,
                tasks=live_cases.default_a9_tasks(6),
                segments=3,
                kills=2,
                max_kill_attempts=3,
                sleep=clock.sleep,
                clock=clock.now,
            )
        commands = self.revision_commands(runner)
        self.assertIn("--to-latest", commands[-2])
        self.assertIn("--remove-env-vars=A4_A9_KILL", commands[-1])
        self.assertIsNone(cloud.marker)
        self.assertTrue(any(entry.get("latestRevision") for entry in cloud.traffic))

    def test_the_cleanup_works_when_the_marker_is_absent(self) -> None:
        clock = FakeClock()
        services = FakeServices(clock)
        cloud = FakeCloudRun(services, marker=None, fail="--no-traffic")
        record, runner = self.run_replace(services, cloud, clock)
        attempts = by_id(record)["killed_cases_resumed"]["measured"]["attempts"]
        self.assertEqual(attempts, [attempts[0]])
        self.assertTrue(attempts[0]["kind"].startswith("not run: the new revision could not be created"))
        self.assertFalse(any(command[2:4] == ("revisions", "delete") for command in runner.calls))
        self.assertEqual(record["restore"]["marker_removed"], True)
        self.assertEqual(record["restore"]["latest_routing_restored"], True)
        self.assertIsNone(by_id(record)["killed_cases_resumed"]["passed"])

    def test_no_revision_is_deleted_unless_the_switch_left_it_without_traffic(self) -> None:
        clock = FakeClock()
        services = FakeServices(clock)
        record, runner = self.run_replace(services, FakeCloudRun(services, switch_moves=False), clock)
        attempts = by_id(record)["killed_cases_resumed"]["measured"]["attempts"]
        self.assertIn("does not serve 0 percent", attempts[0]["kind"])
        self.assertFalse(any(command[2:4] == ("revisions", "delete") for command in runner.calls))

    def test_the_kill_moves_later_after_an_early_kill_and_earlier_after_a_late_one(self) -> None:
        self.assertEqual(live_cases.next_limit(4.0, "killed before a case opened", 1.0, 6.0), 5.0)
        self.assertEqual(live_cases.next_limit(5.5, "killed before a case opened", 1.0, 6.0), 6.0)
        self.assertEqual(live_cases.next_limit(4.0, "finished before the kill (waiting_approval)", 1.0, 6.0), 3.0)
        self.assertEqual(live_cases.next_limit(1.0, "finished before the kill (parked)", 1.0, 6.0), 1.0)
        self.assertEqual(live_cases.next_limit(4.0, live_cases.OPEN_AFTER_KILL, 1.0, 6.0), 4.0)

    def test_a_case_that_left_open_before_the_logged_tick_is_not_resumed_by_it(self) -> None:
        row = {
            "kind": live_cases.OPEN_AFTER_KILL,
            "case_id": "c-1",
            "task_id": "dev-001",
            "killed_at_utc": "2026-11-26T10:02:00.000000Z",
            "first_tick_utc": "2026-11-26T10:05:00.000000Z",
            "left_open_at_utc": "2026-11-26T10:05:05.000000Z",
        }
        late_tick = datetime(2026, 11, 26, 10, 5, 20, tzinfo=UTC)
        orphans, resumed = live_cases.judge_orphans(
            [dict(row)], {"c-1": "waiting_approval"}, {"dev-001": "waiting_approval"}, [late_tick]
        )
        self.assertEqual((orphans, resumed), ([], []))
        orphans, resumed = live_cases.judge_orphans(
            [dict(row)],
            {"c-1": "waiting_approval"},
            {"dev-001": "waiting_approval"},
            [datetime(2026, 11, 26, 10, 5, 1, tzinfo=UTC)],
        )
        self.assertEqual(len(resumed), 1)
        orphans, resumed = live_cases.judge_orphans(
            [dict(row)],
            {"c-1": "parked"},
            {"dev-001": "waiting_approval"},
            [datetime(2026, 11, 26, 10, 5, 1, tzinfo=UTC)],
        )
        self.assertEqual((len(orphans), len(resumed)), (1, 0))

    def test_a_tag_name_is_valid_traffic_tag_syntax(self) -> None:
        for attempt in (1, 10):
            tag = live_kill.tag_name("live-a9-0123456789ab", attempt)
            self.assertRegex(tag, r"^[a-z][a-z0-9-]{0,45}$")
        self.assertEqual(live_kill.tag_name("live-a9-0123456789ab", 3), "a9kill-6789ab-3")


class OwnerCommandTests(unittest.TestCase):
    """The owner's subcommands ask before sending and read passwords only from the prompt.

    Checks: T-GATE-40, T-GATE-33, T-DEP-03
    """

    def test_a_no_at_the_prompt_sends_nothing(self) -> None:
        services = FakeServices()
        runner = FakeRunner(gcloud_answer())
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            status = live.main(
                [
                    "e2e",
                    "--project",
                    PROJECT,
                    "--out",
                    str(Path(directory) / "e2e.json"),
                    "--clerk-user",
                    CLERK[0],
                    "--controller-user",
                    CONTROLLER[0],
                ],
                runner=runner,
                transport=services,
                password_prompt=lambda prompt: self.fail("no password may be asked before the yes"),
                ask=lambda prompt: "n",
            )
        self.assertEqual(status, 1)
        self.assertEqual(services.sent, [])

    def test_an_empty_user_name_is_asked_for_instead_of_sent(self) -> None:
        services = FakeServices()
        asked: list[str] = []

        def ask(text: str) -> str:
            asked.append(text)
            return {"User name of the clerk: ": CLERK[0], "User name of the controller: ": CONTROLLER[0]}.get(text, "y")

        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            live.main(
                ["e2e", "--project", PROJECT, "--out", str(Path(directory) / "e2e.json"), "--clerk-user", ""],
                runner=FakeRunner(gcloud_answer()),
                transport=services,
                password_prompt=lambda text: CLERK[1] if "clerk" in text else CONTROLLER[1],
                ask=ask,
            )
        self.assertIn("User name of the clerk: ", asked)
        self.assertIn("User name of the controller: ", asked)
        logins = [body for method, url, _, body in services.sent if url.endswith("/login") and method == "POST"]
        self.assertTrue(logins)
        self.assertTrue(all(b"username=&" not in (body or b"") for body in logins))

    def test_the_a9_prompt_names_the_revision_changes_and_a_no_changes_nothing(self) -> None:
        services = FakeServices()
        cloud = FakeCloudRun(services)
        runner = FakeRunner(gcloud_answer(cloud=cloud))
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(output):
            status = live.main(
                ["a9", "--project", PROJECT, "--out", str(Path(directory) / "a9.json"), "--clerk-user", CLERK[0]],
                runner=runner,
                transport=services,
                password_prompt=lambda prompt: self.fail("no password may be asked before the yes"),
                ask=lambda prompt: "n",
            )
        self.assertEqual(status, 1)
        text = output.getvalue()
        for phrase in ("creates up to 10 desk revisions", "deletes up to 10", "restores latest routing", "A4_A9_KILL"):
            self.assertIn(phrase, text)
        self.assertEqual(runner.calls, [])
        self.assertEqual(services.sent, [])

    def test_edges_takes_the_passwords_from_the_prompt_and_writes_a_redacted_result(self) -> None:
        services = FakeServices()
        prompts: list[str] = []

        def prompt(text: str) -> str:
            prompts.append(text)
            return CLERK[1] if "clerk" in text else CONTROLLER[1]

        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stdout(io.StringIO()):
            out = Path(directory) / "edges.json"
            status = live.main(
                [
                    "edges",
                    "--project",
                    PROJECT,
                    "--out",
                    str(out),
                    "--clerk-user",
                    CLERK[0],
                    "--controller-user",
                    CONTROLLER[0],
                    "--yes",
                ],
                runner=FakeRunner(gcloud_answer()),
                transport=services,
                password_prompt=prompt,
            )
            text = out.read_text(encoding="ascii")
        self.assertEqual(status, 3)  # written, not passed: the browser edges answer 303
        self.assertEqual(len(prompts), 2)
        self.assertNotIn(CLERK[1], text)
        self.assertEqual(leaks(text, PROJECT, NUMBER), [])


if __name__ == "__main__":
    unittest.main()
