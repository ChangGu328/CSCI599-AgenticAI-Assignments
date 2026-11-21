"""The scheduler stand-in of spike A-8: a one-off Cloud Run job under its own service account.

It calls the tick endpoints of desk and gate, first without and then with an identity token of its
service account, and prints one JSON line, which the A-8 probe reads back from Cloud Logging. The
probe passes the target URLs, the number of calls and a run identifier as environment overrides of
the execution (`python -m cloudspike.edge_identity.sched`).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Mapping
from typing import Any

import httpx

from .. import names
from ..commands import SCHED_RECORD
from ..settings import is_service_url
from .calls import SCHEDULER_TO_DESK, SCHEDULER_TO_GATE, Minter, exercise, metadata_minter

MAX_CALLS = 50


async def _exercise(
    desk_url: str, gate_url: str, calls: int, minter: Minter, transport: httpx.AsyncBaseTransport | None
) -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=30.0, transport=transport) as http:
        return [
            await exercise(http, SCHEDULER_TO_DESK, desk_url, calls, minter),
            await exercise(http, SCHEDULER_TO_GATE, gate_url, calls, minter),
        ]


def main(
    env: Mapping[str, str] | None = None,
    minter: Minter = metadata_minter,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    source = os.environ if env is None else env
    run_id = source.get("SPIKE_RUN_ID", "")
    desk_url = source.get("SPIKE_TARGET_DESK_URL", "")
    gate_url = source.get("SPIKE_TARGET_GATE_URL", "")
    raw_calls = source.get("SPIKE_EDGE_CALLS", "10")
    problems = []
    if not is_service_url(desk_url, names.DESK):
        problems.append("SPIKE_TARGET_DESK_URL is not a URL of the desk service")
    if not is_service_url(gate_url, names.GATE):
        problems.append("SPIKE_TARGET_GATE_URL is not a URL of the gate service")
    if not raw_calls.isdigit() or not 1 <= int(raw_calls) <= MAX_CALLS:
        problems.append(f"SPIKE_EDGE_CALLS must be an integer from 1 to {MAX_CALLS}")
    record: dict[str, Any] = {"spike_record": SCHED_RECORD, "run_id": run_id, "caller": names.SCHED}
    if problems:
        print(json.dumps({**record, "ok": False, "problems": problems}), flush=True)
        return 2
    edges = asyncio.run(_exercise(desk_url, gate_url, int(raw_calls), minter, transport))
    execution = source.get("CLOUD_RUN_EXECUTION", "local")
    print(json.dumps({**record, "ok": True, "execution": execution, "edges": edges}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
