"""Find messages related to a calendar event by shared words.

Used by the watcher (context for a meeting alert, T-PRO-03) and by meeting preparation
(T-PRO-04). The rule is deliberately simple and deterministic: two texts are related when
they share at least one word of four or more letters that is not a stop word. The texts
are untrusted data; matching never interprets them. Standard library only.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from .proactive_types import MailItem

MIN_WORD_LENGTH = 4
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")
STOP_WORDS = frozenset(
    {
        "about",
        "after",
        "again",
        "also",
        "and",
        "call",
        "could",
        "daily",
        "dear",
        "from",
        "have",
        "hello",
        "here",
        "just",
        "meeting",
        "more",
        "next",
        "note",
        "please",
        "regarding",
        "re",
        "sync",
        "thank",
        "thanks",
        "that",
        "their",
        "there",
        "this",
        "today",
        "tomorrow",
        "update",
        "weekly",
        "what",
        "when",
        "where",
        "which",
        "will",
        "with",
        "would",
        "your",
    }
)


def keywords(text: str) -> frozenset[str]:
    """Lower-case words of at least four letters, without stop words."""
    return frozenset(
        word
        for word in (match.group(0).lower() for match in _WORD_RE.finditer(text))
        if len(word) >= MIN_WORD_LENGTH and word not in STOP_WORDS
    )


def shared_keywords(first: str, second: str) -> frozenset[str]:
    return keywords(first) & keywords(second)


def related_messages(text: str, messages: Iterable[MailItem], limit: int = 3) -> list[MailItem]:
    """Messages whose subject or snippet shares a keyword with ``text``.

    Ordered by the number of shared words, then by the newest first, then by message id,
    so the result does not depend on the order of the input.
    """
    wanted = keywords(text)
    if not wanted or limit <= 0:
        return []
    scored: list[tuple[int, float, str, MailItem]] = []
    for message in messages:
        overlap = len(wanted & keywords(f"{message.subject} {message.snippet}"))
        if overlap:
            received = message.received.timestamp() if message.received else 0.0
            scored.append((overlap, received, message.message_id, message))
    scored.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [item[3] for item in scored[:limit]]


def people_named(text: str, people: Sequence[str]) -> list[str]:
    """Profile people (invented names) that appear in ``text``, case-insensitive."""
    lowered = text.lower()
    return [person for person in people if person and person.lower() in lowered]
