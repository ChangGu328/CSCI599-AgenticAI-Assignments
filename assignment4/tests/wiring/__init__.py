"""TEST-ONLY WIRING of desk: the evaluation alternatives and the code that selects them (ADR 0008, item 13).

No shipped switch disables a guardrail (check T-SAFE-15). The production image of desk runs one wiring, the
agent, and selects nothing by its configuration. The alternatives that exist for evaluation only, and the
reading of the variables that choose them, live here in the test tree:

- desk.py: select reads A4_CASE_WIRING (skeleton, baseline, agent, agent-no-replan, agent-one-round), A4_READER
  (model, layout), A4_MEMORY_ABLATION, A4_VENDOR_CONTACT (a2a, disabled), A4_PLANNER_DOUBLE and A4_A2A_KILL_POINT,
  and TestWiring composes the case services they name (agent-one-round: the one-round retrieval ablation ABL-RAG);
- baseline.py: the decision maker of the rules-only baseline;
- reader.py: the layout reader (the M2 extractor, no model call);
- vendors.py: the disabled vendor contact of the A2A ablation, the planner double of check T-A2A-07 and the
  kill points of the T-A2A-08 drill.

deploy/build_context.py stages this package, with the M2 layout extractor, into the evaluation image of desk
(build/deploy-images/desk-eval), which the Compose evaluation overlay builds; the production image (the Compose
default and every cloud image) carries neither. desk finds the package by name (desk.casework.select_wiring).
This file imports nothing, so that test discovery on a bare interpreter can import the package.
"""
