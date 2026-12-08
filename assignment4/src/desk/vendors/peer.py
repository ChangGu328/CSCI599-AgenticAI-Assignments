"""desk's A2A client: the vendor directory (the allowlist) and the calls to one vendor agent (ADR 0091).

VendorDirectory is the allowlist of ADR 0014: desk calls only the endpoint of a vendor for which it holds a
bearer token (A4_VENDOR_TOKEN_<vendor code>) under the counterparty base URL (A4_VENDOR_BASE_URL). The
endpoint is computed by code from the vendor code that the invoice names; no model and no prompt chooses it
(check T-A2A-11). The card the vendor serves is checked against it: a card whose interface is not that
endpoint, is not JSON-RPC or does not declare protocol version 1.0 is refused, so an Agent Card can never
redirect a message (attack catalog ATK-05).

VendorPeer makes the calls with the SDK's own client, streaming and polling off, so every SendMessage is
blocking (ADR 0038). Its httpx client sends the vendor's bearer token in Authorization, the header
`A2A-Version: 1.0` on every request (the card fetch included), and on Cloud Run desk's identity token in
X-Serverless-Authorization, the alternative header Cloud Run reads. Every exchange is kept with its exact
request and response bytes and the names (never the values) of its request headers for the frame capture
(desk.vendors.capture). Each call has a timeout inside the segment deadline of ADR 0057.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

VERSION_HEADER = "A2A-Version"
PROTOCOL_VERSION = "1.0"
PROTOCOL_BINDING = "JSONRPC"
TOKEN_PREFIX = "A4_VENDOR_TOKEN_"
TOKEN_FILE_VARIABLE = "A4_VENDOR_TOKEN_FILE"
TOKEN_MIN_LENGTH = 24
VENDOR_CODE = re.compile(r"[A-Z][A-Z0-9]{0,15}", re.ASCII)
# A blocking send waits through the vendor agent's model turn (two calls of at most 60 s each in
# counterparty's routes); the bound keeps one exchange inside the 240 s segment deadline of ADR 0057, and
# desk.vendors.contact lowers it to what is left of the segment, so that several exchanges stay inside too.
SEND_TIMEOUT_SECONDS = 150.0
CONNECT_TIMEOUT_SECONDS = 5.0


class PeerRefusedError(Exception):
    """desk refuses to contact this vendor: not on the allowlist, or its card does not match the allowlist."""


class PeerUnavailableError(Exception):
    """The vendor agent did not answer: refused, timed out or answered with a transport error."""


def read_token_file(path: str) -> dict[str, str]:
    """The A4_VENDOR_TOKEN_<code> lines of a dotenv-format file; nothing when no file is named or it is unreadable."""
    if not path:
        return {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    found: dict[str, str] = {}
    for line in lines:
        name, sep, value = line.strip().partition("=")
        if sep and name.strip().startswith(TOKEN_PREFIX):
            found[name.strip()] = value.strip()
    return found


@dataclass(frozen=True)
class VendorDirectory:
    base_url: str
    tokens: Mapping[str, str] = field(default_factory=dict, repr=False)
    identity_header: Callable[[], str | None] | None = field(default=None, repr=False)

    @classmethod
    def from_env(
        cls, env: Mapping[str, str], identity_header: Callable[[], str | None] | None = None
    ) -> VendorDirectory:
        """The allowlist from A4_VENDOR_BASE_URL and the A4_VENDOR_TOKEN_<code> variables, or under Docker Compose
        the lines of the dotenv-format file that A4_VENDOR_TOKEN_FILE names."""
        env = {**read_token_file(env.get(TOKEN_FILE_VARIABLE, "").strip()), **env}
        tokens = {
            name[len(TOKEN_PREFIX) :]: value.strip()
            for name, value in env.items()
            if name.startswith(TOKEN_PREFIX)
            and name != TOKEN_FILE_VARIABLE  # the file's path, not the token of a vendor coded FILE
            and VENDOR_CODE.fullmatch(name[len(TOKEN_PREFIX) :])
            and len(value.strip()) >= TOKEN_MIN_LENGTH
        }
        return cls(
            base_url=env.get("A4_VENDOR_BASE_URL", "").strip().rstrip("/"),
            tokens=tokens,
            identity_header=identity_header,
        )

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.tokens)

    def allows(self, vendor_code: str) -> bool:
        return bool(self.base_url) and vendor_code in self.tokens

    def endpoint(self, vendor_code: str) -> str:
        return f"{self.base_url}/vendors/{vendor_code}/a2a"

    def card_base(self, vendor_code: str) -> str:
        return f"{self.base_url}/vendors/{vendor_code}"

    def listed_endpoints(self) -> list[str]:
        return [self.endpoint(code) for code in sorted(self.tokens)] if self.base_url else []

    def headers(self, vendor_code: str) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self.tokens[vendor_code]}", VERSION_HEADER: PROTOCOL_VERSION}
        if self.identity_header is not None:
            identity = self.identity_header()
            if identity:
                headers["X-Serverless-Authorization"] = f"Bearer {identity}"
        return headers


@dataclass(frozen=True)
class Exchange:
    """One HTTP exchange of the link, as the client sent and received it."""

    http_method: str
    url: str
    path: str
    a2a_version: str | None
    http_status: int
    request_body: bytes
    response_body: bytes
    elapsed_ms: int
    # The names (lower case) of the request's headers, never their values: the frame capture keeps the name of each
    # credential header with a fixed redaction marker (desk.vendors.capture).
    request_header_names: tuple[str, ...] = ()

    @property
    def rpc_method(self) -> str | None:
        try:
            body = json.loads(self.request_body) if self.request_body else None
        except ValueError:
            return None
        method = body.get("method") if isinstance(body, dict) else None
        return method if isinstance(method, str) else None


class ExchangeLog:
    """httpx event hooks that keep each exchange's exact bytes."""

    def __init__(self) -> None:
        self.exchanges: list[Exchange] = []
        self._started: dict[int, float] = {}

    async def on_request(self, request: httpx.Request) -> None:
        self._started[id(request)] = time.monotonic()

    async def on_response(self, response: httpx.Response) -> None:
        await response.aread()
        request = response.request
        started = self._started.pop(id(request), time.monotonic())
        self.exchanges.append(
            Exchange(
                http_method=request.method,
                url=str(request.url),
                path=request.url.path,
                a2a_version=request.headers.get(VERSION_HEADER),
                http_status=response.status_code,
                request_body=bytes(request.content),
                response_body=bytes(response.content),
                elapsed_ms=int((time.monotonic() - started) * 1000),
                request_header_names=tuple(sorted({name.lower() for name in request.headers})),
            )
        )

    def hooks(self) -> dict[str, list[Callable[..., Any]]]:
        return {"request": [self.on_request], "response": [self.on_response]}


def check_card(card: Any, expected_endpoint: str) -> None:
    """Refuses a card that would send desk anywhere but the allowlisted endpoint, or not over JSON-RPC 1.0."""
    interfaces = list(card.supported_interfaces)
    if not interfaces:
        raise PeerRefusedError("the vendor's card names no interface")
    for interface in interfaces:
        if interface.url != expected_endpoint:
            raise PeerRefusedError("the vendor's card names an endpoint that is not on desk's allowlist")
        if interface.protocol_binding != PROTOCOL_BINDING or interface.protocol_version != PROTOCOL_VERSION:
            raise PeerRefusedError("the vendor's card does not declare JSON-RPC with protocol version 1.0")


class VendorPeer:
    """The calls to one vendor agent for one exchange sequence; transport may be replaced in tests."""

    def __init__(
        self,
        directory: VendorDirectory,
        vendor_code: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = SEND_TIMEOUT_SECONDS,
    ) -> None:
        if not directory.allows(vendor_code):
            raise PeerRefusedError(f"vendor {vendor_code} is not on desk's allowlist")
        self.directory = directory
        self.vendor_code = vendor_code
        self.log = ExchangeLog()
        self._transport = transport
        self._timeout = timeout

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=self._transport,
            headers=self.directory.headers(self.vendor_code),
            timeout=httpx.Timeout(self._timeout, connect=min(self._timeout, CONNECT_TIMEOUT_SECONDS)),
            event_hooks=self.log.hooks(),
        )

    async def call(self, operation: Callable[[Any], Any]) -> tuple[Any, Any]:
        """Fetches and checks the card, builds the SDK client and runs operation(client): (card, result)."""
        from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
        from a2a.utils.errors import A2AError

        async with self._http() as http:
            try:
                card = await A2ACardResolver(http, self.directory.card_base(self.vendor_code)).get_agent_card()
            except (httpx.HTTPError, A2AError, ValueError) as error:
                raise PeerUnavailableError(f"the vendor's card could not be fetched: {type(error).__name__}") from None
            check_card(card, self.directory.endpoint(self.vendor_code))
            client = ClientFactory(ClientConfig(httpx_client=http, streaming=False, polling=False)).create(card)
            try:
                return card, await operation(client)
            except httpx.HTTPError as error:
                raise PeerUnavailableError(f"the vendor agent did not answer: {type(error).__name__}") from None
