# The Owner Restarts T-GATE-82 on Release Candidate 4

- Captured at (UTC): 2026-12-07T02:35:00Z
- Capture correction: first written as 2026-12-07T02:38:00Z, later than
  its ledger event; corrected on 2026-12-07; the file was renamed to match.
- Source: project owner, short messages in Chinese in this M10 session.
- Capture mode: faithful English translation.
- Capture note: the messages arrived between about 01:51Z and 02:26Z; this is
  the time of capture.
- Milestone: M10 (check T-GATE-82).
- Authority: explicit owner action. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Translated request

1. "Started running." (the third attempt, on the release-candidate-4 deploy)
2. "What is the current status?"
3. "Stopped, and started running again." (after the agent reported the beat-9
   defect of the demo driver, fixed it in ADR 0171 and recommended a restart
   from run 1)

## Agent interpretation

The third attempt is kept as a failed attempt (evidence file
m10-t-gate-82-attempt-3-20261207.json). The fourth attempt runs on rc-4 with
the fixed driver, from run 1 to run 20. Its run 1 started at 02:29:22Z. The
agent moved the third attempt's run files aside before the fourth attempt
wrote any.
