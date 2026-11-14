"""Bucket client, settings and log tests for the state sync component.

``GcsBucket`` is exercised over real HTTP against ``FakeGcsServer`` (a labelled
test double on 127.0.0.1). Nothing here contacts Cloud Storage or a metadata
server.
"""

from __future__ import annotations

import io
import json
import os
import socket
import tempfile
import threading
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path

from a3_state.bucket import (
    Bucket,
    BucketError,
    BucketUnavailable,
    GcsBucket,
    HttpResponse,
    MetadataTokenProvider,
    ObjectNotFound,
    PreconditionFailed,
    default_transport,
    make_user_agent,
    open_bucket,
)
from a3_state.config import (
    DEFAULT_GCS_ENDPOINT,
    DEFAULT_METADATA_ENDPOINT,
    DEFAULTS,
    default_runtime_dir,
    load_settings,
)
from a3_state.logs import ALLOWED_FIELDS, KINDS, MAX_STRING_CHARS, JsonLogger

from . import fakes


def free_port() -> int:
    """A port that was free a moment ago; connecting to it is refused."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class ServerCase(unittest.TestCase):
    """A fake server and a client with a recording sleep (no real backoff wait)."""

    def setUp(self) -> None:
        self.server = fakes.FakeGcsServer(page_size=2).start()
        self.addCleanup(self.server.stop)
        self.sleeps: list[float] = []
        self.tokens = MetadataTokenProvider(self.server.url)
        self.bucket = self.make_bucket()

    def make_bucket(self, role: str = "cli", attempts: int = 3) -> GcsBucket:
        return GcsBucket(
            self.server.bucket,
            self.server.url,
            self.tokens,
            None,
            5.0,
            make_user_agent(role),
            sleep=self.sleeps.append,
            attempts=attempts,
        )


class GcsBucketTests(ServerCase):
    def test_put_get_exists_delete_round_trip(self) -> None:
        payload = bytes(range(256)) * 3
        self.assertFalse(self.bucket.exists("state/blobs/abc"))
        self.bucket.put("state/blobs/abc", payload)
        self.assertTrue(self.bucket.exists("state/blobs/abc"))
        self.assertEqual(self.bucket.get("state/blobs/abc"), payload)
        self.assertEqual(self.server.get_object("state/blobs/abc"), payload)
        self.bucket.delete("state/blobs/abc")
        self.assertFalse(self.bucket.exists("state/blobs/abc"))
        self.assertEqual(self.server.object_names(), ())

    def test_empty_object_and_overwrite(self) -> None:
        self.bucket.put("state/empty", b"")
        self.assertEqual(self.bucket.get("state/empty"), b"")
        self.bucket.put("state/empty", b"second")
        self.assertEqual(self.bucket.get("state/empty"), b"second")

    def test_object_names_are_quoted_whole(self) -> None:
        names = ["state/a b/c+d", "state/pct%2Fname", "state/q?x=1&y=2", "state/hash#frag"]
        for index, name in enumerate(names):
            with self.subTest(name=name):
                self.bucket.put(name, str(index).encode("ascii"), create_only=True)
                self.assertEqual(self.bucket.get(name), str(index).encode("ascii"))
                self.assertTrue(self.bucket.exists(name))
        self.assertEqual(sorted(self.server.object_names()), sorted(names))
        for name in names:
            self.bucket.delete(name)
        self.assertEqual(self.server.object_names(), ())

    def test_list_reads_every_page_sorted_and_filters_by_prefix(self) -> None:
        for index in (4, 0, 6, 2, 5, 1, 3):
            self.bucket.put(f"state/snapshots/s{index}", b"x" * index)
        self.bucket.put("state/blobs/other", b"zz")
        self.bucket.put("other/snapshots/s9", b"zz")
        self.server.clear_requests()
        listed = self.bucket.list("state/snapshots/")
        self.assertEqual(
            [item.name for item in listed], [f"state/snapshots/s{i}" for i in range(7)]
        )
        self.assertEqual([item.size for item in listed], list(range(7)))
        self.assertTrue(all(item.generation and item.updated for item in listed))
        pages = [item for item in self.server.requests() if item.method == "GET"]
        self.assertEqual(len(pages), 4, "7 objects in pages of 2 need 4 list requests")
        self.assertEqual(self.bucket.list("state/none/"), [])

    def test_create_only_second_write_raises_precondition_failed(self) -> None:
        self.bucket.put("state/markers/job/slot.claim", b"first", create_only=True)
        with self.assertRaises(PreconditionFailed):
            self.bucket.put("state/markers/job/slot.claim", b"second", create_only=True)
        self.assertEqual(self.server.get_object("state/markers/job/slot.claim"), b"first")
        statuses = [item.status for item in self.server.write_requests()]
        self.assertEqual(statuses, [200, 412])
        self.assertEqual(self.sleeps, [], "a 412 is an answer, not a reason to retry")

    def test_missing_object_get_raises_and_delete_is_quiet(self) -> None:
        with self.assertRaises(ObjectNotFound):
            self.bucket.get("state/blobs/missing")
        self.bucket.delete("state/blobs/missing")
        self.assertFalse(self.bucket.exists("state/blobs/missing"))

    def test_server_errors_then_success_within_the_retry_budget(self) -> None:
        for status in (500, 503, 429):
            with self.subTest(status=status):
                self.sleeps.clear()
                self.server.fail_requests(2, status)
                self.bucket.put(f"state/retry-{status}", b"ok")
                self.assertEqual(self.server.get_object(f"state/retry-{status}"), b"ok")
                self.assertEqual(len(self.sleeps), 2)
                self.assertLess(self.sleeps[0], self.sleeps[1])

    def test_retry_budget_is_bounded(self) -> None:
        self.server.fail_requests(3, 503)
        self.server.clear_requests()
        with self.assertRaises(BucketUnavailable):
            self.bucket.get("state/x")
        attempts = [item for item in self.server.requests() if item.path != fakes.TOKEN_PATH]
        self.assertEqual([item.status for item in attempts], [503, 503, 503])
        self.assertEqual(len(self.sleeps), 2)

    def test_forbidden_is_unavailable_without_retry(self) -> None:
        self.server.fail_requests(1, 403)
        with self.assertRaises(BucketUnavailable):
            self.bucket.put("state/x", b"1")
        self.assertEqual(self.sleeps, [])

    def test_unexpected_status_is_a_bucket_error(self) -> None:
        self.server.fail_requests(1, 400)
        with self.assertRaises(BucketError) as caught:
            self.bucket.put("state/x", b"1")
        self.assertNotIsInstance(caught.exception, BucketUnavailable)

    def test_server_down_raises_bucket_unavailable_for_every_operation(self) -> None:
        self.bucket.put("state/x", b"1")
        self.server.stop()
        operations: dict[str, Callable[[], object]] = {
            "put": lambda: self.bucket.put("state/y", b"2"),
            "get": lambda: self.bucket.get("state/x"),
            "list": lambda: self.bucket.list("state/"),
            "delete": lambda: self.bucket.delete("state/x"),
            "exists": lambda: self.bucket.exists("state/x"),
        }
        for name, call in operations.items():
            with self.subTest(operation=name):
                with self.assertRaises(BucketUnavailable):
                    call()

    def test_unavailable_switch_then_recovery(self) -> None:
        self.server.set_unavailable(True)
        with self.assertRaises(BucketUnavailable):
            self.bucket.list("state/")
        self.server.set_unavailable(False)
        self.assertEqual(self.bucket.list("state/"), [])

    def test_create_only_retry_after_a_lost_answer_is_success_when_bytes_match(self) -> None:
        # The first attempt stores the object and its answer is lost (503); the
        # retry is refused with 412; the stored bytes are ours, so it succeeded.
        self.server.fail_requests(1, 503, methods=("POST",), commit=True)
        self.bucket.put("state/blobs/abc", b"same bytes", create_only=True)
        self.assertEqual(self.server.get_object("state/blobs/abc"), b"same bytes")
        self.assertEqual([item.status for item in self.server.write_requests()], [503, 412])

    def test_create_only_retry_onto_different_bytes_still_fails(self) -> None:
        self.server.put_object("state/markers/j/s.claim", b"someone else")
        self.server.fail_requests(1, 503, methods=("POST",))
        with self.assertRaises(PreconditionFailed):
            self.bucket.put("state/markers/j/s.claim", b"mine", create_only=True)
        self.assertEqual(self.server.get_object("state/markers/j/s.claim"), b"someone else")

    def test_every_request_carries_the_role_user_agent(self) -> None:
        bucket = self.make_bucket(role="sync")
        bucket.put("state/a", b"1")
        bucket.get("state/a")
        bucket.list("state/")
        bucket.exists("state/a")
        bucket.delete("state/a")
        expected = f"a3-state/sync/{os.getpid()}"
        self.assertEqual(bucket.user_agent, expected)
        object_requests = [r for r in self.server.requests() if r.path != fakes.TOKEN_PATH]
        self.assertEqual(len(object_requests), 5)
        self.assertEqual({item.user_agent for item in object_requests}, {expected})
        self.assertEqual(make_user_agent("Bad Role/../x"), f"a3-state/bad-role----x/{os.getpid()}")

    def test_rejected_token_is_dropped_and_fetched_again(self) -> None:
        self.bucket.put("state/a", b"1")
        self.assertEqual(self.server.token_requests, 1)
        self.server.fail_requests(1, 401)
        self.assertEqual(self.bucket.get("state/a"), b"1")
        self.assertEqual(self.server.token_requests, 2)

    def test_request_without_the_token_is_refused(self) -> None:
        class WrongToken:
            def token(self) -> str:
                return "not-the-sentinel"

            def invalidate(self) -> None:
                return

        bucket = GcsBucket(
            self.server.bucket, self.server.url, WrongToken(), None, 5.0, "a3-state/t/1",
            sleep=self.sleeps.append,
        )  # fmt: skip
        with self.assertRaises(BucketUnavailable):
            bucket.put("state/a", b"1")
        self.assertEqual(self.server.object_names(), ())
        self.assertEqual({item.status for item in self.server.requests()}, {401})

    def test_empty_bucket_name_never_builds_a_request(self) -> None:
        bucket = GcsBucket("", self.server.url, self.tokens, None, 5.0, "a3-state/t/1")
        with self.assertRaises(BucketUnavailable):
            bucket.put("state/a", b"1")
        with self.assertRaises(BucketUnavailable):
            bucket.list("state/")
        self.assertEqual(self.server.requests(), [])

    def test_redirect_is_not_followed(self) -> None:
        other = fakes.FakeGcsServer().start()
        self.addCleanup(other.stop)
        self.bucket.put("state/a", b"1")
        other.put_object("state/a", b"from the other host")
        location = f"{other.url}/storage/v1/b/{other.bucket}/o/state%2Fa?alt=media"
        self.server.fail_requests(1, 302, location=location)
        with self.assertRaises(BucketError):
            self.bucket.get("state/a")
        self.assertEqual(other.requests(), [], "the token must not travel to another host")

    def test_default_transport_refuses_other_schemes(self) -> None:
        with self.assertRaises(BucketUnavailable):
            default_transport("GET", "file:///etc/hosts", {}, None, 1.0)

    def test_unreadable_listing_is_unavailable(self) -> None:
        def transport(
            method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
        ) -> HttpResponse:
            return HttpResponse(200, {}, b"<html>not json</html>")

        bucket = GcsBucket("b-name", "http://127.0.0.1:1", self.tokens, transport, 1.0, "ua")
        with self.assertRaises(BucketUnavailable):
            bucket.list("state/")


class SecretHygieneTests(ServerCase):
    def test_token_never_appears_in_exceptions_reprs_or_logs(self) -> None:
        stream = io.StringIO()
        logger = JsonLogger(stream)
        texts: list[str] = [repr(self.tokens), repr(self.bucket), str(self.bucket)]
        self.bucket.put("state/a", b"1")
        texts.append(repr(self.tokens))
        failures = [
            lambda: self.server.fail_requests(3, 500),
            lambda: self.server.fail_requests(1, 403),
            lambda: self.server.fail_requests(1, 400),
            lambda: self.server.fail_requests(1, 412),
            lambda: self.server.fail_requests(1, 404),
            lambda: self.server.fail_requests(1, 302, location="http://127.0.0.1:1/x"),
            self.server.stop,
        ]
        for arrange in failures:
            arrange()
            for call in (
                lambda: self.bucket.put("state/b", b"2", create_only=True),
                lambda: self.bucket.get("state/a"),
                lambda: self.bucket.list("state/"),
            ):
                try:
                    call()
                except BucketError as error:
                    texts.extend([str(error), repr(error), repr(error.__cause__)])
                    texts.append(repr(error.__context__))
                    logger.emit("sync", event="call", error=str(error), reason=repr(error))
            self.server.clear_faults()
        self.assertGreater(len(texts), 20)
        self.assertNotIn(fakes.TOKEN_SENTINEL, "\n".join(texts))
        self.assertNotIn(fakes.TOKEN_SENTINEL, stream.getvalue())
        self.assertNotIn("Bearer", stream.getvalue())


class MetadataTokenProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = fakes.FakeGcsServer(token_lifetime_seconds=600).start()
        self.addCleanup(self.server.stop)
        self.clock = fakes.ManualClock(100.0)

    def test_token_is_cached_until_sixty_seconds_before_expiry(self) -> None:
        provider = MetadataTokenProvider(self.server.url, None, self.clock)
        for _ in range(3):
            self.assertEqual(provider.token(), fakes.TOKEN_SENTINEL)
        self.assertEqual(self.server.token_requests, 1)
        self.clock.advance(539.0)
        provider.token()
        self.assertEqual(self.server.token_requests, 1, "still inside the cached lifetime")
        self.clock.advance(2.0)
        provider.token()
        self.assertEqual(self.server.token_requests, 2, "refreshed 60 s before expiry")

    def test_invalidate_forces_a_new_request(self) -> None:
        provider = MetadataTokenProvider(self.server.url, None, self.clock)
        provider.token()
        provider.invalidate()
        provider.token()
        self.assertEqual(self.server.token_requests, 2)

    def test_request_sends_the_metadata_flavor_header(self) -> None:
        seen: list[dict[str, str]] = []

        def transport(
            method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
        ) -> HttpResponse:
            seen.append(dict(headers))
            return default_transport(method, url, headers, body, timeout)

        MetadataTokenProvider(self.server.url, transport, self.clock).token()
        self.assertEqual(seen[0].get("Metadata-Flavor"), "Google")
        self.assertNotIn("Authorization", seen[0])

    def test_failures_raise_bucket_unavailable(self) -> None:
        def answer(status: int, body: bytes) -> MetadataTokenProvider:
            def transport(
                method: str, url: str, headers: Mapping[str, str], data: bytes | None, wait: float
            ) -> HttpResponse:
                return HttpResponse(status, {}, body)

            return MetadataTokenProvider("http://127.0.0.1:1", transport, self.clock)

        def raising(
            method: str, url: str, headers: Mapping[str, str], data: bytes | None, wait: float
        ) -> HttpResponse:
            raise RuntimeError("boom")

        cases = {
            "status": answer(500, b"{}"),
            "not json": answer(200, b"<html>"),
            "not an object": answer(200, b"[1]"),
            "no token": answer(200, b'{"expires_in": 60}'),
            "empty token": answer(200, b'{"access_token": "  "}'),
            "transport raises": MetadataTokenProvider("http://127.0.0.1:1", raising, self.clock),
            "refused": MetadataTokenProvider(f"http://127.0.0.1:{free_port()}", None, self.clock),
        }
        for name, provider in cases.items():
            with self.subTest(case=name):
                with self.assertRaises(BucketUnavailable):
                    provider.token()

    def test_a_failed_fetch_is_not_cached(self) -> None:
        provider = MetadataTokenProvider(self.server.url, None, self.clock)
        self.server.set_unavailable(True)
        with self.assertRaises(BucketUnavailable):
            provider.token()
        self.server.set_unavailable(False)
        self.assertEqual(provider.token(), fakes.TOKEN_SENTINEL)


class OpenBucketTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_no_bucket_configured_gives_none(self) -> None:
        settings = fakes.make_settings(self.tmp / "home", self.tmp / "run", bucket="")
        self.assertFalse(settings.bucket_configured)
        self.assertIsNone(open_bucket(settings, "cli"))

    def test_configured_bucket_works_end_to_end(self) -> None:
        server = fakes.FakeGcsServer().start()
        self.addCleanup(server.stop)
        settings = fakes.make_settings(self.tmp / "home", self.tmp / "run", server.env())
        self.assertEqual(settings.problems, ())
        bucket: Bucket | None = open_bucket(settings, "restore")
        assert bucket is not None
        bucket.put("state/a", b"1", create_only=True)
        self.assertEqual(bucket.get("state/a"), b"1")
        agents = {item.user_agent for item in server.requests()}
        self.assertEqual(agents, {f"a3-state/restore/{os.getpid()}"})


class SettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = {"HERMES_HOME": str(self.tmp / "home")}

    def test_defaults(self) -> None:
        settings = load_settings(self.base)
        self.assertEqual(settings.problems, ())
        self.assertEqual(settings.bucket, "")
        self.assertEqual(settings.prefix, "state")
        self.assertEqual(settings.home, self.tmp / "home")
        self.assertEqual(settings.runtime_dir, default_runtime_dir())
        self.assertEqual(settings.spool_dir, default_runtime_dir() / "spool")
        self.assertEqual(settings.socket_path, default_runtime_dir() / "a3-state.sock")
        self.assertEqual(settings.poll_seconds, 2.0)
        self.assertEqual(settings.min_interval_seconds, 15.0)
        self.assertEqual(settings.max_interval_seconds, 300.0)
        self.assertEqual(settings.shutdown_timeout_seconds, 30.0)
        self.assertEqual(settings.restore_wait_seconds, 60.0)
        self.assertEqual(
            settings.restore_record_path, default_runtime_dir() / "restore-result.json"
        )
        self.assertEqual(settings.http_timeout_seconds, 20.0)
        self.assertEqual(settings.keep_snapshots, 20)
        self.assertEqual(settings.extra_files, ())
        self.assertEqual(settings.gcs_endpoint, DEFAULT_GCS_ENDPOINT)
        self.assertEqual(settings.metadata_endpoint, DEFAULT_METADATA_ENDPOINT)
        self.assertEqual(set(DEFAULTS) - {"HERMES_HOME", "GCS_BUCKET"}, {
            name for name in DEFAULTS if name.startswith("A3_STATE_")
        })  # fmt: skip

    def test_bucket_falls_back_to_gcs_bucket(self) -> None:
        self.assertEqual(load_settings({**self.base, "GCS_BUCKET": "fallback-bucket"}).bucket,
                         "fallback-bucket")  # fmt: skip
        both = {**self.base, "GCS_BUCKET": "fallback-bucket", "A3_STATE_BUCKET": "main-bucket"}
        self.assertEqual(load_settings(both).bucket, "main-bucket")
        self.assertEqual(load_settings({**self.base, "A3_STATE_BUCKET": "gs://my-bucket/"}).bucket,
                         "my-bucket")  # fmt: skip

    def test_bad_bucket_name_means_no_bucket(self) -> None:
        for raw in ("Has Space", "a/b", "../x", "UPPER", "q"):
            with self.subTest(raw=raw):
                settings = load_settings({**self.base, "A3_STATE_BUCKET": raw})
                self.assertEqual(settings.bucket, "")
                self.assertEqual(len(settings.problems), 1)
                self.assertNotIn(raw, settings.problems[0])

    def test_prefix_validation(self) -> None:
        for good in ("state", "a/b-c_d.e", "team1/state"):
            with self.subTest(good=good):
                settings = load_settings({**self.base, "A3_STATE_PREFIX": good})
                self.assertEqual((settings.prefix, settings.problems), (good, ()))
        for bad in ("/state", "state/", "a/../b", "a//b", "a b", "", "a/./b", "x?y"):
            with self.subTest(bad=bad):
                settings = load_settings({**self.base, "A3_STATE_PREFIX": bad})
                self.assertEqual(settings.prefix, "state")
                self.assertEqual(len(settings.problems), 1)

    def test_endpoint_override_accepts_only_default_or_http_loopback(self) -> None:
        accepted = ("http://127.0.0.1:8123", "http://localhost:9000", "http://[::1]:9000",
                    "http://127.0.0.1:8123/")  # fmt: skip
        for name in ("A3_STATE_GCS_ENDPOINT", "A3_STATE_METADATA_ENDPOINT"):
            for value in accepted:
                with self.subTest(name=name, accepted=value):
                    settings = load_settings({**self.base, name: value})
                    self.assertEqual(settings.problems, ())
                    chosen = settings.gcs_endpoint if "GCS" in name else settings.metadata_endpoint
                    self.assertEqual(chosen, value.rstrip("/"))
            rejected = (
                "https://storage.example.com",
                "http://storage.example.com",
                "https://127.0.0.1:8123",
                "http://127.0.0.1.example.com",
                "http://user" + "@" + "127.0.0.1:8123",
                "http://127.0.0.1:8123/path",
                "http://127.0.0.1:8123?x=1",
                "http://169.254.169.254",
                "ftp://127.0.0.1",
                "not a url",
                "",
            )
            for value in rejected:
                with self.subTest(name=name, rejected=value):
                    settings = load_settings({**self.base, name: value})
                    chosen = settings.gcs_endpoint if "GCS" in name else settings.metadata_endpoint
                    self.assertEqual(chosen, DEFAULTS[name], "the default is kept")
                    self.assertEqual(len(settings.problems), 1)
                    self.assertTrue(settings.problems[0].startswith(name + ":"))
                    if value:
                        self.assertNotIn(value, settings.problems[0])

    def test_runtime_dir_inside_home_falls_back_to_the_default(self) -> None:
        inside = self.tmp / "home" / "runtime"
        settings = load_settings({**self.base, "A3_STATE_RUNTIME_DIR": str(inside)})
        self.assertEqual(settings.runtime_dir, default_runtime_dir())
        self.assertEqual(len(settings.problems), 1)
        outside = self.tmp / "run"
        settings = load_settings({**self.base, "A3_STATE_RUNTIME_DIR": str(outside)})
        self.assertEqual((settings.runtime_dir, settings.problems), (outside, ()))

    def test_runtime_dir_reached_through_a_symlink_into_home_is_refused(self) -> None:
        home = self.tmp / "home"
        (home / "inner").mkdir(parents=True)
        os.symlink(home / "inner", self.tmp / "link")
        settings = load_settings({**self.base, "A3_STATE_RUNTIME_DIR": str(self.tmp / "link")})
        self.assertEqual(settings.runtime_dir, default_runtime_dir())

    def test_extra_files(self) -> None:
        state = self.tmp / "ts" / "node.state"
        raw = f"tailscale={state}, bad name=/x ,rel=relative/path,tailscale=/other,=/x,inside="
        raw += str(self.tmp / "home" / "f")
        settings = load_settings({**self.base, "A3_STATE_EXTRA_FILES": raw})
        self.assertEqual(settings.extra_files, (("tailscale", state),))
        self.assertEqual(settings.extra_map, {"tailscale": state})
        self.assertEqual(len(settings.problems), 5)
        for problem in settings.problems:
            self.assertNotIn(str(self.tmp), problem)

    def test_bad_numbers_fall_back_and_are_reported(self) -> None:
        env = {
            **self.base,
            "A3_STATE_POLL_SECONDS": "fast",
            "A3_STATE_MIN_INTERVAL_SECONDS": "-1",
            "A3_STATE_SHUTDOWN_TIMEOUT_SECONDS": "nan",
            "A3_STATE_HTTP_TIMEOUT_SECONDS": "inf",
            "A3_STATE_KEEP_SNAPSHOTS": "0",
        }
        settings = load_settings(env)
        self.assertEqual(settings.poll_seconds, 2.0)
        self.assertEqual(settings.min_interval_seconds, 15.0)
        self.assertEqual(settings.shutdown_timeout_seconds, 30.0)
        self.assertEqual(settings.http_timeout_seconds, 20.0)
        self.assertEqual(settings.keep_snapshots, 20)
        self.assertEqual(len(settings.problems), 5)

    def test_small_test_intervals_are_accepted_and_max_is_raised_to_min(self) -> None:
        env = {**self.base, "A3_STATE_POLL_SECONDS": "0.05", "A3_STATE_MIN_INTERVAL_SECONDS": "0",
               "A3_STATE_SHUTDOWN_TIMEOUT_SECONDS": "2"}  # fmt: skip
        settings = load_settings(env)
        self.assertEqual(settings.problems, ())
        self.assertEqual((settings.poll_seconds, settings.min_interval_seconds), (0.05, 0.0))
        env = {**self.base, "A3_STATE_MIN_INTERVAL_SECONDS": "50",
               "A3_STATE_MAX_INTERVAL_SECONDS": "10"}  # fmt: skip
        settings = load_settings(env)
        self.assertEqual(settings.max_interval_seconds, 50.0)
        self.assertEqual(len(settings.problems), 1)

    def test_settings_hold_no_credential_field(self) -> None:
        settings = load_settings(self.base)
        names = " ".join(vars(settings)).lower()
        for word in ("token", "secret", "password", "key"):
            self.assertNotIn(word, names)


class JsonLoggerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stream = io.StringIO()
        self.logger = JsonLogger(self.stream, clock=lambda: 1_800_000_000.25)

    def records(self) -> list[dict[str, object]]:
        return [json.loads(line) for line in self.stream.getvalue().splitlines()]

    def test_one_json_object_per_line_with_the_fixed_head(self) -> None:
        self.logger.emit("restore", outcome="no snapshot restored", reason="no_bucket")
        self.logger.emit("snapshot", files=3, ok=True, duration_ms=12.3456)
        first, second = self.records()
        self.assertEqual(list(first)[:3], ["ts", "component", "kind"])
        self.assertEqual(first["ts"], "2027-01-15T08:00:00.250Z")
        self.assertEqual(first["component"], "a3-state")
        self.assertEqual(first["kind"], "restore")
        self.assertEqual(first["outcome"], "no snapshot restored")
        self.assertEqual(second["files"], 3)
        self.assertIs(second["ok"], True)
        self.assertEqual(second["duration_ms"], 12.346)

    def test_required_kinds_exist(self) -> None:
        required = {"boot", "restore", "snapshot", "sync", "marker", "registration", "seed",
                    "shutdown", "config"}  # fmt: skip
        self.assertLessEqual(required, KINDS)

    def test_unknown_fields_are_dropped_and_unknown_kind_is_marked(self) -> None:
        self.logger.emit("sync", event="tick", text="hello there", content="memory body",
                         token="abc", authorization="x")  # fmt: skip
        self.logger.emit("not-a-kind", event="x")
        first, second = self.records()
        self.assertEqual(set(first), {"ts", "component", "kind", "event"})
        self.assertEqual(second["kind"], "unknown")
        for forbidden in ("text", "content", "token", "message", "body", "authorization", "auth"):
            self.assertNotIn(forbidden, ALLOWED_FIELDS)

    def test_strings_are_cleaned_and_capped(self) -> None:
        self.logger.emit("sync", reason='line one\nline "two" {x}' + "y" * 500)
        self.logger.emit("sync", skipped_snapshots=["id-1:no_manifest"] * 80, error=ValueError("v"))
        first, second = self.records()
        reason = first["reason"]
        assert isinstance(reason, str)
        self.assertEqual(len(reason), MAX_STRING_CHARS)
        self.assertTrue(reason.startswith("line one_line _two_ _x_yyy"))
        skipped = second["skipped_snapshots"]
        assert isinstance(skipped, list)
        self.assertEqual(len(skipped), 50)
        self.assertEqual(skipped[0], "id-1:no_manifest")
        self.assertEqual(second["error"], "ValueError")

    def test_write_errors_are_swallowed(self) -> None:
        closed = io.StringIO()
        closed.close()
        JsonLogger(closed).emit("sync", event="x")

        def broken_clock() -> float:
            raise RuntimeError("no clock")

        JsonLogger(self.stream, clock=broken_clock).emit("sync", event="x")
        self.assertEqual(self.stream.getvalue(), "")


class MemoryBucketTests(unittest.TestCase):
    """The in-process double must behave like the real client for the other tests."""

    def setUp(self) -> None:
        self.bucket = fakes.MemoryBucket()

    def test_round_trip_listing_and_logs(self) -> None:
        self.bucket.put("p/b", b"2")
        self.bucket.put("p/a", b"1")
        self.bucket.put("q/c", b"3")
        self.assertEqual([item.name for item in self.bucket.list("p/")], ["p/a", "p/b"])
        self.assertEqual(self.bucket.get("p/a"), b"1")
        self.assertTrue(self.bucket.exists("q/c"))
        self.bucket.delete("q/c")
        self.bucket.delete("q/c")
        self.assertFalse(self.bucket.exists("q/c"))
        self.assertEqual(
            self.bucket.writes(),
            [("put", "p/b"), ("put", "p/a"), ("put", "q/c"), ("delete", "q/c")],
        )
        self.assertEqual(len(self.bucket.calls()), 9)
        self.assertEqual(self.bucket.names("p/"), ("p/a", "p/b"))

    def test_create_only_and_missing(self) -> None:
        self.bucket.put("m", b"1", create_only=True)
        with self.assertRaises(PreconditionFailed):
            self.bucket.put("m", b"2", create_only=True)
        self.assertEqual(self.bucket.raw("m"), b"1")
        self.assertEqual(self.bucket.writes(), [("put", "m")])
        with self.assertRaises(ObjectNotFound):
            self.bucket.get("missing")

    def test_failure_injection(self) -> None:
        self.bucket.put("a", b"1")
        self.bucket.fail_next(2)
        for _ in range(2):
            with self.assertRaises(BucketUnavailable):
                self.bucket.get("a")
        self.assertEqual(self.bucket.get("a"), b"1")
        self.bucket.fail_next(1, ops=("put",))
        self.assertEqual(self.bucket.get("a"), b"1")
        with self.assertRaises(BucketUnavailable):
            self.bucket.put("b", b"2")
        self.bucket.put("b", b"2")
        self.bucket.fail_when(lambda op, name: op == "get" and name == "b")
        with self.assertRaises(BucketUnavailable):
            self.bucket.get("b")
        self.assertEqual(self.bucket.get("a"), b"1")
        self.bucket.fail_when(None)
        self.bucket.unavailable = True
        for call in (lambda: self.bucket.list(""), lambda: self.bucket.exists("a")):
            with self.assertRaises(BucketUnavailable):
                call()
        self.bucket.unavailable = False
        self.bucket.corrupt("a")
        self.assertEqual(self.bucket.get("a"), bytes([ord("1") ^ 0xFF]))


class FakeGcsServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def client(self, server: fakes.FakeGcsServer) -> GcsBucket:
        tokens = MetadataTokenProvider(server.url)
        return GcsBucket(server.bucket, server.url, tokens, None, 5.0, "a3-state/t/1", attempts=1)

    def test_objects_survive_a_restart_with_a_persist_dir(self) -> None:
        first = fakes.FakeGcsServer(persist_dir=self.tmp / "objects").start()
        self.addCleanup(first.stop)
        self.client(first).put("state/snapshots/id/manifest.json", b"m")
        self.client(first).put("state/blobs/x", b"b")
        self.client(first).delete("state/blobs/x")
        url = first.url
        first.stop()
        first.start()
        self.assertEqual(first.url, url, "the port is kept, so env() stays valid")
        self.assertEqual(self.client(first).get("state/snapshots/id/manifest.json"), b"m")
        second = fakes.FakeGcsServer(persist_dir=self.tmp / "objects")
        self.assertEqual(second.object_names(), ("state/snapshots/id/manifest.json",))

    def test_held_upload_waits_for_release_and_is_then_stored(self) -> None:
        server = fakes.FakeGcsServer().start()
        self.addCleanup(server.stop)
        reached, release = server.hold_next_upload(lambda name: name.endswith("manifest.json"))
        client = self.client(server)
        client.put("state/blobs/x", b"not held")
        done: list[str] = []

        def upload() -> None:
            client.put("state/snapshots/id/manifest.json", b"m")
            done.append("stored")

        worker = threading.Thread(target=upload)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.assertTrue(reached.wait(5))
        self.assertEqual(done, [])
        self.assertFalse(server.has_object("state/snapshots/id/manifest.json"))
        release.set()
        worker.join(5)
        self.assertEqual(done, ["stored"])
        self.assertTrue(server.has_object("state/snapshots/id/manifest.json"))

    def test_dropped_hold_never_stores_the_object(self) -> None:
        server = fakes.FakeGcsServer().start()
        self.addCleanup(server.stop)
        hold = server.hold_next_upload(drop=True)
        hold.release.set()
        with self.assertRaises(BucketUnavailable):
            self.client(server).put("state/a", b"1")
        self.assertTrue(hold.reached.is_set())
        self.assertEqual(server.object_names(), ())
        self.client(server).put("state/a", b"1")
        self.assertEqual(server.object_names(), ("state/a",))

    def test_wrong_bucket_and_missing_metadata_header(self) -> None:
        server = fakes.FakeGcsServer().start()
        self.addCleanup(server.stop)
        tokens = MetadataTokenProvider(server.url)
        other = GcsBucket("another-bucket", server.url, tokens, None, 5.0, "ua", attempts=1)
        with self.assertRaises(ObjectNotFound):
            other.get("state/a")
        answer = default_transport("GET", server.url + fakes.TOKEN_PATH, {}, None, 5.0)
        self.assertEqual(answer.status, 403)


if __name__ == "__main__":
    unittest.main()
