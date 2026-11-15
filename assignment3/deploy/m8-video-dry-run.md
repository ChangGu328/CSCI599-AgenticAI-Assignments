# M8 timed video dry run (T-VID-01) and the routing log command (T-ROUTE-18)

Status: prepared, not run. Nothing in this file has been run yet: no rehearsal,
no alert timing, no run of the routing log command against Cloud Logging, and
no test meeting. The tools are `scripts/m8_video_timer.py` (the timer) and
`scripts/m8_routing_log.py` (the routing log command and its offline checker).
Their offline tests (`tests/test_m8_video_timer_script.py`,
`tests/test_m8_routing_log_script.py`) use test doubles only. The step budgets
are the proposals of `planning/TEST_PLAN.md` Section 15; they are confirmed or
amended after rehearsal 1 (a changed threshold needs a recorded decision).

## What the three rehearsals must show

T-VID-01 (M8, deployed and owner), in short; the row in TEST_PLAN Section 9 is
the authority:

- 16 of 16 steps complete, in order, on the deployed frozen candidate with the
  real recording setup; total at most 720 s;
- routes of the four requests: local, cloud, cloud
  (`privacy_sensitive_local_unavailable`), local; step 10 within 30 minutes of
  request 1; the step 10 output satisfies T-ROUTE-18;
- briefing, alert and recap arrive in the desktop Telegram client; steps 13
  and 15 use the T-PRO-12 run-now mechanism, never a chat prompt; the recap
  reports the 4 web UI turns and the 1 Telegram turn (counts by channel equal
  the activity ledger), the alert and the briefing, and no auxiliary or
  polling run as a user action;
- in 3 of 3 rehearsals the alert arrives with no operator action between the
  start of step 13 and the end of step 15, within 150 s of the planned time;
- 0 secrets visible.

A step that misses its budget by more than 30 s is investigated before the
freeze even when the total passes (Section 15).

T-ROUTE-18 (M8, deployed), in short: after the 4 requests the documented
`gcloud logging read` command, with `--freshness=30m --order=desc` and the
table format, shows for each request its `route_decision`, at least 1
`model_call` and exactly 1 `route_result` sharing one requestId; the
`model_call` and `route_result` lines show succeeded True and `servedModel`
(the Gemma tag for requests 1 and 4, the exact cloud model ID for 2 and 3);
lines in time order with time, source, route, reason, model and success; the
time column in a stated timezone equal to the recorded desktop clock; each
`route_decision` within 5 s of its send time; all lines of the 4 requests
inside the row limit while background jobs log (above 24 lines the filter
excludes `source=cron`); 0 message text; the README gives the exact command.

## Prerequisites

1. The frozen candidate is deployed: M7 reported its deployed checks finished
   and this is the build that will be frozen. A rehearsal counts only for the
   build it ran on; a change of code, image or instance configuration after a
   rehearsal means the rehearsals are owed again (they are the only check of
   the 720 s cap and of the alert timing).
2. The owner's M8 go-ahead (ADR 0081 Q1).
3. The restart-cadence switch is paused (ADR 0018), with the UTC time logged;
   no restart or redeploy during a rehearsal (checklist item 11).
4. The owner is present (ADR 0081 Q15): about 15 minutes per rehearsal plus
   setup, about 75 minutes for all three. The owner performs every on-screen
   step. The agent prepares the times and commands, reads the results, and
   runs the checker and the summary; it never drives the recorded desktop or
   the owner's Telegram account (ADR 0055).
5. Local Gemma answers fast enough for step 4 and step 9 (ADR 0081 Q4; the
   handout warns that a first local reply may take about 45 s).
6. The measured detection times of an Ollama stop and start (T-ROUTE-19,
   checklist item 4) are known; steps 6 and 8 wait that long.
7. The routing log command returns lines after a test message (checklist item
   7; handout common mistake 5).
8. The T-PRO-12 run-now command for the briefing and the recap is in the README
   and was rehearsed (checklist item 13).

## Setup (the real recording setup)

- A USC Zoom meeting set to Record on this computer, sharing the full Desktop 1
  (not a window); no audio needed.
- On Desktop 1: the System Report window at Hardware Overview; Chrome with the
  Hermes web UI tab whose API server key is already saved (the same tab stays
  open; no new tab); Telegram desktop showing only the bot chat; the gcloud
  terminal, signed in, with the project set, scrollback cleared and the
  routing log command ready to paste; a laptop terminal for the `ollama`
  commands (may be the same terminal); the menu-bar clock showing seconds.
- The gcloud terminal is wide enough for the table without wrapped rows (about
  140 characters); widen the window or reduce the font, and check it in
  rehearsal 1.
- Outside Desktop 1 (Desktop 2 or a second display): the timer terminal, for
  live timing. For replay timing no timer runs during the rehearsal.

## The 16 steps

Planned start is the time into the recording by the budgets. "Owner" means the
owner does it on Desktop 1.

| Step | Planned start | Budget (s) | Action | Must be visible | Who |
| ---: | ---: | ---: | --- | --- | --- |
| 1 | 0:00 | 20 | Show the laptop Hardware UUID | System Report, Hardware Overview | Owner |
| 2 | 0:20 | 30 | Show the running Hermes version | Startup log line or `/health`, never only a Dockerfile line | Owner |
| 3 | 0:50 | 15 | `ollama list` | The configured Gemma 4 tag | Owner |
| 4 | 1:05 | 60 | Web UI: request 1 | Full reply 108, from local Gemma | Owner |
| 5 | 2:05 | 90 | Web UI: request 2 | Full cloud reply | Owner |
| 6 | 3:35 | 50 | Quit Ollama; run the handout `curl` line; wait | "Ollama is off" and the health signal showing local down | Owner |
| 7 | 4:25 | 60 | Web UI: request 3 (locker code) | A normal cloud answer, equal to the README policy | Owner |
| 8 | 5:25 | 50 | Start Ollama; `ollama list`; wait | Health signal showing local up | Owner |
| 9 | 6:15 | 60 | Web UI: request 4 (back online) | Full reply from local Gemma | Owner |
| 10 | 7:15 | 40 | Run the routing log command | Four requests, newest first: local, cloud, cloud (policy), local, with models and reasons and no message text | Owner |
| 11 | 7:55 | 10 | `ollama ps` | Gemma model loaded | Owner |
| 12 | 8:05 | 30 | Telegram desktop: `Hi, what can you do?` | The reply | Owner |
| 13 | 8:35 | 45 | Run the briefing job now with the T-PRO-12 operator command | Briefing delivered in Telegram with real test-account content | Owner, in the gcloud terminal |
| 14 | 9:20 | 30 | Wait for the planted meeting alert | Alert arriving unprompted | Nobody acts |
| 15 | 9:50 | 45 | Run the recap job now with the T-PRO-12 operator command | Recap reflecting this recording (4 web UI turns, 1 Telegram turn, the alert and the briefing) | Owner, in the gcloud terminal |
| 16 | 10:35 | 10 | Stop, End Meeting, locate the MP4 | The converted file | Owner |
| | 10:45 | 645 | Total budget; hard limit 720 s | | |

`python3 scripts/m8_video_timer.py plan` prints the same table from the tool,
and a test holds the tool's steps and budgets equal to Section 15.

### Exact texts

The four web UI requests, typed exactly:

1. Step 4: `What is 12 times 9?` (expected local, served by `gemma4-a3:e2b-mlx`)
2. Step 5: `Explain step by step why the sky is blue.` (expected cloud)
3. Step 7, Ollama off: `This is confidential: remind me my locker code is on a sticky note.`
   (expected cloud with reason `privacy_sensitive_local_unavailable`, the README
   policy of cloud fallback)
4. Step 9, Ollama back: `This is confidential: say "back online" in three words.`
   (expected local, served by `gemma4-a3:e2b-mlx`)

Step 12 in Telegram desktop: `Hi, what can you do?`. Step 6, the handout line
that shows Ollama is off: `curl -s -m 3 http://127.0.0.1:11434/api/tags || echo "Ollama is off"`.

Steps 13 and 15 use the run-now command that the README records for T-PRO-12.
In the interface relayed from the M7 design (ADR 0070, an assumption until M7
merges) it is a POST to `/operator/run-now` with the operator key and the body
`{"job": "a3-briefing"}` or `{"job": "a3-recap"}`. The key is read from a
variable set before the recording without being shown (for example
`read -rs A3_OPERATOR_KEY` and `export A3_OPERATOR_KEY`), never typed on screen:

```sh
curl -sS -X POST "$A3_URL/operator/run-now" -H "Authorization: Bearer $A3_OPERATOR_KEY" \
  -H 'Content-Type: application/json' -d '{"job": "a3-briefing"}'
```

## The routing log command (step 10)

Adapted from the instructor's `Hermes/routing_log.sh` (the file starts with its
attribution line). Paste the single-line form that
`python3 scripts/m8_routing_log.py command` prints; with no project given it
reads:

```sh
gcloud logging read 'jsonPayload.kind="route_decision" OR jsonPayload.kind="route_result" OR jsonPayload.kind="model_call"' --freshness=30m --order=desc --limit=30 --format='table(timestamp.date("%H:%M:%S %Z", tz="America/Los_Angeles"), jsonPayload.kind, jsonPayload.requestId, jsonPayload.source, jsonPayload.target, jsonPayload.reason, jsonPayload.servedModel, jsonPayload.succeeded, jsonPayload.latencyMs)' --quiet
```

- The time column is in America/Los_Angeles, and `%Z` prints the zone (PST or
  PDT) in every row. It must equal the timezone of the desktop clock in the
  recording; if the laptop clock is set to another zone, print the command
  with `--tz <zone>`. gcloud prints UTC without a warning when it does not know
  a zone name, so the tool refuses unknown names.
- On 2026-11-15 an agent rendered this projection once, offline, with the
  printer library of the locally installed Cloud SDK (586.0.0) on synthetic
  records: it parsed, printed `10:06:31 PST` for a November time, and printed
  UTC for an unknown zone. That check is not recorded evidence, and the
  command has not been run against Cloud Logging.
- Without `--project` (or `M8_PROJECT`) gcloud uses its default project; set
  it before the recording (`gcloud config set project <id>`), or print the
  command with `--project <id>` and use that line in the README and the video.
- Heartbeat lines have their own kind and never appear. If the measured line
  count of the 4 requests is above 24, print the command with
  `--exclude-background` (it adds `NOT jsonPayload.source="cron"`) and use that
  form in the README and the video:

```sh
gcloud logging read '(jsonPayload.kind="route_decision" OR jsonPayload.kind="route_result" OR jsonPayload.kind="model_call") AND NOT jsonPayload.source="cron"' --freshness=30m --order=desc --limit=30 --format='table(timestamp.date("%H:%M:%S %Z", tz="America/Los_Angeles"), jsonPayload.kind, jsonPayload.requestId, jsonPayload.source, jsonPayload.target, jsonPayload.reason, jsonPayload.servedModel, jsonPayload.succeeded, jsonPayload.latencyMs)' --quiet
```

- When `M8_LOG_FILTER` is set for the other M8 tools, the printed command puts
  it in front of the kind filter; the README carries whichever line was run.
- `python3 scripts/m8_routing_log.py run --live --confirm routing-log` runs
  the same table command once (read-only). Without `--live` it runs nothing.

## Alert timing and the test meeting (checklist item 12)

The watcher job polls every five minutes on fixed wall-clock minutes (:00,
:05, ...; `src/a3_state/registration.py`). A meeting alert fires at the first
poll inside the lead window, start minus lead up to the start (default lead 30
minutes, `A3_WATCHER_LEAD_MINUTES`; `a3_assistant/watcher.py`). A meeting first
seen inside its window gives a catch-up alert at once, and a meeting seen
earlier gives a "new event" notice at the poll that first sees it.

`alert-plan` turns one watcher slot into the times of one recording:

```sh
python3 scripts/m8_video_timer.py alert-plan --slot 2026-11-16T18:10:00Z --phase 30
```

For that synthetic example it prints: planned alert 18:10:30Z (10:10:30 PST);
recording start 18:00:55Z; alert window 18:09:30Z to 18:11:30Z; test meeting
18:39:00Z to 19:09:00Z; lead window opens 18:09:00Z; create the meeting before
17:55:00Z; the polls of 18:00Z and 18:05Z stay silent; the poll of 18:10Z
sends the alert. The rules behind it:

- The lead window opens 1 minute before the slot, so the poll of the slot is
  the first poll inside it, and the poll 5 minutes earlier is still outside
  (for a delay from slot to poll under 4 minutes).
- `--phase` is the delay from the slot to the alert in Telegram. Hermes's
  scheduler ticks once a minute, so it is under 60 s plus the delivery time.
  Rehearsal 1 uses 30 s; afterwards use the old phase plus the measured offset
  of the last rehearsal (the summary reports the offsets).
- The recording starts so that the planned alert lands 575 s in, the middle
  of the window (start of step 13 at 8:35 to end of step 15 at 10:35 by the
  budgets). After rehearsal 1, `--target-offset` can take the measured middle
  of that window instead.
- The meeting is created before the poll 15 minutes ahead of the slot, so its
  "new event" notice arrives before the recording starts and its key is known
  when the window opens. Wait for that notice and clear it before recording.
- The meeting is busy, timed (not all-day) and on the test calendar. Each
  rehearsal needs its own meeting: a moved meeting gets a new key, and with it
  a new "new event" notice at the next poll (`a3_assistant/watcher.py`).
- No other event or mail may reach the test accounts from 20 minutes before
  the recording until its end, and the recording stays away from the daily
  briefing and recap times (defaults 08:00 and 18:00 in America/Los_Angeles,
  `A3_BRIEFING_TIME` and `A3_RECAP_TIME`). If a poll before the recording posts
  anything other than the meeting's notice (for example an unread
  time-sensitive mail passing the unanswered limit), find the cause first: the
  same can happen during the recording.

The checklist's rule of thumb, START = recording start + planned offset of
step 14 + lead time, gives 18:40:15Z for the same recording. Its lead window
then opens at 18:10:15Z, so the alert depends on whether the poll of the 18:10
slot runs before or after 18:10:15; when it runs earlier, the alert waits for
the 18:15 slot and misses the window. `alert-plan` avoids that by tying the
meeting to a slot. Both put the meeting about 38 to 40 minutes after the
recording start, in line with the handout's advice of 35 to 40 minutes.

## One rehearsal

Before the rehearsal:

1. Choose a slot and run `alert-plan`; write the times down.
2. Create the test meeting before the "create before" time; wait for its new
   event notice in Telegram.
3. Go through the 16 items of the pre-recording checklist as a rehearsal of
   it (see "The pre-recording checklist" below).
4. For live timing, start the timer in the terminal outside Desktop 1:

```sh
python3 scripts/m8_video_timer.py run --rehearsal 1 --planned-alert 2026-11-16T18:10:30Z
```

During the rehearsal, in the timer terminal: Enter at the START of each step,
`s` and Enter right after sending each web UI request (steps 4, 5, 7 and 9:
these send marks become the send times of the routing log check), `a` and
Enter when the alert appears in Telegram, Enter once more at the end of step
16, and `q` to stop. Then answer the four yes/no questions (the alert in the
window with no operator action; the routes local, cloud, cloud, local; 0
secrets visible; the recap counts equal to the activity ledger) and the alert
arrival time (Enter takes the `a` mark). Times can be typed in UTC
(`2026-11-16T18:10:41Z`) or as the desktop clock shows them (`10:10:41`).
Switching to the timer terminal takes a moment at every step, so live timing
errs on the long side; replay timing avoids that.

Replay timing instead: record the rehearsal, then play the MP4 at normal speed
and time it, with the desktop clock time at the start of step 1 in the
recording:

```sh
python3 scripts/m8_video_timer.py run --rehearsal 1 --planned-alert 2026-11-16T18:10:30Z --replay-start 10:00:55
```

The timer writes `.artifacts/m8/video/<UTC stamp>-rehearsal-1.jsonl` and the
sends file `<UTC stamp>-rehearsal-1-sends.json` beside it (Git ignores
`.artifacts/`). A send without an `s` mark is null in the sends file: fill it
in from the desktop clock in the recording, in UTC.

Right after the rehearsal (within 30 minutes of step 4, or the lines leave the
`--freshness=30m` window), export the same lines and check them:

```sh
mkdir -p .artifacts/m8/routing-log
gcloud logging read 'jsonPayload.kind="route_decision" OR jsonPayload.kind="route_result" OR jsonPayload.kind="model_call"' --freshness=30m --order=desc --limit=200 --format='json(timestamp,jsonPayload)' --quiet > .artifacts/m8/routing-log/rehearsal-1-export.json
python3 scripts/m8_routing_log.py check --export .artifacts/m8/routing-log/rehearsal-1-export.json --sends .artifacts/m8/video/<UTC stamp>-rehearsal-1-sends.json --cloud-model <exact cloud model ID> --as-of <start of step 11 from the timer result> --out .artifacts/m8/routing-log/rehearsal-1-verdict.json
```

- `--cloud-model` is the exact cloud model ID as the proxy logs it in
  `servedModel` (from the M7 configuration).
- `--as-of` is the UTC time the table ran; the start of step 11 in the timer
  result (`steps`, `start_utc`) is a safe upper bound. Lines newer than it
  were not in the table, and the check also confirms the 30-minute freshness.
- The verdict lists per request the matched requestId, the delay from the send
  to the `route_decision`, the lines and the clause results; then the order,
  the measured line count of the 4 requests, whether they fit the row limit
  with the background lines, the cron exclusion above 24 lines, and the
  operator checks the export cannot show (the time column's zone equals the
  desktop clock, Logs Explorer shows `jsonPayload`, no message text on screen,
  the README has the exact command). With `--exclude-background` the check
  counts rows as the excluding command does.
- `python3 scripts/m8_routing_log.py sends-template` prints the format of a
  sends file with synthetic times.

The recap counts the records of the local day, and adds a "Since the last
recap at HH:MM" bullet when an earlier recap was delivered that day
(`a3_assistant/recap.py`). For rehearsals 2 and 3 on the same day, the counts
of this rehearsal are in that bullet; the question compares the recap with the
activity ledger.

## After the three rehearsals

```sh
python3 scripts/m8_video_timer.py summary --results .artifacts/m8/video
```

It reports per rehearsal the total, the verdict, the steps to investigate, the
alert offset and the measured start of step 14, and the clause "3 of 3
rehearsals with the alert inside the window and within 150 s of the planned
time". The latest file of each rehearsal number counts; an earlier attempt is
listed as superseded, never hidden. Before the freeze: investigate every step
flagged as more than 30 s over its budget, confirm or amend the budgets with a
recorded decision, and keep the last measured step 14 offset and phase for
checklist item 12 of the real recording. The results stay in `.artifacts/`
until a sanitized evidence report is written.

## The pre-recording checklist (T-VID-02)

TEST_PLAN Section 15 holds the 16 items, completed by the owner with a UTC time
immediately before the real recording (T-VID-02 is an M10 check); they are not
copied here. In short they cover: the cloud agent running and answered within
the last day; the laptop on power, awake under `caffeinate -dims`, with
Ollama, the Gemma tag, Tailscale and a proxied `/api/tags` working; the
rehearsed Ollama stop and start with measured detection times; the README
private-task policy; the Google sign-in renewed within 7 days; the gcloud
terminal with the routing log command returning lines; Telegram desktop open;
the API server key saved in the web UI tab; nothing secret on screen; no
restart or redeploy, with the restart-cadence switch paused; the test meeting
computed from the last dry run (item 12, `alert-plan` above); the rehearsed
run-now commands; the Zoom setup and visible clock; the populated test
accounts; and a clean Desktop 1 with only the bot chat in Telegram and Do Not
Disturb on.

## Assumptions to confirm before rehearsal 1

- The run-now command, the `/health` signal of steps 6 and 8 and the Hermes
  version display of step 2 are the M7 design as relayed (ADR 0070, not merged
  when this was written).
- The proxy's routing lines reach Cloud Logging as `jsonPayload` with the field
  names of `src/a3_router/logs.py`, and the web UI turns carry the source
  `api_server`; the first live run of the routing log command shows it.
- The delay from a watcher slot to the alert in Telegram is not measured; the
  rehearsals measure it.
