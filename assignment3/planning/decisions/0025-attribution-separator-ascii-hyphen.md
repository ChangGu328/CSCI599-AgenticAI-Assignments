# ADR 0025: Attribution Separator Is the ASCII Hyphen, No Substitution Statement

- Captured at (UTC): 2026-11-11T23:41:55Z
- Status: accepted. Decided by the owner. Supersedes ADR 0016, which was open.
- Relevant milestone: M0 owner gate; applies to every adapted file and to
  `PROCESS_LOG.md` (M10).
- Source: [hyphen and Pacific deadline](../prompts/2026-11-11T234155Z-hyphen-attribution-and-pacific-deadline.md).
- Decision ID: D25. Closes D16.

## Context

The handout writes the two attribution formats with an em dash. The repository
is strictly ASCII. ADR 0016 offered (a) the exact em dash with a narrow ASCII
exemption, or (b) the hyphen with the substitution stated once in the README and
the Process Log, and listed "the hyphen without a statement" as a rejected
alternative. One adapted file already exists with the hyphen form
(`a3_assistant/search_tools.py` line 1, written in M3 while ADR 0016 was open).

## Decision

1. Owner-decided: the code attribution comment and the Process Log attribution
   line both use space, ASCII hyphen, space as the separator:

   ```text
   # Adapted from <source URL> - <one-line rationale>
   ```

2. Owner-decided: no substitution statement is written, in the README, in
   `PROCESS_LOG.md` or anywhere else.
3. The ASCII rule keeps no exemption. T-INT-01 and T-INT-02 enforce the hyphen
   form in 100 percent of attribution lines.
4. The existing attribution line in `a3_assistant/search_tools.py` already has
   the decided form and needs no change.

## Alternatives

- Em dash with an ASCII exemption (ADR 0016 option a, the M0 reviewer's
  recommendation): not chosen by the owner.
- Hyphen with a stated substitution (ADR 0016 option b, the coordinating
  agent's recommendation in this conversation): not chosen by the owner.

## Consequences

- Grading risk: a grader who compares against the handout's literal format
  finds a hyphen where the handout shows an em dash, with no explanation in the
  submission. The agent stated this risk before the decision; the owner
  accepted it.
- Technical risk: none. No check, exemption list or root rule changes.
- Documents that still describe the separator as open are updated in the same
  work unit; ADR 0016 itself stays unchanged as the record of the question.
