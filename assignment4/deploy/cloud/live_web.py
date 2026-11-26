"""HTTP for the live checks that call the deployed services: a transport, signed-in browser sessions, identity
tokens and the parsers of the pages the checks read. Standard library only.

The sign-in passwords of the clerk and the controller are the owner's: they are read with getpass in
the owner's terminal when a check runs, held in memory for the sign-in and never printed, logged,
passed on a command line or written to a result. Identity tokens for the internal edges come from
gcloud (`gcloud auth print-identity-token`, impersonating the gate or scheduler account where the
caller may) and stay in memory too. A session cookie is kept per service in memory only.

The transport never follows a redirect, so that a refusal by redirect to the sign-in page (303) is
seen as such, and it reports a request that the client abandoned at its time limit as KilledError: the
client closes the connection, the kill of check T-DEP-03.
"""

from __future__ import annotations

import getpass
import re
import secrets
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode

from . import names
from .runner import Runner

_TOKEN = re.compile(r'name="form_token" value="([^"]+)"')
_QUEUE_ROW = re.compile(r'<tr><td><a href="/cases/([0-9a-f-]{36})">[^<]*</a></td><td>([a-z_]+)</td></tr>')
_INBOX_ROW = re.compile(r'<tr data-request="([0-9a-f-]{36})">')
_RUN_ROW = re.compile(r'<tr data-request="([0-9a-f-]{36})"([^>]*)>')
_RUN_COUNT = re.compile(r"Payment run \((\d+) pending\)")
_ATTRIBUTE = re.compile(r'data-([a-z-]+)="([^"]*)"')
_FOOTER = {
    "build_id": re.compile(r'<span id="build-id">([^<]*)</span>'),
    "commit": re.compile(r'<span id="commit">([^<]*)</span>'),
    "revision": re.compile(r'<span id="revision">([^<]*)</span>'),
    "image_digest_prefix": re.compile(r'<span id="image-digest-prefix">([^<]*)</span>'),
}
REFUSED = frozenset({401, 403})
DEFAULT_TIMEOUT = 180.0


class KilledError(Exception):
    """The client abandoned the request at its time limit and closed the connection."""


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes
    seconds: float
    set_cookies: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        import json

        try:
            return json.loads(self.body.decode("utf-8") or "null")
        except (ValueError, UnicodeDecodeError):
            return None


class Transport(Protocol):
    def send(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> Response: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class UrllibTransport:
    """HTTPS with urllib: no redirect is followed and no cookie is kept here (Browser keeps them)."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(_NoRedirect)

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float) -> Response:
        request = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
        started = time.monotonic()
        try:
            with self._opener.open(request, timeout=timeout) as answer:
                data = answer.read()
                return _response(answer.status, answer.headers, data, started)
        except urllib.error.HTTPError as error:
            return _response(error.code, error.headers, error.read(), started)
        except TimeoutError as error:
            raise KilledError(f"no answer within {timeout} seconds") from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, TimeoutError):
                raise KilledError(f"no answer within {timeout} seconds") from error
            raise


def _response(status: int, headers: Any, body: bytes, started: float) -> Response:
    plain = {str(key).lower(): str(value) for key, value in headers.items()} if headers is not None else {}
    cookies = tuple(headers.get_all("Set-Cookie") or ()) if headers is not None and hasattr(headers, "get_all") else ()
    return Response(int(status), plain, body, time.monotonic() - started, cookies)


def _cookie(header: str) -> tuple[str, str, bool]:
    """(name, value, deleted) from one Set-Cookie header."""
    first, *attributes = [part.strip() for part in header.split(";")]
    name, _, value = first.partition("=")
    lowered = [attribute.lower() for attribute in attributes]
    deleted = "max-age=0" in lowered or any(item.startswith("expires=thu, 01 jan 1970") for item in lowered)
    return name, value, deleted


@dataclass
class Browser:
    """A client of one service with its own cookies, as one browser tab of a clerk or a controller."""

    base_url: str
    transport: Transport
    timeout: float = DEFAULT_TIMEOUT
    cookies: dict[str, str] = field(default_factory=dict, repr=False)

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float | None = None,
    ) -> Response:
        sent = dict(headers or {})
        if self.cookies:
            sent["Cookie"] = "; ".join(f"{name}={value}" for name, value in self.cookies.items())
        limit = self.timeout if timeout is None else timeout
        answer = self.transport.send(method, self.base_url.rstrip("/") + path, sent, body, limit)
        for header in answer.set_cookies:
            name, value, deleted = _cookie(header)
            if deleted:
                self.cookies.pop(name, None)
            elif name:
                self.cookies[name] = value
        return answer

    def get(self, path: str, *, headers: Mapping[str, str] | None = None) -> Response:
        return self.request("GET", path, headers=headers)

    def post_form(self, path: str, fields: Sequence[tuple[str, str]], *, timeout: float | None = None) -> Response:
        return self.request(
            "POST",
            path,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body=urlencode(list(fields)).encode("ascii"),
            timeout=timeout,
        )

    def post_json(self, path: str, data: Mapping[str, Any], headers: Mapping[str, str]) -> Response:
        import json

        return self.request(
            "POST", path, headers={"Content-Type": "application/json", **headers}, body=json.dumps(data).encode()
        )

    def post_upload(
        self, path: str, fields: Mapping[str, str], file_field: str, data: bytes, *, timeout: float | None = None
    ) -> Response:
        body, content_type = multipart(fields, file_field, "invoice.pdf", data)
        return self.request(
            "POST",
            path,
            headers={"Content-Type": content_type, "Content-Length": str(len(body))},
            body=body,
            timeout=timeout,
        )


def multipart(fields: Mapping[str, str], file_field: str, filename: str, data: bytes) -> tuple[bytes, str]:
    """A multipart/form-data body with the fields and one PDF file, and its content type."""
    boundary = f"a4live{secrets.token_hex(12)}"
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode()
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def form_token(page: str) -> str | None:
    match = _TOKEN.search(page)
    return match.group(1) if match else None


@dataclass(frozen=True)
class SignIn:
    status: int | None  # the answer to POST /login
    session: bool  # whether GET / then served the signed-in page (200)


def sign_in(browser: Browser, username: str, password: str) -> SignIn:
    """Signs in through the rendered form; session is True only when the signed-in page is served after."""
    page = browser.get("/login")
    token = form_token(page.text)
    if token is None:
        return SignIn(None, False)
    answer = browser.post_form("/login", [("form_token", token), ("username", username), ("password", password)])
    return SignIn(answer.status, browser.get("/").status == 200)


def wrong_password() -> str:
    """A random value that is nobody's password, for the wrong-credential calls."""
    return "wrong-" + secrets.token_urlsafe(18)


Prompt = Callable[[str], str]


def ask_password(prompt: Prompt = getpass.getpass, *, who: str) -> str:
    """Reads a password in the owner's terminal without echo; refuses an empty one."""
    value = prompt(f"Password of the {who} (not echoed, never stored): ")
    if not value:
        raise ValueError(f"no password for the {who}")
    return value


def identity_token(runner: Runner, project: str, *, account: str | None, audience: str | None) -> str | None:
    """An identity token: of a csci599-a4 service account for the audience (impersonation), or of the
    caller. The output is a credential: kept in memory, never shown."""
    argv: list[str] = ["gcloud", "auth", "print-identity-token"]
    if account is not None:
        argv += [
            f"--impersonate-service-account={names.service_account_email(account, project)}",
            f"--audiences={audience}",
            "--include-email",
        ]
    outcome = runner.run(argv)
    token = outcome.stdout.strip()
    return token if outcome.ok and token.count(".") == 2 else None


def queue_cases(page: str) -> dict[str, str]:
    """desk's case queue: case id -> status (the newest 100 cases)."""
    return dict(_QUEUE_ROW.findall(page))


def inbox(page: str) -> dict[str, Any]:
    """gate's inbox: the pending individual requests and the count of pending payment-run requests."""
    count = _RUN_COUNT.search(page)
    return {
        "pending": sorted(set(_INBOX_ROW.findall(page))),
        "payment_run_pending": int(count.group(1)) if count else None,
    }


def payment_run_rows(page: str) -> dict[str, dict[str, str]]:
    """gate's payment-run page: request id -> its data attributes."""
    return {request: dict(_ATTRIBUTE.findall(attributes)) for request, attributes in _RUN_ROW.findall(page)}


def footer(page: str) -> dict[str, str | None]:
    """The build identifier shown in every page's footer."""
    found: dict[str, str | None] = {}
    for key, pattern in _FOOTER.items():
        match = pattern.search(page)
        found[key] = match.group(1).strip() if match else None
    return found


def snapshot(clerk: Browser | None, controller: Browser | None) -> dict[str, Any]:
    """The rows that the signed-in pages show: desk's queue and gate's inbox and payment run (read only)."""
    view: dict[str, Any] = {}
    if clerk is not None:
        page = clerk.get("/")
        view["desk_queue_status"] = page.status
        view["desk_cases"] = queue_cases(page.text)
    if controller is not None:
        page = controller.get("/")
        view["gate_inbox_status"] = page.status
        view["gate_inbox"] = inbox(page.text)
        run_page = controller.get("/payment-run")
        view["gate_payment_run"] = sorted(payment_run_rows(run_page.text))
    return view
