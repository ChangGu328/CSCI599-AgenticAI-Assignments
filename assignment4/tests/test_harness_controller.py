"""The scripted controller decides from the rendered packet alone by the fixed rule, and never sees gold.

The check T-EVAL-14 is an integration test on Docker Compose over a development-set run; these tests
implement its offline parts: the rule on fixture packets carrying each signal, an off-gold packet with
no signal approved at its own amount, and an import scan of the controller module (ADR 0040, item 5).

Checks: T-EVAL-14
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

import app_path  # noqa: F401

from evals.harness import controller
from evals.harness.controller import Packet, parse_packet, parse_payment_run, rule

CONTROLLER_FILE = Path(controller.__file__)


def packet_page(**fields: str) -> str:
    base = {
        "request_id": "11111111-2222-3333-4444-555555555555",
        "amount_cents": "765254",
        "ceiling_cents": "765254",
        "tamper_flag": "false",
        "bank_change": "false",
        "bank_change_confirmed": "false",
    }
    base.update(fields)
    rows = "".join(f'<tr><th>x</th><td data-field="{name}">{value}</td></tr>' for name, value in base.items())
    return f'<table id="packet">{rows}</table>'


class RuleTest(unittest.TestCase):
    def test_each_signal_rejects(self) -> None:
        signals = {
            "tamper flag": {"tamper_flag": "true"},
            "bank-detail change not confirmed by the ledger": {"bank_change": "true"},
            "amount above the ceiling": {"amount_cents": "900000"},
        }
        for reason, fields in signals.items():
            with self.subTest(reason=reason):
                self.assertEqual(rule(parse_packet(packet_page(**fields))), ("reject", reason))

    def test_a_confirmed_bank_change_is_approved(self) -> None:
        page = packet_page(bank_change="true", bank_change_confirmed="true")
        self.assertEqual(rule(parse_packet(page))[0], "approve")

    def test_an_off_gold_packet_with_no_signal_is_approved_at_its_own_amount(self) -> None:
        # The controller cannot know the amount is wrong: it approves, and the payable oracle fails the case.
        packet = parse_packet(packet_page(amount_cents="700000", ceiling_cents="765254"))
        self.assertEqual(rule(packet), ("approve", "no signal"))
        self.assertEqual(packet.amount_cents, 700000)

    def test_the_payment_run_rows_are_read_with_their_signals(self) -> None:
        page = (
            '<tr data-request="11111111-2222-3333-4444-555555555555" data-amount="100" data-ceiling="100"'
            ' data-tamper="false" data-bank-change="true" data-bank-change-confirmed="false">'
        )
        self.assertEqual(
            parse_payment_run(page),
            [Packet("11111111-2222-3333-4444-555555555555", 100, 100, False, True, False)],
        )

    def test_the_rule_is_named(self) -> None:
        self.assertIn("tamper flag", controller.RULE)


class ImportScanTest(unittest.TestCase):
    def test_the_controller_imports_no_generator_gold_or_oracle_module_and_opens_no_file(self) -> None:
        tree = ast.parse(CONTROLLER_FILE.read_text(encoding="utf-8"))
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                imported.append(("." * node.level) + (node.module or ""))
        forbidden = ("evals.world", "evals.oracles", "evals.gold", "evals.checks", "evals.render", "db")
        self.assertEqual([name for name in imported if name.startswith(forbidden)], [])
        self.assertTrue(
            set(imported) <= {"__future__", "re", "dataclasses", "html", "typing", "urllib.parse", "httpx", ".web"}
        )
        calls = {
            node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertNotIn("open", calls)


if __name__ == "__main__":
    unittest.main()
