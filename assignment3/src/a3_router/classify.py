"""Turn a Responses request into the task properties the routing policy reads.

Everything here is a pure function of the parsed request body and its headers.
Only USER message text is inspected for keywords: tool output, assistant text,
reasoning items and the system prompt never change a route. The keyword tables
are module constants so that the README can quote them exactly.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

# --- Keyword tables (quoted by the README) -----------------------------------

# Explicit privacy markers a user types on purpose.
PRIVACY_MARKERS: tuple[str, ...] = (
    "confidential",
    "private",
    "this is sensitive",
    "do not share",
    "don't share",
    "secret",
)
# Credential-style content: name -> regular expression.
PRIVACY_PATTERNS: tuple[tuple[str, str], ...] = (
    ("password", r"\bpass(?:word|code|phrase)s?\b"),
    ("ssn", r"\bssn\b|\bsocial security number\b|\b\d{3}-\d{2}-\d{4}\b"),
    ("credit_card", r"\bcredit card (?:number|no)\b|\b\d(?:[ -]?\d){12,15}\b"),
)

# What each pattern above matches, in words (quoted by the README).
PRIVACY_PATTERN_DESCRIPTIONS: tuple[tuple[str, str], ...] = (
    ("password", "the word password, passcode or passphrase, singular or plural."),
    (
        "ssn",
        "the word ssn, the phrase social security number, or a number shaped like 123-45-6789.",
    ),
    (
        "credit_card",
        "the phrase credit card number or credit card no, or any run of 13 to 16 "
        "digits, with or without a single space or hyphen between digits. An order "
        "or tracking number of that length matches as well.",
    ),
)

# Requests that ask for multi-step or analytical work.
REASONING_CUES: tuple[str, ...] = (
    "step by step",
    "step-by-step",
    "explain",
    "analyze",
    "analyse",
    "compare",
    "contrast",
    "prove",
    "derive",
    "justify",
    "evaluate",
    "think through",
    "walk me through",
    "pros and cons",
    "trade-off",
    "trade-offs",
    "tradeoff",
    "tradeoffs",
    "root cause",
    "in detail",
)
# A user message longer than this is treated as reasoning-heavy as well.
REASONING_LONG_USER_CHARS = 600

# Requests that need the assistant's tools (mail, calendar, search, weather ...).
TOOL_TASK_CUES: tuple[str, ...] = (
    "mail",
    "email",
    "emails",
    "inbox",
    "calendar",
    "schedule",
    "meeting",
    "meetings",
    "appointment",
    "search",
    "look up",
    "news",
    "weather",
    "forecast",
    "remind",
    "reminder",
    "reminders",
    "draft",
    "briefing",
    "recap",
    "agenda",
)

# A simple task is short, one line, and carries one of the cues below.
SIMPLE_MAX_USER_CHARS = 120
SIMPLE_MAX_USER_WORDS = 20
SIMPLE_GREETINGS: tuple[str, ...] = (
    "hi",
    "hello",
    "hey",
    "good morning",
    "good afternoon",
    "good evening",
    "thanks",
    "thank you",
)
SIMPLE_GREETING_MAX_WORDS = 6
SIMPLE_FACT_STARTERS: tuple[str, ...] = (
    "what is",
    "what's",
    "what are",
    "what was",
    "who is",
    "who was",
    "when is",
    "when was",
    "where is",
    "which",
    "how many",
    "how much",
    "how do you spell",
    "define",
    "spell",
    "translate",
    "convert",
)
ARITHMETIC_PATTERN = (
    r"\d\s*(?:[-+*/x^%]|times|plus|minus|divided by|multiplied by|squared|cubed)\s*\d"
    r"|\b(?:square root|sum|product|percent) of\b"
)

# An auxiliary call (title generation and similar helpers) has no tools and a
# short system prompt; the captured title call has 942 instruction characters.
AUXILIARY_MAX_INSTRUCTION_CHARS = 2000

# Hermes session id prefix -> source label; anything else is "unknown".
# Measured 2026-11-12: command-line turns and cron jobs both arrive with a
# "local-" session id, and no other difference between them was captured, so
# that prefix gets one combined label (ADR 0031). The Telegram prefix has not
# been measured.
SOURCE_CLI_OR_CRON = "cli_or_cron"
SOURCE_SESSION_PREFIXES: tuple[tuple[str, str], ...] = (
    ("api-", "api_server"),
    ("local-", SOURCE_CLI_OR_CRON),
)
SOURCE_AUXILIARY = "auxiliary"
SOURCE_UNKNOWN = "unknown"
# How a source label was found (log field ``sourceBy``): reported by the
# assistant plugin (ADR 0034 item D8, see ``sources.py``), read from the session
# id prefix, read from the shape of a helper call, or not found.
SOURCE_BY_PLUGIN = "plugin"
SOURCE_BY_PREFIX = "prefix"
SOURCE_BY_SHAPE = "shape"
SOURCE_BY_NONE = "none"

CHARS_PER_TOKEN = 4


def _phrase_pattern(phrases: Sequence[str]) -> re.Pattern[str]:
    longest_first = sorted(phrases, key=len, reverse=True)
    body = "|".join(re.escape(phrase) for phrase in longest_first)
    return re.compile(rf"(?<![A-Za-z0-9])(?:{body})(?![A-Za-z0-9])", re.IGNORECASE)


_PRIVACY_MARKER_RE = _phrase_pattern(PRIVACY_MARKERS)
_PRIVACY_PATTERN_RES = tuple(re.compile(p, re.IGNORECASE) for _, p in PRIVACY_PATTERNS)
_REASONING_RE = _phrase_pattern(REASONING_CUES)
_TOOL_TASK_RE = _phrase_pattern(TOOL_TASK_CUES)
_GREETING_RE = re.compile(
    r"^\W*(?:" + "|".join(re.escape(g) for g in SIMPLE_GREETINGS) + r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_FACT_STARTER_RE = re.compile(
    r"^\W*(?:" + "|".join(re.escape(s) for s in SIMPLE_FACT_STARTERS) + r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_ARITHMETIC_RE = re.compile(ARITHMETIC_PATTERN, re.IGNORECASE)


@dataclass(frozen=True)
class TaskProperties:
    """Facts about one model call. Contains no message text."""

    user_chars: int
    user_words: int
    privacy: bool
    privacy_in_history: bool
    est_prompt_tokens: int
    reasoning_heavy: bool
    tool_task: bool
    simple: bool
    is_auxiliary: bool
    is_turn_continuation: bool
    source: str
    turn_key: str
    requested_model: str
    # The next two are completed by the service from the source table.
    source_by: str = SOURCE_BY_NONE
    # Task name the plugin reported for this helper call; empty when none.
    helper_task: str = ""


# --- Text predicates ----------------------------------------------------------


def has_privacy_marker(text: str) -> bool:
    """True when the user text carries an explicit marker or a credential-style pattern."""
    if _PRIVACY_MARKER_RE.search(text):
        return True
    return any(pattern.search(text) for pattern in _PRIVACY_PATTERN_RES)


def has_reasoning_cue(text: str) -> bool:
    """True for analytical wording or a long request."""
    return len(text) > REASONING_LONG_USER_CHARS or bool(_REASONING_RE.search(text))


def has_tool_task_cue(text: str) -> bool:
    """True when the wording points at mail, calendar, search, weather or reminders."""
    return bool(_TOOL_TASK_RE.search(text))


def is_simple_task(text: str) -> bool:
    """True for a short one-line greeting, arithmetic question or one-line fact question."""
    stripped = text.strip()
    words = len(stripped.split())
    if not stripped or "\n" in stripped:
        return False
    if len(stripped) > SIMPLE_MAX_USER_CHARS or words > SIMPLE_MAX_USER_WORDS:
        return False
    if _GREETING_RE.search(stripped) and words <= SIMPLE_GREETING_MAX_WORDS:
        return True
    return bool(_ARITHMETIC_RE.search(stripped) or _FACT_STARTER_RE.search(stripped))


# --- Request structure --------------------------------------------------------


def _input_items(body: Mapping[str, object]) -> list[object]:
    """Return ``input`` as a list; a bare string is one user message."""
    raw = body.get("input")
    if isinstance(raw, str):
        return [{"type": "message", "role": "user", "content": raw}]
    if isinstance(raw, list):
        return list(raw)
    return []


def _is_user_message(item: object) -> bool:
    if not isinstance(item, dict):
        return False
    return item.get("role") == "user" and item.get("type", "message") == "message"


def _message_text(item: object) -> str:
    """Join the text parts of one message item."""
    if not isinstance(item, dict):
        return ""
    content = item.get("content")
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for part in content:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
    return "\n".join(parts)


def estimate_prompt_tokens(body: Mapping[str, object]) -> int:
    """Estimate prompt tokens as characters / 4 over instructions, input and tools."""
    chars = 0
    instructions = body.get("instructions")
    if isinstance(instructions, str):
        chars += len(instructions)
    for key in ("input", "tools"):
        value = body.get(key)
        if isinstance(value, str):
            chars += len(value)
        elif value is not None:
            chars += len(json.dumps(value, separators=(",", ":")))
    return chars // CHARS_PER_TOKEN


def is_auxiliary_call(body: Mapping[str, object]) -> bool:
    """A helper call such as title generation: no tools and a short system prompt."""
    if body.get("tools"):
        return False
    instructions = body.get("instructions")
    length = len(instructions) if isinstance(instructions, str) else 0
    return length <= AUXILIARY_MAX_INSTRUCTION_CHARS


def detect_source(headers: Mapping[str, str], auxiliary: bool) -> str:
    """Label where the call came from, using the Hermes ``session_id`` header prefix."""
    if auxiliary:
        return SOURCE_AUXILIARY
    session_id = _header(headers, "session_id")
    for prefix, label in SOURCE_SESSION_PREFIXES:
        if session_id.startswith(prefix):
            return label
    return SOURCE_UNKNOWN


def detect_source_by(source: str) -> str:
    """How ``detect_source`` found the label it returned."""
    if source == SOURCE_AUXILIARY:
        return SOURCE_BY_SHAPE
    return SOURCE_BY_NONE if source == SOURCE_UNKNOWN else SOURCE_BY_PREFIX


def session_id_of(headers: Mapping[str, str]) -> str:
    """The Hermes ``session_id`` header, or an empty string."""
    return _header(headers, "session_id")


def _header(headers: Mapping[str, str], name: str) -> str:
    for key, value in headers.items():
        if key.lower() == name:
            return value
    return ""


def turn_key(session_id: str, auxiliary: bool, items_through_last_user: Sequence[object]) -> str:
    """Stable key for one user turn.

    It hashes the session id, the call family and the input items up to and
    including the latest user message. Later calls of the same turn only append
    items after that message, so they produce the same key.
    """
    canonical = json.dumps(list(items_through_last_user), sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256()
    for part in (session_id, "aux" if auxiliary else "main", canonical):
        digest.update(part.encode("utf-8", "replace"))
        digest.update(b"\x00")
    return digest.hexdigest()


def classify(body: Mapping[str, object], headers: Mapping[str, str]) -> TaskProperties:
    """Compute the task properties of one Responses request."""
    items = _input_items(body)
    user_positions = [index for index, item in enumerate(items) if _is_user_message(item)]
    last_user = user_positions[-1] if user_positions else -1
    latest_text = _message_text(items[last_user]) if last_user >= 0 else ""
    earlier_texts = [_message_text(items[index]) for index in user_positions[:-1]]
    auxiliary = is_auxiliary_call(body)
    model = body.get("model")
    source = detect_source(headers, auxiliary)
    return TaskProperties(
        user_chars=len(latest_text),
        user_words=len(latest_text.split()),
        privacy=has_privacy_marker(latest_text),
        privacy_in_history=any(has_privacy_marker(text) for text in earlier_texts),
        est_prompt_tokens=estimate_prompt_tokens(body),
        reasoning_heavy=has_reasoning_cue(latest_text),
        tool_task=has_tool_task_cue(latest_text),
        simple=is_simple_task(latest_text),
        is_auxiliary=auxiliary,
        is_turn_continuation=last_user >= 0 and last_user < len(items) - 1,
        source=source,
        turn_key=turn_key(_header(headers, "session_id"), auxiliary, items[: last_user + 1]),
        requested_model=model if isinstance(model, str) else "",
        source_by=detect_source_by(source),
    )
