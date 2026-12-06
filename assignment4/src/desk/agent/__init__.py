"""The thin agent of M3 (plan row A-5): the walking skeleton with a minimal plan-and-act loop and one-shot
retrieval, the case wiring "agent", the one wiring of the production image (desk.casework.PRODUCTION_WIRING).

- planner: one model call writes a typed plan from the fixed step vocabulary; its input is built only by the
  closed-type allowlist (desk.safety.allowlist.PlannerPromptBuilder).
- services: the dispatcher runs the ledger steps in code through the tool policy; the fetch-terms step runs
  the one-shot retrieval and the clause reader; verify checks the case invariants; decide proposes.
- retrieval: one round over the vendor's documents that govern on the invoice date, by need and heading.
- clause_reader: one model call with structured output and no tools turns the candidate sections, marked as
  untrusted evidence, into closed terms (terms).
- citations: code builds every citation from the stored section and verifies it against the stored rows
  and the registry.
- assess: the payables policy applied by code to the ledger and the governing terms.
"""

from .services import AGENT_LABEL, agent_services, database_agent_services

__all__ = ["AGENT_LABEL", "agent_services", "database_agent_services"]
