# Owner Question on the Firestore Checkpointer Decision

- Captured at (UTC): 2026-10-25T10:51:58.104664+00:00
- Source: project owner, current conversation.
- Capture mode: faithful English translation from Chinese.
- Relevant milestone: M1 (ADR 0007 item 6); affects M6 (DEP-05).
- Authority: owner question that reopens an agent decision. It is not a new
  instruction.
- Working branch: `a2/m1-compatibility`.

## Translated message

"On my local main branch I cannot see .env.example, and I cannot switch to the
working branch because you are using it. I also have a question about one
decision on the multi-turn memory implementation: what does 'I did not use the
community Firestore checkpointer because it declares no license and has only one
maintainer, so putting it into a graded submission carries integrity and
supply-chain risk' mean?"

## Effect

- `.env.example` is uncommitted in the session worktree on
  `a2/m1-compatibility`. The agent opened it in the app's file pane and
  explained that `.env` can be created in the main checkout without switching
  branches, because `.env` is ignored by Git.
- Re-checking the claim showed it was wrong: the package declares an MIT license
  through its PyPI classifier and ships a LICENSE file. ADR 0008 records the
  correction and reopens the decision.
