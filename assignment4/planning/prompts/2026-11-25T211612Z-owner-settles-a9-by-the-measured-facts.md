# The Owner Settles the A-9 Kill Criterion by the Measured Facts

- Captured at (UTC): 2026-11-25T21:16:12Z
- Source: project owner, current conversation of the M3 session; one answer
  chosen in a question dialog.
- Capture mode: faithful English translation from Chinese. The agent wrote the
  question, the options and their descriptions in Chinese; the owner chose one
  option.
- Capture note: the answer arrived shortly before this clock reading; its exact
  arrival time was not captured.
- Milestone: M3 (spike A-9, live check T-DEP-03).
- Authority: explicit user decision, in answer to the agent's question.
- Working branch: `a4/m3-walking-skeleton` at `b1ba81bb` (at capture time the
  head was `2db40dac`; the unpushed commits after `c2573d32` were rebuilt
  before the first push to shorten digests that the secret scanner matched).

## Translated request

The agent's question, translated: "The instance-replacement kills of a9 did not
produce an orphaned case either: after the revision was deleted, Cloud Run
still let the in-flight request finish (for example the request answered
normally 30 seconds after the deletion). Together with the client disconnects,
15 of 15 interrupted cases reached the right end state (0 lost), and 20 of 20
segments finished under the timeout. 'The tick resumes a dead segment' can only
be measured on Compose, where the process can be killed (in the drill, after
desk restarted, the next tick resumed the case, 1 payment). How should the
second criterion of T-DEP-03 be settled?" The options were:

- "Write a decision, settle it by the measured facts (recommended)": a decision
  record states that Cloud Run drains in-flight requests on a client disconnect
  and on a revision deletion, so a segment cannot be killed from outside on the
  deployed services; 15 of 15 interruptions lost 0 cases; the tick's resume of
  a dead segment is shown by the Compose drills and the database tests. No more
  code changes and no more runs. Grading risk medium (the literal requirement is
  a resume by the tick on the deployed services).
- "Add a test-only crash route to the deployment and run again": add to the
  deployed desk a test-only route, protected by the edge credential, that makes
  a named segment crash, redeploy, and the owner runs a9 again. Risk: a
  deliberate crash route in production code goes against the recorded decision
  that the deployment carries no fault switch (ADR 0052, item 8), and it is a
  security hazard; about one more hour.

The owner's answer, translated: "Write a decision, settle it by the measured
facts (recommended)"

## Agent interpretation

Explicit in the owner's answer:

- Record a decision that settles the second criterion of T-DEP-03 by the
  measured facts: on the deployed services a segment cannot be killed from
  outside, because Cloud Run drains in-flight requests on a client disconnect
  and on a revision deletion; 15 of 15 interruptions lost no case; the tick's
  resume of a dead segment is shown under Docker Compose and in the database
  tests.
- Make no further code change and no further run for A-9.

Agent reading, not the owner's words:

- The decision names the evidence of each part (the two a9 results, the drills
  of T-GATE-38 and T-GATE-39 and the tagged database tests) and states the
  grading risk; the deployment keeps no crash route.

Not granted by the answer: any other change, a paid call, or any push, pull
request or merge.
