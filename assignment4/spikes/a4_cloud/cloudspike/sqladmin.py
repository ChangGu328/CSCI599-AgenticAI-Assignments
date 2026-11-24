"""The login of the migration role: a Cloud SQL built-in user whose password is its secret.

The password goes to the Cloud SQL Admin API in a request body, never on a command line, because
gcloud keeps the arguments of a command in its local log. A user created through the API is a
member of cloudsqlsuperuser. The bootstrap needs that: the migration job runs CREATE EXTENSION
vector and CREATE ROLE as this role, and the approved list holds no fourth secret for a separate
bootstrap login.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from . import commands, names
from .runner import shown
from .steps import Context, StepError

SQLADMIN = "https://sqladmin.googleapis.com/v1"
POLL_SECONDS = 3.0
MAX_POLLS = 100  # five minutes at POLL_SECONDS


def _json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _body(response: httpx.Response, title: str, what: str) -> dict[str, Any]:
    data = _json_object(response)
    if response.status_code >= 400:
        error = data.get("error")
        message = str(error.get("message", "")) if isinstance(error, dict) else ""
        raise StepError(f"{title}: could not {what}: HTTP {response.status_code} {message}".rstrip())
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
            with ctx.http_factory() as http:
                listing = _body(http.get(self._users_url(), headers=headers), self.title, "list the users")
                present = any(item.get("name") == self.user for item in listing.get("items", []))
                if present:
                    response = http.put(self._users_url(), params={"name": self.user}, json=body, headers=headers)
                else:
                    response = http.post(self._users_url(), json=body, headers=headers)
                operation = _body(response, self.title, "set the user")
                self._wait(ctx, http, headers, operation)
        except httpx.HTTPError as error:
            # Only the type: the message of a transport error is not needed and the request held a password.
            ctx.note(self.title, f"failed: {type(error).__name__}")
            raise StepError(f"{self.title}: the Cloud SQL Admin API call failed: {type(error).__name__}") from None
        ctx.note(self.title, "password set" if present else "user created")

    def _wait(self, ctx: Context, http: httpx.Client, headers: dict[str, str], operation: dict[str, Any]) -> None:
        name = str(operation.get("name", ""))
        polls = 0
        while operation.get("status") != "DONE":
            if polls == MAX_POLLS:
                raise StepError(f"{self.title}: the operation did not finish in time")
            polls += 1
            ctx.sleep(POLL_SECONDS)
            operation = _body(http.get(self._operation_url(name), headers=headers), self.title, "read the operation")
        error = operation.get("error")
        if error:
            errors = error.get("errors", []) if isinstance(error, dict) else []
            detail = "; ".join(
                str(item.get("message", item.get("code", ""))) for item in errors if isinstance(item, dict)
            )
            raise StepError(f"{self.title}: the operation failed: {detail or 'no detail given'}")
