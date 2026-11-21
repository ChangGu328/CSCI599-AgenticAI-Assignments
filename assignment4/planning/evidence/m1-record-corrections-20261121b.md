# Corrections to Earlier M1 Records, Third Note

- Recorded at (UTC): 2026-11-21T03:15:12Z
- Written after the delta review of pull request 70 and its merge.

The records named below are immutable. This file states what each of them left
unclear or stated too strongly, and where the correction lives. Nothing here
changes a decision.

1. The second correction note, `planning/evidence/m1-record-corrections-20261121.md`
   (event `20261121T015150491780Z-note-cdf1690737`), item 1, third bullet: the
   search it rests on ran on 2026-11-20 at about 22:39Z. It read every session
   transcript file in the local Claude Code projects folder that changed after
   22:00Z (23 files, the M2 session's and its agents' included) for Git
   checkout and switch commands stamped from 22:25Z to 22:40Z, and found none
   apart from the agent's own switch back at 22:36Z.
2. The same note, item 1, fourth bullet, says that the worktree lies inside
   the folder that the IDE opened. Its basis: the IDE's Git log names the
   repository's root folder as the root of its three checkout commands. Which
   folder the IDE opened as its project was not checked.
3. The same note, item 5, names ADR 0032 and the comment in `pyproject.toml`
   as crediting ADR 0016 with keeping the spikes out of the archive. The
   license review `planning/evidence/m1-dependency-licenses-20261121.json`
   says the same in its observations; that statement was wrong too. ADR 0034
   now settles the question: `spikes/` joins the paths that item 3 of ADR 0016
   leaves out.
4. The same note, item 7, last sentence, says that the A-2 result file records
   the resume form and the checkpoint a redelivery addressed. That was a plan,
   not a fact: the A-2 code then recorded neither. A change that records both
   is made and verified before the live run of A-2.
5. The link to a third-party author's personal web page that the withdrawal
   removed from the license review stays in Git history, in that file's
   version at `a4baee2`, which reached main through the merge commit
   `a2bec1f`. History is not rewritten.
6. The header comment of `pyproject.toml` said that the `[tool.uv]` table
   admits only releases uploaded before "a fixed date"; it sets three dates.
   The comment is corrected in the same change as this note.
7. The owner's exception to the owner-only rule on passwords stood only in the
   prompt record `planning/prompts/2026-11-21T012312Z-owner-allows-agent-generated-db-passwords-and-gemini-spend-up-to-usd-3.md`.
   ADR 0035 now records it, and the list of owner-only actions in `AGENTS.md`
   points to it.
