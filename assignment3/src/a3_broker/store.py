"""Pending send requests, one-shot approval records and the recipient allowlist.

Pure logic: no file, no network, no logging. The broker service calls it; the
agent process never holds an instance (ADR 0040, ADR 0041).

The rules it enforces:

- A request is filed only for the Telegram platform and only when every
  recipient is on the allowlist. A mixed list is refused as a whole.
- Only the configured owner, on Telegram, can approve a request.
- An approval is bound to one request and to the SHA-256 of the canonical
  recipients, the subject and the body. Its random, never reused id is the
  nonce of the approval: ``consume`` must be given that id. It authorizes
  exactly one ``consume`` and expires on its own.
- ``consume`` is the only way to authorize a send. It runs under one lock and
  deletes the approval before it returns, on success and on every refusal that
  found the approval, so an approval is good for one attempt.

Every refusal is a ``StoreError`` with a stable code and a readable message.
A message never contains the body, the subject, an address or the allowlist.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

__all__ = [
    "CODE_ALPHABET",
    "CODE_LENGTH",
    "ERROR_CODES",
    "MAX_BODY_CHARS",
    "MAX_RECIPIENTS",
    "MAX_SUBJECT_CHARS",
    "SEND_PLATFORM",
    "Allowlist",
    "Approval",
    "ApprovalStore",
    "Approver",
    "SendRequest",
    "StoreError",
    "canonical_recipients",
    "content_hash",
]

# The only platform that may file or approve a send (ADR 0040 point 4).
SEND_PLATFORM = "telegram"

# No 0/O and no 1/I: the owner types the code by hand on a phone. 32 symbols,
# so one byte maps to one symbol without bias (256 = 8 * 32).
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8

MAX_RECIPIENTS = 10
MAX_SUBJECT_CHARS = 998
MAX_BODY_CHARS = 100_000
_MAX_ADDRESS_CHARS = 254
_MAX_DRAFT_ID_CHARS = 256
_CODE_ATTEMPTS = 16

ERROR_CODES: tuple[str, ...] = (
    "approval_expired",
    "approval_mismatch",
    "approver_not_owner",
    "bad_argument",
    "code_unavailable",
    "content_mismatch",
    "no_approval",
    "owner_not_configured",
    "platform_blocked",
    "recipient_not_allowed",
    "request_expired",
    "too_many_pending",
    "unknown_code",
)

# The only characters a recipient may contain. This is an allowlist of
# characters, not a list of dangerous ones: anything a mail header parser could
# read as syntax is out, including "=" and "?" (an RFC 2047 encoded word in the
# local part is decoded by the header parser into other addresses), "*", "!",
# quotes, brackets, separators, whitespace and every non-ASCII character.
_ALNUM = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")
_LOCAL_CHARS = _ALNUM | frozenset("._%+-")
_LABEL_CHARS = _ALNUM | frozenset("-")


class StoreError(Exception):
    """A refusal. ``code`` is stable; ``message`` is readable and holds no content."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return self.message


def canonical_recipients(recipients: Sequence[str]) -> tuple[str, ...]:
    """Strip, lower-case, de-duplicate and sort. Blank entries are dropped."""
    # A lone string is a sequence of characters; treating it as one address is
    # the only reading that cannot split it into something else.
    items: Sequence[str] = (recipients,) if isinstance(recipients, str) else recipients
    seen = {str(item).strip().lower() for item in items}
    seen.discard("")
    return tuple(sorted(seen))


def content_hash(recipients: Sequence[str], subject: str, body: str) -> str:
    """SHA-256 over the canonical recipients, the subject and the body."""
    document = json.dumps(
        {"recipients": list(canonical_recipients(recipients)), "subject": subject, "body": body},
        ensure_ascii=True,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(document.encode("ascii")).hexdigest()


def _split_address(address: object) -> tuple[str, str] | None:
    """Return (local, domain) of a canonical plain address, or None.

    Deliberately much narrower than RFC 5322: ASCII only, one "@", no display
    name, no quoting, no whitespace, and a small fixed character set.

    - Local part: letters, digits and ``. _ % + -`` only; it does not start or
      end with a dot and has no two dots in a row.
    - Domain: at least two labels separated by single dots; a label holds
      letters, digits and hyphens and does not start or end with a hyphen.

    The character set is what keeps an address from meaning something else to
    a mail header parser. An RFC 2047 encoded word ("=?utf-8?q?...?=") in the
    local part would be decoded when the "To" header is built, into addresses
    the owner never saw and the allowlist never checked; without "=" and "?"
    it cannot be written. ASCII only matters because ``str.lower`` folds a few
    non-ASCII letters to ASCII ones (the Kelvin sign becomes "k"), which would
    let a look-alike match an allowlist entry.
    """
    if not isinstance(address, str):
        return None
    # ASCII is tested before lower-casing, or the fold would hide the look-alike.
    if not address.isascii():
        return None
    value = address.strip().lower()
    if not value or len(value) > _MAX_ADDRESS_CHARS:
        return None
    local, sep, domain = value.partition("@")
    if not sep or not local or not domain:
        return None
    # A second "@" lands in the domain and fails the label check below.
    if not all(ch in _LOCAL_CHARS for ch in local):
        return None
    if local.startswith(".") or local.endswith(".") or ".." in local:
        return None
    labels = domain.split(".")
    if len(labels) < 2:
        return None
    for label in labels:
        # An empty label covers a leading, trailing or doubled dot.
        if not label or not all(ch in _LABEL_CHARS for ch in label):
            return None
        if label.startswith("-") or label.endswith("-"):
            return None
    return local, domain


@dataclass(frozen=True)
class Approver:
    """Who pressed approve, as reported by the transport (never by the model)."""

    platform: str
    user_id: str
    chat_id: str


@dataclass(frozen=True)
class SendRequest:
    """A send the model asked for. It authorizes nothing by itself."""

    request_id: str
    code: str
    recipients: tuple[str, ...]
    subject: str
    # Kept out of repr so a stray log line cannot carry the mail text.
    body: str = field(repr=False)
    content_hash: str
    created_at: float
    expires_at: float
    origin_platform: str
    draft_id: str


@dataclass(frozen=True)
class Approval:
    """The owner's one-shot permission for one request and one content hash.

    ``approval_id`` is the nonce of the approval: it is random (128 bits from
    the token factory), made fresh by every ``approve`` call, never reused, and
    deleted by the first ``consume`` that finds it. It is the value ``consume``
    checks, together with the request id and the content hash; there is no
    separate nonce field. It is kept out of repr so a stray log line cannot
    carry a live approval.
    """

    approval_id: str = field(repr=False)
    request_id: str
    content_hash: str
    approver: Approver
    created_at: float
    expires_at: float


class Allowlist:
    """Exact addresses and exact domains. An empty allowlist allows nothing."""

    def __init__(self, addresses: Iterable[str] = (), domains: Iterable[str] = ()) -> None:
        kept_addresses: set[str] = set()
        kept_domains: set[str] = set()
        ignored = 0
        for entry in addresses:
            parts = _split_address(entry)
            if parts is None:
                ignored += 1
            else:
                kept_addresses.add(f"{parts[0]}@{parts[1]}")
        for entry in domains:
            domain = entry.strip().lower().removeprefix("@") if isinstance(entry, str) else ""
            # Validate the domain by building an address around it.
            if _split_address(f"x@{domain}") is None:
                ignored += 1
            else:
                kept_domains.add(domain)
        self._addresses = frozenset(kept_addresses)
        self._domains = frozenset(kept_domains)
        self._ignored = ignored

    @classmethod
    def from_text(cls, text: str) -> Allowlist:
        """Parse a comma or whitespace separated list; "@example.org" is a domain.

        An entry that is neither an address nor "@domain" (a bare host name, a
        wildcard such as "*" or "*@example.org") is ignored and counted: a typo
        must allow less, never more.
        """
        addresses: list[str] = []
        domains: list[str] = []
        ignored = 0
        if isinstance(text, str):
            for token in text.replace(",", " ").split():
                if token.startswith("@"):
                    domains.append(token)
                elif "@" in token:
                    addresses.append(token)
                else:
                    ignored += 1
        built = cls(addresses, domains)
        built._ignored += ignored
        return built

    def allows(self, address: str) -> bool:
        parts = _split_address(address)
        if parts is None:
            return False
        local, domain = parts
        return f"{local}@{domain}" in self._addresses or domain in self._domains

    def rejected(self, recipients: Sequence[str]) -> tuple[str, ...]:
        """The canonical recipients that are not allowed, sorted."""
        return tuple(item for item in canonical_recipients(recipients) if not self.allows(item))

    def is_empty(self) -> bool:
        return not self._addresses and not self._domains

    def __len__(self) -> int:
        return len(self._addresses) + len(self._domains)

    @property
    def ignored_entries(self) -> int:
        """How many configured entries were unusable (a count, never the text)."""
        return self._ignored

    def __repr__(self) -> str:
        # Sizes only: the contents are configuration the model must not see.
        return f"Allowlist(addresses={len(self._addresses)}, domains={len(self._domains)})"


class ApprovalStore:
    """In-memory, thread-safe store. Its state is lost on restart, by design."""

    def __init__(
        self,
        *,
        allowlist: Allowlist,
        owner_user_id: str,
        clock: Callable[[], float] = time.time,
        request_ttl: float = 600.0,
        approval_ttl: float = 120.0,
        max_pending: int = 20,
        token_factory: Callable[[int], str] = secrets.token_hex,
        owner_chat_id: str = "",
    ) -> None:
        self._allowlist = allowlist
        self._owner_user_id = owner_user_id.strip() if isinstance(owner_user_id, str) else ""
        # Optional stricter rule: approvals must also come from this chat (the
        # owner's private chat), so a group the owner sits in cannot be used.
        self._owner_chat_id = owner_chat_id.strip() if isinstance(owner_chat_id, str) else ""
        self._clock = clock
        self._request_ttl = max(0.0, float(request_ttl))
        self._approval_ttl = max(0.0, float(approval_ttl))
        self._max_pending = max(1, int(max_pending))
        self._token = token_factory
        self._lock = threading.Lock()
        # Insertion order is filing order, which is what "oldest first" means.
        self._requests: dict[str, SendRequest] = {}
        self._by_code: dict[str, str] = {}
        self._approvals: dict[str, Approval] = {}
        self._approval_of: dict[str, str] = {}

    # ------------------------------------------------------------------ helpers

    @property
    def owner_configured(self) -> bool:
        return bool(self._owner_user_id)

    @property
    def allowlist(self) -> Allowlist:
        return self._allowlist

    def replace_allowlist(self, allowlist: Allowlist) -> None:
        """Swap the allowlist. Pending requests are re-checked when consumed."""
        with self._lock:
            self._allowlist = allowlist

    def _drop_approval(self, approval_id: str) -> None:
        approval = self._approvals.pop(approval_id, None)
        if approval is not None and self._approval_of.get(approval.request_id) == approval_id:
            del self._approval_of[approval.request_id]

    def _drop_request(self, request_id: str) -> None:
        request = self._requests.pop(request_id, None)
        if request is not None and self._by_code.get(request.code) == request_id:
            del self._by_code[request.code]
        approval_id = self._approval_of.pop(request_id, None)
        if approval_id is not None:
            self._approvals.pop(approval_id, None)

    def _purge_expired(self, now: float) -> None:
        for request_id in [rid for rid, req in self._requests.items() if now >= req.expires_at]:
            self._drop_request(request_id)

    def _new_code(self) -> str:
        for _ in range(_CODE_ATTEMPTS):
            # Hash the random token so any factory output (hex or not) maps to
            # the alphabet uniformly.
            digest = hashlib.sha256(self._token(CODE_LENGTH).encode("utf-8")).digest()
            code = "".join(
                CODE_ALPHABET[byte % len(CODE_ALPHABET)] for byte in digest[:CODE_LENGTH]
            )
            if code not in self._by_code:
                return code
        raise StoreError("code_unavailable", "No free approval code could be made. Try again.")

    def _lookup(self, code: object, now: float) -> SendRequest:
        key = code.strip().upper() if isinstance(code, str) else ""
        request = self._requests.get(self._by_code.get(key, ""))
        if request is None:
            raise StoreError("unknown_code", "No pending send request has this code.")
        if now >= request.expires_at:
            raise StoreError(
                "request_expired", "This send request has expired. Ask for the send again."
            )
        return request

    def _refuse_recipients(self, recipients: tuple[str, ...]) -> None:
        if self._allowlist.is_empty():
            raise StoreError(
                "recipient_not_allowed",
                "No recipient allowlist is configured, so no email can be sent.",
            )
        rejected = self._allowlist.rejected(recipients)
        if rejected:
            raise StoreError(
                "recipient_not_allowed",
                f"{len(rejected)} of {len(recipients)} recipients are not on the send "
                "allowlist. Nothing is sent to any of them.",
            )

    @staticmethod
    def _validated(recipients: object, subject: object, body: object) -> tuple[str, ...]:
        if isinstance(recipients, str) or not isinstance(recipients, Sequence):
            raise StoreError("bad_argument", "Recipients must be a list of email addresses.")
        if not all(isinstance(item, str) for item in recipients):
            raise StoreError("bad_argument", "Every recipient must be a text address.")
        if not all(item.isascii() for item in recipients):
            raise StoreError("bad_argument", "Recipient addresses must be plain ASCII.")
        canonical = canonical_recipients(recipients)
        if not canonical:
            raise StoreError("bad_argument", "A send needs at least one recipient.")
        if len(canonical) > MAX_RECIPIENTS:
            raise StoreError(
                "bad_argument", f"A send may have at most {MAX_RECIPIENTS} recipients."
            )
        bad = sum(1 for item in canonical if _split_address(item) is None)
        if bad:
            raise StoreError(
                "bad_argument",
                f"{bad} of {len(canonical)} recipients are not plain email addresses.",
            )
        if not isinstance(subject, str) or not isinstance(body, str):
            raise StoreError("bad_argument", "Subject and body must be text.")
        if len(subject) > MAX_SUBJECT_CHARS or len(body) > MAX_BODY_CHARS:
            raise StoreError("bad_argument", "The subject or the body is too long to send.")
        # A line break in a subject is how a second mail header is smuggled in.
        if any(ch in "\r\n" or (not ch.isprintable() and ch != "\t") for ch in subject):
            raise StoreError("bad_argument", "The subject must be one line of plain text.")
        return canonical

    # ---------------------------------------------------------------- interface

    def file_request(
        self,
        recipients: Sequence[str],
        subject: str,
        body: str,
        *,
        origin_platform: str,
        draft_id: str = "",
    ) -> SendRequest:
        """Record what the model wants to send. This authorizes nothing."""
        if origin_platform != SEND_PLATFORM:
            raise StoreError(
                "platform_blocked",
                "A send can be requested only from the owner's Telegram chat.",
            )
        canonical = self._validated(recipients, subject, body)
        if not isinstance(draft_id, str) or len(draft_id) > _MAX_DRAFT_ID_CHARS:
            raise StoreError("bad_argument", "The draft reference is not valid.")
        with self._lock:
            self._refuse_recipients(canonical)
            now = self._clock()
            if len(self._requests) >= self._max_pending:
                self._purge_expired(now)
            if len(self._requests) >= self._max_pending:
                raise StoreError(
                    "too_many_pending",
                    f"{len(self._requests)} send requests are already waiting. "
                    "Approve or cancel one first.",
                )
            request = SendRequest(
                request_id=self._token(16),
                code=self._new_code(),
                recipients=canonical,
                subject=subject,
                body=body,
                content_hash=content_hash(canonical, subject, body),
                created_at=now,
                expires_at=now + self._request_ttl,
                origin_platform=origin_platform,
                draft_id=draft_id,
            )
            if not request.request_id or request.request_id in self._requests:
                raise StoreError("code_unavailable", "No free request id could be made. Try again.")
            self._requests[request.request_id] = request
            self._by_code[request.code] = request.request_id
            return request

    def pending(self) -> tuple[SendRequest, ...]:
        """Unexpired requests, oldest first."""
        with self._lock:
            now = self._clock()
            return tuple(req for req in self._requests.values() if now < req.expires_at)

    def find_by_code(self, code: str) -> SendRequest:
        with self._lock:
            return self._lookup(code, self._clock())

    def approve(self, code: str, approver: Approver) -> Approval:
        """Create the one-shot approval. Only the owner on Telegram can."""
        with self._lock:
            # Identity first: a stranger learns nothing about which codes exist.
            if not self._owner_user_id:
                raise StoreError(
                    "owner_not_configured",
                    "No owner is configured, so no send can be approved.",
                )
            is_owner = (
                isinstance(approver, Approver)
                and approver.platform == SEND_PLATFORM
                and isinstance(approver.user_id, str)
                and secrets.compare_digest(
                    approver.user_id.encode("utf-8"), self._owner_user_id.encode("utf-8")
                )
                and (not self._owner_chat_id or approver.chat_id == self._owner_chat_id)
            )
            if not is_owner:
                raise StoreError(
                    "approver_not_owner",
                    "Only the owner can approve a send, and only from the owner's Telegram chat.",
                )
            now = self._clock()
            request = self._lookup(code, now)
            self._refuse_recipients(request.recipients)
            previous = self._approval_of.get(request.request_id)
            if previous is not None:
                self._drop_approval(previous)
            approval = Approval(
                approval_id=self._token(16),
                request_id=request.request_id,
                content_hash=request.content_hash,
                approver=approver,
                created_at=now,
                # An approval never outlives the request it belongs to.
                expires_at=min(now + self._approval_ttl, request.expires_at),
            )
            if not approval.approval_id or approval.approval_id in self._approvals:
                raise StoreError(
                    "code_unavailable", "No free approval id could be made. Try again."
                )
            self._approvals[approval.approval_id] = approval
            self._approval_of[request.request_id] = approval.approval_id
            return approval

    def consume(
        self,
        request_id: str,
        approval_id: str,
        *,
        recipients: Sequence[str],
        subject: str,
        body: str,
    ) -> SendRequest:
        """Spend the approval. The only way to authorize a send; atomic.

        The caller must send the returned request's recipients, subject and
        body, not its own copies. Any refusal that found the approval deletes
        it: the request stays pending and the owner may approve again.
        """
        with self._lock:
            approval = self._approvals.get(approval_id) if isinstance(approval_id, str) else None
            if approval is None:
                raise StoreError("no_approval", "There is no approval record for this send.")
            # From here on the approval is spent, whatever the outcome.
            self._drop_approval(approval.approval_id)
            if not isinstance(request_id, str) or not secrets.compare_digest(
                approval.request_id.encode("utf-8"), request_id.encode("utf-8")
            ):
                raise StoreError(
                    "approval_mismatch", "This approval belongs to a different send request."
                )
            request = self._requests.get(request_id)
            if request is None:
                raise StoreError("no_approval", "There is no approval record for this send.")
            now = self._clock()
            if now >= request.expires_at:
                self._drop_request(request_id)
                raise StoreError(
                    "request_expired", "This send request has expired. Ask for the send again."
                )
            if now >= approval.expires_at:
                raise StoreError(
                    "approval_expired", "The approval has expired. Approve the send again."
                )
            try:
                given = content_hash(self._validated(recipients, subject, body), subject, body)
            except StoreError:
                given = ""
            if not (
                secrets.compare_digest(given, approval.content_hash)
                and secrets.compare_digest(given, request.content_hash)
            ):
                raise StoreError(
                    "content_mismatch",
                    "The email differs from the one that was approved. Nothing was sent.",
                )
            self._refuse_recipients(request.recipients)
            self._drop_request(request_id)
            return request

    def cancel(self, code: str) -> bool:
        """Drop a request and its approval. True when a request was removed."""
        with self._lock:
            key = code.strip().upper() if isinstance(code, str) else ""
            request_id = self._by_code.get(key)
            if request_id is None:
                return False
            self._drop_request(request_id)
            return True
