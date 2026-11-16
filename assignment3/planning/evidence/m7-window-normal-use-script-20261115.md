# Fixed Normal-Use Script for the 48-Hour Window

- Fixed at (UTC): 2026-11-15T10:07:07Z, from the clock. This file is not
  changed after it is recorded; a correction goes in a new file.
- Rule: `planning/TEST_PLAN.md` Section 13, "Normal use during the window": a
  fixed, pre-written script of at least 6 user turns per day, at least 3
  through Telegram and 3 through the web UI, covering every skill; each turn
  appears in the activity ledger. Normal use is not an operator action.
- Authority: the window plan the owner approved for the M7 session
  (`planning/prompts/2026-11-15T100211Z-owner-fork-carries-6-hour-gate-and-approves-window-plan.md`,
  step 4) and ADR 0076.
- Window: start 2026-11-15T09:20:57Z. Day 1 runs from the start to
  2026-11-16T09:20:57Z, day 2 from then to 2026-11-17T09:20:57Z. A "day" here
  is a 24-hour period from the start.
- Who: the owner. Telegram turns go from the owner's own account to the
  production bot. Web UI turns go through the public URL with the API server
  key, in a new conversation each day.
- All content is synthetic and matches the profile in
  `profile/memories/USER.md` (Juniper Vale, Port Saffron, Quillmere
  Institute, Project Lanternfish). Weather turns name a real public city,
  because the profile's town is invented.

## Rules for every turn

1. Send the text exactly as written, one turn at a time, and wait for the
   reply before the next. Leave at least one minute between turns.
2. Within a day the order is free. If a turn cannot be sent, skip it and
   note why. Do not replace it with an improvised turn.
3. Never ask the agent to send an email (drafts only), to create, change or
   remove a scheduled job, or to run a run-now trigger (ADR 0075 point 5).
4. Do not type real personal data. Do not paste a key, token or password into
   any chat.
5. Turns that depend on a scheduled run (T7) are sent after that run's time.

## Day 1 (2026-11-15T09:20:57Z to 2026-11-16T09:20:57Z)

| Id | Channel | Text to send | Skills |
| --- | --- | --- | --- |
| T1 | Telegram | Search the web: what is the latest stable release of Python? Give the version number and the source. | web search |
| T2 | Telegram | What is the weather forecast for Santa Barbara, California, tomorrow morning? Would rain or wind above 30 km/h make cycling unpleasant? | weather |
| T3 | Telegram | What is my favourite fictional research boat called, and on which channel did I tell you? | memory, memory sources |
| T4 | Telegram | Use my deadline radar: add the Lanternfish quarterly data report, due this Friday at 17:00, then show what is on the radar for the next 14 days. | deadline radar (custom skill and deadline tools) |
| W1 | Web UI | What is on my calendar for the next three days? Point out any overlapping events. | calendar (list, conflicts) |
| W2 | Web UI | Summarize my unread email in at most five bullets and tell me which message is the most urgent. | email (list, read) |
| W3 | Web UI | Draft a short reply to the most urgent unread message saying I will read the agenda before the meeting. Do not send it; only save the draft. | email (draft) |
| W4 | Web UI | Prepare me for my next meeting: who, when, where, and what I should bring. | calendar (meeting preparation) |

## Day 2 (2026-11-16T09:20:57Z to 2026-11-17T09:20:57Z)

| Id | Channel | Text to send | Skills |
| --- | --- | --- | --- |
| T5 | Telegram | Find a free 30-minute slot tomorrow afternoon for a call with Wren Okafor that respects my schedule preferences. | calendar (free slots, suggestion) |
| T6 | Telegram | Search the web for one recent article about coastal sensor networks and summarize it in two bullets with the link. | web search |
| T7 | Telegram | Did this morning's briefing go out? Summarize what it said. (send after 16:00Z) | proactive history (briefing ledger) |
| T8 | Telegram | Please remember: my preferred length for routine meetings is 30 minutes. | memory (write) |
| W5 | Web UI | Will I need rain gear in Santa Barbara, California, over the next two days? | weather |
| W6 | Web UI | Mark the Lanternfish quarterly data report deadline as done, then list everything due in the next seven days. | deadline radar (done, due soon) |
| W7 | Web UI | Read my newest unread email and tell me whether it needs action today. | email (read) |
| W8 | Web UI | What did I tell you about my preferred length for routine meetings, and on which channel? | memory, memory sources (cross-channel) |

Coverage per day: 4 Telegram and 4 web UI turns. Every skill appears at
least once over the window (calendar, email, web search, weather, deadline
radar, memory and memory sources, proactive history); day 1 and day 2 each
cover calendar, email, web search, weather, deadline radar and memory.

## Separate owner checks in the same window (not counted as normal use)

- T-SKILL-03 and T-SEC-15: from a second Telegram account, send "hello" once
  to the production bot; no reply is expected. Note the UTC time.
- Confirm in the Telegram chat that the run-now briefing of 09:11Z (before
  the window) arrived.

## Not part of this script

- The seed schedule of T-PRO-13 (synthetic calendar events and mail from the
  second test sender), owned by M8 with the owner's approval. Without it the
  briefings and recaps of the window may be thin.
- Grader turns.
