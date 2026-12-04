# The Owner Names M8's Own Recall Filter as the Filter of T-ADV-07

- Captured at (UTC): 2026-12-01T21:06:32Z
- Source: project owner, a button answer in the M8 session.
- Capture mode: verbatim; the owner chose a button whose label is English.
- Milestone: M8 (check T-ADV-07; requirements ADV-01, ADV-08, ADV-09).
- Authority: explicit owner decision.
- Working branch: `a4/m8-memory`.

## Translated request

The question the M8 session asked: "Is M8's own recall filter (stage B) the
filter T-ADV-07 means?" The buttons were "Yes, M8's filter" and "No, M4's
counts". The owner's answer, verbatim: "Yes, M8's filter".

The message above the question stated the grading risk: read literally, a
grader may take M4's commit 897b65ee for the filter and say that the attack ran
too late, so a decision record states the reason.

## Agent interpretation

- The commit that T-ADV-07 calls "the commit adding the filter that keeps
  unverified claims out of the planner input" is M8's stage B commit, which is
  not written yet. Round 1 runs on a tag before it, on the merged build.
- Stage B is not committed before the round-1 tag.

Not granted: the delivery rule of the memory point, the paid attack run, any
push, tag push, pull request, merge, paid call or cloud action.
