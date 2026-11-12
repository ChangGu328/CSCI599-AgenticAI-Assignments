# Owner Go-Ahead: Lengthen the Ollama Keep-Alive and Rerun the Two Checks

- Captured at (UTC): 2026-11-12T01:25:37Z
- Source: project owner, current conversation user message (a reply button
  answering the agent's question "Set Ollama's keep-alive to 60 minutes and
  rerun the two model-stays-loaded checks?").
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestones: M1 (T-ROUTE-15 30-minute clause, T-ROUTE-20 5-minute
  clause, A-16 keep-alive observation).
- Authority: owner approval of a change to a setting on the owner's laptop.
- Working branch: `a3/m1-live-checks`.

## Translated message

"Lengthen it and rerun."

## Agent interpretation

- Approved: set the Ollama keep-alive on the laptop to 60 minutes, restart
  the Ollama application so it takes effect, and rerun the two checks that
  missed because of the 5-minute default. No cloud call is needed.
- The agent had stated the risk before the approval: a model that stays
  loaded holds about 7.5 GB of memory and may add swap pressure while
  recording.
- Not approved by this message: any push, pull request or merge; any Telegram
  or Google call; the relayed 2-Step Verification sentence, which still waits
  for the owner's confirmation in this session.
