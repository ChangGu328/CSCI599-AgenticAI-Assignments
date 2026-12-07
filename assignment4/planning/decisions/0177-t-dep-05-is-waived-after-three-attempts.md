# ADR 0177: T-DEP-05 Is Waived After Three Attempts on Release Candidate 4

- Captured at (UTC): 2026-12-07T23:27:00Z
- Status: accepted; the owner's decision of 2026-12-07 (prompt record
  2026-12-07T224600Z) to waive T-DEP-05 by a decision record if its third
  attempt failed; the wording is the agent's.
- Milestone: M10 (check T-DEP-05; exit).
- Source: the three T-DEP-05 attempts on the rc-4 deploy
  (m10-t-dep-05-scale-in-attempt-1-rc4-20261207.json,
  m10-t-dep-05-scale-in-attempt-2-rc4-20261207.json and
  m10-t-dep-05-scale-in-attempt-3-rc4-20261207.json).

## Context

T-DEP-05 scales every service to zero instances, waits out an idle window,
and asks for five things: new instances under the same revisions, equal probe
hashes, the probes read back on the new instances, the monitoring and ticks
restored, and the parked case and the vendor wait completed with no resends.
Attempt 1 failed through the driver script and a missing grant.
Attempt 2 passed four criteria and failed complete_no_resends: 0 resends, but
after two completion steps the parked case had parked again with
trace_unavailable (a trace sink write failed during desk's pickup, after its
reader call succeeded), and the vendor wait's round stayed open. desk logs no
record of the sink's error. The same two tasks completed in T-DEP-07's
completion step on the same release candidate. Attempt 3 again passed four
criteria and failed complete_no_resends: 0 resends and the parked case
completed, but the vendor wait parked first because its recheck could not
read the ledger and then, after a replan, with trace_unavailable.

## Decision

1. T-DEP-05 is waived for M10. The acceptance report lists it as waived by
   this record instead of as passed.
2. The measured results stay as they are: the scale-in, the probes, the
   read-back on new instances and the restore passed on rc-4; the completion
   criterion did not.
3. The two failures are recorded as open defects of rc-4 for M11 and M12:
   a trace sink write that fails parks a case with trace_unavailable, which
   desk's tick never takes up again, and desk does not log the sink's error;
   and after a vendor wait, the recheck of completed work can fail to read
   the ledger and park the case. The report states them where it describes
   the deployment's limits.

## Alternatives

- A fourth attempt: two of three attempts showed the same trace failure and
  its cause is not known, so another run may fail the same way; the owner
  chose not to run one.
- Fixing desk now: a code change needs a new release candidate, and every
  rc-4 check would have to run again before the deadline.

## Consequences

- Grading risk: medium. A grader who reads the acceptance report sees one
  waived exit check and two stated defects; hiding them would be worse.
- Technical risk: medium. A case whose trace write fails stays parked until a
  person acts, and the cause of the sink failure is unknown.
