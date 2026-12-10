## 1. AI tools used

Claude Code (Claude Fable 5.2, Claude Opus 5.5, Claude Opus 5, Claude Fable 5) with web fetch; macOS say (video voice).

## 2. Development narrative

On 2026-11-19 I told Claude Code "I want full marks, and code quality and traceability must be guaranteed" (translated). I adopted its proposal, Countersign, an accounts-payable exception desk. Its agent cannot pay; only a separate, model-free service can record a payment.

Claude Fable 5.2 wrote the first day's ledger tool and tests; Claude Opus 5.5 wrote the rest across thirteen milestones, each on its own pull request. The worst bug: after a crash, a resumed case forgot its earlier findings and proposed paying an invoice in full instead of in part. Resumed cases now re-check their finished steps first. A model outage hurt the first evaluation pass, the replanning check failed, and one trace defect is still open. Claude also assembled the demo video.

## 3. AI-generated code attribution

db/ — schema by Claude Opus 5.5, review-fixed
deploy/ — deployment by Claude Opus 5.5, live-fixed
evals/ — harness by Claude Opus 5.5, audit-fixed
scripts/ — tools by Claude Opus 5.5, rehearsal-fixed
src/ — services by Claude Opus 5.5, attack-hardened
tests/ — tests by Claude Opus 5.5 and Claude Fable 5.2, extended

## 4. Verification narrative

Every merge passed CI's offline tests (5,094 at the end), and each guardrail has a test that fails without it. Live drills tested crashes and redeploys. The agent obeyed none of seven prompt-injection attacks in 52 runs, and passed 73, 108 and 110 of 120 sealed tasks in three passes (baseline: 65).

## 5. What you learned

I should retain control over important decisions, including design choices, implementation steps, and which failed checks to waive. Security-related decisions, account creation, and approval of cloud spending should also remain my responsibility.
