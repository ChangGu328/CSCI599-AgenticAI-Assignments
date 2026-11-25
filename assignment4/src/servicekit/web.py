"""The web pieces that desk and gate share: health, status, sign-in, internal-edge guards and errors.

Pages that need no broken dependency keep answering when one is broken; a request that needs a
broken dependency gets HTTP 503 with a reason, never a 500 or a reset (check T-GATE-37). The
status page and the health endpoint show the build identifier, the revision, the process start
time and the image digest prefix of the process that serves them (check T-GATE-92).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qsl

from jinja2 import ChoiceLoader, Environment, FileSystemLoader, select_autoescape
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route

from .config import ServiceConfig
from .health import Dependency, health_report
from .identity import EdgeRefusedError, check_password, form_token_matches, hash_password, new_form_token
from .redaction import Redactor
from .trace import TraceWriter

TEMPLATES = Path(__file__).resolve().parent / "templates"
MAX_FORM_BYTES = 16_384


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


def template_environment(service_templates: Path | None) -> Environment:
    loaders = [FileSystemLoader(str(path)) for path in (service_templates, TEMPLATES) if path is not None]
    return Environment(
        loader=ChoiceLoader(loaders), autoescape=select_autoescape(default=True, default_for_string=True)
    )


def render(
    runtime: ServiceRuntime, request: Request, template: str, status_code: int = 200, **context: Any
) -> HTMLResponse:
    page = runtime.templates.get_template(template).render(
        build=runtime.config.build.as_dict(),
        user=signed_in_user(request),
        form_token=form_token(request),
        **context,
    )
    return HTMLResponse(page, status_code=status_code)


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


async def read_pairs(request: Request, limit: int = MAX_FORM_BYTES) -> list[tuple[str, str]]:
    """The fields of a small urlencoded form, in order; reading stops once the body is too large."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return []
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            return []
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


async def password_matches(users: UserDirectory, username: str, password: str) -> bool:
    stored = users.password_hash(username) if username else None
    matched = await asyncio.to_thread(check_password, password, stored or _UNKNOWN_USER_HASH)
    return matched and stored is not None


def unavailable(reason: str) -> JSONResponse:
    return JSONResponse({"error": "unavailable", "reason": reason}, status_code=503)


def shared_routes(runtime: ServiceRuntime) -> list[Route]:
    async def health(request: Request) -> JSONResponse:
        extra = runtime.extra_health() if runtime.extra_health else None
        report = await health_report(
            runtime.config.build, runtime.dependencies, runtime.config.faults, runtime.config.problem_list, extra
        )
        return JSONResponse(report, status_code=200)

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
        if not await password_matches(runtime.users, username, form.get("password", "")):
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


def require_user(runtime: ServiceRuntime, handler: Handler) -> Handler:
    """Wraps a page: without a signed-in session the handler does not run and nothing is read or written."""

    async def guarded(request: Request) -> Any:
        if signed_in_user(request) is None:
            return RedirectResponse("/login", status_code=303)
        return await handler(request)

    return guarded
