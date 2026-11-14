# ADR 0053: The Owner Accepts the Split of Three M5 Checks

- Captured at (UTC): 2026-11-13T08:45:35Z
- Status: accepted. Owner-decided: the split in point 5 of ADR 0052. Agent
  reading: what that leaves open, listed below.
- Relevant milestone: M5, M8, M10.
- Source: [owner accepts the split](../prompts/2026-11-13T084535Z-owner-accepts-m5-check-split.md);
  ADR 0052; `planning/evidence/m5-offline-checks-20261113.json`.
- Decision ID: D53. Settles the proposed point 5 of ADR 0052. The other
  points of ADR 0052 stay as written there.

## Context

ADR 0052 proposed which part of T-MEM-05, T-MEM-07 and T-SEC-14 an offline
work unit has to show in M5 and which part waits for the deployed agent or
for the owner's review. It was recorded as proposed because a deferred part
is never a passed part and only the owner can accept such a reading.

## Decision

1. For milestone M5 the three checks are judged on the offline part named in
   ADR 0052 point 5. The evidence of 2026-11-13 shows those parts met.
2. The deployed parts (T-MEM-05 probes, T-MEM-07 cross-channel recall and
   startup log) stay exit checks of M8 and M7. The review half of T-SEC-14
   stays owed at M10. No wording and no threshold changes in
   `planning/TEST_PLAN.md`.
3. M5 is still not marked complete. T-DOC-03 lacks the CI run on a pull
   request head, and M5 depends on M2, which is not marked complete.

## Alternatives

- Keep the three checks fully open until M8. Not chosen by the owner.

## Consequences

- Grading risk: the split moves no risk away. If the plugin hooks do not fire
  in a real gateway, or the probes fail on the deployed agent, the failure
  appears at M8, late. A local Hermes turn before M7 would show it earlier.
- Grading risk: the open rows of `planning/ACCOUNT_INVENTORY.md` are not
  settled by this decision and still need the owner before M10.
- Technical risk: none added.
