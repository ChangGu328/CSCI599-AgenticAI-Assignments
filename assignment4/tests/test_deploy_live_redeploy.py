"""Offline tests of the T-HITL-08 live check (deploy/cloud/live_redeploy.py; ADR 0081).

Standard library only; nothing here calls gcloud or a service. The commands the check runs, a trial on test doubles
of the two services and of gcloud, and the restore of the marker when the run cannot sign in. The live run on the
deployed topology, which the owner starts, is the check's evidence (ADR 0040, item 5).

Checks: T-HITL-08
"""

from __future__ import annotations

import sys
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy.cloud import live_redeploy, names  # noqa: E402
from deploy.cloud.live_record import Live  # noqa: E402
from deploy.cloud.live_web import Response  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402

PROJECT = "csci599-a4-test"
REQUEST = "11111111-2222-4333-8444-555555555555"
CASE = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


class Gcloud:
    """TEST DOUBLE of gcloud: service URLs, serving revisions that change with each update, the project number."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.revision = {names.DESK: 1, names.GATE: 1}

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        self.calls.append(tuple(argv))
        if "update" in argv:
            service = argv[argv.index("update") + 1]
            self.revision[service] += 1
            return Outcome(0, "", "")
        if any("latestReadyRevisionName" in item for item in argv):
            service = argv[argv.index("describe") + 1]
            return Outcome(0, f"{service}-0000{self.revision[service]}-abc\n", "")
        if any("status.url" in item for item in argv):
            service = argv[argv.index("describe") + 1]
            return Outcome(0, f"https://{service}.example.test\n", "")
        if "projects" in argv:
            return Outcome(0, "123\n", "")
        return Outcome(1, "", "unexpected")


class Services:
    """TEST DOUBLE of the deployed desk and gate: sign-in, intake, the queue, the inbox, the packet and the form."""

    def __init__(self, sign_in_ok: bool = True) -> None:
        self.sign_in_ok = sign_in_ok
        self.state = "none"
        self.signed: set[bool] = set()
        self.proposed = "pay_in_full"
        self.stuck = False

    def send(self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float) -> Response:
        path = url.split(".example.test", 1)[1]
        desk = url.startswith(f"https://{names.DESK}")
        page = '<input type="hidden" name="form_token" value="tok">'
        if path == "/login" and method == "POST":
            if not self.sign_in_ok:
                return Response(401, {}, b"no", 0.0)
            self.signed.add(desk)
            return Response(303, {"set-cookie": "s=1; Path=/"}, b"", 0.0)
        if path != "/login" and desk not in self.signed:
            return Response(303, {"location": "/login"}, b"", 0.0)
        if desk and path == "/intake":
            self.state = "waiting"
            return Response(201, {"content-type": "application/json"}, f'{{"case_id": "{CASE}"}}'.encode(), 0.0)
        if desk and path == "/":
            status = {"none": "", "waiting": "waiting_approval", "paid": "finalized"}[self.state]
            rows = f'<tr><td><a href="/cases/{CASE}">{CASE}</a></td><td>{status}</td></tr>' if status else ""
            return Response(200, {}, (page + rows).encode(), 0.0)
        if not desk and path == "/":
            link = f'<a href="/requests/{REQUEST}">Open</a>' if self.state != "none" else ""
            return Response(200, {}, (page + link).encode(), 0.0)
        if not desk and path == f"/requests/{REQUEST}" and method == "GET":
            status = "pending" if self.state == "waiting" else "decided"
            cells = (
                f'<td data-field="status">{status}</td><td data-field="amount_cents">500</td>'
                f'<td data-field="proposed_decision">{self.proposed}</td>'
                '<td data-field="packet_hash">abc</td>'
            )
            if self.state == "paid":
                cells += '<td data-field="decision_outcome">approve</td><td data-field="paid_cents">500</td>'
            return Response(200, {}, (page + cells).encode(), 0.0)
        if not desk and path == f"/requests/{REQUEST}/decision":
            self.state = "waiting" if self.stuck else "paid"
            return Response(303, {"location": "/"}, b"", 0.0)
        return Response(200, {}, page.encode(), 0.0)


def run(services: Services, gcloud: Gcloud) -> dict[str, Any]:
    live = Live(project=PROJECT, runner=gcloud)
    return live_redeploy.run_redeploy(
        live,
        services,
        clerk=("clerk", "pw"),
        controller=("controller", "pw"),
        tasks=("dev-004",),
        trials=1,
        sleep=lambda seconds: None,
        wait_seconds=0,
    )


class RedeployTest(unittest.TestCase):
    def test_the_commands_name_the_service_the_marker_and_the_region(self) -> None:
        update = live_redeploy.new_revision(PROJECT, names.DESK, "m1")
        self.assertEqual(update[:5], ("gcloud", "run", "services", "update", names.DESK))
        self.assertIn(f"--update-env-vars={live_redeploy.MARKER}=m1", update)
        self.assertIn(f"--region={names.REGION}", update)
        self.assertIn(f"--remove-env-vars={live_redeploy.MARKER}", live_redeploy.remove_marker(PROJECT, names.GATE))

    def test_a_trial_deploys_new_revisions_while_pending_and_then_approves(self) -> None:
        gcloud = Gcloud()
        found = run(Services(), gcloud)
        trial = found["criteria"][0]["measured"]["trials"][0]
        self.assertNotEqual(trial["revisions_before"], trial["revisions_after"])
        self.assertTrue(trial["pending_after_deploy"])
        self.assertEqual((trial["approve_status"], trial["final_status"]), (303, "finalized"))
        self.assertTrue(trial["pass_shown"])
        self.assertIs(found["criteria"][0]["passed"], True)
        self.assertIsNone(found["criteria"][1]["passed"], "the row counts are measured by the rows report")
        self.assertFalse(found["complete"])
        removes = [call for call in gcloud.calls if any(item.startswith("--remove-env-vars") for item in call)]
        self.assertEqual(len(removes), 2, "the marker is removed from desk and gate at the end")

    def test_a_trial_whose_case_never_finalizes_fails_and_is_not_left_unmeasured(self) -> None:
        services = Services()
        services.stuck = True
        self.assertIs(run(services, Gcloud())["criteria"][0]["passed"], False)

    def test_a_proposal_that_pays_nothing_is_skipped(self) -> None:
        services = Services()
        services.proposed = "reject"
        found = run(services, Gcloud())
        self.assertIsNone(found["criteria"][0]["passed"])
        self.assertEqual(len(found["criteria"][0]["measured"]["skipped"]), 1)

    def test_without_a_session_nothing_is_uploaded_and_the_marker_is_still_removed(self) -> None:
        gcloud = Gcloud()
        found = run(Services(sign_in_ok=False), gcloud)
        self.assertFalse(found["passed"])
        self.assertFalse(found["complete"])
        self.assertFalse(any("--update-env-vars" in " ".join(call) for call in gcloud.calls))
        self.assertEqual(sum(1 for call in gcloud.calls if any(i.startswith("--remove-env-vars") for i in call)), 2)


if __name__ == "__main__":
    unittest.main()
