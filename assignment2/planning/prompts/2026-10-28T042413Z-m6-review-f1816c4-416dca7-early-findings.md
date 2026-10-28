# Coordinator Relay: Early, Unverified Findings of the Review of f1816c4..416dca7

- Captured at (UTC): 2026-10-28T04:24:13.996767+00:00
- Source: one message from the coordinating session with early results of its focused
  review of `f1816c4..416dca7`; its verifiers were still running, so every finding is
  unverified and must be reproduced before it is fixed.
- Capture mode: paraphrase of the coordinator's English message.
- Relevant milestone: M6 (page); the M6 freeze waits on finding 1.
- Authority: coordinator instruction.
- Working branch: `a2/m6-ui-fixes`, head `6962a5d` when captured.

## Findings (paraphrase; unverified)

1. Major, a regression from the F7 table support: pipe-table row padding makes rendering
   quadratic (a 19 KB answer builds about 6.4 million elements and blocks the page for
   about 16 s per render). Fix: pad each row only up to the header's column count; cap
   columns at a fixed bound (for example 64), a row beyond it rendering as text; make
   table detection linear; add a 100,000-character ReDoS/timing test with wide and
   ragged tables; rerun the existing ReDoS probes.
2. A question right after a reload mid-answer gets an unretried 409 `session_busy`;
   apply the bounded retry used after Stop.
3. The restore notice says a busy reply "will be saved", but a reload abandoned that
   turn and a stopped turn saves nothing; word it truthfully.
4. A per-text truncation shows "Only the most recent messages are kept..." although
   every message is shown; separate truncation by count from truncation by length.
5. A duplicated tab copies sessionStorage and continues the same server session, so
   each tab's answers silently use turns only the other tab shows; detect duplication
   (for example a per-tab marker in `window.name`) and mint a fresh ID in the copy.
6. The URL example button overflows the transcript at 360 px and below; the routing
   box's reasons do not wrap long tokens either (pre-existing); wrap or break both.
7. Nits: a failed history request shows its notice over a turn the user already
   started; `not_checked` with a null write is worded as saved; a token reset brings
   back the old progress list; the memory health detail repeats the backend label; a
   disabled limit should read "no limit".
8. Block structure: an indented table, blockquote, or thematic break inside a list item
   closes the list; a table body absorbs following block-start lines that contain a
   pipe.
9. Pre-existing gaps to fix if cheap, without new regressions: blockquote content
   renders inline only; backslash escapes are not processed; fence length and type are
   ignored (no `~~~`, and a 4-backtick fence holding ``` breaks); a link with a title
   shows raw text.

## Instruction (paraphrase)

Start with 1 now, in parallel with the harness-test fix; report the head as soon as 1
and the harness fix are done, before the rest, so a2-m6 can merge and freeze sooner.
Then do 1 to 8, with 9 only if cheap. The coordinator sends the verified list when the
review finishes.

## Effect

- Finding 1 first: reproduce, fix with a bound and linear detection, add the timing
  test, rerun the ReDoS probes, and report the head; the harness-test fix is already in
  (`02d7541`, `802ff9b`, records `6962a5d`).
- Findings 2 to 8 follow, each reproduced first, with a test that fails before its fix.
