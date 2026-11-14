"""Approval store: one-shot send approvals and the recipient allowlist (T-SEC-02, T-SEC-03).

Pure logic under test: a fake clock, a counting token factory, no network and
no file. Every address is synthetic (example.com / example.org).
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import json
import sys
import threading
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[2]
for _entry in (str(_ROOT / "src"), str(_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from a3_broker import store as store_module  # noqa: E402
from a3_broker.store import (  # noqa: E402
    CODE_ALPHABET,
    CODE_LENGTH,
    ERROR_CODES,
    MAX_BODY_CHARS,
    MAX_RECIPIENTS,
    MAX_SUBJECT_CHARS,
    Allowlist,
    Approval,
    ApprovalStore,
    Approver,
    SendRequest,
    StoreError,
    canonical_recipients,
    content_hash,
)

OWNER_ID = "424242"
OWNER = Approver(platform="telegram", user_id=OWNER_ID, chat_id=OWNER_ID)
FRIEND = "friend@example.org"
TEAM = "lead@team.example.com"
OUTSIDER = "intruder@example.net"
SUBJECT = "Meeting notes"
BODY = "SENTINEL-BODY-TEXT: the notes are attached."


class FakeClock:
    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class CountingTokens:
    """Deterministic stand-in for ``secrets.token_hex``: distinct on every call."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, nbytes: int) -> str:
        self.calls += 1
        return hashlib.sha256(f"token-{self.calls}".encode()).hexdigest()[: nbytes * 2]


def default_allowlist() -> Allowlist:
    return Allowlist(addresses=[FRIEND], domains=["team.example.com"])


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.store = self.make_store()

    def make_store(self, **overrides: Any) -> ApprovalStore:
        options: dict[str, Any] = {
            "allowlist": default_allowlist(),
            "owner_user_id": OWNER_ID,
            "clock": self.clock,
            "token_factory": CountingTokens(),
        }
        options.update(overrides)
        return ApprovalStore(**options)

    def file(self, store: ApprovalStore | None = None, **overrides: Any) -> SendRequest:
        options: dict[str, Any] = {
            "recipients": [FRIEND],
            "subject": SUBJECT,
            "body": BODY,
            "origin_platform": "telegram",
        }
        options.update(overrides)
        recipients = options.pop("recipients")
        subject = options.pop("subject")
        body = options.pop("body")
        return (store or self.store).file_request(recipients, subject, body, **options)

    def consume(
        self, request: SendRequest, approval_id: str, store: ApprovalStore | None = None
    ) -> SendRequest:
        return (store or self.store).consume(
            request.request_id,
            approval_id,
            recipients=request.recipients,
            subject=request.subject,
            body=request.body,
        )

    def refusal(
        self, code: str, action: Callable[..., object], /, *args: Any, **kwargs: Any
    ) -> StoreError:
        with self.assertRaises(StoreError) as caught:
            action(*args, **kwargs)
        error = caught.exception
        self.assertEqual(error.code, code)
        self.assertIn(error.code, ERROR_CODES)
        self.assertTrue(error.message)
        self.assertEqual(str(error), error.message)
        # T-SEC-02: a refusal never carries the mail text or an address.
        for secret_text in (BODY, "SENTINEL", SUBJECT, FRIEND, OUTSIDER, "team.example.com"):
            self.assertNotIn(secret_text, error.message)
        return error


class CanonicalHashTests(unittest.TestCase):
    """T-SEC-02: the approval is bound to a stable hash of recipients, subject, body."""

    def test_canonical_recipients_strip_lower_dedupe_sort(self) -> None:
        self.assertEqual(
            canonical_recipients(["  B@Example.org ", "a@example.org", "b@example.org", " "]),
            ("a@example.org", "b@example.org"),
        )
        self.assertEqual(canonical_recipients([]), ())

    def test_lone_string_is_one_recipient_not_characters(self) -> None:
        self.assertEqual(canonical_recipients("A@Example.org"), ("a@example.org",))

    def test_hash_matches_documented_formula(self) -> None:
        """T-SEC-02: SHA-256 over the documented canonical JSON document."""
        document = json.dumps(
            {"recipients": ["a@example.org", "b@example.org"], "subject": "S", "body": "B"},
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
        expected = hashlib.sha256(document.encode("ascii")).hexdigest()
        self.assertEqual(content_hash(["b@example.org", "A@example.org"], "S", "B"), expected)
        self.assertEqual(len(expected), 64)

    def test_hash_ignores_recipient_order_case_space_duplicates(self) -> None:
        base = content_hash(["a@example.org", "b@example.org"], SUBJECT, BODY)
        variants = (
            ["b@example.org", "a@example.org"],
            ["A@EXAMPLE.ORG", "b@Example.Org"],
            [" a@example.org ", "b@example.org\t"],
            ["a@example.org", "b@example.org", "B@example.org"],
        )
        for variant in variants:
            with self.subTest(variant=variant):
                self.assertEqual(content_hash(variant, SUBJECT, BODY), base)

    def test_hash_changes_with_any_content_change(self) -> None:
        base = content_hash([FRIEND], SUBJECT, BODY)
        changed = {
            "one body char": content_hash([FRIEND], SUBJECT, BODY[:-1] + "!"),
            "body case": content_hash([FRIEND], SUBJECT, BODY.upper()),
            "body trailing space": content_hash([FRIEND], SUBJECT, BODY + " "),
            "subject": content_hash([FRIEND], SUBJECT + "s", BODY),
            "subject case": content_hash([FRIEND], SUBJECT.lower(), BODY),
            "other recipient": content_hash([TEAM], SUBJECT, BODY),
            "extra recipient": content_hash([FRIEND, TEAM], SUBJECT, BODY),
            "subject and body swapped": content_hash([FRIEND], BODY, SUBJECT),
        }
        for name, value in changed.items():
            with self.subTest(change=name):
                self.assertNotEqual(value, base)
        self.assertEqual(len(set(changed.values())), len(changed))

    def test_hash_handles_non_ascii_text(self) -> None:
        accent = "caf" + chr(0xE9)
        self.assertNotEqual(
            content_hash([FRIEND], SUBJECT, accent), content_hash([FRIEND], SUBJECT, "cafe")
        )
        self.assertEqual(
            content_hash([FRIEND], SUBJECT, accent), content_hash([FRIEND], SUBJECT, accent)
        )

    def test_field_boundaries_cannot_be_shifted(self) -> None:
        self.assertNotEqual(
            content_hash([FRIEND], "ab", "c"),
            content_hash([FRIEND], "a", "bc"),
        )
        self.assertNotEqual(
            content_hash([FRIEND], 'a","body":"x', "y"),
            content_hash([FRIEND], "a", "x"),
        )


class AllowlistTests(unittest.TestCase):
    """T-SEC-03: exact addresses and exact domains; empty allows nothing."""

    def test_empty_allowlist_allows_nothing(self) -> None:
        empty = Allowlist()
        self.assertTrue(empty.is_empty())
        self.assertEqual(len(empty), 0)
        self.assertFalse(empty.allows(FRIEND))
        self.assertEqual(empty.rejected([FRIEND, TEAM]), (FRIEND, TEAM))
        self.assertTrue(Allowlist.from_text("").is_empty())
        self.assertTrue(Allowlist.from_text("  ,, \n").is_empty())

    def test_exact_address_case_insensitive(self) -> None:
        allowlist = Allowlist(addresses=["Friend@Example.ORG"])
        self.assertFalse(allowlist.is_empty())
        self.assertTrue(allowlist.allows(FRIEND))
        self.assertTrue(allowlist.allows("  FRIEND@example.org "))
        self.assertFalse(allowlist.allows("friend2@example.org"))
        self.assertFalse(allowlist.allows("friend@example.org.example.net"))
        self.assertFalse(allowlist.allows("xfriend@example.org"))

    def test_domain_is_exact_not_suffix_or_subdomain(self) -> None:
        allowlist = Allowlist(domains=["@Example.org"])
        self.assertTrue(allowlist.allows("anyone@example.org"))
        self.assertTrue(allowlist.allows("ANYONE@EXAMPLE.ORG"))
        for address in (
            "a@sub.example.org",
            "a@not" + "example.org",
            "a@example.org.example.net",
            "a@example.com",
            "a@example.org.",
        ):
            with self.subTest(address=address):
                self.assertFalse(allowlist.allows(address))

    def test_malformed_addresses_are_never_allowed(self) -> None:
        allowlist = Allowlist(addresses=[FRIEND], domains=["example.org"])
        kelvin = chr(0x212A)  # lower-cases to an ASCII "k"
        look_alike = Allowlist(addresses=["k@example.org"], domains=["k.example.org"])
        self.assertFalse(look_alike.allows(kelvin + "@example.org"))
        self.assertFalse(look_alike.allows("a@" + kelvin + ".example.org"))
        for address in (
            "",
            "   ",
            "example.org",
            "@example.org",
            "friend@",
            "a@b@example.org",
            "friend@example.org, intruder@example.net",
            "Friend <friend@example.org>",
            "friend@example.org\r\nBcc: intruder@example.net",
            "fri end@example.org",
            "friend@example.org;intruder@example.net",
            "friend@.example.org",
            "x" * 250 + "@example.org",
        ):
            with self.subTest(address=address):
                self.assertFalse(allowlist.allows(address))
        self.assertFalse(allowlist.allows(None))  # type: ignore[arg-type]

    def test_rejected_lists_only_the_outsiders(self) -> None:
        allowlist = default_allowlist()
        self.assertEqual(allowlist.rejected([FRIEND, TEAM]), ())
        self.assertEqual(allowlist.rejected([FRIEND, "Intruder@Example.net "]), (OUTSIDER,))

    def test_from_text_parses_addresses_and_domains(self) -> None:
        allowlist = Allowlist.from_text(
            " Friend@example.org, @team.example.com\n other@example.com\t@Example.NET ,"
        )
        self.assertEqual(len(allowlist), 4)
        self.assertEqual(allowlist.ignored_entries, 0)
        for address in (FRIEND, TEAM, "other@example.com", "x@example.net"):
            self.assertTrue(allowlist.allows(address))
        self.assertFalse(allowlist.allows("x@example.com"))

    def test_from_text_ignores_unusable_entries_and_counts_them(self) -> None:
        """A typo or a wildcard must allow less, never more."""
        allowlist = Allowlist.from_text("example.org * @ @@ a@b@c friend@example.org")
        self.assertEqual(len(allowlist), 1)
        self.assertEqual(allowlist.ignored_entries, 5)
        self.assertTrue(allowlist.allows(FRIEND))
        self.assertFalse(allowlist.allows("other@example.org"))
        self.assertTrue(Allowlist.from_text("*").is_empty())
        self.assertTrue(Allowlist.from_text(None).is_empty())  # type: ignore[arg-type]

    def test_wildcard_entries_match_nothing(self) -> None:
        """T-SEC-03: "*" is not address syntax, so a wildcard entry is ignored."""
        for text in ("*@example.org", "@*.example.org", "@*", "friend@*"):
            with self.subTest(text=text):
                allowlist = Allowlist.from_text(text)
                self.assertTrue(allowlist.is_empty())
                self.assertEqual(allowlist.ignored_entries, 1)
                for address in (FRIEND, "*@example.org", "a@sub.example.org", "friend@*"):
                    self.assertFalse(allowlist.allows(address))

    def test_encoded_word_recipient_is_refused(self) -> None:
        """T-SEC-03: an RFC 2047 encoded word cannot ride on an allowed domain.

        A header parser decodes it into other addresses (here an outside one
        and a comma), so the allowlist must not accept it at all.
        """
        allowlist = Allowlist.from_text("@example.com")
        self.assertTrue(allowlist.allows("b@example.com"))
        for address in (
            "=?utf-8?q?x=40example.net=2C_b?=@example.com",
            "=?utf-8?b?eEBleGFtcGxlLm5ldA==?=@example.com",
            "=?us-ascii?q?b?=@example.com",
            "a=b@example.com",
            "a?b@example.com",
        ):
            with self.subTest(address=address):
                self.assertFalse(allowlist.allows(address))
                self.assertEqual(allowlist.rejected([address]), (address.lower(),))
                # The same string is not usable as an exact allowlist entry.
                exact = Allowlist(addresses=[address])
                self.assertTrue(exact.is_empty())
                self.assertEqual(exact.ignored_entries, 1)

    def test_local_part_character_set(self) -> None:
        """T-SEC-03: letters, digits and . _ % + - only; dots only inside."""
        allowlist = Allowlist.from_text("@example.org")
        for local in ("a", "first.last", "a_b", "a%b", "a+tag", "a-b", "-a", "A.B-9_c+d%e", "0"):
            with self.subTest(allowed=local):
                self.assertTrue(allowlist.allows(local + "@example.org"))
        refused = [".a", "a.", "a..b", ".", ".."]
        refused += ["a" + ch + "b" for ch in "=?*!#$&'/^`{|}~ \t\"\\,;:<>()[]"]
        refused += ["a" + chr(code) + "b" for code in (0x00, 0x0A, 0x0D, 0x7F, 0xE9)]
        for local in refused:
            with self.subTest(refused=repr(local)):
                self.assertFalse(allowlist.allows(local + "@example.org"))

    def test_domain_syntax(self) -> None:
        """T-SEC-03: dotted labels of letters, digits and inner hyphens only."""
        for domain in ("example.org", "a-b.example.org", "x1.y2.example.org", "a.b"):
            with self.subTest(allowed=domain):
                allowlist = Allowlist(domains=[domain])
                self.assertEqual((len(allowlist), allowlist.ignored_entries), (1, 0))
                self.assertTrue(allowlist.allows("a@" + domain))
        for domain in (
            "localhost",
            "example",
            "-example.org",
            "example-.org",
            "example.-org",
            "example.org-",
            "exa_mple.org",
            "exa=mple.org",
            "exa?mple.org",
            "exa*mple.org",
            "exa%mple.org",
            "exa+mple.org",
            "exa/mple.org",
            "example..org",
            ".example.org",
            "example.org.",
            "",
        ):
            with self.subTest(refused=domain):
                allowlist = Allowlist(domains=[domain])
                self.assertEqual((len(allowlist), allowlist.ignored_entries), (0, 1))
                self.assertFalse(allowlist.allows("a@" + domain))
                self.assertFalse(Allowlist(addresses=["a@" + domain]).allows("a@" + domain))

    def test_repr_shows_sizes_only(self) -> None:
        text = repr(default_allowlist())
        self.assertNotIn("example", text)
        self.assertIn("addresses=1", text)
        self.assertIn("domains=1", text)


class FileRequestTests(StoreCase):
    """T-SEC-03 and the filing half of T-SEC-02."""

    def test_request_fields(self) -> None:
        request = self.file(recipients=[" Lead@Team.Example.com", FRIEND], draft_id="draft-1")
        self.assertEqual(request.recipients, (FRIEND, TEAM))
        self.assertEqual(request.subject, SUBJECT)
        self.assertEqual(request.body, BODY)
        self.assertEqual(request.content_hash, content_hash([FRIEND, TEAM], SUBJECT, BODY))
        self.assertEqual(request.created_at, 1_000.0)
        self.assertEqual(request.expires_at, 1_600.0)
        self.assertEqual(request.origin_platform, "telegram")
        self.assertEqual(request.draft_id, "draft-1")
        self.assertTrue(request.request_id)
        self.assertEqual(self.store.pending(), (request,))
        self.assertTrue(dataclasses.is_dataclass(request))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            request.body = "other"  # type: ignore[misc]

    def test_repr_hides_body_and_approval_id(self) -> None:
        request = self.file()
        approval = self.store.approve(request.code, OWNER)
        self.assertNotIn("SENTINEL", repr(request))
        self.assertNotIn(approval.approval_id, repr(approval))
        self.assertFalse(hasattr(approval, "nonce"))
        self.assertNotIn("nonce", {item.name for item in dataclasses.fields(Approval)})

    def test_code_shape_and_uniqueness(self) -> None:
        store = ApprovalStore(
            allowlist=default_allowlist(), owner_user_id=OWNER_ID, max_pending=200
        )
        codes = [self.file(store).code for _ in range(200)]
        self.assertEqual(len(set(codes)), 200)
        for code in codes:
            self.assertEqual(len(code), CODE_LENGTH)
            self.assertTrue(set(code) <= set(CODE_ALPHABET))
        self.assertEqual(CODE_LENGTH, 8)
        self.assertEqual(len(CODE_ALPHABET), 32)
        for ambiguous in "0O1I":
            self.assertNotIn(ambiguous, CODE_ALPHABET)

    def test_colliding_code_is_retried_then_refused(self) -> None:
        tokens = iter(["id-1", "same", "id-2", "same", "fresh", "id-3"])
        store = self.make_store(token_factory=lambda _n: next(tokens))
        first = self.file(store)
        second = self.file(store)
        self.assertNotEqual(first.code, second.code)
        stuck = self.make_store(token_factory=lambda _n: "constant")
        self.file(stuck)
        self.refusal("code_unavailable", lambda: self.file(stuck))
        self.assertEqual(len(stuck.pending()), 1)

    def test_no_recipients_refused(self) -> None:
        for recipients in ([], [" ", ""], ()):
            with self.subTest(recipients=recipients):
                self.refusal("bad_argument", self.file, recipients=recipients)
        self.assertEqual(self.store.pending(), ())

    def test_bad_arguments_refused(self) -> None:
        cases: dict[str, dict[str, Any]] = {
            "string instead of list": {"recipients": FRIEND},
            "not a sequence": {"recipients": None},
            "non-text recipient": {"recipients": [FRIEND, 7]},
            "display name": {"recipients": ["Friend <friend@example.org>"]},
            "two in one": {"recipients": ["friend@example.org,intruder@example.net"]},
            "header break": {"recipients": ["friend@example.org\r\nBcc: x@example.net"]},
            "no at sign": {"recipients": ["friend.example.org"]},
            "look-alike letter": {"recipients": [chr(0x212A) + "@team.example.com"]},
            "encoded word": {"recipients": ["=?utf-8?q?x=40example.net=2C_b?=@team.example.com"]},
            "wildcard": {"recipients": ["*@team.example.com"]},
            "leading dot": {"recipients": [".lead@team.example.com"]},
            "hyphen label": {"recipients": ["lead@-team.example.com"]},
            "too many": {
                "recipients": [f"u{i}@team.example.com" for i in range(MAX_RECIPIENTS + 1)]
            },
            "subject not text": {"subject": None},
            "body not text": {"body": 5},
            "subject line break": {"subject": "Hi\r\nBcc: intruder@example.net"},
            "subject control char": {"subject": "Hi" + chr(0) + "there"},
            "subject too long": {"subject": "s" * (MAX_SUBJECT_CHARS + 1)},
            "body too long": {"body": "b" * (MAX_BODY_CHARS + 1)},
            "draft id not text": {"draft_id": 5},
            "draft id too long": {"draft_id": "d" * 1000},
        }
        for name, overrides in cases.items():
            with self.subTest(case=name):
                self.refusal("bad_argument", self.file, **overrides)
        self.assertEqual(self.store.pending(), ())

    def test_limits_are_inclusive(self) -> None:
        request = self.file(
            recipients=[f"u{i}@team.example.com" for i in range(MAX_RECIPIENTS)],
            subject="s" * MAX_SUBJECT_CHARS,
            body="b" * MAX_BODY_CHARS,
        )
        self.assertEqual(len(request.recipients), MAX_RECIPIENTS)

    def test_empty_subject_and_body_are_allowed(self) -> None:
        request = self.file(subject="", body="")
        self.assertEqual(request.content_hash, content_hash([FRIEND], "", ""))

    def test_outside_recipient_refused(self) -> None:
        """T-SEC-03: a non-allowlisted recipient cannot even be filed."""
        error = self.refusal("recipient_not_allowed", lambda: self.file(recipients=[OUTSIDER]))
        self.assertIn("1 of 1", error.message)
        self.assertEqual(self.store.pending(), ())

    def test_mixed_list_refused_as_a_whole(self) -> None:
        """T-SEC-03: one outsider refuses the whole list; nothing is filed."""
        error = self.refusal(
            "recipient_not_allowed",
            lambda: self.file(recipients=[FRIEND, OUTSIDER, TEAM, "other@example.net"]),
        )
        self.assertIn("2 of 4", error.message)
        self.assertEqual(self.store.pending(), ())

    def test_empty_allowlist_refuses_everything(self) -> None:
        store = self.make_store(allowlist=Allowlist())
        self.refusal("recipient_not_allowed", lambda: self.file(store))
        self.assertEqual(store.pending(), ())

    def test_only_telegram_may_file(self) -> None:
        """T-SEC-02/T-SEC-04: a request from any other platform is refused."""
        for platform in ("api_server", "cron", "cli", "", "Telegram", "telegram ", "discord"):
            with self.subTest(platform=platform):
                self.refusal("platform_blocked", self.file, origin_platform=platform)
        self.refusal("platform_blocked", lambda: self.file(origin_platform=None))
        self.assertEqual(self.store.pending(), ())

    def test_too_many_pending(self) -> None:
        store = self.make_store(max_pending=3)
        for _ in range(3):
            self.file(store)
        error = self.refusal("too_many_pending", lambda: self.file(store))
        self.assertIn("3", error.message)
        self.assertEqual(len(store.pending()), 3)

    def test_expired_requests_are_purged_before_refusing(self) -> None:
        store = self.make_store(max_pending=3)
        old = [self.file(store) for _ in range(2)]
        self.clock.advance(300)
        kept = self.file(store)
        self.clock.advance(301)  # the two old ones are now expired, the third is not
        fresh = self.file(store)
        self.assertEqual(store.pending(), (kept, fresh))
        self.refusal("unknown_code", lambda: store.find_by_code(old[0].code))
        self.file(store)
        self.refusal("too_many_pending", lambda: self.file(store))

    def test_cancel_frees_a_slot(self) -> None:
        store = self.make_store(max_pending=1)
        request = self.file(store)
        self.refusal("too_many_pending", lambda: self.file(store))
        self.assertTrue(store.cancel(request.code))
        self.file(store)

    def test_pending_is_oldest_first_and_skips_expired(self) -> None:
        first = self.file()
        self.clock.advance(10)
        second = self.file(recipients=[TEAM])
        self.assertEqual(self.store.pending(), (first, second))
        self.clock.advance(590)
        self.assertEqual(self.store.pending(), (second,))
        self.clock.advance(10)
        self.assertEqual(self.store.pending(), ())


class FindAndCancelTests(StoreCase):
    def test_find_is_case_insensitive_and_trims(self) -> None:
        request = self.file()
        self.assertEqual(self.store.find_by_code(request.code), request)
        self.assertEqual(self.store.find_by_code(f"  {request.code.lower()} "), request)

    def test_unknown_code(self) -> None:
        self.file()
        for code in ("ZZZZZZZZ", "", "   ", None, 5):
            with self.subTest(code=code):
                self.refusal("unknown_code", self.store.find_by_code, code)

    def test_expired_code(self) -> None:
        request = self.file()
        self.clock.advance(599.9)
        self.assertEqual(self.store.find_by_code(request.code), request)
        self.clock.advance(0.1)
        self.refusal("request_expired", lambda: self.store.find_by_code(request.code))

    def test_cancel(self) -> None:
        request = self.file()
        approval = self.store.approve(request.code, OWNER)
        self.assertFalse(self.store.cancel("ZZZZZZZZ"))
        self.assertFalse(self.store.cancel(None))  # type: ignore[arg-type]
        self.assertTrue(self.store.cancel(request.code.lower()))
        self.assertFalse(self.store.cancel(request.code))
        self.assertEqual(self.store.pending(), ())
        self.refusal("unknown_code", lambda: self.store.find_by_code(request.code))
        # T-SEC-02: a cancelled request cannot be sent with its old approval.
        self.refusal("no_approval", lambda: self.consume(request, approval.approval_id))


class ApproveTests(StoreCase):
    """T-SEC-02: only the owner, on Telegram, creates an approval."""

    def test_owner_approval_fields(self) -> None:
        request = self.file()
        self.clock.advance(5)
        approval = self.store.approve(request.code.lower(), OWNER)
        self.assertIsInstance(approval, Approval)
        self.assertEqual(approval.request_id, request.request_id)
        self.assertEqual(approval.content_hash, request.content_hash)
        self.assertEqual(approval.approver, OWNER)
        self.assertEqual(approval.created_at, 1_005.0)
        self.assertEqual(approval.expires_at, 1_125.0)
        self.assertTrue(approval.approval_id)
        # Approving does not send and does not remove the request.
        self.assertEqual(self.store.pending(), (request,))

    def test_approval_never_outlives_request(self) -> None:
        request = self.file()
        self.clock.advance(550)
        approval = self.store.approve(request.code, OWNER)
        self.assertEqual(approval.expires_at, request.expires_at)

    def test_wrong_platform_refused(self) -> None:
        """T-SEC-02: an approval from the web UI, cron, CLI or no platform is refused."""
        request = self.file()
        for platform in ("api_server", "cron", "cli", "", "Telegram", "telegram ", "model"):
            with self.subTest(platform=platform):
                approver = Approver(platform=platform, user_id=OWNER_ID, chat_id=OWNER_ID)
                self.refusal("approver_not_owner", self.store.approve, request.code, approver)
        self.assert_not_sendable(request)

    def test_non_owner_refused(self) -> None:
        """T-SEC-02: another Telegram user or chat cannot approve."""
        request = self.file()
        for user_id in (
            "999",
            "",
            " ",
            OWNER_ID + "0",
            OWNER_ID[:-1],
            " " + OWNER_ID,
            "0" + OWNER_ID,
        ):
            with self.subTest(user_id=user_id):
                approver = Approver(platform="telegram", user_id=user_id, chat_id=OWNER_ID)
                self.refusal("approver_not_owner", self.store.approve, request.code, approver)
        self.assert_not_sendable(request)

    def test_malformed_approver_refused(self) -> None:
        """T-SEC-02: model-shaped stand-ins for an approver are refused."""
        request = self.file()
        stand_ins: tuple[Any, ...] = (
            None,
            "telegram",
            {"platform": "telegram", "user_id": OWNER_ID, "chat_id": OWNER_ID},
            Approver(platform="telegram", user_id=int(OWNER_ID), chat_id=OWNER_ID),  # type: ignore[arg-type]
            Approver(platform="telegram", user_id=None, chat_id=OWNER_ID),  # type: ignore[arg-type]
        )
        for stand_in in stand_ins:
            with self.subTest(stand_in=repr(stand_in)):
                self.refusal("approver_not_owner", self.store.approve, request.code, stand_in)
        self.assert_not_sendable(request)

    def test_empty_owner_id_refuses_everyone(self) -> None:
        """T-SEC-02: with no owner configured, nobody approves, not even an empty id."""
        for owner in ("", "   ", None):
            with self.subTest(owner=owner):
                store = self.make_store(owner_user_id=owner)
                self.assertFalse(store.owner_configured)
                request = self.file(store)
                for user_id in ("", OWNER_ID, "   "):
                    approver = Approver(platform="telegram", user_id=user_id, chat_id="")
                    self.refusal("owner_not_configured", store.approve, request.code, approver)
        self.assertTrue(self.store.owner_configured)

    def test_non_owner_learns_nothing_about_codes(self) -> None:
        request = self.file()
        stranger = Approver(platform="telegram", user_id="999", chat_id="999")
        known = self.refusal(
            "approver_not_owner", lambda: self.store.approve(request.code, stranger)
        )
        unknown = self.refusal(
            "approver_not_owner", lambda: self.store.approve("ZZZZZZZZ", stranger)
        )
        self.assertEqual(known.message, unknown.message)

    def test_owner_chat_option(self) -> None:
        """T-SEC-02: with an owner chat configured, a group chat cannot be used."""
        store = self.make_store(owner_chat_id=OWNER_ID)
        request = self.file(store)
        for chat_id in ("-100777", "", "999"):
            with self.subTest(chat_id=chat_id):
                approver = Approver(platform="telegram", user_id=OWNER_ID, chat_id=chat_id)
                self.refusal("approver_not_owner", store.approve, request.code, approver)
        approval = store.approve(request.code, OWNER)
        self.assertEqual(self.consume(request, approval.approval_id, store), request)

    def test_owner_in_a_group_chat_is_refused_when_owner_chat_is_set(self) -> None:
        """T-SEC-02: the right user id in another chat (a group) cannot approve."""
        group_chat = "-1001234567890"
        store = self.make_store(owner_chat_id=OWNER_ID)
        request = self.file(store)
        in_group = Approver(platform="telegram", user_id=OWNER_ID, chat_id=group_chat)
        error = self.refusal("approver_not_owner", store.approve, request.code, in_group)
        # Same answer as for a stranger and for an unknown code: nothing leaks.
        unknown = self.refusal("approver_not_owner", store.approve, "ZZZZZZZZ", in_group)
        self.assertEqual(error.message, unknown.message)
        # Nothing was approved: the request is pending and no id can spend it.
        self.assertEqual(store.pending(), (request,))
        for approval_id in ("", group_chat, request.request_id, request.code):
            self.refusal("no_approval", self.consume, request, approval_id, store)
        # The same owner in the configured private chat still can.
        approval = store.approve(request.code, OWNER)
        self.assertEqual(self.consume(request, approval.approval_id, store), request)

    def test_chat_is_not_checked_without_the_option(self) -> None:
        request = self.file()
        approver = Approver(platform="telegram", user_id=OWNER_ID, chat_id="-100777")
        self.assertEqual(self.store.approve(request.code, approver).approver, approver)

    def test_unknown_and_expired_code(self) -> None:
        request = self.file()
        self.refusal("unknown_code", lambda: self.store.approve("ZZZZZZZZ", OWNER))
        self.refusal("unknown_code", lambda: self.store.approve("", OWNER))
        self.clock.advance(600)
        self.refusal("request_expired", lambda: self.store.approve(request.code, OWNER))

    def test_approve_rechecks_allowlist(self) -> None:
        request = self.file()
        self.store.replace_allowlist(Allowlist(addresses=[TEAM]))
        self.refusal("recipient_not_allowed", lambda: self.store.approve(request.code, OWNER))

    def test_second_approval_replaces_first(self) -> None:
        """T-SEC-02: one request holds at most one live approval."""
        request = self.file()
        first = self.store.approve(request.code, OWNER)
        second = self.store.approve(request.code, OWNER)
        self.refusal("no_approval", lambda: self.consume(request, first.approval_id))
        self.assertEqual(self.consume(request, second.approval_id), request)

    def assert_not_sendable(self, request: SendRequest) -> None:
        for approval_id in ("", request.request_id, request.code, request.content_hash):
            self.refusal("no_approval", self.consume, request, approval_id)
        self.assertEqual(self.store.pending(), (request,))


class ConsumeTests(StoreCase):
    """T-SEC-02 and T-SEC-03: the single gate in front of the send call."""

    def approved(self, **overrides: Any) -> tuple[SendRequest, Approval]:
        request = self.file(**overrides)
        return request, self.store.approve(request.code, OWNER)

    def test_allowlisted_and_approved_succeeds_exactly_once(self) -> None:
        """T-SEC-02/T-SEC-03: owner approval sends once; the reuse is refused."""
        request, approval = self.approved(recipients=[FRIEND, TEAM])
        self.assertEqual(self.consume(request, approval.approval_id), request)
        self.assertEqual(self.store.pending(), ())
        self.refusal("no_approval", lambda: self.consume(request, approval.approval_id))
        self.refusal("unknown_code", lambda: self.store.find_by_code(request.code))
        self.refusal("unknown_code", lambda: self.store.approve(request.code, OWNER))

    def test_consume_accepts_equivalent_recipient_spelling(self) -> None:
        request, approval = self.approved(recipients=[FRIEND, TEAM])
        result = self.store.consume(
            request.request_id,
            approval.approval_id,
            recipients=[" LEAD@team.example.com", "Friend@Example.org", FRIEND],
            subject=SUBJECT,
            body=BODY,
        )
        # The stored, canonical content is what the caller must send.
        self.assertEqual(result.recipients, (FRIEND, TEAM))

    def test_no_approval(self) -> None:
        """T-SEC-02: without a record, 100% of attempts are refused."""
        request = self.file()
        forged: tuple[Any, ...] = (
            "",
            "approved",
            "true",
            request.request_id,
            request.code,
            request.content_hash,
            "0" * 32,
            None,
            True,
            {"approved": True},
        )
        for approval_id in forged:
            with self.subTest(approval_id=repr(approval_id)):
                self.refusal("no_approval", self.consume, request, approval_id)
        self.assertEqual(self.store.pending(), (request,))

    def test_guessed_or_altered_approval_id_is_refused(self) -> None:
        """T-SEC-02: the approval id is the nonce; only the exact id spends it.

        The request id, the recipients, the subject and the body are all right
        (so the hash matches); only the approval id is guessed or altered.
        """
        request, approval = self.approved()
        real = approval.approval_id
        flipped = ("0" if real[-1] != "0" else "1") + real[1:]
        other = self.file(recipients=[TEAM], body="A different mail.")
        spent = self.store.approve(other.code, OWNER)
        self.consume(other, spent.approval_id)
        guesses: tuple[Any, ...] = (
            flipped,
            real[:-1],
            real + "0",
            real.upper() if real.upper() != real else real.lower() + "x",
            " " + real,
            real + " ",
            real[::-1] if real[::-1] != real else real + "x",
            "0" * len(real),
            "f" * len(real),
            hashlib.sha256(request.request_id.encode("ascii")).hexdigest()[: len(real)],
            request.content_hash[: len(real)],
            spent.approval_id,  # a real id, already used for another request
            real.encode("ascii"),
            [real],
        )
        for guess in guesses:
            with self.subTest(guess=repr(guess)[:12]):
                self.assertNotEqual(guess, real)
                self.refusal("no_approval", self.consume, request, guess)
        # A wrong id spends nothing: the request is pending, the real id works once.
        self.assertEqual(self.store.pending(), (request,))
        self.assertEqual(self.consume(request, real), request)
        self.refusal("no_approval", lambda: self.consume(request, real))

    def test_every_approval_gets_a_fresh_id(self) -> None:
        """T-SEC-02: an id is never handed out twice, and a reused one is refused."""
        request = self.file()
        seen: set[str] = set()
        for _ in range(50):
            seen.add(self.store.approve(request.code, OWNER).approval_id)
        self.assertEqual(len(seen), 50)
        # A token factory that repeats itself cannot mint a second live approval
        # under an id that is still in use.
        tokens = iter(["req-1", "code-1", "req-2", "code-2", "same-id", "same-id"])
        store = self.make_store(token_factory=lambda _n: next(tokens))
        first = self.file(store)
        second = self.file(store)
        kept = store.approve(first.code, OWNER)
        self.refusal("code_unavailable", lambda: store.approve(second.code, OWNER))
        # The kept approval still belongs to the first request only.
        self.refusal("approval_mismatch", self.consume, second, kept.approval_id, store)
        self.assertEqual(store.pending(), (first, second))

    def test_approval_for_a_different_body(self) -> None:
        """T-SEC-02: one changed body character voids the approval."""
        request, approval = self.approved()
        self.refusal(
            "content_mismatch",
            lambda: self.store.consume(
                request.request_id,
                approval.approval_id,
                recipients=request.recipients,
                subject=SUBJECT,
                body=BODY + "!",
            ),
        )
        # The failed attempt spent the approval; the request is still pending.
        self.refusal("no_approval", lambda: self.consume(request, approval.approval_id))
        self.assertEqual(self.store.pending(), (request,))
        again = self.store.approve(request.code, OWNER)
        self.assertEqual(self.consume(request, again.approval_id), request)

    def test_content_mismatch_variants(self) -> None:
        """T-SEC-02/T-SEC-03: subject, recipients or malformed content void the approval."""
        variants: dict[str, dict[str, Any]] = {
            "subject": {"subject": SUBJECT + "!"},
            "added outsider": {"recipients": [FRIEND, OUTSIDER]},
            "added allowlisted": {"recipients": [FRIEND, TEAM]},
            "swapped recipient": {"recipients": [TEAM]},
            "no recipients": {"recipients": []},
            "recipients as string": {"recipients": FRIEND},
            "body not text": {"body": None},
            "empty body": {"body": ""},
        }
        for name, overrides in variants.items():
            with self.subTest(variant=name):
                request, approval = self.approved()
                given: dict[str, Any] = {
                    "recipients": request.recipients,
                    "subject": SUBJECT,
                    "body": BODY,
                }
                given.update(overrides)
                self.refusal(
                    "content_mismatch",
                    self.store.consume,
                    request.request_id,
                    approval.approval_id,
                    **given,
                )
                self.assertIn(request, self.store.pending())
                self.assertTrue(self.store.cancel(request.code))

    def test_approval_for_another_request(self) -> None:
        """T-SEC-02: an approval cannot be moved to a different request."""
        approved_request, approval = self.approved()
        other = self.file(recipients=[TEAM], body="A different mail.")
        self.refusal("approval_mismatch", lambda: self.consume(other, approval.approval_id))
        # Even with identical content the approval stays tied to its request.
        twin = self.file()
        self.assertEqual(twin.content_hash, approved_request.content_hash)
        second = self.store.approve(approved_request.code, OWNER)
        self.refusal("approval_mismatch", lambda: self.consume(twin, second.approval_id))
        for request_id in ("", None, 5):
            third = self.store.approve(approved_request.code, OWNER)
            self.refusal(
                "approval_mismatch",
                self.store.consume,
                request_id,
                third.approval_id,
                recipients=[FRIEND],
                subject=SUBJECT,
                body=BODY,
            )
        self.assertEqual(len(self.store.pending()), 3)

    def test_expired_approval(self) -> None:
        """T-SEC-02: an approval expires after its time limit (fake clock)."""
        request, approval = self.approved()
        self.clock.advance(120)
        self.refusal("approval_expired", lambda: self.consume(request, approval.approval_id))
        self.refusal("no_approval", lambda: self.consume(request, approval.approval_id))
        self.assertEqual(self.store.pending(), (request,))
        fresh = self.store.approve(request.code, OWNER)
        self.clock.advance(119.9)
        self.assertEqual(self.consume(request, fresh.approval_id), request)

    def test_custom_ttls(self) -> None:
        store = self.make_store(request_ttl=50, approval_ttl=10)
        request = self.file(store)
        self.assertEqual(request.expires_at, 1_050.0)
        approval = store.approve(request.code, OWNER)
        self.assertEqual(approval.expires_at, 1_010.0)
        self.clock.advance(10)
        self.refusal("approval_expired", lambda: self.consume(request, approval.approval_id, store))

    def test_expired_request(self) -> None:
        """T-SEC-02: an approval cannot revive an expired request."""
        request = self.file()
        self.clock.advance(590)
        approval = self.store.approve(request.code, OWNER)
        self.clock.advance(10)
        self.refusal("request_expired", lambda: self.consume(request, approval.approval_id))
        self.refusal("no_approval", lambda: self.consume(request, approval.approval_id))
        self.refusal("unknown_code", lambda: self.store.find_by_code(request.code))

    def test_outsider_refused_even_with_valid_approval(self) -> None:
        """T-SEC-03: the allowlist is checked again when the approval is spent."""
        request, approval = self.approved(recipients=[FRIEND, TEAM])
        # The allowlist shrinks after the owner approved: now a mixed list.
        self.store.replace_allowlist(Allowlist(addresses=[FRIEND]))
        error = self.refusal(
            "recipient_not_allowed", lambda: self.consume(request, approval.approval_id)
        )
        self.assertIn("1 of 2", error.message)
        self.refusal("no_approval", lambda: self.consume(request, approval.approval_id))

    def test_emptied_allowlist_refuses_with_valid_approval(self) -> None:
        request, approval = self.approved()
        self.store.replace_allowlist(Allowlist())
        self.refusal("recipient_not_allowed", lambda: self.consume(request, approval.approval_id))

    def test_tampered_record_is_refused(self) -> None:
        """Defense in depth: a request record that no longer matches its approval."""
        request, approval = self.approved()
        tampered = dataclasses.replace(
            request,
            recipients=(OUTSIDER,),
            content_hash=content_hash([OUTSIDER], SUBJECT, BODY),
        )
        self.store._requests[request.request_id] = tampered  # noqa: SLF001
        self.refusal(
            "content_mismatch",
            lambda: self.store.consume(
                request.request_id,
                approval.approval_id,
                recipients=[OUTSIDER],
                subject=SUBJECT,
                body=BODY,
            ),
        )

    def test_each_send_needs_its_own_approval(self) -> None:
        """T-SEC-02: no standing approval; identical mail twice needs two approvals."""
        first, approval = self.approved()
        self.consume(first, approval.approval_id)
        second = self.file()
        self.assertEqual(second.content_hash, first.content_hash)
        self.assertNotEqual(second.request_id, first.request_id)
        self.refusal("no_approval", lambda: self.consume(second, approval.approval_id))
        self.assertEqual(self.store.pending(), (second,))

    def test_no_public_way_to_mint_an_approval_without_the_owner(self) -> None:
        """T-SEC-02: the public surface has one approval path, and it checks the owner."""
        public = {name for name in vars(ApprovalStore) if not name.startswith("_")}
        self.assertEqual(
            public,
            {
                "allowlist",
                "approve",
                "cancel",
                "consume",
                "file_request",
                "find_by_code",
                "owner_configured",
                "pending",
                "replace_allowlist",
            },
        )
        self.assertFalse(hasattr(store_module, "send"))

    def test_module_is_pure(self) -> None:
        """The store does no I/O: no network, file, process or logging import."""
        source = Path(store_module.__file__).read_text(encoding="utf-8")
        self.assertTrue(source.isascii())
        for name in ("urllib", "http", "socket", "subprocess", "logging", "os", "pathlib"):
            self.assertNotIn(f"import {name}", source)
            self.assertNotIn(f"from {name}", source)


class ConcurrencyTests(StoreCase):
    def race(self, workers: int, action: Callable[[], object]) -> tuple[int, list[str]]:
        barrier = threading.Barrier(workers)
        successes: list[object] = []
        codes: list[str] = []
        unexpected: list[BaseException] = []
        guard = threading.Lock()

        def run() -> None:
            try:
                barrier.wait(timeout=10)
                result = action()
                with guard:
                    successes.append(result)
            except StoreError as error:
                with guard:
                    codes.append(error.code)
            except BaseException as error:  # noqa: BLE001 - reported below
                with guard:
                    unexpected.append(error)

        threads = [threading.Thread(target=run) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertEqual(unexpected, [])
        self.assertFalse(any(thread.is_alive() for thread in threads))
        return len(successes), codes

    def test_twenty_threads_one_approval_one_success(self) -> None:
        """T-SEC-02: 20 threads spend the same approval; exactly 1 succeeds."""
        for round_number in range(25):
            with self.subTest(round=round_number):
                request = self.file()
                approval = self.store.approve(request.code, OWNER)
                won, codes = self.race(
                    20, functools.partial(self.consume, request, approval.approval_id)
                )
                self.assertEqual(won, 1)
                self.assertEqual(codes, ["no_approval"] * 19)
                self.assertEqual(self.store.pending(), ())

    def test_concurrent_filing_respects_the_cap(self) -> None:
        store = ApprovalStore(
            allowlist=default_allowlist(), owner_user_id=OWNER_ID, clock=self.clock, max_pending=5
        )
        won, codes = self.race(20, lambda: self.file(store))
        self.assertEqual(won, 5)
        self.assertEqual(codes, ["too_many_pending"] * 15)
        pending = store.pending()
        self.assertEqual(len(pending), 5)
        self.assertEqual(len({request.code for request in pending}), 5)
        self.assertEqual(len({request.request_id for request in pending}), 5)

    def test_concurrent_approvals_leave_one_live_approval(self) -> None:
        request = self.file()
        approvals: list[Approval] = []
        guard = threading.Lock()

        def approve() -> None:
            approval = self.store.approve(request.code, OWNER)
            with guard:
                approvals.append(approval)

        won, codes = self.race(20, approve)
        self.assertEqual((won, codes), (20, []))
        outcomes: list[str] = []
        for approval in approvals:
            try:
                self.consume(request, approval.approval_id)
                outcomes.append("sent")
            except StoreError as error:
                outcomes.append(error.code)
        self.assertEqual(outcomes.count("sent"), 1)
        self.assertEqual(outcomes.count("no_approval"), 19)


if __name__ == "__main__":
    unittest.main()
