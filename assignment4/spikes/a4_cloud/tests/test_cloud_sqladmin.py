"""The migration role's login goes to the Cloud SQL Admin API in a request body, never as an argument."""

from __future__ import annotations

import io
import json
import unittest

import httpx
from cloudspike.sqladmin import SetDatabaseLogin
from cloudspike.steps import Context, StepError

from .fakes import PROJECT, FakeRunner, ok, starts

PASSWORD = "value-held-in-memory-for-tests"


class Api:
    """A fake Cloud SQL Admin API that records the requests it receives."""

    def __init__(self, users: list[str], insert_status: int = 200, operation_error: bool = False) -> None:
        self.users = users
        self.insert_status = insert_status
        self.operation_error = operation_error
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "GET" and request.url.path.endswith("/users"):
            return httpx.Response(200, json={"items": [{"name": name} for name in self.users]})
        if request.method in ("POST", "PUT"):
            if self.insert_status != 200:
                return httpx.Response(self.insert_status, json={"error": {"message": "the instance is not running"}})
            return httpx.Response(200, json={"name": "op-7", "status": "RUNNING"})
        done: dict[str, object] = {"name": "op-7", "status": "DONE"}
        if self.operation_error:
            done["error"] = {"errors": [{"code": "ERROR", "message": "user rejected"}]}
        return httpx.Response(200, json=done)


def run_step(api: Api) -> tuple[Context, io.StringIO, list[float]]:
    runner = FakeRunner().when(starts("gcloud", "auth", "print-access-token"), ok("fake-access-for-tests\n"))
    out = io.StringIO()
    sleeps: list[float] = []
    ctx = Context(runner=runner, out=out, live=True, sleep=sleeps.append)
    ctx.http_factory = lambda: httpx.Client(transport=httpx.MockTransport(api))
    ctx.secrets["migrate"] = PASSWORD
    SetDatabaseLogin("Set the login", PROJECT, "migrate", secret_key="migrate").apply(ctx)
    return ctx, out, sleeps


class SetDatabaseLoginTests(unittest.TestCase):
    def test_creates_the_user_when_absent_and_waits_for_the_operation(self) -> None:
        api = Api(users=["postgres"])
        ctx, out, sleeps = run_step(api)
        insert = next(request for request in api.requests if request.method == "POST")
        self.assertEqual(json.loads(insert.content), {"name": "migrate", "password": PASSWORD})
        self.assertEqual(insert.headers["Authorization"], "Bearer fake-access-for-tests")
        self.assertIn(f"/projects/{PROJECT}/instances/csci599-a4-spike-sql/users", insert.url.path)
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(ctx.journal[-1]["status"], "user created")
        self.assertNotIn(PASSWORD, out.getvalue())

    def test_sets_the_password_when_the_user_exists(self) -> None:
        api = Api(users=["postgres", "migrate"])
        ctx, _, _ = run_step(api)
        update = next(request for request in api.requests if request.method == "PUT")
        self.assertEqual(update.url.params["name"], "migrate")
        self.assertEqual(ctx.journal[-1]["status"], "password set")

    def test_an_api_error_names_the_status_but_never_the_password(self) -> None:
        with self.assertRaises(StepError) as raised:
            run_step(Api(users=[], insert_status=409))
        self.assertIn("HTTP 409", str(raised.exception))
        self.assertNotIn(PASSWORD, str(raised.exception))

    def test_a_failed_operation_is_an_error(self) -> None:
        with self.assertRaises(StepError) as raised:
            run_step(Api(users=[], operation_error=True))
        self.assertIn("user rejected", str(raised.exception))

    def test_a_transport_error_is_a_step_error_that_names_only_its_type(self) -> None:
        def unreachable(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        runner = FakeRunner().when(starts("gcloud", "auth", "print-access-token"), ok("fake-access-for-tests\n"))
        ctx = Context(runner=runner, out=io.StringIO(), live=True, sleep=lambda seconds: None)
        ctx.http_factory = lambda: httpx.Client(transport=httpx.MockTransport(unreachable))
        ctx.secrets["migrate"] = PASSWORD
        with self.assertRaises(StepError) as raised:
            SetDatabaseLogin("Set the login", PROJECT, "migrate", secret_key="migrate").apply(ctx)
        self.assertIn("ConnectError", str(raised.exception))
        self.assertNotIn(PASSWORD, str(raised.exception))
        self.assertEqual(ctx.journal[-1]["status"], "failed: ConnectError")

    def test_without_the_secret_in_memory_nothing_is_sent(self) -> None:
        api = Api(users=[])
        ctx = Context(runner=FakeRunner(), out=io.StringIO(), live=True)
        ctx.http_factory = lambda: httpx.Client(transport=httpx.MockTransport(api))
        with self.assertRaises(StepError):
            SetDatabaseLogin("Set the login", PROJECT, "migrate", secret_key="migrate").apply(ctx)
        self.assertEqual(api.requests, [])


if __name__ == "__main__":
    unittest.main()
