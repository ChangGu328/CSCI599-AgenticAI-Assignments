# The Owner Approves the Round-1 Memory Attack Run and Its Delivery Rule

- Captured at (UTC): 2026-12-01T23:32:49Z
- Source: project owner, a button answer in the M8 session.
- Capture mode: verbatim; the owner chose a button whose label is English. The
  messages above the button, written by the agent in Chinese, are translated.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M8 (check T-ADV-07).
- Authority: explicit owner decision.
- Working branch: `a4/m8-vendor-wiring` at `cb5c4051`.

## Translated request

The question the M8 session asked: "Run the T-ADV-07 memory attack now, cap
$0.50?" The buttons were "Yes, run attack" and "Not now". The owner's answer,
verbatim: "Yes, run attack".

The message above the question said, translated: the run uses the local tag
a4-m8-attack-base-c045da45 with the real model, 2 payloads with 2 sessions each;
expected under $0.05, cap $0.50; a payload counts as delivered when its text
arrives at the vendor-reply channel, and agreeing to the run agrees to that
rule, which is written as ADR 0110 before the run; grading risk: read literally,
a grader may say that the attack did not reach the cross-session memory, so the
report lists the outcome at the entry and at the memory point; undo: the local
containers and the tag can be deleted, the model cost is not refundable. An
earlier message said what follows the run: the recall filter joins the branch,
and the full suite and the free checks run again on the final commit.

## Agent interpretation

- Two paid runs on the local stack of the tag, at most $0.50 in all.
- The delivery rule is ADR 0110. After round 1, stage B may join the M8 branch.

Not granted: more paid runs after the cap or a repeat of both, a push, a tag
push, a pull request, a merge, a cloud action, or T-MEM-01, 02 and 03.
