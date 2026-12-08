"""The headless demo driver: plays the storyboard of the demo video beat by beat and logs every run.

Prepares checks T-GATE-81 (one beat per storyboard segment, n of n, and the routes the driver called), T-GATE-82
(full storyboard runs, at least 19 of 20 passing, with run, beat, verdict, commit and image digests in every log)
and T-GATE-83 (three timed runs of 480 to 570 s, each segment the longer of its beat less its labelled model-wait
cuts and its measured narration: the owner's timed reading or, by ADR 0173, the length of its TTS audio). This
module is the framework only: the content of each beat (selectors, scripted model-double replies, the database
queries) is registered later, after M9 has fixed the pages, so a live run has not been made yet and every beat
without registered content is reported as `not implemented`, never as a pass.

    python -m evals.release.demo_driver beats [--storyboard PATH] [--cut N --cut-reason TEXT]
    python -m evals.release.demo_driver run --out DIR --run-id ID --rc FILE --browser PATH \
        --service desk=URL --service gate=URL [--service counterparty=URL] [--content MODULE] \
        [--cut N --cut-reason TEXT] [--stop-on-failure]
    python -m evals.release.demo_driver summary --runs FILE [FILE ...] --rc FILE --pinned-model ID --out FILE
    python -m evals.release.demo_driver timed --runs FILE [FILE ...] --narration FILE --rc FILE \
        --pinned-model ID --out FILE

Beats. `docs/storyboard.md` holds one table row per segment (`| Beat N | m:ss to m:ss | feature | what is shown |`);
the driver plays exactly those beats in order. A beat is removed only by a parameter (`--cut 4` with a reason, as
ADR 0004 rule 4 cuts the A2A beat when that feature is not claimed), never by editing this code; the log names the
cut beats and the storyboard's SHA-256.

Content. A Registry maps a beat id (`beat-N`) to a callable that takes a BeatContext and returns its assertions,
each a page or database assertion with a name, a pass flag and a detail. A content module for `run` exposes
REGISTRY and may expose `database_reader(env)` and `model_call_reader(env)`. Beat content reaches the services
only through the context (open, submit, click, fetch, call), so that every HTTP route the driver called is logged
by method, service label and path, for the route-coverage part of T-GATE-81. A beat that returns no assertion
fails; a beat that raises is recorded as `error` and stops the run: the storyboard is one sequence, so later beats
are recorded as `not run` (a failed assertion does not stop the run unless --stop-on-failure is given). A run
passes only if every beat passes. Beats hand values on (case ids, request ids) through the stage's memo, one per
run, and know the run id (BeatContext.run_id).

Pending database assertions. Where the database is reachable only at a cost (the deployed release candidate, read
through executions of the migration job), a beat may return pending database assertions (pending_assertion: a name
and a callable that returns the Assertion). Such a beat is `pending` until the last beat has played; then every
pending assertion is decided, in beat order, and each beat's verdict is set from all its assertions (a callable that
raises gives a failed assertion with the error). The content batches its reads behind those callables, so the first
one decided may run them all. A beat with a failed page assertion fails at once, whatever is pending.

Run log. One JSON file per run, `<out>/<run id>.json`, schema a4-demo-run/1: the run id, the commit and image
digests of the release-candidate record (a4-rc-record/1, read as JSON: rc_record.py is not imported, since its
deploy.cloud imports reach src/ through deploy/build_context.py), the storyboard (path, SHA-256, segments, cut
beats), per beat its start and end (monotonic seconds and UTC), seconds, verdict, assertions, end-of-beat screenshot
(a path relative to the output folder), each model-wait cut with the trace reference of the wait it removes and its
seconds, and the routes it called; the model-call records (call, model, mode) when a reader is supplied. Before
writing, values under password, cookie, token, secret and authorization keys, form tokens, bearer tokens, cookie
headers and every secret value the run knows (the sign-in passwords, each cookie it set) are replaced, then the
service URLs and hosts (where a deployed address would carry the project number), local paths and personal addresses
(deploy/cloud/records.py; long digit runs are kept, since commit ids and digests hold them); the file is new, ASCII,
and refused when a credential shape remains.

summary (T-GATE-82) reads N run logs: passes of N, per beat passes, and whether at least 19 of 20 runs pass with
the commit and image digests of the release-candidate record and every model-call record naming the pinned model
in mode live. The cold-start option of T-GATE-82 is read from the deploy record or the idle-time measurement and
is listed as open here. timed (T-GATE-83) reads the timed run logs and the measured narration (schema
a4-narration-timing/1: segments of beat id and seconds; the owner's timed reading or, by ADR 0173, the measured
length of each segment's text-to-speech audio file), kept with its SHA-256; narration seconds are never computed
from a word rate.

The driver imports no src/ module (check T-FEAT-04): deploy.headless drives Chrome and evals.harness.web signs in,
imported only by `run`. Exit status: 0 pass, 1 fail, 2 bad input.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy.cloud import records  # noqa: E402
from deploy.m8_live import criterion  # noqa: E402

STORYBOARD = ASSIGNMENT / "docs" / "storyboard.md"
RUN_SCHEMA = "a4-demo-run/1"
SUMMARY_SCHEMA = "a4-demo-summary/1"
TIMED_SCHEMA = "a4-demo-timed/1"
NARRATION_SCHEMA = "a4-narration-timing/1"
PASS = "pass"
FAIL = "fail"
NOT_IMPLEMENTED = "not implemented"
ERROR = "error"
NOT_RUN = "not run"
PENDING = "pending"
PAGE = "page"
DATABASE = "database"
LIVE_MODE = "live"
# T-GATE-82: at least 19 of 20 full runs pass. T-GATE-83: 3 of 3 timed runs last 480 to 570 s.
REQUIRED_RUNS = 20
REQUIRED_PASSES = 19
TIMED_RUNS = 3
TIMED_LOW_SECONDS = 480.0
TIMED_HIGH_SECONDS = 570.0
REDACTED = "[redacted]"
# A secret shorter than this cannot be replaced without mangling the log; every password here is longer.
MIN_SECRET_LENGTH = 4
MESSAGE_LIMIT = 500
# The sign-in variables of the harness (deploy/m8_live.py names the same ones): user name and password per role.
CREDENTIALS: dict[str, tuple[str, str, str]] = {
    "clerk": ("desk", "A4_HARNESS_CLERK", "A4_HARNESS_CLERK_PASSWORD"),
    "controller": ("gate", "A4_HARNESS_CONTROLLER", "A4_HARNESS_CONTROLLER_PASSWORD"),
}

_ROW = re.compile(r"^\|\s*Beat\s+(\d+)\s*\|\s*(\d+):([0-5]\d)\s+to\s+(\d+):([0-5]\d)\s*\|([^|]*)\|([^|]*)\|$")
_BEAT_ID = re.compile(r"beat-([1-9]\d{0,2})", re.ASCII)
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", re.ASCII)
_SHOT_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,39}", re.ASCII)
_LABEL = re.compile(r"[a-z][a-z0-9-]{0,31}", re.ASCII)
_SECRET_KEY = re.compile(r"(?:^|[_-])(?:password|passwd|cookie|cookies|token|secret|authorization|csrf)$", re.I)
_TEXT_PATTERNS = (
    (re.compile(r'(name="form_token"\s+value=")[^"]*'), rf"\g<1>{REDACTED}"),
    (re.compile(r'("form_token"\s*:\s*")[^"]*'), rf"\g<1>{REDACTED}"),
    (re.compile(r"(form_token=)[^&\s\"']+"), rf"\g<1>{REDACTED}"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"), rf"\g<1>{REDACTED}"),
    (re.compile(r"(?im)^((?:set-)?cookie:\s*).*$"), rf"\g<1>{REDACTED}"),
)


class StoryboardError(ValueError):
    """The storyboard table cannot be read as consecutive timed beats, or a cut names no beat."""


class DriverError(RuntimeError):
    """Beat content used the context wrongly, or an input of the driver is unusable."""


# ---------------------------------------------------------------------------------------------------------
# The storyboard


@dataclass(frozen=True)
class Beat:
    number: int
    start_seconds: int
    end_seconds: int
    title: str  # the feature named on screen
    shown: str  # what is shown

    @property
    def id(self) -> str:
        return f"beat-{self.number}"

    @property
    def planned_seconds(self) -> int:
        return self.end_seconds - self.start_seconds

    def as_json(self) -> dict[str, Any]:
        return {
            "beat": self.id,
            "number": self.number,
            "title": self.title,
            "shown": self.shown,
            "start_seconds": self.start_seconds,
            "end_seconds": self.end_seconds,
            "planned_seconds": self.planned_seconds,
        }


@dataclass(frozen=True)
class Storyboard:
    beats: tuple[Beat, ...]  # the beats the driver plays, in order
    cut: tuple[Beat, ...]  # the beats a parameter removed
    cut_reason: str
    sha256: str
    source: str
    segments: int  # the rows of the storyboard table

    def as_json(self) -> dict[str, Any]:
        return {
            "path": self.source,
            "sha256": self.sha256,
            "segments": self.segments,
            "played": [beat.id for beat in self.beats],
            "cut": [{"beat": beat.id, "planned_seconds": beat.planned_seconds} for beat in self.cut],
            "cut_reason": self.cut_reason or None,
        }


def parse_storyboard(text: str) -> list[Beat]:
    """Every `| Beat N | m:ss to m:ss | feature | shown |` row, checked to be numbered 1 to n and contiguous in time."""
    beats: list[Beat] = []
    for line in text.splitlines():
        match = _ROW.match(line.strip())
        if match is None:
            continue
        number, m1, s1, m2, s2 = (int(match.group(index)) for index in range(1, 6))
        beats.append(Beat(number, m1 * 60 + s1, m2 * 60 + s2, match.group(6).strip(), match.group(7).strip()))
    if not beats:
        raise StoryboardError("the storyboard holds no beat row")
    for index, beat in enumerate(beats):
        if beat.number != index + 1:
            raise StoryboardError(f"beat rows must be numbered 1 to n in order; row {index + 1} is beat {beat.number}")
        if beat.end_seconds <= beat.start_seconds:
            raise StoryboardError(f"{beat.id} ends before it starts")
        if index and beat.start_seconds != beats[index - 1].end_seconds:
            raise StoryboardError(f"{beat.id} does not start where {beats[index - 1].id} ends")
    return beats


def load_storyboard(path: Path = STORYBOARD, *, cut: Collection[int] = (), cut_reason: str = "") -> Storyboard:
    """The storyboard's beats less the ones the cut parameter names; a cut needs its reason."""
    data = path.read_bytes()
    beats = parse_storyboard(data.decode("utf-8"))
    numbers = {beat.number for beat in beats}
    unknown = sorted(set(cut) - numbers)
    if unknown:
        raise StoryboardError(f"the cut names beats the storyboard does not hold: {unknown}")
    if cut and not cut_reason.strip():
        raise StoryboardError("a cut beat needs its reason (for example ADR 0004 rule 4)")
    try:
        source = path.resolve().relative_to(ASSIGNMENT).as_posix()
    except ValueError:
        source = path.name
    return Storyboard(
        beats=tuple(beat for beat in beats if beat.number not in cut),
        cut=tuple(beat for beat in beats if beat.number in cut),
        cut_reason=cut_reason.strip(),
        sha256=hashlib.sha256(data).hexdigest(),
        source=source,
        segments=len(beats),
    )


# ---------------------------------------------------------------------------------------------------------
# Assertions, content and the context a beat works in


@dataclass(frozen=True)
class Assertion:
    kind: str  # PAGE or DATABASE
    name: str
    passed: bool
    detail: Any = None

    def as_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "name": self.name, "passed": self.passed, "detail": self.detail}


def page_assertion(name: str, passed: bool, detail: Any = None) -> Assertion:
    return Assertion(PAGE, name, bool(passed), detail)


def database_assertion(name: str, passed: bool, detail: Any = None) -> Assertion:
    return Assertion(DATABASE, name, bool(passed), detail)


@dataclass(frozen=True)
class Pending:
    """A database assertion decided after the last beat: decide() returns it (see the module docstring)."""

    name: str
    decide: Callable[[], Assertion]


def pending_assertion(name: str, decide: Callable[[], Assertion]) -> Pending:
    return Pending(name, decide)


class PageSession(Protocol):
    """What the driver uses of deploy.headless.Session."""

    def open(self, url: str, settle_seconds: float = ...) -> int | None: ...
    def submit(self, form_id: str, settle_seconds: float = ...) -> int | None: ...
    def click(self, selector: str, settle_seconds: float = ...) -> int | None: ...
    def fetch(self, path: str, form: Mapping[str, str]) -> dict[str, Any]: ...
    def dom(self) -> str: ...
    def evaluate(self, expression: str) -> Any: ...
    def screenshot(self, path: Path) -> None: ...
    def send(self, method: str, params: Mapping[str, Any] | None = ..., timeout: float = ...) -> dict[str, Any]: ...
    def set_cookie(self, url: str, name: str, value: str) -> None: ...


# (SQL, parameters) -> rows, for database assertions; () -> model-call records with call, model and mode.
DatabaseReader = Callable[[str, Sequence[Any]], list[dict[str, Any]]]
ModelCallReader = Callable[[], Sequence[Mapping[str, Any]]]


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


@dataclass(frozen=True)
class Clock:
    monotonic: Callable[[], float] = time.monotonic
    utc: Callable[[], dt.datetime] = _utc_now


def utc_text(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Stage:
    """What the beats work on: the page session, the services' base URLs by label, signed-in HTTP clients by label
    (each with a `request(method, path, **kwargs)` method, as httpx.Client has), the database reader, the
    model-call reader, the secret values the log must never hold, and the memo in which beats hand values on to later
    beats of the same run (never written to the log)."""

    session: PageSession | None = None
    services: Mapping[str, str] = field(default_factory=dict)
    clients: Mapping[str, Any] = field(default_factory=dict)
    database: DatabaseReader | None = None
    model_calls: ModelCallReader | None = None
    secrets: Collection[str] = ()
    memo: dict[str, Any] = field(default_factory=dict)


class BeatContext:
    """The one way beat content reaches the services: every call is logged as a route."""

    def __init__(self, beat: Beat, stage: Stage, shots: Path, prefix: str, clock: Clock, secrets: set[str]) -> None:
        self.beat = beat
        self.stage = stage
        self.clock = clock
        self.run_id = prefix
        self.memo = stage.memo
        self.database = stage.database
        self.routes: list[dict[str, Any]] = []
        self.cuts: list[dict[str, Any]] = []
        self.screenshots: list[str] = []
        self._shots = shots
        self._prefix = prefix
        self._secrets = secrets

    @property
    def session(self) -> PageSession:
        if self.stage.session is None:
            raise DriverError("this run has no page session")
        return self.stage.session

    def add_secret(self, value: str) -> None:
        """A value the log must never hold, such as a cookie the content read."""
        if value:
            self._secrets.add(value)

    def url(self, service: str, path: str) -> str:
        base = self.stage.services.get(service)
        if base is None:
            raise DriverError(f"no service {service!r} in this run")
        if not path.startswith("/"):
            raise DriverError("a path starts with /")
        return base.rstrip("/") + path

    def _record(self, method: str, url: str, via: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        service = "other"
        for label, base in self.stage.services.items():
            base_parts = urlsplit(base)
            if f"{base_parts.scheme}://{base_parts.netloc}" == origin:
                service = label
                break
        self.routes.append(
            {
                "method": method.upper(),
                "service": service,
                "path": parts.path or "/",
                "query": bool(parts.query),
                "via": via,
            }
        )

    def open(self, service: str, path: str) -> int | None:
        url = self.url(service, path)
        self._record("GET", url, "navigate")
        return self.session.open(url)

    def submit(self, form_id: str) -> int | None:
        """Submits a form of the page as a click would; the route is the form's method and resolved action."""
        target = self.session.evaluate(
            f"(function () {{ const f = document.getElementById({json.dumps(form_id)});"
            " return f ? [f.method || 'get', new URL(f.action, location.href).href] : null; })()"
        )
        if not (isinstance(target, list) and len(target) == 2 and all(isinstance(item, str) for item in target)):
            raise DriverError(f"the page has no form {form_id}")
        self._record(target[0], target[1], "submit")
        return self.session.submit(form_id)

    def click(self, selector: str) -> int | None:
        """Clicks the one link the selector names; the route is the link's resolved address."""
        target = self.session.evaluate(
            f"(function () {{ const a = document.querySelectorAll({json.dumps(selector)});"
            " return a.length === 1 && a[0].href ? new URL(a[0].href, location.href).href : null; })()"
        )
        if not isinstance(target, str):
            raise DriverError(f"the page has no single link for {selector}")
        self._record("GET", target, "click")
        return self.session.click(selector)

    def fetch(self, path: str, form: Mapping[str, str]) -> dict[str, Any]:
        """A POST from the page's own script, resolved against the page's address."""
        target = self.session.evaluate(f"new URL({json.dumps(path)}, location.href).href")
        if not isinstance(target, str):
            raise DriverError("the page has no address")
        self._record("POST", target, "fetch")
        return self.session.fetch(path, form)

    def call(self, client: str, method: str, path: str, **kwargs: Any) -> Any:
        """A request of a signed-in client (labelled by role, as clerk or controller) to a path of its service."""
        http = self.stage.clients.get(client)
        if http is None:
            raise DriverError(f"no signed-in client {client!r} in this run")
        service = CREDENTIALS[client][0] if client in CREDENTIALS else client
        self._record(method, self.url(service, path), "client")
        return http.request(method, path, **kwargs)

    def set_cookie(self, service: str, name: str, value: str) -> None:
        """Gives the page a cookie of a service; the value becomes a secret of the run."""
        self.add_secret(value)
        self.session.set_cookie(self.url(service, "/"), name, value)

    def cut(self, trace: str, seconds: float, label: str) -> None:
        """A model wait cut from the video: the trace reference of the wait (a model call id), seconds and label."""
        if not isinstance(trace, str) or not trace.strip():
            raise DriverError("a cut names the trace record of the model wait it removes")
        if not isinstance(seconds, int | float) or not math.isfinite(seconds) or seconds <= 0:
            raise DriverError("a cut lasts a positive number of seconds")
        if not label.strip():
            raise DriverError("a cut carries its on-screen label")
        self.cuts.append({"trace": trace.strip(), "seconds": round(float(seconds), 3), "label": label.strip()})

    def screenshot(self, name: str) -> str:
        """A PNG of the page under the run's folder; returns its path relative to the output folder."""
        if not _SHOT_NAME.fullmatch(name):
            raise DriverError("a screenshot name is lower-case letters, digits and '-'")
        path = self._shots / f"{self.beat.id}-{name}.png"
        if path.exists():
            raise DriverError(f"the screenshot {path.name} exists")
        self._shots.mkdir(parents=True, exist_ok=True)
        self.session.screenshot(path)
        relative = f"{self._prefix}/{path.name}"
        self.screenshots.append(relative)
        return relative


BeatContent = Callable[[BeatContext], Sequence[Assertion | Pending]]


class Registry:
    """The content of each beat, by beat id; a beat without content is reported as not implemented."""

    def __init__(self) -> None:
        self._content: dict[str, BeatContent] = {}

    def add(self, beat_id: str, content: BeatContent) -> None:
        if not _BEAT_ID.fullmatch(beat_id):
            raise DriverError(f"{beat_id!r} is not a beat id (beat-N)")
        if beat_id in self._content:
            raise DriverError(f"{beat_id} already has content")
        self._content[beat_id] = content

    def beat(self, beat_id: str) -> Callable[[BeatContent], BeatContent]:
        """A decorator form of add."""

        def register(content: BeatContent) -> BeatContent:
            self.add(beat_id, content)
            return content

        return register

    def get(self, beat_id: str) -> BeatContent | None:
        return self._content.get(beat_id)

    def ids(self) -> list[str]:
        return sorted(self._content, key=lambda item: int(item.split("-")[1]))


# ---------------------------------------------------------------------------------------------------------
# Redaction and writing


def scrub(data: Any) -> Any:
    """Values under secret-named keys, form tokens, bearer tokens and cookie headers replaced, at any depth."""
    if isinstance(data, str):
        for pattern, replacement in _TEXT_PATTERNS:
            data = pattern.sub(replacement, data)
        return data
    if isinstance(data, Mapping):
        return {
            str(key): REDACTED if _SECRET_KEY.search(str(key)) and item is not None else scrub(item)
            for key, item in data.items()
        }
    if isinstance(data, list | tuple):
        return [scrub(item) for item in data]
    return data


def log_redactor(services: Mapping[str, str], secrets: Iterable[str]) -> records.Redactor:
    """Every known secret value, then the service URLs and hosts, local paths and personal addresses. Digit runs are
    kept: a commit id, an image digest or a trace id may hold ten digits in a row."""
    replacements = {value: REDACTED for value in secrets if len(value) >= MIN_SECRET_LENGTH}
    for label, url in services.items():
        replacements[url.rstrip("/")] = f"<{label}-url>"
        replacements[urlsplit(url).netloc] = f"<{label}-host>"
    return records.Redactor(replacements)


def write_json(path: Path, document: Mapping[str, Any], redactor: records.Redactor | None = None) -> None:
    """A new ASCII JSON file, scrubbed and redacted; never overwrites."""
    records.write_record(path, scrub(document), redactor or records.Redactor({}))


def _message(error: BaseException) -> str:
    return str(error)[:MESSAGE_LIMIT]


# ---------------------------------------------------------------------------------------------------------
# The release-candidate identity


def rc_identity(rc: Mapping[str, Any]) -> tuple[str | None, list[dict[str, str]] | None]:
    """The commit and the image digests of a release-candidate record (schema a4-rc-record/1 of
    evals/release/rc_record.py, read here without importing it): `commit`, and `images`, a list of objects with
    `service` and `digest` among other fields. The digests come back as service and digest, sorted by service."""
    commit = rc.get("commit")
    digests = rc.get("images")
    found: list[dict[str, str]] | None = None
    if isinstance(digests, list) and all(
        isinstance(item, Mapping) and isinstance(item.get("service"), str) and isinstance(item.get("digest"), str)
        for item in digests
    ):
        found = sorted(
            ({"service": str(item["service"]), "digest": str(item["digest"])} for item in digests),
            key=lambda item: item["service"],
        )
    return (commit if isinstance(commit, str) and commit else None), found


# ---------------------------------------------------------------------------------------------------------
# One run


def _beat_entry(beat: Beat, verdict: str, **fields: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "beat": beat.id,
        "number": beat.number,
        "title": beat.title,
        "planned_seconds": beat.planned_seconds,
        "verdict": verdict,
        "start_monotonic": None,
        "end_monotonic": None,
        "started_at_utc": None,
        "finished_at_utc": None,
        "seconds": None,
        "assertions": [],
        "pending": 0,
        "screenshot": None,
        "screenshots": [],
        "cuts": [],
        "routes": [],
    }
    entry.update(fields)
    return entry


def _assertions(returned: Any) -> tuple[list[Assertion], list[Pending]]:
    if not isinstance(returned, list | tuple) or not all(isinstance(item, Assertion | Pending) for item in returned):
        raise DriverError("beat content returns a list of assertions")
    return [item for item in returned if isinstance(item, Assertion)], [
        item for item in returned if isinstance(item, Pending)
    ]


def _verdict(assertions: Sequence[Assertion], pending: int) -> tuple[str, str | None]:
    if not assertions and not pending:
        return FAIL, "the beat returned no assertion"
    if not all(item.passed for item in assertions):
        return FAIL, "an assertion failed"
    if pending:
        return PENDING, "database assertions are decided after the last beat"
    return PASS, None


def _decide(pending: Pending) -> Assertion:
    """A pending assertion decided; one whose callable raises, or returns no Assertion, fails with the reason."""
    try:
        decided: Any = pending.decide()
    except Exception as error:
        return database_assertion(pending.name, False, {"error": f"{type(error).__name__}: {_message(error)}"})
    if isinstance(decided, Assertion):
        return decided
    return database_assertion(pending.name, False, {"error": "the pending assertion decided nothing"})


def settle(entries: list[dict[str, Any]], pending: Mapping[str, list[Pending]]) -> int:
    """Decides every pending assertion, in beat order, and sets each such beat's verdict from all its assertions;
    returns the number decided."""
    decided = 0
    for entry in entries:
        items = pending.get(entry["beat"]) or []
        if not items:
            continue
        results = [_decide(item) for item in items]
        decided += len(results)
        entry["assertions"] = [*entry["assertions"], *(item.as_json() for item in results)]
        entry["pending"] = 0
        if entry["verdict"] == PENDING:
            failed = not all(item["passed"] for item in entry["assertions"])
            entry["verdict"], entry["reason"] = (FAIL, "an assertion failed") if failed else (PASS, None)
    return decided


def _model_calls(reader: ModelCallReader | None) -> tuple[list[dict[str, Any]] | None, str | None]:
    if reader is None:
        return None, None
    try:
        rows = list(reader())
    except Exception as error:
        return None, f"{type(error).__name__}: {_message(error)}"
    calls = [{"call": row.get("call"), "model": row.get("model"), "mode": row.get("mode")} for row in rows]
    return calls, None


def run_storyboard(
    storyboard: Storyboard,
    registry: Registry,
    stage: Stage,
    *,
    out: Path,
    run_id: str,
    rc: Mapping[str, Any],
    clock: Clock | None = None,
    stop_on_failure: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Plays every beat in order and writes the run log `<out>/<run id>.json`; returns its path and the log as
    written. An error stops the run (later beats `not run`); a failure stops it only with stop_on_failure."""
    if not _RUN_ID.fullmatch(run_id):
        raise DriverError("a run id is letters, digits, '.', '_' and '-' (1 to 64)")
    log_path = out / f"{run_id}.json"
    if log_path.exists():
        raise DriverError(f"the run log {log_path.name} exists")
    clock = clock or Clock()
    secrets = {value for value in stage.secrets if value}
    played = {beat.id for beat in storyboard.beats}
    cut = {beat.id for beat in storyboard.cut}
    unknown = [beat_id for beat_id in registry.ids() if beat_id not in played | cut]
    commit, digests = rc_identity(rc)
    run_start_m, run_start_u = clock.monotonic(), clock.utc()
    entries: list[dict[str, Any]] = []
    waiting: dict[str, list[Pending]] = {}
    stopped = False
    for beat in storyboard.beats:
        if stopped:
            entries.append(_beat_entry(beat, NOT_RUN, reason="an earlier beat stopped the run"))
            continue
        content = registry.get(beat.id)
        if content is None:
            entries.append(_beat_entry(beat, NOT_IMPLEMENTED, reason="no content is registered for this beat"))
            continue
        context = BeatContext(beat, stage, out / run_id, run_id, clock, secrets)
        start_m, start_u = clock.monotonic(), clock.utc()
        assertions: list[Assertion] = []
        pending: list[Pending] = []
        error: dict[str, str] | None = None
        try:
            assertions, pending = _assertions(content(context))
        except Exception as caught:
            error = {"type": type(caught).__name__, "message": _message(caught)}
        end_m, end_u = clock.monotonic(), clock.utc()
        verdict: str
        reason: str | None
        if error is not None:
            verdict, reason = ERROR, "the beat raised an exception"
            pending = []
        else:
            verdict, reason = _verdict(assertions, len(pending))
        if pending:
            waiting[beat.id] = pending
        shot: str | None = None
        shot_error: str | None = None
        if stage.session is not None:
            try:
                shot = context.screenshot("end")
            except Exception as caught:
                shot_error = f"{type(caught).__name__}: {_message(caught)}"
        entries.append(
            _beat_entry(
                beat,
                verdict,
                reason=reason,
                error=error,
                start_monotonic=round(start_m, 3),
                end_monotonic=round(end_m, 3),
                started_at_utc=utc_text(start_u),
                finished_at_utc=utc_text(end_u),
                seconds=round(end_m - start_m, 3),
                assertions=[item.as_json() for item in assertions],
                pending=len(pending),
                screenshot=shot,
                screenshot_error=shot_error,
                screenshots=[path for path in context.screenshots if path != shot],
                cuts=context.cuts,
                routes=context.routes,
            )
        )
        if verdict == ERROR or (verdict == FAIL and stop_on_failure):
            stopped = True
    settle_start_m, settle_start_u = clock.monotonic(), clock.utc()
    decided = settle(entries, waiting)
    settle_seconds = round(clock.monotonic() - settle_start_m, 3)
    calls, calls_error = _model_calls(stage.model_calls)
    run_end_m, run_end_u = clock.monotonic(), clock.utc()
    routes = sorted(
        {(route["method"], route["service"], route["path"]) for entry in entries for route in entry["routes"]}
    )
    passed = bool(entries) and not unknown and all(entry["verdict"] == PASS for entry in entries)
    log: dict[str, Any] = {
        "schema": RUN_SCHEMA,
        "run": run_id,
        "commit": commit,
        "image_digests": digests,
        "storyboard": storyboard.as_json(),
        "started_at_utc": utc_text(run_start_u),
        "finished_at_utc": utc_text(run_end_u),
        "seconds": round(run_end_m - run_start_m, 3),
        "beats": entries,
        "beats_passed": sum(entry["verdict"] == PASS for entry in entries),
        "beats_total": len(entries),
        "content_for_unknown_beats": unknown,
        "pending_decided": decided,
        "settled_at_utc": utc_text(settle_start_u) if decided else None,
        "settle_seconds": settle_seconds if decided else None,
        "routes": [{"method": method, "service": service, "path": path} for method, service, path in routes],
        "model_calls": calls,
        "model_calls_error": calls_error,
        "verdict": PASS if passed else FAIL,
    }
    redactor = log_redactor(stage.services, secrets)
    write_json(log_path, log, redactor)
    written: dict[str, Any] = json.loads(log_path.read_text(encoding="ascii"))
    return log_path, written


# ---------------------------------------------------------------------------------------------------------
# T-GATE-82: the summary of N full runs


def _calls_pinned(log: Mapping[str, Any], pinned_model: str) -> tuple[bool, int, int]:
    """Whether the log has model-call records and every one names the pinned model in mode live; the number of
    records and of records in another mode (test doubles)."""
    calls = log.get("model_calls")
    if not isinstance(calls, list) or not calls:
        return False, 0, 0
    others = sum(1 for call in calls if not isinstance(call, Mapping) or call.get("mode") != LIVE_MODE)
    pinned = all(isinstance(call, Mapping) and call.get("model") == pinned_model for call in calls)
    return pinned and others == 0, len(calls), others


def _log_complete(log: Mapping[str, Any]) -> bool:
    beats = log.get("beats")
    return (
        bool(log.get("run"))
        and isinstance(beats, list)
        and bool(beats)
        and all(isinstance(beat, Mapping) and beat.get("beat") and beat.get("verdict") for beat in beats)
        and bool(log.get("commit"))
        and bool(log.get("image_digests"))
    )


def summarize(
    logs: Sequence[Mapping[str, Any]],
    *,
    rc: Mapping[str, Any],
    pinned_model: str,
    required_runs: int = REQUIRED_RUNS,
    required_passes: int = REQUIRED_PASSES,
) -> dict[str, Any]:
    """Passes of N, per beat, and the T-GATE-82 conditions the run logs can show."""
    commit, digests = rc_identity(rc)
    runs: list[dict[str, Any]] = []
    per_beat: dict[str, dict[str, int]] = {}
    for log in logs:
        pinned, calls, doubles = _calls_pinned(log, pinned_model)
        runs.append(
            {
                "run": log.get("run"),
                "verdict": log.get("verdict"),
                "commit_matches": commit is not None and log.get("commit") == commit,
                "image_digests_match": digests is not None and log.get("image_digests") == digests,
                "model_calls": calls,
                "model_calls_not_live": doubles,
                "model_calls_pinned_live": pinned,
                "log_complete": _log_complete(log),
            }
        )
        for beat in log.get("beats") or []:
            counts = per_beat.setdefault(str(beat.get("beat")), {"passed": 0, "of": 0})
            counts["of"] += 1
            counts["passed"] += beat.get("verdict") == PASS
    passes = sum(run["verdict"] == PASS for run in runs)
    run_ids = [run["run"] for run in runs]
    storyboards = {json.dumps(log.get("storyboard"), sort_keys=True) for log in logs}
    criteria = [
        criterion(
            f"at least {required_passes} of {required_runs} full runs pass, every beat's assertions holding",
            len(runs) == required_runs and passes >= required_passes,
            runs=len(runs),
            passing=passes,
        ),
        criterion(
            "every log gives run, beat, verdict, commit and image digests, equal to the release-candidate record",
            bool(runs)
            and all(run["log_complete"] and run["commit_matches"] and run["image_digests_match"] for run in runs),
            rc_commit=commit,
        ),
        criterion(
            "every model-call record names the pinned model id in mode live (0 test doubles)",
            bool(runs) and all(run["model_calls_pinned_live"] for run in runs),
            pinned_model=pinned_model,
            not_live=sum(run["model_calls_not_live"] for run in runs),
        ),
        criterion(
            "every run plays the same storyboard beats and has its own run id",
            len(storyboards) == 1 and len(set(run_ids)) == len(run_ids),
        ),
    ]
    return {
        "schema": SUMMARY_SCHEMA,
        "check": "T-GATE-82",
        "runs": runs,
        "passes": passes,
        "of": len(runs),
        "per_beat": [{"beat": beat, **counts} for beat, counts in per_beat.items()],
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
        "open": [
            "the cold-start option: the idle time before the cold-start run and its first approval click, or the "
            "deploy record's minimum-instance setting and its cost, read outside the run logs"
        ],
    }


# ---------------------------------------------------------------------------------------------------------
# T-GATE-83: the timed runs


@dataclass(frozen=True)
class Narration:
    seconds: Mapping[str, float]
    sha256: str
    source: str


def read_narration(path: Path) -> Narration:
    """The measured narration: schema a4-narration-timing/1 with segments, each a beat id and the measured seconds
    (the owner's timed reading, or by ADR 0173 the length of the segment's TTS audio). The digest is that of the
    file's bytes."""
    data = path.read_bytes()
    document = json.loads(data)
    if not isinstance(document, Mapping) or document.get("schema") != NARRATION_SCHEMA:
        raise DriverError(f"the narration timing is not {NARRATION_SCHEMA}")
    segments = document.get("segments")
    if not isinstance(segments, list) or not segments:
        raise DriverError("the narration timing has no segments")
    seconds: dict[str, float] = {}
    for segment in segments:
        beat = segment.get("beat") if isinstance(segment, Mapping) else None
        value = segment.get("seconds") if isinstance(segment, Mapping) else None
        if not isinstance(beat, str) or not _BEAT_ID.fullmatch(beat) or beat in seconds:
            raise DriverError("each narration segment names one beat id once")
        if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value <= 0:
            raise DriverError(f"the narration of {beat} has no positive measured seconds")
        seconds[beat] = float(value)
    return Narration(seconds, hashlib.sha256(data).hexdigest(), path.name)


def _segment(beat: Mapping[str, Any], narration: Narration) -> dict[str, Any]:
    beat_seconds = beat.get("seconds")
    cuts = [cut for cut in beat.get("cuts") or [] if isinstance(cut, Mapping)]
    cut_seconds = round(sum(float(cut.get("seconds") or 0) for cut in cuts), 3)
    narrated = narration.seconds.get(str(beat.get("beat")))
    cuts_named = all(
        isinstance(cut.get("trace"), str)
        and cut["trace"]
        and isinstance(cut.get("label"), str)
        and cut["label"]
        and isinstance(cut.get("seconds"), int | float)
        and cut["seconds"] > 0
        for cut in cuts
    ) and len(cuts) == len(beat.get("cuts") or [])
    measured = (
        float(beat_seconds) if isinstance(beat_seconds, int | float) and not isinstance(beat_seconds, bool) else None
    )
    within = measured is not None and cut_seconds <= measured
    segment_seconds = (
        round(max(measured - cut_seconds, narrated), 3) if measured is not None and narrated is not None else None
    )
    return {
        "beat": beat.get("beat"),
        "verdict": beat.get("verdict"),
        "beat_seconds": beat_seconds,
        "cuts": [{"trace": cut.get("trace"), "seconds": cut.get("seconds"), "label": cut.get("label")} for cut in cuts],
        "cut_seconds": cut_seconds,
        "narration_seconds": narrated,
        "segment_seconds": segment_seconds,
        "cuts_named": cuts_named and bool(within),
    }


def timed_runs(
    logs: Sequence[Mapping[str, Any]],
    narration: Narration,
    *,
    rc: Mapping[str, Any],
    pinned_model: str,
    required_runs: int = TIMED_RUNS,
    low: float = TIMED_LOW_SECONDS,
    high: float = TIMED_HIGH_SECONDS,
) -> dict[str, Any]:
    """Per run and segment the longer of beat less cuts and narration; the T-GATE-83 conditions."""
    commit, _ = rc_identity(rc)
    runs: list[dict[str, Any]] = []
    for log in logs:
        segments = [_segment(beat, narration) for beat in log.get("beats") or [] if isinstance(beat, Mapping)]
        totals = [segment["segment_seconds"] for segment in segments]
        seconds = round(sum(totals), 3) if segments and all(value is not None for value in totals) else None
        pinned, calls, _ = _calls_pinned(log, pinned_model)
        runs.append(
            {
                "run": log.get("run"),
                "verdict": log.get("verdict"),
                "every_beat_passes": log.get("verdict") == PASS
                and bool(segments)
                and all(segment["verdict"] == PASS for segment in segments),
                "seconds": seconds,
                "fits": seconds is not None and low <= seconds <= high,
                "segments": segments,
                "commit_matches": commit is not None and log.get("commit") == commit,
                "model_calls": calls,
                "model_calls_pinned_live": pinned,
            }
        )
    criteria = [
        criterion(
            f"{required_runs} of {required_runs} runs have every beat passing and last {low:g} to {high:g} s",
            len(runs) == required_runs and all(run["every_beat_passes"] and run["fits"] for run in runs),
            seconds=[run["seconds"] for run in runs],
        ),
        criterion(
            "per segment the log gives beat seconds and each cut with the model wait it removes in the trace",
            bool(runs)
            and all(
                isinstance(segment["beat_seconds"], int | float) and segment["cuts_named"]
                for run in runs
                for segment in run["segments"]
            ),
        ),
        criterion(
            "narration seconds of every segment are measured (the owner's timed reading, or by ADR 0173 the length of"
            " its TTS audio), kept with its SHA-256",
            bool(runs)
            and bool(narration.sha256)
            and all(segment["narration_seconds"] is not None for run in runs for segment in run["segments"]),
            narration={"path": narration.source, "sha256": narration.sha256},
        ),
        criterion(
            "every log names the release-candidate commit and only the pinned model in mode live",
            bool(runs) and all(run["commit_matches"] and run["model_calls_pinned_live"] for run in runs),
            rc_commit=commit,
            pinned_model=pinned_model,
        ),
    ]
    return {
        "schema": TIMED_SCHEMA,
        "check": "T-GATE-83",
        "window_seconds": [low, high],
        "runs": runs,
        "criteria": criteria,
        "pass": all(item["pass"] for item in criteria),
    }


# ---------------------------------------------------------------------------------------------------------
# The command line


def _load_json(path: Path) -> dict[str, Any]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise DriverError(f"{path.name} is not a JSON object")
    return document


def _services(pairs: Sequence[str]) -> dict[str, str]:
    services: dict[str, str] = {}
    for pair in pairs:
        label, sep, url = pair.partition("=")
        if not sep or not _LABEL.fullmatch(label) or urlsplit(url).scheme not in {"http", "https"}:
            raise DriverError("a service is LABEL=URL with an http or https URL")
        services[label] = url.rstrip("/")
    return services


def _signed_in(services: Mapping[str, str], env: Mapping[str, str]) -> tuple[dict[str, Any], set[str]]:
    """The clerk and controller clients when their variables are set, and the secret values they hold."""
    from evals.harness import web

    clients: dict[str, Any] = {}
    secrets: set[str] = set()
    for role, (service, user_variable, password_variable) in CREDENTIALS.items():
        user, password = env.get(user_variable, ""), env.get(password_variable, "")
        if not user or not password or service not in services:
            continue
        secrets.add(password)
        client = web.signed_in(services[service], user, password)
        secrets.update(cookie.value for cookie in client.cookies.jar if cookie.value)
        clients[role] = client
    return clients, secrets


def _command_run(arguments: argparse.Namespace) -> int:
    from deploy import headless

    storyboard = load_storyboard(arguments.storyboard, cut=arguments.cut, cut_reason=arguments.cut_reason)
    rc = _load_json(arguments.rc)
    services = _services(arguments.service)
    registry = Registry()
    module: Any = None
    if arguments.content:
        module = importlib.import_module(arguments.content)
        registry = module.REGISTRY
        if not isinstance(registry, Registry):
            raise DriverError("the content module's REGISTRY is not a Registry")
    env = dict(os.environ)
    clients, secrets = _signed_in(services, env)
    database = module.database_reader(env) if module is not None and hasattr(module, "database_reader") else None
    calls = module.model_call_reader(env) if module is not None and hasattr(module, "model_call_reader") else None
    arguments.out.mkdir(parents=True, exist_ok=True)
    profile = Path(tempfile.mkdtemp(prefix="a4-demo-profile-"))  # the browser profile holds cookies: never kept
    try:
        with headless.Session(arguments.browser, profile) as session:
            stage = Stage(session, services, clients, database, calls, secrets)
            path, log = run_storyboard(
                storyboard,
                registry,
                stage,
                out=arguments.out,
                run_id=arguments.run_id,
                rc=rc,
                stop_on_failure=arguments.stop_on_failure,
            )
    finally:
        for client in clients.values():
            client.close()
        shutil.rmtree(profile, ignore_errors=True)
    print(json.dumps({"log": path.name, "verdict": log["verdict"], "beats_passed": log["beats_passed"]}))
    return 0 if log["verdict"] == PASS else 1


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    beats = commands.add_parser("beats", help="list the beats the driver plays")
    run = commands.add_parser("run", help="play the storyboard once and write its run log")
    for sub in (beats, run):
        sub.add_argument("--storyboard", type=Path, default=STORYBOARD)
        sub.add_argument("--cut", type=int, action="append", default=[], help="a beat number to remove")
        sub.add_argument("--cut-reason", default="", help="why the beats are cut (for example ADR 0004 rule 4)")
    run.add_argument("--out", type=Path, required=True, help="the output folder of run logs and screenshots")
    run.add_argument("--run-id", required=True)
    run.add_argument("--rc", type=Path, required=True, help="the release-candidate record (JSON)")
    run.add_argument("--browser", required=True, help="the Chrome executable")
    run.add_argument("--service", action="append", default=[], help="LABEL=URL, such as desk=http://127.0.0.1:8080")
    run.add_argument("--content", help="the module that exposes REGISTRY")
    run.add_argument("--stop-on-failure", action="store_true")
    summary = commands.add_parser("summary", help="T-GATE-82 over N run logs")
    timed = commands.add_parser("timed", help="T-GATE-83 over the timed run logs")
    for sub in (summary, timed):
        sub.add_argument("--runs", type=Path, nargs="+", required=True)
        sub.add_argument("--rc", type=Path, required=True)
        sub.add_argument("--pinned-model", required=True)
        sub.add_argument("--out", type=Path, required=True)
    timed.add_argument(
        "--narration",
        type=Path,
        required=True,
        help="the measured narration (JSON): the owner's timed reading or the TTS audio lengths (ADR 0173)",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        if arguments.command == "beats":
            storyboard = load_storyboard(arguments.storyboard, cut=arguments.cut, cut_reason=arguments.cut_reason)
            listing = {"storyboard": storyboard.as_json(), "beats": [beat.as_json() for beat in storyboard.beats]}
            print(json.dumps(listing, indent=2))
            return 0
        if arguments.command == "run":
            return _command_run(arguments)
        if arguments.out.exists():
            print(f"{arguments.out} exists; the report is a new file", file=sys.stderr)
            return 2
        logs = [_load_json(path) for path in arguments.runs]
        rc = _load_json(arguments.rc)
        if arguments.command == "summary":
            report = summarize(logs, rc=rc, pinned_model=arguments.pinned_model)
        else:
            report = timed_runs(logs, read_narration(arguments.narration), rc=rc, pinned_model=arguments.pinned_model)
    except (StoryboardError, DriverError, OSError, ValueError) as error:
        print(f"demo_driver: {error}", file=sys.stderr)
        return 2
    write_json(arguments.out, report)
    print(json.dumps({"check": report["check"], "pass": report["pass"]}))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    # Run as `python -m`, this module is __main__; a content module that imports evals.release.demo_driver must get
    # this same module, or its Registry and Assertion classes would not be the ones the run checks against.
    sys.modules.setdefault("evals.release.demo_driver", sys.modules[__name__])
    sys.exit(main(sys.argv[1:]))
