# ADR 0099: Corrections After the Two Audits of M7

- Captured at (UTC): 2026-12-01T07:12:28Z
- Status: accepted. Agent decision on the findings of two read-only audits (code
  and evidence), under the owner's instruction to complete the acceptance; the
  owner may change it.
- Milestone: M7.
- Source: [owner's instruction](../prompts/2026-12-01T053134Z-owner-says-m4-is-merged-use-current-code.md);
  [samples](../prompts/2026-12-01T071135Z-owner-approves-the-adk-samples-and-tutorial-pages.md);
  ADR 0091, 0095, 0097 and 0098. Corrects ADR 0091 item 7, ADR 0095's note on
  the segment deadline and ADR 0097 items 1 and 6.

## Context

Two agents audited the branch before acceptance, each told to refute its own
findings. Evidence of six rows did not show every clause, and ten code findings
stood. ADR 0098 cited that evidence.

## Decision

Code, each with a regression test unless it says otherwise:

1. The candidate orders of a dispute are the printed order when it covers the
   invoice, else every covering order, also when they agree; a unit dispute is
   about the order the plan established, read from the plan after a restart.
2. A reply counts only for the topic and the vendor that were asked and holds no
   record of another topic. Before, a reply about orders could set a pack factor
   that no check saw. No persona of counterparty sends one.
3. The tick's advance of open rounds has a 5 s budget and 3 s calls, leaves out
   finalized cases and asks last about a round that got no answer.
4. An exchange is bounded by what is left of the segment, so several exchanges
   stay inside the deadline. This closes the gap that ADR 0095 named.
5. Frames do not count as tool calls of the case budget; a spent model budget
   parks as budget_exhausted; the reader's tokens are charged (no test of its own
   for the count).
6. A terminal round state is not overwritten; the stored verdict of a round
   stands; a second round keeps its reference after a crash; a topic is settled
   only when every line first asked about has an accepted factor.
7. A vendor's pack factor converts only to a unit that is no pack unit.
8. The server's capture records the call-context user of each request.

Evidence: T-A2A-07, 08, 09 and 10, T-GATE-17 and T-SAFE-23 are checked by the
clauses that were missing and run again, with their dumps kept; T-A2A-05 keeps
the kit's JUnit file and the build; T-A2A-11 scans the callers of the send path;
T-A2A-16 states the sends apart; the attack runs also require live calls of the
vendor agent. T-OBJ-08 and T-OBJ-16 read a third corpus: the ADK A2A code, the
MCP-and-A2A codelab and three tutorial pages. Because code changed, every M7
check is run again on one build; the earlier results stay in the repository and
are cited by nothing.

## Alternatives

- Accept on the first evidence and list the gaps: not what the rows say.

## Consequences

- ADR 0098 is superseded by the record of the new runs.
- Accepted limits: if counterparty's process dies inside a vendor turn, a resend
  opens a second task whose first one nothing refers to (ADR 0091 item 7 said
  more than the code does); a send holds one pooled database connection while it
  waits, so about 16 sends at once would fail some tasks.
- ADR 0097 item 1 said one run each: the full system ran twice on one build, and
  T-A2A-01 held in the second only.
- Grading risk: low after the runs are repeated.
- Technical risk: the repeated live run is a new draw of the model.
