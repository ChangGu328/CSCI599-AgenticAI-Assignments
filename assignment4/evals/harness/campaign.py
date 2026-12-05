"""The campaign manifest, the closing record and the refusals of the harness (checks T-EVAL-02, T-GATE-55, T-GATE-56).

The result of record runs as one recorded campaign (ADR 0008 item 4; test-set specification, Section 13). This
module fixes the schema of the campaign manifest and of a fix's rerun manifest (``a4-campaign-manifest/1``), the
schema of the closing record (``a4-campaign-closing/1``), and the five refusals that the harness applies before every
run. It is policy only: the runner reads the manifest from the application tree, asks ``RunGuard.admit`` before it
submits a task, and writes the closing record; nothing here starts a run, reads a sealed task or reads anything under
``planning/`` (the harness never does, check T-EVAL-15).

Manifest fields (specification 13.4 and 13.8): ``schema``, ``kind`` (``campaign`` or ``rerun``), ``campaign_id``,
``set_label`` (``sealed`` for the campaign; a rerun names its own fresh-seed set, never ``sealed``),
``release_candidate`` (``commit``, ``tag`` and ``images``, a list of ``service`` and ``digest``), ``models``
(``primary`` and ``fallback``), ``seal`` (``event`` and ``set_sha256``), ``analysis_plan`` (``decision``, an ``ADR
NNNN``, and its ``event``), ``configurations``, ``batch_plan_sha256``, ``order_sha256``, ``harness_commit`` and
``controller_rule``; a rerun manifest adds ``rerun`` (``decision``, ``seed`` and ``size``). Each configuration has an
``id`` (``FULL-T``, ``FULL-S``, ``BASE`` or ``ABL-<NAME>``), a ``unit`` (``task``, or ``sequence`` whose sessions 1
and 2 run apart), ``unit_ids``, ``passes``, ``wiring`` (``production`` for the full system, ``test-only:<label>`` for
the baseline and each ablation), ``topology`` (``deployed`` for the full system), ``images`` (each one listed among
the release candidate's images) and ``concurrency`` (one value per pass; the first pass of the full system runs at
concurrency one, the latency pass of specification 13.5). A campaign gives every configuration three passes and a
rerun one (13.3; 13.8).

Refusals (specification 13.7), each with the rule id in the refusal:

- R-1: a unit whose set label is protected (``sealed``, or the set label of the rerun manifest in force) and that the
  manifest in force does not name for the run's configuration; with no manifest, every unit of a protected set;
- R-2: a second run of a (configuration, pass, unit, session) that already has a run id;
- R-3: a run whose build differs from its configuration's entry: its image digests or its wiring label;
- R-4: a pass outside 1 to the configuration's pass count;
- R-5: a unit of the sealed set once the campaign's closing record exists.

Standard library only; no model call, network or database.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

MANIFEST_SCHEMA = "a4-campaign-manifest/1"
CLOSING_SCHEMA = "a4-campaign-closing/1"
SEALED = "sealed"
KINDS = ("campaign", "rerun")
PASSES = {"campaign": 3, "rerun": 1}
UNITS = ("task", "sequence")
FULL_SYSTEM = ("FULL-T", "FULL-S")
CONFIGURATION_ID = re.compile(r"FULL-T|FULL-S|BASE|ABL-[A-Z0-9]{2,12}", re.ASCII)
TEST_ONLY = re.compile(r"test-only:[a-z0-9][a-z0-9-]{1,40}", re.ASCII)
IMAGE_DIGEST = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
HEX_64 = re.compile(r"[0-9a-f]{64}", re.ASCII)
COMMIT = re.compile(r"[0-9a-f]{40}", re.ASCII)
EVENT_ID = re.compile(r"[0-9]{8}T[0-9]{12}Z-[a-z]+-[0-9a-f]{10}", re.ASCII)
DECISION = re.compile(r"ADR [0-9]{4}", re.ASCII)
LABEL = re.compile(r"[a-z0-9][a-z0-9-]{0,40}", re.ASCII)
UNIT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", re.ASCII)
SERVICE = re.compile(r"[a-z][a-z0-9-]{0,40}", re.ASCII)
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,120}", re.ASCII)


class CampaignError(ValueError):
    """A manifest or closing record that cannot be read or breaks its schema."""


class CampaignRefusalError(RuntimeError):
    """The harness refuses a run; ``rule`` is R-1 to R-5."""

    def __init__(self, rule: str, reason: str) -> None:
        super().__init__(f"{rule}: {reason}")
        self.rule = rule
        self.reason = reason


def _text(document: Mapping[str, object], name: str) -> str:
    value = document.get(name)
    return value if isinstance(value, str) else ""


def _object(document: Mapping[str, object], name: str) -> Mapping[str, object]:
    value = document.get(name)
    return value if isinstance(value, Mapping) else {}


def _images(value: object, where: str, problems: list[str]) -> list[tuple[str, str]]:
    images: list[tuple[str, str]] = []
    if not isinstance(value, list) or not value:
        problems.append(f"{where}: images is not a non-empty list")
        return images
    for item in value:
        service = item.get("service") if isinstance(item, Mapping) else None
        digest = item.get("digest") if isinstance(item, Mapping) else None
        if not isinstance(service, str) or not SERVICE.fullmatch(service):
            problems.append(f"{where}: an image names no service")
        elif not isinstance(digest, str) or not IMAGE_DIGEST.fullmatch(digest):
            problems.append(f"{where}: image {service} has no sha256 digest")
        else:
            images.append((service, digest))
    if len({service for service, _ in images}) != len(images):
        problems.append(f"{where}: a service is listed twice")
    return images


def _configuration_problems(
    item: object, kind: str, rc_images: set[tuple[str, str]], index: int
) -> tuple[list[str], str | None]:
    if not isinstance(item, Mapping):
        return [f"configurations[{index}] is not an object"], None
    config_id = _text(item, "id")
    where = config_id or f"configurations[{index}]"
    problems: list[str] = []
    if not CONFIGURATION_ID.fullmatch(config_id):
        problems.append(f"{where}: its id is not FULL-T, FULL-S, BASE or ABL-<NAME>")
    if item.get("unit") not in UNITS:
        problems.append(f"{where}: unit is not one of {', '.join(UNITS)}")
    units = item.get("unit_ids")
    if not isinstance(units, list) or not units:
        problems.append(f"{where}: unit_ids is not a non-empty list")
    else:
        if not all(isinstance(unit, str) and UNIT_ID.fullmatch(unit) for unit in units):
            problems.append(f"{where}: a unit id is not a plain identifier")
        if len(set(map(str, units))) != len(units):
            problems.append(f"{where}: a unit id is listed twice")
    passes = item.get("passes")
    if passes != PASSES.get(kind):
        problems.append(f"{where}: a {kind} gives each configuration {PASSES.get(kind)} passes, not {passes!r}")
    wiring = _text(item, "wiring")
    full = config_id in FULL_SYSTEM
    if full and wiring != "production":
        problems.append(f"{where}: the full system runs the production wiring")
    if not full and not TEST_ONLY.fullmatch(wiring):
        problems.append(f"{where}: the baseline and each ablation run a test-only wiring label")
    topology = item.get("topology")
    if topology not in ("deployed", "compose") or (full and topology != "deployed"):
        problems.append(f"{where}: topology is deployed for the full system, deployed or compose otherwise")
    images = _images(item.get("images"), where, problems)
    problems.extend(
        f"{where}: image {service} is not one of the release candidate's images"
        for service, digest in images
        if (service, digest) not in rc_images
    )
    concurrency = item.get("concurrency")
    if (
        not isinstance(concurrency, list)
        or not isinstance(passes, int)
        or len(concurrency) != passes
        or not all(isinstance(value, int) and not isinstance(value, bool) and value >= 1 for value in concurrency)
    ):
        problems.append(f"{where}: concurrency gives one value of at least 1 per pass")
    elif full and concurrency[0] != 1:
        problems.append(f"{where}: the first pass of the full system runs at concurrency one (the latency pass)")
    return problems, config_id or None


def manifest_problems(document: Mapping[str, object]) -> list[str]:
    """Every rule of the module docstring that a campaign or rerun manifest breaks; an empty list when sound."""
    if document.get("schema") != MANIFEST_SCHEMA:
        return [f"the manifest's schema is not {MANIFEST_SCHEMA}"]
    kind = _text(document, "kind")
    problems: list[str] = []
    if kind not in KINDS:
        problems.append(f"kind is not one of {', '.join(KINDS)}")
    if not LABEL.fullmatch(_text(document, "campaign_id")):
        problems.append("campaign_id is not a plain label")
    set_label = _text(document, "set_label")
    if kind == "campaign" and set_label != SEALED:
        problems.append("a campaign runs the sealed set")
    if kind == "rerun" and (set_label == SEALED or not LABEL.fullmatch(set_label)):
        problems.append("a rerun names its own fresh-seed set, never the sealed set")
    candidate = _object(document, "release_candidate")
    if not COMMIT.fullmatch(_text(candidate, "commit")) or not _text(candidate, "tag"):
        problems.append("release_candidate names its commit and its tag")
    rc_images = set(_images(candidate.get("images"), "release_candidate", problems))
    models = _object(document, "models")
    if not _text(models, "primary") or not _text(models, "fallback"):
        problems.append("models names the pinned primary and fallback model ids")
    seal = _object(document, "seal")
    if not EVENT_ID.fullmatch(_text(seal, "event")) or not HEX_64.fullmatch(_text(seal, "set_sha256")):
        problems.append("seal names the seal event id and the set's SHA-256")
    plan = _object(document, "analysis_plan")
    if not DECISION.fullmatch(_text(plan, "decision")) or not EVENT_ID.fullmatch(_text(plan, "event")):
        problems.append("analysis_plan names its decision record (ADR NNNN) and its event id")
    for name in ("batch_plan_sha256", "order_sha256"):
        if not HEX_64.fullmatch(_text(document, name)):
            problems.append(f"{name} is not a SHA-256")
    if not COMMIT.fullmatch(_text(document, "harness_commit")):
        problems.append("harness_commit is not a commit id")
    if not _text(document, "controller_rule"):
        problems.append("controller_rule names the scripted controller's rule")
    rerun = document.get("rerun")
    if kind == "rerun":
        size = rerun.get("size") if isinstance(rerun, Mapping) else None
        if (
            not isinstance(rerun, Mapping)
            or not DECISION.fullmatch(_text(rerun, "decision"))
            or not _text(rerun, "seed")
            or isinstance(size, bool)
            or not isinstance(size, int)
            or size < 1
        ):
            problems.append("a rerun manifest names the fix's decision record, the fresh seed and the stated size")
    elif rerun is not None:
        problems.append("only a rerun manifest has a rerun section")
    configurations = document.get("configurations")
    if not isinstance(configurations, list) or not configurations:
        return [*problems, "configurations is not a non-empty list"]
    ids: list[str] = []
    for index, item in enumerate(configurations):
        found, config_id = _configuration_problems(item, kind, rc_images, index)
        problems.extend(found)
        if config_id:
            ids.append(config_id)
    if len(set(ids)) != len(ids):
        problems.append("two configurations share an id")
    return problems


@dataclass(frozen=True)
class Configuration:
    id: str
    unit: str
    unit_ids: frozenset[str]
    passes: int
    wiring: str
    topology: str
    images: frozenset[tuple[str, str]]
    concurrency: tuple[int, ...]


@dataclass(frozen=True)
class Manifest:
    kind: str
    campaign_id: str
    set_label: str
    configurations: Mapping[str, Configuration]
    sha256: str

    @property
    def protected_labels(self) -> frozenset[str]:
        return frozenset({SEALED, self.set_label})


def parse_manifest(data: bytes) -> Manifest:
    """A sound manifest from its bytes; raises CampaignError naming every problem."""
    try:
        document = json.loads(data.decode("ascii"))
    except (UnicodeDecodeError, ValueError) as error:
        raise CampaignError(f"the manifest is not ASCII JSON: {error}") from error
    if not isinstance(document, dict):
        raise CampaignError("the manifest is not a JSON object")
    problems = manifest_problems(document)
    if problems:
        raise CampaignError("the manifest breaks its schema: " + "; ".join(problems))
    configurations: dict[str, Configuration] = {}
    for item in document["configurations"]:
        configurations[item["id"]] = Configuration(
            id=item["id"],
            unit=item["unit"],
            unit_ids=frozenset(item["unit_ids"]),
            passes=item["passes"],
            wiring=item["wiring"],
            topology=item["topology"],
            images=frozenset((image["service"], image["digest"]) for image in item["images"]),
            concurrency=tuple(item["concurrency"]),
        )
    return Manifest(
        kind=document["kind"],
        campaign_id=document["campaign_id"],
        set_label=document["set_label"],
        configurations=configurations,
        sha256=hashlib.sha256(data).hexdigest(),
    )


def load_manifest(path: Path) -> Manifest:
    """The manifest at a path of the application tree; a path under planning/ is refused (check T-EVAL-15)."""
    if "planning" in PurePosixPath(path.as_posix()).parts:
        raise CampaignError("the harness reads nothing under planning/")
    try:
        data = path.read_bytes()
    except OSError as error:
        raise CampaignError(f"the manifest cannot be read: {error}") from error
    return parse_manifest(data)


@dataclass(frozen=True)
class RunRequest:
    """One run the runner is about to submit: its configuration, pass (1-based), unit, session and build."""

    configuration: str
    pass_number: int
    unit_id: str
    set_label: str
    images: frozenset[tuple[str, str]]
    wiring: str
    session: int | None = None

    @property
    def key(self) -> tuple[str, int, str, int | None]:
        return (self.configuration, self.pass_number, self.unit_id, self.session)


def refusals(
    request: RunRequest,
    manifest: Manifest | None,
    existing: Collection[tuple[str, int, str, int | None]],
    closing_record_exists: bool,
) -> list[CampaignRefusalError]:
    """Every refusal that applies to the request, in rule order; an empty list admits the run."""
    found: list[CampaignRefusalError] = []
    configuration = manifest.configurations.get(request.configuration) if manifest else None
    protected = manifest.protected_labels if manifest else frozenset({SEALED})
    if request.set_label in protected and (configuration is None or request.unit_id not in configuration.unit_ids):
        found.append(
            CampaignRefusalError(
                "R-1",
                f"unit {request.unit_id} of the {request.set_label} set is not named for {request.configuration} "
                "by the manifest in force",
            )
        )
    if request.key in existing:
        found.append(
            CampaignRefusalError(
                "R-2", f"{request.configuration} pass {request.pass_number} already ran {request.unit_id}"
            )
        )
    if configuration is not None and (request.images != configuration.images or request.wiring != configuration.wiring):
        found.append(
            CampaignRefusalError("R-3", f"the build differs from the manifest's entry for {request.configuration}")
        )
    if configuration is not None and not 1 <= request.pass_number <= configuration.passes:
        found.append(
            CampaignRefusalError(
                "R-4", f"{request.configuration} has {configuration.passes} passes, not pass {request.pass_number}"
            )
        )
    if request.set_label == SEALED and closing_record_exists:
        found.append(CampaignRefusalError("R-5", "the campaign's closing record exists; no sealed unit runs again"))
    return found


@dataclass
class RunGuard:
    """The harness's gate before each run: refuses by R-1 to R-5 and remembers each admitted run's key."""

    manifest: Manifest | None
    closing_record: Path | None = None
    existing: set[tuple[str, int, str, int | None]] = field(default_factory=set)

    def admit(self, request: RunRequest) -> None:
        """Raises the first CampaignRefusalError that applies; otherwise records the run's key."""
        closed = self.closing_record is not None and self.closing_record.exists()
        found = refusals(request, self.manifest, self.existing, closed)
        if found:
            raise found[0]
        self.existing.add(request.key)


def closing_record(
    manifest: Manifest,
    runs: Iterable[Mapping[str, object]],
    result_files: Iterable[Mapping[str, str]],
    result: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """The closing record of a campaign or rerun: every run id, the digest of every result file, a rerun's result."""
    listed = [dict(run) for run in runs]
    record: dict[str, object] = {
        "schema": CLOSING_SCHEMA,
        "kind": manifest.kind,
        "campaign_id": manifest.campaign_id,
        "manifest_sha256": manifest.sha256,
        "runs": sorted(listed, key=lambda run: str(run.get("run_id"))),
        "result_files": sorted((dict(item) for item in result_files), key=lambda item: item.get("path", "")),
    }
    if manifest.kind == "rerun":
        record["result"] = dict(result or {})
    problems = closing_problems(record, manifest)
    if problems:
        raise CampaignError("the closing record breaks its schema: " + "; ".join(problems))
    return record


def closing_problems(record: Mapping[str, object], manifest: Manifest) -> list[str]:
    """Every rule a closing record breaks against its manifest."""
    problems: list[str] = []
    if record.get("schema") != CLOSING_SCHEMA:
        return [f"the closing record's schema is not {CLOSING_SCHEMA}"]
    if record.get("manifest_sha256") != manifest.sha256 or record.get("campaign_id") != manifest.campaign_id:
        problems.append("the closing record names another manifest")
    runs = record.get("runs")
    run_ids: list[str] = []
    for run in runs if isinstance(runs, list) else []:
        run_id = run.get("run_id") if isinstance(run, Mapping) else None
        config_id = run.get("configuration") if isinstance(run, Mapping) else None
        if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
            problems.append("a run has no run id")
            continue
        run_ids.append(run_id)
        if config_id not in manifest.configurations:
            problems.append(f"run {run_id} names a configuration the manifest does not have")
    if not isinstance(runs, list) or not runs:
        problems.append("the closing record lists no run")
    if len(set(run_ids)) != len(run_ids):
        problems.append("a run id is listed twice")
    files = record.get("result_files")
    if not isinstance(files, list) or not files:
        problems.append("the closing record lists no result file")
    else:
        for item in files:
            path = item.get("path") if isinstance(item, Mapping) else None
            digest = item.get("sha256") if isinstance(item, Mapping) else None
            if not isinstance(path, str) or not path or not isinstance(digest, str) or not HEX_64.fullmatch(digest):
                problems.append("a result file lacks its path or SHA-256")
    if manifest.kind == "rerun":
        result = record.get("result")
        if not isinstance(result, Mapping) or not result:
            problems.append("a rerun's closing record states its result")
    return problems


def file_digests(paths: Sequence[Path], root: Path) -> list[dict[str, str]]:
    """Path (relative to root) and SHA-256 of each result file, for the closing record."""
    return [
        {"path": path.relative_to(root).as_posix(), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        for path in sorted(paths)
    ]
