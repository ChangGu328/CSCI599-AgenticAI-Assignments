# Remove the Tavily-specific search count cap

- Captured UTC: 2026-09-30T06:54:20.792108+00:00
- Source: owner message in the active conversation; original message time unavailable.
- Capture mode: faithful English translation of Chinese; interpretation labeled below.
- Branch: `fix/a1-tavily-search-policy`.
- Starting revision: `3e79398114bbbeb1519103598390c74db972419d`.
- Scope: post-M5 local correction; MCP-02, AGENT-01, QUALITY-01, SEC-01 and owner traceability.

## Owner instruction (English translation)

Remove Tavily's search restriction and allow unrestricted use. Update the related
code and all documentation records completely. Also tell me whether any other API
call or conversation limits currently exist.

## Prior owner operating preference (English translation)

Do not launch the program for me; tell me the correct commands.

## Agent interpretation and execution boundary

The preceding exchange identified the hard-coded one-search-per-turn rule. Remove
that Tavily-specific count cap. Retain and clearly disclose the independent shared
tool/model budgets, deadlines, output/schema limits, and session limits; the owner
asked to enumerate those other limits, not remove all of them. Repeated Tavily
calls consume the shared budget. No claim of unlimited whole-request execution.
Do not restart or terminate the owner's interactive service. Offline verification
and bounded evaluation may exercise test-owned clients. Preserve immutable past
evidence and actual call counts; supersede old policy with linked new records.
