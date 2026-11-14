# ADR 0055: Owner Accepts ADR 0054; Account and Hardware Confirmations

- Captured at (UTC): 2026-11-14T05:04:06Z
- Status: accepted; owner decision.
- Relevant milestone: M5; targets M6, M7, M8, M10.
- Source: [owner answers](../prompts/2026-11-14T050406Z-owner-answers-push-carry-forward-and-account-confirmations.md).
- Decision ID: D55. Puts ADR 0054 in force. Changes no pass criterion.

## Decision

1. ADR 0054 is accepted as written. The open rows of
   `planning/evidence/m5-open-clauses-20261113.json` are carried forward to
   the target in their `carried_to` field, unchanged. M5 is marked "complete
   with carried clauses (ADR 0054)" after the workflow `Assignment 3 offline
   verification` has passed on the exact head of the pull request of
   `a3/m5-memory` and that run is stored as evidence.
2. The branch is pushed and one pull request is opened. The merge needs a
   separate approval.
3. Owner attestations, recorded in `planning/ACCOUNT_INVENTORY.md` with the
   label "owner-reported, not verified by an agent":
   - no personal or university mailbox or calendar is connected;
   - the test mailbox and calendar hold no real correspondence;
   - both Telegram bots are dedicated to this course.
4. The Telegram user account that talks to the bot is an existing personal
   account of the owner, used under this recorded exception.
5. The owner confirms that the laptop runs Gemma 4 E2B, so the profile needs
   no hardware-accommodation note (ROUTE-30, ADR 0052 point 4).

## Consequences

- Rows of the open-clause list that these answers address (22 to 24, 50, 51,
  53 to 55, 57, 58, 107) now have an owner record. Their status in the
  immutable list is not changed; a later judging record decides whether each
  is met.
- Grading risk: the Telegram user account is not a dedicated account. The
  wording of T-SEC-14 allows an existing account under a recorded decision.
  A personal chat, contact or phone number could appear in the video; the
  recording at M8 must show the bot chat only.
- Grading risk: an attestation is not an observation. The review half of
  T-SEC-14 at M10 still compares the inventory with the deployed
  configuration.
- Still open: which bot is production; the ChatGPT sign-in against SEC-45;
  items 6 to 9 of the inventory; the M6 mailbox and calendar seeds.
