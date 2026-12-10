# The Owner Answers the Unattended-Run Checklist

- Captured at (UTC): 2026-12-09T09:47:00Z
- Source: project owner, a typed chat message in the M11 session, received
  shortly before this capture. It answers the agent's five-item checklist for
  the unattended run: keep the host awake, pause automatic macOS updates, keep
  the owner queue's terminal open, export the billing and model cost reports,
  and say whether the deployed Claude key is the local one and what its rate
  limit is.
- Capture mode: faithful English translation from Chinese.
- Milestone: M11 (sealed evaluation, attack round 2 and freeze).
- Authority: an explicit owner instruction; the reading below is the agent's
  interpretation.
- Working branch: `a4/m11-sealed-evaluation`.

## Translated request

"Items 1 to 3 are done. For item 4, using estimated prices is enough. For
item 5, it just uses the local .env, with no limit set."

## Agent interpretation

- Items 1 to 3: the host's sleep is disabled, automatic macOS updates are
  paused, and the owner queue's terminal stays open. The agent checked the
  power settings: sleep is disabled and no software update is pending.
- Item 4: the owner will not export the billing or model cost reports. The
  weekly cost of check T-GATE-58 is therefore estimated from list prices and
  measured quantities instead of the billing export. Every estimate shows its
  unit price and quantity, and the report labels the figures as estimates.
  How this is done is a decision the agent records before computing the
  figures.
- Item 5: the deployed system's Claude key is the same key as the local
  `.env` file, and the owner has set no rate or spend limit on it. The
  failure-mode report states the HTTP 429 answers of the deployed primary
  route as measured, with this as the owner's account of the key; the cause
  of the difference from the local Compose stack is not established.
