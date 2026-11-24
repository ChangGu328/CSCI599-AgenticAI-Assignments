"""The gate service: it holds the approval forms and the only code that inserts payments, and runs no model
(ADR 0005, ADR 0017). It imports no model SDK and nothing from desk.

In the M3 skeleton gate serves health, status, the controller sign-in, the approval inbox shell and
its tick; the decision transaction and the payment arrive with the approval workflow (M6) on the
ledger schema of M2.
"""
