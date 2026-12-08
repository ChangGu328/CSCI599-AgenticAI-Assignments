"""The Cloud Run start-up half of check T-GATE-42: each service with no database, then with no secret, on a broken
revision that receives no traffic and is probed through its tag URL.

Pass condition (the Cloud Run part of T-GATE-42): on Cloud Run each service with no database, then no secret, is
ready and reports it (6 of 6). A case passes when its broken revision becomes ready and its health endpoint answers
HTTP 200 naming the broken dependency degraded, every other dependency being ok or degraded with a reason that names
the broken one (the reason rule of the Compose start-up drill, deploy/drills.REASON_RULE, judged with
deploy/drills.names_only), within PROBE_POLLS polls PROBE_INTERVAL_SECONDS apart (the 30 s of T-GATE-36). The live
run is written but not run yet; the tests drive it with a fake runner and a fake transport only.

    python3 -m evals.release.startup [--project PROJECT_ID] [--secret SERVICE=VARIABLE]...
    python3 -m evals.release.startup --live --project PROJECT_ID --out FILE [--secret SERVICE=VARIABLE]...
        [--run-id TEXT]

Without --live the plan is printed (every command, with placeholders for the revision names) and nothing runs.

For each of the six cases (desk, gate and counterparty, each with no database, then with no secret):

1. read the service's traffic (value-free describe: the traffic entries and the latest revision names) and the
   image of the revision serving 100 percent; whether the service routes to its latest revision is noted;
2. create the broken revision with no traffic and a tag (`gcloud run services update --no-traffic --tag=TAG` and
   the break flag below); a service that routed to its latest revision is pinned to the old one by --no-traffic;
3. read the traffic again: the new revision (latestCreatedRevisionName) differs from the old one, serves 0 percent
   and has its tag URL; the old one still serves 100 percent;
4. read the new revision's Ready condition (`gcloud run revisions describe`, conditions only);
5. probe GET /health through the tag URL (counterparty, which admits only callers with the invoker role, with the
   caller's identity token, kept in memory only) until the report meets the reason rule or the polls run out;
6. in a finally, also when a step or a probe failed: remove the tag, restore the service's template (`services
   update --no-traffic` with the restore flag below, one more revision), delete the broken revision when it serves
   no traffic, restore the routing (`update-traffic --to-latest` when the service routed to its latest revision
   before, else `--to-revisions=OLD=100`) and read the traffic and the serving image one last time.

Break and restore flags, from deploy/cloud/commands.py:

- No database. A service reaches Cloud SQL through the connection that `--set-cloudsql-instances` attaches (the
  Cloud SQL socket under /cloudsql/) and the variable A4_DB_INSTANCE that names it (service_environment); the
  services connect to /cloudsql/<A4_DB_INSTANCE> whenever the variable is set. The break is
  `--clear-cloudsql-instances`: the configuration stays as deployed and only the connection the platform provides
  goes, so the service meets a database it cannot reach, the dependency failure that the Compose drill produces by
  stopping the database container. Removing A4_DB_INSTANCE instead would test a configuration error, not a missing
  database. The restore is `--set-cloudsql-instances=<the instance connection name>`, as the deploy sets it.
- No secret. The break is `--remove-secrets=VARIABLE` of one secret variable the service mounts
  (commands.service_secret_env) and that the drill tables name a health dependency for
  (deploy/drills.SERVICE_SECRETS). The default is A4_DB_PASSWORD for all three services: the one secret every
  service mounts in the cloud plan, so the three cases are alike, reported as secret:database. --secret
  SERVICE=VARIABLE chooses another (desk and gate also mount A4_SESSION_SECRET, reported as secret:session). The
  restore is `--update-secrets=VARIABLE=<secret>:latest`, the name the deploy uses; no command carries a value.

Why the template is restored before the routing, where deploy/cloud/live_kill.py restores latest routing first:
`services update` changes the service's template, so after step 2 the latest revision is the broken one. live_kill's
marked revision works, so routing to the latest first is harmless there; here the template is restored first (a new
working revision), the broken revision is deleted once it is neither the latest nor serving, and only then is the
routing restored. The broken revision is deleted with live_kill.delete_revision, the same command. When the
template could not be restored, the broken revision is kept (no traffic, no tag) and the routing stays pinned to the
old revision; the result says that the owner must redeploy.

No fault-injection variable (A4_FAULTS) is used on Cloud Run: the two cases break the real dependency. ADR 0128
(the owner's decision O2) keeps the fault plan in the production images, so the Compose half of T-GATE-42 may use
it for the failure kinds that cannot be produced for real, such as model 429 and 5xx answers. Every command is
value-free: names of variables, secrets and the instance, never a value. The result is
written by live_record.write_result (schema a4-live-check/1), which redacts the project id, its number and every
Cloud Run address; the run refuses to start when the project number cannot be read, because the redactor would then
replace every run of ten digits, which a digest may hold.

Exit status: 0 when every criterion passed (or the plan was printed), 1 when one failed or was not measured, 2 on
bad input. Known limits: the Ready condition and the health report are read once per poll; the first start of a
revision with --cpu-boost is fast, but a cold start longer than the polls fails the case rather than waiting.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from deploy import drills
from deploy.cloud import commands, names
from deploy.cloud.live_kill import Traffic, delete_revision, parse_traffic
from deploy.cloud.live_record import Criterion, Live, LiveCheckError, dig, digest_of, iso, items, result, write_result
from deploy.cloud.live_web import Browser, KilledError, Transport, UrllibTransport, identity_token
from deploy.cloud.records import ASSIGNMENT_DIR
from deploy.cloud.runner import SubprocessRunner, shown
from evals.release.rc_record import describe_revision, describe_service

CHECK = "T-GATE-42"
SUBCOMMAND = "cloud-startup"
NO_DATABASE = "no-database"
NO_SECRET = "no-secret"
KINDS = (NO_DATABASE, NO_SECRET)
DEFAULT_SECRET_VARIABLE = "A4_DB_PASSWORD"
PROBE_POLLS = 7
PROBE_INTERVAL_SECONDS = 5.0
PROBE_TIMEOUT_SECONDS = 10.0
CONDITIONS_FORMAT = "json(metadata.name,status.conditions)"
_TAG = re.compile(r"[a-z][a-z0-9-]{0,45}")
_SHORT_KIND = {NO_DATABASE: "nodb", NO_SECRET: "nosec"}
Clock = Callable[[], datetime]
Sleep = Callable[[float], None]


def now_utc() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------------------------------------
# cases


@dataclass(frozen=True)
class Case:
    """One start-up case: a Cloud Run service and the dependency its broken revision lacks."""

    service: str
    kind: str
    broken: str  # the health dependency that must be reported degraded
    variable: str | None = None  # the secret variable removed (no-secret cases)

    @property
    def short(self) -> str:
        return names.IMAGE_OF_SERVICE[self.service]

    @property
    def case_id(self) -> str:
        return f"{self.short}-{self.kind}"

    @property
    def removed(self) -> str:
        return "the Cloud SQL connection" if self.kind == NO_DATABASE else f"the secret variable {self.variable}"


def secret_dependency(service: str, variable: str) -> str:
    """The health dependency of a secret variable the service mounts on Cloud Run; ValueError when there is none."""
    if variable not in commands.service_secret_env(service, model_keys=False):
        raise ValueError(f"{service} mounts no secret variable {variable} in the cloud plan")
    for mount in drills.SERVICE_SECRETS[names.IMAGE_OF_SERVICE[service]]:
        if mount.target == variable:
            return mount.dependency
    raise ValueError(f"the drill tables name no health dependency for {variable} of {service}")


def cases(secrets: Mapping[str, str] | None = None) -> list[Case]:
    """The six cases, services in deploy order; secrets maps a service's short name to the variable it loses."""
    chosen = dict(secrets or {})
    unknown = set(chosen) - set(names.IMAGE_OF_SERVICE.values())
    if unknown:
        raise ValueError(f"no such service: {', '.join(sorted(unknown))}")
    found: list[Case] = []
    for service in names.SERVICES:
        variable = chosen.get(names.IMAGE_OF_SERVICE[service], DEFAULT_SECRET_VARIABLE)
        found.append(Case(service, NO_DATABASE, "database"))
        found.append(Case(service, NO_SECRET, secret_dependency(service, variable), variable))
    return found


def tag_for(case: Case, run_id: str) -> str:
    """A traffic tag: lowercase letters, digits and hyphens, short enough for its tag URL."""
    suffix = re.sub(r"[^a-z0-9]", "", run_id.lower())[-6:] or "run"
    tag = f"t42-{_SHORT_KIND[case.kind]}-{suffix}"
    if not _TAG.fullmatch(tag):
        raise ValueError(f"not a valid traffic tag: {tag}")
    return tag


# ---------------------------------------------------------------------------------------------------------
# commands (value-free)


def _where(project: str) -> tuple[str, str]:
    return f"--region={names.REGION}", f"--project={project}"


def break_flags(case: Case) -> tuple[str, ...]:
    if case.kind == NO_DATABASE:
        return ("--clear-cloudsql-instances",)
    return (f"--remove-secrets={case.variable}",)


def restore_flags(project: str, case: Case) -> tuple[str, ...]:
    if case.kind == NO_DATABASE:
        return (f"--set-cloudsql-instances={names.instance_connection_name(project)}",)
    assert case.variable is not None
    reference = commands.service_secret_env(case.service, model_keys=False)[case.variable]
    return (f"--update-secrets={case.variable}={reference}",)


def broken_revision(project: str, case: Case, tag: str) -> commands.Argv:
    """A revision without the dependency, with no traffic and a tag."""
    return (
        "gcloud",
        "run",
        "services",
        "update",
        case.service,
        "--no-traffic",
        f"--tag={tag}",
        *break_flags(case),
        *_where(project),
    )


def revision_conditions(project: str, revision: str) -> commands.Argv:
    return ("gcloud", "run", "revisions", "describe", revision, *_where(project), f"--format={CONDITIONS_FORMAT}")


def remove_tag(project: str, service: str, tag: str) -> commands.Argv:
    return ("gcloud", "run", "services", "update-traffic", service, f"--remove-tags={tag}", *_where(project))


def restore_template(project: str, case: Case) -> commands.Argv:
    """The template as deployed again: a new working revision, with no traffic until the routing is restored."""
    return (
        "gcloud",
        "run",
        "services",
        "update",
        case.service,
        "--no-traffic",
        *restore_flags(project, case),
        *_where(project),
    )


def restore_routing(project: str, service: str, old: str | None) -> commands.Argv:
    """Latest routing (old is None) or all traffic back to the old revision."""
    target = "--to-latest" if old is None else f"--to-revisions={old}=100"
    return ("gcloud", "run", "services", "update-traffic", service, target, *_where(project))


def plan(project: str, chosen: Sequence[Case], run_id: str) -> list[dict[str, Any]]:
    """Every command of every case, with placeholders for the revisions known only during the run."""
    steps = []
    for case in chosen:
        tag = tag_for(case, run_id)
        steps.append(
            {
                "case": case.case_id,
                "broken_dependency": case.broken,
                "removed": case.removed,
                "commands": [
                    shown(command)
                    for command in (
                        describe_service(project, case.service),
                        describe_revision(project, "{old}"),
                        broken_revision(project, case, tag),
                        describe_service(project, case.service),
                        revision_conditions(project, "{new}"),
                        remove_tag(project, case.service, tag),
                        restore_template(project, case),
                        delete_revision(project, "{new}"),
                        restore_routing(project, case.service, None),
                        describe_service(project, case.service),
                        describe_revision(project, "{serving}"),
                    )
                ],
                "health": f"GET <tag URL of {tag}>{names.HEALTH_PATH}, up to {PROBE_POLLS} polls",
            }
        )
    return steps


# ---------------------------------------------------------------------------------------------------------
# judge


def ready_of(conditions: Any) -> bool | None:
    """The Ready condition of a revision: True, False, or None when the read gave none."""
    for condition in items(conditions):
        if condition.get("type") == "Ready":
            return condition.get("status") == "True"
    return None


def report_view(body: Any) -> dict[str, Any]:
    """The kept part of a health report: the status, each dependency's state and reason, the problems."""
    dependencies = body.get("dependencies") if isinstance(body, Mapping) else None
    return {
        "status": body.get("status") if isinstance(body, Mapping) else None,
        "dependencies": {
            str(name): {"state": dig(entry, "state"), "reason": dig(entry, "reason")}
            for name, entry in (dependencies.items() if isinstance(dependencies, Mapping) else [])
        },
        "configuration_problems": [
            str(item) for item in (body.get("configuration_problems") or [] if isinstance(body, Mapping) else [])
        ],
    }


def verdict(observation: Mapping[str, Any]) -> dict[str, Any]:
    """One case under the Cloud Run part of T-GATE-42: created without traffic, ready, and reporting the broken
    dependency under the reason rule."""
    broken = str(observation.get("broken_dependency"))
    failures: list[str] = []
    if not observation.get("old_revision"):
        return {"pass": None, "failures": ["no revision served 100 percent before the case; nothing was created"]}
    new = observation.get("new_revision")
    if not new or new == observation.get("old_revision"):
        failures.append("no new revision was created")
    else:
        if observation.get("new_percent") != 0:
            failures.append(f"the broken revision serves {observation.get('new_percent')} percent, not 0")
        if observation.get("old_percent_after_create") != 100:
            failures.append("the old revision no longer serves 100 percent")
        if not observation.get("tag_url_read"):
            failures.append("the broken revision has no tag URL")
        if observation.get("ready") is not True:
            failures.append(f"the broken revision is not ready (Ready: {observation.get('ready')})")
    polls = [poll for poll in observation.get("polls", []) if isinstance(poll, Mapping)]
    matched = [poll for poll in polls if poll.get("http_status") == 200 and drills.names_only(poll, broken)]
    if not matched:
        last = polls[-1] if polls else {}
        failures.append(
            f"no health report named {broken} degraded with every other dependency ok or naming it as the cause;"
            f" last poll: {last.get('http_status') or last.get('error') or 'none'},"
            f" degraded: {', '.join(drills.degraded_names(last)) or 'none'}"
        )
    return {
        "pass": not failures,
        "failures": failures,
        "matched_poll": matched[0].get("poll") if matched else None,
        "degraded_naming_the_cause": drills.naming_the_cause(matched[0], broken) if matched else [],
    }


def restored(observation: Mapping[str, Any]) -> bool:
    restore = observation.get("restore")
    if not isinstance(restore, Mapping):
        return False
    if not observation.get("old_revision"):
        return True  # nothing was created or changed: the case stopped at its first read
    if not observation.get("new_revision") or observation.get("new_revision") == observation.get("old_revision"):
        if observation.get("create_exit_status_ok"):
            return False  # a revision was created but its name could not be read: it may be left behind
        return bool(restore.get("serving_after")) and restore.get("same_image") is True
    return all(
        restore.get(key) is True
        for key in ("tag_removed", "template_restored", "broken_revision_deleted", "routing_restored", "same_image")
    )


def criteria(observations: Sequence[Mapping[str, Any]]) -> list[Criterion]:
    found = [
        Criterion(
            str(observation.get("case")),
            f"{dig(observation, 'service')} without {observation.get('removed')} is ready and its health endpoint "
            f"reports {observation.get('broken_dependency')} degraded",
            dig(observation, "verdict", "pass"),
            {
                "ready": observation.get("ready"),
                "matched_poll": dig(observation, "verdict", "matched_poll"),
                "polls": len(observation.get("polls", [])),
                "failures": dig(observation, "verdict", "failures"),
            },
        )
        for observation in observations
    ]
    found.append(
        Criterion(
            "restored",
            "every broken revision lost its tag and was deleted, and each service serves its release-candidate image "
            "with its routing as before",
            all(restored(observation) for observation in observations) if observations else False,
            {str(observation.get("case")): observation.get("restore") for observation in observations},
        )
    )
    return found


# ---------------------------------------------------------------------------------------------------------
# the run (with an injected runner, transport, clock and sleep)


@dataclass
class Drill:
    live: Live
    transport: Transport
    run_id: str
    clock: Clock = now_utc
    sleep: Sleep = time.sleep
    polls: int = PROBE_POLLS
    interval: float = PROBE_INTERVAL_SECONDS
    steps: list[dict[str, Any]] = field(default_factory=list)
    revisions: list[dict[str, Any]] = field(default_factory=list)

    def _step(self, case: Case, step: str, argv: commands.Argv) -> bool:
        outcome = self.live.run(argv)
        self.steps.append(
            {"case": case.case_id, "step": step, "at_utc": iso(self.clock()), "exit_status": outcome.returncode}
        )
        return outcome.ok

    def traffic(self, service: str) -> Traffic | None:
        data, error = self.live.json(describe_service(self.live.project, service))
        return parse_traffic(data) if error is None and isinstance(data, Mapping) else None

    def image(self, revision: str | None) -> str | None:
        if not revision:
            return None
        data, error = self.live.json(describe_revision(self.live.project, revision))
        if error is not None or dig(data, "metadata", "name") != revision:
            return None
        return digest_of(dig(data, "spec", "containers", 0, "image")) or digest_of(dig(data, "status", "imageDigest"))

    def headers(self, case: Case) -> dict[str, str] | None:
        if commands.SERVICE_SPECS[case.service].serves_browsers:
            return {}
        token = identity_token(self.live.runner, self.live.project, account=None, audience=None)
        return {"Authorization": f"Bearer {token}"} if token else None

    def probe(self, case: Case, url: str) -> list[dict[str, Any]]:
        polls: list[dict[str, Any]] = []
        headers = self.headers(case)
        if headers is None:
            return [{"poll": 1, "at_utc": iso(self.clock()), "error": "no identity token for the private service"}]
        for number in range(1, self.polls + 1):
            entry: dict[str, Any] = {"poll": number, "at_utc": iso(self.clock())}
            try:
                answer = Browser(url, self.transport, timeout=PROBE_TIMEOUT_SECONDS).get(
                    names.HEALTH_PATH, headers=headers
                )
                entry["http_status"] = answer.status
                entry.update(report_view(answer.json()))
            except (KilledError, OSError) as error:
                entry["error"] = f"the health request failed: {type(error).__name__}"
            polls.append(entry)
            if entry.get("http_status") == 200 and drills.names_only(entry, case.broken):
                break
            if number < self.polls:
                self.sleep(self.interval)
        return polls

    def run_case(self, case: Case) -> dict[str, Any]:
        project = self.live.project
        tag = tag_for(case, self.run_id)
        observation: dict[str, Any] = {
            "case": case.case_id,
            "service": case.service,
            "kind": case.kind,
            "broken_dependency": case.broken,
            "removed": case.removed,
            "tag": tag,
            "polls": [],
        }
        before = self.traffic(case.service)
        old = before.serving() if before else None
        observation["old_revision"] = old
        if before is None or not old:
            observation["restore"] = {"serving_after": None, "same_image": None, "note": "nothing was created"}
            observation["verdict"] = verdict(observation)
            return observation
        routed_latest = before.routes_latest()
        old_image = self.image(old)
        observation.update(routes_latest_before=routed_latest, old_image_digest=old_image)
        new: str | None = None
        try:
            observation["create_exit_status_ok"] = self._step(
                case, "create the broken revision without traffic, with a tag", broken_revision(project, case, tag)
            )
            created = self.traffic(case.service)
            candidate = created.latest_created if created else None
            if candidate and candidate != old:
                new = candidate
                self.revisions.append(
                    {"case": case.case_id, "revision": new, "action": "created", "at_utc": iso(self.clock())}
                )
            observation["new_revision"] = new
            if created is not None and new:
                url = created.tag_url(tag, new)
                observation.update(
                    new_percent=created.percent(new),
                    old_percent_after_create=100 if created.serving() == old else created.percent(old),
                    tag_url_read=bool(url),
                )
                conditions, _ = self.live.json(revision_conditions(project, new))
                observation["ready"] = ready_of(dig(conditions, "status", "conditions"))
                observation["conditions"] = [
                    {"type": item.get("type"), "status": item.get("status"), "reason": item.get("reason")}
                    for item in items(dig(conditions, "status", "conditions"))
                ]
                if url:
                    observation["polls"] = self.probe(case, url)
        finally:
            observation["restore"] = self.restore(case, tag, old, new, routed_latest, old_image)
        observation["verdict"] = verdict(observation)
        return observation

    def restore(
        self, case: Case, tag: str, old: str, new: str | None, routed_latest: bool, old_image: str | None
    ) -> dict[str, Any]:
        """Step 6: each command is tried and recorded; the broken revision is deleted only when it is safe."""
        project = self.live.project
        tag_removed = self._step(case, "remove the tag", remove_tag(project, case.service, tag))
        template = self._step(case, "restore the template as deployed", restore_template(project, case))
        deleted = False
        note = None
        if new:
            if not template:
                note = "the template could not be restored: the broken revision is kept, and the owner must redeploy"
            else:
                current = self.traffic(case.service)
                if current is not None and current.percent(new) == 0 and current.latest_created != new:
                    deleted = self._step(case, "delete the broken revision", delete_revision(project, new))
                    if deleted:
                        self.revisions.append(
                            {"case": case.case_id, "revision": new, "action": "deleted", "at_utc": iso(self.clock())}
                        )
                else:
                    note = "the broken revision still serves traffic or is the latest revision: it was not deleted"
        routed = False
        if template:
            routed = self._step(
                case, "restore the routing", restore_routing(project, case.service, None if routed_latest else old)
            )
        final = self.traffic(case.service)
        serving = final.serving() if final else None
        serving_image = self.image(serving)
        routing_as_before = final is not None and (final.routes_latest() if routed_latest else serving == old)
        restore = {
            "tag_removed": tag_removed,
            "template_restored": template,
            "broken_revision_deleted": deleted if new else None,
            "routing_restored": routed and routing_as_before,
            "serving_after": serving,
            "serving_digest_after": serving_image,
            "same_image": serving_image is not None and serving_image == old_image,
        }
        if note:
            restore["note"] = note
        return restore

    def run(self, chosen: Sequence[Case]) -> dict[str, Any]:
        observations = [self.run_case(case) for case in chosen]
        return result(
            CHECK,
            SUBCOMMAND,
            criteria(observations),
            run_id=self.run_id,
            reason_rule=drills.REASON_RULE,
            cases=observations,
            revisions=self.revisions,
            steps=self.steps,
            reads=self.live.reads,
        )


# ---------------------------------------------------------------------------------------------------------
# command line


def _secret_choice(values: Sequence[str]) -> dict[str, str]:
    chosen: dict[str, str] = {}
    for value in values:
        service, _, variable = value.partition("=")
        if not service or not variable:
            raise ValueError(f"--secret takes SERVICE=VARIABLE, such as desk=A4_SESSION_SECRET: {value}")
        chosen[service] = variable
    return chosen


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.startup", description=__doc__.splitlines()[0])
    parser.add_argument("--project", help="the project id (the plan shows <project> without it)")
    parser.add_argument("--secret", action="append", default=[], help="SERVICE=VARIABLE, the secret a case removes")
    parser.add_argument("--live", action="store_true", help="run the six cases against the deployed services")
    parser.add_argument("--out", type=Path, help="the result, a new JSON file (with --live)")
    parser.add_argument("--run-id", default="", help="marks the tags of this run (default: random)")
    arguments = parser.parse_args(argv)
    run_id = arguments.run_id or uuid.uuid4().hex[:8]
    try:
        chosen = cases(_secret_choice(arguments.secret))
        if not arguments.live:
            project = names.check_project_id(arguments.project) if arguments.project else "<project>"
            print(json.dumps({"check": CHECK, "dry_run": True, "cases": plan(project, chosen, run_id)}, indent=2))
            return 0
        if not arguments.project or arguments.out is None:
            raise ValueError("--live needs --project PROJECT_ID and --out FILE")
        if arguments.out.exists():
            raise ValueError(f"{arguments.out.name} exists; the result is a new file")
        live = Live(names.check_project_id(arguments.project), SubprocessRunner(ASSIGNMENT_DIR))
        if live.read_number() is None:
            raise ValueError("the project number could not be read; nothing was created")
        record = Drill(live, UrllibTransport(), run_id).run(chosen)
        write_result(arguments.out, record, live)
    except (LiveCheckError, ValueError, OSError) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(f"{'passed' if record['passed'] else 'not passed'}: wrote {arguments.out.name}")
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
