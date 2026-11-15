"""Shared helpers for the Assignment 3 assistant tools.

Every tool handler returns a JSON string. Success is ``{"ok": true, ...}``; failure is
``{"ok": false, "error": {"code": ..., "message": ...}}`` with a message a user can read.
A tool never raises to the agent: an upstream failure degrades to a clear message.
Standard library only.
"""

from __future__ import annotations

import json
import math
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_BYTES = 2_000_000


class UpstreamError(Exception):
    """An upstream service failed, timed out, or returned something unusable."""

    def __init__(self, code: str, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class BadArgument(UpstreamError):
    """A tool argument that cannot be used. It is an ``UpstreamError`` with the code
    ``bad_argument``, so every handler that turns an ``UpstreamError`` into ``fail()`` JSON
    answers it as a refused argument instead of an internal error."""

    def __init__(self, message: str) -> None:
        super().__init__("bad_argument", message)


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UpstreamError(
                "bad_response", "The service returned data that is not JSON."
            ) from exc


# A transport performs one HTTP request. Tests pass a fake; production uses urllib.
Transport = Callable[[str, str, Mapping[str, str], bytes | None, float], HttpResponse]


def urllib_transport(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
) -> HttpResponse:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise UpstreamError("bad_url", "Only https URLs are allowed.")
    request = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise UpstreamError("too_large", "The service response was too large.")
            return HttpResponse(response.status, data, dict(response.headers.items()))
    except urllib.error.HTTPError as exc:
        return HttpResponse(exc.code, exc.read(MAX_RESPONSE_BYTES), dict(exc.headers.items()))
    except TimeoutError as exc:
        raise UpstreamError("timeout", "The service did not answer in time.") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise UpstreamError("unreachable", "The service could not be reached.") from exc


def request_json(
    transport: Transport,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    payload: Any = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> Any:
    """Send one request and return the decoded JSON body, or raise UpstreamError."""
    send_headers = {"Accept": "application/json", **(headers or {})}
    body: bytes | None = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        send_headers.setdefault("Content-Type", "application/json")
    response = transport(method, url, send_headers, body, timeout)
    if response.status == 401 or response.status == 403:
        raise UpstreamError(
            "unauthorized", "The service rejected the credentials.", response.status
        )
    if response.status == 429:
        raise UpstreamError(
            "rate_limited", "The service is rate limiting requests.", response.status
        )
    if response.status >= 400:
        raise UpstreamError(
            "http_error", f"The service answered with HTTP {response.status}.", response.status
        )
    if not response.body:
        return {}
    return response.json()


def ok(**fields: Any) -> str:
    return json.dumps({"ok": True, **fields}, ensure_ascii=True, sort_keys=True)


def fail(code: str, message: str) -> str:
    return json.dumps(
        {"ok": False, "error": {"code": code, "message": message}},
        ensure_ascii=True,
        sort_keys=True,
    )


def fail_from(exc: UpstreamError, service: str) -> str:
    return fail(exc.code, f"{service}: {exc.message}")


ToolHandler = Callable[..., str]


@dataclass(frozen=True)
class ToolSpec:
    """One tool the plugin registers with Hermes."""

    name: str
    description: str
    parameters: dict[str, Any]
    handler: ToolHandler

    def schema(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass(frozen=True)
class SkillInfo:
    """One skill: a named group of tools with a documented purpose."""

    name: str
    summary: str
    tools: tuple[ToolSpec, ...]


def string_arg(
    args: Mapping[str, Any], key: str, *, default: str = "", max_length: int = 2000
) -> str:
    value = args.get(key, default)
    if not isinstance(value, str):
        value = str(value)
    return value.strip()[:max_length]


def int_arg(args: Mapping[str, Any], key: str, *, default: int, low: int, high: int) -> int:
    """A whole number argument held between ``low`` and ``high``; ``default`` when it is
    missing or not a number.

    A number that is not finite (``Infinity`` or ``NaN``, which a JSON reader accepts) is
    refused with ``BadArgument`` instead of being turned into an internal error by the
    ``OverflowError`` that ``int`` raises for it.
    """
    raw = args.get(key, default)
    if isinstance(raw, float) and not math.isfinite(raw):
        raise BadArgument(f"{key} must be a finite number.")
    try:
        value = int(raw)
    except OverflowError as exc:
        raise BadArgument(f"{key} must be a finite number.") from exc
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))
