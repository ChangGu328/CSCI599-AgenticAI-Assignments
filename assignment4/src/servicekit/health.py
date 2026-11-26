"""Dependency health: each dependency is probed with a timeout, and the report always answers.

The health endpoint answers HTTP 200 whatever fails, naming each dependency ok or degraded with a
reason (check T-GATE-36). A probe that hangs is cut by its timeout, so a hung dependency degrades
like a refused one (plan Section 5, failure handling). Probes run on every request: once a
dependency is restored, the next report says ok.
"""

from __future__ import annotations

import asyncio
import enum
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from .buildinfo import BuildInfo
from .faults import FaultKind, FaultPlan, InjectedRefusalError

DEFAULT_PROBE_TIMEOUT_SECONDS = 2.0


class State(enum.StrEnum):
    OK = "ok"
    DEGRADED = "degraded"


@dataclass(frozen=True)
class DependencyStatus:
    state: State
    reason: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"state": self.state.value, "reason": self.reason}


OK = DependencyStatus(State.OK)


def degraded(reason: str) -> DependencyStatus:
    return DependencyStatus(State.DEGRADED, reason)


Probe = Callable[[], Awaitable[DependencyStatus]]


@dataclass(frozen=True)
class Dependency:
    """A named dependency and its probe; `network` dependencies can be refused and hung."""

    name: str
    probe: Probe
    network: bool = False
    timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS


async def run_probe(dependency: Dependency, faults: FaultPlan) -> DependencyStatus:
    """The dependency's status, with the fault plan applied first and the timeout enforced."""
    fault = faults.for_dependency(dependency.name)

    async def probe() -> DependencyStatus:
        if fault is FaultKind.REFUSE:
            raise InjectedRefusalError("refused by the fault plan")
        if fault is FaultKind.HANG:
            await asyncio.sleep(dependency.timeout_seconds * 10)
        if fault in (FaultKind.HTTP_429, FaultKind.HTTP_5XX):
            return degraded(f"answering {fault.value.removeprefix('http_')} (fault plan)")
        if fault in (FaultKind.ABSENT, FaultKind.MALFORMED):
            return degraded(f"{fault.value} (fault plan)")
        return await dependency.probe()

    try:
        return await asyncio.wait_for(probe(), timeout=dependency.timeout_seconds)
    except TimeoutError:
        return degraded(f"no answer within {dependency.timeout_seconds:g} s")
    except ConnectionRefusedError:
        return degraded("connection refused")
    except Exception as error:  # a probe never raises past this point
        return degraded(f"probe failed: {type(error).__name__}")


async def health_report(
    build: BuildInfo,
    dependencies: tuple[Dependency, ...],
    faults: FaultPlan,
    problems: list[str],
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The JSON body of the health endpoint; every probe runs concurrently, each under its own timeout."""
    statuses = await asyncio.gather(*(run_probe(dependency, faults) for dependency in dependencies))
    states = {dependency.name: status for dependency, status in zip(dependencies, statuses, strict=True)}
    overall = State.OK if all(status.state is State.OK for status in statuses) and not problems else State.DEGRADED
    report: dict[str, Any] = {
        **build.as_dict(),
        "status": overall.value,
        "dependencies": {name: status.as_dict() for name, status in states.items()},
        "configuration_problems": list(problems),
        "fault_injection": faults.as_dict() or None,
    }
    if extra:
        report.update(extra)
    return report
