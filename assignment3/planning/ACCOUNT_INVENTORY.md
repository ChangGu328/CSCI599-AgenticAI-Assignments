# Account Inventory

- Written at (UTC): 2026-11-12T05:18:41Z, in milestone M5, by an implementing
  agent from tracked records only. No account was opened, queried or signed in
  to for this file.
- Serves: check T-SEC-14 (review half) and requirement SEC-45; also SEC-22,
  SEC-23, SEC-24, SEC-35 and SEC-43 in [REQUIREMENTS.md](REQUIREMENTS.md).
- This file contains no account name, address, bot user name, numeric ID,
  project ID, resource name, URL or credential. Accounts are named by role only.

## Purpose

The assignment allows only dedicated temporary accounts and synthetic data, and
forbids connecting a personal or university mailbox, calendar or contact list.
This file lists every account, sign-in and key the assistant uses or is planned
to use, by role, with what the tracked records say about it and who made each
statement.

This file is a record of roles and status. It is not evidence that any account
exists, that an account is dedicated, or that an account holds only synthetic
data. Evidence is in the files cited in the last column; where no evidence
exists the cell says so.

Each statement carries one of three labels:

- "owner-reported, not verified by an agent": the owner said it; no agent
  observed it.
- "observed by an agent": an agent saw it in a run; the evidence or prompt
  record is cited. An observation by a side session was not repeated by the
  coordinating agent, and the evidence file says so.
- "OPEN: owner decision or confirmation needed": no record settles it.

## Accounts by role

"Connected to the agent" means connected to the deployed assistant or to a
local Hermes run. Nothing is deployed at the time of writing.

| Role | Kind | Dedicated to this assignment | Holds only synthetic data | Connected to the agent | Status and source of the statement |
| --- | --- | --- | --- | --- | --- |
| Test Gmail mailbox | Google mail account | Yes: owner-reported, not verified by an agent | No real correspondence: owner-reported, not verified by an agent (ADR 0055). The record counts 1 sent message that the owner calls a manual test email (content not read by any agent) and 1 synthetic draft | Not through the assistant. A side session made direct API calls with a token the owner minted; no Hermes turn and no plugin call used the account | Created: owner-reported, not verified by an agent (`prompts/2026-11-11T233135Z-gmail-account-and-telegram-bot-created.md`). 2-Step Verification off and recovery phone removed: owner-reported, not verified by an agent. Live calls: observed by an agent in a side session (`evidence/m1-google-account-group-20261112.json`) |
| Test Google Calendar | Calendar of the same Google account as the test mailbox | Yes: owner-reported, not verified by an agent | No real correspondence: owner-reported, not verified by an agent (ADR 0055). The record counts 2 events, both created by the owner during the sign-in trials | Not through the assistant. Direct API calls from a side session only | Same account as the row above: owner-reported, not verified by an agent. Event count: observed by an agent in a side session (`evidence/m1-google-account-group-20261112.json`) |
| Google OAuth client and Cloud project for the test account | OAuth client of type Desktop app in a Google Cloud project owned by the test account | Owned by the test account: owner-reported, not verified by an agent. Use for nothing else: not stated in any record | Holds no mailbox or calendar content. The client file and the token file are outside the repository: owner-reported, not verified by an agent | Not through the assistant. The plugin reads a short-lived access token today; the refresh token is for the M4 broker | Client, enabled APIs and consent screen In production: owner-reported, not verified by an agent. Token with 3 granted scopes and 0 extra scopes: observed by an agent in a side session (`evidence/m1-google-account-group-20261112.json`). Design: ADR 0010 |
| Telegram bot (production) | Telegram bot account | Yes, created for this course only: owner-reported, not verified by an agent (ADR 0055) | OPEN: owner decision or confirmation needed. No record describes any chat with the bot | No. No Telegram call has been made by any run | Two bots exist: owner-reported, not verified by an agent (`prompts/2026-11-12T000421Z-move-m7-stack-checks-two-bots-local-live-go-ahead.md`). Which bot has which role was not stated by the owner. The same record says the production token is entered by the owner into Secret Manager at M7 |
| Telegram bot (local tests) | Telegram bot account | Yes, created for this course only: owner-reported, not verified by an agent (ADR 0055) | OPEN: owner decision or confirmation needed. No record describes any chat with the bot | No. The laptop checks ran with no bot configured: observed by an agent (`evidence/m1-local-live-checks-20261112.json`) | Two bots exist: owner-reported, not verified by an agent (same prompt record). The same record says the token of this bot goes into the local `.env`; whether that was done is not recorded |
| Telegram user account that talks to the bot | Telegram user account | No: an existing personal account of the owner, used under a recorded owner decision (ADR 0055) | Not applicable: it is a personal account. Grading risk of an existing account: a personal chat, contact or phone number could appear in the video | No. No allowlist entry and no chat is recorded | Choice of an existing account: owner decision (ADR 0055). No record names the account or its numeric user ID ([IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) Section 9, last Telegram row) |
| ChatGPT sign-in used for the cloud model | Model provider sign-in (ADR 0003) | No: the records call it the owner's existing sign-in, and the plan names an education plan. OPEN: owner decision or confirmation needed on whether it is a university-provided account and whether that is acceptable under SEC-45 | OPEN: owner decision or confirmation needed. The account is not a mailbox, calendar or contact list; what else it holds is not recorded. The runs sent synthetic prompts only | Laptop: yes, model calls through the routing proxy. Cloud instance: no, the second sign-in is owed at M7 (ADR 0022) | Laptop sign-in done: owner-reported (`prompts/2026-11-11T114217Z-chatgpt-sign-in-done.md`); real turns through it: observed by an agent (`evidence/m1-chatgpt-relay-spike-20261111.json`, `evidence/m1-local-live-checks-20261112.json`) |
| Google Cloud project for the deployment | Google Cloud project | No: it is the semester project already used by earlier assignments; resources of this assignment are told apart by name. Observed by an agent | Holds no mailbox or calendar content. A private state bucket and other spike resources were kept; whether they stay is open point (f) of ADR 0022 | Nothing is deployed. A throwaway spike instance ran in M1 and was deleted | Project state: observed by an agent with read-only checks (`prompts/2026-11-11T114335Z-tailscale-and-gcp-ready.md`). Spike and kept resources: observed by an agent (`evidence/m1-cloud-tailscale-spike-20261111.json`). The course credit is not recorded |
| Tailscale tailnet | Tailscale account and tailnet | OPEN: owner decision or confirmation needed. No record says whether the tailnet is used only for this assignment | Holds device entries and keys only; no mailbox, calendar or contact data | Laptop: signed in with one device. A spike device joined in M1 and is now offline | Account, tag, grant and auth key done: owner-reported ([IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) Section 9). Sign-in with one device: observed by an agent (`prompts/2026-11-11T114335Z-tailscale-and-gcp-ready.md`). Spike device: observed by an agent (`evidence/m1-cloud-tailscale-spike-20261111.json`) |
| Tavily search key | API key of a web search service | OPEN: owner decision or confirmation needed. No tracked record shows that an account or key exists (ADR 0024) | Not applicable until a key exists; search queries are not account data | No. Search against the real service is not verified | OPEN: owner decision or confirmation needed. ADR 0024 counts the key as the twelfth credential and states that no record shows the owner created it |
| NVIDIA key | API key of a hosted model endpoint | OPEN: owner decision or confirmation needed. No tracked record shows that an account or key exists | Not applicable until a key exists | No. The second cloud model is not built (ADR 0023) and was not tested | OPEN: owner decision or confirmation needed. [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) Section 9 lists the item with no completion note; ADR 0003 item 7 plans it as the fallback |
| GitHub account that hosts the public skill repository | GitHub user account | No: it is an existing account of the owner. Inference by an agent from the offline scan, which matches the local operator name inside the repository address. OPEN: owner decision or confirmation needed | The public repository holds the skill only, with fresh history (ADR 0008). What else the account holds is not recorded | No credential of this account is given to the assistant. The assistant installs the skill from the public address without signing in | Publication done: observed by an agent (`evidence/m3-skill-publication-20261111.json`, `evidence/m3-skill-fresh-install-transcript-20261111.txt`). The account name is visible in those two files and in `evidence/m0-m3-progress-audit-20261111.json`, because the rubric requires the repository to be public |

## Not connected

Statement to be confirmed by the owner: no personal mailbox, no university
mailbox, no personal or university calendar, no contact list and no bot other
than the two Telegram bots above is connected to the assistant, to the plugin
or to any run recorded in `evidence/`.

Status: owner-reported, not verified by an agent. The owner confirmed on
2026-11-13 that no personal or university mailbox or calendar is connected
(ADR 0055). The attestation does not mention contact lists. No agent can
verify it from the repository. What the records do show: the only mailbox and calendar that
any recorded run reached is the test account above
(`evidence/m1-google-account-group-20261112.json`), and no recorded run reached
Telegram.

## Mailbox and calendar content

Counts only, as recorded in `evidence/m1-google-account-group-20261112.json`
(observed by an agent in a side session on 2026-11-12, not repeated since):

- Sent messages: 1. The owner says it is a manual test email. No agent read it.
- Drafts: 1, created by the side session with the owner's approval, addressed
  to a reserved example domain, subject marked synthetic, still unsent about 10
  minutes after creation.
- Messages returned by the first list call, before the draft was created: 2.
  The record does not say what they are.
- Calendar events: 2, both created by the owner during the new-device sign-in
  trials. The side session read their titles and start times and recorded
  neither.

The synthetic mailbox and calendar seeds planned for M6 do not exist yet. Until
they do, "100% of seeded messages and events are synthetic" has nothing to be
checked against.

## Open items for the owner

1. Telegram user account: settled by ADR 0055 (existing personal account,
   recorded exception). The grading risk stays: a personal chat, contact or
   phone number could appear in the video.
2. Telegram bots: both confirmed as created for this course only (ADR 0055).
   Still open: which one is production.
3. Test mailbox and calendar: the owner confirmed no real correspondence
   (ADR 0055). Before that record the item read: confirm that the 1 sent message, the 2 listed
   messages and the 2 calendar events contain no real correspondence and no
   real personal data, or delete them before M6 seeds the account.
4. "Not connected" attestation: confirmed for mailboxes and calendars
   (ADR 0055); contact lists and other bots are not named in the answer.
5. ChatGPT sign-in: state whether it is a university-provided account and
   decide whether it may stay as the cloud model sign-in. Grading risk: SEC-45
   reads "all other connected accounts are throwaway class-only accounts". A
   model sign-in is not a mailbox, calendar or messaging account, but a strict
   reading could count it. Technical risk of changing it: the M1 and M2 live
   results were measured on this sign-in.
6. GitHub account of the public skill repository: confirm that showing this
   account name in the public address and in three evidence files is accepted.
   Grading risk: it is an identifier of the owner in the submission. The
   rubric requires the repository to be public, so the address cannot be
   hidden.
7. Tailscale tailnet: state whether it is used only for this assignment.
8. Google Cloud project: it is shared with earlier assignments. Confirm that
   this is accepted, and decide the kept spike resources (ADR 0022 point f).
9. Tavily key and NVIDIA key: state whether each exists. Neither has a tracked
   record.

## How this file is checked

- Offline half of T-SEC-14: `tests/test_synthetic_data.py` scans every text
  file of the assignment, this one included, for mail addresses outside
  reserved domains, addresses at the university domain or a personal mail
  provider, phone-shaped numbers, home directory paths and the local operator's
  name. It runs with the rest of the test suite. It cannot tell whether a name
  in a profile file belongs to a real person; that stays a review item.
- Review half of T-SEC-14: at M10 a reviewer reads this file against the
  deployed configuration and the mailbox and calendar seeds, and the owner
  confirms the open items. The check does not pass while any row or section
  above is OPEN.
- When a fact changes, edit the row, cite the new record, and keep the three
  labels. Never add an identifier to this file.
