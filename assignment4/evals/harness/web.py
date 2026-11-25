"""Signed-in HTTP sessions with desk (a clerk) and gate (a controller), through the rendered sign-in form."""

from __future__ import annotations

import re
from typing import Any

import httpx

_TOKEN = re.compile(r'name="form_token" value="([^"]+)"')


class SignInError(RuntimeError):
    """The service refused the sign-in."""


def form_token(page: str) -> str:
    match = _TOKEN.search(page)
    if match is None:
        raise SignInError("the page holds no form token")
    return match.group(1)


def signed_in(base_url: str, username: str, password: str, *, timeout: float = 180.0) -> httpx.Client:
    """A client of one service whose session cookie belongs to the given user."""
    client = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout, follow_redirects=False)
    answer = client.post(
        "/login",
        data={"form_token": form_token(client.get("/login").text), "username": username, "password": password},
    )
    if answer.status_code != 303:
        client.close()
        raise SignInError(f"sign-in answered HTTP {answer.status_code}")
    return client


def upload(clerk: httpx.Client, pdf: bytes, fields: dict[str, Any]) -> dict[str, Any]:
    """Uploads one invoice through desk's intake form, with the form token of the clerk's queue page; the answer
    names the case and the status its segment ended in."""
    data = {key: str(value) for key, value in fields.items()}
    data["form_token"] = form_token(clerk.get("/").text)
    answer = clerk.post("/intake", files={"invoice": ("invoice.pdf", pdf, "application/pdf")}, data=data)
    body: dict[str, Any] = (
        answer.json() if answer.headers.get("content-type", "").startswith("application/json") else {}
    )
    body["http_status"] = answer.status_code
    return body
