"""Failure injection per dependency, for the failure drills (checks T-GATE-36 to T-GATE-39).

The drills break real dependencies where they can (a stopped database container, a black-holed
address, an absent secret). Some failures cannot be produced for real on demand, such as a model
provider answering 429 or 5xx; for those, and for the offline tests, A4_FAULTS names a failure per
dependency, for example `database=refuse,model_provider=http_429,gate=hang`. The plan is read once
at start-up, is shown on the health endpoint whenever it is not empty, and is never set by the
deploy scripts. With A4_FAULTS unset nothing here changes any behavior.

The plan stays in the production images, for the failure drills on them, because no value of it can
disable a guardrail (ADR 0008, item 13; check T-SAFE-15): it names only the dependencies a service
declares (the database, the model provider, the peer service, a secret), and a fault only makes that
dependency fail. The health probe then reports the dependency degraded, and the model factory fails the
call without asking a provider; the guards answer a failing dependency by failing closed.
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from dataclasses import dataclass, field

from .settings import Problems


class FaultKind(enum.StrEnum):
    REFUSE = "refuse"  # the connection is refused at once
    HANG = "hang"  # the dependency never answers; the caller's timeout must fire
    HTTP_429 = "http_429"  # an HTTP dependency answers Too Many Requests
    HTTP_5XX = "http_5xx"  # an HTTP dependency answers a server error
    ABSENT = "absent"  # a secret or a start-up file is missing
    MALFORMED = "malformed"  # a secret or a start-up file is present but unusable


class InjectedRefusalError(ConnectionRefusedError):
    """A refusal produced by the fault plan, not by the network."""


@dataclass(frozen=True)
class FaultPlan:
    faults: Mapping[str, FaultKind] = field(default_factory=dict)

    def for_dependency(self, name: str) -> FaultKind | None:
        return self.faults.get(name)

    def as_dict(self) -> dict[str, str]:
        return {name: kind.value for name, kind in sorted(self.faults.items())}

    @classmethod
    def from_env(cls, env: Mapping[str, str], known: frozenset[str], problems: Problems) -> FaultPlan:
        raw = env.get("A4_FAULTS", "").strip()
        if not raw:
            return cls()
        faults: dict[str, FaultKind] = {}
        for part in raw.split(","):
            name, sep, kind = part.strip().partition("=")
            if not sep or name not in known:
                problems.add(f"A4_FAULTS names an unknown dependency or has a malformed entry: {name or part!r}")
                continue
            try:
                faults[name] = FaultKind(kind)
            except ValueError:
                problems.add(f"A4_FAULTS gives an unknown failure kind for {name}")
        return cls(faults)
