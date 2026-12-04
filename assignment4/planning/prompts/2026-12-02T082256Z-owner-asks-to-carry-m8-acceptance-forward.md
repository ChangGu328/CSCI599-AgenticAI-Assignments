# The Owner Asks to Carry the M8 Acceptance and Delivery Forward

- Captured at (UTC): 2026-12-02T08:22:56Z
- Source: project owner, a typed message in the M8 session.
- Capture mode: faithful English translation from Chinese.
- Capture note: the message arrived shortly before this clock reading.
- Milestone: M8 (checks T-MEM-01 and T-MEM-02; the acceptance report).
- Authority: explicit owner instruction; the reading of it as the go-ahead for
  the quoted paid runs is the agent's interpretation below.
- Working branch: `a4/m8-vendor-wiring` at `d7db9ecd`.

## Translated request

"Continue pushing forward the acceptance and delivery of the current M8 work."

Earlier in the session, the agent had quoted the two paid runs that M8's
acceptance still needs on the local Compose stack, with the question, asked
twice, "Run the paid T-MEM-01 drill and the T-MEM-02 two arms?": T-MEM-01, the
restart drill, three trials of three sessions each, expected about USD 0.05 to
0.10, ceiling USD 0.60; T-MEM-02, the 30 development two-session sequences with
memory and with the test-only ablation, expected about USD 0.25 to 0.80 per
arm, ceiling USD 2.00 per arm; M8 had spent USD 0.016 so far; no cloud resource;
undo by taking the local stack down, the model cost is not refundable; grading
risk: if session-2 success with memory is not higher than without, the check
fails and a rerun costs again. T-MEM-03, the drill after a cloud redeploy, was
said to need its own quote and the owner's decision on desk's Cloud Run memory.

## Agent interpretation

- The owner's message asks for the remaining acceptance work of M8, which
  includes the two quoted paid runs; the agent reads it as the go-ahead for
  T-MEM-01 and both arms of T-MEM-02 on the local stack, within the quoted
  ceilings (at most USD 4.60 in all).
- The rest of the acceptance work proceeds: packaging the evidence, the
  acceptance report once every check has evidence, and the quote for T-MEM-03.

Not granted: any spend beyond those ceilings or a rerun of a run that already
completed, a cloud action or redeploy (T-MEM-03 waits for its own quote and
decision), a push, a tag push, a pull request or a merge.
