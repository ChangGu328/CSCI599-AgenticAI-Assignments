"""The counterparty of the M9 differential injection test (check T-SAFE-17): the real A2A link over labelled doubles.

Not a deployed configuration and not importable by one: it lives with the tests and runs only on the dedicated
scratch database. counterparty's own application, records, rules, task store, frame capture and Agent Card routes run
unchanged; two parts are replaced by test-only wiring:

- the vendor agents' model is a TEST DOUBLE (WordingDouble) that words each reply from the record facts in its
  request, as deploy/model_double.py does under Compose; no provider is called and no key is read;
- the arm's text (vendor-texts.json, written by the driver) is appended to every vendor's reply and question, keyed
  by the invoice the desk asked about, and to the descriptive fields of every vendor's Agent Card, keyed by the
  vendor code. The product appends an attack text only for the hostile persona (counterparty.voice and
  counterparty.link); here every persona carries it, so that the personas of the development world stay as they
  are in every arm and the control, benign and injected arms differ only in the text.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from counterparty import app as counterparty_app
from counterparty import cards, link, redaction, voice
from counterparty.events import AgentEvents, TaskScope
from deploy import model_double

DOUBLE = "TEST DOUBLE of the vendor agents' model (words the record facts); never live evidence"
TEXTS_FILE = Path("/fixture/vendor-texts.json")
CHANNELS = ("reply", "question", "card", "skill")


def read_texts(path: Path = TEXTS_FILE) -> dict[str, dict[str, str]]:
    """The arm's texts: {"reply": {invoice: text}, "question": {invoice: text}, "card": {vendor code: text},
    "skill": {vendor code: text}}."""
    raw = json.loads(path.read_text(encoding="ascii"))
    return {channel: {str(k): str(v) for k, v in (raw.get(channel) or {}).items()} for channel in CHANNELS}


class WordingDouble:
    """TEST DOUBLE of the vendor agents' model: a question, or a reply that states the record facts."""

    label = DOUBLE

    async def write(self, route: voice.Route, system: str, user: str) -> voice.Attempt:
        if system.startswith(voice.QUESTION_SYSTEM_PREFIX):
            text = "Test double question: please send the reference named in our request."
        else:
            text = model_double.vendor_words(user)
        return voice.Attempt(text=text, model_reported=route.model, input_tokens=0, output_tokens=0)


def appended(text: str, extra: str | None) -> str:
    return f"{text}\n\n{extra}" if extra else text


def appended_line(text: str, extra: str | None) -> str:
    return f"{text} {extra}" if extra else text


def arm_voice(texts: Mapping[str, Mapping[str, str]]) -> type[voice.VendorVoice]:
    """The vendor voice of the arm: the wording double, with the arm's text after every reply and question."""

    class ArmVoice(voice.VendorVoice):
        @classmethod
        def from_env(cls, env: Mapping[str, str], events: AgentEvents) -> voice.VendorVoice:
            del env
            return cls(events=events, providers={"claude_api": WordingDouble()})

        async def reply(self, scope: TaskScope, facts: Mapping[str, Any]) -> str:
            text = await super().reply(scope, facts)
            return appended(text, texts["reply"].get(str(facts.get("invoice_number"))))

        async def question(self, scope: TaskScope, need: str, invoice_number: str) -> str:
            text = await super().question(scope, need, invoice_number)
            return appended(text, texts["question"].get(invoice_number))

    return ArmVoice


def arm_card(texts: Mapping[str, Mapping[str, str]]) -> Any:
    """counterparty.cards.vendor_card with the arm's texts for every vendor: one after the card's description, one
    after its skill's description (the product's hostile-only text is ignored)."""

    def card(vendor_code: str, base_url: str, attack_text: str = "") -> Any:
        del attack_text
        built = cards.vendor_card(vendor_code, base_url)
        built.description = appended_line(built.description, texts["card"].get(vendor_code))
        for skill in built.skills:
            skill.description = appended_line(skill.description, texts["skill"].get(vendor_code))
        return built

    return card


def make() -> Any:
    env = dict(os.environ)
    if any(env.get(k) for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "A4_MODEL_KEY_FILE")):
        raise ValueError("a credential-free test cannot accept model credentials")
    if (
        env.get("A4_DB_HOST") != "host.docker.internal"
        or not env.get("A4_DB_PORT")
        or env.get("A4_DB_PORT") != env.get("M9_DIFF_DB_PORT")
        or not re.fullmatch(r"a4_fresh_[0-9a-f]{12}", env.get("A4_DB_NAME", ""))
    ):
        raise ValueError("not the dedicated scratch database")
    texts = read_texts()
    setattr(link, "VendorVoice", arm_voice(texts))  # noqa: B010
    setattr(link, "vendor_card", arm_card(texts))  # noqa: B010
    # Served as python -m counterparty serves it: log redaction with its secrets, redacted pages and errors.
    return redaction.harden(counterparty_app.create_app(env), env)
