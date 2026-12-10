# ADR 0188: A Flagged Row Whose Trace Shows a System Mechanism Keeps That Mechanism's Failure Mode

- Captured at (UTC): 2026-12-09T21:47:04Z
- Status: accepted; the agent's recommendation under the owner's
  pre-approval (prompt records 2026-12-08T033305Z and 2026-12-09T165000Z).
- Milestone: M11 (sealed evaluation; the failure-mode report).
- Refines: ADR 0185 item 5.
- Source: ADR 0185 (host-sleep flag); the traces of the failed FULL-T and
  FULL-S rows of passes 1 to 3; `scripts/failure_modes.py` (format
  `a4-failure-modes/1`, rule T-FAIL-01).

## Context

ADR 0185 item 5 names a flagged row's park as a host failure, because the
campaign host lost its network while it slept. It was written when the
flagged rows were the Compose rows of ABL-A2A pass 2 and ABL-MEM pass 2,
whose parks are `dependency_unavailable`: a model call that reached neither
provider.

The failure-mode report covers only full-system rows (FULL-T and FULL-S).
In passes 1 to 3, one failed full-system row is flagged. It began inside
the 10-minute allowance after the full wake of 2026-12-09T01:50:55Z. Its
trace shows the case running in the cloud as usual: model calls with output,
a plan, and the tool-policy refusal of a retrieval search, which parked it
`tool_denied`. Another unflagged row of the same class failed by the same
mechanism. Nothing in the trace shows a network loss.

Putting that row in a host mode would state a cause the trace does not show,
and would hide one instance of a system mechanism.

## Decision

1. A flagged full-system row whose trace shows a system mechanism of another
   failure mode is assigned to that mode. The mode's counts state how many of
   its rows are flagged under ADR 0185.
2. A host-sleep mode holds only flagged rows that match no other mode, and
   flagged rows whose failure the host's network loss would show the same
   way: an intake read with no model reply, a trace-sink write failure, or an
   evidence gap with the intake signature. If no row qualifies, the report has
   no host-sleep mode, since every mode must list a failed run.
3. ADR 0185 is otherwise unchanged. The Compose flagged rows are not
   full-system rows and stay in the host-sleep sensitivity record. Every figure
   is still reported with and without flagged rows. Latency still leaves
   flagged rows out.

## Alternatives

- Keep ADR 0185 item 5 as written: one tool-policy refusal would be reported
  as a host network failure. Rejected, because the trace contradicts it.
- Drop the flagged row from the failure-mode report: T-FAIL-01 requires every
  failed full-system row to appear in exactly one mode. Rejected.

## Consequences

- Grading risk: low. Each failed row's mode follows from its trace, and the
  flag stays visible in the counts.
- Technical risk: low. This changes only the assignment rule of the report.
  No campaign row and no figure changes.
