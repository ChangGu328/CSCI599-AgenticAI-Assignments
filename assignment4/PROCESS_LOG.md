## 1. AI tools used

Claude Code (Claude Fable 5.2, Opus 5.5, Opus 5, Fable 5), web fetch, macOS say.

## 2. Development narrative

On 2026-11-19 I told Claude Code "I want full marks, and code quality and traceability must be guaranteed" (translated). It proposed Countersign, an accounts-payable exception desk, which I adopted. Desk runs the LangGraph agent but cannot pay; gate runs no model and holds the only payment insert; counterparty hosts vendor agents over A2A. All run on Cloud Run and Cloud SQL.

Claude Fable 5.2 wrote the first ledger tool and secret-scan tests; then Claude Opus 5.5 wrote the rest in thirteen milestones, each on its own branch and pull request. Killing the process between two nodes exposed an overpayment defect: the resumed case lost what its steps had established and proposed 712595 cents in full instead of 711483 in part. Now a resumed case re-observes its completed steps first.

Seven prompt-injection attacks went through the real interfaces; the agent complied in none of 52 runs. On 120 sealed tasks it passed 73, 108 and 110 in three passes, against 65 for a rules-only baseline; a model-route outage hit pass 1. The replanning check failed in two passes and a trace-write defect stays open; the report states both. Claude assembled the video from a deployed demo run, voiced by macOS say.

## 3. AI-generated code attribution

db/ — schema by Claude Opus 5.5, review-fixed
deploy/ — deployment by Claude Opus 5.5, live-fixed
evals/ — harness by Claude Opus 5.5, audit-fixed
scripts/ — tools by Claude Opus 5.5, rehearsal-fixed
src/ — services by Claude Opus 5.5, attack-hardened
tests/ — tests by Claude Opus 5.5 and Claude Fable 5.2, extended

## 4. Verification narrative

Tests, CI, drills.

## 5. What you learned

Claude needed my sign-ins. Trade-offs were mine.
