"""Proportions, intervals, quantiles and spreads of the evaluation report (plan Section 7; checks T-EVAL-02, T-GATE-55).

The analysis plan (check T-GATE-55) fixes the primary metric (strict success), the class groups and the interval
method before the sealed set is opened. This module computes what it names, with every choice a parameter:

- ``proportion``: successes of n with the Wilson score interval, the interval of one pass;
- ``clustered_rate``: a rate pooled over passes with tasks as clusters (each task runs once per pass, so its runs are
  not independent), with the cluster-robust interval of a ratio estimator (``cluster_robust``) or a percentile
  bootstrap over tasks with a fixed seed (``cluster_bootstrap``);
- ``all_runs_share``: the share of tasks whose every run succeeded (the 3-of-3 share over three passes), with the
  tasks that lack a run listed apart instead of counted;
- ``quantile`` and ``summary``: quantiles with the method named (``nearest_rank``, ``linear`` or ``exclusive``), mean
  and median;
- ``spread``: a figure's minimum, maximum and mean across passes, as the reporting rules give every headline figure;
- ``strict_success_by_pass``, ``per_class_counts`` and ``failure_kinds``: the counts of task runs by pass, by class
  and by failure kind. A run ended by an infrastructure failure is a failure of its task in its pass (plan Section 7,
  reporting rules): the caller passes ``success`` false with the kind, and nothing here drops or repeats a run.

Standard library only; no model call, network, database or file.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import NormalDist

LEVEL_95 = 0.95
QUANTILE_METHODS = ("nearest_rank", "linear", "exclusive")
CLUSTER_METHODS = ("cluster_robust", "cluster_bootstrap")


class MetricError(ValueError):
    """Input that a metric cannot be computed from, such as a count above its total or an unknown method."""


def z_value(level: float) -> float:
    """The two-sided standard normal quantile of a confidence level, 1.96 for 0.95."""
    if not 0 < level < 1:
        raise MetricError(f"a confidence level lies strictly between 0 and 1, not {level}")
    return NormalDist().inv_cdf(0.5 + level / 2)


@dataclass(frozen=True)
class Interval:
    low: float
    high: float
    method: str
    level: float

    def as_json(self) -> dict[str, object]:
        return {"low": self.low, "high": self.high, "method": self.method, "level": self.level}


@dataclass(frozen=True)
class Proportion:
    successes: int
    n: int
    interval: Interval | None

    @property
    def rate(self) -> float | None:
        return self.successes / self.n if self.n else None

    def as_json(self) -> dict[str, object]:
        return {
            "successes": self.successes,
            "n": self.n,
            "rate": self.rate,
            "interval": self.interval.as_json() if self.interval else None,
        }


def wilson_interval(successes: int, n: int, level: float = LEVEL_95) -> Interval:
    """The Wilson score interval of successes of n."""
    if n <= 0 or not 0 <= successes <= n:
        raise MetricError(f"a Wilson interval needs 0 <= successes <= n and n > 0, not {successes} of {n}")
    z = z_value(level)
    rate = successes / n
    denominator = 1 + z * z / n
    centre = (rate + z * z / (2 * n)) / denominator
    half = z * math.sqrt(rate * (1 - rate) / n + z * z / (4 * n * n)) / denominator
    # At 0 or n successes the bound is exactly 0 or 1; the subtraction can leave a rounding residue (about 1e-17).
    low = 0.0 if successes == 0 else max(0.0, centre - half)
    high = 1.0 if successes == n else min(1.0, centre + half)
    return Interval(low, high, "wilson", level)


def proportion(successes: int, n: int, level: float = LEVEL_95) -> Proportion:
    """Successes of n with the Wilson interval; no interval for n = 0."""
    if n < 0 or not 0 <= successes <= max(n, 0):
        raise MetricError(f"a proportion needs 0 <= successes <= n, not {successes} of {n}")
    return Proportion(successes, n, wilson_interval(successes, n, level) if n else None)


def _clusters(outcomes_by_task: Mapping[str, Sequence[bool]]) -> list[tuple[int, int]]:
    clusters = [(sum(1 for outcome in runs if outcome), len(runs)) for runs in outcomes_by_task.values()]
    if not clusters or any(size == 0 for _, size in clusters):
        raise MetricError("a clustered rate needs at least one task and at least one run per task")
    return clusters


def _cluster_robust(clusters: Sequence[tuple[int, int]], level: float) -> Interval:
    k = len(clusters)
    total = sum(size for _, size in clusters)
    rate = sum(successes for successes, _ in clusters) / total
    if k < 2:
        return Interval(rate, rate, "cluster_robust", level)
    residuals = sum((successes - rate * size) ** 2 for successes, size in clusters)
    variance = k / (k - 1) * residuals / (total * total)
    half = z_value(level) * math.sqrt(variance)
    return Interval(max(0.0, rate - half), min(1.0, rate + half), "cluster_robust", level)


def _cluster_bootstrap(clusters: Sequence[tuple[int, int]], level: float, resamples: int, seed: int) -> Interval:
    if resamples < 100:
        raise MetricError("a cluster bootstrap needs at least 100 resamples")
    generator = random.Random(seed)
    k = len(clusters)
    rates: list[float] = []
    for _ in range(resamples):
        drawn = [clusters[generator.randrange(k)] for _ in range(k)]
        rates.append(sum(successes for successes, _ in drawn) / sum(size for _, size in drawn))
    rates.sort()
    tail = (1 - level) / 2
    return Interval(
        quantile(rates, tail, "nearest_rank"),
        quantile(rates, 1 - tail, "nearest_rank"),
        f"cluster_bootstrap(resamples={resamples}, seed={seed})",
        level,
    )


def clustered_rate(
    outcomes_by_task: Mapping[str, Sequence[bool]],
    level: float = LEVEL_95,
    method: str = "cluster_robust",
    resamples: int = 10_000,
    seed: int = 0,
) -> Proportion:
    """The rate pooled over every run of every task, with a task-clustered interval of the named method."""
    clusters = _clusters(outcomes_by_task)
    successes = sum(count for count, _ in clusters)
    n = sum(size for _, size in clusters)
    if method == "cluster_robust":
        interval = _cluster_robust(clusters, level)
    elif method == "cluster_bootstrap":
        interval = _cluster_bootstrap(clusters, level, resamples, seed)
    else:
        raise MetricError(f"the cluster method is one of {', '.join(CLUSTER_METHODS)}, not {method!r}")
    return Proportion(successes, n, interval)


@dataclass(frozen=True)
class AllRunsShare:
    share: Proportion
    runs_per_task: int
    incomplete: tuple[str, ...]

    def as_json(self) -> dict[str, object]:
        return {
            **self.share.as_json(),
            "runs_per_task": self.runs_per_task,
            "incomplete_tasks": list(self.incomplete),
        }


def all_runs_share(
    outcomes_by_task: Mapping[str, Sequence[bool]], runs_per_task: int = 3, level: float = LEVEL_95
) -> AllRunsShare:
    """The share of tasks with runs_per_task runs that succeeded in every one; tasks with another count are listed."""
    if runs_per_task < 1:
        raise MetricError("runs_per_task is at least 1")
    complete = {task: runs for task, runs in outcomes_by_task.items() if len(runs) == runs_per_task}
    incomplete = tuple(sorted(task for task in outcomes_by_task if task not in complete))
    successes = sum(1 for runs in complete.values() if all(runs))
    return AllRunsShare(proportion(successes, len(complete), level), runs_per_task, incomplete)


def quantile(values: Sequence[float], q: float, method: str) -> float:
    """The q-quantile of the values by the named method.

    ``nearest_rank``: the smallest value with at least q of the values at or below it (the value of rank
    ceil(q * n), the lowest value for q = 0). ``linear``: linear interpolation between order statistics at
    position (n - 1) * q, Hyndman and Fan type 7. ``exclusive``: interpolation at position (n + 1) * q, Hyndman and Fan
    type 6, clamped to the lowest and highest value.
    """
    if not values:
        raise MetricError("a quantile of no values")
    if not 0 <= q <= 1:
        raise MetricError(f"a quantile level lies between 0 and 1, not {q}")
    ordered = sorted(values)
    n = len(ordered)
    if method == "nearest_rank":
        return float(ordered[max(1, math.ceil(q * n)) - 1])
    if method == "linear":
        position = (n - 1) * q
    elif method == "exclusive":
        position = min(max((n + 1) * q - 1, 0.0), n - 1.0)
    else:
        raise MetricError(f"the quantile method is one of {', '.join(QUANTILE_METHODS)}, not {method!r}")
    lower = math.floor(position)
    upper = min(lower + 1, n - 1)
    fraction = position - lower
    return float(ordered[lower] + (ordered[upper] - ordered[lower]) * fraction)


def summary(values: Sequence[float], method: str, quantiles: Sequence[float] = (0.5, 0.95)) -> dict[str, object]:
    """n, mean, median and the named quantiles of the values, with the quantile method named."""
    if not values:
        return {"n": 0, "mean": None, "median": None, "quantiles": [], "quantile_method": method}
    return {
        "n": len(values),
        "mean": math.fsum(values) / len(values),
        "median": quantile(values, 0.5, method),
        "quantiles": [{"q": q, "value": quantile(values, q, method)} for q in quantiles],
        "quantile_method": method,
    }


def spread(values_by_pass: Mapping[str, float]) -> dict[str, object]:
    """A figure's value in each pass with its minimum, maximum and mean across the passes."""
    if not values_by_pass:
        raise MetricError("a spread of no passes")
    values = list(values_by_pass.values())
    return {
        "by_pass": dict(sorted(values_by_pass.items())),
        "min": min(values),
        "max": max(values),
        "mean": math.fsum(values) / len(values),
        "passes": len(values),
    }


@dataclass(frozen=True)
class TaskRun:
    """One run of one task in one pass, scored: success is strict success; failure_kind names a failure's kind."""

    task_id: str
    pass_id: str
    success: bool
    task_class: str | None = None
    failure_kind: str | None = None
    fallback: bool = False


def _check_runs(runs: Iterable[TaskRun]) -> list[TaskRun]:
    listed = list(runs)
    seen: set[tuple[str, str]] = set()
    for run in listed:
        key = (run.task_id, run.pass_id)
        if key in seen:
            raise MetricError(f"task {run.task_id} has two runs in pass {run.pass_id}; no run is repeated")
        seen.add(key)
        if run.success and run.failure_kind is not None:
            raise MetricError(f"task {run.task_id} in pass {run.pass_id} succeeded and names a failure kind")
    return listed


def strict_success_by_pass(runs: Iterable[TaskRun], level: float = LEVEL_95) -> dict[str, Proportion]:
    """Strict success of each pass with its Wilson interval."""
    listed = _check_runs(runs)
    passes = sorted({run.pass_id for run in listed})
    return {
        pass_id: proportion(
            sum(1 for run in listed if run.pass_id == pass_id and run.success),
            sum(1 for run in listed if run.pass_id == pass_id),
            level,
        )
        for pass_id in passes
    }


def outcomes_by_task(runs: Iterable[TaskRun]) -> dict[str, list[bool]]:
    """The successes of each task's runs, in pass order, for clustered_rate and all_runs_share."""
    grouped: dict[str, list[tuple[str, bool]]] = {}
    for run in _check_runs(runs):
        grouped.setdefault(run.task_id, []).append((run.pass_id, run.success))
    return {task: [success for _, success in sorted(items)] for task, items in sorted(grouped.items())}


def per_class_counts(runs: Iterable[TaskRun]) -> dict[str, dict[str, dict[str, int]]]:
    """Successes and runs per class and pass; a run without a class counts under 'unclassed'."""
    counts: dict[str, dict[str, dict[str, int]]] = {}
    for run in _check_runs(runs):
        cell = counts.setdefault(run.task_class or "unclassed", {}).setdefault(run.pass_id, {"successes": 0, "n": 0})
        cell["n"] += 1
        cell["successes"] += int(run.success)
    return {name: dict(sorted(by_pass.items())) for name, by_pass in sorted(counts.items())}


def failure_kinds(runs: Iterable[TaskRun]) -> dict[str, dict[str, int]]:
    """Per pass: failed runs by kind ('unspecified' when none is named) and runs completed on the fallback route."""
    found: dict[str, dict[str, int]] = {}
    for run in _check_runs(runs):
        cell = found.setdefault(run.pass_id, {})
        if not run.success:
            kind = run.failure_kind or "unspecified"
            cell[kind] = cell.get(kind, 0) + 1
        if run.fallback:
            cell["fallback_runs"] = cell.get("fallback_runs", 0) + 1
    return {pass_id: dict(sorted(kinds.items())) for pass_id, kinds in sorted(found.items())}


def rate_difference(first: Proportion, second: Proportion) -> float | None:
    """The first rate minus the second (for example the full system against an ablation on the same tasks)."""
    if first.rate is None or second.rate is None:
        return None
    return first.rate - second.rate
