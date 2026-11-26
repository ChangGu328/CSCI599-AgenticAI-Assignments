"""Identity on every edge (ADR 0014): service identities on the internal edges, and password checks for
the session sign-in of the clerk and the controller.

Internal edges (gate to desk, scheduler to desk, scheduler to gate). desk and gate also serve
browsers, so the platform admits unauthenticated requests and each internal endpoint checks the
caller itself:

- `google` mode (Cloud Run): the caller sends an identity token of its service account, minted for
  the target's URL; the target verifies its signature, issuer and audience with google-auth and
  accepts only the service-account emails it is configured with.
- `shared-secret` mode (Docker Compose stand-in): the caller sends the edge's shared secret in a
  header; the target compares it in constant time.

Either way a call without the credential, or with a wrong one, is refused and changes nothing; a
target whose credential configuration is absent refuses every call (fail closed) and reports the
problem on its health endpoint.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .settings import Secret

EDGE_TOKEN_HEADER = "x-a4-edge-token"
GOOGLE_ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})


class EdgeRefusedError(Exception):
    """A call on an internal edge without a valid credential; the reason is safe to show.

    status is 401 when no credential was presented and 403 when one was presented and refused, or
    when the edge has no credential configured.
    """

    def __init__(self, reason: str, *, status: int = 403) -> None:
        super().__init__(reason)
        self.status = status


@dataclass(frozen=True)
class Caller:
    identity: str
    mode: str


class EdgeVerifier(Protocol):
    def verify(self, headers: Mapping[str, str]) -> Caller: ...


class SharedSecretVerifier:
    """Compose stand-in: the edge's shared secret in the x-a4-edge-token header."""

    def __init__(self, edge: str, secret: Secret | None) -> None:
        self.edge = edge
        self._secret = secret

    def verify(self, headers: Mapping[str, str]) -> Caller:
        if self._secret is None:
            raise EdgeRefusedError(f"the {self.edge} edge has no credential configured")
        presented = headers.get(EDGE_TOKEN_HEADER, "")
        if not presented:
            raise EdgeRefusedError("no edge credential", status=401)
        if not hmac.compare_digest(presented.encode(), self._secret.reveal().encode()):
            raise EdgeRefusedError("wrong edge credential")
        return Caller(identity=f"{self.edge}-peer", mode="shared-secret")


TokenVerifyFunction = Callable[[str, str], Mapping[str, Any]]


def google_verify(token: str, audience: str) -> Mapping[str, Any]:
    """Verifies a Google-signed identity token for the audience; raises ValueError when it is not valid."""
    import google.auth.transport.requests
    import google.oauth2.id_token

    verify: Callable[..., Mapping[str, Any]] = google.oauth2.id_token.verify_oauth2_token
    return verify(token, google.auth.transport.requests.Request(), audience=audience)


class GoogleIdentityVerifier:
    """Cloud Run: an identity token of an allowed service account, minted for this service's URL."""

    def __init__(
        self,
        audience: str | None,
        allowed_callers: frozenset[str],
        verify_function: TokenVerifyFunction = google_verify,
    ) -> None:
        self._audience = audience
        self._allowed = allowed_callers
        self._verify = verify_function

    def verify(self, headers: Mapping[str, str]) -> Caller:
        if not self._audience or not self._allowed:
            raise EdgeRefusedError("the edge has no audience or no allowed caller configured")
        scheme, _, token = headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise EdgeRefusedError("no identity token", status=401)
        try:
            claims = self._verify(token, self._audience)
        except Exception:
            raise EdgeRefusedError("the identity token is not valid for this service") from None
        if claims.get("iss") not in GOOGLE_ISSUERS:
            raise EdgeRefusedError("the identity token has the wrong issuer")
        email = claims.get("email")
        if claims.get("email_verified") is not True or not isinstance(email, str) or email not in self._allowed:
            raise EdgeRefusedError("the caller is not allowed on this edge")
        return Caller(identity=email, mode="google")


class EdgeCredentials(Protocol):
    """The caller's side of an internal edge: the headers that carry its credential."""

    def headers_for(self, audience: str) -> dict[str, str]: ...


class SharedSecretCredentials:
    def __init__(self, secret: Secret | None) -> None:
        self._secret = secret

    def headers_for(self, audience: str) -> dict[str, str]:
        return {EDGE_TOKEN_HEADER: self._secret.reveal()} if self._secret is not None else {}


class GoogleIdentityCredentials:
    """Mints an identity token of this service's account from the metadata server, for the target URL."""

    def headers_for(self, audience: str) -> dict[str, str]:
        import google.auth.transport.requests
        import google.oauth2.id_token

        fetch: Callable[..., object] = google.oauth2.id_token.fetch_id_token
        return {"authorization": f"Bearer {fetch(google.auth.transport.requests.Request(), audience)}"}


# Password hashes of the session sign-in: scrypt with a random salt, in one self-describing string.
SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
_SCRYPT_LENGTH = 32


def hash_password(password: str, *, salt: bytes | None = None) -> str:
    salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=_SCRYPT_LENGTH)
    encode = base64.urlsafe_b64encode
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${encode(salt).decode()}${encode(digest).decode()}"


def check_password(password: str, stored: str) -> bool:
    """Whether the password matches the stored hash; a malformed hash never matches."""
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.urlsafe_b64decode(digest)
        actual = hashlib.scrypt(
            password.encode(),
            salt=base64.urlsafe_b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def new_form_token() -> str:
    """An anti-forgery token for the forms of one session."""
    return secrets.token_urlsafe(32)


def form_token_matches(session_token: object, presented: object) -> bool:
    return (
        isinstance(session_token, str)
        and isinstance(presented, str)
        and bool(session_token)
        and hmac.compare_digest(session_token.encode(), presented.encode())
    )
