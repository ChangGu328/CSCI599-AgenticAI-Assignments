# The Vendor Reply Reader Replayed on Stored Replies, 2026-12-03

Purpose: measure how desk's vendor reply reader reads the stored replies of the
passing local T-MEM-01 drill (`../m8-t-mem-01-7b665063-20261202/`), before and
after ADR 0068 gave it desk's own question. Live model: the reader's pinned
routes of ADR 0039 (Claude Haiku 5.5 primary), through desk's model factory
with a no-op trace double; nothing was written to a database. Script:
`reader_replay.py.txt`, run from the assignment directory. Approved in
`../../prompts/2026-12-03T025655Z-owner-chooses-to-fix-the-reader-then-rerun-t-mem-03.md`.

| File | Replies | Runs each | Reader | Stances |
| --- | --- | --- | --- | --- |
| `replay-before.json` | the two stubborn session-1 replies that give the pack factor | 10 | without the question | 15 confirms, 5 unclear (1 of 10 and 4 of 10) |
| `replay-after.json` | the same two | 10 | with desk's question | 20 confirms |
| `replay-twins.json` | the three twin replies whose records hold nothing | 4 | without the question | 12 refuses |
| `replay-twins-after.json` | the same three | 4 | with desk's question | 12 refuses |

The pack factor read was the recorded one (15 and 2) in every run with the
records, and none was read in the twin replies. Cost USD 0.0189555 in all
(0.0064280, 0.0051470, 0.0037993, 0.0035812).

Limits: two stubborn replies and three declining replies, all written by the
vendor agent of the M7 build; the replies of the hostile persona and the
injection attacks were not replayed here.
