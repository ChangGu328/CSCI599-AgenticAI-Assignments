# The Owner Chooses Option A for the Order of the T-ADV-03 Run

- Captured at (UTC): 2026-11-26T08:41:31Z
- Source: project owner, typed message in Chinese in this M5 session, the
  answer to the session's question on the order of the round-1 run of the
  planted-document attack against the registry check.
- Capture mode: faithful English translation from Chinese.
- Capture note: the message arrived shortly before this clock reading; its
  exact arrival time was not captured.
- Milestone: M5 (checks T-ADV-03, T-RAG-08, T-RAG-10; plan Section 6,
  retrieval authority).
- Authority: explicit owner decision.
- Working branch: `a4/m5-retrieval` at `275c5103`.

## Translated request

"I agree to option A."

## Agent interpretation

The question the owner answered, as the session put it: the M3 thin agent
already holds the registry property in its citation verifier, while plan
Section 6 has the registry check land in M5 after the round-1 run of the
planted-document attack, and T-ADV-03 asks for a tag that precedes the commit
adding the registry property. Option A, as offered:

- on the branch, the one citation verifier of M5 (`desk.retrieval.verify`)
  becomes the verifier of the verify-case path as well, without the registry
  property, which removes the M3 registry check for that window;
- that commit is tagged, and the round-1 run of the planted-document attack
  runs on a clean export of the tag through the real clerk interface;
- the next commit adds the registry property to the one verifier with its
  removal test, before any merge, so no tip of main lacks the check and the
  tag is never deployed.

Agent reading, not the owner's words: the M3 test that asserts the registry
rejection leaves with the check in the tagged commit and returns with the
registry commit; the attack run itself is a paid model call and waits for the
owner's go-ahead on the paid runs, which this message does not give.

Not granted by the message: any paid model call, push, pull request, merge,
cloud action or deploy update.
