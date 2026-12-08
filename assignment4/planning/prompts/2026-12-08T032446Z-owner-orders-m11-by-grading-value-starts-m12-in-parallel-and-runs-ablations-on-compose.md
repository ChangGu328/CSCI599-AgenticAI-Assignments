# The Owner Orders M11 by Grading Value, Starts M12 in Parallel and Runs the Ablations on Compose

- Captured at (UTC): 2026-12-08T03:24:46Z
- Source: project owner, answers to three questions the agent asked in the
  M11 session, received shortly before this capture.
- Capture mode: faithful English translation from Chinese; the owner picked
  one of the offered options for each question.
- Milestone: M11 (sealed evaluation, attack round 2 and freeze), with M12
  started in parallel; checks T-EVAL-02, T-ADV-08, T-MEM-16; ADR 0152 item O4;
  ADR 0181 item 14; test-set specification 13.4 and 13.5.
- Authority: explicit owner choices; the reading below is the agent's
  interpretation.
- Working branch: `a4/m11-sealed-evaluation`.

## Context

A read-only survey of the campaign tooling, with its main claims checked
against the code, found the following. On the deployed release candidate a
single task can run, but several pieces are still missing:

- the batch resets of specification 13.4;
- the two-session sequences;
- the ablations, because the production desk image ignores the test-only
  wiring variables (`src/desk/casework.py`), and the deployment offers the
  agent wiring alone;
- attack round 2;
- the judges of four checks.

The agent estimated 2.5 to 4 days for M11 at full specification. About 3.2
days remain before the deadline, and M12 is still to come.

## Questions as asked (translated)

1. How should M11 proceed? Options:
   - order the whole of M11 by grading value (recommended). First the three
     FULL-T passes, BASE, tokens, weekly cost and failure modes; then the
     ablations; then FULL-S and ABL-MEM; then attack round 2. Use the time
     savings the specification allows, such as the 13.5 rule for passes 2 and
     3. Anything not done by the deadline is reported as not done;
   - follow the specification's order item by item.
2. Should the parts of M12 that do not depend on the M11 results start now in
   another session? Options: start in parallel now (recommended), in its own
   worktree and branch, touching no M11 file and reading no held-out data; or
   wait until M11 is done.
3. Where should BASE and the ablations ABL-PLAN, ABL-RAG, ABL-MEM and ABL-A2A
   run, since they need the desk evaluation image? Options:
   - local Compose with the release-candidate images (recommended). This
     follows ADR 0152 item O4 (the evaluation image is never deployed) and the
     campaign manifest's compose topology for these configurations. It needs
     Docker on the local machine and a pull of the release-candidate images by
     digest from the project's Artifact Registry;
   - deploy the evaluation image to Cloud Run, against ADR 0152 item O4,
     T-DEP-13 and T-GATE-41.

## Translated request

The owner's answers:

- "Order by grading value (Recommended)";
- "Start in parallel now (Recommended)";
- "Local Compose with the RC images (Recommended)".

## Agent interpretation

- M11 keeps its full scope. The work and the runs follow this order:
  1. FULL-T, three passes on the deployed release candidate, with BASE,
     tokens per session, weekly cost and failure modes;
  2. the ablations;
  3. FULL-S and ABL-MEM;
  4. attack round 2.
  Time savings come only from what the specification allows. An item left
  unfinished at the deadline is reported as unfinished, never as done.
- The M11 session starts an M12 session in this project, in its own worktree
  and branch cut from `origin/main`. It works on the M12 parts that need no
  M11 result, leaves placeholders for every result figure, touches no M11 file
  and reads no held-out data.
- BASE, ABL-PLAN, ABL-RAG, ABL-MEM and ABL-A2A run on local Compose. They use
  the release-candidate images, pulled by digest from the project's Artifact
  Registry, with the evaluation image's test-only wiring. Each figure is
  labelled with its topology and mode (ADR 0181 item 14). ABL-HITL runs on the
  deployed topology with the harness's auto-approving controller.
- This answer allows Docker on the local machine and the image pull for these
  runs. It does not grant opening the held-out set, a cloud change, a push, a
  pull request or a merge. Those are asked when the tooling has passed its
  offline checks.
