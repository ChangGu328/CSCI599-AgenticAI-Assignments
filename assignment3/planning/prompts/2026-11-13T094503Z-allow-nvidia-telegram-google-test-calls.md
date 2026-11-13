# Owner Permission: Laptop Test Calls to NVIDIA, Telegram and Google

- Captured at (UTC): 2026-11-13T094503Z
- Source: project owner, current conversation. The owner answered the
  agent's question "Allow laptop test calls to NVIDIA, Telegram and Google
  with the test credentials?" with the reply below.
- Capture mode: verbatim (the reply was in English).
- Relevant milestones: M1, M2, M3.
- Authority: owner permission.
- Working branch: `a3/m1-m3-acceptance`.

## Message

"Allow all three"

## Agent interpretation

- NVIDIA: a bounded spike for ADR 0034 item D2 with the key already in the
  local git-ignored environment file: model list, at most 20 model calls with
  synthetic content, one tool round trip, and whether a Responses endpoint
  exists. No model ID is chosen for the owner by the spike.
- Telegram: calls of the local-test bot from the laptop for the open M1
  clauses (bot identity, delivery to the allowlisted chat, a polling run, and
  turns the owner sends). The production bot is not used.
- Google: calls with the dedicated test account's token for the open
  T-SEC-12, T-DEP-15 and T-SEC-18 clauses: a scope check, one calendar call,
  one mail list call, one draft with a synthetic recipient on a reserved
  domain, and a check that the draft is still unsent. Nothing is sent.
- Secret values are loaded into process memory only; they are never printed,
  logged, copied or stored. No cloud resource is created. The permission
  covers these checks and nothing else, and does not approve a push.
