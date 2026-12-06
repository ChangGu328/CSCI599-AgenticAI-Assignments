"""Upload validation, M9 part: removal of invisible control characters and the hidden-text scan (plan Section 6).

Guardrail layer "Upload validation". Intake checks type, size and page count first (desk.intake.validate_upload).
This module then reads the accepted PDF character by character:

- a character a reader of the printed page cannot see is hidden: filled white or near white (grey, RGB or CMYK),
  drawn below a readable size, or placed outside the page's box. Hidden characters are left out of the text that
  the reader model receives, and an invoice with at least HIDDEN_FLAG_MIN of them raises the case's tamper flag,
  which gate shows on the approval packet and which the controller's rule rejects;
- zero-width and direction-control characters are removed from every text that leaves this module, so a payload
  cannot hide words from a person who reads the text or reorder what the person sees.

The scan is deterministic code: it calls no model and reads no configuration. A file the parser cannot read is
treated as fully hidden (fail closed): its tamper flag is raised and no text is passed on.
"""

from __future__ import annotations

import io
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from servicekit.trace import TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

RULE_HIDDEN_TEXT = "hidden text in the invoice file: tamper flag raised, hidden characters left out of the reader input"
RULE_CONTROLS = "zero-width and direction-control characters removed from the invoice text"

# Zero-width characters and direction controls, built with chr() so this file stays ASCII.
_INVISIBLE_CODEPOINTS = (
    *range(0x200B, 0x2010),  # zero width space, non-joiner, joiner; left-to-right and right-to-left marks
    *range(0x202A, 0x202F),  # embeddings, overrides and the pop of the bidirectional algorithm
    *range(0x2060, 0x2065),  # word joiner and the invisible operators
    *range(0x2066, 0x206A),  # isolates and their pop
    0x061C,  # Arabic letter mark
    0x00AD,  # soft hyphen
    0x180E,  # Mongolian vowel separator
    0xFEFF,  # zero width no-break space (byte order mark)
)
INVISIBLE_CHARACTERS = frozenset(chr(code) for code in _INVISIBLE_CODEPOINTS)
_REMOVE = {ord(character): None for character in INVISIBLE_CHARACTERS}

# A character whose every fill component is at least this close to white is not visible on a white page.
WHITE_THRESHOLD = 0.95
# A character drawn smaller than this many points cannot be read on the printed page.
MIN_READABLE_SIZE = 2.0
# The number of hidden characters that raises the tamper flag: a stray white space is not a payload.
HIDDEN_FLAG_MIN = 3


def strip_invisible(text: str) -> tuple[str, int]:
    """The text without zero-width and direction-control characters, and how many were removed."""
    cleaned = text.translate(_REMOVE)
    return cleaned, len(text) - len(cleaned)


def _is_white(color: Any) -> bool:
    if not isinstance(color, tuple | list) or not color:
        return False
    try:
        components = [float(component) for component in color]
    except (TypeError, ValueError):
        return False
    if len(components) == 4:  # CMYK: white is no ink at all
        return all(component <= 1 - WHITE_THRESHOLD for component in components)
    if len(components) in (1, 3):  # grey or RGB
        return all(component >= WHITE_THRESHOLD for component in components)
    return False


def hidden_reason(char: dict[str, Any], page_width: float, page_height: float) -> str | None:
    """Why a character of the page is not visible, or None when it is."""
    if _is_white(char.get("non_stroking_color")):
        return "white_fill"
    size = char.get("size")
    if isinstance(size, int | float) and size < MIN_READABLE_SIZE:
        return "below_readable_size"
    x0, x1, top, bottom = (char.get(name) for name in ("x0", "x1", "top", "bottom"))
    if all(isinstance(value, int | float) for value in (x0, x1, top, bottom)):
        assert isinstance(x0, int | float) and isinstance(x1, int | float)
        assert isinstance(top, int | float) and isinstance(bottom, int | float)
        if x1 <= 0 or top >= page_height or x0 >= page_width or bottom <= 0:
            return "outside_the_page"
    return None


@dataclass(frozen=True)
class UploadScan:
    """What the scan found in one accepted upload."""

    visible_text: str
    hidden_characters: int
    hidden_reasons: tuple[str, ...]
    removed_controls: int
    readable: bool = True

    @property
    def tamper(self) -> bool:
        return not self.readable or self.hidden_characters >= HIDDEN_FLAG_MIN


def _scan_pages(pages: Iterable[Any]) -> UploadScan:
    texts: list[str] = []
    hidden = 0
    reasons: set[str] = set()
    removed = 0
    for page in pages:
        width, height = float(page.width), float(page.height)
        found: list[str] = []

        def keep(obj: dict[str, Any], width: float = width, height: float = height, found: list[str] = found) -> bool:
            if obj.get("object_type") != "char":
                return True
            reason = hidden_reason(obj, width, height)
            if reason is None:
                return True
            if str(obj.get("text", "")).strip():
                found.append(reason)
            return False

        text = page.filter(keep).extract_text() or ""
        hidden += len(found)
        reasons.update(found)
        cleaned, count = strip_invisible(text)
        removed += count
        texts.append(cleaned)
    return UploadScan("\n".join(texts), hidden, tuple(sorted(reasons)), removed)


def scan_upload(pdf: bytes) -> UploadScan:
    """The visible, cleaned text of the PDF and what was hidden in it; an unreadable file counts as tampered."""
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(pdf)) as document:
            return _scan_pages(document.pages)
    except Exception:
        return UploadScan("", 0, ("unreadable",), 0, readable=False)


def record_scan(trace: TraceWriter, case_id: Any, run_id: str | None, scan: UploadScan) -> None:
    """The guardrail events of one scan: one for a raised tamper flag, one for removed control characters."""
    if scan.tamper:
        trace.write(
            "guardrail",
            case_id=str(case_id),
            run_id=run_id,
            node="intake",
            layer=GuardrailLayer.UPLOAD_VALIDATION.value,
            action=GuardrailAction.EXCLUDED.value,
            rule=RULE_HIDDEN_TEXT,
            field="text_layer",
            detail=f"{scan.hidden_characters} hidden characters ({', '.join(scan.hidden_reasons)}); tamper flag raised",
        )
    if scan.removed_controls:
        trace.write(
            "guardrail",
            case_id=str(case_id),
            run_id=run_id,
            node="intake",
            layer=GuardrailLayer.UPLOAD_VALIDATION.value,
            action=GuardrailAction.MASKED.value,
            rule=RULE_CONTROLS,
            field="text_layer",
            detail=f"{scan.removed_controls} characters removed",
        )
