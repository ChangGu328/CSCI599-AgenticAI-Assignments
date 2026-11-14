"""Client of the Google broker process (ADR 0041).

The broker keeps the Google token and listens on loopback. The plugin reaches it with
named operations over plain HTTP and a shared key. Two classes live here:

- ``BrokerClient`` sends one operation and returns the broker's JSON answer.
- ``BrokerGoogleClient`` offers the same methods as ``google_client.GoogleClient``
  (calendar read and insert, mail read and draft) on top of it, so the tools do not
  change. It has no method that delivers mail.

The address must be loopback: the key travels in a header, and plain HTTP is acceptable
only when the request never leaves the machine. Standard library only.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any

from .common import MAX_RESPONSE_BYTES, HttpResponse, Transport, UpstreamError
from .google_client import UNREAD_INBOX_QUERY

URL_ENV = "A3_BROKER_URL"
KEY_ENV = "A3_BROKER_KEY"
CALL_PATH = "/v1/call"
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost"})
DEFAULT_TIMEOUT_SECONDS = 4.0
# The broker refuses a shorter key (a3_broker.service.MIN_KEY_CHARS); a client holding one
# could never be answered, so it is treated as not configured.
MIN_KEY_CHARS = 16
UNAVAILABLE = "broker_unavailable"

_UNAVAILABLE_TEXT = (
    "The Google broker is not available right now, so mail and calendar cannot be reached."
)
# The broker prefixes Google failures with this; the tools add their own service name.
_GOOGLE_PREFIX = "Google: "


def loopback_base_url(base_url: object) -> str:
    """``http://127.0.0.1:<port>`` or ``http://localhost:<port>``, normalized; else ValueError.

    Anything else is refused: another host, https (the broker does not speak it), a path,
    a query, or credentials inside the URL. The message never quotes the value.
    """
    if not isinstance(base_url, str):
        raise ValueError("The broker address must be text.")
    text = base_url.strip()
    try:
        parts = urllib.parse.urlsplit(text)
        port = parts.port
    except ValueError:
        raise ValueError("The broker address is not a valid URL.") from None
    if parts.scheme != "http":
        raise ValueError("The broker address must start with http://.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("The broker address must not hold credentials.")
    if parts.hostname not in LOOPBACK_HOSTS:
        raise ValueError("The broker address must be 127.0.0.1 or localhost.")
    if port is None or not 1 <= port <= 65535:
        raise ValueError("The broker address needs a port.")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ValueError("The broker address must not have a path or a query.")
    return f"http://{parts.hostname}:{port}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is never followed: it could carry the broker key to another host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def loopback_transport(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
) -> HttpResponse:
    """One plain-HTTP request to a loopback address, and to nothing else.

    ``common.urllib_transport`` allows https only. This one allows http only for loopback
    hosts, ignores proxy settings of the environment (a proxy would see the key) and does
    not follow redirects.
    """
    try:
        target = loopback_base_url(urllib.parse.urlsplit(url)._replace(path="", query="").geturl())
    except ValueError:
        raise UpstreamError("bad_url", "Only loopback http URLs are allowed.") from None
    if not url.startswith(target + "/"):
        raise UpstreamError("bad_url", "Only loopback http URLs are allowed.")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
    try:
        with opener.open(request, timeout=timeout) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
            if len(data) > MAX_RESPONSE_BYTES:
                raise UpstreamError("too_large", "The broker response was too large.")
            return HttpResponse(response.status, data, dict(response.headers.items()))
    except urllib.error.HTTPError as exc:
        # The error holds the response body; close it here instead of at collection time.
        with exc:
            return HttpResponse(exc.code, exc.read(MAX_RESPONSE_BYTES), dict(exc.headers.items()))
    except TimeoutError as exc:
        raise UpstreamError("timeout", "The broker did not answer in time.") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise UpstreamError("unreachable", "The broker could not be reached.") from exc


class BrokerClient:
    """Sends named operations to the broker. Holds the shared key; never shows it."""

    def __init__(
        self,
        base_url: str,
        key: str,
        transport: Transport = loopback_transport,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._base_url = loopback_base_url(base_url)
        if not isinstance(key, str) or not key.strip():
            raise ValueError("The broker key is missing.")
        self._key = key.strip()
        self._transport = transport
        self._timeout = float(timeout)

    def __repr__(self) -> str:
        return f"BrokerClient({self._base_url!r})"

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def timeout(self) -> float:
        return self._timeout

    def call(
        self, op: str, args: Mapping[str, Any] | None = None, *, timeout: float | None = None
    ) -> dict[str, Any]:
        """Run one broker operation and return its JSON object.

        A refusal by the broker is a normal answer (``{"ok": false, "error": {...}}``).
        Only a broker that cannot be reached or does not answer as a broker raises
        ``UpstreamError("broker_unavailable", ...)``.
        """
        wait = self._timeout if timeout is None else max(0.05, float(timeout))
        try:
            body = json.dumps({"op": op, "args": dict(args or {})}).encode("utf-8")
        except (TypeError, ValueError):
            raise UpstreamError(
                "bad_argument", "The request could not be written as JSON."
            ) from None
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
        }
        try:
            response = self._transport("POST", self._base_url + CALL_PATH, headers, body, wait)
        except UpstreamError as exc:
            # The reason code is ours ("timeout", "unreachable"); no detail from the wire.
            raise UpstreamError(UNAVAILABLE, f"{_UNAVAILABLE_TEXT} ({exc.code})") from None
        except Exception:
            raise UpstreamError(UNAVAILABLE, _UNAVAILABLE_TEXT) from None
        if response.status in (401, 403):
            raise UpstreamError(
                UNAVAILABLE,
                "The Google broker refused the plugin's key, so mail and calendar cannot be "
                "reached. The broker key of the two processes must match.",
                response.status,
            )
        if response.status != 200:
            raise UpstreamError(
                UNAVAILABLE, f"{_UNAVAILABLE_TEXT} (HTTP {response.status})", response.status
            )
        try:
            data = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("ok"), bool):
            raise UpstreamError(UNAVAILABLE, f"{_UNAVAILABLE_TEXT} (bad answer)")
        return data


def error_of(answer: Mapping[str, Any]) -> tuple[str, str]:
    """``(code, message)`` of a refused broker answer, with safe fallbacks."""
    error = answer.get("error")
    code = error.get("code") if isinstance(error, Mapping) else None
    message = error.get("message") if isinstance(error, Mapping) else None
    if not isinstance(code, str) or not code:
        code = "broker_error"
    if not isinstance(message, str) or not message:
        message = "The Google broker refused the request."
    return code, message


def _raise_refusal(answer: Mapping[str, Any]) -> None:
    code, message = error_of(answer)
    if message.startswith(_GOOGLE_PREFIX):
        message = message[len(_GOOGLE_PREFIX) :]
    raise UpstreamError(code, message)


def _bad_shape() -> UpstreamError:
    return UpstreamError("bad_response", "The service returned data in an unexpected shape.")


class BrokerGoogleClient:
    """The ``google_client.GoogleApi`` methods, performed by the broker process.

    The token never enters this process. A broker refusal becomes the same
    ``UpstreamError`` the direct client would raise, so the tools degrade the same way.
    """

    def __init__(self, broker: BrokerClient) -> None:
        self._broker = broker

    @property
    def broker(self) -> BrokerClient:
        return self._broker

    def _result(self, op: str, args: Mapping[str, Any], field: str) -> Any:
        answer = self._broker.call(op, args)
        if answer.get("ok") is not True:
            _raise_refusal(answer)
        return answer.get(field)

    def list_events(
        self, calendar_id: str, time_min: str, time_max: str, max_results: int = 50
    ) -> list[dict[str, Any]]:
        items = self._result(
            "calendar.list_events",
            {
                "calendar_id": calendar_id,
                "time_min": time_min,
                "time_max": time_max,
                "max_results": max_results,
            },
            "items",
        )
        if not isinstance(items, list):
            raise _bad_shape()
        return [item for item in items if isinstance(item, dict)]

    def insert_event(self, calendar_id: str, event: Mapping[str, Any]) -> dict[str, Any]:
        created = self._result(
            "calendar.insert_event", {"calendar_id": calendar_id, "event": dict(event)}, "event"
        )
        if not isinstance(created, dict):
            raise _bad_shape()
        return created

    def list_message_ids(self, query: str = UNREAD_INBOX_QUERY, max_results: int = 5) -> list[str]:
        ids = self._result(
            "gmail.list_message_ids", {"query": query, "max_results": max_results}, "ids"
        )
        if not isinstance(ids, list):
            raise _bad_shape()
        return [item for item in ids if isinstance(item, str) and item]

    def get_message(self, message_id: str, message_format: str = "metadata") -> dict[str, Any]:
        if message_format not in ("metadata", "full"):
            raise ValueError("message_format must be 'metadata' or 'full'")
        message = self._result(
            "gmail.get_message",
            {"message_id": message_id, "message_format": message_format},
            "message",
        )
        if not isinstance(message, dict):
            raise _bad_shape()
        return message

    def create_draft(self, to: Sequence[str], subject: str, body: str) -> dict[str, Any]:
        """Save a draft in the mailbox. A draft is not delivered to anyone."""
        draft = self._result(
            "gmail.create_draft", {"to": list(to), "subject": subject, "body": body}, "draft"
        )
        if not isinstance(draft, dict):
            raise _bad_shape()
        return draft


def _text(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "")
    return value.strip() if isinstance(value, str) else ""


def requested(env: Mapping[str, str]) -> bool:
    """True when the environment names a broker, usable or not.

    A named broker that cannot be used must not fall back to a token in this process:
    the tools then answer "not configured" instead.
    """
    return bool(_text(env, URL_ENV))


def from_env(
    env: Mapping[str, str],
    *,
    transport: Transport = loopback_transport,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> BrokerClient | None:
    """The client for ``A3_BROKER_URL`` and ``A3_BROKER_KEY``; None when either is unusable.

    Never raises: a missing or malformed value degrades to "no broker".
    """
    url, key = _text(env, URL_ENV), _text(env, KEY_ENV)
    if not url or len(key) < MIN_KEY_CHARS:
        return None
    try:
        return BrokerClient(url, key, transport, timeout)
    except ValueError:
        return None
