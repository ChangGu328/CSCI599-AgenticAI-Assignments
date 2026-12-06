"""The bearer token of each vendor agent and the middleware that binds a request to its vendor.

ADR 0014 puts one bearer token per vendor on the desk-to-counterparty edge, checked by middleware in
counterparty; ADR 0091, item 2, binds the token to the user of the A2A call context. Each vendor's token
reaches the process as the environment variable A4_VENDOR_TOKEN_<vendor code> or as a line of the file that
A4_VENDOR_TOKEN_FILE names: a mounted secret, the Compose secret vendor_tokens (the local .env form of ADR 0014)
or, on Cloud Run, the one Secret Manager secret of all vendors' tokens (ADR 0067). Only the SHA-256 digest of
each token stays in memory; no token is logged, stored or put into an Agent Card.

VendorBinding is plain ASGI middleware in front of the vendor endpoints `/vendors/<code>/a2a`:

- no Authorization header, a header that is not `Bearer <value>`, or a value whose digest matches no
  vendor's token: HTTP 401 with a JSON-RPC error, before the SDK sees the request (checks T-GATE-17,
  T-A2A-09);
- a token of one vendor on another vendor's path: HTTP 401 as well, so a vendor reaches only its own agent;
- otherwise the request's user is set to the vendor code (Starlette's `user` and `auth` scope keys). The
  SDK's call-context builder reads that user, and its database task store scopes every read and write by
  it, so a vendor never sees another vendor's task.

The Agent Card routes (`/vendors/<code>/.well-known/agent-card.json`) and the health and status routes are
public and pass through untouched.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Awaitable, Callable, Mapping, MutableMapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from starlette.authentication import AuthCredentials, SimpleUser

TOKEN_VARIABLE_PREFIX = "A4_VENDOR_TOKEN_"
TOKEN_FILE_VARIABLE = "A4_VENDOR_TOKEN_FILE"
TOKEN_MIN_LENGTH = 24
VENDOR_CODE = re.compile(r"[A-Z][A-Z0-9]{0,15}", re.ASCII)
_PRINTABLE = re.compile(r"[\x21-\x7e]+", re.ASCII)
# /vendors/<code>/a2a: the JSON-RPC endpoint of one vendor's agent.
ENDPOINT_PATH = re.compile(r"/vendors/([A-Z][A-Z0-9]{0,15})/a2a", re.ASCII)
UNAUTHENTICATED_CODE = -32001
SCOPE_LABEL = "vendor"

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


def digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


@dataclass(frozen=True)
class VendorTokens:
    """The digest of each vendor's token, and the configuration problems found (names only)."""

    digests: Mapping[str, bytes] = field(default_factory=dict, repr=False)
    problems: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> VendorTokens:
        """The tokens of A4_VENDOR_TOKEN_<code> variables and, under Docker Compose, of the dotenv-format file
        that A4_VENDOR_TOKEN_FILE names (one A4_VENDOR_TOKEN_<code>=<value> line per vendor)."""
        digests: dict[str, bytes] = {}
        problems: list[str] = []
        merged = dict(env)
        token_file = env.get(TOKEN_FILE_VARIABLE, "").strip()
        if token_file:
            found, problem = read_token_file(token_file)
            merged = {**found, **merged}
            if problem:
                problems.append(problem)
        env = merged
        for name in sorted(env):
            # A4_VENDOR_TOKEN_FILE holds the file's path, not the token of a vendor coded FILE (ADR 0168).
            if not name.startswith(TOKEN_VARIABLE_PREFIX) or name == TOKEN_FILE_VARIABLE:
                continue
            code = name[len(TOKEN_VARIABLE_PREFIX) :]
            value = env[name].strip()
            if not VENDOR_CODE.fullmatch(code):
                problems.append(f"{name} does not end in a vendor code")
            elif len(value) < TOKEN_MIN_LENGTH or not _PRINTABLE.fullmatch(value):
                problems.append(f"{name} is not {TOKEN_MIN_LENGTH} or more printable characters")
            else:
                digests[code] = digest(value)
        return cls(digests, tuple(problems))

    @property
    def vendor_codes(self) -> tuple[str, ...]:
        return tuple(sorted(self.digests))

    def vendor_of(self, presented: str) -> str | None:
        """The vendor whose token this is, compared in constant time against every vendor; None if unknown."""
        candidate = digest(presented)
        found: str | None = None
        for code, expected in self.digests.items():
            if hmac.compare_digest(candidate, expected):
                found = code
        return found


def read_token_file(path: str) -> tuple[dict[str, str], str | None]:
    """The A4_VENDOR_TOKEN_<code> lines of a dotenv-format file, and a problem (no value) when it is unreadable."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}, "A4_VENDOR_TOKEN_FILE cannot be read"
    found: dict[str, str] = {}
    for line in lines:
        name, sep, value = line.strip().partition("=")
        if sep and name.strip().startswith(TOKEN_VARIABLE_PREFIX):
            found[name.strip()] = value.strip()
    return found, None


def bearer_value(headers: list[tuple[bytes, bytes]]) -> str | None:
    """The value of `Authorization: Bearer <value>`, or None when the header is absent or of another kind."""
    for name, raw in headers:
        if name.lower() != b"authorization":
            continue
        try:
            text = raw.decode("ascii").strip()
        except UnicodeDecodeError:
            return None
        scheme, _, value = text.partition(" ")
        if scheme.lower() != "bearer" or not value.strip():
            return None
        return value.strip()
    return None


def refusal_body(reason: str) -> bytes:
    """The JSON-RPC error body of a refused request; it names the reason, never the presented value."""
    return json.dumps(
        {"jsonrpc": "2.0", "id": None, "error": {"code": UNAUTHENTICATED_CODE, "message": reason}},
        separators=(",", ":"),
    ).encode("ascii")


def path_vendor(path: str) -> str | None:
    match = ENDPOINT_PATH.fullmatch(path.rstrip("/"))
    return match.group(1) if match else None


def check_request(tokens: VendorTokens, path: str, headers: list[tuple[bytes, bytes]]) -> tuple[str | None, str]:
    """(the vendor the request is bound to, "") or (None, the reason it is refused)."""
    wanted = path_vendor(path)
    if wanted is None:
        return None, "not a vendor endpoint"
    presented = bearer_value(headers)
    if presented is None:
        return None, "authentication required: a bearer token of the vendor"
    vendor = tokens.vendor_of(presented)
    if vendor is None:
        return None, "authentication failed: unknown token"
    if vendor != wanted:
        return None, "authentication failed: the token belongs to another vendor"
    return vendor, ""


class VendorBinding:
    """ASGI middleware: refuses an unauthenticated request to a vendor endpoint and binds the rest to the vendor."""

    def __init__(self, app: ASGIApp, tokens: VendorTokens) -> None:
        self._app = app
        self._tokens = tokens

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or path_vendor(str(scope.get("path", ""))) is None:
            await self._app(scope, receive, send)
            return
        vendor, reason = check_request(self._tokens, str(scope["path"]), list(scope.get("headers", [])))
        if vendor is None:
            body = refusal_body(reason)
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode("ascii")),
                        (b"www-authenticate", b"Bearer"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        scope["user"] = SimpleUser(vendor)
        scope["auth"] = AuthCredentials([SCOPE_LABEL])
        await self._app(scope, receive, send)
