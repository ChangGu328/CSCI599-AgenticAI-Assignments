"""counterparty imports its model SDKs when it builds its providers, at process start (ADR 0170).

The first T-GATE-82 runs on release candidate 3 found the first A2A message of a new counterparty instance failing
now and then: the SDK import inside the first turn held the event loop, and two database connections waiting on it
passed their 5 s connect timeout together (JSON-RPC -32603, the case parked). The providers now import their SDK in
their constructor, which VendorVoice.from_env calls while the app is created, before it serves.

Checks: T-GATE-82, T-A2A-02
"""

from __future__ import annotations

import unittest
from unittest import mock

import app_path  # noqa: F401  (puts src/ on the path)

try:
    from counterparty import voice
    from counterparty.events import AgentEvents
except ImportError:  # the service's packages are not installed in this interpreter
    voice = None  # type: ignore[assignment]


@unittest.skipIf(voice is None, "counterparty's packages are not installed")
class PreloadTest(unittest.TestCase):
    """The providers import their SDKs when built.

    Targets: counterparty.voice:preload_sdk, counterparty.voice:ClaudeProvider
    Targets: counterparty.voice:GeminiProvider, counterparty.voice:VendorVoice.from_env
    """

    def test_each_provider_imports_its_sdk_when_built(self) -> None:
        imported: list[str] = []
        with mock.patch("importlib.import_module", side_effect=imported.append):
            voice.ClaudeProvider("k" * 30)
            voice.GeminiProvider("k" * 30)
        self.assertEqual(imported, [*voice.CLAUDE_SDK, *voice.GEMINI_SDK])

    def test_from_env_builds_the_providers_and_so_imports_before_any_turn(self) -> None:
        imported: list[str] = []
        env = {"ANTHROPIC_API_KEY": "a" * 40, "GEMINI_API_KEY": "b" * 40}
        with mock.patch("importlib.import_module", side_effect=imported.append):
            built = voice.VendorVoice.from_env(env, mock.Mock(spec=AgentEvents))
        self.assertEqual(built.configured, ("claude_api", "gemini_api"))
        self.assertEqual(imported, [*voice.CLAUDE_SDK, *voice.GEMINI_SDK])

    def test_a_missing_sdk_is_named_not_raised(self) -> None:
        def refuse(name: str) -> None:
            raise ImportError(name)

        with mock.patch("importlib.import_module", side_effect=refuse):
            self.assertEqual(voice.preload_sdk("anthropic", "google.genai"), ("anthropic", "google.genai"))
            voice.ClaudeProvider("k" * 30)  # a missing SDK still lets the provider be built


if __name__ == "__main__":
    unittest.main()
