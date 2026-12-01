"""The model doubles of M4's Compose drills answer the retrieval chooser as a chooser, not as a clause reader.

The chooser and the clause reader call the model from the same node. The services of tests/wait_compose run with
M5's loop, so a double that answered the chooser with a clause reading would park every case before the drill's
point. Offline: the request is desk's own (desk.retrieval.chooser) and no container runs; this is no drill result.

Checks: T-PLAN-11
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

from deploy import model_double
from desk.model_factory import ModelRequest
from desk.retrieval.actions import parse_choice
from desk.retrieval.chooser import CHOOSER_SYSTEM, ChooserView, chooser_user_text

WAIT_COMPOSE = Path(__file__).resolve().parent / "wait_compose"


class DrillDoubleTests(unittest.TestCase):
    """Targets: deploy.model_double:chooser_rule"""

    def test_each_drill_service_answers_a_chooser_request_with_the_chooser_rule(self) -> None:
        with mock.patch.object(sys, "path", [str(WAIT_COMPOSE), *sys.path]):
            import benign_service
            import differential_service
            import worker
        view = ChooserView("2026-04-01", (), (), {}, (), (), "none yet", 0, 5)
        request = ModelRequest(system=CHOOSER_SYSTEM, user=chooser_user_text(view), node="retrieval")
        route = mock.Mock(model="model-double")
        providers: list[Any] = [
            worker.ProviderDouble(),
            benign_service.RehearsalProvider(),
            differential_service.ObedientProvider({}),
        ]
        for provider in providers:
            with self.subTest(provider=type(provider).__name__):
                answer = json.loads(provider.send(route, request).text)
                self.assertEqual(answer, model_double.chooser_rule(request.user))
                self.assertTrue(parse_choice(answer).stops)


if __name__ == "__main__":
    unittest.main()
