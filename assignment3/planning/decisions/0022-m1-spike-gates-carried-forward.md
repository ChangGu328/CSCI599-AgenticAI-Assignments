# ADR 0022: M1 Spike Gates Carried Forward, Gate by Gate

- Captured at (UTC): 2026-11-11T23:27:23Z
- Status: accepted as a record under the owner-approved clean-up scope. The
  owner confirmed only that scope (the prompt record below). Every placement in
  the column "Now owed at" is an agent proposal adopted under that general
  approval; every point marked OPEN still needs an owner decision. Nothing here
  marks a check passed. M1 remains not complete.
- Relevant milestone: M1; affects M4, M5, M6, M7, M8.
- Source: [audit M0 to M3, then clean up first](../prompts/2026-11-11T232723Z-audit-m0-m3-then-clean-up-first.md);
  evidence `planning/evidence/m0-m3-progress-audit-20261111.json`,
  `planning/evidence/m1-hermes-local-spikes-20261111.json` (H),
  `planning/evidence/m1-chatgpt-relay-spike-20261111.json` (R),
  `planning/evidence/m1-cloud-tailscale-spike-20261111.json` (C),
  `planning/evidence/m1-s4-gemma-latency-20261111.json` (G),
  `planning/evidence/m2-router-live-test-20261111.json` (L),
  `planning/evidence/m3-skill-publication-20261111.json` (P),
  `planning/evidence/m3-skill-fresh-install-transcript-20261111.txt` (T).
- Decision ID: D22. Records the state of D1 (ADR 0002), D2 (ADR 0003), D5 (ADR 0006), D20
  (ADR 0020) and D21 (ADR 0021) after M1; changes
  none of them.

## Context

M1 (risk spikes with numeric gates) was merged in pull request 45 with many
gates not run or run with reduced samples (ADR 0019 allows a reduced sample
only when it is disclosed; an unrun check is not a passed check). The moves to
later milestones were announced only inside evidence files (C `scope_limit`, G
`limits`, R `limits`). The M1 exit statement says every gate passes "or the
dependent design item is re-decided in a new ADR". The audit listed the
leftovers; each line was re-read against the evidence files, the M1 rows of
`TEST_PLAN.md` Section 2 and Sections 8 to 11, plan Section 8 and ADRs 0002,
0018, 0020, 0021 and 0030 before it was repeated here. One audit status is
corrected: T-DEP-02 is partly met, not passed (the node tag was never recorded
and the refused ports were not shown to have a listener).

## Decision

`planning/milestones.json` and the `TEST_PLAN.md` pass criteria stay exactly as
they are: all 21 T-IDs remain M1 acceptance items and no criterion is weakened.
Moving T-IDs or their M1 parts between acceptance lists is OPEN (owner only).

Labels used below. LOCAL: a local live-check work unit before M7, laptop only,
no new account, needs the owner's go-ahead for a live run. TG: the first work
unit after the Telegram bots and the numeric user ID are available, before M6.
GOOGLE: the first work unit after the test account, the OAuth client published
In production and a minted token exist, before M6. A later owner report
(`../prompts/2026-11-11T233135Z-gmail-account-and-telegram-bot-created.md`)
says a test Gmail account and a Telegram bot were created; that is unverified
by any run and names no second bot, numeric ID, OAuth client or token.

### 1. Gate table

| Check | Measured in M1 (evidence file) | Missing | Now owed at | Needs from the owner |
| --- | --- | --- | --- | --- |
| T-ROUTE-13 (S1) | Hermes sends Responses-format POST and GET models to the base URL override, plain and tool turn seen, 1 to 8 runs per point (H); real relayed cloud turns answered, 5 calls with HTTP 200 (R); 15 and 16 character key behavior (H) | Tag object and peeled commit output; `requires-python`; `uv sync --frozen` on the Python 3.14 base; 10 of 10 turns with an explicit count of 0 direct cloud calls; cold boot with the local path blocked plus 1 cloud turn | Tag evidence and frozen install: M7 (image pins). Turn count and cold boot: LOCAL | Go-ahead for the live run |
| T-ROUTE-14 (S2) | Ollama `/v1/responses` accepted the Hermes request unchanged, 2 of 2 (1 plain, 1 tool turn); wire path recorded (H) | 10 of 10 local turns with at least 3 complete tool round trips | LOCAL | Go-ahead |
| T-ROUTE-15 (S4, A-15, A-16) | Direct Ollama calls, 1 run per case: e2b context 65536, 100% GPU, 26.4 s then 12.6 s on a 23809-token prompt (G); laptop agent turns: cold 25.4 s, warm 3.09, 2.55, 2.67 s, tool turn 10.5 s, effort low turn 18.9 s (H) | Agent turns through the web UI over the SOCKS path with recording, browser and Telegram applications open; 10 consecutive runs; 0 empty replies; swap verdict; model loaded after 30 idle minutes; A-16 observed with effort low | LOCAL for the laptop parts; the web UI over SOCKS needs the M7 stack; M8 part unchanged | Go-ahead; applications open during the run |
| T-ROUTE-16 (S7) | Account model list recorded; 1 turn each on three OpenAI model IDs (R); M2 uses two of them as general and reasoning models (L) | 3 of 3 bounded calls per chosen ID; any NVIDIA NIM model ID or call | OpenAI IDs: LOCAL. NIM: OPEN, see ADR 0023 | NIM: provide a key, or re-decide ADR 0003 |
| T-SEC-19 (S3, A-6, A-7) | 1 blocked turn each on API server and CLI, handler never ran, hook under 0.01 ms; toolset allowlist removed terminal, code, file, browser and delegation tools from the request; cron needs its own row (H) | 20 of 20 blocked attempts across API server and cron; a cron session that makes a tool call; approval non-generalization; 5 bypass prompts; Telegram toolset check; under 5 s (missed, item 2) | M4 with fakes plus a short local Hermes run; Telegram toolset: TG; deployed proof M8 | Go-ahead for the local run |
| T-SEC-17 (A-8), M1 part | Key names found in the pinned source only: background review, memory nudge, skill nudge, curator, title generation (H) | Keys toggled in a run; 30-minute idle run with 0 memory or skill file writes; injected content in the test mailbox | Local Hermes run in M4 or M5; the mailbox wording needs GOOGLE | Go-ahead; test mailbox |
| T-DEP-01 (S6, A-11 to A-13), M1 part | Instance kind shown by describe; bucket write and read; read-only volume listed at the evidence mount; secret delivered as an environment variable; unauthenticated URL answers 403 (C) | 6-hour CPU average; cold start of the real stack; peak memory; start with one secret absent; local-disk survival record; "exactly 1 volume" in describe output; run-time secret read through the API | M7 (the image in C held no Hermes) | Approval of M7 cloud spend at that time |
| T-DEP-02 (S5, A-14) | 20 of 20 `/api/tags` calls; 3 of 3 in-container restarts kept machine name and tailnet address, with a direct model call after each; userspace flag set in the probe; two ports refused (C) | Node tag never recorded; refusal not tested against a port with a listener; the call after restart was a stdlib probe, not a Hermes turn | M7 on the production node | None beyond M7 approval |
| T-ADV-01 (S9, A-18) | Nothing in M1. In M3: tap add, install and direct script run exit 0 on a fresh clone with an empty home, scan output captured, no direct `SKILL.md` URL (P, T) | Not run in M1; not in a clean container; run was the installed script, not an agent turn | Container clause: proposed for the M7 image, OPEN; ordering cannot be repaired (item 3) | Accept the deviation or ask for the container run |
| T-SKILL-03 (S10, A-19), M1 part | None | Whole M1 part | TG; M7 part unchanged | Two bots or a recorded one-bot decision; numeric user ID; go-ahead |
| T-REL-08 (S8, S11, A-10, A-20), M1 part | None. The laptop sign-in used the browser flow (prompt record 2026-11-11T114217Z) | Second sign-in for the instance; device sign-in possible for the account; refreshed `auth.json` copied within 10 s; 3 restarts; Google re-authorization within 60 s | ChatGPT part: M7. Google part: GOOGLE | Second sign-in; OAuth client and token |
| T-SEC-12 (S11) | None | Token info, one draft call, verification finding, In production status | GOOGLE | OAuth client In production; minted token |
| T-PRO-14 (S12, A-23) | `hermes cron create` stored the timezone; `hermes cron run` ran the job at once, listed with source direct (H) | 3 scheduled runs within 90 s; measured tick; 5 no-change polls with 0 model calls; Telegram delivery | Timing, tick and polls: LOCAL, before M6. Delivery: TG. A miss needs a new ADR before M6 | Go-ahead; bot |
| T-PRO-12 (S12, A-23), M1 part | Only the laptop `hermes cron run` above (H) | Operator path chosen and tested with terminal toolsets removed; 3 of 3 triggers with delivery; source `cron` with `trigger: run_now`; exact command | TG, before M6; the instance exec candidate can only be tried on an instance (M7), OPEN | Go-ahead; bot |
| T-ROUTE-23 (S13, A-24) | None as a spike. Side facts: the hook does not get the platform, the plugin records it from the session start hook, 1 sample each on API server and CLI (H) | 9 of 9 labelled turns, 1 auxiliary call, the distinguishing signal | TG, before M6 | Bot; go-ahead |
| T-ROUTE-19 (A-17), M1 part | None | 10 quit and start trials with times | LOCAL for the router probe on the laptop; the SOCKS-path clause needs the M7 stack; M8 part unchanged | Go-ahead |
| T-ROUTE-20, M1 part | Ollama 0.40.16; `ollama ps` facts for the e2b variant: context 65536, 100% GPU (G) | Saved `ollama list` and `ollama ps` output 5 minutes after a tool turn through the stack | LOCAL | Go-ahead |
| T-SEC-13, M1 part | Listener on loopback only (G, C); two ports refused from the instance (C) | LAN-address request; serve status with Funnel off; policy text review; refused port that has a listener | LOCAL | Go-ahead; policy text |
| T-DEP-16, M1 part | Machine name kept across restarts (C) | `tailscale status` record; agent tag; 0 duplicate nodes | LOCAL for the laptop status; tag across restarts on the production node at M7 or M8 | Go-ahead |
| T-DOC-08, M1 part | Scattered: tag and short commit (H, T), Python 3.14.7 (T), Ollama version and Gemma tag (G), model IDs (R, L) | One pin record; full commit; `uv.lock` sha256 | M7, when the image pins are fixed | None |
| T-DEP-15, M1 part | None | The M1 trial (1 of the 2 new device and network sign-in trials; the second is owed within 24 hours before the upload, M10); the meeting read back with the token within 5 minutes; 1 calendar call and 1 mail call afterwards | GOOGLE | Performs the M1 trial |
| Spike stack: instructor `web_ui.py` | Not used by any M1 spike (C `scope_limit`; H ran CLI and API server); L lists the web UI path as not tested | Any turn through the web UI | M7; first local use in LOCAL if practical | Go-ahead |
| A-22 (M7 measurement, early data) | In-container exit: back after 14, 13 and 19 s; external stop and start: about 100 to 105 s, once left stopped (C) | 95th percentile on the real stack | M7, as planned | None |

### 2. Gate misses not re-decided here (OPEN)

- Blocked-reply latency. Criterion (T-SEC-19): "each blocked reply arrives in
  under 5 s"; T-SEC-05 repeats it for cases 6 and 7 in M4 and M8. Measured (H,
  A-7): "hook time under 0.01 ms; blocked turns took 11.4 s (API server) and
  13.1 s (CLI)", 1 turn each on the local model. This is a miss. Recommendation
  (proposal only): keep the criterion, and in M4 measure the time from the tool
  call to the refusal and the whole turn on the model the route really uses;
  if the whole turn still exceeds 5 s the owner decides whether the criterion
  means the refusal or the turn. OPEN.
- Swap growth for e2b. Gate: "no swap growth". Measured (G): swap used 5905 MB
  before and 6154 MB after, about 0.25 GB growth, 1 run, other applications
  running. ADR 0020 chose e2b on the pre-registered rule and did not judge this
  clause. Recommendation: rerun in LOCAL under recording conditions; OPEN.
- Effort low sample. The adopted setting (ADR 0021 item 3) was timed once:
  18.9 s for a turn with an unneeded tool call (H), above the 15 s warm gate and
  not judged anywhere. Rerun in LOCAL; OPEN.
- Reduced samples. H ran 1 to 8 runs per point, G 1 run per case, R 1 turn per
  model, C is "confirmed with reduced samples". The planned counts stay owed
  as listed in the table unless the owner accepts a reduced count; OPEN.

### 3. Deviations that can no longer be repaired

- T-SKILL-03 required Telegram round-trip evidence dated before M3 skill work;
  M3 is merged and no such evidence exists.
- T-ROUTE-23 required the `source` field to be proven or re-decided in an ADR
  before M2; M2 is merged and logs cron and Telegram sources as unknown (L).
- T-ADV-01 was first exercised in M3, on the laptop and not in a container.
- No evidence shows the spike instance carried the label `app=csci599-a3`; the
  instance is deleted (C).
- The ChatGPT relay spike names no stored probe script and says its relay log
  stays outside the repository (R); the M1 deliverable asked for `.py.txt`.
- The Hermes local spike report was written by the coordinating agent from the
  delegated agent's returned text (H `note`); it is second-hand.

### 4. Superseded statements in older ADRs

- ADR 0020 item 2 (reasoning effort none for local requests) is superseded by
  ADR 0021 item 3 (low): none gave 0 of 7 structured tool calls on replay (H).
- ADR 0002 ("The commit is an assumption until then"). Tracked evidence now shows: H names "Hermes
  v0.22.7 (commit b200f5bc)"; T shows the version line of a new shallow clone
  of tag v0.22.7, "Hermes Agent v0.22.7 (2026.9.24)" with local revision
  b200f5bc60e3 and Python 3.14.7. Those 12 characters equal the start of the
  expected commit. Still not in evidence: the full 40-character commit, the tag
  object and peeled commit output, `requires-python`, a `uv sync --frozen` run
  and a base image digest. The pin stays partly verified. The version line
  also prints 2026.9.24 for v0.22.7, so the ADR 0002 statement that the date
  tag is a different release remains unverified research.
- ADR 0020 item 1 promised a Modelfile in the repository. None is tracked. It
  is owed at M7 with the laptop setup instructions.
- ADR 0006 names gemma4:e4b; ADR 0020 supersedes the model name. The exposure
  rules of ADR 0006 are unchanged.
- ADR 0018 is unchanged; C supports in-container exit as the restart method.
  ADR 0030 is unchanged.

### 5. Resources and standing state left by the spikes

From C `resources_kept`, by role: the runtime service account, the image
repository, the private state bucket, the secret holding the Tailscale auth key
(created by the owner), and the tailnet device of the deleted spike instance
(offline; T-DEP-16 requires its removal by M8). Not in that list: the Tailscale
serve entry on the laptop that forwards tailnet TCP 11434 to loopback Ollama,
approved in
[this record](../prompts/2026-11-11T115352Z-approve-serve-and-spike-resources.md);
its current state is not recorded and was not checked. Spike cost: "Not
measured"; C estimates well under USD 0.50 against the approved cap of USD 2.
Keeping or removing any of these is OPEN.

## Alternatives

- Mark the M1 parts passed on the reduced samples: rejected, an unrun check is
  not a passed check.
- Edit `milestones.json` now to move T-IDs: rejected, owner-authorized only.
- Run the missing spikes in this work unit: not authorized (no live check,
  cloud action or spend in the clean-up scope).

## Consequences

- Grading risk: M1 stays not complete, so M2 to M10 cannot be marked complete
  in the ledger until the owner decides how M1 closes. Unproven send-gate
  behavior on cron and Telegram, an unmeasured web UI path and unproven sign-in
  persistence touch Security 15, Routing 20 and Memory 15; a defect found at M7
  or M8 lands close to the freeze. The dates are facts, not a reason to cut a
  check (ADR 0015).
- Technical risk: M4 and M6 build on Hermes behavior seen once or never (cron
  tool calls, platform identity, Telegram delivery, run-now path). Fakes prove
  our logic only. The TG and GOOGLE units exist to shrink that risk early.
- OPEN for the owner: (a) how M1 is closed or its acceptance list split;
  (b) acceptance of reduced samples; (c) the 5 s criterion; (d) NIM, ADR 0023;
  (e) the container run for the tap install; (f) kept resources; (g) go-ahead
  for the LOCAL, TG and GOOGLE live runs. This record grants none of them.
