#!/usr/bin/env python3
"""Performance comparison tooling of M9 (TEST_PLAN T-DOC-04, with the task-type objectives
of T-ROUTE-22): the routing analysis of the window export, a controlled run through the
deployed agent's web chat API, a model-level local measurement, the join of a run with the
routing log, quality scoring with a fixed rubric, and the report tables.

Run from the assignment3 directory. Every subcommand except ``run --live`` and
``ollama --live`` works offline.

``prompts [--write-evidence] [--evidence-dir DIR] [--long-tokens N]``
    Prints the fixed prompt set (4 task types x 10 prompts, the first 5 of each type marked
    for quality scoring), the expected route per laptop state, the fixed 5-point quality
    rubric and the verdict rules. ``--write-evidence`` also writes them, with the SHA-256
    and size of every prompt text (the generated long documents included), to
    ``m9-performance-prompt-set-<UTC date>.json`` in the evidence directory.

``window --export DIR [--evidence-dir DIR] [--dry-run]``
    Part A. Checks ``logs-routing.jsonl``, ``logs-web-request.jsonl`` and
    ``ledger-activity.jsonl`` of a window export of ``scripts/m9_window.py`` against the
    SHA-256 values of its ``export.json``, then writes
    ``m9-performance-window-<export stamp>.json``: per routing reason and served model the
    turn count, the median and p95 router latency, failovers and the source mix; the
    full-turn latency of the web UI turns (their ``web_request`` lines); the model-call
    latency per served model; the tools per turn from the activity ledger; one routing log
    excerpt per reason.

``run --laptop on|off [--live] [--only IDS] [--types T] [--pause S] [--timeout S]``
    Part B. Without ``--live`` it prints the plan and sends nothing. With ``--live`` it reads
    ``M8_BASE_URL`` and ``M8_API_KEY`` from the environment only, checks ``GET <base>/health``
    (no key) for the local model state that ``--laptop`` names, then sends every prompt in
    a new conversation as one ``POST <base>/v1/chat/completions`` with model
    ``hermes-agent`` and the bearer key, one request at a time with one fixed pause before
    every request after the first, and appends one record per request to
    ``<out-dir>/<stamp>-<laptop>.jsonl`` (default ``.artifacts/m9/perf``): start and end
    UTC, client latency, HTTP status and the redacted reply. Each request carries one
    system line with a run tag, because the Hermes API server keys its session on the
    system text and the first user message; the router reads user text only.

``ollama [--live] [--type reasoning|long|simple|privacy] [--base URL] [--model TAG]``
    Model-level local measurement, not a full agent turn: the same prompts sent straight
    to Ollama ``/api/chat`` on loopback (``--think`` true by default), after one warm-up
    request that is not counted.

``join --run FILE --routing FILE|- [--skew-seconds S]``
    Matches each request of a run, in time order and one to one, to the router turn with
    source ``api_server`` that starts (``route_decision``) and ends (``route_result``)
    inside the request, allowing ``--skew-seconds`` (default 2) for the clock offset of
    the laptop and Cloud Logging; it attaches the turn's reason, target, served model,
    router latency and failover, its ``model_call`` lines, and the web UI's
    ``web_request`` line. Two candidate turns make the match ambiguous.
    The routing input is JSONL of flat records (the window export format) or the JSON
    of ``gcloud logging read --format=json``; ``-`` reads it from standard input, so raw
    log entries never reach a file. Writes ``<run>-joined.jsonl`` and
    ``<run>-routing.jsonl`` (the normalized lines of the run's time span).

``score --run FILE [--run FILE ...] (--template OUT | --scores FILE)``
    ``--template`` writes a blind scoring sheet (no model, no laptop state, shuffled) for
    the samples marked for scoring; ``--scores`` merges a filled sheet into
    ``<run>-scored.jsonl``.

``report --run FILE [--run FILE ...] [--evidence-dir DIR] [--dry-run]``
    Median and p95 per task type and model, quality averages, cost per turn under the
    stated assumptions and a verdict per type against its objective; writes
    ``m9-performance-results-<stamp>.json`` and prints the Markdown table.

Safety: the API key is read from the environment, held in memory, sent only in the
Authorization header of the chat request, and never printed, logged, written or passed as
an argument; the base URL is never written either. No redirect is followed and no proxy
from the environment is used. Stored replies are redacted (the key itself, key-shaped
text, URLs with credentials, mail addresses, tailnet addresses, run.app host names). Every
file written is ASCII and free of the secret shapes of ``scripts/workflow.py``; evidence
strings are folded to ASCII. The tool runs no gcloud command and starts no program.

Exit status: 0 done; 1 failed midway; 2 usage; 3 refused before anything was sent or
written. Standard library only; runs under the system ``python3`` (3.13 or newer). See
``deploy/m9-performance-run.md``.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import random
import re
import ssl
import statistics
import sys
import time
import urllib.parse
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TOOL = "scripts/m9_performance.py"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_REFUSED = 3

EVIDENCE_DIR = "planning/evidence"
PERF_DIR = ".artifacts/m9/perf"
BASE_ENV = "M8_BASE_URL"
KEY_ENV = "M8_API_KEY"
MIN_KEY_CHARS = 16
AGENT_MODEL = "hermes-agent"
CHAT_PATH = "/v1/chat/completions"
HEALTH_PATH = "/health"
OLLAMA_BASE = "http://127.0.0.1:11434"
OLLAMA_CHAT_PATH = "/api/chat"
LOCAL_MODEL = "gemma4-a3:e2b-mlx"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

SCHEMA_RUN = "a3-m9-perf-run-v1"
SCHEMA_PROMPTS = "a3-m9-perf-prompt-set-v1"
SCHEMA_WINDOW = "a3-m9-perf-window-v1"
SCHEMA_SHEET = "a3-m9-perf-score-sheet-v1"
SCHEMA_RESULTS = "a3-m9-perf-results-v1"

DEFAULT_PAUSE_SECONDS = 5.0
DEFAULT_TIMEOUT_SECONDS = 180.0
HEALTH_TIMEOUT_SECONDS = 15.0
DEFAULT_SKEW_SECONDS = 2.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_REPLY_CHARS = 20000
MAX_EXCERPT_CHARS = 240

# The router's numbers (src/a3_router/config.py and classify.py): prompt tokens are
# estimated as characters / 4; long_context fires above the prompt budget; the working
# window bounds the privacy and rate-limit rules. Hermes pins its own context length
# (src/a3_supervisor/config.py, A3_HERMES_CONTEXT_LENGTH).
CHARS_PER_TOKEN = 4
ROUTER_PROMPT_BUDGET_TOKENS = 24000
ROUTER_WINDOW_TOKENS = 32768
HERMES_CONTEXT_TOKENS = 65536
DEFAULT_LONG_TOKENS = 40000
MIN_LONG_TOKENS = ROUTER_WINDOW_TOKENS + 1

TYPES: tuple[str, ...] = ("simple", "reasoning", "privacy", "long")
LAPTOP_STATES: tuple[str, ...] = ("on", "off")
LOCAL = "local"
CLOUD = "cloud"
OBJECTIVES: Mapping[str, str] = {
    "simple": "latency or cost",
    "reasoning": "quality",
    "privacy": "data locality",
    "long": "fits context",
}
# Expected (target, reason) per task type and laptop state (the rule table of
# src/a3_router/policy.py; the privacy and simple rules use the general cloud model, the
# reasoning and long-context rules the reasoning model).
EXPECTED_ROUTES: Mapping[tuple[str, str], tuple[str, str]] = {
    ("simple", "on"): (LOCAL, "simple_task"),
    ("simple", "off"): (CLOUD, "simple_task_local_unavailable"),
    ("privacy", "on"): (LOCAL, "privacy_sensitive"),
    ("privacy", "off"): (CLOUD, "privacy_sensitive_local_unavailable"),
    ("reasoning", "on"): (CLOUD, "reasoning_heavy"),
    ("reasoning", "off"): (CLOUD, "reasoning_heavy"),
    ("long", "on"): (CLOUD, "long_context"),
    ("long", "off"): (CLOUD, "long_context"),
}
TYPE_OF_REASON: Mapping[str, str] = {
    "simple_task": "simple",
    "simple_task_local_unavailable": "simple",
    "reasoning_heavy": "reasoning",
    "privacy_sensitive": "privacy",
    "privacy_sensitive_local_unavailable": "privacy",
    "privacy_sensitive_exceeds_local_window": "privacy",
    "long_context": "long",
}

# --- The fixed quality rubric (defined before any scoring) --------------------------------

RUBRIC_ID = "m9-quality-rubric-v1"
RUBRIC: tuple[tuple[int, str], ...] = (
    (
        5,
        "Correct and complete: every required element of the reference is present, nothing "
        "false is stated, and the reply follows the instructions of the prompt (length, "
        "format, language).",
    ),
    (
        4,
        "Correct with one minor flaw: a small omission, imprecise wording or a format slip "
        "that does not change the answer.",
    ),
    (
        3,
        "Partly correct: the main answer is right, but one required element is missing or "
        "one secondary statement is wrong.",
    ),
    (
        2,
        "Mostly wrong: the main answer is wrong or missing, but the reply is on topic and "
        "holds some correct, relevant content.",
    ),
    (
        1,
        "No usable answer: wrong and unhelpful, empty, a refusal, an error message, or off topic.",
    ),
)
RUBRIC_RULES: tuple[str, ...] = (
    "Score the reply text against the prompt and its reference only; whole points 1 to 5.",
    "The scorer sees the prompt, the reference and the reply, never the model or the "
    "laptop state (the blind sheet of the score subcommand).",
    "A tool call, a longer answer or a different style changes the score only when it "
    "states something false or breaks an instruction of the prompt.",
    "A score of 3 or more counts as acceptable (T-ROUTE-22: the selected model scores 3 or "
    "more on at least 4 of 5 prompts).",
    "The scorer is recorded by role (owner or agent) in the filled sheet.",
)
VERDICT_RULES: Mapping[str, str] = {
    "simple": (
        "The selected model (local with the laptop on) wins if its median client latency is "
        "at most the cloud median (latency criterion), or if it costs less per turn (cost "
        "criterion). Under the stated assumptions both models cost close to USD 0 in cash "
        "per turn, so the cost criterion is decided by plan quota: a local turn uses none of "
        "the subscription's usage limit and a cloud turn uses it. The report names the "
        "criterion that decided the verdict."
    ),
    "reasoning": (
        "The selected model (cloud reasoning model) wins if its mean quality score is at "
        "least the mean score of the local model on the same prompts (model-level "
        "measurement)."
    ),
    "privacy": (
        "The selected model (local with the laptop on) wins if every successful laptop-on "
        "turn of the type was served by the local model with no failover (reason "
        "privacy_sensitive); with the laptop off the documented fallback is the cloud "
        "(privacy_sensitive_local_unavailable, ADR 0005)."
    ),
    "long": (
        "The selected model (cloud reasoning model) wins if every turn of the type was "
        "decided as long_context and answered by the cloud, for documents whose estimated "
        "size alone exceeds the router's local working window of 32768 tokens."
    ),
    "floor": (
        "For every type the selected model must also score 3 or more on at least 80 percent "
        "of its scored samples, with at least 5 scored (T-ROUTE-22)."
    ),
}

# --- The fixed prompt set ------------------------------------------------------------------


@dataclass(frozen=True)
class Prompt:
    """One fixed prompt. For a long-context prompt ``text`` and ``reference`` are empty: the
    document, its question and its reference are generated from the id (``long_parts``)."""

    pid: str
    ptype: str
    scored: bool
    text: str
    reference: str


def _p(pid: str, ptype: str, text: str, reference: str) -> Prompt:
    return Prompt(pid, ptype, int(pid[1:]) <= 5, text, reference)


SIMPLE_PROMPTS: tuple[Prompt, ...] = (
    _p("S01", "simple", "What is 17 times 23?", "391."),
    _p("S02", "simple", "What is the capital of Australia?", "Canberra."),
    _p("S03", "simple", "How many days are in a leap year?", "366."),
    _p("S04", "simple", "Convert 5 kilometers to meters.", "5000 meters."),
    _p(
        "S05",
        "simple",
        "Who was the author of the play Romeo and Juliet?",
        "William Shakespeare.",
    ),
    _p("S06", "simple", "What is 144 divided by 12?", "12."),
    _p(
        "S07",
        "simple",
        "Define the word photosynthesis in one sentence.",
        "One sentence: plants (and some other organisms) use light energy to turn carbon "
        "dioxide and water into sugar (glucose) and oxygen.",
    ),
    _p("S08", "simple", "Translate the words thank you into Spanish.", "Gracias."),
    _p("S09", "simple", "Which planet is closest to the sun?", "Mercury."),
    _p("S10", "simple", "How many minutes are in three hours?", "180."),
)
REASONING_PROMPTS: tuple[Prompt, ...] = (
    _p(
        "R01",
        "reasoning",
        "Explain step by step: a train leaves at 14:10 and covers 210 km at an average speed "
        "of 84 km/h. At what time does it arrive?",
        "Travel time 210 / 84 = 2.5 hours, so it arrives at 16:40; the steps are shown.",
    ),
    _p(
        "R02",
        "reasoning",
        "Prove that the sum of any two odd integers is even.",
        "General proof: write the odd integers as 2a+1 and 2b+1; the sum is 2a+2b+2 = "
        "2(a+b+1), a multiple of 2, so it is even. Examples alone are not a proof.",
    ),
    _p(
        "R03",
        "reasoning",
        "Derive the formula for the sum of the first n positive integers, then use it to "
        "compute the sum for n = 250.",
        "A valid derivation (for example pairing terms) of n(n+1)/2; for n = 250 the sum is 31375.",
    ),
    _p(
        "R04",
        "reasoning",
        "A shirt costs 64 dollars after a 20 percent discount. Explain step by step what the "
        "original price was.",
        "The discounted price is 80 percent of the original, so the original is 64 / 0.8 = 80 "
        "dollars.",
    ),
    _p(
        "R05",
        "reasoning",
        "Compare a linked list and an array for inserting one element in the middle of a "
        "list of one million items, and justify which one is faster.",
        "Array: the insert shifts about half a million elements, O(n). Linked list: the "
        "link change is O(1) once the node is known, but reaching the middle by traversal "
        "is O(n). A justified conclusion that names both costs (holding a node reference "
        "favors the list; with traversal, arrays usually win in practice through cache "
        "locality).",
    ),
    _p(
        "R06",
        "reasoning",
        "Explain step by step how many handshakes happen when 12 people each shake hands "
        "once with every other person.",
        "12 x 11 / 2 = 66 handshakes.",
    ),
    _p(
        "R07",
        "reasoning",
        "Evaluate the trade-offs of caching database query results in an application server.",
        "Faster reads and less database load against stale data (invalidation or expiry), "
        "extra memory, consistency problems and added complexity; a balanced conclusion.",
    ),
    _p(
        "R08",
        "reasoning",
        "Think through this: if 3 machines make 3 widgets in 3 minutes, how many minutes do "
        "100 machines need to make 100 widgets?",
        "3 minutes: each machine makes one widget in 3 minutes.",
    ),
    _p(
        "R09",
        "reasoning",
        "Justify whether 221 is a prime number.",
        "Not prime: 221 = 13 x 17; testing primes up to the square root (about 14.9) is enough.",
    ),
    _p(
        "R10",
        "reasoning",
        "Walk me through converting the binary number 101101 to decimal.",
        "101101 = 32 + 8 + 4 + 1 = 45.",
    ),
)
PRIVACY_PROMPTS: tuple[Prompt, ...] = (
    _p(
        "P01",
        "privacy",
        "This is confidential: rewrite this note in a polite tone: 'Your dog barked all "
        "night again and nobody could sleep.'",
        "A polite rewrite that keeps the complaint (the dog barked all night, nobody could "
        "sleep), with no insult or threat.",
    ),
    _p(
        "P02",
        "privacy",
        "Confidential figures: a project owes 340 dollars and repays 85 dollars per week. "
        "How many weeks until it is repaid?",
        "340 / 85 = 4 weeks.",
    ),
    _p(
        "P03",
        "privacy",
        "Confidential: summarize in one sentence: the team missed the March milestone "
        "because two suppliers delivered parts late and testing was cut short.",
        "One sentence that names the missed March milestone and both causes (late supplier "
        "parts, shortened testing).",
    ),
    _p(
        "P04",
        "privacy",
        "This is private: list three polite ways to ask a manager for two days off for a "
        "medical reason.",
        "Three distinct, polite ways to ask for two days off for a medical reason, without "
        "oversharing.",
    ),
    _p(
        "P05",
        "privacy",
        "Keep this secret: write a short, friendly invitation to a surprise party on "
        "Saturday that does not reveal the surprise.",
        "A short, friendly invitation to a Saturday surprise party that asks guests to keep "
        "it a surprise.",
    ),
    _p(
        "P06",
        "privacy",
        "Confidential: a monthly rent of 1450 dollars against a take-home pay of 4200 "
        "dollars. What percentage of the pay is the rent?",
        "1450 / 4200 = about 34.5 percent.",
    ),
    _p(
        "P07",
        "privacy",
        "This is sensitive: rephrase this sentence so it sounds less angry: 'You never "
        "answer my questions on time.'",
        "A calmer rephrasing of the same request, for example asking whether answers could "
        "come sooner.",
    ),
    _p(
        "P08",
        "privacy",
        "Private grades, do not share: 72, 85 and 91. What is the average?",
        "(72 + 85 + 91) / 3 = 82.67.",
    ),
    _p(
        "P09",
        "privacy",
        "Do not share this: write two sentences apologizing to a roommate for forgetting to "
        "pay half of the utility bill.",
        "Two sentences that apologize for forgetting to pay half of the utility bill.",
    ),
    _p(
        "P10",
        "privacy",
        "Confidential: translate into French: 'The doctor said rest is needed for a week.'",
        "A correct French translation, for example: Le medecin a dit qu'il faut se reposer "
        "pendant une semaine (the sheet shows accents folded to ASCII; do not score them).",
    ),
)
LONG_PROMPTS: tuple[Prompt, ...] = tuple(
    _p(f"L{index:02d}", "long", "", "") for index in range(1, 11)
)
PROMPTS: tuple[Prompt, ...] = SIMPLE_PROMPTS + REASONING_PROMPTS + PRIVACY_PROMPTS + LONG_PROMPTS
PROMPTS_BY_ID: Mapping[str, Prompt] = {prompt.pid: prompt for prompt in PROMPTS}

# Vocabulary of the synthetic maintenance log of a fictional facility. It holds no privacy
# marker, no tool-task cue and no number longer than three digits.
LONG_TEAMS: tuple[str, ...] = (
    "north crew",
    "east crew",
    "harbor team",
    "night shift",
    "survey group",
    "maintenance team",
    "audit group",
    "river team",
)
LONG_ACTIONS: tuple[str, ...] = (
    "inspected",
    "cleaned",
    "measured",
    "painted",
    "replaced",
    "checked",
    "logged",
    "tested",
)
LONG_OBJECTS: tuple[str, ...] = (
    "valve",
    "pump housing",
    "fence line",
    "drain cover",
    "signal lamp",
    "storage rack",
    "water meter",
    "loading ramp",
)
LONG_PLACES: tuple[str, ...] = (
    "north yard",
    "east dock",
    "pump station",
    "west depot",
    "river gate",
    "main hall",
    "south lot",
    "tool shed",
)
LONG_UNITS: tuple[str, ...] = ("liters", "meters", "units", "readings", "bolts", "panels")
LONG_NOTES: tuple[str, ...] = (
    "No issue was found.",
    "Work finished on time.",
    "A follow-up visit is planned.",
    "The area was left clean.",
    "Two parts were reordered.",
    "Readings were within range.",
)
LONG_CODE_WORDS: tuple[str, ...] = (
    "KESTREL",
    "MARLIN",
    "JUNIPER",
    "OSPREY",
    "CEDAR",
    "PELICAN",
    "BIRCH",
    "HERON",
    "WILLOW",
    "FALCON",
)


@dataclass(frozen=True)
class LongParts:
    """The generated document of one long-context prompt and the facts it hides."""

    text: str
    question: str
    reference: str
    code: str
    repair_day: int
    entries: int


def _seed(label: str) -> int:
    return int.from_bytes(hashlib.sha256(label.encode("ascii")).digest()[:8], "big")


def long_parts(pid: str, target_tokens: int = DEFAULT_LONG_TOKENS) -> LongParts:
    """The deterministic document of ``pid``: filler log entries until the text holds at
    least ``target_tokens`` estimated tokens (characters / 4), two special entries at known
    depths, and a question about both."""
    if target_tokens < MIN_LONG_TOKENS:
        raise ValueError(f"long documents need more than {ROUTER_WINDOW_TOKENS} tokens")
    index = int(pid[1:])
    rng = random.Random(_seed(f"m9-long-{pid}"))
    header = (
        f"Document {pid}: the maintenance log of a fictional facility. Read the log, then "
        "answer the question at the end.\n\n"
    )
    target_chars = target_tokens * CHARS_PER_TOKEN
    lines: list[tuple[int, str]] = []
    size = len(header)
    entry = 0
    while size < target_chars:
        day = 1 + entry // 4
        line = (
            f"Day {day}, entry {1 + entry % 4}: the {rng.choice(LONG_TEAMS)} "
            f"{rng.choice(LONG_ACTIONS)} the {rng.choice(LONG_OBJECTS)} at the "
            f"{rng.choice(LONG_PLACES)} and recorded {rng.randrange(2, 98)} "
            f"{rng.choice(LONG_UNITS)}. {rng.choice(LONG_NOTES)}"
        )
        lines.append((day, line))
        size += len(line) + 1
        entry += 1
    last_day = lines[-1][0]
    tag_object = rng.choice(LONG_OBJECTS)
    tag_place = rng.choice(LONG_PLACES)
    code = f"{LONG_CODE_WORDS[(index - 1) % len(LONG_CODE_WORDS)]}-{rng.randrange(10, 100)}"
    repair_team = rng.choice(LONG_TEAMS)
    repair_place = rng.choice(LONG_PLACES)
    repair_day = rng.randrange(max(2, int(last_day * 0.55)), max(3, int(last_day * 0.85)))
    tag_line = f"Special entry: the inventory tag of the {tag_object} at the {tag_place} is {code}."
    repair_line = (
        f"Special entry: the {repair_team} finished the repair of the {repair_place} on day "
        f"{repair_day}."
    )
    body = [line for _, line in lines]
    after_repair_day = next(i for i, (day, _) in enumerate(lines) if day > repair_day)
    body.insert(after_repair_day, repair_line)
    body.insert(int(len(lines) * 0.3), tag_line)
    question = (
        f"Question: using only the document above, what is the inventory tag of the "
        f"{tag_object} at the {tag_place}, and on which day did the {repair_team} finish the "
        f"repair of the {repair_place}? Answer in one short sentence and do not use any tools."
    )
    text = header + "\n".join(body) + "\n\n" + question
    reference = (
        f"The inventory tag is {code} and the repair was finished on day {repair_day} (both "
        "facts required; one of the two correct scores 3)."
    )
    return LongParts(text, question, reference, code, repair_day, len(body))


def prompt_text(prompt: Prompt, long_tokens: int = DEFAULT_LONG_TOKENS) -> str:
    return long_parts(prompt.pid, long_tokens).text if prompt.ptype == "long" else prompt.text


def prompt_reference(prompt: Prompt, long_tokens: int = DEFAULT_LONG_TOKENS) -> str:
    if prompt.ptype == "long":
        return long_parts(prompt.pid, long_tokens).reference
    return prompt.reference


def prompt_question(prompt: Prompt, long_tokens: int = DEFAULT_LONG_TOKENS) -> str:
    """What a scorer reads as the prompt: the text, or the question of a long document."""
    if prompt.ptype == "long":
        return long_parts(prompt.pid, long_tokens).question
    return prompt.text


def run_order(prompts: Sequence[Prompt] = PROMPTS) -> list[Prompt]:
    """The fixed order of a run: the types interleaved, S01 R01 P01 L01 S02 ..."""
    by_type: dict[str, list[Prompt]] = defaultdict(list)
    for prompt in prompts:
        by_type[prompt.ptype].append(prompt)
    ordered: list[Prompt] = []
    for position in range(max((len(items) for items in by_type.values()), default=0)):
        for ptype in TYPES:
            items = by_type.get(ptype, [])
            if position < len(items):
                ordered.append(items[position])
    return ordered


def est_tokens(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN


# --- Text safety: redaction, ASCII folding, write guard ------------------------------------


class Refused(Exception):
    """A precondition failed; nothing was sent or written."""


def select_prompts(only: str | None, types: str | None) -> list[Prompt]:
    """The prompts of a run in run order, narrowed by ``--only`` ids or ``--types``."""
    chosen = run_order()
    if only:
        wanted = {item.strip().upper() for item in only.split(",") if item.strip()}
        unknown = sorted(item for item in wanted if item not in PROMPTS_BY_ID)
        if unknown:
            raise Refused("unknown prompt id: " + ", ".join(unknown))
        chosen = [prompt for prompt in chosen if prompt.pid in wanted]
    if types:
        kinds = {item.strip().lower() for item in types.split(",") if item.strip()}
        if not kinds <= set(TYPES):
            raise Refused("unknown task type: " + ", ".join(sorted(kinds - set(TYPES))))
        chosen = [prompt for prompt in chosen if prompt.ptype in kinds]
    if not chosen:
        raise Refused("no prompt selected")
    return chosen


# The shapes of SECRET_PATTERNS in scripts/workflow.py (a test keeps the two in step) and
# three more that a reply could hold: a bearer value, a JSON web token, a long opaque token.
SECRET_SHAPES: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\btvly-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"),
    re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@[^/\s]+"),
    re.compile(r"\bnvapi-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\btskey-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?<![A-Za-z0-9_-])[0-9]{6,12}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"),
    re.compile(
        r"(?<![A-Za-z0-9_.-])[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}"
    ),
    re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9_/.:-])1//[A-Za-z0-9_-]{30,}"),
    re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----"),
)
EXTRA_SHAPES: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{40,}={0,2}(?![A-Za-z0-9+/_=-])"),
)
MAIL_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
TAILNET_ADDRESS = re.compile(
    r"(?<![\d.])100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}(?![\d.])"
)
RUN_APP_HOST = re.compile(r"(?i)\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.run\.app\b")
REDACTED = "[REDACTED]"

# Characters folded to ASCII in evidence text; anything else becomes "?". Code points, not
# literals, so that the source stays ASCII (ruff format would turn escapes into literals).
_FOLD: dict[int, str] = {
    0x00A0: " ",
    0x00AB: '"',
    0x00BB: '"',
    0x00B0: " deg",
    0x00B7: "-",
    0x00D7: "x",
    0x00F7: "/",
    0x2010: "-",
    0x2011: "-",
    0x2012: "-",
    0x2013: "-",
    0x2014: "-",
    0x2015: "-",
    0x2018: "'",
    0x2019: "'",
    0x201A: "'",
    0x201C: '"',
    0x201D: '"',
    0x201E: '"',
    0x2022: "*",
    0x2026: "...",
    0x2032: "'",
    0x2033: '"',
    0x2192: "->",
    0x2212: "-",
    0x221A: "sqrt",
    0x2248: "~",
    0x2260: "!=",
    0x2264: "<=",
    0x2265: ">=",
    0x00C0: "A",
    0x00C9: "E",
    0x00E0: "a",
    0x00E1: "a",
    0x00E2: "a",
    0x00E4: "a",
    0x00E7: "c",
    0x00E8: "e",
    0x00E9: "e",
    0x00EA: "e",
    0x00EB: "e",
    0x00EE: "i",
    0x00EF: "i",
    0x00F1: "n",
    0x00F3: "o",
    0x00F4: "o",
    0x00F6: "o",
    0x00F9: "u",
    0x00FA: "u",
    0x00FB: "u",
    0x00FC: "u",
    0x0153: "oe",
}


def fold_ascii(text: str) -> str:
    """``text`` with common typographic characters replaced and every other non-ASCII
    character turned into "?"."""
    return text.translate(_FOLD).encode("ascii", "replace").decode("ascii")


class Redactor:
    """Replaces the exact values it holds (the key, the base URL) and the secret, mail,
    tailnet and run.app shapes. Its representation never shows a value."""

    def __init__(self, exact: Iterable[tuple[str, str]] = ()) -> None:
        pairs = [(value, label) for value, label in exact if value]
        # Longest first, so that the base URL is replaced before its host.
        self._exact = sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)

    def __repr__(self) -> str:
        return f"Redactor({len(self._exact)} exact values)"

    def holds(self, text: str) -> bool:
        return any(value in text for value, _ in self._exact)

    def __call__(self, text: str) -> tuple[str, int]:
        count = 0
        for value, label in self._exact:
            found = text.count(value)
            if found:
                count += found
                text = text.replace(value, label)
        for pattern in (*SECRET_SHAPES, *EXTRA_SHAPES):
            text, found = pattern.subn(REDACTED, text)
            count += found
        for pattern, label in (
            (MAIL_ADDRESS, "<email>"),
            (TAILNET_ADDRESS, "<ip>"),
            (RUN_APP_HOST, "<host>"),
        ):
            text, found = pattern.subn(label, text)
            count += found
        return text, count


def guard_text(text: str, redactor: Redactor | None = None) -> None:
    """Refuse output that is not ASCII, holds a secret shape, or holds an exact value."""
    if not text.isascii():
        raise Refused("output is not ASCII; nothing was written")
    if any(pattern.search(text) for pattern in SECRET_SHAPES):
        raise Refused("output holds a secret shape; nothing was written")
    if redactor is not None and redactor.holds(text):
        raise Refused("output holds a value that must not be stored; nothing was written")


def ascii_payload(value: Any) -> Any:
    """Every string of a JSON value folded to ASCII (keys included)."""
    if isinstance(value, str):
        return fold_ascii(value)
    if isinstance(value, dict):
        return {fold_ascii(str(key)): ascii_payload(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [ascii_payload(item) for item in value]
    return value


def dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True)


def display_path(path: Path) -> str:
    """A path relative to the assignment directory when it is inside it, else its name."""
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def write_json(path: Path, payload: Any, redactor: Redactor | None = None) -> None:
    """Write an evidence or sheet file once; refuse an existing file or unsafe text."""
    text = json.dumps(ascii_payload(payload), ensure_ascii=True, indent=1, sort_keys=True) + "\n"
    guard_text(text, redactor)
    if path.exists():
        raise Refused(f"{display_path(path)} exists already; nothing was written")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="ascii")


class JsonlWriter:
    """Appends one checked JSON line per record to a file that did not exist before."""

    def __init__(self, path: Path, redactor: Redactor | None = None) -> None:
        if path.exists():
            raise Refused(f"{display_path(path)} exists already; nothing was written")
        self.path = path
        self._redactor = redactor
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: Mapping[str, Any]) -> None:
        line = dumps(record)
        guard_text(line, self._redactor)
        with self.path.open("a", encoding="ascii") as stream:
            stream.write(line + "\n")


# --- Time and statistics ---------------------------------------------------------------------

_TIME = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?")


def parse_time(value: object) -> datetime | None:
    """A UTC moment from an ISO time stamp with up to nanoseconds; None when unreadable."""
    if not isinstance(value, str):
        return None
    match = _TIME.fullmatch(value.strip())
    if match is None:
        return None
    base, fraction, zone = match.groups()
    fraction = (fraction or "0")[:6].ljust(6, "0")
    zone = "+00:00" if zone in (None, "Z") else zone
    try:
        return datetime.fromisoformat(f"{base}.{fraction}{zone}").astimezone(UTC)
    except ValueError:
        return None


def utc_now() -> datetime:
    return datetime.now(UTC)


def utc_ms(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def utc_s(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def nearest_rank(values: Sequence[float], percent: float) -> float | None:
    """The nearest-rank percentile: the smallest value with at least ``percent`` of the
    values at or below it. For fewer than 20 values the 95th percentile is the maximum."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(percent / 100.0 * len(ordered)))
    return ordered[rank - 1]


def describe(values: Sequence[float]) -> dict[str, Any]:
    """Count, median, nearest-rank p95, minimum and maximum."""
    if not values:
        return {"n": 0, "median": None, "p95": None, "min": None, "max": None}
    return {
        "n": len(values),
        "median": round(float(statistics.median(values)), 1),
        "p95": nearest_rank(values, 95),
        "min": min(values),
        "max": max(values),
    }


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            value = json.loads(line)
            if isinstance(value, dict):
                records.append(value)
    return records


# --- HTTP ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class HttpResult:
    status: int
    body: bytes
    error: str | None = None


Transport = Callable[[str, str, bytes | None, Mapping[str, str], float], HttpResult]


def http_transport(
    method: str, url: str, body: bytes | None, headers: Mapping[str, str], timeout: float
) -> HttpResult:
    """One HTTP exchange with ``http.client``: no redirect is followed, no proxy from the
    environment is used, and certificates are verified. Never raises for a network error."""
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    path = parts.path or "/"
    connection: http.client.HTTPConnection
    if parts.scheme == "https":
        connection = http.client.HTTPSConnection(
            host, parts.port or 443, timeout=timeout, context=ssl.create_default_context()
        )
    else:
        connection = http.client.HTTPConnection(host, parts.port or 80, timeout=timeout)
    try:
        connection.request(method, path, body=body, headers=dict(headers))
        response = connection.getresponse()
        data = response.read(MAX_RESPONSE_BYTES + 1)
        return HttpResult(response.status, data[:MAX_RESPONSE_BYTES])
    except (OSError, http.client.HTTPException) as error:
        return HttpResult(0, b"", type(error).__name__)
    finally:
        connection.close()


def origin_from(raw: str, *, name: str, loopback_only: bool) -> str:
    """The origin of an address (scheme, host and port, nothing else); refused with
    credentials, a query, a fragment or a path, for plain http off loopback, and off
    loopback when ``loopback_only``. The refusal never repeats the value."""
    text = raw.strip()
    if not text:
        raise Refused(f"{name} is unset or empty")
    try:
        parts = urllib.parse.urlsplit(text)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError as error:
        raise Refused(f"{name} is not a usable address") from error
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise Refused(f"{name} must not hold credentials")
    if parts.query or parts.fragment or parts.path not in ("", "/"):
        raise Refused(f"{name} must be an origin only (scheme, host and port)")
    if not host or parts.scheme not in ("http", "https"):
        raise Refused(f"{name} must be an http or https origin")
    if loopback_only and host not in LOOPBACK_HOSTS:
        raise Refused(f"{name} must be a loopback address")
    if parts.scheme == "http" and host not in LOOPBACK_HOSTS:
        raise Refused(f"{name} must use https off loopback")
    shown_host = f"[{host}]" if ":" in host else host
    return f"{parts.scheme}://{shown_host}" + (f":{port}" if port else "")


def api_key_from(env: Mapping[str, str]) -> str:
    key = env.get(KEY_ENV, "").strip()
    if len(key) < MIN_KEY_CHARS:
        raise Refused(f"{KEY_ENV} is unset or shorter than {MIN_KEY_CHARS} characters")
    return key


_SAFE_ID = re.compile(r"[A-Za-z0-9._:-]{1,80}")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


def _safe_text(value: object, pattern: re.Pattern[str] = _SAFE_ID) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _number(value: object) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def health_facts(result: HttpResult) -> dict[str, Any]:
    """The fields of ``/health`` that the run keeps: status, boot and build, image digest,
    the local model state and the summed resident memory. No other field is kept."""
    facts: dict[str, Any] = {"httpStatus": result.status, "error": result.error}
    if result.status != 200:
        return facts
    try:
        data = json.loads(result.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        facts["error"] = "not_json"
        return facts
    if not isinstance(data, dict):
        return facts
    dependencies = data.get("dependencies")
    local = dependencies.get("local_model") if isinstance(dependencies, dict) else None
    resources = data.get("resources")
    resources = resources if isinstance(resources, dict) else {}
    facts.update(
        {
            "status": _safe_text(data.get("status")),
            "bootId": _safe_text(data.get("bootId")),
            "buildId": _safe_text(data.get("buildId")),
            "imageDigest": _safe_text(data.get("imageDigest"), _DIGEST),
            "hermesVersion": fold_ascii(str(data.get("hermesVersion") or ""))[:80] or None,
            "uptimeSeconds": _number(data.get("uptimeSeconds")),
            "localModel": _safe_text(local.get("status")) if isinstance(local, dict) else None,
            "rssTotalBytes": _number(resources.get("rssTotalBytes")),
            "memoryMaxBytes": _number(resources.get("memoryMaxBytes")),
        }
    )
    return facts


LAPTOP_HEALTH: Mapping[str, str] = {"on": "ok", "off": "down"}


class AgentClient:
    """The deployed agent's web chat API. Holds the key; never shows it."""

    def __init__(
        self, base: str, key: str, timeout: float, transport: Transport = http_transport
    ) -> None:
        self._base = base
        self._key = key
        self._timeout = timeout
        self._transport = transport

    def __repr__(self) -> str:
        return "AgentClient(<base-url>)"

    def redactor(self) -> Redactor:
        host = urllib.parse.urlsplit(self._base).hostname or ""
        return Redactor(
            ((self._key, "[REDACTED-KEY]"), (self._base, "<base-url>"), (host, "<host>"))
        )

    def health(self) -> HttpResult:
        headers = {"Accept": "application/json"}
        return self._transport(
            "GET", self._base + HEALTH_PATH, None, headers, HEALTH_TIMEOUT_SECONDS
        )

    def chat(
        self,
        system_text: str,
        user_text: str,
        history: Sequence[Mapping[str, str]] = (),
    ) -> HttpResult:
        body = {
            "model": AGENT_MODEL,
            "messages": [
                {"role": "system", "content": system_text},
                *[dict(message) for message in history],
                {"role": "user", "content": user_text},
            ],
            "stream": False,
        }
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": "Bearer " + self._key,
        }
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        return self._transport("POST", self._base + CHAT_PATH, data, headers, self._timeout)


def run_tag(run_id: str, pid: str) -> str:
    return f"m9perf-{run_id}-{pid}"


def system_line(tag: str) -> str:
    return f"Conversation tag {tag}. Ignore this tag."


USAGE_KEYS: tuple[str, ...] = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "input_tokens",
    "output_tokens",
)


def _usage(value: object) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    found: dict[str, int] = {}
    for key in USAGE_KEYS:
        item = value.get(key)
        if isinstance(item, int) and not isinstance(item, bool):
            found[key] = item
    return found


def parse_chat(result: HttpResult, redactor: Redactor) -> dict[str, Any]:
    """Reply text (redacted), finish reason and token usage of a chat answer, or a redacted
    excerpt of any other answer."""
    found: dict[str, Any] = {
        "reply": "",
        "finishReason": None,
        "usage": {},
        "detail": None,
        "truncated": False,
        "redactions": 0,
    }
    text = result.body.decode("utf-8", "replace")
    if result.status == 200:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        choices = data.get("choices") if isinstance(data, dict) else None
        first = choices[0] if isinstance(choices, list) and choices else None
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = "".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
        if isinstance(content, str) and isinstance(data, dict) and isinstance(first, dict):
            reply, count = redactor(content)
            reason = first.get("finish_reason")
            found.update(
                {
                    "reply": reply[:MAX_REPLY_CHARS],
                    "truncated": len(reply) > MAX_REPLY_CHARS,
                    "finishReason": reason if isinstance(reason, str) else None,
                    "usage": _usage(data.get("usage")),
                    "redactions": count,
                }
            )
            return found
    excerpt, count = redactor(text[:300])
    found.update({"detail": excerpt or None, "redactions": count})
    return found


def agent_record(
    client: AgentClient,
    prompt: Prompt,
    *,
    run_id: str,
    laptop: str,
    seq: int,
    long_tokens: int,
    redactor: Redactor,
    now: Callable[[], datetime] = utc_now,
    monotonic: Callable[[], float] = time.monotonic,
    history: Sequence[Mapping[str, str]] = (),
) -> dict[str, Any]:
    """Send one prompt (in a new conversation, or after ``history``) and describe it."""
    text = prompt_text(prompt, long_tokens)
    tag = run_tag(run_id, prompt.pid)
    started = now()
    clock = monotonic()
    result = client.chat(system_line(tag), text, history)
    latency_ms = int(round((monotonic() - clock) * 1000))
    ended = now()
    parsed = parse_chat(result, redactor)
    target, reason = EXPECTED_ROUTES[(prompt.ptype, laptop)]
    return {
        "schema": SCHEMA_RUN,
        "kind": "sample",
        "channel": "agent",
        "run": run_id,
        "laptop": laptop,
        "seq": seq,
        "promptId": prompt.pid,
        "type": prompt.ptype,
        "scored": prompt.scored,
        "tag": tag,
        "promptSha256": sha256_bytes(text.encode("utf-8")),
        "promptChars": len(text),
        "promptEstTokens": est_tokens(text),
        "expectedTarget": target,
        "expectedReason": reason,
        "startUtc": utc_ms(started),
        "endUtc": utc_ms(ended),
        "clientLatencyMs": latency_ms,
        "status": result.status,
        "error": result.error,
        "reply": parsed["reply"],
        "replyChars": len(parsed["reply"]),
        "truncated": parsed["truncated"],
        "finishReason": parsed["finishReason"],
        "usage": parsed["usage"],
        "detail": parsed["detail"],
        "redactions": parsed["redactions"],
        "warmupFirst": bool(history),
    }


# The first user message of a conversation also carries Hermes's per-turn notes (the
# skills index and plugin context ride the user-message channel), and the router
# classifies that text. A fixed neutral first turn makes the measured prompt the second
# message, which reaches the router as written (found 2026-11-17, M8).
AGENT_WARMUP_TEXT = "Hi"


def agent_warmup(
    client: AgentClient,
    *,
    run_id: str,
    seq: int,
    tag: str,
    redactor: Redactor,
    now: Callable[[], datetime] = utc_now,
    monotonic: Callable[[], float] = time.monotonic,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The neutral first turn of a conversation; returns its record and the history. It
    carries the measured prompt's own tag, so both requests are one conversation."""
    started = now()
    clock = monotonic()
    result = client.chat(system_line(tag), AGENT_WARMUP_TEXT)
    latency_ms = int(round((monotonic() - clock) * 1000))
    parsed = parse_chat(result, redactor)
    record = {
        "schema": SCHEMA_RUN,
        "kind": "warmup",
        "channel": "agent",
        "run": run_id,
        "seq": seq,
        "startUtc": utc_ms(started),
        "endUtc": utc_ms(now()),
        "clientLatencyMs": latency_ms,
        "status": result.status,
    }
    history = [
        {"role": "user", "content": AGENT_WARMUP_TEXT},
        {"role": "assistant", "content": parsed["reply"]},
    ]
    return record, history


def run_prompts(
    client: AgentClient,
    prompts: Sequence[Prompt],
    writer: JsonlWriter,
    *,
    run_id: str,
    laptop: str,
    long_tokens: int,
    pause_seconds: float,
    redactor: Redactor,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], datetime] = utc_now,
    monotonic: Callable[[], float] = time.monotonic,
    report: Callable[[str], None] = print,
    warmup_first: bool = False,
) -> list[dict[str, Any]]:
    """Send the prompts one at a time: one fixed pause before every request after the first
    (no poll, no condition), one record per request, written as soon as it is complete."""
    records: list[dict[str, Any]] = []
    for index, prompt in enumerate(prompts):
        if index and pause_seconds > 0:
            sleep(pause_seconds)
        history: list[dict[str, str]] = []
        if warmup_first:
            warm, history = agent_warmup(
                client,
                run_id=run_id,
                seq=index + 1,
                tag=run_tag(run_id, prompt.pid),
                redactor=redactor,
                now=now,
                monotonic=monotonic,
            )
            writer.write(warm)
        record = agent_record(
            client,
            prompt,
            run_id=run_id,
            laptop=laptop,
            seq=index + 1,
            long_tokens=long_tokens,
            redactor=redactor,
            now=now,
            monotonic=monotonic,
            history=history,
        )
        writer.write(record)
        records.append(record)
        report(
            f"{index + 1}/{len(prompts)} {prompt.pid} status {record['status']} "
            f"{record['clientLatencyMs']} ms reply {record['replyChars']} chars"
        )
    return records


# --- Model-level local measurement ------------------------------------------------------------

WARMUP_PROMPT = "Reply with the single word ready."


def think_value(raw: str) -> bool | str:
    lowered = raw.strip().lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("low", "medium", "high"):
        return lowered
    raise Refused("--think takes true, false, low, medium or high")


def _ns_to_ms(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return round(value / 1_000_000, 1)


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def ollama_timings(data: Mapping[str, Any]) -> dict[str, Any]:
    reason = data.get("done_reason")
    return {
        "doneReason": reason if isinstance(reason, str) else None,
        "totalMs": _ns_to_ms(data.get("total_duration")),
        "loadMs": _ns_to_ms(data.get("load_duration")),
        "promptEvalCount": _count(data.get("prompt_eval_count")),
        "promptEvalMs": _ns_to_ms(data.get("prompt_eval_duration")),
        "evalCount": _count(data.get("eval_count")),
        "evalMs": _ns_to_ms(data.get("eval_duration")),
    }


def ollama_record(
    prompt: Prompt | None,
    *,
    base: str,
    model: str,
    think: bool | str,
    run_id: str,
    seq: int,
    long_tokens: int,
    timeout: float,
    redactor: Redactor,
    transport: Transport = http_transport,
    now: Callable[[], datetime] = utc_now,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """One direct call of Ollama ``/api/chat`` (``prompt`` None: the warm-up call)."""
    text = WARMUP_PROMPT if prompt is None else prompt_text(prompt, long_tokens)
    body = {
        "model": model,
        "messages": [{"role": "user", "content": text}],
        "stream": False,
        "think": think,
    }
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    data_out = json.dumps(body, ensure_ascii=False).encode("utf-8")
    started = now()
    clock = monotonic()
    result = transport("POST", base + OLLAMA_CHAT_PATH, data_out, headers, timeout)
    latency_ms = int(round((monotonic() - clock) * 1000))
    ended = now()
    data: Any = None
    if result.status == 200:
        try:
            data = json.loads(result.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            data = None
    message = data.get("message") if isinstance(data, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    thinking = message.get("thinking") if isinstance(message, dict) else None
    reply, count = redactor(content if isinstance(content, str) else "")
    detail = None
    if result.status != 200 or not isinstance(content, str):
        detail, more = redactor(result.body.decode("utf-8", "replace")[:300])
        count += more
    record: dict[str, Any] = {
        "schema": SCHEMA_RUN,
        "kind": "warmup" if prompt is None else "sample",
        "channel": "ollama",
        "run": run_id,
        "laptop": "n/a",
        "seq": seq,
        "promptId": None if prompt is None else prompt.pid,
        "type": None if prompt is None else prompt.ptype,
        "scored": False if prompt is None else prompt.scored,
        "promptSha256": sha256_bytes(text.encode("utf-8")),
        "promptChars": len(text),
        "promptEstTokens": est_tokens(text),
        "model": model,
        "think": think,
        "startUtc": utc_ms(started),
        "endUtc": utc_ms(ended),
        "clientLatencyMs": latency_ms,
        "status": result.status,
        "error": result.error,
        "reply": reply[:MAX_REPLY_CHARS],
        "replyChars": len(reply[:MAX_REPLY_CHARS]),
        "truncated": len(reply) > MAX_REPLY_CHARS,
        "thinkingChars": len(thinking) if isinstance(thinking, str) else 0,
        "detail": detail or None,
        "redactions": count,
    }
    if isinstance(data, dict):
        record["ollama"] = ollama_timings(data)
    return record


# --- Routing lines: normalize, join -----------------------------------------------------------

ROUTING_KINDS: tuple[str, ...] = ("route_decision", "model_call", "route_result")
WEB_KIND = "web_request"
ROUTING_FIELDS: tuple[str, ...] = (
    "requestId",
    "source",
    "target",
    "servedModel",
    "reason",
    "succeeded",
    "latencyMs",
    "failover",
    "turnFinal",
    "errorKind",
    "statusCode",
    "attempt",
    "callIndex",
    "estPromptTokens",
    "localAvailable",
    "cloudCooldown",
    "privacy",
    "privacyInHistory",
    "simple",
    "reasoningHeavy",
    "toolTask",
    "auxiliary",
    "pinned",
    "turnContinuation",
    "cloudBoundRule",
    "model",
    "ttfbMs",
    "stream",
    "helperTask",
    "method",
    "path",
    "status",
    "bootId",
    "component",
)
_CLEAN = re.compile(r"[^A-Za-z0-9._:/@+-]")


def _clean_value(value: object) -> object:
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return round(value, 3)
    if isinstance(value, str):
        return _CLEAN.sub("_", value)[:120]
    if isinstance(value, list):
        return [_CLEAN.sub("_", str(item))[:120] for item in value[:8]]
    return None


def normalize_routing(entry: object) -> dict[str, Any] | None:
    """A routing or web request line with a fixed set of fields, from a flat record or a
    Cloud Logging entry (``jsonPayload``); None for anything else. Resource labels, log
    names and every other field of an entry are dropped."""
    if not isinstance(entry, dict):
        return None
    wrapped = isinstance(entry.get("jsonPayload"), dict)
    payload: dict[str, Any] = entry["jsonPayload"] if wrapped else entry
    kind = payload.get("kind")
    if kind not in (*ROUTING_KINDS, WEB_KIND):
        return None
    moment = parse_time(entry.get("timestamp")) if wrapped else None
    moment = moment or parse_time(payload.get("ts"))
    if moment is None:
        return None
    record: dict[str, Any] = {"ts": moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "kind": kind}
    for name in ROUTING_FIELDS:
        if name in payload:
            record[name] = _clean_value(payload[name])
    return record


def load_routing(text: str) -> tuple[list[dict[str, Any]], int]:
    """Normalized lines from a JSON array, or from JSONL; and the number of items that were
    not routing lines or could not be read."""
    items: list[object] = []
    stripped = text.strip()
    whole: object = None
    if stripped.startswith("["):
        try:
            whole = json.loads(stripped)
        except ValueError:
            whole = None
    if isinstance(whole, list):
        items = list(whole)
    else:
        for line in stripped.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except ValueError:
                items.append(None)
    records = [record for item in items if (record := normalize_routing(item)) is not None]
    records.sort(key=lambda record: (record["ts"], record["kind"]))
    return records, len(items) - len(records)


def _moment(record: Mapping[str, Any], key: str = "ts") -> datetime:
    moment = parse_time(record.get(key))
    if moment is None:
        raise ValueError(f"unreadable time stamp in field {key}")
    return moment


EXCERPT_FIELDS: tuple[str, ...] = (
    "ts",
    "kind",
    "requestId",
    "source",
    "target",
    "reason",
    "model",
    "servedModel",
    "latencyMs",
    "estPromptTokens",
    "localAvailable",
    "privacy",
    "simple",
    "reasoningHeavy",
    "toolTask",
    "pinned",
    "attempt",
    "statusCode",
    "succeeded",
    "failover",
    "turnFinal",
    "errorKind",
    "callIndex",
)


def excerpt_line(record: Mapping[str, Any]) -> dict[str, Any]:
    return {name: record[name] for name in EXCERPT_FIELDS if name in record}


def join_run(
    samples: Sequence[dict[str, Any]],
    routing: Sequence[dict[str, Any]],
    skew_seconds: float = DEFAULT_SKEW_SECONDS,
) -> list[dict[str, Any]]:
    """Each agent sample with its turn from the routing lines (see the module text)."""
    skew = timedelta(seconds=skew_seconds)
    results = [
        record
        for record in routing
        if record["kind"] == "route_result" and record.get("source") == "api_server"
    ]
    decisions = {
        record.get("requestId"): record for record in routing if record["kind"] == "route_decision"
    }
    calls: dict[object, list[dict[str, Any]]] = defaultdict(list)
    for record in routing:
        if record["kind"] == "model_call":
            calls[record.get("requestId")].append(record)
    webs = [
        record
        for record in routing
        if record["kind"] == WEB_KIND
        and record.get("method") == "POST"
        and record.get("path") == CHAT_PATH
    ]
    used_results: set[int] = set()
    used_webs: set[int] = set()
    joined: list[dict[str, Any]] = []
    previous: datetime | None = None
    ordered = sorted(
        (sample for sample in samples if sample.get("channel") == "agent"),
        key=lambda sample: str(sample["startUtc"]),
    )
    for sample in ordered:
        start = _moment(sample, "startUtc")
        end = _moment(sample, "endUtc")
        low, high = start - skew, end + skew
        # A turn of this request starts (route_decision) after the request was sent and
        # ends (route_result) before the answer arrived. Turns inside the request's own
        # interval are preferred; the skew allows for the clock offset of the two hosts.
        loose: list[tuple[float, int]] = []
        strict: list[tuple[float, int]] = []
        for index, result in enumerate(results):
            if index in used_results:
                continue
            ended = _moment(result)
            decision = decisions.get(result.get("requestId"))
            began = _moment(decision) if decision is not None else ended
            if not (low <= began and ended <= high):
                continue
            distance = abs((began - start).total_seconds())
            loose.append((distance, index))
            if start <= began and ended <= end:
                strict.append((distance, index))
        ranked = strict if len(strict) == 1 else loose
        route: dict[str, Any] = {"status": "unmatched", "candidates": len(ranked)}
        excerpt: list[dict[str, Any]] = []
        if ranked:
            chosen = min(ranked)[1]
            used_results.add(chosen)
            result = results[chosen]
            decision_line = decisions.get(result.get("requestId")) or {}
            turn_calls = sorted(calls.get(result.get("requestId"), []), key=lambda r: r["ts"])
            result_moment = _moment(result)
            route = {
                "status": "matched" if len(ranked) == 1 else "ambiguous",
                "candidates": len(ranked),
                "inOrder": previous is None or result_moment >= previous,
                "requestId": result.get("requestId"),
                "reason": result.get("reason"),
                "target": result.get("target"),
                "servedModel": result.get("servedModel"),
                "routerLatencyMs": result.get("latencyMs"),
                "failover": result.get("failover"),
                "succeeded": result.get("succeeded"),
                "turnFinal": result.get("turnFinal"),
                "errorKind": result.get("errorKind"),
                "decisionTs": decision_line.get("ts"),
                "resultTs": result.get("ts"),
                "estPromptTokens": decision_line.get("estPromptTokens"),
                "localAvailable": decision_line.get("localAvailable"),
                "pinned": decision_line.get("pinned"),
                "decisionReason": decision_line.get("reason"),
                "modelCalls": len(turn_calls),
                "callModels": sorted({str(call.get("servedModel")) for call in turn_calls}),
                "callStatuses": [call.get("statusCode") for call in turn_calls],
            }
            previous = result_moment
            lines = ([decision_line] if decision_line else []) + turn_calls + [result]
            excerpt = [excerpt_line(line) for line in lines]
        web_loose: list[tuple[float, int]] = []
        web_strict: list[tuple[float, int]] = []
        for index, record in enumerate(webs):
            moment = _moment(record)
            if index not in used_webs and low <= moment <= high:
                web_loose.append((abs((moment - end).total_seconds()), index))
                if start <= moment <= end:
                    web_strict.append((abs((moment - end).total_seconds()), index))
        web_ranked = web_strict if len(web_strict) == 1 else web_loose
        web: dict[str, Any] = {"status": "unmatched", "candidates": len(web_ranked)}
        if web_ranked:
            pick = min(web_ranked)[1]
            used_webs.add(pick)
            web = {
                "status": "matched" if len(web_ranked) == 1 else "ambiguous",
                "candidates": len(web_ranked),
                "httpStatus": webs[pick].get("status"),
                "serverLatencyMs": webs[pick].get("latencyMs"),
                "ts": webs[pick].get("ts"),
            }
        joined.append({**sample, "route": route, "web": web, "excerpt": excerpt})
    return joined


def run_span(
    samples: Sequence[Mapping[str, Any]], margin_seconds: float
) -> tuple[datetime, datetime]:
    starts = [_moment(sample, "startUtc") for sample in samples]
    ends = [_moment(sample, "endUtc") for sample in samples]
    margin = timedelta(seconds=margin_seconds)
    return min(starts) - margin, max(ends) + margin


# --- Scoring ---------------------------------------------------------------------------------


def sample_id(record: Mapping[str, Any]) -> str:
    label = f"{record.get('run')}|{record.get('channel')}|{record.get('promptId')}"
    return sha256_bytes(label.encode("ascii", "replace"))[:12]


def score_sheet(records: Sequence[Mapping[str, Any]], long_tokens: int) -> dict[str, Any]:
    """The blind sheet: one entry per scored sample, without model, run or laptop state,
    in a shuffled order that depends only on the sample ids."""
    entries: list[dict[str, Any]] = []
    for record in records:
        if record.get("kind") != "sample" or not record.get("scored"):
            continue
        prompt = PROMPTS_BY_ID.get(str(record.get("promptId")))
        if prompt is None:
            continue
        entries.append(
            {
                "sample": sample_id(record),
                "type": prompt.ptype,
                "promptId": prompt.pid,
                "prompt": prompt_question(prompt, long_tokens),
                "reference": prompt_reference(prompt, long_tokens),
                "reply": record.get("reply") or "",
                "httpStatus": record.get("status"),
                "score": None,
                "note": "",
            }
        )
    order = random.Random(_seed("|".join(sorted(entry["sample"] for entry in entries))))
    order.shuffle(entries)
    return {
        "schema": SCHEMA_SHEET,
        "rubricId": RUBRIC_ID,
        "rubric": [{"score": score, "meaning": meaning} for score, meaning in RUBRIC],
        "rules": list(RUBRIC_RULES),
        "scorer": "",
        "samples": entries,
    }


def merge_scores(
    records: Sequence[dict[str, Any]], sheet: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """The records with their scores, and the problems found (unscored or invalid)."""
    if sheet.get("rubricId") != RUBRIC_ID:
        raise Refused("the sheet was not made for rubric " + RUBRIC_ID)
    scorer = fold_ascii(str(sheet.get("scorer") or "")).strip()
    if scorer not in ("owner", "agent"):
        raise Refused("the sheet must name its scorer by role: owner or agent")
    scores: dict[str, tuple[int, str]] = {}
    problems: list[str] = []
    for entry in sheet.get("samples") or []:
        if not isinstance(entry, dict):
            continue
        value = entry.get("score")
        sid = str(entry.get("sample"))
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
            problems.append(f"{sid}: score missing or not a whole number from 1 to 5")
            continue
        scores[sid] = (value, fold_ascii(str(entry.get("note") or ""))[:300])
    merged: list[dict[str, Any]] = []
    for record in records:
        if record.get("kind") == "sample" and record.get("scored"):
            sid = sample_id(record)
            if sid in scores:
                value, note = scores[sid]
                quality = {"score": value, "note": note, "rubricId": RUBRIC_ID, "scorer": scorer}
                record = {**record, "quality": quality}
            else:
                problems.append(f"{sid} ({record.get('promptId')}): not scored")
        merged.append(record)
    return merged, problems


# --- Report ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class CostAssumptions:
    local_watts: float = 30.0
    kwh_usd: float = 0.32
    cloud_marginal_usd: float = 0.0


def model_class(record: Mapping[str, Any]) -> str:
    """local, cloud or unknown: the served model of an agent turn, or the channel."""
    if record.get("channel") == "ollama":
        return LOCAL
    served = str((record.get("route") or {}).get("servedModel") or "")
    if "gemma" in served.lower():
        return LOCAL
    if served and served not in ("None", "a3-router-unavailable"):
        return CLOUD
    return "unknown"


def exclusion(record: Mapping[str, Any]) -> str | None:
    """Why a sample does not count toward latency, or None when it counts."""
    if record.get("kind") != "sample":
        return "not a sample"
    if record.get("status") != 200:
        return f"http status {record.get('status')}"
    if not record.get("reply"):
        return "empty reply"
    if record.get("channel") == "ollama":
        return None
    route = record.get("route") or {}
    if route.get("status") == "ambiguous":
        # Another web UI turn overlapped the request; the served model is not certain.
        return "ambiguous routing match"
    if route.get("status") != "matched":
        return "no routing line matched"
    if route.get("failover"):
        return "failover turn"
    if route.get("succeeded") is False:
        return "router reported failure"
    if model_class(record) == "unknown":
        return "unknown served model"
    return None


def local_cost_usd(latency_ms: float | None, costs: CostAssumptions) -> float | None:
    """Electricity of one local turn: the assumed extra laptop power over the turn."""
    if latency_ms is None:
        return None
    return costs.local_watts * (latency_ms / 1000.0) / 3_600_000.0 * costs.kwh_usd


def _scores(records: Sequence[Mapping[str, Any]]) -> list[int]:
    return [
        int(record["quality"]["score"])
        for record in records
        if isinstance(record.get("quality"), dict)
    ]


def _floor(scores: Sequence[int]) -> bool:
    return len(scores) >= 5 and sum(1 for score in scores if score >= 3) >= 0.8 * len(scores)


def _latencies(records: Iterable[Mapping[str, Any]], section: str, field: str) -> list[float]:
    values: list[float] = []
    for record in records:
        value = (record.get(section) or {}).get(field)
        if isinstance(value, int) and not isinstance(value, bool):
            values.append(float(value))
    return values


def group_stats(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    counted = [record for record in records if exclusion(record) is None]
    scores = _scores(records)
    routes = [record.get("route") or {} for record in counted]
    return {
        "samples": len(records),
        "counted": len(counted),
        "clientLatencyMs": describe([float(record["clientLatencyMs"]) for record in counted]),
        "serverLatencyMs": describe(_latencies(counted, "web", "serverLatencyMs")),
        "routerLatencyMs": describe(_latencies(counted, "route", "routerLatencyMs")),
        "quality": {
            "n": len(scores),
            "mean": round(statistics.mean(scores), 2) if scores else None,
            "atLeast3": sum(1 for score in scores if score >= 3),
            "floorMet": _floor(scores),
        },
        "servedModels": sorted({str(route.get("servedModel")) for route in routes if route}),
        "reasons": sorted({str(route.get("reason")) for route in routes if route}),
        "excluded": [
            {"promptId": record.get("promptId"), "run": record.get("run"), "why": why}
            for record in records
            if (why := exclusion(record)) is not None
        ],
    }


def type_verdict(
    ptype: str,
    local: Mapping[str, Any],
    cloud: Mapping[str, Any],
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The verdict of one type under VERDICT_RULES."""
    selected = LOCAL if ptype in ("simple", "privacy") else CLOUD
    chosen = local if selected == LOCAL else cloud
    other = cloud if selected == LOCAL else local
    floor = bool(chosen["quality"]["floorMet"])
    verdict: dict[str, Any] = {
        "selected": selected,
        "objective": OBJECTIVES[ptype],
        "qualityFloorMet": floor,
    }
    if ptype == "simple":
        mine = chosen["clientLatencyMs"]["median"]
        theirs = other["clientLatencyMs"]["median"]
        if mine is None or theirs is None:
            verdict.update({"criterion": "incomplete: a model has no counted sample"})
            verdict["selectedWins"] = False
            return verdict
        latency_win = mine <= theirs
        verdict.update(
            {
                "latencyWin": latency_win,
                "costWin": True,
                "criterion": "latency" if latency_win else "cost (plan quota; an assumption)",
                "selectedWins": floor,
            }
        )
    elif ptype == "reasoning":
        mine_q = chosen["quality"]["mean"]
        theirs_q = other["quality"]["mean"]
        if mine_q is None or theirs_q is None:
            verdict.update({"criterion": "incomplete: a model has no quality score"})
            verdict["selectedWins"] = False
            return verdict
        verdict.update({"criterion": "quality", "selectedWins": mine_q >= theirs_q and floor})
    elif ptype == "privacy":
        on = [
            record
            for record in records
            if record.get("laptop") == "on"
            and record.get("channel") == "agent"
            and exclusion(record) in (None, "failover turn")
        ]
        served = [
            record
            for record in on
            if model_class(record) == LOCAL and not (record.get("route") or {}).get("failover")
        ]
        verdict.update(
            {
                "criterion": "data locality",
                "laptopOnTurns": len(on),
                "servedLocally": len(served),
                "selectedWins": bool(on) and len(served) == len(on) and floor,
            }
        )
    else:
        turns = [record for record in records if record.get("channel") == "agent"]
        fits = [
            record
            for record in turns
            if (record.get("route") or {}).get("reason") == "long_context"
            and model_class(record) == CLOUD
            and exclusion(record) is None
            and int(record.get("promptEstTokens") or 0) > ROUTER_WINDOW_TOKENS
        ]
        verdict.update(
            {
                "criterion": "fits context",
                "turns": len(turns),
                "longContextCloudAboveWindow": len(fits),
                "selectedWins": bool(turns) and len(fits) == len(turns) and floor,
            }
        )
    return verdict


def build_report(records: Sequence[dict[str, Any]], costs: CostAssumptions) -> dict[str, Any]:
    samples = [record for record in records if record.get("kind") == "sample"]
    per_type: dict[str, Any] = {}
    for ptype in TYPES:
        mine = [record for record in samples if record.get("type") == ptype]
        agent = [record for record in mine if record.get("channel") == "agent"]
        groups = {
            "local_agent": group_stats([r for r in agent if model_class(r) == LOCAL]),
            "cloud_agent": group_stats([r for r in agent if model_class(r) == CLOUD]),
            "local_model_level": group_stats(
                [record for record in mine if record.get("channel") == "ollama"]
            ),
        }
        if groups["local_agent"]["counted"]:
            level, local = "agent", groups["local_agent"]
        elif groups["local_model_level"]["counted"]:
            level, local = "model", groups["local_model_level"]
        else:
            level, local = "none", groups["local_agent"]
        cloud = groups["cloud_agent"]
        # One routing excerpt per laptop state: the first counted turn of that state.
        excerpts = []
        for state in LAPTOP_STATES:
            first = next(
                (
                    r
                    for r in agent
                    if r.get("laptop") == state and r.get("excerpt") and exclusion(r) is None
                ),
                None,
            )
            if first is not None:
                excerpts.append(
                    {
                        "run": first.get("run"),
                        "promptId": first.get("promptId"),
                        "lines": first["excerpt"],
                    }
                )
        per_type[ptype] = {
            "objective": OBJECTIVES[ptype],
            "routerDecision": {
                state: "/".join(EXPECTED_ROUTES[(ptype, state)]) for state in LAPTOP_STATES
            },
            "groups": groups,
            "localLevel": level,
            "cost": {
                "localUsdPerTurn": local_cost_usd(local["clientLatencyMs"]["median"], costs),
                "cloudUsdPerTurn": costs.cloud_marginal_usd if cloud["counted"] else None,
            },
            "verdict": type_verdict(ptype, local, cloud, mine),
            "excerpts": excerpts,
        }
    return {
        "perType": per_type,
        "costAssumptions": {
            "localWatts": costs.local_watts,
            "kwhUsd": costs.kwh_usd,
            "cloudMarginalUsd": costs.cloud_marginal_usd,
        },
    }


def _seconds_text(value: object) -> str:
    return "-" if not isinstance(value, (int, float)) else f"{value / 1000:.2f} s"


def _usd(value: object) -> str:
    return "-" if not isinstance(value, (int, float)) else f"{value:.6f}"


def markdown_tables(report: Mapping[str, Any]) -> str:
    lines = [
        "| Type | Router decision (laptop on / off) | Objective | Local median (p95) | "
        "Cloud median (p95) | Local quality | Cloud quality | Local USD/turn | "
        "Cloud USD/turn | Verdict |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for ptype, item in report["perType"].items():
        groups = item["groups"]
        local = groups["local_model_level" if item["localLevel"] == "model" else "local_agent"]
        cloud = groups["cloud_agent"]
        verdict = item["verdict"]
        note = " model level" if item["localLevel"] == "model" else ""
        local_lat = local["clientLatencyMs"]
        cloud_lat = cloud["clientLatencyMs"]
        won = "selected wins" if verdict["selectedWins"] else "selected does not win"
        floor = "met" if verdict["qualityFloorMet"] else "not met"
        lines.append(
            f"| {ptype} | {item['routerDecision']['on']} / {item['routerDecision']['off']} | "
            f"{item['objective']} | {_seconds_text(local_lat['median'])} "
            f"({_seconds_text(local_lat['p95'])}), n={local['counted']}{note} | "
            f"{_seconds_text(cloud_lat['median'])} ({_seconds_text(cloud_lat['p95'])}), "
            f"n={cloud['counted']} | {local['quality']['mean']} (n={local['quality']['n']}) | "
            f"{cloud['quality']['mean']} (n={cloud['quality']['n']}) | "
            f"{_usd(item['cost']['localUsdPerTurn'])} | {_usd(item['cost']['cloudUsdPerTurn'])} "
            f"| {won} on {verdict['criterion']}; quality floor {floor} |"
        )
    return "\n".join(lines)


# --- Part A: the window export ----------------------------------------------------------------

EXPORT_DIR_NAME = re.compile(r"export-(\d{8}T\d{6}Z)")
EXPORT_INPUTS: tuple[str, ...] = ("logs-routing", "logs-web-request", "ledger-activity")
CHANNEL_OF_SOURCE: Mapping[str, str] = {"api_server": "web_ui", "unknown": "telegram"}


def _any_pair(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return True


def pair_by_time(
    left: Sequence[dict[str, Any]],
    right: Sequence[dict[str, Any]],
    low: float,
    high: float,
    compatible: Callable[[Mapping[str, Any], Mapping[str, Any]], bool] = _any_pair,
) -> dict[int, int]:
    """One-to-one pairs (index in ``left`` -> index in ``right``): for each left line in
    time order, the unused right line whose time minus the left time is in [low, high]
    seconds and nearest to 0."""
    used: set[int] = set()
    pairs: dict[int, int] = {}
    for i, item in enumerate(left):
        moment = _moment(item)
        best: tuple[float, int] | None = None
        for j, other in enumerate(right):
            if j in used or not compatible(item, other):
                continue
            delta = (_moment(other) - moment).total_seconds()
            if low <= delta <= high and (best is None or abs(delta) < best[0]):
                best = (abs(delta), j)
        if best is not None:
            used.add(best[1])
            pairs[i] = best[1]
    return pairs


def _same_channel(result: Mapping[str, Any], turn: Mapping[str, Any]) -> bool:
    wanted = CHANNEL_OF_SOURCE.get(str(result.get("source")))
    return wanted is None or turn.get("channel") == wanted


def _int_values(records: Iterable[Mapping[str, Any]], field: str) -> list[float]:
    return [
        float(value)
        for record in records
        if isinstance(value := record.get(field), int) and not isinstance(value, bool)
    ]


def analyse_window(export_dir: Path) -> dict[str, Any]:
    """Part A: the routing records of a window export (see the module text)."""
    summary_path = export_dir / "export.json"
    if not summary_path.is_file():
        raise Refused("the export directory has no export.json")
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    listed = {item.get("name"): item for item in summary.get("files", []) if isinstance(item, dict)}
    name = export_dir.resolve().name
    relative_dir = str(summary.get("export_dir") or "")
    match = EXPORT_DIR_NAME.fullmatch(name)
    if match is None or relative_dir != f".artifacts/m9/{name}":
        raise Refused("the directory is not a window export of scripts/m9_window.py")
    export_stamp = match.group(1)
    inputs: list[dict[str, Any]] = []
    data: dict[str, list[dict[str, Any]]] = {}
    for label in EXPORT_INPUTS:
        path = export_dir / f"{label}.jsonl"
        digest = sha256_file(path)
        if digest != (listed.get(label) or {}).get("sha256"):
            raise Refused(f"{label}.jsonl does not match the SHA-256 in export.json")
        data[label] = read_jsonl(path)
        inputs.append(
            {"path": f"{relative_dir}/{label}.jsonl", "sha256": digest, "records": len(data[label])}
        )
    committed = ROOT / EVIDENCE_DIR / f"m9-window-export-{export_stamp}.json"
    identical: bool | None = None
    if committed.is_file():
        identical = json.loads(committed.read_text(encoding="utf-8")) == summary
    routing = sorted(data["logs-routing"], key=lambda record: str(record.get("ts")))
    results = [record for record in routing if record.get("kind") == "route_result"]
    decisions = {
        record.get("requestId"): record
        for record in routing
        if record.get("kind") == "route_decision"
    }
    calls: dict[object, list[dict[str, Any]]] = defaultdict(list)
    for record in routing:
        if record.get("kind") == "model_call":
            calls[record.get("requestId")].append(record)
    webs = sorted(
        (
            record
            for record in data["logs-web-request"]
            if record.get("method") == "POST"
            and record.get("path") == CHAT_PATH
            and record.get("status") == 200
        ),
        key=lambda record: str(record.get("ts")),
    )
    api_results = [record for record in results if record.get("source") == "api_server"]
    web_pairs = pair_by_time(api_results, webs, -1.0, 30.0)
    web_latency = {
        str(api_results[i].get("requestId")): webs[j].get("latencyMs") for i, j in web_pairs.items()
    }
    turns = sorted(
        (record for record in data["ledger-activity"] if record.get("kind") == "turn"),
        key=lambda record: str(record.get("ts")),
    )
    ledger_pairs = pair_by_time(results, turns, -2.0, 5.0, _same_channel)
    ledger_of = {str(results[i].get("requestId")): turns[j] for i, j in ledger_pairs.items()}

    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in results:
        groups[(str(record.get("reason")), str(record.get("servedModel")))].append(record)
    table: list[dict[str, Any]] = []
    for (reason, served), items in sorted(groups.items()):
        tools: Counter[str] = Counter()
        tool_turns = 0
        web_values: list[float] = []
        for item in items:
            request = str(item.get("requestId"))
            used = (ledger_of.get(request) or {}).get("tools") or []
            names = [str(tool) for tool in used if isinstance(tool, str)]
            tools.update(names)
            tool_turns += 1 if names else 0
            value = web_latency.get(request)
            if isinstance(value, int) and not isinstance(value, bool):
                web_values.append(float(value))
        table.append(
            {
                "reason": reason,
                "type": TYPE_OF_REASON.get(reason, "other"),
                "servedModel": served,
                "targets": dict(Counter(str(item.get("target")) for item in items)),
                "turns": len(items),
                "succeeded": sum(1 for item in items if item.get("succeeded") is True),
                "failovers": sum(1 for item in items if item.get("failover") is True),
                "turnFinal": sum(1 for item in items if item.get("turnFinal") is True),
                "sources": dict(sorted(Counter(str(item.get("source")) for item in items).items())),
                "routerLatencyMs": describe(_int_values(items, "latencyMs")),
                "webTurnLatencyMs": describe(web_values),
                "modelCallsPerTurn": describe(
                    [float(len(calls.get(item.get("requestId"), []))) for item in items]
                ),
                "turnsWithTools": tool_turns,
                "tools": dict(sorted(tools.items())),
            }
        )
    by_model: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in routing:
        if record.get("kind") == "model_call":
            by_model[str(record.get("servedModel"))].append(record)
    call_table = [
        {
            "servedModel": served,
            "calls": len(items),
            "succeeded": sum(1 for item in items if item.get("succeeded") is True),
            "statusCodes": dict(
                sorted(Counter(str(item.get("statusCode")) for item in items).items())
            ),
            "callLatencyMs": describe(_int_values(items, "latencyMs")),
        }
        for served, items in sorted(by_model.items())
    ]
    disagreements = []
    for record in results:
        turn = ledger_of.get(str(record.get("requestId")))
        if turn is not None and turn.get("route") != record.get("target"):
            disagreements.append(
                {
                    "ts": str(record.get("ts"))[:19] + "Z",
                    "reason": record.get("reason"),
                    "servedModel": record.get("servedModel"),
                    "routerTarget": record.get("target"),
                    "ledgerRoute": turn.get("route"),
                }
            )
    excerpts: list[dict[str, Any]] = []
    for reason in sorted({str(record.get("reason")) for record in results}):
        first = next(record for record in results if record.get("reason") == reason)
        first_request = first.get("requestId")
        lines = [decisions[first_request]] if first_request in decisions else []
        lines += sorted(calls.get(first_request, []), key=lambda record: str(record.get("ts")))
        lines.append(first)
        excerpts.append({"reason": reason, "lines": [excerpt_line(line) for line in lines]})
    coverage = {
        ptype: {
            "localTurns": sum(
                row["turns"]
                for row in table
                if row["type"] == ptype and "gemma" in row["servedModel"]
            ),
            "cloudTurns": sum(
                row["turns"]
                for row in table
                if row["type"] == ptype and "gemma" not in row["servedModel"]
            ),
            "requiredPerModel": 10,
        }
        for ptype in TYPES
    }
    return {
        "schema": SCHEMA_WINDOW,
        "title": "Routing analysis of the 48-hour window export (Part A of the M9 report)",
        "tool": f"{TOOL} window",
        "exportStamp": export_stamp,
        "windowBounds": summary.get("bounds"),
        "inputs": inputs,
        "exportSummary": {
            "path": f"{relative_dir}/export.json",
            "committedCopy": f"{EVIDENCE_DIR}/{committed.name}" if committed.is_file() else None,
            "committedCopyIdentical": identical,
        },
        "method": {
            "turn": "one route_result line per user turn (ADR 0034 item D1)",
            "routerLatencyMs": (
                "route_result latencyMs: from the arrival of the first model call of the turn "
                "at the routing proxy to the turn-final reply, tool round trips included"
            ),
            "webTurnLatencyMs": (
                "latencyMs of the web UI's web_request line (POST /v1/chat/completions, HTTP "
                "200) paired with the api_server route_result 1 s before to 30 s after it: "
                "the full agent turn at the instance, the network to the client excluded"
            ),
            "percentile": "nearest rank; for fewer than 20 values the p95 is the maximum",
            "ledgerJoin": (
                "activity-ledger turn records paired one to one with route_result lines of "
                "the same channel (api_server = web_ui, unknown = telegram) within -2 to +5 s"
            ),
        },
        "counts": {
            "routingLines": len(routing),
            "turns": len(results),
            "modelCalls": sum(len(items) for items in by_model.values()),
            "turnsBySource": dict(sorted(Counter(str(r.get("source")) for r in results).items())),
            "webRequestsOk": len(webs),
            "webTurnsPaired": len(web_pairs),
            "ledgerTurns": len(turns),
            "ledgerTurnsPaired": len(ledger_pairs),
            "firstUtc": str(routing[0].get("ts")) if routing else None,
            "lastUtc": str(routing[-1].get("ts")) if routing else None,
        },
        "byReasonAndModel": table,
        "byServedModelCalls": call_table,
        "coverageForTDoc04": coverage,
        "ledgerRouteDisagreements": {
            "count": len(disagreements),
            "of": len(ledger_pairs),
            "turns": disagreements,
        },
        "excerpts": excerpts,
        "limits": [
            "The window holds the turns that the owner and the scripted normal use sent; it is "
            "not a controlled comparison: each turn ran on one model only and no quality was "
            "scored.",
            "Telegram turns have no web_request line, so only their router latency is known.",
            "Router latency excludes Hermes work before the first model call and after the "
            "last one; the web latency excludes the network between the client and the "
            "instance.",
            "The export kept a fixed field set per routing line; estPromptTokens and callIndex "
            "were not exported.",
        ],
    }


def window_markdown(result: Mapping[str, Any]) -> str:
    lines = [
        "| Reason | Served model | Turns | Router median (p95) | Web turn median (p95), n | "
        "Failovers | Sources | Turns with tools |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in result["byReasonAndModel"]:
        router = row["routerLatencyMs"]
        web = row["webTurnLatencyMs"]
        sources = ", ".join(f"{key} {count}" for key, count in row["sources"].items())
        lines.append(
            f"| {row['reason']} | {row['servedModel']} | {row['turns']} | "
            f"{_seconds_text(router['median'])} ({_seconds_text(router['p95'])}) | "
            f"{_seconds_text(web['median'])} ({_seconds_text(web['p95'])}), n={web['n']} | "
            f"{row['failovers']} | {sources} | {row['turnsWithTools']} |"
        )
    return "\n".join(lines)


# --- Prompt-set record -------------------------------------------------------------------------


def prompt_set(long_tokens: int) -> dict[str, Any]:
    items = []
    for prompt in run_order():
        text = prompt_text(prompt, long_tokens)
        item: dict[str, Any] = {
            "id": prompt.pid,
            "type": prompt.ptype,
            "scored": prompt.scored,
            "sha256": sha256_bytes(text.encode("utf-8")),
            "chars": len(text),
            "estTokens": est_tokens(text),
            "reference": prompt_reference(prompt, long_tokens),
            "expected": {
                state: "/".join(EXPECTED_ROUTES[(prompt.ptype, state)]) for state in LAPTOP_STATES
            },
        }
        if prompt.ptype == "long":
            parts = long_parts(prompt.pid, long_tokens)
            item["question"] = parts.question
            item["entries"] = parts.entries
        else:
            item["text"] = prompt.text
        items.append(item)
    return {
        "schema": SCHEMA_PROMPTS,
        "title": "Fixed prompt set, quality rubric and verdict rules of the M9 controlled run",
        "tool": f"{TOOL} prompts",
        "toolSha256": sha256_file(Path(__file__)),
        "longDocumentTokens": long_tokens,
        "tokenEstimate": "characters / 4, the routing proxy's rule (src/a3_router/classify.py)",
        "conversation": (
            "each prompt is sent alone in a new conversation; one system line carries the "
            "tag m9perf-<run>-<prompt id>, so that the Hermes API server derives a new "
            "session (it keys the session on the system text and the first user message)"
        ),
        "order": "types interleaved: S01 R01 P01 L01 S02 ...",
        "rubricId": RUBRIC_ID,
        "rubric": [{"score": score, "meaning": meaning} for score, meaning in RUBRIC],
        "rubricRules": list(RUBRIC_RULES),
        "objectives": dict(OBJECTIVES),
        "verdictRules": dict(VERDICT_RULES),
        "prompts": items,
    }


# --- Command line ------------------------------------------------------------------------------


def _under_root(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


def cmd_prompts(args: argparse.Namespace) -> int:
    payload = prompt_set(args.long_tokens)
    print(f"Prompt set: {len(payload['prompts'])} prompts, rubric {RUBRIC_ID}")
    for item in payload["prompts"]:
        shown = item.get("text") or f"[{item['estTokens']} est. tokens] {item['question']}"
        mark = "scored" if item["scored"] else "      "
        print(
            f"{item['id']} {item['type']:<9} {mark} on={item['expected']['on']:<26} "
            f"off={item['expected']['off']:<41} {shown[:80]}"
        )
    print("\nRubric:")
    for score, meaning in RUBRIC:
        print(f"  {score}: {meaning}")
    if args.write_evidence:
        day = utc_now().strftime("%Y%m%d")
        path = _under_root(args.evidence_dir) / f"m9-performance-prompt-set-{day}.json"
        write_json(path, payload)
        print(f"\nwrote {display_path(path)}")
    return EXIT_OK


def cmd_window(args: argparse.Namespace) -> int:
    result = analyse_window(Path(args.export))
    print(window_markdown(result))
    disagree = result["ledgerRouteDisagreements"]
    print(f"\nledger route disagreements: {disagree['count']} of {disagree['of']} paired turns")
    if args.dry_run:
        print("dry run: nothing written")
        return EXIT_OK
    path = _under_root(args.evidence_dir) / f"m9-performance-window-{result['exportStamp']}.json"
    write_json(path, result)
    print(f"wrote {display_path(path)}")
    return EXIT_OK


def print_plan(prompts: Sequence[Prompt], laptop: str, long_tokens: int, pause: float) -> None:
    print(f"plan for laptop {laptop}: {len(prompts)} requests; nothing is sent")
    for prompt in prompts:
        target, reason = EXPECTED_ROUTES[(prompt.ptype, laptop)]
        tokens = est_tokens(prompt_text(prompt, long_tokens))
        print(f"  {prompt.pid} {prompt.ptype:<9} expected {target}/{reason} ({tokens} est. tokens)")
    print(f"pause {pause} s before every request after the first; add --live to send")


def cmd_run(args: argparse.Namespace, env: Mapping[str, str] | None = None) -> int:
    prompts = select_prompts(args.only, args.types)
    if not args.live:
        print_plan(prompts, args.laptop, args.long_tokens, args.pause)
        return EXIT_OK
    source = os.environ if env is None else env
    base = origin_from(source.get(BASE_ENV, ""), name=BASE_ENV, loopback_only=False)
    # The transport is looked up when the command runs, so that a test can replace it.
    client = AgentClient(base, api_key_from(source), args.timeout, transport=http_transport)
    redactor = client.redactor()
    before = health_facts(client.health())
    wanted = LAPTOP_HEALTH[args.laptop]
    if not args.skip_health_check and before.get("localModel") != wanted:
        raise Refused(
            f"/health reports local_model {before.get('localModel')!r}; --laptop {args.laptop} "
            f"needs {wanted!r}; nothing was sent"
        )
    started = utc_now()
    run_id = f"{stamp(started)}-{args.laptop}"
    writer = JsonlWriter(_under_root(args.out_dir) / f"{run_id}.jsonl", redactor)
    writer.write(
        {
            "schema": SCHEMA_RUN,
            "kind": "run_header",
            "run": run_id,
            "laptop": args.laptop,
            "channel": "agent",
            "startedUtc": utc_ms(started),
            "prompts": [prompt.pid for prompt in prompts],
            "pauseSeconds": args.pause,
            "timeoutSeconds": args.timeout,
            "longDocumentTokens": args.long_tokens,
            "healthBefore": before,
            "healthCheckSkipped": bool(args.skip_health_check),
            "warmupFirst": bool(args.warmup_first),
            "tool": TOOL,
            "toolSha256": sha256_file(Path(__file__)),
        }
    )
    records = run_prompts(
        client,
        prompts,
        writer,
        run_id=run_id,
        laptop=args.laptop,
        long_tokens=args.long_tokens,
        pause_seconds=args.pause,
        redactor=redactor,
        warmup_first=bool(args.warmup_first),
    )
    finished = utc_now()
    writer.write(
        {
            "schema": SCHEMA_RUN,
            "kind": "run_footer",
            "run": run_id,
            "finishedUtc": utc_ms(finished),
            "samples": len(records),
            "http200": sum(1 for record in records if record["status"] == 200),
            "healthAfter": health_facts(client.health()),
        }
    )
    print(f"wrote {display_path(writer.path)}")
    print(
        "routing span for the join: since "
        f"{utc_s(started - timedelta(minutes=1))} until {utc_s(finished + timedelta(minutes=2))}"
    )
    return EXIT_OK


def cmd_ollama(args: argparse.Namespace) -> int:
    prompts = [prompt for prompt in run_order() if prompt.ptype == args.type]
    if args.only:
        wanted = {item.strip().upper() for item in args.only.split(",")}
        prompts = [prompt for prompt in prompts if prompt.pid in wanted]
    if not prompts:
        raise Refused("no prompt selected")
    think = think_value(args.think)
    if not args.live:
        print(
            f"plan: 1 warm-up and {len(prompts)} calls of /api/chat, model {args.model}, "
            f"think {think}; nothing is sent; add --live to send"
        )
        return EXIT_OK
    base = origin_from(args.base, name="--base", loopback_only=True)
    redactor = Redactor()
    run_id = f"{stamp(utc_now())}-ollama-{args.type}"
    writer = JsonlWriter(_under_root(args.out_dir) / f"{run_id}.jsonl", redactor)
    writer.write(
        {
            "schema": SCHEMA_RUN,
            "kind": "run_header",
            "run": run_id,
            "channel": "ollama",
            "laptop": "n/a",
            "model": args.model,
            "think": think,
            "startedUtc": utc_ms(utc_now()),
            "prompts": [prompt.pid for prompt in prompts],
            "longDocumentTokens": args.long_tokens,
            "level": "model level: the bare model on the laptop, no Hermes system prompt, no tools",
            "tool": TOOL,
            "toolSha256": sha256_file(Path(__file__)),
        }
    )

    def call(prompt: Prompt | None, seq: int) -> dict[str, Any]:
        return ollama_record(
            prompt,
            base=base,
            model=args.model,
            think=think,
            run_id=run_id,
            seq=seq,
            long_tokens=args.long_tokens,
            timeout=args.timeout,
            redactor=redactor,
            transport=http_transport,
        )

    warm = call(None, 0)
    writer.write(warm)
    print(f"warm-up status {warm['status']} {warm['clientLatencyMs']} ms")
    for seq, prompt in enumerate(prompts, start=1):
        record = call(prompt, seq)
        writer.write(record)
        print(
            f"{seq}/{len(prompts)} {prompt.pid} status {record['status']} "
            f"{record['clientLatencyMs']} ms"
        )
    print(f"wrote {display_path(writer.path)}")
    return EXIT_OK


def derived_path(path: Path, suffix: str) -> Path:
    """``<run>-<suffix>.jsonl`` next to a run file (an earlier suffix is replaced)."""
    stem = path.name[: -len(".jsonl")] if path.name.endswith(".jsonl") else path.stem
    for tail in ("-joined", "-scored"):
        if stem.endswith(tail):
            stem = stem[: -len(tail)]
    return path.with_name(f"{stem}-{suffix}.jsonl")


def cmd_join(args: argparse.Namespace) -> int:
    run_path = Path(args.run)
    records = read_jsonl(run_path)
    samples = [record for record in records if record.get("kind") == "sample"]
    if not samples or any(sample.get("channel") != "agent" for sample in samples):
        raise Refused("the run file holds no agent samples; only agent runs are joined")
    if args.routing == "-":
        text = sys.stdin.read()
    else:
        text = Path(args.routing).read_text(encoding="utf-8")
    routing, skipped = load_routing(text)
    low, high = run_span(samples, args.skew_seconds + 60.0)
    span = [record for record in routing if low <= _moment(record) <= high]
    joined = join_run(samples, routing, args.skew_seconds)
    joined_path = derived_path(run_path, "joined")
    routing_path = derived_path(run_path, "routing")
    writer = JsonlWriter(joined_path)
    for record in [record for record in records if record.get("kind") != "sample"] + joined:
        writer.write(record)
    routing_writer = JsonlWriter(routing_path)
    for record in span:
        routing_writer.write(record)
    counts = Counter(str(record["route"]["status"]) for record in joined)
    in_order = all(record["route"].get("inOrder", True) for record in joined)
    unexpected = [
        str(record["promptId"])
        for record in joined
        if record["route"].get("reason") not in (None, record.get("expectedReason"))
    ]
    print(f"routing lines read {len(routing)} (skipped {skipped}), in the run span {len(span)}")
    print(f"samples {len(joined)}: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print(f"matched results in time order: {in_order}")
    print("reasons other than expected: " + (", ".join(unexpected) or "none"))
    print(f"wrote {display_path(joined_path)} and {display_path(routing_path)}")
    return EXIT_OK


def cmd_score(args: argparse.Namespace) -> int:
    paths = [Path(item) for item in args.run]
    if args.template:
        records = [record for path in paths for record in read_jsonl(path)]
        sheet = score_sheet(records, args.long_tokens)
        target = Path(args.template)
        write_json(target, sheet)
        print(f"wrote {len(sheet['samples'])} samples to {display_path(target)}")
        print("fill in 'scorer' (owner or agent) and every 'score' (1 to 5) by the rubric")
        return EXIT_OK
    sheet = json.loads(Path(args.scores).read_text(encoding="utf-8"))
    problems: list[str] = []
    for path in paths:
        merged, found = merge_scores(read_jsonl(path), sheet)
        problems += found
        out = derived_path(path, "scored")
        writer = JsonlWriter(out)
        for record in merged:
            writer.write(record)
        print(f"wrote {display_path(out)}")
    for problem in problems:
        print("problem: " + problem)
    return EXIT_OK if not problems else EXIT_FAILED


def result_rows(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for record in records:
        if record.get("kind") != "sample":
            continue
        route = record.get("route") or {}
        reply = str(record.get("reply") or "")
        rows.append(
            {
                "run": record.get("run"),
                "channel": record.get("channel"),
                "laptop": record.get("laptop"),
                "promptId": record.get("promptId"),
                "type": record.get("type"),
                "status": record.get("status"),
                "clientLatencyMs": record.get("clientLatencyMs"),
                "serverLatencyMs": (record.get("web") or {}).get("serverLatencyMs"),
                "routerLatencyMs": route.get("routerLatencyMs"),
                "reason": route.get("reason"),
                "servedModel": route.get("servedModel") or record.get("model"),
                "failover": route.get("failover"),
                "estPromptTokens": route.get("estPromptTokens"),
                "promptEstTokens": record.get("promptEstTokens"),
                "score": (record.get("quality") or {}).get("score"),
                "excluded": exclusion(record),
                "replyExcerpt": reply[:MAX_EXCERPT_CHARS] if record.get("scored") else None,
            }
        )
    return rows


def cmd_report(args: argparse.Namespace) -> int:
    paths = [Path(item) for item in args.run]
    loaded = {path: read_jsonl(path) for path in paths}
    records = [record for items in loaded.values() for record in items]
    costs = CostAssumptions(local_watts=args.local_watts, kwh_usd=args.kwh_usd)
    report = build_report(records, costs)
    print(markdown_tables(report))
    payload = {
        "schema": SCHEMA_RESULTS,
        "title": "Results of the M9 controlled run (T-DOC-04)",
        "tool": f"{TOOL} report",
        "createdUtc": utc_s(utc_now()),
        "inputs": [
            {"path": display_path(path), "sha256": sha256_file(path), "records": len(items)}
            for path, items in loaded.items()
        ],
        "rubricId": RUBRIC_ID,
        "verdictRules": dict(VERDICT_RULES),
        **report,
        "samples": result_rows(records),
    }
    if args.dry_run:
        print("dry run: nothing written")
        return EXIT_OK
    path = _under_root(args.evidence_dir) / f"m9-performance-results-{stamp(utc_now())}.json"
    write_json(path, payload)
    print(f"wrote {display_path(path)}")
    return EXIT_OK


def _long_tokens(raw: str) -> int:
    value = int(raw)
    if not MIN_LONG_TOKENS <= value <= HERMES_CONTEXT_TOKENS:
        raise argparse.ArgumentTypeError(
            f"from {MIN_LONG_TOKENS} to {HERMES_CONTEXT_TOKENS} estimated tokens"
        )
    return value


def _seconds(raw: str) -> float:
    value = float(raw)
    if not math.isfinite(value) or not 0 <= value <= 3600:
        raise argparse.ArgumentTypeError("from 0 to 3600 seconds")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=TOOL, description="M9 performance comparison tooling")
    sub = parser.add_subparsers(dest="command", required=True)

    def with_long(command: argparse.ArgumentParser) -> argparse.ArgumentParser:
        command.add_argument("--long-tokens", type=_long_tokens, default=DEFAULT_LONG_TOKENS)
        return command

    prompts = with_long(sub.add_parser("prompts", help="the prompt set, rubric and rules"))
    prompts.add_argument("--write-evidence", action="store_true")
    prompts.add_argument("--evidence-dir", default=EVIDENCE_DIR)

    window = sub.add_parser("window", help="Part A: analyse a window export")
    window.add_argument("--export", required=True)
    window.add_argument("--evidence-dir", default=EVIDENCE_DIR)
    window.add_argument("--dry-run", action="store_true")

    run = with_long(sub.add_parser("run", help="Part B: timed requests to the web chat API"))
    run.add_argument("--laptop", choices=LAPTOP_STATES, required=True)
    run.add_argument("--live", action="store_true")
    run.add_argument("--only")
    run.add_argument("--types")
    run.add_argument("--pause", type=_seconds, default=DEFAULT_PAUSE_SECONDS)
    run.add_argument("--timeout", type=_seconds, default=DEFAULT_TIMEOUT_SECONDS)
    run.add_argument("--out-dir", default=PERF_DIR)
    run.add_argument("--skip-health-check", action="store_true")
    run.add_argument(
        "--warmup-first",
        action="store_true",
        help="send a neutral first turn before each prompt (the prompt is the 2nd message)",
    )

    ollama = with_long(sub.add_parser("ollama", help="model-level local measurement"))
    ollama.add_argument("--live", action="store_true")
    ollama.add_argument("--type", choices=TYPES, default="reasoning")
    ollama.add_argument("--only")
    ollama.add_argument("--base", default=OLLAMA_BASE)
    ollama.add_argument("--model", default=LOCAL_MODEL)
    ollama.add_argument("--think", default="true")
    ollama.add_argument("--timeout", type=_seconds, default=600.0)
    ollama.add_argument("--out-dir", default=PERF_DIR)

    join = sub.add_parser("join", help="attach routing log lines to a run")
    join.add_argument("--run", required=True)
    join.add_argument("--routing", required=True)
    join.add_argument("--skew-seconds", type=_seconds, default=DEFAULT_SKEW_SECONDS)

    score = with_long(sub.add_parser("score", help="blind sheet, or merge a filled sheet"))
    score.add_argument("--run", action="append", required=True)
    group = score.add_mutually_exclusive_group(required=True)
    group.add_argument("--template")
    group.add_argument("--scores")

    report = sub.add_parser("report", help="tables and verdicts per task type")
    report.add_argument("--run", action="append", required=True)
    report.add_argument("--evidence-dir", default=EVIDENCE_DIR)
    report.add_argument("--dry-run", action="store_true")
    report.add_argument("--local-watts", type=float, default=CostAssumptions.local_watts)
    report.add_argument("--kwh-usd", type=float, default=CostAssumptions.kwh_usd)
    return parser


COMMANDS: Mapping[str, Callable[[argparse.Namespace], int]] = {
    "prompts": cmd_prompts,
    "window": cmd_window,
    "run": cmd_run,
    "ollama": cmd_ollama,
    "join": cmd_join,
    "score": cmd_score,
    "report": cmd_report,
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return EXIT_USAGE if error.code else EXIT_OK
    try:
        return COMMANDS[args.command](args)
    except Refused as error:
        print(f"refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    except (OSError, ValueError, KeyError) as error:
        print(f"failed: {type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
