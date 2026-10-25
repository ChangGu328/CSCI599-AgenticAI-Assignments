# Owner Decision: Write Our Own Firestore Saver

- Captured at (UTC): 2026-10-25T10:58:38.417195+00:00
- Source: project owner, current conversation.
- Capture mode: exact English quotation.
- Relevant milestone: M1 durable-state option; M6 (DEP-05, T-STATE-01).
- Authority: explicit user instruction; it settles ADR 0008.
- Working branch: `a2/m1-compatibility`.

## Instruction

"Skip the community package. Write our own Firestore saver on the official async
client and verify it with the conformance suite on the emulator."

## Agent interpretation

- Do not depend on `langgraph-checkpoint-firestore`.
- Implement a LangGraph checkpoint saver on `google.cloud.firestore.AsyncClient`.
- Verify it with the official `langgraph-checkpoint-conformance` suite against
  the local Firestore emulator. The instruction to verify on the emulator
  authorizes installing the gcloud `cloud-firestore-emulator` component on this
  machine. It does not authorize creating cloud resources.
- The saver is built in M1 to verify the durable-state option. M6 integrates it
  into the service with its degrade path and the live instance-replacement test.
