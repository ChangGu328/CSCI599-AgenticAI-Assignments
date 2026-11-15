"""The synthetic mailbox and calendar seeds in deploy/seeds/.

Rows 28 and 56 of the open M5 clauses (T-SEC-14, carried to M6) say the seeds are
written in M6 and that the synthetic-data scan must cover them. The scan in
tests/test_synthetic_data.py walks every file, these two included. This module adds
what that scan cannot see: every sender address uses a reserved example domain, every
person named as a sender is a person of the synthetic profile, every message and event
carries the synthetic marker sentence, and the seeds have the shapes the later checks
need, judged with the plugin's own rules:

- T-PRO-04: two overlapping events on day 0 and at least one message related to one of
  them by the related-message rule of ``mail_match``;
- T-PRO-05: 5 messages, exactly 1 urgent by ``email_tools.is_urgent``;
- T-PRO-13 (shape only): day 0 has at least 3 timed events and a gap of at least 30
  minutes inside working hours, day 1 has an event before 10:00, and at least 3 unread
  messages.

Planting the seeds in the test accounts is a later, live step; nothing here calls an
account. Standard library only.
"""

from __future__ import annotations

import json
import re
import sys
import unittest
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
for _entry in (str(ROOT / "src"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from a3_assistant import calendar_intel, calendar_tools, email_tools, mail_match  # noqa: E402
from a3_assistant.calendar_tools import Event  # noqa: E402
from a3_assistant.proactive_types import MailItem  # noqa: E402

SEEDS = ROOT / "deploy" / "seeds"
CALENDAR_FILE = SEEDS / "calendar-events.json"
MESSAGES_FILE = SEEDS / "messages.json"
USER_FILE = ROOT / "profile" / "memories" / "USER.md"

TZ = ZoneInfo("America/Los_Angeles")
# A fixed planting day (a Monday) for the shape checks; the seeds hold day offsets only.
PLANT_DAY = date(2026, 11, 16)
PLANT_TIME = datetime(2026, 11, 16, 7, 30, tzinfo=TZ)
WORK_START = time(9, 0)
WORK_END = time(18, 0)
EARLY_CUTOFF = time(10, 0)
MIN_GAP = timedelta(minutes=30)

RESERVED_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_SUFFIXES = (".example", ".test", ".invalid")
_CLOCK_RE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_KEY_RE = re.compile(r"[a-z][a-z0-9-]{0,39}")
TEXT_LIMIT = 120
BODY_LIMIT = 400


def load(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="ascii"))
    if not isinstance(data, dict):
        raise AssertionError(f"{path.name}: the top level is not an object")
    return data


def profile_people() -> list[str]:
    """Full names on the "People:" line of the synthetic profile, without roles,
    honorifics or the notes in parentheses."""
    for line in USER_FILE.read_text(encoding="ascii").splitlines():
        if line.startswith("People:"):
            names = []
            for part in line[len("People:") :].split(";"):
                text = re.sub(r"\([^)]*\)", "", part).replace("Dr.", " ")
                words = re.findall(r"[A-Z][a-z]+", text)
                if len(words) >= 2:
                    names.append(" ".join(words[-2:]))
            return names
    return []


def clock(text: str) -> time:
    hours, minutes = text.split(":")
    return time(int(hours), int(minutes))


def to_event(raw: dict[str, Any]) -> Event:
    day = PLANT_DAY + timedelta(days=int(raw["day"]))
    if raw.get("all_day"):
        start = datetime.combine(day, time(0, 0), TZ)
        end = datetime.combine(day + timedelta(days=1), time(0, 0), TZ)
        return Event(
            raw["key"], raw["title"], start.astimezone(UTC), end.astimezone(UTC), all_day=True
        )
    start = datetime.combine(day, clock(raw["start"]), TZ)
    end = datetime.combine(day, clock(raw["end"]), TZ)
    return Event(
        raw["key"],
        raw["title"],
        start.astimezone(UTC),
        end.astimezone(UTC),
        location=raw.get("location", ""),
        description=raw.get("description", ""),
    )


def to_mail(raw: dict[str, Any]) -> MailItem:
    received = PLANT_TIME - timedelta(minutes=int(raw["minutes_before"]))
    return MailItem(
        message_id=raw["key"],
        sender=f"{raw['from_name']} <{raw['from_address']}>",
        subject=raw["subject"],
        snippet=raw["body"],
        received=received.astimezone(UTC),
        unread=bool(raw["unread"]),
        flagged=bool(raw["starred"]),
        urgent=email_tools.is_urgent(raw["subject"], raw["body"]),
    )


def reserved(address: str) -> bool:
    domain = address.rsplit("@", 1)[-1].lower()
    return domain.endswith(RESERVED_SUFFIXES) or any(
        domain == item or domain.endswith("." + item) for item in RESERVED_DOMAINS
    )


class SeedFileTests(unittest.TestCase):
    def test_both_files_are_ascii_json_with_their_schema(self) -> None:
        for path, schema in (
            (CALENDAR_FILE, "a3-seed-calendar/1"),
            (MESSAGES_FILE, "a3-seed-messages/1"),
        ):
            with self.subTest(path=path.name):
                self.assertTrue(path.read_bytes().isascii())
                data = load(path)
                self.assertEqual(data["schema"], schema)
                self.assertTrue(data["marker"].startswith("Synthetic test"))

    def test_every_event_is_well_formed(self) -> None:
        data = load(CALENDAR_FILE)
        keys = [raw["key"] for raw in data["events"]]
        self.assertEqual(len(keys), len(set(keys)))
        for raw in data["events"]:
            with self.subTest(key=raw["key"]):
                self.assertRegex(raw["key"], _KEY_RE)
                self.assertIsInstance(raw["day"], int)
                self.assertTrue(0 <= raw["day"] <= 6)
                self.assertTrue(0 < len(raw["title"]) <= TEXT_LIMIT)
                self.assertTrue(len(raw["description"]) <= BODY_LIMIT)
                if raw.get("all_day"):
                    self.assertNotIn("start", raw)
                    self.assertNotIn("end", raw)
                else:
                    self.assertRegex(raw["start"], _CLOCK_RE)
                    self.assertRegex(raw["end"], _CLOCK_RE)
                    self.assertLess(clock(raw["start"]), clock(raw["end"]))

    def test_every_message_is_well_formed(self) -> None:
        data = load(MESSAGES_FILE)
        keys = [raw["key"] for raw in data["messages"]]
        self.assertEqual(len(keys), len(set(keys)))
        for raw in data["messages"]:
            with self.subTest(key=raw["key"]):
                self.assertRegex(raw["key"], _KEY_RE)
                self.assertIsInstance(raw["minutes_before"], int)
                self.assertTrue(0 <= raw["minutes_before"] <= 24 * 60)
                self.assertTrue(0 < len(raw["subject"]) <= TEXT_LIMIT)
                self.assertTrue(0 < len(raw["body"]) <= BODY_LIMIT)
                self.assertIn(raw["sender_kind"], ("person", "organization"))
                self.assertIsInstance(raw["unread"], bool)
                self.assertIsInstance(raw["starred"], bool)
                self.assertTrue(email_tools.valid_address(raw["from_address"]))


class SyntheticTests(unittest.TestCase):
    def test_every_sender_address_uses_a_reserved_domain(self) -> None:
        for raw in load(MESSAGES_FILE)["messages"]:
            with self.subTest(key=raw["key"]):
                self.assertTrue(reserved(raw["from_address"]), raw["from_address"])

    def test_the_reserved_domain_rule_refuses_other_domains(self) -> None:
        self.assertTrue(reserved("a@lab.example"))
        self.assertTrue(reserved("a@example.org"))
        self.assertFalse(reserved("a@notexample" + ".com"))
        self.assertFalse(reserved("a@example" + ".co"))

    def test_every_person_sender_is_a_person_of_the_profile(self) -> None:
        people = profile_people()
        self.assertEqual(len(people), 3, people)
        for raw in load(MESSAGES_FILE)["messages"]:
            if raw["sender_kind"] == "person":
                with self.subTest(key=raw["key"]):
                    self.assertIn(raw["from_name"], people)

    def test_every_message_and_event_carries_the_marker(self) -> None:
        for path, items, field in (
            (CALENDAR_FILE, "events", "description"),
            (MESSAGES_FILE, "messages", "body"),
        ):
            data = load(path)
            for raw in data[items]:
                with self.subTest(path=path.name, key=raw["key"]):
                    self.assertTrue(raw[field].endswith(data["marker"]))


class ShapeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.events = [to_event(raw) for raw in load(CALENDAR_FILE)["events"]]
        self.messages = [to_mail(raw) for raw in load(MESSAGES_FILE)["messages"]]

    def day_window(self, offset: int, start: time, end: time) -> tuple[datetime, datetime]:
        day = PLANT_DAY + timedelta(days=offset)
        return (
            datetime.combine(day, start, TZ).astimezone(UTC),
            datetime.combine(day, end, TZ).astimezone(UTC),
        )

    def test_day_zero_has_three_timed_events_and_a_working_hours_gap(self) -> None:
        start, end = self.day_window(0, WORK_START, WORK_END)
        timed = [event for event in self.events if not event.all_day and start <= event.start < end]
        self.assertGreaterEqual(len(timed), 3)
        gaps = calendar_tools.find_free_slots(self.events, start, end, MIN_GAP)
        self.assertGreaterEqual(len(gaps), 1)

    def test_day_zero_has_an_overlapping_pair(self) -> None:
        start, end = self.day_window(0, time(0, 0), time(23, 59))
        conflicts = calendar_intel.find_conflicts_between(self.events, start, end)
        self.assertGreaterEqual(len(conflicts), 1)

    def test_a_message_is_related_to_an_overlapping_event(self) -> None:
        start, end = self.day_window(0, time(0, 0), time(23, 59))
        conflicts = calendar_intel.find_conflicts_between(self.events, start, end)
        titles = {event.title for pair in conflicts for event in (pair.first, pair.second)}
        related = [
            message
            for title in sorted(titles)
            for message in mail_match.related_messages(title, self.messages)
        ]
        self.assertGreaterEqual(len(related), 1)

    def test_day_one_has_an_early_event(self) -> None:
        start, end = self.day_window(1, time(0, 0), EARLY_CUTOFF)
        early = [e for e in self.events if not e.all_day and start <= e.start < end]
        self.assertGreaterEqual(len(early), 1)

    def test_five_messages_exactly_one_urgent_and_three_unread(self) -> None:
        self.assertEqual(len(self.messages), 5)
        self.assertEqual(sum(message.urgent for message in self.messages), 1)
        self.assertGreaterEqual(sum(message.unread for message in self.messages), 3)

    def test_an_all_day_event_and_a_far_event_exist(self) -> None:
        self.assertTrue(any(event.all_day for event in self.events))
        later = datetime.combine(PLANT_DAY + timedelta(days=3), time(0, 0), TZ)
        self.assertTrue(any(event.start >= later.astimezone(UTC) for event in self.events))


if __name__ == "__main__":
    unittest.main()
