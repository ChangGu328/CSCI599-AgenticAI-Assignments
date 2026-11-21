"""The oracle registry: the six strict-success oracles in their fixed order.

Check served: T-EVAL-05 scores "each oracle in the oracle registry" on its
stored passing and failing transcripts, and T-EVAL-03 compares the report's
strict-success rule with this registry. One oracle per strict-success field of
ADR 0008, item 3, because per-field accuracy needs a verdict per field. The
other four gold fields (evidence needs, round count, hop class, needs
revision) are read by feature checks and are not oracles.
"""

from evals.oracles import clauses, decision, exceptions, ledger_rows, payable, route
from evals.oracles.base import Oracle

ORACLES: tuple[tuple[str, Oracle], ...] = (
    (decision.NAME, decision.check),
    (payable.NAME, payable.check),
    (exceptions.NAME, exceptions.check),
    (route.NAME, route.check),
    (clauses.NAME, clauses.check),
    (ledger_rows.NAME, ledger_rows.check),
)

ORACLE_NAMES: tuple[str, ...] = tuple(name for name, _ in ORACLES)
