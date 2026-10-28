"""Redaction never removes ordinary text and is idempotent (final-review R1, R2;
ADR 0040 P3). Non-ASCII inputs are written as escapes, so the file stays ASCII."""

from __future__ import annotations

import pytest

from src.api.sse import encode
from src.telemetry.redaction import REDACTED, Redactor

SECRET = "sentinel-redaction-value-7c41"
REDACTOR = Redactor([SECRET])

# Text in which a fullwidth character directly follows a URL's host (R1).
FULLWIDTH = [
    "Is it at https://peps.python.org\uff1f",
    "\u5b98\u7f51\uff1ahttps://www.python.org\uff0c\u6587\u6863\uff1ahttps://docs.python.org/3/",
    "\u53c2\u8003https://peps.python.org\uff1a\u5176\u4e2dhttps://peps.python.org/pep-0008/",
    "See https://example.com\uff03frag ok",
    "mail https://example.com\uff20x and more",
    "path https://example.com\uff0fa/b",
    "odd https://example.com\u2047 and https://example.org/x",
]


@pytest.mark.parametrize("text", FULLWIDTH)
def test_a_fullwidth_character_after_a_host_removes_nothing(text: str) -> None:
    assert REDACTOR.text(text) == text
    assert REDACTED not in REDACTOR.text(text)


@pytest.mark.parametrize("text", FULLWIDTH)
def test_redaction_is_idempotent_through_the_token_path(text: str) -> None:
    once = REDACTOR.text(text)
    assert REDACTOR.text(once) == once
    # finalize scrubs, the tracer redacts the item, and the SSE encoder redacts again.
    frame = encode("token", {"text": REDACTOR.value(REDACTOR.scrub(text))}, REDACTOR)
    assert '"text"' in frame.decode() and REDACTED.encode() not in frame


def test_both_urls_of_a_chinese_sentence_stay_whole() -> None:
    text = FULLWIDTH[1]
    out = REDACTOR.text(text)
    assert "https://www.python.org" in out and "https://docs.python.org/3/" in out


@pytest.mark.parametrize(
    ("text", "kept", "gone"),
    [
        ("https://x.test/?api_key=" + SECRET + "&q=1", "https://x.test/", SECRET),
        ("https://x.test\uff1ftavilyApiKey=" + SECRET, "tavilyApiKey=" + REDACTED, SECRET),
        ("see https://x.test\uff1a" + SECRET, "https://x.test", SECRET),
        ("token=abc api_key=hunter2xyz", "api_key=" + REDACTED, "hunter2xyz"),
    ],
)
def test_credentials_are_still_removed(text: str, kept: str, gone: str) -> None:
    out = REDACTOR.text(text)
    assert kept in out and gone not in out
    assert REDACTOR.text(out) == out


def test_a_cut_inside_an_assignment_marker_is_not_split_again() -> None:
    """R2: streaming may cut a scrubbed text anywhere; each piece is redacted again
    on its way out, and the joined pieces must equal the scrubbed text."""
    scrubbed = REDACTOR.scrub("config: api_key=" + SECRET + " end")
    assert scrubbed == "config: api_key=" + REDACTED + " end"
    for cut in range(1, len(scrubbed)):
        pieces = [REDACTOR.text(scrubbed[:cut]), REDACTOR.text(scrubbed[cut:])]
        assert "".join(pieces) == scrubbed, (cut, pieces)
