# ADR 0003: Application: an Accounts-Payable Exception Desk (Working Name Countersign)

- Captured at (UTC): 2026-11-19T07:59:11Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: proposed; awaits the owner. This is the agent's recommendation from a
  scored comparison of twelve candidates. The application is the owner's choice,
  made after the due date is known (ADR 0011).
- Milestone: M0 (decision); it shapes every later milestone.
- Source: [start request](../prompts/2026-11-19T070919Z-start-a4-read-handout-plan-first.md);
  panel record `planning/evidence/m0-concept-panel-20261119.json`.

## Context

The handout leaves the application to the student and scores the choice twice:
Technical Implementation (40) asks for at least three advanced features that
work end to end, and Originality and Design (20) asks why this topology fits
this problem, caps a continuation of the Assignment 3 personal assistant at
half, and rejects a tutorial-follow.

Five agents proposed two concepts each from different starting points (rubric,
demo, evaluation and safety, originality, feasibility), and the coordinating
agent added two. Four judges with different lenses (a literal grader, a staff
engineer, an evaluation and safety examiner, an originality examiner) scored
all twelve on the five rubric criteria and on feasibility. The scores are in the
panel record.

The panel is model-generated and orders options only: proposers and judges are
model agents, and a score does not predict a grade. The feasibility scores
assumed a window of about 17 to 20 days that nobody has confirmed.

## Decision

Proposed application: an accounts-payable exception desk.

- The problem: a company clears most supplier invoices by an automatic match of
  purchase order, goods receipt and invoice. The rest are exceptions (a price
  that differs from the contract, a quantity that differs from the receipt, a
  duplicate, an amended price schedule, changed bank details). Each exception
  is a small investigation that ends in a decision to pay in full, pay in part,
  hold or reject, signed off by a financial controller.
- The users: a clerk who works the queue, a controller who approves payments on
  a web form, and an auditor who reads the evidence trail.
- The agent investigates one case at a time: it plans the investigation, checks
  every step against the ledger in code, revises the plan when the check fails,
  retrieves the governing contract clauses over several rounds with verified
  citations, settles discrepancies with the vendor's own agent over A2A (the
  gated fifth feature, ADR 0004), remembers what was settled, and can never
  pay: only a separate service that runs no model can insert a payment, after
  a controller's click.
- All data is synthetic and generated from seeds, so every case has a known
  correct decision, amount and ledger state.

Why this problem fits the rubric (the reasons the slides must carry):

1. Every claimed feature is forced by the problem. Investigations differ per
   case and the evidence changes while a case waits, so a fixed chain cannot do
   it. Contracts are amended, so the governing term is found by following
   references over several retrieval rounds. Money needs a human decision.
   Disputes wait for days, so state must be durable. A vendor is another
   organization with its own agent, so the honest interface is a wire protocol.
2. The threat model is the job itself. Invoice fraud arrives through the text
   the agent must read. The guardrail is therefore an architectural boundary:
   the process that reads untrusted text holds no way to move money.
3. Task success and attack success are both ledger states that code can check,
   which gives an evaluation with exact ground truth.

Changed after scoring. The scores were not rerun for the changed design:

- the reference-data MCP server is cut;
- three vendor personas instead of five;
- no signed Agent Cards;
- polling instead of streaming on the A2A link;
- attack round 1 is spread over the feature milestones;
- the scored concept called a paid Gemini model first, and ADR 0006 measures
  the free route first;
- the scored concept assumed USD 50 to 80 of model spend, and the suggested cap
  is now USD 45.

## Alternatives

All twelve candidates of the panel record. Scores are the mean over the four
judges of the weighted rubric score (out of 100) and of feasibility (out of 10).

| ID | Candidate | Rubric | Feasibility | Note |
| --- | --- | --- | --- | --- |
| C09 | Accounts-payable exception desk with adversarial vendors (this proposal) | 83.1 | 5.9 | Per-judge facts below |
| C07 | Cross-company lot traceback over A2A | 81.1 | 4.4 | Most original; heaviest build; no fallback if the protocol spike fails |
| C01 | On-call incident commander for a federated fleet | 80.2 | 5.0 | Best demo script; too many services for one person |
| C05 | Accounts-payable exception desk, second variant | 78.5 | 4.9 | The same problem with five services and two Firestore databases; every judge names its infrastructure risk |
| C06 | On-call incident responder with a privilege-separated change agent | 77.7 | 3.5 | Cleanest privilege argument; its own estimate is 20 days |
| C03 | On-call incident responder over a seeded fault testbed | 77.4 | 8.2 | Safest build; four features, two services; weaker originality: a self-written simulator and a graph close to framework tutorials |
| C04 | Card dispute desk across an A2A boundary | 74.5 | 5.4 | Sound; close to a public A2A sample |
| C08 | Browser-verified accessibility repair agent | 74.3 | 3.8 | Browser automation is fragile and token-heavy |
| C02 | Browser operator for a legacy returns console | 72.7 | 4.8 | Four features, three of them on one browser harness; no spare |
| C11 | Change-controlled incident responder for a service fleet | 71.5 | 6.2 | A one-page sketch; it does not say what makes its operator an agent |
| C10 | Local-first privacy request desk with hybrid routing | 70.2 | 4.9 | All four judges rate the continuation-cap risk high |
| C12 | Data-quality incident agent on a SQL warehouse | 66.8 | 6.8 | An outline; close to the Assignment 2 SQL tool and a stock tutorial |

By weighted score this proposal is first for three judges (grader 85.8,
evaluation and safety 82.5, originality 85.0) and second for the engineer
(79.0, behind the incident responder C03 at 82.0). As named winner it is the
pick of two judges; the originality judge named the lot traceback (C07) and the
engineer named the incident responder (C03).

The two realistic alternatives for the owner are the incident responder (less
risk to the schedule, more risk to the 20 originality points) and the lot
traceback (the reverse). The incident responder is also the fallback
application: if fewer than about 17 working days remain when the due time is
known, the agent recommends it and the owner decides (plan Section 11.4).

## Consequences

- Grading risk: (a) Invoice automation is a common enterprise demo, and a buyer
  agent that talks to vendor agents sits near a public A2A sample. The slides
  must argue the security architecture and the evaluation, and a decision
  record must name the neighbouring samples and tutorials and state the
  structural differences. (b) Strong code verifiers can make the agent look
  like a rules engine. A rules-only baseline written to win is measured and
  reported. At the thin-slice gate in M3 the exception classes are redesigned
  if that baseline reaches 50 percent, or the thin agent stays under 70
  percent, on the classes that need language (plan Section 13, A-5). (c) Five
  features in one ten-minute video is tight. A paper storyboard is timed with
  narration at the design gate, each beat is rehearsed in M10, and the claim
  list shrinks then if the rehearsal does not fit (ADR 0004).
- Technical risk: scope. Three services, a data generator, a document corpus,
  an evaluation harness, two attack rounds and five deliverables for one
  person, in a window that is not known yet. The plan builds the generator, the
  gold labels and the oracles first, then the harness and the meters with the
  walking skeleton, cuts the optional parts before starting, and puts a cut
  order to the owner (ADR 0004).
- The application is not a personal assistant, shares no platform, channel or
  code with Assignment 3, and does not claim hybrid routing, which was that
  assignment's headline.
