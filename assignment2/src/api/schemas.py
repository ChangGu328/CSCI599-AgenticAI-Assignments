"""Request schema and input bounds for `POST /api/chat` (UI-09, REL-03).

The body is `{query, session_id}`, as in the instructor's frontend prompt. The
query bound is an input-size bound, not an output cap. `session_id` is optional so
a plain `curl` call works; the server then starts a new session and reports its ID
in the `done` frame and the `X-Session-Id` header. The body must be JSON, sent with
`Content-Type: application/json`.

Text that cannot be encoded as UTF-8 (a lone UTF-16 surrogate) is rejected here: a
provider SDK would fail on it, and those failures would count against the
provider's circuit for every user (coordinator audit of 92fb7f5, finding 15).
Patterns use `fullmatch`, so a trailing newline never passes (finding 13).
"""

from __future__ import annotations

import re
from typing import Final
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_QUERY_CHARS: Final = 8_000
SESSION_ID_PATTERN: Final = r"[A-Za-z0-9_-]{8,64}"
SESSION_ID: Final = re.compile(SESSION_ID_PATTERN, re.ASCII)
SESSION_ID_MESSAGE: Final = "session_id must be 8 to 64 characters of letters, digits, '-' or '_'."


def _encodable(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def new_session_id() -> str:
    return uuid4().hex


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=False)

    query: str = Field(description="The user's message.")
    session_id: str | None = Field(
        default=None,
        description="Conversation ID: 8 to 64 letters, digits, '-' or '_'. "
        "Omit it to start a new conversation.",
    )

    @field_validator("query")
    @classmethod
    def _query_bounds(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("Please enter a question; the message is empty.")
        if not _encodable(text):
            raise ValueError(
                "The message contains characters that cannot be encoded (an unpaired "
                "surrogate). Please retype or paste it again."
            )
        if len(text) > MAX_QUERY_CHARS:
            raise ValueError(
                f"The message has {len(text):,} characters; the limit is "
                f"{MAX_QUERY_CHARS:,}. Please shorten it."
            )
        return text

    @field_validator("session_id")
    @classmethod
    def _session_format(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not SESSION_ID.fullmatch(value):
            raise ValueError(SESSION_ID_MESSAGE)
        return value
