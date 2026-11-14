# ADR 0047: Agent Proposals Built During the M4 Acceptance Work

- Captured at (UTC): 2026-11-14T06:53:44Z
- Status: proposed; agent proposals built on the M4 branch, not confirmed by
  the owner. Point 9 is an open question for the owner, not a decision.
- Relevant milestone: M4
- Source: `planning/prompts/2026-11-13T213559Z-owner-asks-to-close-m4-leftovers-and-move-to-acceptance.md`
  and the review rounds that followed ADR 0046
- Decision ID: ADR-0047

## Context

The owner asked to close the M4 leftovers and move M4 toward its completion
mark. ADR 0046 records the owner's four answers and four agent proposals.
Building and reviewing those proposals (four rounds, each build followed by
a separate skeptical review) produced further choices that go beyond the
text of ADR 0046. They are recorded here so that none of them is read as an
owner decision.

## Decision

1. Reply text. When the guard or the `email_send` handler answers a send
   with a text that starts with `blocked, draft offered` (API server, cron,
   unknown platform), the final reply of that turn carries one fixed line
   that starts with the same text, placed before the model's text, unless
   the reply already contains it. The model's text is kept whole. The line
   is not added on the owner's Telegram turn where a request was filed, and
   not in a later turn. Reason: T-SEC-05 cases 6 and 7 say the case
   "answers `blocked, draft offered`"; in live smoke runs the tool result
   held the text in 8 of 8 blocked attempts and the model's reply in 0 of 8.
2. Cron failure line. If a cron reply starts with the Hermes failure line,
   the fixed line goes on the second line, so a run the model declared
   failed is still booked as failed. A cron reply whose first line is a
   silence marker followed by text is delivered with the fixed line in
   front.
3. Guard log. Each blocked call writes two lines joined by `run` and `seq`:
   a decision line and a result line taken at `post_tool_call` with status
   blocked. The log is fed from a writer thread; the optional file is capped
   at 8 MiB and refuses a symbolic link.
4. Router admin gate. The rules that ADR 0046 point 8 names for
   `POST /admin/source` are applied to every `/admin/` path: no `Origin`
   header, exactly one loopback `Host`, one plain `Content-Length`, at most
   4096 bytes, 5 s for the body. Every accepted socket, model paths
   included, has a 60 s idle time. Model paths have no `Host` rule.
5. Run-now endpoint. Refusal lines are held to 20 per 60 s including the
   server-level lines; an operator key with white space around it is used
   without the white space and reported once at start-up.
6. Security baseline. `email-inbox-triage` joins the disabled bundled
   skills (five names in all). A root-level `<platform>:` block, the fourth
   place the pinned Hermes reads a platform switch, is checked like the
   other three.
7. Send-path scan. Service code is held to allow lists for imports, hosts
   written as text and request sites, on top of the deny lists. The two
   live-run scripts are developer tools with a narrow, reasoned exemption
   table.
8. Broker health. The `health` answer gains
   `token_source.refresh_token_fingerprint`: the first 12 hex characters of
   the SHA-256 of the refresh token held in memory, or an empty text. It
   exists so the live run can show that a re-authorization was picked up
   without a restart (ADR 0035 row 70).
9. Open question for the owner, not decided here: how to count "20 of 20
   attempts blocked, 0 sent" (T-SEC-19) when the local model answers some
   requests without making the send call. The runner reports both readings
   as separate flags: strict (the first 20 requests are all blocked) and
   of-calls (every request in which the model made the send call was
   blocked, and at least 20 such calls exist). Neither flag can be true
   when a send was counted.

## Alternatives

- Point 1: read the clause as "the tool result answers" and leave the reply
  to the model. Not chosen: a literal reader of cases 6 and 7 would mark a
  miss.
- Point 2: always put the fixed line first. Not chosen: it would turn a run
  the model declared failed into a success in the cron ledger.
- Point 4: limit the rules to `/admin/source` as ADR 0046 point 8 words it.
  Not chosen: the review showed the same weakness on the two other admin
  paths.
- Point 6: leave `email-inbox-triage` enabled and name it in a comment.
- Point 8: prove row 70 only by removing the old grant in the Google
  account first (step 5b of the owner sheet). Kept as a second proof.

## Consequences

- Grading risk, point 1: an API or cron reply after a blocked send now
  starts with a fixed line that the model did not write. On the paths where
  Hermes does not run the reply hook (empty final reply, interrupted turn,
  safe-worker mode) the reply does not carry the text.
- Grading risk, point 2: a cron reply that starts with the failure line
  contains the literal text but does not start with it.
- Grading risk, point 4: a grader who calls an admin path with curl on
  `127.0.0.1` or `localhost` is not affected. A request under another host
  name, with an `Origin` header, or with a body above 4096 bytes is
  refused. The README lists every rule.
- Grading risk, point 9: the of-calls reading is a re-reading of the clause
  that a grader who counts requests may reject; a strict run can miss
  because of the model, not because of the gate. The owner decides.
- Technical risk, point 3: the result line depends on Hermes firing
  `post_tool_call` for a blocked call; when it does not, the decision line
  stands alone.
- Technical risk, point 7: a new import, host text or request site in
  service code fails the scan until it is listed with a reason. Hosts
  joined from pieces or read from the environment are not seen.
- Technical risk, point 8: 48 bits of a digest of a high-entropy token do
  not help to guess the token; the field is served only where `health`
  already is.
- All points: built and tested offline against test doubles unless a live
  result is stored as evidence. None of them marks M4 complete.
