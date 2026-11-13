# Adapted from https://developers.google.com/workspace/calendar/api/v3/reference and
# https://developers.google.com/workspace/gmail/api/reference/rest - endpoint paths and
# parameter names follow the public REST reference.
"""Thin Google REST client for the calendar and email skills.

The client reads calendars, inserts calendar events, reads mail and creates mail drafts.
It deliberately has no method that delivers mail: the one delivery call of the repository
lives in the broker process, behind a one-shot owner approval (ADR 0040, ADR 0041).
Standard library only.
"""

from __future__ import annotations

import base64
import functools
import os
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Protocol

from .common import (
    DEFAULT_TIMEOUT_SECONDS,
    Transport,
    UpstreamError,
    fail,
    fail_from,
    request_json,
)

CALENDAR_BASE_URL = "https://www.googleapis.com/calendar/v3"
GMAIL_BASE_URL = "https://gmail.googleapis.com/gmail/v1"
ACCESS_TOKEN_ENV = "A3_GOOGLE_ACCESS_TOKEN"
UNREAD_INBOX_QUERY = "is:unread in:inbox"
METADATA_HEADERS: tuple[str, ...] = ("From", "To", "Subject", "Date")

# Returns an OAuth access token, or raises UpstreamError("no_token", ...).
TokenProvider = Callable[[], str]


def env_token_provider() -> TokenProvider:
    """A provider that reads the access token from the environment on every call.

    Meant for early live tests. The token value is never logged or echoed.
    """

    def provide() -> str:
        token = os.environ.get(ACCESS_TOKEN_ENV, "").strip()
        if not token:
            raise UpstreamError(
                "no_token", "No Google access token is available; re-authorization is needed."
            )
        return token

    return provide


def build_raw_message(to: Sequence[str], subject: str, body: str) -> str:
    """Build an RFC 2822 message and return it base64url-encoded, as Gmail expects."""
    message = EmailMessage()
    message["To"] = ", ".join(to)
    message["Subject"] = subject
    message.set_content(body)
    return base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")


@dataclass(frozen=True)
class GoogleClient:
    """Calls the Google Calendar v3 and Gmail v1 REST endpoints with a Bearer token."""

    transport: Transport
    token_provider: TokenProvider
    timeout: float = DEFAULT_TIMEOUT_SECONDS

    def _call(self, method: str, url: str, payload: Any = None) -> dict[str, Any]:
        token = self.token_provider()
        if not isinstance(token, str) or not token.strip():
            raise UpstreamError(
                "no_token", "No Google access token is available; re-authorization is needed."
            )
        data = request_json(
            self.transport,
            method,
            url,
            headers={"Authorization": f"Bearer {token.strip()}"},
            payload=payload,
            timeout=self.timeout,
        )
        if not isinstance(data, dict):
            raise UpstreamError("bad_response", "The service returned data in an unexpected shape.")
        return data

    # Calendar v3 ------------------------------------------------------------------

    def list_events(
        self, calendar_id: str, time_min: str, time_max: str, max_results: int = 50
    ) -> list[dict[str, Any]]:
        """Events that overlap [time_min, time_max), recurring ones expanded, by start time."""
        query = urllib.parse.urlencode(
            {
                "timeMin": time_min,
                "timeMax": time_max,
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": str(max_results),
            }
        )
        calendar = urllib.parse.quote(calendar_id, safe="")
        data = self._call("GET", f"{CALENDAR_BASE_URL}/calendars/{calendar}/events?{query}")
        items = data.get("items", [])
        if not isinstance(items, list):
            raise UpstreamError("bad_response", "The service returned data in an unexpected shape.")
        return [item for item in items if isinstance(item, dict)]

    def insert_event(self, calendar_id: str, event: Mapping[str, Any]) -> dict[str, Any]:
        calendar = urllib.parse.quote(calendar_id, safe="")
        return self._call(
            "POST", f"{CALENDAR_BASE_URL}/calendars/{calendar}/events", payload=dict(event)
        )

    # Gmail v1 ---------------------------------------------------------------------

    def list_message_ids(self, query: str = UNREAD_INBOX_QUERY, max_results: int = 5) -> list[str]:
        params = urllib.parse.urlencode({"q": query, "maxResults": str(max_results)})
        data = self._call("GET", f"{GMAIL_BASE_URL}/users/me/messages?{params}")
        messages = data.get("messages", [])
        if not isinstance(messages, list):
            raise UpstreamError("bad_response", "The service returned data in an unexpected shape.")
        ids: list[str] = []
        for entry in messages:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]:
                ids.append(entry["id"])
        return ids

    def get_message(self, message_id: str, message_format: str = "metadata") -> dict[str, Any]:
        """Fetch one message; message_format is "metadata" (headers, snippet) or "full"."""
        if message_format not in ("metadata", "full"):
            raise ValueError("message_format must be 'metadata' or 'full'")
        params: list[tuple[str, str]] = [("format", message_format)]
        if message_format == "metadata":
            params.extend(("metadataHeaders", name) for name in METADATA_HEADERS)
        path = urllib.parse.quote(message_id, safe="")
        query = urllib.parse.urlencode(params)
        return self._call("GET", f"{GMAIL_BASE_URL}/users/me/messages/{path}?{query}")

    def create_draft(self, to: Sequence[str], subject: str, body: str) -> dict[str, Any]:
        """Save a draft in the mailbox. A draft is not delivered to anyone."""
        payload = {"message": {"raw": build_raw_message(to, subject, body)}}
        return self._call("POST", f"{GMAIL_BASE_URL}/users/me/drafts", payload=payload)


class GoogleApi(Protocol):
    """What the calendar and email tools need from a Google client.

    Two classes provide it: ``GoogleClient`` (direct REST calls with a token in this
    process, for local development) and ``broker_client.BrokerGoogleClient`` (the same
    calls made by the broker process, which keeps the token). Neither can deliver mail.
    """

    def list_events(
        self, calendar_id: str, time_min: str, time_max: str, max_results: int = 50
    ) -> list[dict[str, Any]]: ...

    def insert_event(self, calendar_id: str, event: Mapping[str, Any]) -> dict[str, Any]: ...

    def list_message_ids(
        self, query: str = UNREAD_INBOX_QUERY, max_results: int = 5
    ) -> list[str]: ...

    def get_message(self, message_id: str, message_format: str = "metadata") -> dict[str, Any]: ...

    def create_draft(self, to: Sequence[str], subject: str, body: str) -> dict[str, Any]: ...


_client: GoogleApi | None = None


def configure(client: GoogleApi | None) -> None:
    """Install the client the tools use (the plugin and tests call this); None removes it."""
    global _client
    _client = client


def get_client() -> GoogleApi:
    """The configured client, or UpstreamError("not_configured", ...) when there is none."""
    if _client is None:
        raise UpstreamError(
            "not_configured", "Google access is not configured, so this tool cannot run yet."
        )
    return _client


def safe_handler(service: str) -> Callable[[Callable[..., str]], Callable[..., str]]:
    """Wrap a tool handler so that it always returns a JSON string and never raises."""

    def decorate(handler: Callable[..., str]) -> Callable[..., str]:
        @functools.wraps(handler)
        def wrapper(args: dict[str, Any] | None = None, **kwargs: Any) -> str:
            try:
                return handler(args if isinstance(args, dict) else {}, **kwargs)
            except UpstreamError as exc:
                return fail_from(exc, service)
            except Exception:  # A tool must degrade to a message, whatever went wrong.
                return fail("internal_error", f"{service}: The tool hit an unexpected error.")

        return wrapper

    return decorate
