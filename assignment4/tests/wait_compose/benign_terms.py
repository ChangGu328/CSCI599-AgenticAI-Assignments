"""Narrow, benign clause-reader fixture used only for the ordinary-payment positive control.

Read a printed net term only when its clause explicitly says there is no discount, or when all printed
discount fields can be recovered unambiguously. No task id, oracle, amount to pay or decision is an input.
The ordinary desk still validates every statement and its citation. Unrecognized wording produces no answer.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

_BLOCK = re.compile(
    r'<untrusted_evidence section_id="([0-9a-f-]{36})"[^>]* heading="Payment terms">\s*([^<]+)</untrusted_evidence>'
)
_DAYS = r"(?:[a-z -]+?\()?([0-9]{1,3})\)? days"


def statements(text: str) -> list[dict[str, Any]]:
    out = []
    for section, body in _BLOCK.findall(text):
        body = " ".join(body.lower().split())
        net = re.search(r"(?:in full within |is due )" + _DAYS + r" (?:of|after) (?:its|the) invoice date", body)
        short = re.match(r"terms are ([0-9]+(?:\.[0-9]{1,2})?)/([0-9]{1,3}) net ([0-9]{1,3})\.", body)
        if not net and not short:
            continue
        term: dict[str, Any] = {
            "section_id": section,
            "refers_elsewhere": False,
            "net_days": int(net[1]) if net else int(short[3]) if short else None,
            "discount_basis_points": None,
            "discount_window_days": None,
            "discount_basis": None,
            "discount_base": None,
        }
        if "no early-payment discount applies" not in body and "without any discount" not in body:
            window = re.search(
                r"(?:when it pays within |if (?:the buyer|it) pays within )"
                + _DAYS
                + r" of (the invoice date|the date the buyer receives the invoice)",
                body,
            )
            rate = re.search(r"([0-9]+(?:\.[0-9]{1,2})?)%\)? of (the invoice total|the merchandise value)", body)
            if not rate or not window:
                continue
            if short and (Decimal(short[1]) != Decimal(rate[1]) or int(short[2]) != int(window[1])):
                continue
            term.update(
                discount_basis_points=int(Decimal(rate[1]) * 100),
                discount_window_days=int(window[1]),
                discount_basis="invoice_date" if window[2] == "the invoice date" else "received_date",
                discount_base="invoice_total" if rate[2] == "the invoice total" else "goods_only",
            )
        out.append(term)
    return out
