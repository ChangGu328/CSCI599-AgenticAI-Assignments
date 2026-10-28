# Coordinator Instruction: Light Work Only Until AC Power Is Connected

- Captured at (UTC): 2026-10-28T04:30:42.395253+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  M9a session, sent at 04:25Z (the coordinator's time) and delivered after this
  session had started the R20 author round (about 04:27Z).
- Capture mode: the coordinator's English message, quoted.
- Relevant milestone: M9 (part M9a).

## Message (coordinator's words)

"The Mac is on battery at 32%, with about 47 minutes left. Until I tell you AC power
is connected, do not run the full test suite, long probes or the author round. Do
light work only: code edits with targeted single tests, and the records. Commit when
your tree is consistent. A shutdown would interrupt every session."

## Effect on the work

- The R20 replacement round (resumed author session, `--max-budget-usd 8`) was
  stopped at 04:28Z, after 6 tool calls: Glob of its folder, Read of pep-3129, Grep
  and Read of pep-0318, Read of the set, and one Edit of the set. It wrote nothing to
  its report and ran no self-check. The CLI reported no cost for the stopped process.
  Its stream-json log is kept outside the repository (SHA-256 `e7c519851e6e05c67dd6f5b25cff06b82ca59f786daf13947c57d1646f2976f0`).
- The author's folder keeps that edit. The round resumes in the same session when
  AC power is connected, and its result is validated and frozen only then. The
  frozen v1 set in the repository is unchanged.
- No full test suite, long probe, author round, or paid run until the coordinator
  reports AC power.
