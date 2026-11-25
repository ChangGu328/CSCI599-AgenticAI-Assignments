# The Owner Chooses Instance-Replacement Kills for the A-9 Live Check

- Captured at (UTC): 2026-11-25T11:17:13Z
- Source: project owner, current conversation of the M3 session; answers
  chosen in a question dialog with two questions.
- Capture mode: faithful English translation from Chinese. The agent wrote the
  questions, the options and their descriptions in Chinese; the owner chose an
  option of the first question and typed an answer to the second.
- Capture note: the answers arrived shortly before this clock reading; their
  exact arrival time was not captured. The second question concerned a line of
  the owner's pasted terminal output; the owner answered that no action is
  needed and asked that the line not be recorded, so this record leaves it out.
- Milestone: M3 (spike A-9, live check T-DEP-03).
- Authority: explicit user decision, in answer to the agent's question.
- Working branch: `a4/m3-walking-skeleton` at `f4d6ed69`.

## Translated request

The agent's first question, translated: "The second criterion of T-DEP-03 (A-9)
requires that an interrupted segment be resumed by the next tick. But on Cloud
Run the server finished each segment after the client disconnected: all 5 cases
reached the right end state by themselves before the tick (0 lost), so there
was no real orphaned case for the tick to resume. How to proceed?" The options
were:

- "Interrupt for real by instance replacement (recommended)": change the a9
  script so that each interruption creates a new desk revision and deletes the
  old one, so that the running segment ends with its instance, and the next
  tick then resumes it; the owner runs a9 once more (about 25 minutes, about USD
  0.1). Five extra desk revisions appear, and the last deploy restores the
  configuration. Risk: Cloud Run may refuse the deletion or drain the request,
  in which case the agent reports it.
- "Record as is and write a decision": no new run; record 20 of 20 segments
  under the timeout and the 5 disconnected cases reaching the right end state 5
  of 5; for "the tick resumes a dead segment" cite the Compose drill (desk
  restarted, then the tick resumed the case) and the database tests. Grading
  risk medium to high: the literal requirement is a resume by the tick on the
  deployed services.

The owner's first answer, translated: "Interrupt for real by instance
replacement (recommended)"

## Agent interpretation

Explicit in the owner's answer:

- Change the a9 live check so that each kill ends the running segment by
  replacing desk's instance (a new revision, then deletion of the old revision
  that served the request), and the next tick must resume each orphaned case
  to the end state of an unkilled run.
- The owner runs a9 once more; the extra revisions are acceptable, and the
  last deploy restores desk's configuration.

Agent reading, not the owner's words:

- The agent first checks the revision mechanics on desk without a sign-in (a
  new revision, the traffic switch and the deletion of the old revision) and
  records them; a refusal or a drain by Cloud Run is reported, not worked
  around.
- The variable that marks each new revision is removed by the final deploy,
  which sets desk's environment in full.

Not granted by the answer: any other resource change, a paid call beyond the
a9 run, or any push, pull request or merge.
