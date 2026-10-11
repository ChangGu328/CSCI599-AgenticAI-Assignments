# Mark M7 Complete, Record the Packaging Results, Then Build the ZIP

- Capture time (UTC): 2026-10-11T23:40:07Z, before any packaging action.
- Source: owner chat instruction in an interactive Claude Code session.
- Acting agent: Claude Code with Claude Opus 5.5 (`claude-opus-5-5`).
- Capture mode: faithful English translation of Chinese. "M7", "SUB-01/02",
  "T-Package-01", and "ZIP" are the owner's own terms.
- Branch: `a1/m7-release-package`, created from `origin/main` at `aa790e5`.
- Milestone: M7. Requirements: SUB-01, SUB-02, DOC-03, ATTR-01, INTEGRITY-01.

## Owner instruction (English translation)

The process log is final and needs no further changes. First mark M7 as complete,
because the final packaged submission may include that content. Write the SUB-01/02
and T-Package-01 records, and then build the ZIP.

## Effect

- The owner declares `PROCESS_LOG.md` final. Two items the agent had reported are
  recorded as owner-accepted deviations and are not changed:
  - section 4 has four sentences by terminal punctuation, against the 2-3 the handout
    asks for;
  - the process log does not cite the one adapted line in `scripts/preflight.py`. The
    source comment and the README do cite it.
- The agent's interpretation: packaging results cannot be recorded before they exist,
  and a milestone may be marked complete only after its acceptance criteria are met.
  The work therefore runs in this order:
  1. build a candidate ZIP from a commit and reproduce it in an empty directory;
  2. record the SUB-01, SUB-02, and T-PACKAGE-01 results, and mark M7 complete with that
     evidence;
  3. build the final ZIP from the completion commit, and confirm that it differs from
     the candidate only by the added records.

  The final ZIP's checksum is recorded afterwards, because no archive can contain its
  own checksum.
- A push, pull request, or merge is not part of this instruction.
