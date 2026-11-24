"""Multi-step planning with self-correction (M4): draft, dispatch, check, replan, verify and decide.

In the M3 skeleton these nodes call the stub planner, dispatcher, verifier and decision maker of
desk.ports; the routing between them is already the plan's (plan Section 4.1): decide is reached
only through verify, and replan runs only on a recorded mismatch or a failed verification.
"""
