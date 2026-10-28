# Coordinator Instruction: M7 Review Findings J1 to J12 Are Follow-Ups

- Captured at (UTC): 2026-10-28T08:12:09.341853+00:00
- Source: the coordinating Claude Code session, in a cross-session message to this
  M7 session at about 08:1xZ, after its hybrid review of `966e939..c7c1c8c`.
- Capture mode: paraphrase of the coordinator's English message. The review output
  is the coordinator's file, outside this repository; this session read it only.
- Relevant milestone: M7 (completion record); M8 inputs.
- Working branch: `a2/m7-container`, head `3111eff` when captured.

## Facts relayed (paraphrase)

- The review raised findings J1 to J12. None was confirmed as blocking or major.
- J1 is the finding that the SQLite text form reads only live values, so free pages
  and deleted rows are not scanned. Its finder rated it major. Both verifiers rated
  it minor, because this project's index build always writes a fresh collection.
- J2 to J12 are minor or nit:
  - J2: the splitlines mapping;
  - J3: a key split across SSE token frames is missed;
  - J4: the report guard has no Tavily rule;
  - J5: pip options are not checked;
  - J6: the K4 case handling is partial;
  - J7: the no-Git fallback picks up nested raw output;
  - J8: the leak checks have no unit tests;
  - J9: the first turn blocks the event loop for 1.4 to 2.2 s while the SDKs import;
  - J10: trailing whitespace in env values;
  - J11: the M8 input contradicts `--ignore-file`;
  - J12: the graceful timeout is not tied to M6's 3 s bound.
- Under the owner's 07:10:00Z conditional pre-approval (as relayed), these findings
  do not block the M7 merge.

## Instruction (paraphrase)

1. Do not fix the findings now.
2. Record them as follow-ups in the completion record. Note that J9, J11, and J1 are
   M8 inputs. For J1, a `VACUUM INTO` before the COPY would also make the image
   smaller.
3. Finish the rechecks, then report the final head and the PR comment draft.
4. Push nothing. The coordinator checks that the only changes since `c7c1c8c` are
   the main merge and records, and then merges.

## Effect

- A second completion addendum lists J1 to J12 as follow-ups, with J1, J9, and J11
  named as M8 inputs. No code, test, image, or verifier file changes.
- The exact-head check set runs again on the head that contains the addendum.
