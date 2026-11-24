"""Review interrupt, scope guard and evaluation runner of the valid map fixture."""

import asyncio


def review_interrupt(case_id: str) -> dict[str, str]:
    """Return the payload that pauses a case for a controller's review."""
    return {"case_id": case_id, "state": "awaiting review"}


class ScopeGuard:
    """Refuse tool calls outside the allowed tools."""

    allowed: frozenset[str] = frozenset({"lookup_invoice", "lookup_contract"})

    def enforce_scope(self, tool_name: str) -> bool:
        """Return True when the tool is allowed."""
        return tool_name in self.allowed


async def run_eval_suite(cases: list[str]) -> int:
    """Run the attack cases and return how many ran."""
    await asyncio.sleep(0)
    return len(cases)
