"""The web pieces that desk and gate share: health, status, sign-in, internal-edge guards and errors.

Pages that need no broken dependency keep answering when one is broken; a request that needs a
broken dependency gets HTTP 503 with a reason, never a 500 or a reset (check T-GATE-37). The
status page and the health endpoint show the build identifier, the revision, the process start
time and the image digest prefix of the process that serves them (check T-GATE-92).

Shutdown (check T-GATE-39). The entry point sets ServiceRuntime.draining when SIGTERM arrives. A handler
that runs long work in a worker thread awaits it through finish_or_drain: once draining is set, the work
gets a short grace and the handler then answers with what it knows, so no request is cut by the server's
graceful timeout (a cut request answers 500). The entry point leaves the process once the server has
stopped, without waiting for such a worker: its case is durable and is picked up again (plan row A-9).

Start-up files (check T-GATE-36 for the files of the image). The pages load their templates on first use, so a
template that is empty, unreadable or does not parse would surface only when a page asks for it. ServiceRuntime
checks every template its loaders find, and the trace schema file it ships, when it is built: each broken one is a
configuration problem on the health endpoint that names the file (template_problems,
servicekit.trace_schema.packaged_json_problem), and the service keeps running.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qsl

from jinja2 import ChoiceLoader, Environment, FileSystemLoader, TemplateError, select_autoescape
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

from .config import ServiceConfig
from .health import Dependency, health_report
from .identity import EdgeRefusedError, check_password, form_token_matches, hash_password, new_form_token
from .redaction import Redactor, redact_process_text, register_process_redactor
from .trace import TraceWriter
from .trace_schema import SCHEMA_FILE, packaged_json_problem

TEMPLATES = Path(__file__).resolve().parent / "templates"
MAX_FORM_BYTES = 16_384
# After SIGTERM, how long a running request's work may still finish before the handler answers without it;
# below the server's graceful timeout of 8 s (the entry points), so the server never has to cut a request.
DRAIN_GRACE_SECONDS = 5.0
_POLL_SECONDS = 0.2


class UserDirectory(Protocol):
    """The signed-in users of one service: clerks for desk, controllers for gate (ADR 0014)."""

    def password_hash(self, username: str) -> str | None: ...


@dataclass
class ServiceRuntime:
    config: ServiceConfig
    dependencies: tuple[Dependency, ...]
    redactor: Redactor
    trace: TraceWriter
    users: UserDirectory | None = None
    templates: Environment = field(default_factory=lambda: template_environment(None))
    extra_health: Callable[[], dict[str, Any]] | None = None
    status_template: str = "status.html"
    draining: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        # The service's secrets become known to the log redaction and to unavailable() (check T-SAFE-06).
        register_process_redactor(self.redactor)
        # The start-up files of the image that every service of this kit ships: each broken one is named.
        for problem in [*template_problems(self.templates), packaged_json_problem(SCHEMA_FILE)]:
            if problem is not None:
                self.config.problems.add(problem)


@dataclass(frozen=True)
class Waited[T]:
    """The result of finish_or_drain: the work's value when it finished, else why the handler stopped waiting
    ("budget" or "draining"); the work then goes on in its thread."""

    finished: bool
    value: T | None = None
    stopped: str | None = None


def _retrieve(task: asyncio.Future[Any]) -> None:
    # A worker that is no longer awaited may still fail; reading its exception keeps asyncio from logging it.
    if not task.cancelled():
        task.exception()


async def finish_or_drain[T](
    draining: threading.Event,
    work: Callable[[], T],
    *,
    budget: float | None = None,
    grace: float = DRAIN_GRACE_SECONDS,
) -> Waited[T]:
    """Runs work in a worker thread and waits for it until it finishes, the budget is spent or, once draining
    is set, the grace has passed. An exception of the work is raised here when it finished."""
    task = asyncio.ensure_future(asyncio.to_thread(work))
    task.add_done_callback(_retrieve)
    started = time.monotonic()
    drain_started: float | None = None
    while True:
        done, _ = await asyncio.wait({task}, timeout=_POLL_SECONDS)
        if done:
            return Waited(True, task.result())
        now = time.monotonic()
        if budget is not None and now - started >= budget:
            return Waited(False, stopped="budget")
        if draining.is_set():
            drain_started = drain_started if drain_started is not None else now
            if now - drain_started >= grace:
                return Waited(False, stopped="draining")


def template_environment(service_templates: Path | None) -> Environment:
    loaders = [FileSystemLoader(str(path)) for path in (service_templates, TEMPLATES) if path is not None]
    return Environment(
        loader=ChoiceLoader(loaders), autoescape=select_autoescape(default=True, default_for_string=True)
    )


def template_problems(environment: Environment) -> list[str]:
    """Each template the environment's loaders find that is empty, cannot be read or does not parse, named by its
    template name (never its path or content). Parsing compiles nothing; a page still loads its template on first
    use."""
    loader = environment.loader
    if loader is None:
        return []
    problems: list[str] = []
    for name in environment.list_templates():
        try:
            source, _, _ = loader.get_source(environment, name)
        except (TemplateError, OSError, UnicodeDecodeError) as error:
            problems.append(f"the page template {name} cannot be read: {type(error).__name__}")
            continue
        if not source.strip():
            problems.append(f"the page template {name} is empty")
            continue
        try:
            environment.parse(source, name)
        except TemplateError as error:
            problems.append(f"the page template {name} does not parse: {type(error).__name__}")
    return problems


def render(
    runtime: ServiceRuntime, request: Request, template: str, status_code: int = 200, **context: Any
) -> HTMLResponse:
    page = runtime.templates.get_template(template).render(
        build=runtime.config.build.as_dict(),
        user=signed_in_user(request),
        form_token=form_token(request),
        **context,
    )
    # Every rendered page passes through the redactor: secrets removed, bank numbers masked (check T-SAFE-06).
    return HTMLResponse(runtime.redactor.redact_text(page), status_code=status_code)


def has_session(request: Request) -> bool:
    return "session" in request.scope


def signed_in_user(request: Request) -> str | None:
    if not has_session(request):
        return None
    user = request.session.get("user")
    return user if isinstance(user, str) else None


def form_token(request: Request) -> str | None:
    if not has_session(request):
        return None
    token = request.session.get("form_token")
    if not isinstance(token, str):
        token = new_form_token()
        request.session["form_token"] = token
    return token


class BodyTooLargeError(Exception):
    """A form over its bound: the ingress size limit (servicekit.ingress.BodySizeLimit) answers it with HTTP 413,
    so an oversized form is refused as too large instead of being read as an empty form."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"the form is larger than {limit} bytes")
        self.limit = limit


async def read_pairs(request: Request, limit: int = MAX_FORM_BYTES) -> list[tuple[str, str]]:
    """The fields of a small urlencoded form, in order; a body over the limit raises BodyTooLargeError, and
    reading stops there."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise BodyTooLargeError(limit)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise BodyTooLargeError(limit)
    return parse_qsl(bytes(body).decode("utf-8", errors="replace"), keep_blank_values=True)


async def read_form(request: Request) -> dict[str, str]:
    """A small urlencoded form as a mapping; a repeated field keeps its first value."""
    form: dict[str, str] = {}
    for key, value in await read_pairs(request):
        form.setdefault(key, value)
    return form


# A hash that no password matches, checked when the user is unknown, so that the answer takes as long
# as for a known user and does not reveal which user names exist.
_UNKNOWN_USER_HASH = hash_password("unknown-user-timing-equalizer")


class DirectoryUnavailableError(Exception):
    """The user directory could not be read (its database failed); the reason names the error's type only."""


async def password_matches(users: UserDirectory, username: str, password: str) -> bool:
    """Whether the password is the user's; the directory is read in a worker thread, off the event loop, and
    a failure to read it raises DirectoryUnavailableError instead of a 500."""
    try:
        stored = await asyncio.to_thread(users.password_hash, username) if username else None
    except Exception as error:
        raise DirectoryUnavailableError(type(error).__name__) from None
    matched = await asyncio.to_thread(check_password, password, stored or _UNKNOWN_USER_HASH)
    return matched and stored is not None


def unavailable(reason: str) -> JSONResponse:
    return JSONResponse({"error": "unavailable", "reason": redact_process_text(reason)}, status_code=503)


def shared_routes(runtime: ServiceRuntime) -> list[Route]:
    async def health(request: Request) -> JSONResponse:
        extra = runtime.extra_health() if runtime.extra_health else None
        report = await health_report(
            runtime.config.build, runtime.dependencies, runtime.config.faults, runtime.config.problem_list, extra
        )
        return JSONResponse(runtime.redactor.redact(report), status_code=200)

    async def liveness(request: Request) -> JSONResponse:
        # Probes nothing, so that the peers' health probes cannot call each other in a loop.
        return JSONResponse(
            {"service": runtime.config.service, "build_id": runtime.config.build.build_id, "live": True}
        )

    async def status_page(request: Request) -> HTMLResponse:
        report = await health_report(
            runtime.config.build, runtime.dependencies, runtime.config.faults, runtime.config.problem_list
        )
        return render(runtime, request, runtime.status_template, report=report, probe=None)

    async def login_form(request: Request) -> HTMLResponse:
        reason = None if has_session(request) else "sign-in is unavailable: the session secret is not configured"
        return render(runtime, request, "login.html", reason=reason)

    async def login(request: Request) -> HTMLResponse | RedirectResponse:
        if not has_session(request):
            return render(runtime, request, "login.html", 503, reason="sign-in is unavailable: no session secret")
        form = await read_form(request)
        if not form_token_matches(request.session.get("form_token"), form.get("form_token")):
            return render(runtime, request, "login.html", 403, reason="the form expired; try again")
        if runtime.users is None:
            return render(runtime, request, "login.html", 503, reason="sign-in is unavailable: no user directory")
        username = form.get("username", "")
        try:
            matched = await password_matches(runtime.users, username, form.get("password", ""))
        except DirectoryUnavailableError as error:
            reason = f"sign-in is unavailable: the user directory cannot be reached ({error})"
            return render(runtime, request, "login.html", 503, reason=reason)
        if not matched:
            return render(runtime, request, "login.html", 401, reason="unknown user or wrong password")
        request.session.clear()
        request.session["user"] = username
        request.session["form_token"] = new_form_token()
        return RedirectResponse("/", status_code=303)

    async def logout(request: Request) -> RedirectResponse:
        if has_session(request):
            form = await read_form(request)
            if form_token_matches(request.session.get("form_token"), form.get("form_token")):
                request.session.clear()
        return RedirectResponse("/login", status_code=303)

    return [
        Route("/health", health, methods=["GET"]),
        Route("/health/live", liveness, methods=["GET"]),
        Route("/status", status_page, methods=["GET"]),
        Route("/login", login_form, methods=["GET"]),
        Route("/login", login, methods=["POST"]),
        Route("/logout", logout, methods=["POST"]),
    ]


Handler = Callable[[Request], Awaitable[Any]]


def internal_edge(runtime: ServiceRuntime, edge: str, handler: Handler) -> Handler:
    """Wraps an internal endpoint: a call without the edge's credential is refused before the handler runs."""

    async def guarded(request: Request) -> Any:
        verifier = runtime.config.verifiers.get(edge)
        if verifier is None:
            return JSONResponse({"error": "refused", "reason": "the edge is not configured"}, status_code=403)
        try:
            await asyncio.to_thread(verifier.verify, dict(request.headers))
        except EdgeRefusedError as refusal:
            return JSONResponse({"error": "refused", "reason": str(refusal)}, status_code=refusal.status)
        return await handler(request)

    return guarded


SIGN_IN_REQUIRED_PAGE = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Sign-in required</title></head>'
    '<body><h1>Sign-in required</h1><p>This page needs a signed-in session. <a href="/login">Sign in</a>.</p>'
    "</body></html>"
)


def sign_in_required(request: Request) -> HTMLResponse | JSONResponse:
    """HTTP 401 for a request without a session (check T-GATE-40): a page with a link to /login for a browser
    that accepts HTML, JSON otherwise."""
    if "text/html" in request.headers.get("accept", ""):
        return HTMLResponse(SIGN_IN_REQUIRED_PAGE, status_code=401)
    return JSONResponse({"error": "sign-in required"}, status_code=401)


def require_user(runtime: ServiceRuntime, handler: Handler) -> Handler:
    """Wraps a page: without a signed-in session the handler does not run, nothing is read or written and the
    answer is 401 (/login and /health stay open)."""

    async def guarded(request: Request) -> Any:
        if signed_in_user(request) is None:
            return sign_in_required(request)
        return await handler(request)

    return guarded
