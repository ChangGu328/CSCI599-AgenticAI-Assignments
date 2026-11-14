# Adapted from https://developers.google.com/identity/protocols/oauth2/web-server#offline and
# https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/send -
# the refresh request fields and the send path follow the public REST reference.
"""Google credentials and the one Gmail send call (ADR 0040, ADR 0041).

This module is the only code in the repository that reads the OAuth client
file and the refresh-token file, the only code that calls the Google token
endpoint, and the only code with a Gmail send path. The agent process imports
none of it. Standard library only.

No function here returns a credential to a caller outside the broker process:
``TokenSource.access_token`` feeds the broker's own Google client, and
``TokenSource.secrets_for_redaction`` exists only so that the service can
remove those values from everything it answers. ``TokenSource.fingerprint``
returns 12 hex characters of a SHA-256 digest, which tell a holder of the
refresh token whether the broker has loaded that same token and tell nobody
else anything.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.parse
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from a3_assistant.common import (
    DEFAULT_TIMEOUT_SECONDS,
    HttpResponse,
    Transport,
    UpstreamError,
    request_json,
)
from a3_assistant.google_client import GMAIL_BASE_URL, GoogleClient, build_raw_message

__all__ = [
    "EXPIRY_MARGIN_SECONDS",
    "FINGERPRINT_CHARS",
    "MIN_CALL_SECONDS",
    "MIN_SECRET_CHARS",
    "SEND_URL",
    "TOKEN_URL",
    "DeadlineExceeded",
    "OperationDeadline",
    "SendError",
    "TokenSource",
    "deadline_transport",
    "send_message",
]

TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = f"{GMAIL_BASE_URL}/users/me/messages/send"

# An access token is treated as expired this long before Google says so, so a
# call that starts just before the deadline does not fail halfway.
EXPIRY_MARGIN_SECONDS = 60.0
# A credential file is a few hundred bytes; anything larger is not one.
MAX_CREDENTIAL_FILE_BYTES = 64 * 1024
# Shorter values are not scrubbed: replacing a two-letter string everywhere
# would destroy every answer and hide nothing.
MIN_SECRET_CHARS = 6
# Values of replaced files stay known for scrubbing: an upstream error that
# arrives after a re-authorization may still echo the previous token.
_REMEMBERED_SECRETS = 24

# Hex characters of the SHA-256 of the loaded refresh token that the broker
# reports as "which token do I hold" (48 bits; see TokenSource.fingerprint).
FINGERPRINT_CHARS = 12

# With less time than this left, a Google request is not started at all.
MIN_CALL_SECONDS = 0.05

_NO_FILES = "The Google credential files are missing or unreadable; authorization is needed."
_BAD_CLIENT = "The Google client file is not in a usable format."
_BAD_TOKEN = "The Google token file holds no refresh token; authorization is needed."
_REFUSED = "Google refused the stored authorization; re-authorization is needed."

# (inode, modification time in ns, size) of the client file, then of the token file.
_Signature = tuple[tuple[int, int, int], tuple[int, int, int]]


@dataclass(frozen=True)
class _Credentials:
    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


class DeadlineExceeded(UpstreamError):
    """The operation ran out of time BEFORE a Google request was made.

    The code is "timeout", like a late answer, but this class proves that the
    request in question never left the broker.
    """

    def __init__(self) -> None:
        super().__init__(
            "timeout", "The broker ran out of time before the Google request could be made."
        )


class SendError(UpstreamError):
    """A failed send, with whether the send request itself was handed to the transport."""

    def __init__(self, error: UpstreamError, *, request_made: bool) -> None:
        super().__init__(error.code, error.message, error.status)
        self.request_made = request_made


class OperationDeadline:
    """One time limit for everything a broker operation does, kept per thread.

    The service starts it when an operation begins. The token refresh and
    every Google call of that operation then get only the time that is left,
    so the operation as a whole ends before the plugin stops waiting.
    """

    def __init__(self, timer: Callable[[], float] = time.monotonic) -> None:
        self._timer = timer
        self._local = threading.local()

    @contextmanager
    def running(self, seconds: float) -> Iterator[None]:
        """Limit the calling thread's work inside the block to ``seconds`` in total."""
        previous = getattr(self._local, "until", None)
        self._local.until = self._timer() + seconds
        try:
            yield
        finally:
            self._local.until = previous

    def remaining(self) -> float | None:
        """Seconds left for the calling thread; None when no operation is running."""
        until = getattr(self._local, "until", None)
        if until is None:
            return None
        return float(until) - self._timer()


def deadline_transport(transport: Transport, deadline: OperationDeadline) -> Transport:
    """A transport that gives each request at most the time the operation has left."""

    def bounded(
        method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        left = deadline.remaining()
        if left is None:
            return transport(method, url, headers, body, timeout)
        if left < MIN_CALL_SECONDS:
            raise DeadlineExceeded()
        return transport(method, url, headers, body, min(timeout, left))

    return bounded


class TokenSource:
    """Turns the two credential files into a short-lived access token.

    The files are examined on every call. A changed file drops the cached
    access token, so a re-authorization takes effect with no restart
    (ADR 0041 point 3). Thread-safe; one refresh runs at a time.

    Two locks. ``_refresh_lock`` serializes file checks and refreshes and is
    held across the token request. ``_state_lock`` guards the redaction list
    and the stale flag; it is never held across a network or file call, so
    ``secrets_for_redaction`` and ``invalidate`` never wait for Google.
    """

    def __init__(
        self,
        *,
        client_path: Path,
        token_path: Path,
        transport: Transport,
        clock: Callable[[], float] = time.time,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        deadline: OperationDeadline | None = None,
    ) -> None:
        self._client_path = Path(client_path)
        self._token_path = Path(token_path)
        self._transport = transport
        self._clock = clock
        self._timeout = timeout
        # Bounds the wait for another thread's refresh; the transport given
        # here is expected to be bounded by the same deadline already.
        self._deadline = deadline
        self._refresh_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._signature: _Signature | None = None
        self._credentials: _Credentials | None = None
        self._access_token = ""
        self._valid_until = 0.0
        # Guarded by _state_lock. The values in use are held apart from the
        # bounded history, so no number of refreshes can push them out.
        self._file_secrets: tuple[str, ...] = ()
        self._current_access = ""
        self._stale = False
        self._seen: deque[str] = deque(maxlen=_REMEMBERED_SECRETS)
        # Guarded by _state_lock: the fingerprint of the refresh token that
        # _credentials holds, "" while no usable credentials are loaded.
        self._fingerprint = ""

    def __repr__(self) -> str:
        # Never the paths' contents, never a value.
        return f"TokenSource(loaded={self._credentials is not None})"

    # ------------------------------------------------------------------ files

    def files_present(self) -> bool:
        """True when both files exist. No file is read and no request is made."""
        try:
            self._stat()
        except UpstreamError:
            return False
        return True

    def _stat(self) -> _Signature:
        try:
            client = os.stat(self._client_path)
            token = os.stat(self._token_path)
        except (OSError, ValueError):
            raise UpstreamError("no_token", _NO_FILES) from None
        # The inode is part of the signature: an atomic replace by a file of
        # the same size within one clock tick would otherwise go unseen.
        return (
            (client.st_ino, client.st_mtime_ns, client.st_size),
            (token.st_ino, token.st_mtime_ns, token.st_size),
        )

    @staticmethod
    def _read_object(path: Path) -> dict[str, Any] | None:
        try:
            with open(path, "rb") as handle:
                raw = handle.read(MAX_CREDENTIAL_FILE_BYTES + 1)
        except OSError:
            raise UpstreamError("no_token", _NO_FILES) from None
        if len(raw) > MAX_CREDENTIAL_FILE_BYTES:
            return None
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _load(self) -> _Credentials:
        client = self._read_object(self._client_path)
        token = self._read_object(self._token_path)
        if client is None:
            raise UpstreamError("no_token", _BAD_CLIENT)
        # Google's download wraps the fields in "installed" or "web"; a flat
        # object with the same two fields is accepted as well.
        for wrapper in ("installed", "web"):
            inner = client.get(wrapper)
            if isinstance(inner, dict):
                client = inner
                break
        client_id = _text(client.get("client_id"))
        client_secret = _text(client.get("client_secret"))
        refresh_token = _text(token.get("refresh_token")) if token is not None else ""
        # Remember before judging: a half-usable file still holds real values.
        self._remember(client_secret, refresh_token)
        with self._state_lock:
            self._file_secrets = (client_secret, refresh_token)
        if not client_id or not client_secret:
            raise UpstreamError("no_token", _BAD_CLIENT)
        if not refresh_token:
            raise UpstreamError("no_token", _BAD_TOKEN)
        return _Credentials(client_id, client_secret, refresh_token)

    def _hold(self, credentials: _Credentials | None) -> None:
        """Set the credentials in use together with their fingerprint."""
        mark = ""
        if credentials is not None:
            digest = hashlib.sha256(credentials.refresh_token.encode("utf-8", "replace"))
            mark = digest.hexdigest()[:FINGERPRINT_CHARS]
        self._credentials = credentials
        with self._state_lock:
            self._fingerprint = mark

    def fingerprint(self) -> str:
        """Which refresh token is loaded: 12 hex characters, or "" when none is.

        The first ``FINGERPRINT_CHARS`` characters of the SHA-256 of the
        refresh token that was last loaded from the token file and is in use.
        It reports what this object holds in memory, not what the file says
        now: a replaced file shows here only after the next ``access_token``
        call has loaded it. No file is read, no request is made, and it never
        waits for a refresh. The value identifies a token to somebody who
        already has that token; the token cannot be derived from it.
        """
        with self._state_lock:
            return self._fingerprint

    def _remember(self, *values: str) -> None:
        with self._state_lock:
            for value in values:
                if len(value) >= MIN_SECRET_CHARS and value not in self._seen:
                    self._seen.append(value)

    # ----------------------------------------------------------------- tokens

    def access_token(self) -> str:
        """A valid access token, or ``UpstreamError`` with a message that holds no value."""
        left = self._deadline.remaining() if self._deadline is not None else None
        if left is None:
            acquired = self._refresh_lock.acquire()
        else:
            # Another thread's refresh may be in flight: wait for it only as
            # long as this operation has.
            acquired = left >= MIN_CALL_SECONDS and self._refresh_lock.acquire(timeout=left)
        if not acquired:
            raise DeadlineExceeded()
        try:
            with self._state_lock:
                stale, self._stale = self._stale, False
            if stale:
                self._access_token = ""
                self._valid_until = 0.0
            signature = self._stat()
            credentials = self._credentials
            if credentials is None or signature != self._signature:
                self._access_token = ""
                self._valid_until = 0.0
                self._hold(None)
                credentials = self._load()
                self._hold(credentials)
                self._signature = signature
            if self._access_token and self._clock() < self._valid_until:
                return self._access_token
            return self._refresh(credentials)
        finally:
            self._refresh_lock.release()

    def invalidate(self) -> None:
        """Forget the cached access token (Google answered 401 with it).

        Only a flag is set, so this never waits for a refresh in flight; the
        next ``access_token`` call drops the cached value.
        """
        with self._state_lock:
            self._stale = True

    def _refresh(self, credentials: _Credentials) -> str:
        form = urllib.parse.urlencode(
            {
                "client_id": credentials.client_id,
                "client_secret": credentials.client_secret,
                "refresh_token": credentials.refresh_token,
                "grant_type": "refresh_token",
            }
        ).encode("ascii")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        try:
            response = self._transport("POST", TOKEN_URL, headers, form, self._timeout)
        except UpstreamError:
            raise
        except Exception:
            # "from None": the original error may quote the request, which
            # holds the client secret and the refresh token.
            raise UpstreamError(
                "unreachable", "The Google token service could not be reached."
            ) from None
        status = response.status
        if status in (400, 401, 403):
            # 400 invalid_grant: the refresh token was revoked or has expired.
            raise UpstreamError("unauthorized", _REFUSED, status)
        if status == 429:
            raise UpstreamError(
                "rate_limited", "The Google token service is rate limiting requests.", status
            )
        if status >= 400:
            raise UpstreamError(
                "http_error", f"The Google token service answered with HTTP {status}.", status
            )
        try:
            data = response.json()
        except UpstreamError:
            raise UpstreamError(
                "bad_response", "The Google token service returned data that is not JSON."
            ) from None
        token = _text(data.get("access_token")) if isinstance(data, dict) else ""
        if not token:
            raise UpstreamError(
                "bad_response", "The Google token service returned no access token."
            )
        lifetime = data.get("expires_in")
        if isinstance(lifetime, bool) or not isinstance(lifetime, int | float):
            lifetime = 0.0
        self._remember(token)
        with self._state_lock:
            self._current_access = token
        self._access_token = token
        # Without a stated lifetime the token is used once and fetched again.
        self._valid_until = self._clock() + max(0.0, float(lifetime) - EXPIRY_MARGIN_SECONDS)
        return token

    def secrets_for_redaction(self) -> tuple[str, ...]:
        """Current and recently replaced secret values. For scrubbing only.

        The service passes them to its redaction step and nowhere else. No
        broker operation returns them. The client secret, the refresh token
        and the access token in use are always included, however many values
        the bounded history has seen since. Never waits for a refresh.
        """
        with self._state_lock:
            pinned = (*self._file_secrets, self._current_access)
            history = tuple(self._seen)
        values: list[str] = []
        for value in (*pinned, *history):
            if len(value) >= MIN_SECRET_CHARS and value not in values:
                values.append(value)
        return tuple(values)


def send_message(
    client: GoogleClient, to: Sequence[str], subject: str, body: str
) -> dict[str, Any]:
    """Deliver one mail. THE ONLY Gmail send call in the repository.

    The service calls it only with the content that ``ApprovalStore.consume``
    returned, which means after a one-shot owner approval (ADR 0040).

    Every failure is a ``SendError``. Its ``request_made`` is False when the
    failure happened before the send request was handed to the transport
    (building the message, getting the token, no time left): then nothing can
    have been sent. When it is True the mail may have left.
    """
    recipients = [to] if isinstance(to, str) else list(to)
    try:
        if not recipients:
            raise UpstreamError("bad_argument", "A send needs at least one recipient.")
        try:
            raw = build_raw_message(recipients, subject, body)
        except (ValueError, TypeError, LookupError):
            # The mail library refuses header values that would add a header.
            raise UpstreamError(
                "bad_argument", "The message could not be built from these values."
            ) from None
        token = client.token_provider()
        if not isinstance(token, str) or not token.strip():
            raise UpstreamError(
                "no_token", "No Google access token is available; re-authorization is needed."
            )
    except UpstreamError as exc:
        raise SendError(exc, request_made=False) from None
    try:
        data = request_json(
            client.transport,
            "POST",
            SEND_URL,
            headers={"Authorization": f"Bearer {token.strip()}"},
            payload={"raw": raw},
            timeout=client.timeout,
        )
        if not isinstance(data, dict):
            raise UpstreamError("bad_response", "The service returned data in an unexpected shape.")
    except DeadlineExceeded as exc:
        # Raised by the bounded transport instead of making the request.
        raise SendError(exc, request_made=False) from None
    except UpstreamError as exc:
        raise SendError(exc, request_made=True) from None
    return data
