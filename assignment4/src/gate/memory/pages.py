"""The memory pages of gate (M8): the memory view, the controller's settings form, and the two places the
settings take effect (the inbox order and the precedents shown on a packet). Behind sign-in, like every gate page.

A failing database answers 503 with a reason, never 500, and the rest of gate keeps working (owner priority 4).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable, Sequence
from typing import Any, Final

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse
from starlette.routing import Route

from servicekit.identity import form_token_matches
from servicekit.pg import Database
from servicekit.recall_event import DESK_RECALL, parse_recall
from servicekit.web import ServiceRuntime, read_form, render, require_user, signed_in_user

from .plans import plan_comparison
from .view import memory_view
from .writes import INBOX_ORDERS, SettingsRefusedError, submit_settings

_SETTINGS_SQL: Final = (
    "SELECT setting_code, value_code, value_boolean FROM memory.preferences"
    " WHERE controller = %s AND superseded_at IS NULL"
)
_CASE_RECALL_SQL: Final = (
    f"SELECT payload FROM telemetry.tool_calls WHERE case_id = %s AND {DESK_RECALL} ORDER BY occurred_at DESC LIMIT 1"
)
_RECALLED_PRECEDENTS_SQL: Final = (
    "SELECT precedent_id, exception_code, decision, section_id FROM memory.precedents"
    " WHERE precedent_id = ANY(%s::uuid[]) AND vendor_id = (SELECT vendor_id FROM cases.cases WHERE case_id = %s)"
    " ORDER BY exception_code, precedent_id"
)


class MemoryPages:
    """The reads and the one write behind the memory pages, as gate_rw."""

    def __init__(self, database: Database, revision: str) -> None:
        self._database = database
        self._revision = revision

    def view(self, vendor_code: str | None) -> dict[str, Any]:
        with self._database.connect(autocommit=True) as connection:
            return memory_view(connection, vendor_code)

    def plans(self, first: uuid.UUID, second: uuid.UUID) -> dict[str, Any]:
        with self._database.connect(autocommit=True) as connection:
            return plan_comparison(connection, first, second)

    def settings(self, controller: str) -> dict[str, Any]:
        with self._database.connect(autocommit=True) as connection:
            rows = connection.execute(_SETTINGS_SQL, [controller]).fetchall()
        current: dict[str, Any] = {"inbox_order": "oldest_first", "show_precedents_in_packet": False}
        for row in rows:
            if row["setting_code"] == "inbox_order":
                current["inbox_order"] = row["value_code"]
            elif row["setting_code"] == "show_precedents_in_packet":
                current["show_precedents_in_packet"] = bool(row["value_boolean"])
        return current

    def submit(self, controller: str, inbox_order: str, show_precedents: bool) -> None:
        with self._database.transaction() as connection:
            submit_settings(
                connection,
                controller=controller,
                revision=self._revision,
                inbox_order=inbox_order,
                show_precedents=show_precedents,
            )

    def ordered(self, controller: str, requests: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
        """The inbox in the controller's order; the store's order (oldest first) when the setting cannot be read."""
        try:
            order = self.settings(controller)["inbox_order"]
        except Exception:
            return list(requests)
        if order == "largest_amount_first":
            return sorted(requests, key=lambda item: -int(item.get("amount_cents") or 0))
        return list(requests)

    def packet_precedents(self, controller: str, packet: dict[str, Any]) -> list[dict[str, Any]]:
        """The precedents this case's latest recall returned, after its registry re-check; never any other."""
        try:
            if not self.settings(controller)["show_precedents_in_packet"]:
                return []
            with self._database.connect(autocommit=True) as connection:
                event = connection.execute(_CASE_RECALL_SQL, [packet.get("case_id")]).fetchone()
                refs = parse_recall(event["payload"])["memory_refs"] if event is not None else []
                rows = connection.execute(_RECALLED_PRECEDENTS_SQL, [refs, packet.get("case_id")])
                return [dict(row) for row in rows]
        except Exception:
            return []


def memory_routes(runtime: ServiceRuntime, pages: Callable[[], MemoryPages | None]) -> list[Route]:
    async def view_page(request: Request) -> HTMLResponse:
        memory = pages()
        empty: dict[str, Any] = {
            "vendor_code": None,
            "facts": [],
            "claims": [],
            "precedents": [],
            "preferences": [],
            "recall_events": [],
        }
        if memory is None:
            return render(runtime, request, "memory.html", 503, view=empty, reason="Memory is not configured.")
        vendor = (request.query_params.get("vendor") or "").strip() or None
        try:
            view = await asyncio.to_thread(memory.view, vendor)
        except Exception as error:
            reason = f"Memory is unavailable ({type(error).__name__})."
            return render(runtime, request, "memory.html", 503, view=empty, reason=reason)
        return render(runtime, request, "memory.html", view=view, reason=None)

    async def settings_page(request: Request) -> HTMLResponse:
        memory = pages()
        default = {"inbox_order": "oldest_first", "show_precedents_in_packet": False}
        if memory is None:
            return render(
                runtime, request, "memory_settings.html", 503, current=default, reason="Memory is not configured."
            )
        try:
            current = await asyncio.to_thread(memory.settings, str(signed_in_user(request)))
        except Exception as error:
            reason = f"Memory is unavailable ({type(error).__name__})."
            return render(runtime, request, "memory_settings.html", 503, current=default, reason=reason)
        return render(runtime, request, "memory_settings.html", current=current, reason=None)

    async def settings_submit(request: Request) -> HTMLResponse | RedirectResponse:
        memory = pages()
        form = await read_form(request)
        default = {"inbox_order": "oldest_first", "show_precedents_in_packet": False}
        if not form_token_matches(request.session.get("form_token"), form.get("form_token")):
            return render(
                runtime,
                request,
                "memory_settings.html",
                403,
                current=default,
                reason="The form expired; open it again.",
            )
        if memory is None:
            return render(
                runtime, request, "memory_settings.html", 503, current=default, reason="Memory is not configured."
            )
        order = form.get("inbox_order", "")
        if order not in INBOX_ORDERS:
            return render(
                runtime,
                request,
                "memory_settings.html",
                400,
                current=default,
                reason="Choose one of the listed inbox orders.",
            )
        show = form.get("show_precedents_in_packet", "") == "true"
        try:
            await asyncio.to_thread(memory.submit, str(signed_in_user(request)), order, show)
        except SettingsRefusedError as refusal:
            return render(runtime, request, "memory_settings.html", 400, current=default, reason=str(refusal))
        except Exception as error:
            reason = f"The settings could not be saved: memory is unavailable ({type(error).__name__})."
            return render(runtime, request, "memory_settings.html", 503, current=default, reason=reason)
        return RedirectResponse("/memory/settings", status_code=303)

    async def plans_page(request: Request) -> HTMLResponse:
        memory = pages()
        first, second = (_case(request.query_params.get(name)) for name in ("a", "b"))
        if memory is None:
            return render(
                runtime, request, "memory_plans.html", 503, comparison=None, reason="Memory is not configured."
            )
        if first is None or second is None:
            reason = None if not request.query_params else "Give two case ids."
            return render(runtime, request, "memory_plans.html", 400 if reason else 200, comparison=None, reason=reason)
        try:
            comparison = await asyncio.to_thread(memory.plans, first, second)
        except Exception as error:
            reason = f"The plans are unavailable ({type(error).__name__})."
            return render(runtime, request, "memory_plans.html", 503, comparison=None, reason=reason)
        return render(runtime, request, "memory_plans.html", comparison=comparison, reason=None)

    return [
        Route("/memory", require_user(runtime, view_page), methods=["GET"]),
        Route("/memory/plans", require_user(runtime, plans_page), methods=["GET"]),
        Route("/memory/settings", require_user(runtime, settings_page), methods=["GET"]),
        Route("/memory/settings", require_user(runtime, settings_submit), methods=["POST"]),
    ]


def _case(value: str | None) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None
