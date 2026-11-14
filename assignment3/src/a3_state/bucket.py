# Adapted from https://cloud.google.com/storage/docs/json_api/v1 - GCS JSON API object calls
"""A small Cloud Storage client over the JSON API, standard library only.

``Bucket`` is the interface the rest of the package uses; ``GcsBucket`` is the
real implementation and the tests supply an in-process one. Create-only writes
send ``ifGenerationMatch=0`` so that the service refuses a second write of the
same object with HTTP 412: that precondition is what makes blobs and markers
safe to write more than once.

The access token comes from the instance metadata server, is cached in memory
only, and never appears in a log line, an exception message or a ``repr``.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.message import Message
from typing import IO, Protocol
from urllib.parse import quote, urlsplit

from a3_state import COMPONENT
from a3_state.config import Settings

TOKEN_PATH = "/computeMetadata/v1/instance/service-accounts/default/token"
TOKEN_REFRESH_MARGIN_SECONDS = 60.0
DEFAULT_ATTEMPTS = 3
DEFAULT_BACKOFF_SECONDS = 0.2
MAX_LIST_PAGES = 10_000
LIST_FIELDS = "items(name,size,generation,updated),nextPageToken"
_ROLE_CHARS = re.compile(r"[^a-z0-9_-]")


class BucketError(Exception):
    """A bucket call failed. The message holds an operation and a status, never a token."""


class BucketUnavailable(BucketError):
    """The bucket cannot be reached or refuses the caller.

    Network error, timeout, HTTP 5xx, 429, 401 or 403, a token failure, or no
    bucket configured. The caller degrades and tries again later.
    """


class PreconditionFailed(BucketError):
    """HTTP 412: a create-only write found that the object already exists."""


class ObjectNotFound(BucketError):
    """HTTP 404: the object does not exist."""


@dataclass(frozen=True)
class ObjectInfo:
    """One row of a listing."""

    name: str
    size: int
    generation: str
    updated: str


@dataclass(frozen=True)
class HttpResponse:
    """What a transport returns for any HTTP status."""

    status: int
    headers: Mapping[str, str]
    body: bytes


# (method, url, headers, body, timeout seconds) -> response. A transport returns
# a response for every HTTP status and raises BucketUnavailable when no response
# arrived (connection refused, reset, timeout).
Transport = Callable[[str, str, Mapping[str, str], bytes | None, float], HttpResponse]

# Named outside the classes below: each of them has a method called ``list``.
ObjectInfoList = list[ObjectInfo]


class Bucket(Protocol):
    """The object store the state sync needs. Implementations raise only BucketError."""

    def put(self, name: str, data: bytes, *, create_only: bool = False) -> None:
        """Write an object. With ``create_only`` an existing object raises PreconditionFailed."""
        ...

    def get(self, name: str) -> bytes:
        """Read an object. A missing object raises ObjectNotFound."""
        ...

    def list(self, prefix: str) -> ObjectInfoList:
        """All objects whose name starts with ``prefix``, every page, sorted by name."""
        ...

    def delete(self, name: str) -> None:
        """Delete an object. A missing object is not an error."""
        ...

    def exists(self, name: str) -> bool:
        """True when the object exists."""
        ...


class TokenProvider(Protocol):
    """Supplies the bearer token for bucket requests."""

    def token(self) -> str:
        """A usable access token. Raises BucketUnavailable when none can be had."""
        ...

    def invalidate(self) -> None:
        """Forget the cached token (the service answered 401)."""
        ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses every redirect, so the bearer token is never sent to another host."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


# No proxy from the environment either: the token goes to the named host only.
_OPENER = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))


def default_transport(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
) -> HttpResponse:
    """Send one request with ``urllib``. No redirect is followed."""
    if urlsplit(url).scheme not in ("http", "https"):
        raise BucketUnavailable("request not sent: unsupported URL scheme")
    request = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            return HttpResponse(
                int(response.status), dict(response.headers.items()), response.read()
            )
    except urllib.error.HTTPError as error:
        try:
            payload = error.read()
        except (OSError, http.client.HTTPException):
            payload = b""
        finally:
            error.close()
        return HttpResponse(int(error.code), dict(error.headers.items()), payload)
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as error:
        # Only the type name: a URL error may quote the request.
        raise BucketUnavailable(f"network error: {type(error).__name__}") from None


def make_user_agent(role: str) -> str:
    """``a3-state/<role>/<pid>``: identifies the writing process in the request log."""
    cleaned = _ROLE_CHARS.sub("-", role.lower())[:32] or "unknown"
    return f"{COMPONENT}/{cleaned}/{os.getpid()}"


class MetadataTokenProvider:
    """Fetches the service-account token from the metadata server and caches it.

    The token is kept until 60 seconds before it expires. ``clock`` is a
    monotonic clock in seconds.
    """

    def __init__(
        self,
        endpoint: str,
        transport: Transport | None = None,
        clock: Callable[[], float] = time.monotonic,
        *,
        timeout: float = 5.0,
        user_agent: str = COMPONENT,
    ) -> None:
        self._endpoint = endpoint.rstrip("/")
        self._transport: Transport = transport if transport is not None else default_transport
        self._clock = clock
        self._timeout = timeout
        self._user_agent = user_agent
        self._lock = threading.Lock()
        self._token = ""
        self._good_until = 0.0

    def __repr__(self) -> str:
        return f"MetadataTokenProvider(endpoint={self._endpoint!r}, cached={bool(self._token)})"

    def invalidate(self) -> None:
        with self._lock:
            self._token = ""
            self._good_until = 0.0

    def token(self) -> str:
        with self._lock:
            if self._token and self._clock() < self._good_until:
                return self._token
            self._token = ""
            token, lifetime = self._fetch()
            self._token = token
            self._good_until = self._clock() + lifetime - TOKEN_REFRESH_MARGIN_SECONDS
            return token

    def _fetch(self) -> tuple[str, float]:
        headers = {"Metadata-Flavor": "Google", "User-Agent": self._user_agent}
        try:
            response = self._transport(
                "GET", self._endpoint + TOKEN_PATH, headers, None, self._timeout
            )
        except BucketUnavailable:
            raise
        except Exception as error:
            raise BucketUnavailable(f"token request failed: {type(error).__name__}") from None
        if response.status != 200:
            raise BucketUnavailable(f"token request failed: status {response.status}")
        try:
            payload = json.loads(response.body)
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise BucketUnavailable("token request failed: unreadable answer")
        token = payload.get("access_token")
        lifetime = payload.get("expires_in", 300)
        if not isinstance(token, str) or not token.strip():
            raise BucketUnavailable("token request failed: no token in the answer")
        if isinstance(lifetime, bool) or not isinstance(lifetime, int | float):
            lifetime = 300
        return token.strip(), float(lifetime)


class GcsBucket:
    """``Bucket`` over the Cloud Storage JSON API.

    ``user_agent`` is the full header value (see ``make_user_agent``). Network
    errors, 429 and 5xx are retried ``attempts`` times with a short backoff
    through ``sleep``; a 401 drops the cached token and is retried too.
    """

    def __init__(
        self,
        bucket: str,
        endpoint: str,
        token_provider: TokenProvider,
        transport: Transport | None,
        timeout: float,
        user_agent: str,
        *,
        sleep: Callable[[float], None] = time.sleep,
        attempts: int = DEFAULT_ATTEMPTS,
        backoff_seconds: float = DEFAULT_BACKOFF_SECONDS,
    ) -> None:
        self._bucket = bucket
        self._endpoint = endpoint.rstrip("/")
        self._tokens = token_provider
        self._transport: Transport = transport if transport is not None else default_transport
        self._timeout = timeout
        self._user_agent = user_agent
        self._sleep = sleep
        self._attempts = max(1, attempts)
        self._backoff = max(0.0, backoff_seconds)

    def __repr__(self) -> str:
        return f"GcsBucket(bucket={self._bucket!r}, endpoint={self._endpoint!r})"

    @property
    def user_agent(self) -> str:
        return self._user_agent

    # --- the five operations ----------------------------------------------------------

    def put(self, name: str, data: bytes, *, create_only: bool = False) -> None:
        self._require(name)
        url = f"{self._endpoint}/upload/storage/v1/b/{self._quoted_bucket()}/o"
        url += f"?uploadType=media&name={quote(name, safe='')}"
        if create_only:
            url += "&ifGenerationMatch=0"
        response, ambiguous = self._send(
            "POST", url, bytes(data), "upload", "application/octet-stream"
        )
        if response.status == 412 and create_only and ambiguous:
            # An earlier attempt of this same call may have stored the object
            # before its answer was lost. Identical bytes mean it is ours.
            if self._same_bytes(name, data):
                return
        self._check(response, "upload")

    def get(self, name: str) -> bytes:
        self._require(name)
        response, _ = self._send("GET", self._object_url(name) + "?alt=media", None, "download")
        self._check(response, "download")
        return response.body

    def list(self, prefix: str) -> ObjectInfoList:
        self._require(prefix)
        base = f"{self._endpoint}/storage/v1/b/{self._quoted_bucket()}/o"
        base += f"?prefix={quote(prefix, safe='')}&fields={quote(LIST_FIELDS, safe='(),')}"
        found: dict[str, ObjectInfo] = {}
        page_token = ""
        for _ in range(MAX_LIST_PAGES):
            url = base + (f"&pageToken={quote(page_token, safe='')}" if page_token else "")
            response, _ = self._send("GET", url, None, "list")
            self._check(response, "list")
            page_token = self._read_page(response.body, found)
            if not page_token:
                return sorted(found.values(), key=lambda info: info.name)
        raise BucketUnavailable("list failed: too many pages")

    def delete(self, name: str) -> None:
        self._require(name)
        response, _ = self._send("DELETE", self._object_url(name), None, "delete")
        if response.status != 404:
            self._check(response, "delete")

    def exists(self, name: str) -> bool:
        self._require(name)
        response, _ = self._send("GET", self._object_url(name) + "?fields=name", None, "stat")
        if response.status == 404:
            return False
        self._check(response, "stat")
        return True

    # --- helpers ----------------------------------------------------------------------

    def _require(self, name: str) -> None:
        if not self._bucket:
            raise BucketUnavailable("no bucket configured")
        if not name or "\x00" in name:
            raise BucketError("invalid object name")

    def _quoted_bucket(self) -> str:
        return quote(self._bucket, safe="")

    def _object_url(self, name: str) -> str:
        return f"{self._endpoint}/storage/v1/b/{self._quoted_bucket()}/o/{quote(name, safe='')}"

    def _same_bytes(self, name: str, data: bytes) -> bool:
        try:
            return self.get(name) == data
        except BucketError:
            return False

    def _send(
        self, method: str, url: str, body: bytes | None, operation: str, content_type: str = ""
    ) -> tuple[HttpResponse, bool]:
        """One call with bounded retry. Returns the response and whether a retry happened

        after an attempt whose outcome is unknown (the request may have been applied).
        """
        ambiguous = False
        last = "not attempted"
        for attempt in range(self._attempts):
            if attempt:
                self._sleep(self._backoff * (2 ** (attempt - 1)))
            try:
                token = self._tokens.token()
            except BucketUnavailable:
                last = "no access token"
                continue
            except Exception as error:
                last = f"no access token ({type(error).__name__})"
                continue
            headers = {"Authorization": "Bearer " + token, "User-Agent": self._user_agent}
            if content_type:
                headers["Content-Type"] = content_type
            try:
                response = self._transport(method, url, headers, body, self._timeout)
            except BucketUnavailable:
                last = "network error"
                ambiguous = True
                continue
            except Exception as error:
                last = f"transport error ({type(error).__name__})"
                ambiguous = True
                continue
            if response.status == 401:
                self._tokens.invalidate()
                last = "status 401"
                continue
            if response.status == 429 or response.status >= 500:
                last = f"status {response.status}"
                ambiguous = True
                continue
            return response, ambiguous
        raise BucketUnavailable(f"{operation} failed after {self._attempts} attempts: {last}")

    @staticmethod
    def _check(response: HttpResponse, operation: str) -> None:
        status = response.status
        if 200 <= status < 300:
            return
        if status == 404:
            raise ObjectNotFound(f"{operation}: object not found")
        if status == 412:
            raise PreconditionFailed(f"{operation}: the object already exists")
        if status == 403:
            raise BucketUnavailable(f"{operation}: access refused (status 403)")
        raise BucketError(f"{operation}: unexpected status {status}")

    @staticmethod
    def _read_page(body: bytes, found: dict[str, ObjectInfo]) -> str:
        try:
            payload = json.loads(body) if body.strip() else {}
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise BucketUnavailable("list failed: unreadable answer")
        items = payload.get("items", [])
        if not isinstance(items, list):
            raise BucketUnavailable("list failed: unreadable answer")
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                raise BucketUnavailable("list failed: unreadable answer")
            try:
                size = int(item.get("size", 0))
            except (TypeError, ValueError):
                size = 0
            found[item["name"]] = ObjectInfo(
                name=item["name"],
                size=size,
                generation=str(item.get("generation", "")),
                updated=str(item.get("updated", "")),
            )
        token = payload.get("nextPageToken", "")
        return token if isinstance(token, str) else ""


def open_bucket(settings: Settings, role: str, transport: Transport | None = None) -> Bucket | None:
    """The configured bucket for a process with the given role, or None when none is set."""
    if not settings.bucket:
        return None
    chosen: Transport = transport if transport is not None else default_transport
    agent = make_user_agent(role)
    tokens = MetadataTokenProvider(
        settings.metadata_endpoint,
        chosen,
        timeout=min(settings.http_timeout_seconds, 10.0),
        user_agent=agent,
    )
    return GcsBucket(
        settings.bucket,
        settings.gcs_endpoint,
        tokens,
        chosen,
        settings.http_timeout_seconds,
        agent,
    )
