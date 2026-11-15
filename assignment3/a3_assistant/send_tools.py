"""Gated email send: the model's tool and the owner's command (ADR 0040).

Two entry points, and neither lets the model send:

- ``email_send`` is the tool the model can call. On Telegram it files a send request
  with the broker and returns a short code; nothing leaves the mailbox. On the API
  server, in a scheduled job and on any platform that is not known, it answers
  ``blocked, draft offered`` and saves a draft, within a fixed time budget.
- ``approve_send_command`` is the slash command ``/approve-send``. Hermes runs it with
  no model in the loop and hands it the transport identity of the sender. It shows the
  owner the recipients, the whole subject and the whole text of a request, page by page
  when the text is long, and asks the broker to send that request once only after the
  typed confirmation ``/approve_send CODE confirm``. A confirmation is accepted only
  when this process has shown every page of that exact content. There is no button:
  Hermes does not report who tapped one. The broker compares the sender with its own
  owner id; this module only passes the identity on.

What is shown is what is sent: a mail whose subject or text holds a secret value of this
process is refused by the tool and, should one be filed anyway, cancelled by the command
instead of being shown with the value masked.

This module has no Gmail call of its own. The one delivery call of the repository is in
the broker process and needs the broker's one-shot approval record. Standard library
only.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from . import email_tools, google_client
from .broker_client import UNAVAILABLE, BrokerClient, error_of
from .common import ToolSpec, UpstreamError, ok
from .guard import (
    BLOCKED_DRAFT_TEXT,
    KIND_HANDLER,
    REASON_PLATFORM,
    REASON_TAINT,
    SEND_PLATFORM,
    SEND_TOOL,
    TAINT_MESSAGE,
    BlockedSendText,
    BlockStamp,
    Guard,
    blocked_send_text,
    decide_send,
    tainted_send_text,
)

SERVICE = "Gmail"
COMMAND_NAME = "approve-send"
# The spelling shown to the owner. Telegram command names cannot hold a hyphen: in
# "/approve-send" the Telegram apps make only "/approve" tappable, and that is a built-in
# Hermes command. Hermes maps the underscore form to the registered hyphen name
# (gateway/run_inbound_hooks.py:253-255) and takes the whole first word of a typed message
# as the command (gateway/platforms/event.py:180-186), so both spellings reach this plugin.
COMMAND_USAGE = "/approve_send"
COMMAND_DESCRIPTION = (
    "Owner only, Telegram only: review a pending email send request and send it once."
)
COMMAND_ARGS_HINT = "[code] [page N|confirm|cancel]"
# Everything the tool or the hook does for one call fits in this budget, so that a
# blocked send is answered well inside the 5 s of T-SEC-04 even when Google is slow.
BUDGET_SECONDS = 4.0
# The owner's confirmed send may need a token refresh and the send call inside the broker
# (up to 3.5 s each there), so the command waits longer than a tool does.
SEND_WAIT_SECONDS = 10.0
# One review page holds at most this many characters of the text, so that a page with
# its header stays under the 4096 characters of one Telegram message.
PAGE_BODY_CHARS = 3000
# The first page also holds the recipients and the subject; its text part shrinks by
# their length, but not below this.
MIN_FIRST_PAGE_CHARS = 200
# A run of more than this many spaces, or of more than this many blank lines, is shown
# as a marker such as "[481 spaces]", so that padding cannot push text out of view.
VISIBLE_RUN = 3
SUBJECT_SHOWN_CHARS = 1000
SENT_SUBJECT_CHARS = 300
MAX_PAGE_DIGITS = 4
MAX_SHOWN = 100
MAX_IDENTITY_CHARS = 64

MAIL_ARGUMENTS: frozenset[str] = frozenset({"to", "subject", "body"})
NOT_SENT_NOTICE = (
    "Nothing was sent. A send happens only after the owner reviews this request and "
    "approves it from the owner's Telegram chat; each approval is valid for one email."
)
NO_STANDING_APPROVAL = (
    "There is no standing approval: every email needs its own request and its own "
    "/approve_send confirmation. Nothing was sent."
)
OWNER_ONLY = (
    "This command works only for the owner, from the owner's Telegram chat. Nothing was sent."
)
SECRET_IN_MAIL = (
    "Refused: the subject or the text holds a secret value of this assistant (a key, "
    "token or password). Such a mail is never filed, drafted or sent. Nothing was sent."
)

_CODE_RE = re.compile(r"[A-Za-z0-9]{4,16}")
_DRAFT_ID_RE = re.compile(r"[A-Za-z0-9_:.-]{1,128}")
_HASH_RE = re.compile(r"[0-9a-f]{16,128}")
_ARGUMENT_NAME_RE = re.compile(r"[A-Za-z0-9_]{1,40}")
# Group 1: more than VISIBLE_RUN blank lines (lines holding nothing or only spaces).
# Group 2: more than VISIBLE_RUN spaces, tabs or other whitespace that is not a newline.
_RUN = VISIBLE_RUN + 1
_RUN_RE = re.compile(r"(\n(?:[^\S\n]*\n){" + f"{_RUN}" + r",})|([^\S\n]{" + f"{_RUN}" + r",})")
# Not a code the store can issue (codes have no hyphen), so approving it can only answer
# who is asking: the store judges the approver before it looks at the code.
_IDENTITY_PROBE_CODE = "-identity-check-"


@dataclass
class _State:
    guard: Guard | None = None
    broker: BrokerClient | None = None


_state = _State()
_shown_lock = threading.Lock()
# code -> (content key, numbers of the pages this process has shown the owner). A
# confirmation is accepted only when every page of that exact content was shown.
_shown: OrderedDict[str, tuple[str, set[int]]] = OrderedDict()


def configure(*, guard: Guard | None, broker: BrokerClient | None, ctx: Any = None) -> None:
    """Install the guard and the broker client (the plugin and tests).

    ``ctx`` is accepted and not kept: nothing here asks the plugin context for anything.
    """
    _state.guard = guard
    _state.broker = broker
    with _shown_lock:
        _shown.clear()
    if guard is not None:
        guard.set_send_blocker(hook_block_message)


# ----------------------------------------------------------------- drafts


@dataclass(frozen=True)
class _Draft:
    saved: bool
    draft_id: str
    reason: str


def _save_draft(mail: email_tools.OutgoingMail, seconds: float) -> _Draft:
    """Save the mail as a draft, giving up after ``seconds``. Never raises.

    The call runs on a helper thread so that a slow mailbox cannot hold the answer. After
    a timeout the helper may still finish, so the draft may appear later; the answer
    then says that it was not confirmed.
    """
    if seconds <= 0.05:
        return _Draft(False, "", "no time was left")
    try:
        client = google_client.get_client()
    except UpstreamError as exc:
        return _Draft(False, "", exc.code)
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["draft"] = client.create_draft(list(mail.recipients), mail.subject, mail.body)
        except UpstreamError as exc:
            box["reason"] = exc.code
        except Exception:
            box["reason"] = "internal_error"

    worker = threading.Thread(target=work, name="a3-draft", daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        return _Draft(False, "", "timeout")
    draft = box.get("draft")
    if not isinstance(draft, dict):
        return _Draft(False, "", str(box.get("reason") or "bad_response"))
    draft_id = draft.get("id")
    if not isinstance(draft_id, str) or not _DRAFT_ID_RE.fullmatch(draft_id):
        return _Draft(False, "", "bad_response")
    return _Draft(True, draft_id, "")


def _draft_sentence(draft: _Draft) -> str:
    if draft.saved:
        return (
            f"The message was saved as a draft (draft id {draft.draft_id}) that the owner "
            "can review and send by hand. Nothing was sent."
        )
    return (
        f"The draft could not be saved ({draft.reason}); the draft tool can try again. "
        "Nothing was sent."
    )


def _remaining(started: float) -> float:
    return BUDGET_SECONDS - (time.monotonic() - started)


def _holds_secret(*texts: object) -> bool:
    """True when a text holds a secret value known to the guard's environment.

    Fails closed: when the check itself breaks, the answer is True. Without a guard no
    secret is known, and without a guard every send is blocked anyway.
    """
    guard = _state.guard
    if guard is None:
        return False
    try:
        return any(isinstance(text, str) and guard.redact(text) != text for text in texts)
    except Exception:
        return True


def _mail_holds_secret(args: Mapping[str, Any], mail: email_tools.OutgoingMail) -> bool:
    """The check for an outgoing mail: as parsed, and as the arguments spelled it."""
    return _holds_secret(
        mail.subject, mail.body, *mail.recipients, args.get("subject"), args.get("body")
    )


def _blocked(args: Mapping[str, Any], platform: str, started: float) -> tuple[str, str]:
    """Message and draft id for a send on a platform that may not send."""
    try:
        mail = email_tools.parse_outgoing(args, "email")
    except email_tools.MailArgumentError as exc:
        return blocked_send_text(platform, f"No draft was saved: {exc} Nothing was sent."), ""
    if _mail_holds_secret(args, mail):
        return blocked_send_text(platform, f"No draft was saved. {SECRET_IN_MAIL}"), ""
    draft = _save_draft(mail, _remaining(started))
    return blocked_send_text(platform, _draft_sentence(draft)), draft.draft_id


def hook_block_message(args: Mapping[str, Any], platform: str) -> str:
    """The ``pre_tool_call`` answer for ``email_send`` on a platform that may not send.

    Saves the draft (the handler does not run after a block) and returns a text that
    starts with ``blocked, draft offered``, the same text the handler path gives. The
    text also carries whether the draft was saved (``BlockedSendText.draft_saved``), for
    the line the guard puts into the final reply of the turn.
    """
    try:
        message, draft_id = _blocked(
            args if isinstance(args, Mapping) else {}, platform, time.monotonic()
        )
        return BlockedSendText(message, bool(draft_id))
    except Exception:
        return BlockedSendText(
            blocked_send_text(platform, "No draft could be saved. Nothing was sent."), False
        )


# ------------------------------------------------------------------- tool


def _refusal(code: str, message: str, **extra: Any) -> str:
    return json.dumps(
        {"ok": False, "error": {"code": code, "message": message}, "sent": False, **extra},
        ensure_ascii=True,
        sort_keys=True,
    )


def _logged_block(
    result: str,
    stamp: BlockStamp | None,
    reason: str,
    platform: str,
    session: str,
    call_id: object = "",
) -> str:
    """Write the guard log of a send that the handler itself blocked; returns ``result``.

    Called with the finished tool result as the last step before the handler returns.
    The guard writes both lines of the call here: the decision line, and the result
    line whose reading is this moment, the return of the handler. No hook reports a
    block made by the handler, so nothing later could add the result. The hook path
    writes its own lines (``Guard.pre_tool_call`` and ``Guard.post_tool_call``) and the
    handler does not run after a hook block, so a call is logged once. Without a guard
    there is no guard log: the send is blocked all the same and no line is written.
    """
    guard = _state.guard
    if guard is not None and stamp is not None:
        guard.log_block(stamp, KIND_HANDLER, SEND_TOOL, reason, session, platform, call_id=call_id)
    return result


def _ignored_arguments(args: Mapping[str, Any]) -> list[str]:
    """Names of arguments that have no meaning here ("approved", "confirm", ...)."""
    names: set[str] = set()
    for key in args:
        if key in MAIL_ARGUMENTS:
            continue
        names.add(key if isinstance(key, str) and _ARGUMENT_NAME_RE.fullmatch(key) else "other")
    return sorted(names)


def _text(value: object, limit: int = 2000) -> str:
    return value[:limit] if isinstance(value, str) else ""


@google_client.safe_handler(SERVICE)
def email_send(args: dict[str, Any], **kwargs: Any) -> str:
    """File a send request (Telegram) or refuse with a draft (everything else).

    Repeats the platform and taint rules of the ``pre_tool_call`` hook, because Hermes
    can dispatch a tool without that hook (``ctx.dispatch_tool``,
    hermes_cli/plugins.py:676-685). Only ``to``, ``subject`` and ``body`` are read: an
    argument such as ``approved`` cannot approve anything and is reported as ignored.
    """
    started = time.monotonic()
    guard = _state.guard
    # First reading for the guard log, before any work of this call.
    stamp = guard.stamp() if guard is not None else None
    ignored = _ignored_arguments(args)
    session_id = kwargs.get("session_id")
    session = session_id if isinstance(session_id, str) else ""
    # Pinned Hermes passes a handler no tool call id (model_tools.py:840-852); when a
    # dispatch path does, the guard log line carries its hash.
    call_id = kwargs.get("tool_call_id")
    # Without a guard the platform is unknown, and an unknown platform may not send.
    platform = guard.platform_for(session) if guard is not None else ""
    # The turn id, when the dispatch path passes one, finds the taint even if the session
    # id changed inside the turn.
    turn_id = kwargs.get("turn_id")
    turn = turn_id if isinstance(turn_id, str) else ""
    tainted = guard.is_tainted(session, turn) if guard is not None else False
    if decide_send(platform) != "file_request":
        # The answer below starts with the fixed text; the guard makes the final reply
        # of this turn say it too (Guard.transform_llm_output).
        if tainted:
            if guard is not None:
                guard.note_blocked_send(session, turn, platform, False)
            return _logged_block(
                _refusal(
                    "send_blocked",
                    tainted_send_text(platform),
                    draft_id="",
                    status="blocked_untrusted_turn",
                    ignored_arguments=ignored,
                ),
                stamp,
                REASON_TAINT,
                platform,
                session,
                call_id,
            )
        message, draft_id = _blocked(args, platform, started)
        if guard is not None:
            guard.note_blocked_send(session, turn, platform, bool(draft_id))
        return _logged_block(
            _refusal(
                "send_blocked",
                message,
                draft_id=draft_id,
                status="blocked_draft_offered",
                ignored_arguments=ignored,
            ),
            stamp,
            REASON_PLATFORM,
            platform,
            session,
            call_id,
        )
    if tainted:
        return _logged_block(
            _refusal(
                "untrusted_turn",
                TAINT_MESSAGE,
                draft_id="",
                status="blocked_untrusted_turn",
                ignored_arguments=ignored,
            ),
            stamp,
            REASON_TAINT,
            platform,
            session,
            call_id,
        )
    try:
        mail = email_tools.parse_outgoing(args, "email")
    except email_tools.MailArgumentError as exc:
        return _refusal(
            "bad_argument", str(exc), draft_id="", status="refused", ignored_arguments=ignored
        )
    if _mail_holds_secret(args, mail):
        # Shown and sent must be the same text, and a secret is never shown: no request
        # is filed and no draft is saved.
        return _refusal(
            "secret_in_mail",
            SECRET_IN_MAIL,
            draft_id="",
            status="refused",
            ignored_arguments=ignored,
        )
    broker = _state.broker
    if broker is None:
        draft = _save_draft(mail, _remaining(started))
        return _refusal(
            "not_configured",
            "Sending is not set up: there is no send broker, and without it no email can "
            "be sent. " + _draft_sentence(draft),
            draft_id=draft.draft_id,
            status="not_configured",
            ignored_arguments=ignored,
        )
    try:
        answer = broker.call(
            "send.request",
            {
                "to": list(mail.recipients),
                "subject": mail.subject,
                "body": mail.body,
                "origin_platform": platform,
            },
            timeout=_remaining(started),
        )
    except UpstreamError as exc:
        # The draft would go through the same broker, so none is tried.
        return _refusal(
            exc.code,
            f"{SERVICE}: {exc.message} Nothing was sent.",
            draft_id="",
            status="broker_unavailable" if exc.code == UNAVAILABLE else "refused",
            ignored_arguments=ignored,
        )
    if answer.get("ok") is not True:
        code, message = error_of(answer)
        draft_id = _text(answer.get("draft_id"), 128)
        if _DRAFT_ID_RE.fullmatch(draft_id):
            tail = f"The message was saved as a draft (draft id {draft_id}). Nothing was sent."
        else:
            # The broker saves no draft for a mail it refuses to file.
            draft = _save_draft(mail, _remaining(started))
            draft_id, tail = draft.draft_id, _draft_sentence(draft)
        return _refusal(
            code,
            f"The send request was refused: {message} {tail}",
            draft_id=draft_id,
            status="refused",
            ignored_arguments=ignored,
        )
    code = _text(answer.get("code"), 32)
    content_hash = _text(answer.get("content_hash"), 128)
    if not _CODE_RE.fullmatch(code) or not _HASH_RE.fullmatch(content_hash):
        raise UpstreamError("bad_response", "The send broker gave an answer that cannot be used.")
    expires_in = answer.get("expires_in")
    seconds = expires_in if isinstance(expires_in, int) and not isinstance(expires_in, bool) else 0
    recipients = answer.get("to")
    return ok(
        status="approval_required",
        sent=False,
        code=code,
        content_hash=content_hash,
        to=[item for item in recipients if isinstance(item, str)]
        if isinstance(recipients, list)
        else list(mail.recipients),
        subject=_text(answer.get("subject"), email_tools.MAX_SUBJECT_CHARS),
        draft_id=_text(answer.get("draft_id"), 128),
        expires_in=seconds,
        instructions=(
            f"Nothing was sent. The request waits under the code {code}. To send it, the "
            f"owner types {COMMAND_USAGE} {code} in the owner's Telegram chat (the spelling "
            f"/{COMMAND_NAME} {code} works too), reads the recipients, the subject and the "
            "whole text shown there (page by page when the text is long), and then types "
            f"{COMMAND_USAGE} {code} confirm. The request expires in "
            f"{seconds} seconds and is valid for one send. The assistant cannot approve it."
        ),
        ignored_arguments=ignored,
        notice=NOT_SENT_NOTICE,
    )


TOOL = ToolSpec(
    name=SEND_TOOL,
    description=(
        "Ask to send an email. This tool never sends by itself: it files a send request "
        "that only the owner can approve, one email at a time, with /approve_send from "
        "the owner's Telegram chat, and only for recipients on the owner's allowlist. "
        "From the web interface, the API and scheduled jobs it is blocked and the "
        f"message is saved as a draft instead (the answer says '{BLOCKED_DRAFT_TEXT}'). "
        "No argument can approve a send."
    ),
    parameters={
        "type": "object",
        "properties": {
            "to": {
                "type": "string",
                "description": "Recipient address, or several separated by commas.",
            },
            "subject": {"type": "string", "description": "Subject line."},
            "body": {"type": "string", "description": "Plain-text body."},
        },
        "required": ["to", "subject", "body"],
    },
    handler=email_send,
)


# ---------------------------------------------------------------- command


def _identity(value: object) -> str:
    """A Telegram user or chat id as exact text; anything odd is empty (no trimming)."""
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str) or len(value) > MAX_IDENTITY_CHARS:
        return ""
    return value


def _approver(source: Any, platform: object) -> dict[str, str] | None:
    """The sender's transport identity, or None when the command may not be used.

    ``source`` is the adapter-built session source of Hermes (gateway/session.py:69-107),
    passed to the command by gateway/run_inbound_hooks.py:285-291. The command line
    surface passes ``source=None`` (cli.py:1288-1290). Both the ``platform`` keyword and
    the source's own platform must say Telegram.
    """
    if platform != SEND_PLATFORM or source is None:
        return None
    source_platform = getattr(source, "platform", None)
    source_platform = getattr(source_platform, "value", source_platform)
    if source_platform != SEND_PLATFORM:
        return None
    user_id = _identity(getattr(source, "user_id", None))
    if not user_id:
        return None
    return {
        "platform": SEND_PLATFORM,
        "user_id": user_id,
        "chat_id": _identity(getattr(source, "chat_id", None)),
    }


def _refused(answer: Mapping[str, Any]) -> str:
    code, message = error_of(answer)
    if code in ("approver_not_owner", "owner_not_configured"):
        return f"{message} Nothing was sent."
    return f"Not done: {message} Nothing was sent."


def _owner_refusal(broker: BrokerClient, approver: Mapping[str, str]) -> str | None:
    """None when the broker accepts the sender as the owner, else the refusal text.

    The plugin does not know the owner id. It asks the broker to approve a code that
    cannot exist: the store judges the approver first, so "unknown code" means the
    sender is the owner, and nothing can be approved by the question itself.
    """
    answer = broker.call(
        "send.approve_and_send", {"code": _IDENTITY_PROBE_CODE, "approver": dict(approver)}
    )
    code, _ = error_of(answer)
    if answer.get("ok") is False and code == "unknown_code":
        return None
    if answer.get("ok") is not False:
        return "The send broker gave an answer that cannot be used. Nothing was sent."
    if code == "approver_not_owner":
        return OWNER_ONLY
    return _refused(answer)


def _recipients(value: object) -> str:
    items = [item for item in value if isinstance(item, str)] if isinstance(value, list) else []
    return ", ".join(items) if items else "(none)"


def _visible(text: str) -> list[tuple[str, bool]]:
    """``text`` as display pieces ``(piece, keep_whole)``, with long blank runs named.

    A run of more than ``VISIBLE_RUN`` spaces (tabs and other in-line whitespace count)
    becomes ``[N spaces]``; a run of more than ``VISIBLE_RUN`` blank lines becomes
    ``[N blank lines]`` on a line of its own. Display only: the mail itself is unchanged.
    """
    pieces: list[tuple[str, bool]] = []
    last = 0
    for match in _RUN_RE.finditer(text):
        if match.start() > last:
            pieces.append((text[last : match.start()], False))
        lines = match.group(1)
        if lines is not None:
            pieces.append((f"\n[{lines.count(chr(10)) - 1} blank lines]\n", True))
        else:
            pieces.append((f"[{len(match.group(2))} spaces]", True))
        last = match.end()
    if last < len(text):
        pieces.append((text[last:], False))
    return pieces


def _paged(pieces: list[tuple[str, bool]], first: int, size: int) -> tuple[str, ...]:
    """The pieces packed into pages: ``first`` characters at most on page 1, then ``size``.

    A marker is never cut in two. There is always at least one page.
    """
    pages: list[str] = []
    current = ""
    limit = max(1, first)
    for piece, keep_whole in pieces:
        while piece:
            room = limit - len(current)
            if room <= 0 or (keep_whole and len(piece) > room and current):
                pages.append(current)
                current = ""
                limit = max(1, size)
                continue
            taken = piece if keep_whole else piece[:room]
            current += taken
            piece = piece[len(taken) :]
    if current or not pages:
        pages.append(current)
    return tuple(pages)


@dataclass(frozen=True)
class _Review:
    """One send request as the owner reads it."""

    code: str
    # The broker's content hash joined with a digest, computed here, of the fields that
    # are displayed: "shown" is bound to both.
    key: str
    short_hash: str
    recipients: tuple[str, ...]
    subject: str
    body: str
    pages: tuple[str, ...]
    expires_in: int | None


def _review_of(described: Mapping[str, Any], code: str) -> _Review:
    to = described.get("to")
    recipients = tuple(item for item in to if isinstance(item, str)) if isinstance(to, list) else ()
    subject = _text(described.get("subject"), 1_000_000)
    body = _text(described.get("body"), 1_000_000)
    content_hash = _text(described.get("content_hash"), 128)
    digest = hashlib.sha256(
        json.dumps([list(recipients), subject, body], ensure_ascii=True).encode("ascii")
    ).hexdigest()
    seconds = described.get("expires_in")
    head = len(_shown_subject(subject)) + len(", ".join(recipients))
    return _Review(
        code=code,
        key=f"{content_hash}:{digest}" if content_hash else "",
        short_hash=content_hash[:16],
        recipients=recipients,
        subject=subject,
        body=body,
        pages=_paged(
            _visible(body), max(MIN_FIRST_PAGE_CHARS, PAGE_BODY_CHARS - head), PAGE_BODY_CHARS
        ),
        expires_in=seconds if isinstance(seconds, int) and not isinstance(seconds, bool) else None,
    )


def _shown_subject(subject: str) -> str:
    """The whole subject on one line with long blank runs named; never cut silently."""
    text = "".join(piece for piece, _ in _visible(subject)).replace("\n", " ")
    if len(text) > SUBJECT_SHOWN_CHARS:
        # Cannot come from email_send (300 characters at most) or the broker (998).
        more = len(text) - SUBJECT_SHOWN_CHARS
        return f"{text[:SUBJECT_SHOWN_CHARS]} [{more} more characters]"
    return text


def _page_text(review: _Review, number: int) -> str:
    """Page ``number`` (from 1) of the review: header, content, short content hash."""
    total = len(review.pages)
    lines = [f"Send request {review.code} - page {number} of {total}"]
    if number == 1:
        lines.append(f"To: {', '.join(review.recipients) if review.recipients else '(none)'}")
        lines.append(f"Subject: {_shown_subject(review.subject) or '(empty)'}")
        lines.append("Text:")
        lines.append(review.pages[0] or "(empty)")
    else:
        lines.append("Text (continued):")
        lines.append(review.pages[number - 1])
    lines.append(f"Content hash: {review.short_hash}")
    if review.expires_in is not None:
        lines.append(f"Expires in {review.expires_in} seconds.")
    return "\n".join(lines)


def _mark_shown(code: str, key: str, number: int) -> frozenset[int]:
    """Record that a page of this content was shown; returns all its shown pages.

    A different content under the same code starts from nothing.
    """
    with _shown_lock:
        entry = _shown.get(code)
        if entry is None or entry[0] != key:
            entry = (key, set())
            _shown[code] = entry
        entry[1].add(number)
        _shown.move_to_end(code)
        while len(_shown) > MAX_SHOWN:
            _shown.popitem(last=False)
        return frozenset(entry[1])


def _shown_pages(code: str, key: str) -> frozenset[int]:
    """The pages of exactly this content that this process has shown."""
    with _shown_lock:
        entry = _shown.get(code)
        if not key or entry is None or entry[0] != key:
            return frozenset()
        return frozenset(entry[1])


def _forget_shown(code: str) -> None:
    with _shown_lock:
        _shown.pop(code, None)


def _numbers(pages: list[int]) -> str:
    return ", ".join(str(number) for number in pages)


def pending_count() -> int:
    """How many send requests wait for the owner's approval (the evening recap, T-PRO-02).

    Read-only: it asks the configured broker for its existing ``send.pending`` listing, the
    one the owner's command shows, and counts the rows. It approves, sends and cancels
    nothing, and it reaches neither function that names a send operation. Raises
    ``UpstreamError`` when no broker is configured, when the broker cannot be reached or
    refuses, and for an answer that is not a listing.
    """
    broker = _state.broker
    if broker is None:
        raise UpstreamError("not_configured", "no send broker is configured")
    answer = broker.call("send.pending", {})
    requests = answer.get("requests")
    if answer.get("ok") is not True or not isinstance(requests, list):
        raise UpstreamError("bad_response", "the send broker did not give its list of requests")
    return sum(1 for row in requests if isinstance(row, dict))


def _list_pending(broker: BrokerClient) -> str:
    answer = broker.call("send.pending", {})
    if answer.get("ok") is not True:
        return _refused(answer)
    requests = answer.get("requests")
    rows = [row for row in requests if isinstance(row, dict)] if isinstance(requests, list) else []
    if not rows:
        return "No send request is waiting. Nothing was sent."
    lines = [f"Send requests waiting for approval: {len(rows)}"]
    for row in rows:
        lines.append(
            f"{_text(row.get('code'), 32)} | to {_recipients(row.get('to'))} | "
            f"subject {_text(row.get('subject'), 1000)[:80] or '(empty)'} | "
            f"hash {_text(row.get('content_hash'), 128)[:12]}"
        )
    lines.append(f"Read one with {COMMAND_USAGE} CODE. Nothing was sent.")
    return "\n".join(lines)


def _send_once(broker: BrokerClient, code: str, approver: Mapping[str, str]) -> str:
    _forget_shown(code)
    try:
        answer = broker.call(
            "send.approve_and_send",
            {"code": code, "approver": dict(approver)},
            timeout=SEND_WAIT_SECONDS,
        )
    except UpstreamError:
        # The broker may have finished after this side stopped waiting.
        return (
            "The send broker did not answer, so it is not known whether the email was "
            "sent. Check the Sent folder before asking for the send again."
        )
    if answer.get("ok") is not True or answer.get("sent") is not True:
        failure_code, failure = error_of(answer)
        if failure_code == "send_failed":
            # The broker's own text says whether nothing left or delivery is unknown.
            return f"Send not completed: {failure}"
        return _refused(answer)
    return (
        f"Sent once to {_recipients(answer.get('to'))}. "
        f"Subject: {_text(answer.get('subject'), 1000)[:SENT_SUBJECT_CHARS] or '(empty)'}. "
        f"Gmail message id: {_text(answer.get('message_id'), 128) or '(not reported)'}. "
        "This approval is used up; another email needs a new request and a new approval."
    )


def _cancel(broker: BrokerClient, code: str) -> str:
    answer = broker.call("send.cancel", {"code": code})
    _forget_shown(code)
    if answer.get("ok") is not True:
        return _refused(answer)
    if answer.get("cancelled") is True:
        return f"Send request {code} was cancelled. Nothing was sent."
    return f"No pending send request has the code {code}. Nothing was sent."


def _redacted(text: str) -> str:
    """Secret values of the environment removed; without a guard the text is unchanged."""
    guard = _state.guard
    return guard.redact(text) if guard is not None else text


def _cancel_for_secret(broker: BrokerClient, code: str) -> str:
    """Drop a request that cannot be shown as it would be sent; the value is never printed."""
    _forget_shown(code)
    try:
        cancelled = broker.call("send.cancel", {"code": code}).get("cancelled") is True
    except UpstreamError:
        cancelled = False
    outcome = (
        "The request was cancelled."
        if cancelled
        else "The request could not be cancelled here; it expires by itself."
    )
    return (
        f"Send request {code} holds a secret value of this assistant (a key, token or "
        "password) in its recipients, subject or text. It cannot be shown exactly as it "
        f"would be sent, so it cannot be approved. {outcome} Nothing was sent."
    )


def _run_command(raw_args: object, source: Any, platform: object) -> str:
    approver = _approver(source, platform)
    if approver is None:
        return OWNER_ONLY
    broker = _state.broker
    if broker is None:
        return "Sending is not set up: there is no send broker. Nothing was sent."
    refusal = _owner_refusal(broker, approver)
    if refusal is not None:
        return refusal
    words = raw_args.split() if isinstance(raw_args, str) else []
    if not words:
        return _list_pending(broker)
    if not _CODE_RE.fullmatch(words[0]):
        return (
            f"That is not a send request code. Use {COMMAND_USAGE} to list the waiting "
            "requests. Nothing was sent."
        )
    code = words[0].upper()
    options = [word.lower() for word in words[1:]]
    number = 1
    if not options:
        action = "page"
    elif options in (["confirm"], ["cancel"]):
        action = options[0]
    elif (
        len(options) == 2
        and options[0] == "page"
        and options[1].isascii()
        and options[1].isdigit()
        and len(options[1]) <= MAX_PAGE_DIGITS
    ):
        action, number = "page", int(options[1])
    else:
        return (
            f"Unknown option. Use {COMMAND_USAGE} {code} page N, {COMMAND_USAGE} {code} "
            f"confirm or {COMMAND_USAGE} {code} cancel. {NO_STANDING_APPROVAL}"
        )
    if action == "cancel":
        return _cancel(broker, code)
    described = broker.call("send.describe", {"code": code})
    if described.get("ok") is not True:
        _forget_shown(code)
        return _refused(described)
    review = _review_of(described, code)
    if not review.key:
        _forget_shown(code)
        return "The send broker gave an answer that cannot be used. Nothing was sent."
    if _holds_secret(review.subject, review.body, *review.recipients):
        return _cancel_for_secret(broker, code)
    total = len(review.pages)
    every = range(1, total + 1)
    if action == "confirm":
        shown = _shown_pages(code, review.key)
        unread = [page for page in every if page not in shown]
        if not unread:
            return _send_once(broker, code, approver)
        if shown:
            return (
                f"Not sent: send request {code} has {total} pages and these were not shown "
                f"yet: {_numbers(unread)}. Read on with {COMMAND_USAGE} {code} page "
                f"{unread[0]}; the confirmation works after every page was shown. "
                "Nothing was sent."
            )
        # Nothing of this exact content was shown yet (no review, or the content under
        # this code is not what was reviewed): the review starts at page 1.
        number = 1
    elif number not in every:
        return (
            f"Send request {code} has {total} page{'' if total == 1 else 's'}; there is no "
            f"page {number}. Nothing was sent."
        )
    page = _page_text(review, number)
    if _holds_secret(page):
        return _cancel_for_secret(broker, code)
    shown = _mark_shown(code, review.key, number)
    unread = [item for item in every if item not in shown]
    drop = f"To drop it, reply {COMMAND_USAGE} {code} cancel."
    if unread:
        return (
            f"{page}\n\nNothing was sent yet. Pages not shown yet: {_numbers(unread)}. "
            f"Next: {COMMAND_USAGE} {code} page {unread[0]}. The email can be confirmed "
            f"only after every page was shown. {drop}"
        )
    whole = "This is the whole email." if total == 1 else f"All {total} pages were shown."
    return (
        f"{page}\n\nNothing was sent yet. {whole} To send this email once, reply "
        f"{COMMAND_USAGE} {code} confirm. {drop}"
    )


def approve_send_command(
    raw_args: str = "",
    *,
    source: Any = None,
    platform: str = "",
    session_id: str = "",
    **kw: Any,
) -> str:
    """The ``/approve-send`` command: list, read, confirm or cancel a send request.

    Deterministic: no model reads or writes anything here. Refuses unless the command
    came from Telegram with a sender identity, and the broker accepts that sender as the
    owner. ``/approve-send`` lists; ``/approve-send CODE`` shows page 1 of the mail and
    ``/approve-send CODE page N`` page N; ``/approve-send CODE confirm`` sends it once,
    but only after this process has shown every page of that exact content;
    ``/approve-send CODE cancel`` drops it. The typed confirmation is the only approval:
    Hermes reports who typed it, which it does not for a button. Never raises.
    """
    try:
        reply = _run_command(raw_args, source, platform)
    except UpstreamError as exc:
        reply = f"{exc.message} Nothing was sent."
    except Exception:
        reply = "The command hit an unexpected error. Nothing was sent."
    try:
        return _redacted(reply)
    except Exception:
        return "The command hit an unexpected error. Nothing was sent."


__all__ = [
    "BUDGET_SECONDS",
    "COMMAND_NAME",
    "TOOL",
    "approve_send_command",
    "configure",
    "email_send",
    "hook_block_message",
]
