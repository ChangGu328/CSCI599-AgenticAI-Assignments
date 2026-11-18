# Owner Answers: M8 Scope After the Window (Drill Scope, Attended Block, Second Sender)

- Captured at (UTC): 2026-11-17T20:35:55Z
- Message time: three answers to the agent's question card, given after the
  clock reading 2026-11-17T20:29Z and before this capture.
- Source: project owner, answer buttons in the session that holds the M9
  branch (the session coordinating M8 to M10).
- Capture mode: verbatim (English button labels); each question is
  summarized faithfully below.
- Relevant milestones: M8, M10.
- Authority: owner decisions. They narrow ADR 0081 Q20 (b), which ADR 0078
  point 5 had adopted under the general pre-approval, and answer ADR 0081
  Q11 and Q15 for the time after the window.

## Questions and answers

1. Question: the 44 fault drills on the graded instance need about 46
   stop-and-start cycles plus secret-version and IAM changes; F03 (ChatGPT
   sign-in) and F07 (Google token) are restored only by an owner sign-in; a
   failed restore would leave the agent broken during grading; F04 and F05
   have no switch on the instance and F06 (NIM) was never built. Which scope
   runs before submission? Options: "Low-risk cells (Recommended)" (the
   laptop-side cells F01 and F02 request and cron, the crafted-snapshot cell
   F10, the Telegram-conflict cell F08 and the 5-cycle restart drill; F03,
   F06, F07, F09, F11, F04 and F05 recorded as not run on the instance with
   the offline fault matrix as evidence, disclosed) or "All 44 cells".
   Answer: "Low-risk cells (Recommended)"
2. Question: about 2 hours of the remaining work needs the owner (planting
   calendar events and test emails, Telegram messages for the grader tasks,
   then recording the 12-minute video); when can the owner do that block?
   Options: "Next 2 hours", "This evening (PST)", "Tomorrow, grace day".
   Answer: "Next 2 hours"
3. Question: is there a second test mail account that can send the planted
   emails (injection email, 3 unread emails, meeting notes, tide-table
   request) to the test inbox? Six grader tasks need one, and its address
   must be on the send allowlist. Options: "Yes, it exists" or "No second
   sender" (record those six tasks as not run, disclosed; graders plant
   their own email).
   Answer: "No second sender"

## Agent interpretation

- Recorded as ADR 0082 with the exact cell list.
- The attended block starts now: the owner plants the calendar events and
  sends the Telegram messages of the grader tasks in both laptop states, then
  records the video. The video therefore comes before the restart drill and
  the fault drills (ADR 0078 point 5 had the drills first).
- GT-03, GT-04, GT-05, GT-11, GT-13 and GT-23 and the mail seeds of
  deploy/seeds/messages.json are recorded as not run because no second test
  sender exists; this is disclosed.
