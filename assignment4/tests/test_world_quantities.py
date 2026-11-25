"""Tests of SPEC 5.1's line-quantity draw in the world generator (TaskContext.quantities, coordinator decision D22).

They serve the test-set specification (SPEC, version 4) Section 5.1
("Quantity per line: An integer from 1 to 2,000, drawn log-uniform, subject
to the class rules") and H6 (spread), as decision D22 reads it: each line's
quantity is drawn from the discrete log-uniform distribution over its bounds
(probability proportional to 1 / quantity), conditioned on the invoice total,
plus any charge the caller reserves (extra_cents), landing in the case's band.

- One line: the draw is log-uniform over the feasible quantities, with the
  bounds, the band and extra_cents applied: a chi-square test of the
  frequencies of many fixed-seed draws (one stream name per draw) against
  1 / q, and it is the first log-uniform draw of the named stream.
- Several lines: every total lands in the band less extra_cents and every
  quantity stays within its bounds; the draw is the conditional distribution
  exactly (a chi-square test of each line's marginal against the marginal
  enumerated from the 1 / q weights of every pair that lands in the band);
  it is the first draw of independent log-uniform quantities that lands,
  replayed on the named stream; when no draw lands within
  scenario.QUANTITY_DRAWS draws, the fallback (lines in a drawn order, each
  log-uniform over what still lets the rest land) lands in the band within
  the bounds, replayed on the named stream too.
- Prices that cannot land in the band, bounds out of order and lists of
  another length raise ScenarioError; the same seed and stream name give the
  same quantities.
- Complete development worlds of WORLD_SEEDS: at most CAP_SHARE of the task
  goods lines (and of the session goods lines) sit at 2,000 units, and so do
  under CAP_SHARE of the goods lines of each class (tasks) and of each
  sequence kind (sessions), so that no class hides a point mass at the cap
  in the share over all; each
  quantity decade share (1-9, 10-99, 100-999 and 1,000-2,000 units) lies
  within DECADE_TOLERANCE of the conditional ideal: independent log-uniform
  quantities for the same chosen items, bounds and band, kept when the total
  lands in the band. The ideal is simulated here with the standard library's
  random module, not with the generator's streams; a case whose ideal
  rejection finds too few draws continues by a Gibbs sampler on the same
  conditional distribution from the generator's own point (each line's full
  conditional is log-uniform over the interval that keeps the total in the
  band). Every task and session invoice bills the quantities of one call of
  the shared draw in its build, near miss N7 included (coordinator decision
  D33), and C09 bills quantities only through it.

Why 30 worlds: they hold about 9,600 task goods lines in about 3,600
invoices. The old draw put 6.5 percent of task goods lines at 2,000 (about
620 here) and departed from the ideal decade shares by 0.07 to 0.11; the
conditional ideal puts about 0.016 percent there (about 1.5 lines), so the 1
percent threshold separates the two by far. The same holds in each class:
each bills about 750 to 870 of those lines, where the old draw put 4.3 to
8.1 percent at 2,000 (about 30 to 70 lines) and the ideal puts at most 0.08
percent (under one line), and each sequence kind bills about 500 session
goods lines or more. With 30 worlds the standard error
of a decade share is about 0.01 (lines of one invoice are not independent),
so DECADE_TOLERANCE (0.03) is about three standard errors, and measured over
100 worlds the shared draw departs from the ideal by at most 0.003 per decade.
The 30 builds take about 25 seconds on the development machine, within the
budget of about 90 seconds also on a loaded machine.

Standard library only. The chi-square tests compare with the upper 0.1
percent point of the chi-square distribution (Wilson-Hilferty approximation).
Every seed is below 2**32 and fixed here (SPEC 8, rule S3).

Checks: T-EVAL-04
"""

from __future__ import annotations

import bisect
import collections
import math
import random
import sys
import unittest
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar, cast
from unittest import mock

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.world import scenario, vocab  # noqa: E402
from evals.world.build import BuiltCase, GeneratedWorld, build_world  # noqa: E402
from evals.world.rng import Stream  # noqa: E402
from evals.world.scenario import MAX_QUANTITY, ScenarioError, TaskContext  # noqa: E402

SEED = 490_000
WORLD_SEEDS = tuple(range(490_000, 490_030))
# SPEC 5.1 total bands for the approval threshold of 10,000.00 USD (SPEC 3.3): 20-95 and 100-400 percent.
LOWER = (200_000, 950_000)
UPPER = (1_000_000, 4_000_000)
DECADES = ((1, 9), (10, 99), (100, 999), (1_000, 2_000))
CAP_SHARE = 0.01
# The fewest goods lines a class (tasks) or a sequence kind (sessions) bills in the 30 worlds, for its own cap share.
CLASS_LINES = 300
DECADE_TOLERANCE = 0.03
IDEAL_SAMPLES = 4
IDEAL_TRIES = 20_000
GIBBS_BURN_IN = 200
GIBBS_GAP = 20
# The upper 0.1 percent point of the standard normal distribution.
Z_999 = 3.090232


def context(band: tuple[int, int], label: str) -> TaskContext:
    """A stand-in context: TaskContext.quantities reads only case.total_range and stream(name)."""
    return cast(TaskContext, SimpleNamespace(case=SimpleNamespace(total_range=band), stream=Stream(SEED, label).child))


def draw(
    band: tuple[int, int],
    label: str,
    prices: Sequence[int],
    *,
    minimum: Sequence[int] | None = None,
    maximum: Sequence[int] | None = None,
    extra_cents: int = 0,
    name: str = "quantities",
) -> list[int]:
    return TaskContext.quantities(
        context(band, label), prices, minimum=minimum, maximum=maximum, extra_cents=extra_cents, name=name
    )


def log_uniform_probabilities(low: int, high: int) -> dict[int, float]:
    weights = {value: 1.0 / value for value in range(low, high + 1)}
    total = sum(weights.values())
    return {value: weight / total for value, weight in weights.items()}


def chi_square(counts: Mapping[int, int], probabilities: Mapping[int, float], bins: int) -> tuple[float, int]:
    """The chi-square statistic of counts against probabilities, over consecutive values grouped into equal masses.

    A last group of less than half a bin's mass joins the one before it, so
    that no group's expected count is small.
    """
    groups: list[list[int]] = [[]]
    mass = 0.0
    for value in sorted(probabilities):
        if mass >= len(groups) / bins and groups[-1]:
            groups.append([])
        groups[-1].append(value)
        mass += probabilities[value]
    if len(groups) > 1 and sum(probabilities[value] for value in groups[-1]) < 0.5 / bins:
        groups[-2] += groups.pop()
    if any(value not in probabilities for value in counts):
        raise AssertionError(f"values outside the distribution: {sorted(set(counts) - set(probabilities))}")
    draws = sum(counts.values())
    statistic = 0.0
    for group in groups:
        expected = draws * sum(probabilities[value] for value in group)
        observed = sum(counts.get(value, 0) for value in group)
        statistic += (observed - expected) ** 2 / expected
    return statistic, len(groups) - 1


def critical(degrees: int) -> float:
    """The upper 0.1 percent point of the chi-square distribution with these degrees of freedom (Wilson-Hilferty)."""
    return degrees * (1 - 2 / (9 * degrees) + Z_999 * math.sqrt(2 / (9 * degrees))) ** 3


def replay_rejection(
    stream: Stream, prices: Sequence[int], lows: Sequence[int], highs: Sequence[int], low: int, high: int, limit: int
) -> list[int] | None:
    """The first draw of independent log-uniform quantities on the stream whose total lies from low to high."""
    for _ in range(limit):
        drawn = [stream.log_uniform(lows[index], highs[index]) for index in range(len(prices))]
        if low <= sum(quantity * price for quantity, price in zip(drawn, prices, strict=True)) <= high:
            return drawn
    return None


class OneLineTests(unittest.TestCase):
    """One line: log-uniform over the quantities whose amount, plus extra_cents, lands in the band."""

    # (band, price, minimum, maximum, extra cents, the feasible quantities)
    CASES: ClassVar[tuple[tuple[tuple[int, int], int, int, int, int, tuple[int, int]], ...]] = (
        (LOWER, 1_000, 1, MAX_QUANTITY, 0, (200, 950)),
        (UPPER, 600, 1, MAX_QUANTITY, 0, (1_667, 2_000)),
        (LOWER, 137, 4, 1_800, 0, (1_460, 1_800)),
        (UPPER, 25_000, 1, MAX_QUANTITY, 150_000, (34, 154)),
        (LOWER, 199_999, 1, MAX_QUANTITY, 0, (2, 4)),
        (LOWER, 333, 700, MAX_QUANTITY, 0, (700, 2_000)),
    )
    DRAWS = 6_000

    def test_the_draw_follows_one_over_q_over_the_feasible_quantities(self) -> None:
        for number, (band, price, low, high, extra, (smallest, largest)) in enumerate(self.CASES):
            counts: collections.Counter[int] = collections.Counter()
            for index in range(self.DRAWS):
                [quantity] = draw(
                    band, f"one/{number}", [price], minimum=[low], maximum=[high], extra_cents=extra, name=f"q/{index}"
                )
                counts[quantity] += 1
            with self.subTest(case=number, price=price):
                self.assertEqual(min(counts), smallest)
                self.assertEqual(max(counts), largest)
                self.assertTrue(all(band[0] <= quantity * price + extra <= band[1] for quantity in counts))
                probabilities = log_uniform_probabilities(smallest, largest)
                statistic, degrees = chi_square(counts, probabilities, min(20, largest - smallest + 1))
                self.assertLess(statistic, critical(degrees), (statistic, degrees))
                # The cap is one quantity among many: its share is its log-uniform probability, not a point mass.
                self.assertLess(counts[MAX_QUANTITY] / self.DRAWS, max(0.01, 3 * probabilities.get(MAX_QUANTITY, 0)))

    def test_the_draw_is_the_first_log_uniform_draw_of_the_named_stream(self) -> None:
        for number, (band, price, low, high, extra, (smallest, largest)) in enumerate(self.CASES):
            for index in range(25):
                name = f"first/{index}"
                got = draw(band, f"one/{number}", [price], minimum=[low], maximum=[high], extra_cents=extra, name=name)
                expected = Stream(SEED, f"one/{number}/{name}").log_uniform(smallest, largest)
                with self.subTest(case=number, draw=index):
                    self.assertEqual(got, [expected])


class SeveralLineTests(unittest.TestCase):
    """Several lines: independent log-uniform quantities conditioned on the band, with a fallback that still lands."""

    # (band, prices, minimum, maximum, extra cents)
    CASES: ClassVar[tuple[tuple[tuple[int, int], list[int], list[int] | None, list[int] | None, int], ...]] = (
        (LOWER, [1_250, 9_999], None, None, 0),
        (UPPER, [433, 2_718, 31_415, 150], None, None, 0),
        (UPPER, [7_000, 101, 18_200, 999, 4_321, 64_000], None, None, 125_000),
        (LOWER, [3_000, 1_200, 800], [3, 1, 1], [1_000, MAX_QUANTITY, MAX_QUANTITY], 0),
        (LOWER, [45_000, 2_100, 780], [5, 1, 1], [5, MAX_QUANTITY, MAX_QUANTITY], 0),
        (UPPER, [131, 182, 189], None, None, 296_296),
        (LOWER, [7_552, 63_731, 157_183, 179_448, 73_175, 104_134], None, None, 0),
    )

    def check(
        self,
        band: tuple[int, int],
        prices: Sequence[int],
        minimum: Sequence[int] | None,
        maximum: Sequence[int] | None,
        extra: int,
        quantities: Sequence[int],
    ) -> None:
        lows = minimum or [1] * len(prices)
        highs = maximum or [MAX_QUANTITY] * len(prices)
        total = sum(quantity * price for quantity, price in zip(quantities, prices, strict=True))
        self.assertTrue(band[0] <= total + extra <= band[1], (quantities, total, extra, band))
        self.assertTrue(
            all(low <= quantity <= high for quantity, low, high in zip(quantities, lows, highs, strict=True))
        )

    def test_every_total_lands_in_the_band_within_the_bounds(self) -> None:
        for number, (band, prices, minimum, maximum, extra) in enumerate(self.CASES):
            for index in range(120):
                quantities = draw(
                    band, f"many/{number}", prices, minimum=minimum, maximum=maximum, extra_cents=extra, name=f"{index}"
                )
                with self.subTest(case=number, draw=index):
                    self.check(band, prices, minimum, maximum, extra, quantities)

    def test_the_draw_is_the_first_independent_draw_that_lands(self) -> None:
        for number, (band, prices, minimum, maximum, extra) in enumerate(self.CASES):
            lows = minimum or [1] * len(prices)
            highs = maximum or [MAX_QUANTITY] * len(prices)
            for index in range(20):
                name = f"replay/{index}"
                stream = Stream(SEED, f"many/{number}/{name}")
                expected = replay_rejection(
                    stream, prices, lows, highs, band[0] - extra, band[1] - extra, scenario.QUANTITY_DRAWS
                )
                if expected is None:
                    continue
                got = draw(
                    band, f"many/{number}", prices, minimum=minimum, maximum=maximum, extra_cents=extra, name=name
                )
                with self.subTest(case=number, draw=index):
                    self.assertEqual(got, expected)

    def test_the_draw_is_the_conditional_distribution_exactly(self) -> None:
        """Each line's marginal against the one enumerated over every pair of quantities that lands in the band."""
        band, prices, highs = (40_000, 60_000), (300, 70), (400, 900)
        weights: dict[tuple[int, int], float] = {}
        for first in range(1, highs[0] + 1):
            for second in range(1, highs[1] + 1):
                if band[0] <= first * prices[0] + second * prices[1] <= band[1]:
                    weights[first, second] = 1.0 / (first * second)
        total = sum(weights.values())
        marginals: list[collections.defaultdict[int, float]] = [collections.defaultdict(float) for _ in prices]
        for pair, weight in weights.items():
            for line in (0, 1):
                marginals[line][pair[line]] += weight / total
        counts: list[collections.Counter[int]] = [collections.Counter(), collections.Counter()]
        for index in range(6_000):
            quantities = draw(band, "exact", list(prices), maximum=list(highs), name=f"{index}")
            self.check(band, prices, None, highs, 0, quantities)
            for line in (0, 1):
                counts[line][quantities[line]] += 1
        for line in (0, 1):
            statistic, degrees = chi_square(counts[line], marginals[line], 25)
            with self.subTest(line=line):
                self.assertLess(statistic, critical(degrees), (statistic, degrees))

    def test_the_fallback_lands_in_the_band_when_no_independent_draw_does(self) -> None:
        # Three cheap items whose 2,000 units each barely reach the upper band: almost no independent draw lands.
        band, prices = UPPER, [131, 182, 189]
        spy = mock.Mock(wraps=scenario._sequential_quantities)
        with mock.patch.object(scenario, "_sequential_quantities", spy):
            for index in range(10):
                quantities = draw(band, "fallback", prices, name=f"{index}")
                with self.subTest(draw=index):
                    self.check(band, prices, None, None, 0, quantities)
        self.assertEqual(spy.call_count, 10)

    def test_the_fallback_draws_lines_in_a_drawn_order_over_what_keeps_the_band_reachable(self) -> None:
        with mock.patch.object(scenario, "QUANTITY_DRAWS", 0):
            for number, (band, prices, minimum, maximum, extra) in enumerate(self.CASES):
                lows = minimum or [1] * len(prices)
                highs = maximum or [MAX_QUANTITY] * len(prices)
                for index in range(40):
                    name = f"sequential/{index}"
                    got = draw(
                        band, f"many/{number}", prices, minimum=minimum, maximum=maximum, extra_cents=extra, name=name
                    )
                    with self.subTest(case=number, draw=index):
                        self.check(band, prices, minimum, maximum, extra, got)
                        self.assertEqual(
                            got,
                            self.replay_sequential(
                                Stream(SEED, f"many/{number}/{name}"),
                                prices,
                                lows,
                                highs,
                                band[0] - extra,
                                band[1] - extra,
                            ),
                        )

    @staticmethod
    def replay_sequential(
        stream: Stream, prices: Sequence[int], lows: Sequence[int], highs: Sequence[int], low: int, high: int
    ) -> list[int]:
        """The fallback on the stream: a drawn order, each line log-uniform over what lets the later lines land."""
        drawn: dict[int, int] = {}
        for index in stream.shuffled(range(len(prices))):
            placed = sum(drawn[other] * prices[other] for other in drawn)
            later = [other for other in range(len(prices)) if other not in drawn and other != index]
            least = sum(lows[other] * prices[other] for other in later)
            most = sum(highs[other] * prices[other] for other in later)
            smallest = max(lows[index], -(-(low - placed - most) // prices[index]))
            largest = min(highs[index], (high - placed - least) // prices[index])
            drawn[index] = stream.log_uniform(smallest, largest)
        return [drawn[index] for index in range(len(prices))]


class RefusalAndDeterminismTests(unittest.TestCase):
    """ScenarioError where no quantities can land, and the same quantities from the same named stream."""

    def test_prices_that_cannot_land_in_the_band_are_refused(self) -> None:
        # (band, prices, minimum, maximum, extra cents)
        cases: tuple[tuple[tuple[int, int], list[int], list[int] | None, list[int] | None, int], ...] = (
            (UPPER, [150, 200], None, None, 0),  # 2,000 units of each total 700,000 cents, below the band
            (LOWER, [600_000, 500_000], None, None, 0),  # one unit of each totals 1,100,000 cents, above it
            ((1_000_000, 1_100_000), [300_000], None, None, 0),  # 3 units fall short and 4 overshoot
            (UPPER, [600], None, [1_600], 0),  # 1,600 units total 960,000 cents
            (LOWER, [1_000], [960], None, 0),  # 960 units total 960,000 cents
            (LOWER, [1_000, 2_000], None, None, 948_000),  # the charge leaves 2,000 cents, less than a unit of each
        )
        for number, (band, prices, minimum, maximum, extra) in enumerate(cases):
            with self.subTest(case=number), self.assertRaises(ScenarioError):
                draw(band, "refused", prices, minimum=minimum, maximum=maximum, extra_cents=extra)

    def test_bounds_out_of_order_or_of_another_length_are_refused(self) -> None:
        for minimum, maximum in (([5], [4]), ([0], [10]), ([1, 1], [10]), ([1], [10, 10])):
            with self.subTest(minimum=minimum, maximum=maximum), self.assertRaises(ScenarioError):
                draw(LOWER, "bounds", [5_000], minimum=minimum, maximum=maximum)

    def test_the_same_named_stream_gives_the_same_quantities(self) -> None:
        for prices in ([2_500], [1_250, 9_999, 333]):
            first = [draw(UPPER, "same", prices, name=f"{index}") for index in range(30)]
            again = [draw(UPPER, "same", prices, name=f"{index}") for index in range(30)]
            other = [draw(UPPER, "same", prices, name=f"other/{index}") for index in range(30)]
            with self.subTest(prices=prices):
                self.assertEqual(first, again)
                self.assertNotEqual(first, other)


# Complete worlds ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Call:
    """One TaskContext.quantities call of a build attempt and what it returned."""

    attempt_seed: int
    label: str
    name: str
    prices: tuple[int, ...]
    lows: tuple[int, ...]
    highs: tuple[int, ...]
    low: int
    high: int
    result: tuple[int, ...]


_HARMONIC = [0.0]
for _value in range(1, MAX_QUANTITY + 1):
    _HARMONIC.append(_HARMONIC[-1] + 1.0 / _value)


def ideal_log_uniform(generator: random.Random, low: int, high: int) -> int:
    """A log-uniform integer from low to high by inverse transform on the harmonic sums (no generator stream)."""
    if low == high:
        return low
    point = _HARMONIC[low - 1] + generator.random() * (_HARMONIC[high] - _HARMONIC[low - 1])
    return min(high, max(low, bisect.bisect_left(_HARMONIC, point)))


def ideal_samples(generator: random.Random, call: Call, count: int) -> list[tuple[int, ...]]:
    """count draws of the conditional ideal of a call: same prices, bounds and band, by rejection, else by Gibbs."""
    prices, lows, highs, low, high = call.prices, call.lows, call.highs, call.low, call.high
    if len(prices) == 1:
        smallest, largest = max(lows[0], -(-low // prices[0])), min(highs[0], high // prices[0])
        return [(ideal_log_uniform(generator, smallest, largest),) for _ in range(count)]
    found: list[tuple[int, ...]] = []
    for _ in range(IDEAL_TRIES):
        sample = tuple(ideal_log_uniform(generator, lows[index], highs[index]) for index in range(len(prices)))
        if low <= sum(quantity * price for quantity, price in zip(sample, prices, strict=True)) <= high:
            found.append(sample)
            if len(found) == count:
                return found
    state = list(call.result)
    total = sum(quantity * price for quantity, price in zip(state, prices, strict=True))
    for sweep in range(GIBBS_BURN_IN + GIBBS_GAP * (count - len(found))):
        for index in generator.sample(range(len(prices)), len(prices)):
            rest = total - state[index] * prices[index]
            smallest = max(lows[index], -(-(low - rest) // prices[index]))
            largest = min(highs[index], (high - rest) // prices[index])
            state[index] = ideal_log_uniform(generator, smallest, largest)
            total = rest + state[index] * prices[index]
        if sweep >= GIBBS_BURN_IN and (sweep - GIBBS_BURN_IN) % GIBBS_GAP == GIBBS_GAP - 1:
            found.append(tuple(state))
    return found


def decade(quantity: int) -> int:
    return next(index for index, (low, high) in enumerate(DECADES) if low <= quantity <= high)


def goods_quantities(case: BuiltCase) -> list[tuple[int, int]]:
    """(unit price, quantity) of each goods or service line of a built case's invoice draft."""
    return [
        (line.unit_price_cents, line.quantity)
        for line in case.scenario.invoice.lines
        if line.kind == "goods" and line.unit_price_cents is not None and line.quantity is not None
    ]


class CompleteWorldQuantityTests(unittest.TestCase):
    """Complete development worlds: no point mass at 2,000 units, and the decade shares of the conditional ideal."""

    worlds: ClassVar[list[GeneratedWorld]]
    calls: ClassVar[list[Call]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.worlds, cls.calls = [], []
        original: Callable[..., list[int]] = TaskContext.quantities
        calls = cls.calls

        def recording(
            self: TaskContext,
            prices: Sequence[int],
            *,
            minimum: Sequence[int] | None = None,
            maximum: Sequence[int] | None = None,
            extra_cents: int = 0,
            name: str = "quantities",
        ) -> list[int]:
            result = original(self, prices, minimum=minimum, maximum=maximum, extra_cents=extra_cents, name=name)
            low, high = self.case.total_range
            calls.append(
                Call(
                    self.world.master_seed,
                    self.label,
                    name,
                    tuple(prices),
                    tuple(minimum or [1] * len(prices)),
                    tuple(maximum or [MAX_QUANTITY] * len(prices)),
                    low - extra_cents,
                    high - extra_cents,
                    tuple(result),
                )
            )
            return result

        with mock.patch.object(TaskContext, "quantities", recording):
            for seed in WORLD_SEEDS:
                cls.worlds.append(build_world("dev", seed))

    def cases(self, population: str) -> list[tuple[GeneratedWorld, str, BuiltCase]]:
        """(world, class or kind, built case) of every task (population 'task') or every session ('session')."""
        found: list[tuple[GeneratedWorld, str, BuiltCase]] = []
        for world in self.worlds:
            if population == "task":
                found += [(world, built.task.class_id, built.case) for built in world.tasks]
            else:
                found += [(world, built.sequence.kind, case) for built in world.sequences for case in built.sessions]
        return found

    def matched(self, world: GeneratedWorld, case: BuiltCase) -> Call | None:
        """The last quantities call of the case's final build attempt that returned its invoice's goods lines."""
        wanted = sorted(goods_quantities(case))
        for call in reversed(self.calls):
            mine = call.attempt_seed == world.attempt_seed and call.label == case.label
            if mine and sorted(zip(call.prices, call.result, strict=True)) == wanted:
                return call
        return None

    def test_at_most_one_percent_of_goods_lines_sit_at_2000_units(self) -> None:
        for population in ("task", "session"):
            lines = [quantity for _, _, case in self.cases(population) for _, quantity in goods_quantities(case)]
            at_cap = sum(quantity == MAX_QUANTITY for quantity in lines)
            with self.subTest(population=population):
                self.assertGreater(len(lines), 1_000)
                self.assertLessEqual(at_cap, CAP_SHARE * len(lines), f"{at_cap} of {len(lines)} lines at 2,000")

    def test_under_one_percent_of_the_goods_lines_of_each_class_and_kind_sit_at_2000_units(self) -> None:
        """The cap share in every class (task lines) and every sequence kind (session lines), not only over all.

        A point mass at 2,000 units in one class, such as a class's own clamp
        or the old draw restored for one class, can stay under 1 percent of
        all task lines while reaching several percent of its class's lines:
        the old draw restored for C11 alone puts 68 of C11's 751 lines in
        these worlds at 2,000, 0.7 percent of all task lines, which the share
        over all lets pass. Each class bills about 750 to 870 goods lines in
        the 30 worlds and each sequence kind about 500 or more; the
        conditional ideal puts at most 0.08 percent of a class's lines at
        2,000 (C01, measured over 100 worlds), under one line here, while 1
        percent is 7.5 lines or more.
        """
        for population, units in (("task", vocab.CLASSES), ("session", vocab.SEQUENCE_KINDS)):
            lines: dict[str, list[int]] = {unit: [] for unit in units}
            for _, unit, case in self.cases(population):
                lines[unit] += [quantity for _, quantity in goods_quantities(case)]
            for unit in units:
                at_cap = sum(quantity == MAX_QUANTITY for quantity in lines[unit])
                with self.subTest(population=population, unit=unit):
                    self.assertGreater(len(lines[unit]), CLASS_LINES)
                    self.assertLess(at_cap, CAP_SHARE * len(lines[unit]), f"{at_cap} of {len(lines[unit])} at 2,000")

    def test_decade_shares_follow_the_conditional_ideal(self) -> None:
        generator = random.Random(SEED)
        for population in ("task", "session"):
            actual: collections.Counter[int] = collections.Counter()
            ideal: collections.defaultdict[int, float] = collections.defaultdict(float)
            unmatched = 0
            for world, _, case in self.cases(population):
                call = self.matched(world, case)
                if call is None:
                    unmatched += 1
                    continue
                for quantity in call.result:
                    actual[decade(quantity)] += 1
                samples = ideal_samples(generator, call, IDEAL_SAMPLES)
                for sample in samples:
                    for quantity in sample:
                        ideal[decade(quantity)] += 1 / len(samples)
            lines, weight = sum(actual.values()), sum(ideal.values())
            shares = [actual[index] / lines for index in range(len(DECADES))]
            expected = [ideal[index] / weight for index in range(len(DECADES))]
            with self.subTest(population=population):
                # Every task and session invoice bills the quantities of one TaskContext.quantities call, near miss
                # N7 included (its one line's quantity is drawn there within its tier's range, decision D33).
                self.assertEqual(unmatched, 0)
                for index, (share, target) in enumerate(zip(shares, expected, strict=True)):
                    self.assertLess(abs(share - target), DECADE_TOLERANCE, (DECADES[index], shares, expected))

    def test_c09_bills_quantities_only_through_the_shared_draw(self) -> None:
        """Every C09 invoice's quantities come from TaskContext.quantities; one line: the feasible range's draw."""
        checked = 0
        for world, class_id, case in self.cases("task"):
            if class_id != "C09":
                continue
            call = self.matched(world, case)
            with self.subTest(task=case.label):
                self.assertIsNotNone(call)
                assert call is not None
                self.assertEqual(call.name, "c09/quantity")
                if len(call.prices) == 1:
                    price, (low, high) = call.prices[0], case.params.total_range
                    smallest, largest = max(1, -(-low // price)), min(MAX_QUANTITY, high // price)
                    stream = Stream(world.attempt_seed, f"task/{case.label}/c09/quantity")
                    self.assertEqual(call.result, (stream.log_uniform(smallest, largest),))
                    checked += 1
        self.assertGreater(checked, 0)


if __name__ == "__main__":
    unittest.main()
