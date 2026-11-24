"""Calls along one service-to-service edge, with and without the caller's identity token.

The caller runs on Cloud Run under its own service account and mints an identity token for the
target's URL from the metadata server. The target denies unauthenticated calls at the platform,
so the platform answers a call without a valid token itself: the answer then lacks the header that
the spike's container adds to every response. A call counts as refused when its status is 401 or
403 and no container answered it, and as accepted when it is 2xx and the target's container
answered it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import httpx

SERVICE_HEADER = "x-spike-service"
REFUSED_STATUSES = frozenset({401, 403})

Minter = Callable[[str], str]  # audience -> identity token


@dataclass(frozen=True)
class Edge:
    name: str
    caller: str
    target: str  # the role of the target service: desk or gate
    path: str


# The three edges of ADR 0014 that use the platform's identity.
GATE_TO_DESK = Edge("gate-to-desk", "gate", "desk", "/edge/resume")
SCHEDULER_TO_DESK = Edge("scheduler-to-desk", "scheduler", "desk", "/edge/tick")
SCHEDULER_TO_GATE = Edge("scheduler-to-gate", "scheduler", "gate", "/edge/tick")
EDGES = (GATE_TO_DESK, SCHEDULER_TO_DESK, SCHEDULER_TO_GATE)


@dataclass(frozen=True)
class CallOutcome:
    status: int  # 0 when no HTTP answer arrived
    answered_by: str | None  # the role that the container named, None when the platform answered

    def refused(self) -> bool:
        return self.status in REFUSED_STATUSES and self.answered_by is None

    def accepted_by(self, target: str) -> bool:
        return 200 <= self.status < 300 and self.answered_by == target


def metadata_minter(audience: str) -> str:
    """Mints an identity token of this service's account from the metadata server (Cloud Run only).

    google-auth is imported here, not at module level, so that a cold start does not pay for it."""
    import google.auth.transport.requests
    import google.oauth2.id_token

    # fetch_id_token carries no annotations; the variable gives the call a type.
    fetch: Callable[[google.auth.transport.requests.Request, str], object] = google.oauth2.id_token.fetch_id_token
    return str(fetch(google.auth.transport.requests.Request(), audience))


async def call_once(http: httpx.AsyncClient, url: str, token: str | None) -> CallOutcome:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = await http.post(url, headers=headers, json={"probe": "a8"})
    except httpx.HTTPError:
        return CallOutcome(0, None)
    return CallOutcome(response.status_code, response.headers.get(SERVICE_HEADER))


def summarize(
    edge: Edge, calls: int, without: Sequence[CallOutcome], with_identity: Sequence[CallOutcome]
) -> dict[str, Any]:
    return {
        "edge": edge.name,
        "caller": edge.caller,
        "target": edge.target,
        "path": edge.path,
        "calls_each_way": calls,
        "without_identity": {
            "statuses": [outcome.status for outcome in without],
            "refused": sum(outcome.refused() for outcome in without),
            "answered_by_container": sum(outcome.answered_by is not None for outcome in without),
        },
        "with_identity": {
            "statuses": [outcome.status for outcome in with_identity],
            "accepted": sum(outcome.accepted_by(edge.target) for outcome in with_identity),
        },
    }


async def exercise(http: httpx.AsyncClient, edge: Edge, base_url: str, calls: int, minter: Minter) -> dict[str, Any]:
    """`calls` calls without a token, then `calls` with a token minted for the target's URL."""
    url = base_url.rstrip("/") + edge.path
    without = [await call_once(http, url, None) for _ in range(calls)]
    try:
        token = await asyncio.to_thread(minter, base_url.rstrip("/"))
    except Exception as error:  # the summary records why no call with a token could be made
        result = summarize(edge, calls, without, [])
        result["with_identity"]["error"] = f"no identity token: {type(error).__name__}"
        return result
    with_identity = [await call_once(http, url, token) for _ in range(calls)]
    return summarize(edge, calls, without, with_identity)


def edge_passed(summary: dict[str, Any], calls: int, required: int) -> bool:
    """Refused without the token and accepted with it in every one of `calls` calls each way, where
    `calls` is at least `required` (T-GATE-31 counts 10 of 10); fewer calls never pass."""
    return (
        calls >= required
        and summary.get("calls_each_way") == calls
        and summary.get("without_identity", {}).get("refused") == calls
        and summary.get("with_identity", {}).get("accepted") == calls
    )
