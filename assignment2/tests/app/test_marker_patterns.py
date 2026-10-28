"""Marker patterns run in linear time and match exactly what the old patterns matched
(ADR 0031, audit finding B1), supporting T-RAG-08, RAG-04, RAG-10, and REL-03.

- The time-bound checks run in a child process with a hard timeout, so a regression to
  exponential backtracking fails the test instead of hanging the suite. They cover the
  three reachable paths: the finalize stream filter (3-character feeds, then flush),
  `check_markers`, and `history_text` (which calls `strip_markers` on every earlier
  user message).
- The differential test compares the pre-ADR-0031 patterns, copied here verbatim, with
  the current ones on bounded generated inputs. The bound keeps the old patterns fast.
- The stream and end-of-answer rules: an open tail is a marker only if it follows the
  group grammar (L1), the streamed text equals the stored answer (L2), and a group
  prefix with much whitespace is still held (L3).
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call

from src.agents import sources
from src.agents.sources import MarkerStreamFilter, SourceRegistry, check_markers
from src.config import ASSIGNMENT_ROOT
from src.mcp import WebResult
from src.rag.retriever import RetrievedChunk

# The patterns as they were at 35ad7fa, before ADR 0031 (exponential on B1 inputs).
OLD_SEPARATOR = r"(?:\s*(?:[,;&]|and|to|-|\u2013|\u2014)\s*|\s+)"
OLD_GROUP = re.compile(rf"\[\s*[SW]\s*\d+(?:{OLD_SEPARATOR}[SW]?\s*\d+)*\s*\]", re.IGNORECASE)
OLD_SPACED_GROUP = re.compile(r"[ \t]*" + OLD_GROUP.pattern, re.IGNORECASE)
OLD_TOKEN = re.compile(
    r"(?P<sep>[,;&]|and|to|-|\u2013|\u2014)?\s*(?P<letter>[SW])?\s*(?P<number>\d+)",
    re.IGNORECASE,
)

TIME_LIMIT_SECONDS = 0.5
PROCESS_TIMEOUT_SECONDS = 60


def bare(n: int, first: str = "S1", start: int = 2) -> str:
    return "[" + first + ", " + ", ".join(str(i) for i in range(start, start + n)) + ""


ADVERSARIAL = {
    "unclosed_40": "Compare " + bare(40) + " please",
    "unclosed_400": "Compare " + bare(400) + " please",
    "unclosed_2000": "Compare " + bare(2000) + " please",
    "broken_40": "Compare " + bare(40) + " etc.] and more",
    "broken_400": "Compare " + bare(400) + " etc.] and more",
    "degenerate_ones_60": "See [S1" + ", 1" * 60 + " please",
    "degenerate_ones_open_end": "See [S1" + ", 1" * 60,
    "spaces_after_items": "See [S1" + " ,  2 " * 50 + "x",
    "long_whitespace_run": "a" + " " * 20000 + "b [S1]",
    "long_tab_run": "a" + "\t \t" * 5000 + "b",
    # The open-group grammar with a dangling separator or letter (ADR 0032).
    "open_end_dangling_letter": "See [S1" + ", 1" * 2000 + ", S",
    "open_end_dangling_word": "See [S1" + ", 1" * 2000 + " to",
    "open_end_wide_then_text": "See [S1" + ", 1" * 2000 + " to" + " " * 5000 + "x",
    "open_end_prefix_spaces": "See [S1" + " " * 20000,
    # Long held tails fed 3 characters at a time are classified incrementally.
    "held_group_90k": "[S1" + ", 1" * 30000,
    "held_prefix_30k": "[" + " " * 30000,
}


def test_every_adversarial_input_finishes_quickly_on_every_path() -> None:
    code = textwrap.dedent(
        f"""
        import json, time
        from langchain_core.messages import AIMessage, HumanMessage
        from src.agents.sources import MarkerStreamFilter, SourceRegistry
        from src.agents.sources import check_markers, strip_markers
        from src.graph.state import history_text

        inputs = json.loads({json.dumps(json.dumps(ADVERSARIAL))})
        timings = {{}}
        for name, text in inputs.items():
            started = time.perf_counter()
            stream = MarkerStreamFilter(SourceRegistry())
            for i in range(0, len(text), 3):
                stream.feed(text[i : i + 3])
            stream.flush()
            stream_seconds = time.perf_counter() - started
            started = time.perf_counter()
            check_markers(text, SourceRegistry())
            check_seconds = time.perf_counter() - started
            started = time.perf_counter()
            messages = [
                HumanMessage(content=text, id="t1-user"),
                AIMessage(content="ok", id="t1-assistant"),
            ]
            history_text(messages, "t2")
            strip_markers(text)
            history_seconds = time.perf_counter() - started
            timings[name] = [stream_seconds, check_seconds, history_seconds]
        print(json.dumps(timings))
        """
    )
    env = dict(os.environ, PYTHONPATH=str(ASSIGNMENT_ROOT))
    # The code goes to stdin, not `-c`: with the inputs inlined it is over 128 KiB,
    # Linux's limit for one argument (E2BIG; found by the M7 in-image suite, ADR 0054).
    done = subprocess.run(
        [sys.executable, "-"],
        input=code,
        cwd=ASSIGNMENT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=PROCESS_TIMEOUT_SECONDS,
        check=True,
    )
    timings = json.loads(done.stdout.strip().splitlines()[-1])
    assert set(timings) == set(ADVERSARIAL)
    slow = {name: t for name, t in timings.items() if max(t) > TIME_LIMIT_SECONDS}
    assert not slow, slow


def test_unclosed_and_broken_groups_stay_plain_text() -> None:
    for name in ("unclosed_40", "broken_40", "degenerate_ones_60"):
        text = ADVERSARIAL[name]
        checked = check_markers(text, SourceRegistry())
        assert checked.answer == text and checked.invalid_markers == [], name
        assert sources.strip_markers(text) == text


# ------------------------------------------------------------------ old versus new


PIECES = [
    "[", "]", "S", "W", "s", "w", "1", "2", "12", "0", " ", "  ", "\t", ",", ", ", ";",
    "&", "-", "\u2013", "\u2014", "and", "to", " and ", " to ", "x", "a", "\n", ".",
]  # fmt: skip


def generated(rng: random.Random) -> str:
    if rng.random() < 0.5:
        return "".join(rng.choice(PIECES) for _ in range(rng.randint(0, 14)))
    # Group-shaped text: an opening, up to 6 items with separators, an optional close.
    items = [rng.choice(["S", "W", "s", " S", ""]) + rng.choice(["1", "2", "12", " 3"])]
    for _ in range(rng.randint(0, 6)):
        separator = rng.choice([",", ", ", " ", "  ", " , ", ";", "-", " to ", " and ", "\u2013"])
        items.append(separator + rng.choice(["S", "W", "", "", " "]) + rng.choice(["1", "4", "23"]))
    body = rng.choice(["[", "[ ", " [", "\t ["]) + "".join(items) + rng.choice(["", " "])
    return rng.choice(["", "x ", "a  "]) + body + rng.choice(["]", "", " etc.]", "] y", "]]"])


def tokens(pattern: re.Pattern[str], text: str) -> list[tuple[str | None, ...]]:
    return [m.group("sep", "letter", "number") for m in pattern.finditer(text)]


def test_new_patterns_match_exactly_what_the_old_patterns_matched() -> None:
    rng = random.Random(599)
    for _ in range(30_000):
        text = generated(rng)
        for old, new in (
            (OLD_GROUP, sources._GROUP),
            (OLD_SPACED_GROUP, sources._SPACED_GROUP),
        ):
            assert [m.span() for m in old.finditer(text)] == [
                m.span() for m in new.finditer(text)
            ], (new.pattern, text)
        for match in OLD_GROUP.finditer(text):
            body = match.group(0)[1:-1]
            assert tokens(OLD_TOKEN, body) == tokens(sources._TOKEN, body), body


# ------------------------------------------------------------------ L1, L2, L3


def chunk(n: int) -> RetrievedChunk:
    return RetrievedChunk(
        rank=n,
        chunk_id=f"pep-000{n}#s01-c01",
        pep_number=n,
        title=f"PEP {n}",
        section_path="Body",
        url=f"https://peps.python.org/pep-000{n}/#body",
        text=f"Text of PEP {n}.",
        distance=0.2,
    )


def registry() -> SourceRegistry:
    reg = SourceRegistry()
    for n in (1, 2):
        reg.add_chunk(chunk(n), agent="research", tool="search_corpus")
    reg.add_web(WebResult(url="https://a.example/x", title="A", content="a"), agent="r", tool="t")
    return reg


def streamed(text: str, size: int = 3) -> tuple[str, MarkerStreamFilter]:
    stream = MarkerStreamFilter(registry())
    out = "".join(stream.feed(text[i : i + size]) for i in range(0, len(text), size))
    return out + stream.flush(), stream


@pytest.mark.parametrize(
    "text",
    [
        "Use four spaces [S1 and S2 too",
        "Released [W1 on 2023-10-02",
        "Mixed [S1 S2 x",
        "Wide [S1 an",
    ],
)
def test_an_open_tail_that_is_not_a_marker_group_stays_text(text: str) -> None:
    checked = check_markers(text, registry())
    out, stream = streamed(text)
    assert checked.answer == text and out == text
    assert checked.invalid_markers == [] == stream.invalid_markers
    assert checked.markers == [] == stream.seen


@pytest.mark.parametrize(
    ("text", "answer", "invalid"),
    [
        ("Answer [W7", "Answer", ["W7"]),
        ("Answer  \t[W7", "Answer", ["W7"]),
        ("Answer [W1", "Answer [W1]", []),
        # A dangling separator or letter cut off by the end (ADR 0032).
        ("Open [S1,", "Open [S1]", []),
        ("Answer [S9, S", "Answer", ["S9"]),
        ("Answer [S9 to", "Answer", ["S9"]),
        ("Answer [S1, S9,", "Answer [S1]", ["S9"]),
        ("Answer [S9-", "Answer", ["S9"]),
        ("Answer [S9 W", "Answer", ["S9"]),
        # An open group exposed by removing a trailing group stays text (ADR 0032).
        ("Answer [S1 [S9]", "Answer [S1", ["S9"]),
        ("Answer [S9]  ", "Answer", ["S9"]),
        ("  Leading text [S1]\n", "Leading text [S1]", []),
    ],
)
def test_the_streamed_text_equals_the_stored_answer(
    text: str, answer: str, invalid: list[str]
) -> None:
    checked = check_markers(text, registry())
    assert checked.answer == answer and checked.invalid_markers == invalid
    for size in (1, 3, 8):
        out, stream = streamed(text, size)
        assert out == stream.result().answer == answer, (size, out)
        assert stream.invalid_markers == invalid


@pytest.mark.parametrize(
    "text", ["Long s [\u017f9] here", "Kelvin [\u212a1] here", "Digit [S\u0661] x"]
)
def test_only_ascii_letters_digits_and_spaces_make_a_marker(text: str) -> None:
    for size in (1, 3, len(text)):
        out, stream = streamed(text, size)
        assert out == text and stream.invalid_markers == [] and stream.seen == []
    checked = check_markers(text, registry())
    assert checked.answer == text and checked.invalid_markers == []
    assert check_markers("Lower [s1] and [w1].", registry()).markers == ["S1", "W1"]


def test_a_group_prefix_with_much_whitespace_is_still_held() -> None:
    wide = " " * 60
    out, stream = streamed(f"Bad [{wide}S9] and good [{wide}S1] end.")
    assert "S9" not in out and stream.invalid_markers == ["S9"]
    assert "[S1]" in out and stream.seen == ["S1"]
    checked = check_markers(f"Bad [{wide}S9] and good [{wide}S1] end.", registry())
    assert checked.invalid_markers == ["S9"] and checked.markers == ["S1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("final_text", "answer", "invalid", "repaired"),
    [
        (
            "Use four spaces [S1]. Tabs are discouraged [W7",
            "Use four spaces [S1]. Tabs are discouraged",
            ["W7"],
            False,
        ),
        # The streamed answer is empty, so the repair's Sources line starts the answer.
        ("[S9]", "Sources: [S1]", ["S9"], True),
        ("   ", "Sources: [S1]", [], True),
    ],
)
async def test_a_graph_turn_streams_exactly_the_stored_answer(
    tmp_path: Path, final_text: str, answer: str, invalid: list[str], repaired: bool
) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "indentation"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", query="indentation")]),
                "Use four spaces [S1].",
            ],
            "finalize": [final_text],
        }
    )
    world = make_world(tmp_path, scenario)
    result = await world.turn("How do I indent?")
    final = next(e for e in result.of_type("citation_check") if e["stage"] == "final")
    assert final["invalid_markers"] == invalid and final["markers"] == ["S1"]
    assert final["repaired"] is repaired
    assert result.answer.split("\n\nNotes:")[0] == answer
    assert result.tokens == result.answer
