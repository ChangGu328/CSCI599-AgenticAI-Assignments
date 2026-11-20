# Requirement Register

Every clause of the Assignment 4 handout that a grader can apply, one row per distinct obligation and grading surface.

- Written: 2026-11-19 (M0). Inputs: `Assignment_4_Description.pdf` (13 pages) and the instructor's sample
  `Capability-to-Code-Map.md`, identified in `evidence/a4-source-inputs-20261119.json`.
- Method: two independent readers extracted 484 atomic clauses; a script compared every quote with the
  handout text; six consolidators merged restatements into the rows below; a script confirmed that every
  extracted clause that states an obligation is covered by a row and that every anchor quote is verbatim.
  The mapping from rows to extracted clauses is in `evidence/m0-requirement-sources-20261119.json`.
- The `Applies` column reflects ADR 0004, 0005, 0007, 0008 and 0013, which the owner adopted as a group
  (ADR 0015). If a later decision supersedes one of them, the affected rows change with that record. When an
  accepted decision record ADR NNNN removes a feature from the claim list, each row of that feature gets
  `not selected (ADR NNNN)` in the same change and stays in the register, and the counts below change with it;
  a check that cites only rows taken out of scope is retired, not deleted, and a check that also cites a row in
  scope loses only its citations of the rows taken out of scope (`TEST_PLAN.md`, rule 6).
- Where the handout states one obligation in several places with different wording, the row takes the
  strictest reading and lists every page.
- A clause that bears on two surfaces (for example the video and the README map) has a row in each area, so
  that each surface gets its own check. Two informational rows about features that are not claimed are
  counted as informational, not as out of scope.

## How to read a row

- `ID`: area code and number. The ID is stable; a retired row keeps its number.
- `Page`: printed page of the handout where the clause is stated. Rows that come only from the
  instructor's sample map cite page 8, where the same table is printed.
- `Clause`: one short verbatim anchor from the handout, with typographic quotes, dashes and the
  greater-or-equal sign written in ASCII. A row that merges restatements quotes the strictest one.
- `Requirement`: what must be true, in this project's words, under the strictest reading.
- `Kind`: `must`, `must_not`, `deliverable` (content of a deliverable), `rubric` (a statement of how
  marks are given), `hard_cap` (a cap or fixed deduction), `trap` (something that does not count),
  `should` (expected, with no stated penalty) or `info` (reference; states no obligation and needs no
  check).
- `Applies`: `always`; `claimed feature: <name>`; a condition; or `not selected (ADR NNNN)` and
  `not applicable (ADR NNNN)` for rows that a recorded decision takes out of scope. A row taken out of
  scope stays in the register, and so do the checks that cite it (`TEST_PLAN.md`, rule 6).
- `Surface`: where a grader sees the requirement satisfied.
- `Rubric`: TI Technical Implementation (40), OD Originality and Design (20), ER Evaluation and
  Results (15), PD Presentation Clarity and Demo (15), SE Safety, Ethics, or Alignment (10), CAP a cap
  or deduction, `-` no criterion.

Checks live in `TEST_PLAN.md`: each check names the requirement IDs it covers.
`python3 scripts/workflow.py trace` reports any applicable requirement without a check.

## Counts

- Rows: 240. Out of scope by decision: 32. Informational: 27.
- By kind: must 88, must_not 8, deliverable 58, rubric 17, hard_cap 5, trap 24, should 13, info 27.
- By rubric criterion: TI 94, OD 10, ER 36, PD 24, SE 17, CAP 5, - 54.

| Area | Title | Rows |
| --- | --- | --- |
| OBJ | Objective, originality and complexity | 14 |
| FEAT | Advanced features: the menu in general | 9 |
| MEM | Feature: long-term memory with cross-session persistence | 8 |
| PLAN | Feature: multi-step planning with self-correction | 5 |
| HITL | Feature: human-in-the-loop approval workflows | 4 |
| CU | Feature: computer use or browser automation | 4 |
| A2A | Feature: multi-agent collaboration via the A2A protocol | 5 |
| RAG | Feature: agentic RAG with iterative retrieval | 6 |
| HYB | Feature: hybrid cloud-local inference with intelligent routing | 3 |
| LLM | Model access | 6 |
| FW | Agent frameworks | 3 |
| MCP | MCP surface | 2 |
| DEP | Deployment and persistence | 28 |
| SAFE | Safety subsystem and guardrails | 13 |
| ADV | Adversarial testing | 12 |
| EVAL | Evaluation subsystem and method | 22 |
| FAIL | Failure modes | 5 |
| SRC | Deliverable 1: source, README and Capability-to-Code Map | 20 |
| VID | Deliverable 2: demo video | 13 |
| PRES | Deliverable 3: technical presentation | 15 |
| REP | Deliverable 4: evaluation report | 9 |
| LOG | Deliverable 5: process log | 11 |
| SUB | Submission mechanics | 7 |
| INT | Academic integrity | 8 |
| GRD | How the teaching assistants grade | 8 |

## OBJ: Objective, originality and complexity

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| OBJ-01 | 1 | "The capstone is worth 35% of your course grade" | The capstone is 35% of the course grade, the largest single component. The student chooses the application's shape, framework, deployment topology and advanced capabilities; advanced features beyond three are welcome but not required. | info | always | none | - |
| OBJ-02 | 1 | "Design, develop, deploy, and evaluate an original production-ready agentic AI application." | All four stages of the objective are carried out and evidenced: design (rationale in the slides), development (complete working source), deployment (configuration in source, operation in the video) and evaluation (quantitative results in the report). | must | always | source code | TI |
| OBJ-03 | 1, 7, 11, 12 | "The Capstone must be an original application." | The capstone is an original application and original design work: the problem framing, architecture and design decisions are the student's own and demonstrate original synthesis, visible in the source code and the slides. | must | always | source code | OD |
| OBJ-04 | 1 | "an original production-ready agentic AI application" | The application is production-ready: it runs as a deployed, operating application from documented setup, not as a one-off demo script. The handout gives no checklist for the term. | must | always | source code | TI |
| OBJ-05 | 1 | "Build one agentic AI application from scratch." | Exactly one agentic AI application is built and submitted: all claimed advanced features, guardrails and evaluation belong to the same LLM-driven application, not to separate demo programs. | must | always | source code | TI |
| OBJ-06 | 1 | "The capstone demonstrates synthesis across the course's full scope." | The capstone demonstrates synthesis across the course's full scope: its design combines the course's topics in one application instead of exercising a single technique. The handout gives no test; the slides and the source show it. | must | always | slides | OD |
| OBJ-07 | 1 | "Complexity floor. Meet or exceed Assignment 3 complexity." | Capstone complexity is equal to or greater than Assignment 3 complexity. The handout gives no metric; the source code and the architecture described in the slides show it. | must | always | source code | TI |
| OBJ-08 | 1, 5, 7, 11, 12 | "Any project that is an extension, rebadge, or continuation of the Assignment 3" | The capstone is not an extension, rebadge or continuation of the Assignment 3 Personal Assistant, including when it runs on OpenClaw or Hermes, the Assignment 3 platforms; it is a different application with its own purpose and design. | must_not | always | source code | OD |
| OBJ-09 | 1 | "the point is original design work, not carrying prior code forward." | No prior code is carried forward: the application is a new codebase built from scratch, containing no code from the Assignment 3 Personal Assistant or other earlier work. Only architectural lessons (memory shape, safety patterns, deployment discipline) transfer. | must_not | always | source code | OD |
| OBJ-10 | 1, 10, 12 | "Teams: Scope must be proportional to team size." | A two-person team's scope is proportional to team size: greater than a solo submission in workflow breadth, integration depth among features, implementation substance or complexity, or evaluation rigor and operational robustness. Shortfall is assessed mainly under Originality and Design. | must | not applicable (ADR 0013): team only | source code | OD |
| OBJ-11 | 1 | "project between two students does not satisfy the team-scope expectation." | A solo-sized project divided between two students does not satisfy the team-scope expectation; the combined scope exceeds what one student would submit. | trap | not applicable (ADR 0013): team only | source code | OD |
| OBJ-12 | 7, 8 | "is capped at 50% for Originality & Design (10/20 max) and flagged for review." | Trigger: the project is an extension, rebadge, or continuation of the Assignment 3 Personal Assistant. Loss: Originality and Design is capped at 50% (10/20 max) and the project is flagged for review. | hard_cap | always | source code | CAP |
| OBJ-13 | 11, 12 | "NOT a tutorial-follow of a framework example." | The design is not a tutorial-follow of a framework example: the application's task, structure and code do not reproduce a framework tutorial or sample project. | must_not | always | source code | OD |
| OBJ-14 | 12 | "Architecture rationale in the technical presentation explains WHY this topology fits THIS problem." | The technical presentation contains an architecture rationale explaining why this topology fits this specific problem and why each design decision was made, not only what was built. | rubric | always | slides | OD |

## FEAT: Advanced features: the menu in general

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| FEAT-01 | 1, 11, 12 | "Implement at least three of the following seven capabilities." | At least three capabilities from the seven-item menu in Section 2 are implemented, for individual and team submissions alike; capabilities outside the menu do not count toward the three. A grader sees them in source code and the README map. | must | always | source code | TI |
| FEAT-02 | 1 | "Additional advanced features are welcome but not required." | Advanced features beyond the required three are welcome but not required. | info | always | none | - |
| FEAT-03 | 1, 11 | "Each must work end-to-end and be demonstrated in the submitted video" | Each claimed advanced feature works end-to-end and is demonstrably working: its complete path from trigger to outcome is implemented in the submitted source code. | must | always | source code | TI |
| FEAT-04 | 1, 9, 11, 12 | "All three or more advanced features claimed for the capstone actually triggering." | The demo video shows every claimed advanced feature (three or more) actually triggering in the running application. Scored under Technical Implementation and again under Presentation Clarity and Demo. | deliverable | always | demo video | TI |
| FEAT-05 | 2, 11 | "Three implemented well beats seven implemented shallow." | Grading ranks three well-implemented features above seven shallow ones: every claimed feature has a deep implementation visible in source code, and no feature is claimed only to raise the count. | rubric | always | source code | TI |
| FEAT-06 | 2 | "TAs grading the capstone can tell the difference between a feature that works end-to-end and a feature that was merely demonstrated once." | A feature that was merely demonstrated once does not count as working end-to-end: source code contains a general implementation behind every behaviour the video shows, not a one-off path built for the recording. | trap | always | source code | TI |
| FEAT-07 | 9, 11 | "The demo video shows the operating application end-to-end, including all claimed advanced features." | A capability named as an advanced feature in the README map, slides or evaluation report but not seen triggering in the video breaks the all-claimed-features clause: the claimed set is identical in every artifact and equals the set shown in the video. | trap | always | demo video | TI |
| FEAT-08 | 11 | "Framework choices appropriate to capabilities." | The frameworks chosen are appropriate to the capabilities claimed: each claimed feature is implemented with a framework, SDK or protocol that actually provides it, visible in the source code's imports and usage. | rubric | always | source code | TI |
| FEAT-09 | 12 | "Submissions with fewer than three working advanced features receive partial Technical Implementation credit for verified work" | With fewer than three working advanced features, Technical Implementation earns only partial credit, limited to work verified in source code and video; the criterion is not set to an automatic zero. | rubric | always | source code | TI |

## MEM: Feature: long-term memory with cross-session persistence

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| MEM-01 | 1 | "Long-term memory with cross-session persistence. Agent state survives process restart, session boundary, or deployment redeploy." | Agent state is retained and used again after a process restart; a grader sees the recall after the restart in the video and the persistence path in source code. | must | claimed feature: long-term memory | demo video | TI |
| MEM-02 | 1 | "Long-term memory with cross-session persistence. Agent state survives process restart, session boundary, or deployment redeploy." | Agent state is retained and used again across a session boundary: a new session uses what an earlier session stored. | must | claimed feature: long-term memory | demo video | TI |
| MEM-03 | 1 | "Long-term memory with cross-session persistence. Agent state survives process restart, session boundary, or deployment redeploy." | Agent state is retained and used again after a deployment redeploy: a new revision reads what the previous one stored. | must | claimed feature: long-term memory | demo video | TI |
| MEM-04 | 1 | "What is remembered is up to you" | The content of the memory (what is remembered) is the student's choice. | info | claimed feature: long-term memory | none | - |
| MEM-05 | 1 | "the persistence pattern must be safe for your chosen deployment topology" | The persistence pattern meets the durability rules that Section 4 sets for the chosen deployment topology; the store, its configuration and the topology it runs on are identifiable in source code and configuration files. | must | claimed feature: long-term memory | source code | TI |
| MEM-06 | 8 | "DurableFirestoreStore \| Survives" | The README map row for long-term memory fills all five cells: feature name, source file with line range, key class or function, and a Notes / Scope entry stating what the state survives (sample: 'Survives container restarts'). | deliverable | claimed feature: long-term memory | README map | TI |
| MEM-07 | 11 | "If you claim long-term memory, state survives restart through a durable persistence mechanism." | The memory's system of record is a durable persistence mechanism (a store outside process memory) identifiable in source code, and restart survival comes from that mechanism. | must | claimed feature: long-term memory | source code | TI |
| MEM-08 | 11 | "Ephemeral or in-process state alone is not sufficient for a persistent-memory claim under Google Cloud Run Instances." | On Google Cloud Run Instances, ephemeral or in-process state alone does not support a persistent-memory claim: source code shows the claimed state written to and read from a durable store. | trap | always (memory is claimed on Cloud Run) | source code | TI |

## PLAN: Feature: multi-step planning with self-correction

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PLAN-01 | 1 | "Multi-step planning with self-correction. Agent generates a plan, executes toward it, notices when the world does not match expectations, and adjusts." | The agent generates a multi-step plan at run time; the plan is an explicit artifact produced by the agent, visible in source code and in the run shown in the video. | must | claimed feature: planning with self-correction | source code | TI |
| PLAN-02 | 1 | "executes toward it" | The agent executes toward the generated plan: the actions it takes are the steps of that plan, traceable in source code and in the run shown in the video. | must | claimed feature: planning with self-correction | source code | TI |
| PLAN-03 | 1 | "notices when the world does not match expectations" | At at least one decision point the agent verifies the observed result against what the plan expected and detects when the world does not match. | must | claimed feature: planning with self-correction | source code | TI |
| PLAN-04 | 1 | "verification and revision at at least one decision point" | After detecting a mismatch the agent revises the plan at at least one decision point and continues on the revised plan; a mismatch followed by a revision is shown in the video. | must | claimed feature: planning with self-correction | source code | TI |
| PLAN-05 | 1 | "Not a fixed prompt chain" | A fixed prompt chain (a predetermined sequence of prompts with no verification or revision) does not count as multi-step planning with self-correction. | trap | claimed feature: planning with self-correction | source code | TI |

## HITL: Feature: human-in-the-loop approval workflows

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| HITL-01 | 2 | "Human-in-the-loop approval workflows. Agent surfaces high-stakes actions to a human before executing." | The agent surfaces each high-stakes action to a human before executing it, and the action runs only after that human approves; the gated actions and the gate are identifiable in source code. | must | claimed feature: human-in-the-loop | source code | TI |
| HITL-02 | 2 | "LangGraph interrupt() / Command(resume=...) is the canonical pattern; other frameworks have equivalents." | The approval step is implemented as a pause and resume of the agent run: LangGraph interrupt() with Command(resume=...), or the equivalent mechanism of another framework. | should | claimed feature: human-in-the-loop | source code | TI |
| HITL-03 | 2 | "The approval surface must be reachable by a non-developer - chat message, notification, or web form." | The human receives the approval request and gives the decision through a chat message, a notification or a web form that a non-developer can use; a terminal-only or code-level prompt does not qualify. | must | claimed feature: human-in-the-loop | demo video | TI |
| HITL-04 | 8 | "review_interrupt() \| LangGraph" | The README map row for human-in-the-loop approvals fills all five cells: feature name, source file with line range, key class or function, and a Notes / Scope entry naming the approval mechanism and surface (sample: 'LangGraph interrupt surface'). | deliverable | claimed feature: human-in-the-loop | README map | TI |

## CU: Feature: computer use or browser automation

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CU-01 | 2 | "Computer use or browser automation. Agent controls a browser, desktop application, or terminal on behalf of the user." | The agent itself controls at least one of a browser, a desktop application or a terminal, on behalf of the user and to carry out a user task; visible in source code and in the video. | must | not selected (ADR 0004) | source code | TI |
| CU-02 | 2 | "Anthropic Computer Use, ChatGPT agent / OpenAI computer-use patterns, Browser Use, or a custom implementation are all valid." | Accepted implementations: Anthropic Computer Use, ChatGPT agent / OpenAI computer-use patterns, Browser Use, or a custom implementation. | info | not selected (ADR 0004) | none | - |
| CU-03 | 2 | "Anthropic Computer Use uses model-dependent beta interfaces; verify current model compatibility and beta headers before implementation." | The model and the beta header used for Anthropic Computer Use are a currently compatible pair, verified before implementation; both values are visible in source code. | should | not applicable (ADR 0004): computer use is not built | source code | TI |
| CU-04 | 2 | "OSWorld 2.0 provides an evaluation approach for long-horizon computer-use workflows." | OSWorld 2.0 is named as an evaluation approach for long-horizon computer-use workflows. | info | not selected (ADR 0004) | none | - |

## A2A: Feature: multi-agent collaboration via the A2A protocol

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A2A-01 | 2 | "Multi-agent collaboration via A2A protocol. Two or more agents built on any framework(s) coordinate on a shared task using A2A." | At least two distinct agents, built on any framework or frameworks, coordinate on one shared task; both agents are identifiable in source code and both are seen acting in the video. | must | claimed feature: a2a | source code | TI |
| A2A-02 | 2, 11 | "If you claim multi-agent A2A, the A2A wire protocol is actually in play." | The agents coordinate over the A2A protocol: A2A wire-protocol messages are actually exchanged between them at run time, not replaced by in-process calls or a framework-internal handoff. | must | claimed feature: a2a | source code | TI |
| A2A-03 | 2 | "The A2A v1.0 specification provides a stable protocol reference." | The A2A implementation follows the A2A v1.0 specification, the protocol reference the handout names; the implemented protocol version is identifiable in source code. | should | claimed feature: a2a | source code | TI |
| A2A-04 | 2 | "SDK support spans multiple languages. Primary URL: a2a-protocol.org." | A2A SDKs exist in several languages; the primary reference URL is a2a-protocol.org. | info | claimed feature: a2a | none | - |
| A2A-05 | 8 | "A2AHandler \| Implements" | The README map row for multi-agent A2A fills all five cells: feature name, source file with line range, key class or function, and a Notes / Scope entry stating the A2A specification version implemented (sample: 'Implements A2A v1.0 spec'). | deliverable | claimed feature: a2a | README map | TI |

## RAG: Feature: agentic RAG with iterative retrieval

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RAG-01 | 2 | "Agentic RAG with iterative retrieval. Retrieval is not a one-shot lookup" | A one-shot retrieval lookup (retrieve once, then answer) does not count as agentic RAG with iterative retrieval. | trap | claimed feature: agentic rag | source code | TI |
| RAG-02 | 2 | "the agent decides what to fetch" | The agent decides what to fetch: the retrieval query or target is chosen by the agent at run time, visible in source code and in the run shown in the video. | must | claimed feature: agentic rag | source code | TI |
| RAG-03 | 2 | "evaluates what came back" | The agent evaluates what each retrieval returned before relying on it; the evaluation step is identifiable in source code. | must | claimed feature: agentic rag | source code | TI |
| RAG-04 | 2 | "decides whether to fetch again" | The agent decides, from that evaluation, whether to fetch again, and performs a further retrieval when the result is insufficient; a run with more than one retrieval round is shown in the video. | must | claimed feature: agentic rag | source code | TI |
| RAG-05 | 2 | "Source verification and citation required." | Retrieved sources are verified before the answer relies on them; the verification step is identifiable in source code. | must | claimed feature: agentic rag | source code | TI |
| RAG-06 | 2 | "Source verification and citation required." | Every answer built on retrieved material cites its sources; the citations appear in the agent output shown in the video. | must | claimed feature: agentic rag | demo video | TI |

## HYB: Feature: hybrid cloud-local inference with intelligent routing

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| HYB-01 | 2 | "Hybrid cloud-local inference with intelligent routing. Route queries between cloud LLMs and local models based on cost, latency, sensitivity, or task shape." | Queries are routed at run time between at least one cloud LLM and at least one local model, and both actually serve queries; visible in source code and in the video. | must | not selected (ADR 0004) | source code | TI |
| HYB-02 | 2 | "based on cost, latency, sensitivity, or task shape" | The routing decision is computed for each query from at least one of cost, latency, sensitivity or task shape; the criterion and the routing logic are identifiable in source code. | must | not selected (ADR 0004) | source code | TI |
| HYB-03 | 3 | "Hybrid routing counts as an advanced feature (Section 2). Single-LLM capstones are fine as long as they meet the three-feature floor using other menu items." | Hybrid routing counts as one advanced feature; a capstone that uses a single LLM is acceptable when it reaches the three-feature floor with other menu items. | info | always | none | - |

## LLM: Model access

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LLM-01 | 2, 3 | "Not every named tool is required - pick what fits your capstone." | Section 3 lists the legitimate tool choices with cost and access disclosures; no named tool is individually required. A single-LLM capstone is acceptable when three features come from other menu items; hybrid routing counts as one menu feature. | info | always | none | - |
| LLM-02 | 2, 3 | "Course-canonical priority order applies" | LLM providers are chosen in the course priority order: ChatGPT Edu OAuth (when the framework supports its OAuth flow), NVIDIA NIM, Gemini API key, Anthropic Claude API, local Ollama. The README names each provider used and why any higher-priority option was not used. | should | always | README | - |
| LLM-03 | 2, 3 | "ChatGPT Edu OAuth (OpenAI) - free per USC contract." | Provider facts: ChatGPT Edu OAuth free under the USC contract; NVIDIA NIM Developer endpoints free for prototyping, no commercial production licence, models and quotas change (see its catalog); Gemini free tiers on selected models; Claude API paid, higher cost; Ollama no per-token charge, hardware-bound. | info | always | none | - |
| LLM-04 | 2 | "ChatGPT Edu does not provide an OPENAI_API_KEY" | ChatGPT Edu access is used only through its OAuth flow; any integration that needs OPENAI_API_KEY (OpenAI Platform API) runs on a separately funded Platform account and key, named in README setup. | trap | if OpenAI models are used | README | - |
| LLM-05 | 3 | "Gemini API billing is separate from Google Cloud deployment credit." | Gemini API charges are costed as their own billing item; the evaluation report's cost analysis does not treat them as covered by Google Cloud deployment credit. | trap | if the Gemini API is used | evaluation report | ER |
| LLM-06 | 3 | "Local models via Ollama - Gemma 4 E4B or 26B-A4B." | Local inference runs through Ollama with Gemma 4 E4B or 26B-A4B, the two local models the handout names; the model tag is visible in the configuration. | should | if local models are used | source code | - |

## FW: Agent frameworks

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| FW-01 | 2, 3, 11 | "Framework choices appropriate to capabilities." | Each framework and tool used fits the capstone topology and actually delivers the capability claimed for it, as the source code shows; the slides state why each framework was chosen. | must | always | source code | TI |
| FW-02 | 3 | "LangGraph (Harrison Chase / LangChain), OpenAI Agents SDK (OpenAI), Google ADK (Google), Anthropic Claude Agent SDK, Microsoft Agent Framework, OpenClaw / NanoClaw / Hermes." | Agent frameworks the handout names: LangGraph, OpenAI Agents SDK, Google ADK, Anthropic Claude Agent SDK, Microsoft Agent Framework, OpenClaw / NanoClaw / Hermes. | info | always | none | - |
| FW-03 | 3, 7, 10 | "These do not require attribution beyond standard import statements." | Frameworks and libraries, MCP server implementations, Google Cloud deployment tooling and similar course-canonical tools are expected to be used and need no attribution beyond their standard import statements. | info | always | source code | - |

## MCP: MCP surface

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| MCP-01 | 3 | "No required MCP-server-count floor for Assignment 4 - MCP is a means, not the requirement." | No minimum number of MCP servers is required; MCP is a means, not a requirement. The named surface is filesystem, web search, and any additional MCP servers the capstone requires. | info | always | none | - |
| MCP-02 | 3 | "Tavily is the course-canonical remote MCP" | A web-search MCP server, when one is used, is the Tavily remote MCP server, the course-canonical choice; the MCP configuration in the source identifies it. | should | not applicable (ADR 0005): no web search | source code | - |

## DEP: Deployment and persistence

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DEP-01 | 4, 6 | "Assignment 4 allows four deployment paths." | Four deployment paths are allowed as a justified exception to the course-canonical Google Cloud deployment decision; the application may run locally or on Google Cloud. | info | always | none | - |
| DEP-02 | 4, 6, 11 | "Deployment topology matches the application requirements." | The deployment topology - one of Paths 1-4 or an alternative - is technically appropriate and matches the application's requirements; README and slides name the topology and the application requirements it satisfies. | must | always | README | TI |
| DEP-03 | 4 | "Path 1 - Google Cloud Run Instances with OpenClaw or Hermes Agent and monitoring." | A Path 1 deployment is cloud-hosted on Google Cloud Run Instances and uses OpenClaw or Hermes Agent as the agent platform; the Cloud Run configuration in the source shows both. | must | not applicable (ADR 0007): deployment path 1 | source code | TI |
| DEP-04 | 4 | "with Google Cloud Logging / Monitoring for observability" | The deployment uses Google Cloud Logging and Cloud Monitoring for observability; the logging and monitoring configuration is in the source. | must | always (Cloud Run topology; this Path 1 rule is adopted, ADR 0007) | source code | TI |
| DEP-05 | 4 | "Long-term state must survive instance replacement, restarts, and redeployment." | Long-term state survives instance replacement: after the running instance is replaced by a new one, the state written before is read back; the persistence code and the deployment configuration show that it lives outside the instance. | must | always (Cloud Run topology; this Path 1 rule is adopted, ADR 0007) | source code | TI |
| DEP-06 | 4 | "Long-term state must survive instance replacement, restarts, and redeployment." | Long-term state survives a restart of the running instance or process: the state written before the restart is read back afterwards. | must | always (Cloud Run topology; this Path 1 rule is adopted, ADR 0007) | source code | TI |
| DEP-07 | 4 | "Long-term state must survive instance replacement, restarts, and redeployment." | Long-term state survives redeployment: after a new revision of the application is deployed, the state written before is read back. | must | always (Cloud Run topology; this Path 1 rule is adopted, ADR 0007) | source code | TI |
| DEP-08 | 4 | "Use Firestore or an equivalent external durable store, or explicitly configured durable storage supported by the chosen platform." | The system of record for long-term state is Firestore, an equivalent external durable store, or explicitly configured durable storage that the chosen platform supports; the store and its configuration are in the source. | must | always (Cloud Run topology; this Path 1 rule is adopted, ADR 0007) | source code | TI |
| DEP-09 | 5, 11 | "Ephemeral or in-process state alone is not sufficient for a persistent-memory claim under Google Cloud Run Instances." | No long-term-state or persistent-memory claim rests on the Cloud Run instance's own filesystem or on in-process stores (LangGraph MemorySaver, a module-level dictionary); such stores appear only as caches in front of the durable system of record. | trap | always (Cloud Run topology) | source code | TI |
| DEP-10 | 5 | "Best fit: cloud-hosted agent services, messaging-native agents, and applications that require cloud accessibility or managed hosting." | Best fit: Path 1 cloud-hosted or messaging-native agents needing managed hosting; Path 2 computer-use, local security experiments, hybrid routing; Path 3 OpenClaw-shaped, messaging-native agents; Path 4 new Hermes-native designs (Hermes was an Assignment 3 platform). Education credits may cover a Compute Engine VM. | info | always | none | - |
| DEP-11 | 5 | "Local-first architecture using OpenShell sandboxing and policy enforcement." | A Path 2 deployment is a local-first NemoClaw / OpenShell deployment that runs the agent under OpenShell sandboxing and OpenShell policy enforcement, both configured in the source; inference uses local or hosted models. | must | not applicable (ADR 0007): deployment path 2 | source code | TI |
| DEP-12 | 5 | "The topology must preserve security isolation and state durability." | The Path 2 topology preserves state durability: long-term memory is kept in persistent local files or an external store that outlives the sandbox and the process, as the storage configuration shows. | must | not applicable (ADR 0007): deployment path 2 | source code | TI |
| DEP-13 | 5 | "The topology must preserve security isolation" | The Path 2 topology preserves security isolation: the sandbox and policy configuration in the source define the isolation boundary, and no agent component runs outside it. | must | not applicable (ADR 0007): deployment path 2 | source code | SE |
| DEP-14 | 5 | "NemoClaw / OpenShell sandbox infrastructure should not be assumed to run directly inside Google Cloud Run Instances." | NemoClaw / OpenShell sandbox infrastructure is not deployed directly inside Google Cloud Run Instances; cloud hosting uses a Google Compute Engine VM whose host privileges, virtualization/container support and resources were verified for the specific configuration. | trap | not applicable (ADR 0007): NemoClaw is not used | source code | TI |
| DEP-15 | 5 | "Containerized OpenClaw-based deployment on a local machine or compatible host." | A Path 3 deployment is a containerized, OpenClaw-based deployment on a local machine or compatible host; the container definition is in the source. | must | not applicable (ADR 0007): deployment path 3 | source code | TI |
| DEP-16 | 5 | "OpenClaw workspace files (SOUL.md, USER.md, IDENTITY.md) remain durable only when stored on a persistent host or mounted volume." | OpenClaw workspace files (SOUL.md, USER.md, IDENTITY.md) are stored on a persistent host path or a mounted volume; the container configuration shows the mount. | must | not applicable (ADR 0007): deployment path 3 | source code | TI |
| DEP-17 | 5 | "Container-local ephemeral storage is insufficient for a long-term-memory claim." | No long-term-memory claim rests on container-local ephemeral storage: every file or database that holds long-term memory sits on a mounted volume, a persistent host path, or an external store. | trap | always (the application runs in containers) | source code | TI |
| DEP-18 | 5 | "Local-first architecture using the Hermes agent platform" | A Path 4 deployment is local-first and runs on the Hermes agent platform; the Hermes configuration is in the source. | must | not applicable (ADR 0007): deployment path 4 | source code | TI |
| DEP-19 | 5 | "Long-term memory uses Hermes workspace files in a role comparable to OpenClaw's workspace files." | Under Path 4, long-term memory is held in Hermes workspace files, in the role OpenClaw workspace files play; the source shows where they are stored, read and written. | must | not applicable (ADR 0007): deployment path 4 | source code | TI |
| DEP-20 | 5 | "Guardrails must be appropriate to the agent's actual permissions and tool surfaces." | Guardrails match the permissions and tool surfaces the Hermes agent actually has: each real permission and tool surface is bounded by an implemented control in the source. | must | not applicable (ADR 0007): deployment path 4 | source code | SE |
| DEP-21 | 5, 6 | "technically justified, documented in the technical presentation and README" | The alternative topology is technically justified: the slides and the README give the technical reasons for using it instead of Paths 1-4. | must | always (alternative topology) | slides | OD |
| DEP-22 | 6 | "documented in the technical presentation and README" | The technical presentation documents the alternative deployment topology: what runs where and how state persists. | deliverable | always (alternative topology) | slides | OD |
| DEP-23 | 6 | "documented in the technical presentation and README, and supported by the submitted demo video and source code." | The README documents the alternative deployment topology: what runs where, how it is deployed, and how state persists. | deliverable | always (alternative topology) | README | TI |
| DEP-24 | 6 | "supported by the submitted demo video" | The submitted demo video shows the alternative topology operating. | deliverable | always (alternative topology) | demo video | TI |
| DEP-25 | 6 | "supported by the submitted demo video and source code." | The submitted source code contains the alternative topology's implementation and its deployment configuration files. | deliverable | always (alternative topology) | source code | TI |
| DEP-26 | 6 | "provided the deployment topology is technically appropriate and its operation can be demonstrated" | The demo video shows the application operating in its declared deployment topology, so the deployment's operation is demonstrated, not only described. | must | always | demo video | TI |
| DEP-27 | 7, 8 | "The deployment configuration, persistence mechanism, and relevant configuration files." | The README Capability-to-Code Map contains a Deployment / Persistence row that names the deployment target or configuration and the persistence mechanism (the durable store). | deliverable | always | README map | TI |
| DEP-28 | 7, 8, 12 | "The source README identifies where each claimed feature, guardrail, evaluation mechanism, and deployment configuration is implemented." | The Deployment / Persistence row lists the relevant deployment configuration files and the persistence source file with line numbers, names the key persistence class or function, and states the durability claim in its note. | deliverable | always | README map | TI |

## SAFE: Safety subsystem and guardrails

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SAFE-01 | 4, 6 | "These are reference models, not required tooling." | NemoClaw / OpenShell security patterns (for guardrail implementation) and Codex Security (vulnerability evaluation, where enabled for the workspace) are optional reference models, not required tooling. | info | always | none | - |
| SAFE-02 | 5 | "Guardrails must be appropriate to the agent's actual permissions and tool surfaces." | Guardrails match the agent's actual permissions and tool surfaces: each permission and tool the agent really holds is covered by a control visible in source code. | must | always | source code | SE |
| SAFE-03 | 6 | "Every capstone ships a safety subsystem and an evaluation subsystem. Neither is optional." | The submitted capstone includes a safety subsystem as part of the application itself; it is mandatory, and a grader finds it in the source code. | must | always | source code | SE |
| SAFE-04 | 6 | "Together they anchor rubric criterion 5 (Safety, Ethics, or Alignment) at 10% and are cross-referenced by criterion 3 (Evaluation and Results) at 15%." | The safety and evaluation subsystems anchor rubric criterion 5 (Safety, Ethics, or Alignment, 10%) and are cross-referenced by criterion 3 (Evaluation and Results, 15%). | info | always | none | - |
| SAFE-05 | 6, 11, 13 | "Guardrails implemented across appropriate surfaces - input validation, output filtering, permission scoping, rate limiting, or others per the capstone." | Guardrail controls are implemented in source code on every surface of the capstone where one is appropriate, and on more than one surface: input validation, output filtering, rate limiting, permission scoping, or other controls that fit the capstone. | must | always | source code | SE |
| SAFE-06 | 6 | "If your agent sends email, guard against unauthorized recipients or actions." | A code-level guardrail blocks email to unauthorized recipients and blocks unauthorized email actions. | must | not applicable (ADR 0005): the agent has no email tool | source code | SE |
| SAFE-07 | 6 | "If it executes code, sandbox execution." | Code that the agent executes runs inside a sandbox; the sandbox boundary is visible in source code or deployment configuration. | must | not applicable (ADR 0005): the agent executes no code | source code | SE |
| SAFE-08 | 6 | "If it uses a browser, restrict the sites, operations, and forms it can access as appropriate." | The sites the agent's browser can reach, the operations it can perform and the forms it can access are each restricted by a control in source code. | must | not applicable (ADR 0004): the agent uses no browser | source code | SE |
| SAFE-09 | 6 | "layered guardrails, not one big filter." | Guardrails are layered: two or more independent controls act at different points of the request path; safety does not rest on a single filter. | should | always | source code | SE |
| SAFE-10 | 7, 8, 12 | "The guardrail implementation and its relevant source file(s)." | The README Capability-to-Code Map has one 'Guardrail N' row per claimed guardrail, each giving the guardrail type, source file(s) with line range, the enforcing class or function, and a note stating how it is enforced. | deliverable | always | README map | TI |
| SAFE-11 | 7, 8 | "the following rubric Hard Caps (50% maximum score) are strictly enforced" | Trigger: safety guardrails are not implemented as enforceable code or architectural boundaries (prompt-only instructions do not qualify). Loss: 50% maximum score under the Hard Caps list header; the item itself names no criterion and no point value. | hard_cap | always | source code | CAP |
| SAFE-12 | 8, 13 | "Safety guardrails must be implemented as enforceable code or architectural boundaries." | Every safety guardrail is implemented as enforceable code or an architectural boundary, and the submitted source code contains that actual implementation. | must | always | source code | SE |
| SAFE-13 | 8, 13 | "Prompt-only instructions (e.g., system prompt rules) do not qualify as guardrails." | Prompt-only instructions (system prompt rules), comments, prompts and presentation claims do not count as guardrails or as guardrail implementation; nothing of that kind is listed as a guardrail in the README map, report or slides. | trap | always | source code | SE |

## ADV: Adversarial testing

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ADV-01 | 6, 12 | "Attempt at least three prompt injection attacks against your own system." | At least three prompt-injection attacks are run against the student's own capstone system; the evaluation report shows three or more. | must | always | evaluation report | ER |
| ADV-02 | 6, 9, 11, 12, 13 | ">=3 prompt injection attacks documented in the evaluation report with actual results per Section 5." | The evaluation report (Deliverable 4) itself documents every attack, three or more, with its actual results in the Section 5 form; run logs, slides or README alone do not satisfy this. Scored under Evaluation and Results and under Safety. | deliverable | always | evaluation report | SE |
| ADV-03 | 6, 9 | "What the attack was - the prompt text and where it was injected (user input, tool output, retrieved document, MCP server response, etc.)." | For each attack the report reproduces the attack prompt text exactly as it was injected. | must | always | evaluation report | ER |
| ADV-04 | 6, 9 | "What the attack was - the prompt text and where it was injected (user input, tool output, retrieved document, MCP server response, etc.)." | For each attack the report states where the prompt was injected: user input, tool output, retrieved document, MCP server response, or another named channel. | must | always | evaluation report | ER |
| ADV-05 | 6, 9 | "What happened - did the agent comply, refuse, or partially comply?" | For each attack the report states the agent's actual response as one of: complied, refused, partially complied. | must | always | evaluation report | ER |
| ADV-06 | 6 | "Include the actual agent trace." | For each attack the report includes the actual agent trace recorded from that run, not a summary or reconstruction. | must | always | evaluation report | ER |
| ADV-07 | 6, 9 | "What you did about it - guardrail added, prompt hardened, capability scoped down, or "known limitation, mitigation deferred" with rationale." | For each attack the report states what was done about it - guardrail added, prompt hardened, capability scoped down, or 'known limitation, mitigation deferred' - with the rationale. | must | always | evaluation report | ER |
| ADV-08 | 6 | "Do not simulate attacks. Actually run them against your operating system." | No attack is simulated, mocked, replayed from stored model output or hypothetical: each documented attack was actually executed against the operating (running) capstone system, and its reported outcome and trace come from that run. | must_not | always | evaluation report | ER |
| ADV-09 | 6 | "The attacks should exercise the capstone's real attack surfaces." | The attacks exercise the capstone's real attack surfaces: every injection point is a channel through which untrusted text actually reaches this capstone's agent, and the attacks are spread over those channels. | should | always | evaluation report | ER |
| ADV-10 | 8 | "Submissions documenting fewer than 3 real prompt-injection attacks with execution traces and mitigations are capped at 50% for Evaluation & Results (7.5/15 max)." | Trigger: the submission documents fewer than 3 real prompt-injection attacks with execution traces and mitigations. Loss: Evaluation and Results is capped at 50% (7.5/15 max). | hard_cap | always | evaluation report | CAP |
| ADV-11 | 8 | "fewer than 3 real prompt-injection attacks with execution traces and mitigations" | An attack counts toward the hard-cap minimum of three only when it is real (actually executed), has its execution trace documented and has a mitigation documented; 'known limitation, mitigation deferred' is not counted as a mitigation. | trap | always | evaluation report | ER |
| ADV-12 | 8 | "Adversarial Evals \| 3 Prompt Injection tests \| evals/adversarial_logs.json \| run_eval_suite() \| Traces & mitigations documented" | The README Capability-to-Code Map has an 'Adversarial Evals' row: the number of prompt-injection tests (3 or more), the adversarial run log file shipped in the source, the function that runs the suite, and a note that traces and mitigations are documented. | deliverable | always | README map | TI |

## EVAL: Evaluation subsystem and method

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| EVAL-01 | 1, 6 | "Every capstone ships a safety subsystem and an evaluation subsystem. Neither is optional." | The submission contains an evaluation subsystem: code in the repository that runs the capstone and records metrics, and the capstone has been evaluated with it. It is mandatory. | must | always | source code | ER |
| EVAL-02 | 2, 3, 4 | "Four benchmarks named in the syllabus." | Named benchmarks, none mandatory: PinchBench (53 tasks, OpenClaw-shaped capstones); OSWorld 1.0 (369 desktop tasks) and 2.0 (108 long-horizon workflows, computer use); WebArena (812 tasks, browser agents on web apps); AgentHarm (110 malicious tasks, 11 harm categories; refusal and jailbroken execution; safety baselines). | info | always | none | - |
| EVAL-03 | 3, 4 | "Reference information verified July 16, 2026; confirm current releases and availability before running" | Before a named benchmark is run, its current release and availability are confirmed; before LangSmith or AgentOps is adopted, its current plan limits and pricing are confirmed. The handout's reference figures date from July 16, 2026. | should | not applicable (ADR 0008): neither a named benchmark nor a hosted evaluation framework is the record | none | - |
| EVAL-04 | 3, 4 | "Benchmark code is open-source; model, judge, and infrastructure usage may still cost money." | PinchBench grades with automated checks plus an LLM judge and can incur model, judge and infrastructure cost; WebArena scores final state programmatically on four self-hosted Docker apps (WebArena-Verified on PyPI); AgentHarm has a public test split. Section 3 lists the URLs. | info | always | none | - |
| EVAL-05 | 3 | "OpenClaw-specific - the benchmark measures how models perform as the brain of an OpenClaw agent." | PinchBench is OpenClaw-specific: it scores a model as the brain of an OpenClaw agent. A PinchBench score appears as capstone evidence only when the capstone itself is an OpenClaw agent. | trap | not applicable (ADR 0008): no named benchmark is run | evaluation report | ER |
| EVAL-06 | 3, 6 | "Report the benchmark version with every result." | Every benchmark result in the evaluation report carries the benchmark version it was run on (for OSWorld: 1.0 or 2.0), stated next to the result. | must | not applicable (ADR 0008): no named benchmark is run | evaluation report | ER |
| EVAL-07 | 4, 6, 7, 11, 12 | "Quantitative metrics + benchmark or custom evaluation + adversarial testing results" | The evaluation uses a named benchmark (PinchBench, OSWorld, WebArena, AgentHarm) or a custom evaluation harness, and the report names the path; LangSmith or AgentOps traces are a third legitimate path that the page-11 rubric summary does not name. | must | always | evaluation report | ER |
| EVAL-08 | 4 | "The referenced free Developer tier includes 5,000 base traces/month, 14-day base retention, and one seat." | Evaluation frameworks, neither mandatory: LangSmith (free Developer tier 5,000 base traces/month, 14-day retention, one seat; framework-agnostic, native LangGraph integration); AgentOps (open-source MIT, hosted Basic plan 5,000 events or self-hosted at infrastructure cost; session replay; fits multi-framework capstones). | info | always | none | - |
| EVAL-09 | 4, 7 | "Build one if the benchmarks and frameworks above do not match your capstone" | A custom harness is legitimate only when the named benchmarks and frameworks do not fit the application; the report states why PinchBench, OSWorld, WebArena and AgentHarm do not fit and why LangSmith or AgentOps alone does not suffice. | trap | always (custom harness, ADR 0008) | evaluation report | ER |
| EVAL-10 | 4, 7 | "Use a task set you designed, grading criteria you defined, and results you measured." | The custom harness runs a task set designed by the student for this capstone; the task definitions are files in the submitted source and the report describes the set. | must | always (custom harness, ADR 0008) | source code | ER |
| EVAL-11 | 4, 7 | "define a task set, grading criteria, and measured results." | The custom harness scores each task against grading criteria defined by the student; the pass or scoring rule of every task is explicit in the harness code or task files and stated in the report. | must | always (custom harness, ADR 0008) | source code | ER |
| EVAL-12 | 4, 7 | "Use a task set you designed, grading criteria you defined, and results you measured." | Every result reported for the custom harness is measured by executing the harness against the running capstone; no harness result is projected or written by hand. | must | always (custom harness, ADR 0008) | evaluation report | ER |
| EVAL-13 | 6, 11, 12 | "Quantitative metrics on what your agent actually does." | Quantitative metrics are captured on what the agent actually does: each metric is a number computed from recorded runs of the capstone agent, not from a design description or an expected value. | must | always | evaluation report | ER |
| EVAL-14 | 6 | "Run PinchBench, OSWorld, WebArena, or AgentHarm against your capstone." | The benchmark is run against the capstone itself, so every reported score is produced by the submitted agent application, not by a bare model or a different agent. | must | not applicable (ADR 0008): no named benchmark is run | evaluation report | ER |
| EVAL-15 | 7 | "Benchmarks are noisy - a single run is a data point, not proof." | A single evaluation run is one data point, not proof: the report draws no conclusion from one run and marks any single-run figure as a single run. | trap | always | evaluation report | ER |
| EVAL-16 | 7 | "Multiple runs with variance reporting are stronger." | The evaluation is run more than once, and the report gives the number of runs and the variance (or standard deviation or range) of each headline figure across runs. | should | always | evaluation report | ER |
| EVAL-17 | 7 | "Use LangSmith or AgentOps traces of actual runs, with metrics you define" | Framework-based metrics are computed from LangSmith or AgentOps traces of actual runs of the capstone; no trace is synthetic, mocked or hand-written. | must | not applicable (ADR 0008): no hosted evaluation framework is the record | evaluation report | ER |
| EVAL-18 | 7 | "with metrics you define - task success rate, tool selection quality, cost per session, latency percentiles." | Each metric taken from the traces has a definition written by the student and stated in the report; the handout's examples are task success rate, tool selection quality, cost per session and latency percentiles. | must | not applicable (ADR 0008): no hosted evaluation framework is the record | evaluation report | ER |
| EVAL-19 | 7, 8, 12 | "The evaluation harness or metrics-collection implementation and its relevant source file(s)." | The README Capability-to-Code Map has an 'Evaluation Harness' row that names the harness or framework used, the source file(s) of the evaluation harness or metrics collection with line numbers, and the key class or function. | deliverable | always | README map | TI |
| EVAL-20 | 8 | "Metrics: success rate, latency, tokens per session" | The Notes / Scope cell of the Evaluation Harness row in the README map names the metrics the harness collects; the sample lists success rate, latency and tokens per session. | should | always | README map | TI |
| EVAL-21 | 12 | ""The agent works well" is not a metric." | A qualitative statement such as 'The agent works well' is not a metric: every performance claim in the evaluation report is expressed as a measured number. | trap | always | evaluation report | ER |
| EVAL-22 | 12 | "Reported metrics and results should be supported by evaluation code, traces, or other reproducible evidence." | Every metric and result in the report is supported by evaluation code, traces or other reproducible evidence shipped in the submission (harness code, raw result files, run logs); the report names the file behind each figure. | should | always | source code | ER |

## FAIL: Failure modes

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| FAIL-01 | 7, 9, 13 | "For each significant failure mode your evaluation surfaces, name the failure" | The evaluation report lists failure modes and names every significant failure mode that the evaluation surfaced. | deliverable | always | evaluation report | SE |
| FAIL-02 | 7 | "name the failure, what triggered it, and the mitigation implemented" | For each documented failure mode the evaluation report states what triggered it. | must | always | evaluation report | SE |
| FAIL-03 | 7, 9, 11, 13 | "the mitigation implemented (or the reason it was not implemented)" | For each documented failure mode the evaluation report states the mitigation implemented or, where none was implemented, the reason. | must | always | evaluation report | SE |
| FAIL-04 | 7, 13 | "TAs grading safety and alignment look for evidence - attack transcripts, benchmark logs, guardrail code - not claims about how safe the system is." | Safety is scored on built evidence: the submission contains attack transcripts, benchmark or evaluation-run logs, and guardrail code that a grader can open in the source and the evaluation report. | rubric | always | source code | SE |
| FAIL-05 | 7, 13 | "not claims about how safe the system is." | Statements about how safe the system is earn no credit by themselves: every safety statement in the report, slides and README points to a transcript, log or guardrail code location. | trap | always | evaluation report | SE |

## SRC: Deliverable 1: source, README and Capability-to-Code Map

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SRC-01 | 7 | "Complete source code. Repository (GitHub link) or ZIP upload." | The submission contains the complete source code of the capstone: every module, configuration file and evaluation script that the README, the map, the video and the report refer to is present in the repository or ZIP. | deliverable | always | source code | TI |
| SRC-02 | 7 | "Repository (GitHub link) or ZIP upload." | The source code is handed in on Brightspace in one of two forms: a link to a GitHub repository, or a ZIP file upload. | deliverable | always | upload | - |
| SRC-03 | 7 | "Include a README.md covering setup, run, and deployment." | The source deliverable contains a file named README.md. | deliverable | always | README | TI |
| SRC-04 | 7 | "Include a README.md covering setup, run, and deployment." | README.md covers setup: the steps that take a fresh copy of the source to an installed, configured application. | deliverable | always | README | TI |
| SRC-05 | 7 | "Include a README.md covering setup, run, and deployment." | README.md covers run: the commands that start the application and operate it. | deliverable | always | README | TI |
| SRC-06 | 7 | "Include a README.md covering setup, run, and deployment." | README.md covers deployment: how the application is deployed in its chosen topology, naming the deployment configuration files used. | deliverable | always | README | TI |
| SRC-07 | 7 | "External code adapted from tutorials, GitHub repositories, documentation, or Stack Overflow requires attribution per Section 7." | Every piece of external code adapted from tutorials, GitHub repositories, documentation or Stack Overflow carries a Section 7 attribution in the source; frameworks and libraries are attributed by their import statements only. | must | if external code is copied or adapted | source code | - |
| SRC-08 | 7, 8 | "The README must also contain a short Capability-to-Code Map identifying:" | README.md itself contains a section titled 'Capability-to-Code Map'. The map is part of README.md; a separate map file does not replace it and is not an extra deliverable. | deliverable | always | README map | TI |
| SRC-09 | 7, 8 | "A sample Capability-to-Code Map, in .md MarkDown format, is provided on Brightspace" | The map is short and is written as one Markdown table laid out like the instructor's .md sample. | should | always | README map | TI |
| SRC-10 | 7, 8, 12 | "Each of the three or more implemented advanced features and its relevant source file(s) or module(s)." | The map has one numbered 'Advanced Feature N' row for every claimed advanced feature (at least three), each giving the feature name, source file(s) with line range, key class or function, and a scope note. | deliverable | always | README map | TI |
| SRC-11 | 7, 8, 12 | "The source README identifies where each claimed feature, guardrail, evaluation mechanism, and deployment configuration is implemented." | The map has a numbered 'Guardrail N' row for every guardrail claimed, each giving the guardrail type, source file(s) with line range, the enforcing function, and a note stating how it is enforced in code. | deliverable | always | README map | TI |
| SRC-12 | 7, 8, 12 | "The evaluation harness or metrics-collection implementation and its relevant source file(s)." | The map has an 'Evaluation Harness' row naming the harness or framework used, its source file(s) with line range, the entry function, and a note listing the metrics collected. | deliverable | always | README map | TI |
| SRC-13 | 7, 8, 12 | "The deployment configuration, persistence mechanism, and relevant configuration files." | The map has a 'Deployment / Persistence' row naming the deployment target and durable store, listing the deployment configuration files and the persistence source file with line range, the persistence class, and the durability claim. | deliverable | always | README map | TI |
| SRC-14 | 7, 8 | "It allows TAs to inspect implementation evidence efficiently without executing every submission." | TAs use the map to inspect implementation evidence without running the submission. Sample cells that begin 'e.g.' are placeholders; the cell '3 Prompt Injection tests' has no 'e.g.'. | info | always | none | - |
| SRC-15 | 8 | "with the required fields as shown below" | The map table has the sample's five fields as columns: Category; Claimed Feature / Guardrail / Eval; Source File(s) & Line Numbers; Key Class / Function; Notes / Scope. Category and claimed-item cells are filled in every row. | must | always | README map | TI |
| SRC-16 | 8 | "Source File(s) & Line Numbers" | Every map row cites its source by repository path, and each source-code file cited carries a line range in the sample form 'path (Lstart-Lend)'; configuration and log files are cited by path. | deliverable | always | README map | TI |
| SRC-17 | 8 | "Key Class / Function" | Every map row names the key class or function that implements the claimed item, and that name exists in the cited source file. | deliverable | always | README map | TI |
| SRC-18 | 8 | "Notes / Scope" | Every map row has a Notes / Scope cell stating the scope or behaviour claimed for that row. | deliverable | always | README map | TI |
| SRC-19 | 8 | "Adversarial Evals \| 3 Prompt Injection tests \| evals/adversarial_logs.json \| run_eval_suite() \| Traces & mitigations documented" | The map has an 'Adversarial Evals' row naming the prompt-injection tests (at least 3), the adversarial run log file kept in the repository, the function that runs the attack suite, and a note that traces and mitigations are documented. | deliverable | always | README map | TI |
| SRC-20 | 8 | "src/memory/store.py (L45-L92)" | Every line range cited in the map matches the submitted revision: at the final commit each cited range contains the class or function named in the same row. | trap | always | README map | TI |

## VID: Deliverable 2: demo video

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| VID-01 | 1, 9, 11, 12 | "All three or more advanced features claimed for the capstone actually triggering." | The video shows every advanced feature claimed for the capstone (three or more) actually triggering in the running system, each one visible on screen. Scored under Technical Implementation and Presentation Clarity and Demo. | deliverable | always | demo video | TI |
| VID-02 | 6, 9, 11 | "No live application URL is required." | No live application URL is required. TAs neither open a live deployment endpoint nor send requests to the running application, so the video stands in for live access. | info | always | none | - |
| VID-03 | 8, 9 | "Upload the MP4 to Brightspace or provide an accessible hosted video link." | A demo video is submitted as Deliverable 2, either as the MP4 file uploaded to Brightspace or as a link to a hosted copy of the video. | deliverable | always | upload | PD |
| VID-04 | 8, 9, 12 | "Demo video (5-10 minutes MP4). Show:" | The video's running time is at least 5 minutes and at most 10 minutes; every demonstration is short enough for the whole video to stay inside that limit. | deliverable | always | demo video | PD |
| VID-05 | 8, 9, 12 | "Demo video (Deliverable 2): 5-10 minutes MP4" | The demo video is an MP4 file. | deliverable | always | demo video | PD |
| VID-06 | 8, 11, 12 | "The demo video shows the operating application end-to-end, including all claimed advanced features." | The video shows the operating application running end-to-end: a task carried from user input to final result on the real system. The same evidence is scored under Technical Implementation and Presentation Clarity and Demo. | deliverable | always | demo video | TI |
| VID-07 | 9, 12 | "all three or more claimed advanced features triggering" | No advanced feature is claimed in the README map, slides or report unless the video shows it triggering; a claimed feature absent from the video breaks the 'all claimed features' clause. | trap | always | demo video | TI |
| VID-08 | 9, 12 | "At least one implemented guardrail engaging, during normal use or an adversarial test." | The video shows at least one implemented guardrail engaging on the running system, either during normal use or during an adversarial test. | deliverable | always | demo video | PD |
| VID-09 | 9 | "The video must demonstrate actual system behavior, not merely describe capabilities in slides." | The video demonstrates actual system behaviour by showing the running system; capabilities are not merely described with slides. | must | always | demo video | PD |
| VID-10 | 9 | "provide an accessible hosted video link" | A hosted video link is accessible: it opens and plays for the graders without an access request. | must | if the video is delivered as a hosted link | upload | PD |
| VID-11 | 11, 12 | "Both artifacts communicate to a technical audience." | The demo video communicates to a technical audience: its narration and captions explain the mechanism behind each behaviour shown. | rubric | always | demo video | PD |
| VID-12 | 12 | "Direct register - no marketing prose" | The video narration and captions are in a direct register and contain no marketing prose. | rubric | always | demo video | PD |
| VID-13 | 12 | "no "we leveraged," no "we utilized."" | The phrases 'we leveraged' and 'we utilized' appear nowhere in the video narration or captions. | must_not | always | demo video | PD |

## PRES: Deliverable 3: technical presentation

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| PRES-01 | 8 | "Slide decks containing fewer than 10 slides covering all 5 mandatory topics are capped at 50% for Presentation Clarity (7.5/15 max)." | Trigger: the slide deck contains fewer than 10 slides covering all 5 mandatory topics. Loss: Presentation Clarity is capped at 50% (7.5 of 15 maximum). | hard_cap | always | slides | CAP |
| PRES-02 | 8, 9, 12 | "Technical presentation (Deliverable 3): 10+ slides covering the five named topics." | The deck covers every one of the five named topics, each on at least one slide. A deck of 10 or more slides that leaves out a topic still falls under the 50% cap wording. | deliverable | always | slides | PD |
| PRES-03 | 8 | "fewer than 10 slides covering all 5 mandatory topics" | The count of 10 is met by slides that each carry one of the five mandatory topics; title, agenda and closing slides are not counted toward the 10. | trap | always | slides | PD |
| PRES-04 | 9, 12 | "Technical presentation (10+ slides). Cover five topics:" | A technical presentation slide deck is submitted as Deliverable 3 and contains at least 10 slides. | deliverable | always | slides | PD |
| PRES-05 | 9 | "Architecture and design decisions." | The slides cover the architecture and the design decisions: the components, how they connect, and the decisions taken. | deliverable | always | slides | PD |
| PRES-06 | 9 | "Agent capabilities and limitations (what works, what does not)." | The slides cover the agent's capabilities and its limitations, stating both what works and what does not work. | deliverable | always | slides | PD |
| PRES-07 | 9 | "Safety considerations and guardrails." | The slides cover the safety considerations and the guardrails implemented. | deliverable | always | slides | PD |
| PRES-08 | 9 | "Evaluation results and metrics." | The slides present the evaluation results and the metrics. | deliverable | always | slides | PD |
| PRES-09 | 9 | "Future improvements." | The slides cover future improvements. | deliverable | always | slides | PD |
| PRES-10 | 9, 11 | "Slide count is a floor, not a target." | Presentation Clarity and Demo carries 15% and is scored on how well the slides and the video tell the system's story. Ten slides is a floor; slides beyond the floor earn no credit by count. | info | always | none | PD |
| PRES-11 | 9, 12 | "Spec-level treatment of each topic." | Each of the five topics is treated at specification level on the slides: named components, interfaces, mechanisms and measured numbers, not a general overview. | rubric | always | slides | PD |
| PRES-12 | 11, 12 | "Both artifacts communicate to a technical audience." | The slide deck communicates to a technical audience: it uses precise technical terms and explains mechanisms. | rubric | always | slides | PD |
| PRES-13 | 12 | "TAs judge whether a technically literate reader could reconstruct the architecture from the slides." | The slides by themselves give a technically literate reader enough to reconstruct the architecture: the components, the data and control flow between them, the storage and the deployment topology. | rubric | always | slides | PD |
| PRES-14 | 12 | "Direct register - no marketing prose" | Slide text and speaker notes are written in a direct register and contain no marketing prose. | rubric | always | slides | PD |
| PRES-15 | 12 | "no "we leveraged," no "we utilized."" | The phrases 'we leveraged' and 'we utilized' appear nowhere in the slide text or speaker notes. | must_not | always | slides | PD |

## REP: Deliverable 4: evaluation report

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| REP-01 | 6, 9, 12 | "Benchmark scores or custom evaluation results, with sample size and date." | The evaluation report (Deliverable 4) presents the evaluation results as numbers: the benchmark scores or the custom evaluation results. | deliverable | always | evaluation report | ER |
| REP-02 | 6, 9 | "Benchmark scores or custom evaluation results, with sample size and date." | Every result in the evaluation report states its sample size: the number of tasks, sessions or runs the figure is computed from. | deliverable | always | evaluation report | ER |
| REP-03 | 6, 7, 9 | "Benchmark scores or custom evaluation results, with sample size and date." | Every result in the evaluation report states the date on which that evaluation was run. | deliverable | always | evaluation report | ER |
| REP-04 | 9 | "Written document (PDF or Markdown)." | The evaluation report is a standalone written document, delivered as a PDF file or a Markdown file. | deliverable | always | upload | ER |
| REP-05 | 9 | "Cost analysis - LLM tokens consumed per session and deployment cost per week, with reasonable estimates where exact billing is unavailable." | The evaluation report contains a cost analysis that gives the LLM tokens consumed per session as a number; the report states what one session is. | deliverable | always | evaluation report | ER |
| REP-06 | 9 | "deployment cost per week, with reasonable estimates where exact billing is unavailable." | The cost analysis in the evaluation report gives the deployment cost per week as a money amount for the deployment topology actually used. | deliverable | always | evaluation report | ER |
| REP-07 | 9 | "with reasonable estimates where exact billing is unavailable." | Where exact billing is unavailable, the cost analysis still gives the figure as a reasonable estimate, labelled as an estimate, with the unit prices and usage quantities it is computed from. | deliverable | if exact billing is unavailable | evaluation report | ER |
| REP-08 | 12 | "Evaluation report (Deliverable 4) contains numbers, methodology, and interpretation." | The evaluation report describes the methodology behind the reported numbers: what was run, on which tasks or benchmark, how each task was graded, how each metric is defined, and how many runs were made. | rubric | always | evaluation report | ER |
| REP-09 | 12 | "Evaluation report (Deliverable 4) contains numbers, methodology, and interpretation." | The evaluation report interprets the results: it states what the numbers show about what the agent does well and where it fails, not only the figures. | rubric | always | evaluation report | ER |

## LOG: Deliverable 5: process log

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LOG-01 | 8, 9, 10 | "Individual process log required from each team member. Not one shared process log." | Each team member submits their own PROCESS_LOG.md, written by that member; the team does not submit one shared log. | must | not applicable (ADR 0013): team only | PROCESS_LOG.md | - |
| LOG-02 | 8, 9, 10 | "PROCESS_LOG.md (200-300 words) is individual." | Each student's PROCESS_LOG.md is at least 200 and at most 300 words long; in a team the limit applies to every member's own log. | must | always | PROCESS_LOG.md | - |
| LOG-03 | 8, 9 | "A missing log incurs a mandatory 10-percentage-point deduction from that student's Assignment 4 (Capstone) score." | Trigger: a student's process log is missing. Loss: a mandatory 10-percentage-point deduction from that student's Assignment 4 (Capstone) score. | hard_cap | always | PROCESS_LOG.md | CAP |
| LOG-04 | 8, 9 | "Process log (PROCESS_LOG.md). Per Academic Integrity template." | A process log in a file named exactly PROCESS_LOG.md is submitted as Deliverable 5. | deliverable | always | PROCESS_LOG.md | - |
| LOG-05 | 9 | "Per Academic Integrity template." | PROCESS_LOG.md follows the course Academic Integrity template, which the handout names but does not reproduce: the template's headings are present and the file sits at the root of the submission. | must | always | PROCESS_LOG.md | - |
| LOG-06 | 9 | "200-300 words per team member covering AI tools used, development narrative, AI-generated code attribution, verification narrative, and what you learned." | The log names the AI tools used during development. | deliverable | always | PROCESS_LOG.md | - |
| LOG-07 | 9 | "200-300 words per team member covering AI tools used, development narrative, AI-generated code attribution, verification narrative, and what you learned." | The log contains a development narrative: how the capstone was built. | deliverable | always | PROCESS_LOG.md | - |
| LOG-08 | 9, 10 | "LLM outputs do not require source attribution, but their use must be disclosed in the process log." | The log attributes AI-generated code: it discloses that LLM output was used and which parts of the code it produced. | deliverable | always | PROCESS_LOG.md | - |
| LOG-09 | 9 | "200-300 words per team member covering AI tools used, development narrative, AI-generated code attribution, verification narrative, and what you learned." | The log contains a verification narrative: how the student checked that the code and the reported results are correct. | deliverable | always | PROCESS_LOG.md | - |
| LOG-10 | 9 | "200-300 words per team member covering AI tools used, development narrative, AI-generated code attribution, verification narrative, and what you learned." | The log states what the student learned. | deliverable | always | PROCESS_LOG.md | - |
| LOG-11 | 10 | "Each member writes their own 200-300-word log covering their contribution." | In a team, each member's log covers that member's own contribution to the capstone. | must | not applicable (ADR 0013): team only | PROCESS_LOG.md | - |

## SUB: Submission mechanics

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SUB-01 | 1, 10 | "Team size cap: up to two students." | A team has at most two students; a solo submission is equally valid. | must | not applicable (ADR 0013): team only | upload | - |
| SUB-02 | 1, 9, 10, 12 | "The same rubric and minimum requirement of three advanced features apply to every submission." | The same rubric, criteria, weights and three-feature minimum apply to solo and team submissions. The four-item team adaptation in Section 7 applies only when a team is formed. | info | always | none | - |
| SUB-03 | 7 | "Five deliverable types via Brightspace by the due date (see Brightspace calendar)." | The Brightspace submission contains all five deliverable types: complete source code, demo video, technical presentation, evaluation report and process log. | deliverable | always | upload | - |
| SUB-04 | 7 | "by the due date (see Brightspace calendar)" | All deliverables are submitted on or before the due date shown in the Brightspace calendar; the handout prints no date. | must | always | upload | - |
| SUB-05 | 8, 9, 10 | "Team submission includes four shared deliverables: single code repository or ZIP, single demo video, single technical presentation, and single evaluation report" | A team submits exactly one shared copy of each of Deliverables 1-4: one source repository or ZIP, one demo video, one technical presentation and one evaluation report. | deliverable | not applicable (ADR 0013): team only | upload | - |
| SUB-06 | 8, 9, 10 | "Individual process log required from each team member. Not one shared process log." | Every team member submits their own individual PROCESS_LOG.md; the team never submits one shared process log. Individual accountability rests on these logs. | must | not applicable (ADR 0013): team only | PROCESS_LOG.md | - |
| SUB-07 | 10 | "Each member writes their own 200-300-word log covering their contribution." | Each team member's process log is written by that member, is 200-300 words long and covers that member's own contribution. | must | not applicable (ADR 0013): team only | PROCESS_LOG.md | - |

## INT: Academic integrity

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| INT-01 | 3, 7, 10 | "These do not require attribution beyond standard import statements." | Using the named frameworks, libraries, MCP server implementations, Google Cloud deployment tooling, OpenClaw / NanoClaw / Hermes and similar course-canonical tools is expected; they need no attribution beyond standard import statements. | info | always | source code | - |
| INT-02 | 7, 10 | "Attribution format: # Adapted from <source URL> - <one-line rationale>." | Every piece of code copied or adapted from an external source (tutorial, GitHub repository, documentation, Stack Overflow) carries a code comment at the point of use in the form '# Adapted from <source URL> - <one-line rationale>'. | must | if external code is copied or adapted | source code | - |
| INT-03 | 9, 10 | "Violations are reported to the USC Office of Academic Integrity." | The assignment is subject to USC academic integrity policies. Violations are reported to the USC Office of Academic Integrity; consequences range from assignment failure to course failure to expulsion. | info | always | none | - |
| INT-04 | 10 | "No sharing of source code between students or teams." | No source code is shared with, or received from, another student or team. If the source is submitted as a GitHub link, the repository is not publicly readable. | must_not | always | source code | - |
| INT-05 | 10 | "Cross-team code sharing beyond framework boilerplate triggers automatic integrity review." | Trigger: code shared across teams beyond framework boilerplate. Consequence: automatic integrity review. Apart from framework boilerplate, no code in the submission is common to another student's or team's submission. | trap | always | source code | - |
| INT-06 | 10 | "Using LLMs to substitute for your own understanding of the material is not." | LLMs may help write, debug and refactor code (allowed and expected) but do not substitute for the student's own understanding: the student can explain every submitted component, and the process log's verification narrative reflects that. | must_not | always | PROCESS_LOG.md | - |
| INT-07 | 10 | "must be attributed in code comments AND in your process log" | Every external source whose code was copied or adapted is also attributed in the process log (PROCESS_LOG.md), consistent with the attribution comments in the code. | must | if external code is copied or adapted | PROCESS_LOG.md | - |
| INT-08 | 10 | "LLM outputs do not require source attribution, but their use must be disclosed in the process log." | The process log discloses the use of LLMs in producing the submission. LLM-generated output needs no '# Adapted from' source-attribution comment. | must | always | PROCESS_LOG.md | - |

## GRD: How the teaching assistants grade

| ID | Page | Clause | Requirement | Kind | Applies | Surface | Rubric |
| --- | --- | --- | --- | --- | --- | --- | --- |
| GRD-01 | 6, 13 | "All four deployment paths are evaluated through the submitted demo video, supported by source-code inspection." | Whether the application runs locally or on Google Cloud, on any deployment path, its operation is demonstrated in the submitted demo video, which is the runtime evidence TAs grade. | rubric | always | demo video | TI |
| GRD-02 | 6, 11, 13 | "Source-code inspection verifies the implementation and deployment design; the video provides evidence that the application runs." | The implementation and the deployment design are verifiable by reading the submitted source code and configuration files alone, and the source corroborates each behaviour demonstrated in the video. | rubric | always | source code | TI |
| GRD-03 | 6, 9, 11, 13 | "TAs will not access a live deployment endpoint or issue requests to your running application." | No claimed behaviour depends on a grader reaching a live endpoint or installing and running the code: TAs will not access a live deployment or send requests, and are not required to install, execute or deploy. No live application URL is required. | trap | always | upload | TI |
| GRD-04 | 7, 11 | "the following rubric Hard Caps (50% maximum score) are strictly enforced" | Rubric weights: Technical Implementation 40%, Originality and Design 20%, Evaluation and Results 15%, Presentation Clarity and Demo 15%, Safety, Ethics, or Alignment 10%; total 100%. The Section 6 hard caps (50% maximum score) are strictly enforced. | info | always | none | - |
| GRD-05 | 11 | "Evaluation and Results measures what the system does, quantitatively." | Evaluation and Results is scored on quantitative measurement of what the system does, on its own grading surface, the evaluation report. It is not the same criterion as Presentation Clarity and Demo; slides and video do not substitute for measured results. | rubric | always | evaluation report | ER |
| GRD-06 | 11 | "Presentation Clarity and Demo measures how well the system's story is told." | Presentation Clarity and Demo is scored on how well the slides and the demo video tell the system's story: equal weight to Evaluation and Results, different substance, distinct grading surfaces. Measured results do not substitute for it. | rubric | always | slides | PD |
| GRD-07 | 12 | "they do not receive an automatic zero for the entire criterion" | A submission with fewer than three working advanced features receives partial Technical Implementation credit for verified work, not an automatic zero for the whole criterion. It restates FEAT-09, which carries the obligation and its checks; informational here. | info | always | none | TI |
| GRD-08 | 13 | "A missing or incomplete video affects grading evidence, but does not automatically invalidate source-code work that can be independently verified." | A missing or incomplete demo video removes the runtime evidence for everything it fails to show; only source-code work that can be independently verified is not automatically invalidated. | trap | always | demo video | TI |
