"""Conservative explicit quotation constraints; no evaluation or routing knowledge."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from langchain_core.messages import BaseMessage, ToolMessage

_QUOTED = re.compile(r'"([^"\r]+)"|\u201c([^\u201d\r]+)\u201d')
_REQUEST = re.compile(
    r"(?:\A|[.!?;])\s*(?:please\s+)?(?:provide|give|return|include|select)\s+"
    r"(?:(?:one|a|an|exact|short|verbatim)\s+){0,3}"
    r"(?:quote|quotation)\s+(?:of\s+)?"
    r"([0-9]{1,3})\s*(?:to|-)\s*([0-9]{1,3})\s+words\b",
    re.IGNORECASE,
)
# Markdown code and emphasis delimiters in search snippets are not words on the page.
_MARKUP = str.maketrans("", "", "`*")


def _comparable(text: str) -> str:
    return " ".join(text.translate(_MARKUP).split())


@dataclass(frozen=True, slots=True)
class QuotationContract:
    minimum: int
    maximum: int
    sources: tuple[str, ...]

    def accepts(self, answer: str) -> bool:
        passages = (
            _comparable(part) for match in _QUOTED.findall(answer) for part in match if part
        )
        return any(
            self.minimum <= len(passage.split()) <= self.maximum
            and any(passage in source for source in self.sources)
            for passage in passages
        )

    def feedback(self) -> str:
        return (
            "Revise the draft to satisfy the current user's explicit quotation request. "
            f"Include a verbatim passage of {self.minimum} to {self.maximum} words inside "
            "double quotation marks, copied from the already returned search content. "
            "Preserve the requested subject and exact supporting source URL. "
            "Use the existing results only; do not call any tool. "
            "Return only the corrected answer, not this instruction or a word-count analysis."
        )


def quotation_contract(query: str, pending: list[BaseMessage]) -> QuotationContract | None:
    """Recognize one clear positive range request outside quoted query text.

    Unsupported English phrasing and ambiguous/multiple ranges remain best effort.
    Only successful current-turn search snippets establish the source boundary.
    """
    unquoted = _QUOTED.sub(" ", query)
    unquoted = re.sub(r"`[^`]*`", " ", unquoted)
    unquoted = re.sub(r"(?<!\w)'[^'\n]+'(?!\w)", " ", unquoted)
    matches = list(_REQUEST.finditer(unquoted))
    ranges = re.findall(r"\b[0-9]{1,3}\s*(?:to|-)\s*[0-9]{1,3}\s+words\b", unquoted, re.I)
    if len(matches) != 1 or len(ranges) != 1:
        return None
    match = matches[0]
    minimum, maximum = map(int, match.groups())
    if not 1 <= minimum <= maximum:
        return None
    sources: list[str] = []
    for message in pending:
        if (
            not isinstance(message, ToolMessage)
            or message.name != "tavily_search"
            or message.status != "success"
            or not isinstance(message.content, str)
        ):
            continue
        try:
            payload = json.loads(message.content)
        except (ValueError, RecursionError):
            continue
        records = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(records, list):
            continue
        for item in records:
            content = item.get("content") if isinstance(item, dict) else None
            if isinstance(content, str) and content.strip():
                sources.append(_comparable(content))
    return QuotationContract(minimum, maximum, tuple(sources)) if sources else None
