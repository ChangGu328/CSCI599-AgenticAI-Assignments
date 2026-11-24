"""List-price cost: a worst-case bound before each request, the cost after it, the spend meter and the allowance.

The bound errs high on purpose. Input tokens are counted as one token per 2 characters of the
request (tokenizers average about 4 characters per token on English text, and the newer Claude
tokenizer counts about 30 percent more tokens) plus a fixed allowance for the chat framing and the
provider's tool-use system prompt, and output tokens as the request's whole output bound
(max_tokens), which also bounds the thinking tokens. A reply without reported usage is charged at
the bound.

Two limits hold a paid candidate: the spend the owner approved for its route in this bake-off and
the project's cap. A paid candidate starts only when its projected worst case fits in what is left
of both after the spend so far and the worst cases of the candidates still running (Allowance).
"""

import json
import math
import threading
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass

from .cases import FEEDBACK_REASON_LIMIT, Case, CaseFile, RequestStyle, build_request, feedback_text
from .config import Price, route_label
from .providers import FailureKind, ModelRequest, Usage

CHARS_PER_TOKEN_FLOOR = 2
# Chat framing plus the tool-use system prompt that a provider adds to a request with tools: 286 tokens on
# Claude Haiku 5.5, Sonnet 5.5 and Opus 5.5 with automatic tool choice (pricing page, read 2026-11-20).
FRAMING_TOKENS = 512
# A prompt-cache write costs at most 2x the base input price (the 1-hour write; pricing page, read 2026-11-20).
# The harness never asks for a cache, so this only bounds a write that a provider reports anyway.
CACHE_WRITE_PRICE_FACTOR = 2.0
# A paid candidate's meter allows its projected worst case plus this much, so that summing the same
# bounds in another order (threads, floating point) never refuses the last request of a worst-case run.
METER_SLACK_USD = 1e-6
# Failures after which the provider may still have processed, and billed, the request.
POSSIBLY_BILLED: frozenset[FailureKind] = frozenset({"timeout", "transport_error"})


@dataclass(frozen=True)
class Rates:
    input_usd_per_million_tokens: float
    output_usd_per_million_tokens: float

    def cost(self, input_tokens: int, output_tokens: int, cache_write_tokens: int = 0) -> float:
        """The list-price cost; cache_write_tokens are part of input_tokens and add the write surcharge."""
        written = min(max(cache_write_tokens, 0), input_tokens)
        surcharge = written * (CACHE_WRITE_PRICE_FACTOR - 1) * self.input_usd_per_million_tokens
        return (
            input_tokens * self.input_usd_per_million_tokens
            + surcharge
            + output_tokens * self.output_usd_per_million_tokens
        ) / 1_000_000


def rates_for(price: Price) -> Rates | None:
    """The rates a candidate is metered with, or None when its price is not confirmed and complete."""
    if price.status != "confirmed":
        return None
    if price.billing == "no_charge":
        return Rates(0.0, 0.0)
    if price.input_usd_per_million_tokens is None or price.output_usd_per_million_tokens is None:
        return None
    return Rates(price.input_usd_per_million_tokens, price.output_usd_per_million_tokens)


def estimated_input_tokens(request: ModelRequest) -> int:
    framing = json.dumps([asdict(tool) for tool in request.tools]) + json.dumps(request.output_schema)
    characters = len(request.system) + len(request.user) + len(framing)
    return math.ceil(characters / CHARS_PER_TOKEN_FLOOR) + FRAMING_TOKENS


def output_bound(request: ModelRequest, max_output_tokens: int) -> int:
    """The output tokens a request may produce: its own bound when it sets one, else the candidate's."""
    return request.max_output_tokens or max_output_tokens


def worst_case_cost(request: ModelRequest, rates: Rates, max_output_tokens: int) -> float:
    return rates.cost(estimated_input_tokens(request), output_bound(request, max_output_tokens))


def reply_cost(usage: Usage, rates: Rates, worst_case: float) -> tuple[float, bool]:
    """The list-price cost of a reply, and whether the provider reported the usage it is computed from."""
    if usage.input_tokens is None or usage.output_tokens is None:
        return worst_case, False
    return rates.cost(usage.input_tokens, usage.output_tokens, usage.cache_write_tokens), True


def failure_cost(kind: FailureKind, worst_case: float) -> float:
    """An HTTP error response carries no tokens; a timeout or a broken connection is charged at the bound.

    A rate-limit answer, a billing stop and an access error cost nothing, being error answers, and so does a local
    error: the client failed before any answer arrived, so the provider billed nothing.
    """
    return worst_case if kind in POSSIBLY_BILLED else 0.0


def candidate_requests(
    case_file: CaseFile,
    cases: Iterable[Case],
    probe: Case,
    *,
    style: RequestStyle,
    probe_max_output_tokens: int,
) -> tuple[list[tuple[ModelRequest, ModelRequest]], ModelRequest]:
    """Per case its first request and a retry with the longest possible note, and the probe request, in the style."""
    longest_note = feedback_text("x" * FEEDBACK_REASON_LIMIT)
    pairs = [
        (build_request(case_file, case, style=style), build_request(case_file, case, longest_note, style))
        for case in cases
    ]
    return pairs, build_request(case_file, probe, style=style, max_output_tokens=probe_max_output_tokens)


def projected_cost(
    case_file: CaseFile,
    cases: Iterable[Case],
    probe: Case,
    rates: Rates,
    *,
    style: RequestStyle,
    max_output_tokens: int,
    probe_max_output_tokens: int,
    max_attempts: int,
    probe_requests: int,
) -> float:
    """The most one candidate can cost.

    Every attempt of every case counts at its bound, each retry with the longest possible note, and
    so does every request that the sustained-rate measurement may send, at the probe's output bound.
    """
    pairs, probe_request = candidate_requests(
        case_file, cases, probe, style=style, probe_max_output_tokens=probe_max_output_tokens
    )
    total = probe_requests * worst_case_cost(probe_request, rates, max_output_tokens)
    for first, retry in pairs:
        total += worst_case_cost(first, rates, max_output_tokens)
        total += (max_attempts - 1) * worst_case_cost(retry, rates, max_output_tokens)
    return total


def largest_prompt_tokens(
    case_file: CaseFile, cases: Iterable[Case], probe: Case, *, style: RequestStyle, probe_max_output_tokens: int
) -> int:
    """The largest input bound of any request a candidate may send, for a price that holds only up to a prompt size."""
    pairs, probe_request = candidate_requests(
        case_file, cases, probe, style=style, probe_max_output_tokens=probe_max_output_tokens
    )
    requests = [request for pair in pairs for request in pair] + [probe_request]
    return max(estimated_input_tokens(request) for request in requests)


class SpendMeter:
    """Thread-safe spend against a limit in USD; a limit of None meters without refusing (no-charge routes).

    A request first reserves its worst-case cost; the reservation is refused when it could carry the
    spend past the limit. Afterwards settle() replaces the reservation by the actual cost.
    """

    def __init__(self, limit_usd: float | None) -> None:
        self._limit = limit_usd
        self._spent = 0.0
        self._reserved = 0.0
        self._lock = threading.Lock()

    def reserve(self, amount: float) -> bool:
        with self._lock:
            if self._limit is not None and self._spent + self._reserved + amount > self._limit:
                return False
            self._reserved += amount
            return True

    def settle(self, reserved: float, actual: float) -> None:
        with self._lock:
            self._reserved -= reserved
            self._spent += actual

    def committed_usd(self) -> float:
        """Spent plus still reserved: what a run must account for if it ends in the middle of a request."""
        with self._lock:
            return self._spent + max(self._reserved, 0.0)


class Allowance:
    """What paid candidates may still commit: each route's approved spend and the project cap, both left over.

    spent holds the spend so far by provider; an entry under any other name, such as "other" for paid
    model spend outside the approved routes, counts against the cap only. A paid candidate reserves
    its whole projected worst case before its first request and gives back the unused part when its
    result is written, so candidates whose phases interleave can never commit more together than
    their route's approval or the cap allows. Only the command line uses it, from one thread.
    """

    def __init__(self, *, approvals: Mapping[str, float], cap_usd: float, spent: Mapping[str, float]) -> None:
        self._route_left = {provider: max(usd - spent.get(provider, 0.0), 0.0) for provider, usd in approvals.items()}
        self._cap_left = max(cap_usd - sum(spent.values()), 0.0)

    def route_left_usd(self, provider: str) -> float:
        """What is left of the provider's approved spend; a route without an approval has nothing left."""
        return self._route_left.get(provider, 0.0)

    @property
    def cap_left_usd(self) -> float:
        return self._cap_left

    def refusal(self, provider: str, worst_case_usd: float) -> str | None:
        """Why a paid candidate of the provider's route with this worst case may not start, or None when it fits."""
        exceeded = []
        route_left = self.route_left_usd(provider)
        if worst_case_usd > route_left:
            exceeded.append(f"the remaining approved spend of {route_label(provider)}, USD {route_left:.4f}")
        if worst_case_usd > self._cap_left:
            exceeded.append(f"the remaining cap of USD {self._cap_left:.4f}")
        if not exceeded:
            return None
        return f"its worst-case cost of USD {worst_case_usd:.4f} exceeds {', and '.join(exceeded)}"

    def reserve(self, provider: str, amount_usd: float) -> None:
        self._route_left[provider] = self.route_left_usd(provider) - amount_usd
        self._cap_left -= amount_usd

    def settle(self, provider: str, reserved_usd: float, committed_usd: float) -> None:
        """Give back the part of a reservation that a finished candidate did not commit."""
        self._route_left[provider] = self.route_left_usd(provider) + reserved_usd - committed_usd
        self._cap_left += reserved_usd - committed_usd
