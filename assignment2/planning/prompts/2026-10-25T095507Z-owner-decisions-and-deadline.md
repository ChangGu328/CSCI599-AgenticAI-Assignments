# Owner Decisions D1, D2, D3, D9, and Root Document Updates

- Captured at (UTC): 2026-10-25T09:55:07.664086+00:00
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation from Chinese.
- Relevant milestone: M0 gate (ADR 0002 open decisions); affects M1-M10.
- Authority: explicit user instruction.
- Working branch: `a2/m0-planning` at `1f70cc3`.

## Translated request

"D1: adopt the recommended corpus. D2: I have OpenAI + Anthropic + Gemini. D3:
adopt the recommendation and support multi-turn memory. Set the due date to
Oct 27, 2026 11:59 PM. Updating the root-directory README and AGENTS.md is
allowed."

## Agent interpretation

- D1: the corpus is the Python Enhancement Proposals (PEPs) at a pinned revision.
  The license still needs verification in M2.
- D2: three providers are available: OpenAI, Anthropic, and Google Gemini. All
  three are wired into the router.
- D3: the service claims multi-turn memory and persists it in Firestore, the
  recommended store.
- D9: the due date is 2026-10-27 23:59. The time zone was not stated. The agent
  assumes US Pacific time (PDT, UTC-7), which is 2026-10-28T06:59Z. About 69
  hours remained at capture time.
- D7, partial: the owner approved updates to the root `README.md` and root
  `AGENTS.md`. The owner did not address the proposed root GitHub workflow for
  Assignment 2 CI, so that part of D7 remains open.
- D4, D5, D6, D8, D10, D11: in the previous reply the agent said it would follow
  the recommended defaults unless the owner objected. This message raised no
  objection. The agent treats those defaults as accepted by non-objection, not by
  explicit confirmation. It will reconfirm the cloud-affecting ones (D6
  credentials, D8 early deploy, D11 region) before the first cloud action.
- This message does not authorize starting M1, paid provider calls, cloud
  resources, pushes, or pull requests.
