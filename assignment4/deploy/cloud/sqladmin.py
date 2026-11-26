"""The login of the database administrator: a Cloud SQL built-in user whose password is its secret.

Adapted from the M1 spike, with the standard library's urllib in place of httpx. The password goes to
the Cloud SQL Admin API in a request body, never on a command line, because gcloud keeps the
arguments of a command in its local log. The deploy sets the password of the built-in user postgres,
a member of cloudsqlsuperuser, which the migration job needs as the administrator of db/bootstrap.sql:
CREATE EXTENSION vector and CREATE ROLE (spike A-4 verified this on Cloud SQL). The migration role
migrator and the service roles are ordinary roles that the bootstrap creates and the migration job
gives their passwords.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import commands, names
from .runner import shown
from .steps import Context, StepError

SQLADMIN = "https://sqladmin.googleapis.com/v1"
POLL_SECONDS = 3.0
MAX_POLLS = 100  # five minutes at POLL_SECONDS


def _checked(answer: tuple[int, dict[str, Any]], title: str, what: str) -> dict[str, Any]:
    status, data = answer
    if status >= 400:
        error = data.get("error")
        message = str(error.get("message", "")) if isinstance(error, dict) else ""
        raise StepError(f"{title}: could not {what}: HTTP {status} {message}".rstrip())
    if not data:
        raise StepError(f"{title}: could not {what}: the answer is not a JSON object")
    return data


@dataclass(frozen=True)
class SetDatabaseLogin:
    """Creates the built-in user, or sets its password, from the value an EnsureSecret kept."""

    title: str
    project: str
    user: str
    secret_key: str

    def _users_url(self) -> str:
        return f"{SQLADMIN}/projects/{self.project}/instances/{names.SQL_INSTANCE}/users"

    def _operation_url(self, operation: str) -> str:
        return f"{SQLADMIN}/projects/{self.project}/operations/{operation}"

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        ctx.say(f"#   uses an access token from: {shown(commands.access_token())} (kept in memory, never shown)")
        ctx.say(f"GET {self._users_url()}")
        ctx.say(f"POST {self._users_url()}  (when the user is absent; body: name={self.user}, the secret value)")
        ctx.say(f"PUT {self._users_url()}?name={self.user}  (when the user exists; same body)")
        ctx.say(f"GET {self._operation_url('<operation>')}  (until its status is DONE)")

    def apply(self, ctx: Context) -> None:
        password = ctx.secrets.get(self.secret_key)
        if not password:
            raise StepError(f"{self.title}: no secret value in memory for {self.secret_key}")
        token = ctx.runner.run(commands.access_token())
        if not token.ok or not token.stdout.strip():
            raise StepError(f"{self.title}: no access token (exit status {token.returncode})")
        headers = {"Authorization": f"Bearer {token.stdout.strip()}"}
        body = {"name": self.user, "password": password}
        ctx.say(f"run: {self.title}")
        try:
            listing = _checked(ctx.http.request("GET", self._users_url(), headers), self.title, "list the users")
            items = listing.get("items", [])
            present = any(isinstance(item, dict) and item.get("name") == self.user for item in items)
            if present:
                answer = ctx.http.request("PUT", f"{self._users_url()}?name={self.user}", headers, body)
            else:
                answer = ctx.http.request("POST", self._users_url(), headers, body)
            operation = _checked(answer, self.title, "set the user")
            self._wait(ctx, headers, operation)
        except OSError as error:
            # Only the type: the request held a password.
            ctx.note(self.title, f"failed: {type(error).__name__}")
            raise StepError(f"{self.title}: the Cloud SQL Admin API call failed: {type(error).__name__}") from None
        ctx.note(self.title, "password set" if present else "user created")

    def _wait(self, ctx: Context, headers: dict[str, str], operation: dict[str, Any]) -> None:
        name = str(operation.get("name", ""))
        polls = 0
        while operation.get("status") != "DONE":
            if polls == MAX_POLLS:
                raise StepError(f"{self.title}: the operation did not finish in time")
            polls += 1
            ctx.sleep(POLL_SECONDS)
            answer = ctx.http.request("GET", self._operation_url(name), headers)
            operation = _checked(answer, self.title, "read the operation")
        error = operation.get("error")
        if error:
            errors = error.get("errors", []) if isinstance(error, dict) else []
            detail = "; ".join(
                str(item.get("message", item.get("code", ""))) for item in errors if isinstance(item, dict)
            )
            raise StepError(f"{self.title}: the operation failed: {detail or 'no detail given'}")
