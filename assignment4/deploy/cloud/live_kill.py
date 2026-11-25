"""Kills by instance replacement for the A-9 live check (check T-DEP-03), the owner's choice of 2026-11-25
(planning/prompts/2026-11-25T111713Z-owner-chooses-instance-replacement-kills-for-a9.md).

On Cloud Run a segment goes on after its client disconnects, so a disconnect orphans nothing. A real
kill ends the instance that runs the segment. For each kill attempt n:

1. read desk's traffic (the revision that serves 100 percent is the old one);
2. create a new desk revision with no traffic, marked by A4_A9_KILL=<run id>-<n>
   (`gcloud run services update --no-traffic --update-env-vars`);
3. read its name (latestCreatedRevisionName), then move all traffic to it while tagging the old one
   (`gcloud run services update-traffic --to-revisions=NEW=100 --set-tags=TAG=OLD`);
4. read the traffic again: the old revision must serve 0 percent and have its tag URL, the new one
   100 percent; anything else stops the kills before a deletion;
5. the upload goes to the old revision through its tag URL (deploy/cloud/live_cases.py), and after
   kill_after seconds the old revision is deleted (`gcloud run revisions delete --quiet`), which ends
   its instance and the segment it runs.

At the end, in a finally, also when the run stops early: latest routing is restored
(`update-traffic --to-latest`) and the marker variable is removed (`services update
--remove-env-vars=A4_A9_KILL`, one more revision, harmless when the variable is absent); the final
deploy sets desk's environment in full again. Every revision created or deleted is recorded with its
time; the commands run in the order above and change nothing else.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from . import names
from .commands import Argv
from .live_record import Live, dig, iso, items

MARKER = "A4_A9_KILL"
TRAFFIC_FORMAT = "json(status.traffic,status.latestCreatedRevisionName,status.latestReadyRevisionName)"
_TAG = re.compile(r"[a-z][a-z0-9-]{0,45}")
Clock = Callable[[], datetime]


def _where(project: str) -> tuple[str, str]:
    return f"--region={names.REGION}", f"--project={project}"


def describe_traffic(project: str) -> Argv:
    return ("gcloud", "run", "services", "describe", names.DESK, *_where(project), f"--format={TRAFFIC_FORMAT}")


def new_revision(project: str, marker: str) -> Argv:
    """A new desk revision that receives no traffic, marked so that it differs from the serving one."""
    return (
        "gcloud",
        "run",
        "services",
        "update",
        names.DESK,
        "--no-traffic",
        f"--update-env-vars={MARKER}={marker}",
        *_where(project),
    )


def switch_traffic(project: str, new: str, tag: str, old: str) -> Argv:
    """All traffic to the new revision; the old one keeps a tag URL and no traffic."""
    return (
        "gcloud",
        "run",
        "services",
        "update-traffic",
        names.DESK,
        f"--to-revisions={new}=100",
        f"--set-tags={tag}={old}",
        *_where(project),
    )


def delete_revision(project: str, revision: str) -> Argv:
    return ("gcloud", "run", "revisions", "delete", revision, *_where(project), "--quiet")


def to_latest(project: str) -> Argv:
    return ("gcloud", "run", "services", "update-traffic", names.DESK, "--to-latest", *_where(project))


def remove_marker(project: str) -> Argv:
    return ("gcloud", "run", "services", "update", names.DESK, f"--remove-env-vars={MARKER}", *_where(project))


def tag_name(run_id: str, attempt: int) -> str:
    """A traffic tag: lowercase letters, digits and hyphens, starting with a letter, short enough for its URL."""
    suffix = re.sub(r"[^a-z0-9]", "", run_id.lower())[-6:]
    tag = f"a9kill-{suffix}-{attempt}"
    if not _TAG.fullmatch(tag):
        raise ValueError(f"not a valid traffic tag: {tag}")
    return tag


@dataclass(frozen=True)
class Traffic:
    entries: tuple[Mapping[str, Any], ...]
    latest_created: str | None
    latest_ready: str | None

    def serving(self) -> str | None:
        """The revision that serves 100 percent (resolved when the service routes to the latest revision)."""
        for entry in self.entries:
            if entry.get("percent") == 100:
                revision = entry.get("revisionName")
                return str(revision) if revision else self.latest_ready
        return None

    def percent(self, revision: str) -> int:
        return sum(int(entry.get("percent") or 0) for entry in self.entries if entry.get("revisionName") == revision)

    def tag_url(self, tag: str, revision: str) -> str | None:
        for entry in self.entries:
            if entry.get("tag") == tag and entry.get("revisionName") == revision and entry.get("url"):
                return str(entry["url"])
        return None

    def routes_latest(self) -> bool:
        return any(entry.get("latestRevision") is True and entry.get("percent") == 100 for entry in self.entries)


def parse_traffic(data: Any) -> Traffic:
    return Traffic(
        entries=tuple(items(dig(data, "status", "traffic"))),
        latest_created=dig(data, "status", "latestCreatedRevisionName"),
        latest_ready=dig(data, "status", "latestReadyRevisionName"),
    )


@dataclass
class Prepared:
    attempt: int
    ok: bool
    old: str | None = None
    new: str | None = None
    tag: str | None = None
    tag_url: str | None = field(default=None, repr=False)
    error: str | None = None


@dataclass
class Replacer:
    """Creates, tags and deletes desk revisions for the kills, and restores desk at the end."""

    live: Live
    clock: Clock
    run_id: str
    revisions: list[dict[str, Any]] = field(default_factory=list)
    steps: list[dict[str, Any]] = field(default_factory=list)
    started: bool = False

    def _step(self, attempt: int | None, step: str, argv: Argv) -> bool:
        outcome = self.live.run(argv)
        self.steps.append(
            {"attempt": attempt, "step": step, "at_utc": iso(self.clock()), "exit_status": outcome.returncode}
        )
        return outcome.ok

    def traffic(self) -> Traffic | None:
        data, error = self.live.json(describe_traffic(self.live.project))
        return None if error is not None else parse_traffic(data)

    def prepare(self, attempt: int) -> Prepared:
        """Steps 1 to 4: a new revision serves desk's traffic and the old one waits behind its tag URL."""
        self.started = True
        before = self.traffic()
        old = before.serving() if before else None
        if before is None or not old:
            return Prepared(attempt, False, error="desk's traffic could not be read or no revision serves 100 percent")
        if not self._step(
            attempt, "create a revision without traffic", new_revision(self.live.project, f"{self.run_id}-{attempt}")
        ):
            return Prepared(attempt, False, old=old, error="the new revision could not be created")
        created = self.traffic()
        new = created.latest_created if created else None
        if not new or new == old:
            return Prepared(attempt, False, old=old, error="the new revision's name could not be read")
        self.revisions.append(
            {
                "attempt": attempt,
                "revision": new,
                "action": "created",
                "at_utc": iso(self.clock()),
                "marker": f"{MARKER}={self.run_id}-{attempt}",
            }
        )
        tag = tag_name(self.run_id, attempt)
        if not self._step(
            attempt, "move the traffic and tag the old revision", switch_traffic(self.live.project, new, tag, old)
        ):
            return Prepared(attempt, False, old=old, new=new, tag=tag, error="the traffic could not be moved")
        after = self.traffic()
        url = after.tag_url(tag, old) if after else None
        if after is None or after.percent(old) != 0 or after.percent(new) != 100 or not url:
            return Prepared(
                attempt,
                False,
                old=old,
                new=new,
                tag=tag,
                error="after the switch the old revision does not serve 0 percent behind its tag, or the new one 100",
            )
        return Prepared(attempt, True, old=old, new=new, tag=tag, tag_url=url)

    def kill(self, prepared: Prepared) -> dict[str, Any]:
        """Step 5: deletes the old revision, which ends its instance; only a revision without traffic."""
        assert prepared.ok and prepared.old
        started = iso(self.clock())
        deleted = self._step(
            prepared.attempt, "delete the old revision", delete_revision(self.live.project, prepared.old)
        )
        finished = iso(self.clock())
        if deleted:
            self.revisions.append(
                {"attempt": prepared.attempt, "revision": prepared.old, "action": "deleted", "at_utc": finished}
            )
        return {"revision": prepared.old, "delete_started_utc": started, "deleted_utc": finished, "deleted": deleted}

    def restore(self) -> dict[str, Any]:
        """Latest routing again, then the marker removed (one more revision); each is tried and recorded."""
        routed = self._step(None, "restore latest routing", to_latest(self.live.project))
        removed = self._step(None, "remove the marker variable", remove_marker(self.live.project))
        if not routed:
            routed = self._step(None, "restore latest routing (again)", to_latest(self.live.project))
        final = self.traffic()
        if removed and final is not None and final.latest_created:
            self.revisions.append(
                {
                    "attempt": None,
                    "revision": final.latest_created,
                    "action": "created",
                    "at_utc": iso(self.clock()),
                    "marker": f"{MARKER} removed",
                }
            )
        return {
            "latest_routing_restored": routed and final is not None and final.routes_latest(),
            "marker_removed": removed,
            "serving_after": final.serving() if final else None,
        }
