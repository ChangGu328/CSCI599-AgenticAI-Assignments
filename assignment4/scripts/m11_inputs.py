"""The readers and the writer that the M11 judges share (scripts/m11_judges.py and scripts/m11_trace_judges.py).

Inputs:

- rows files of the campaign (schema ``a4-campaign-rows/1`` of evals.harness.campaign_rows). Each row is checked
  with that module's ``from_json``; the check that no run is repeated is left to the judge (``repeated_runs``), so a
  repeated run is a failed condition of the judge, not an unreadable file;
- the campaign manifest (``a4-campaign-manifest/1`` of evals.harness.campaign), checked by its ``parse_manifest``,
  with the document kept for the fields the parsed manifest drops (release candidate, models, seal);
- case traces: desk's trace panel as ``/cases/<id>/trace.json`` serves it (desk.tracepanel.panel_columns), which the
  campaign runner keeps per delivered case at ``<out_dir>/traces/<run_id>.json``, bare or in its wrapper of schema
  ``a4-campaign-trace/1`` (the panel under ``trace``, with the ``run_id`` and ``case_id`` it belongs to); a missing
  file is reported by the judge, a file that is not a panel, or a wrapper of another run, is unreadable input;
- gold labels: ``<gold_dir>/<unit_id>.json``, read only for the units that the rows name, after the passes.

A result is written once, to a new file (an existing file is refused), as indented ASCII JSON with sorted keys; the
inputs are named in it by file name and SHA-256, never by path. ``InputError`` is the judges' exit status 2.
Standard library and the repository's own modules only; no model call, network or database.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.harness import campaign, campaign_rows  # noqa: E402
from evals.harness.campaign_rows import CampaignRow  # noqa: E402
from evals.report import plan_checks  # noqa: E402

type Key = tuple[str, int, str, int | None]
QUANTILE_METHOD = "nearest_rank"
# The campaign runner's wrapper of a kept trace (evals/harness/campaign_run.py): run_id, case_id and the panel.
TRACE_SCHEMA = "a4-campaign-trace/1"
LISTED = 20  # the most ids a problem names before it says how many more there are


class InputError(ValueError):
    """An input that a judge cannot read: the judge exits 2 and writes nothing."""


def digest(path: Path) -> dict[str, str]:
    return {"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise InputError(f"{path.name} is not readable JSON: {type(error).__name__}") from error


def read_rows(paths: Sequence[Path]) -> list[CampaignRow]:
    """Every row of the rows files, each checked against the row schema, in file order."""
    if not paths:
        raise InputError("no rows file was given")
    rows: list[CampaignRow] = []
    for path in paths:
        document = read_json(path)
        if not isinstance(document, Mapping) or document.get("schema") != campaign_rows.ROWS_SCHEMA:
            raise InputError(f"{path.name} is not a rows file of schema {campaign_rows.ROWS_SCHEMA}")
        items = document.get("rows")
        if not isinstance(items, list) or not all(isinstance(item, Mapping) for item in items):
            raise InputError(f"{path.name} does not hold a list of rows")
        try:
            rows.extend(campaign_rows.from_json(item) for item in items)
        except campaign_rows.RowError as error:
            raise InputError(f"{path.name}: {error}") from error
    return rows


def repeated_runs(rows: Iterable[CampaignRow]) -> list[str]:
    """No run is repeated (R-2): a key with two delivered runs, or a run id that two delivered rows share."""
    keys: dict[Key, int] = {}
    run_ids: dict[str, int] = {}
    for row in rows:
        if row.delivered:
            keys[row.key] = keys.get(row.key, 0) + 1
            run_ids[row.run_id] = run_ids.get(row.run_id, 0) + 1
    found = [
        f"{key[0]} pass {key[1]} unit {key[2]} session {key[3]} has {n} delivered runs"
        for key, n in keys.items()
        if n > 1
    ]
    return found + [f"run id {run_id} names {n} delivered rows" for run_id, n in run_ids.items() if n > 1]


def read_manifest(path: Path) -> tuple[campaign.Manifest, dict[str, Any]]:
    """The parsed manifest and its document; a manifest that breaks its schema is unreadable input."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise InputError(f"the manifest cannot be read: {type(error).__name__}") from error
    try:
        manifest = campaign.parse_manifest(data)
    except campaign.CampaignError as error:
        raise InputError(str(error)) from error
    document: dict[str, Any] = json.loads(data.decode("ascii"))
    return manifest, document


def rc_images(document: Mapping[str, Any]) -> dict[str, str]:
    """The release candidate's images, service to digest, from a sound manifest document."""
    return {item["service"]: item["digest"] for item in document["release_candidate"]["images"]}


def expected_keys(configuration: campaign.Configuration) -> set[tuple[str, int | None]]:
    """The (unit, session) pairs that one full pass of a configuration delivers."""
    sessions: tuple[int | None, ...] = (1, 2) if configuration.unit == "sequence" else (None,)
    return {(unit, session) for unit in configuration.unit_ids for session in sessions}


def named(ids: Iterable[str]) -> str:
    listed = sorted(ids)
    shown = ", ".join(listed[:LISTED])
    return shown + (f" and {len(listed) - LISTED} more" if len(listed) > LISTED else "")


def read_trace(directory: Path, run_id: str, case_id: str | None = None) -> Mapping[str, Any] | None:
    """The trace panel kept for a run, or None when the runner kept none; a file that is not a panel is refused.

    The file is the panel itself, or the runner's wrapper (``TRACE_SCHEMA``: ``run_id``, ``case_id`` and the panel
    under ``trace``), whose run id and case id must be the row's."""
    path = directory / f"{run_id}.json"
    if not path.is_file():
        return None
    panel = read_json(path)
    if isinstance(panel, Mapping) and panel.get("schema") == TRACE_SCHEMA:
        if panel.get("run_id") != run_id or (case_id is not None and panel.get("case_id") != case_id):
            raise InputError(f"trace {path.name} names another run or case")
        panel = panel.get("trace")
    found = plan_checks.panel_problems(panel)
    if found:
        raise InputError(f"trace {path.name} is not desk's trace panel: " + "; ".join(found))
    loaded: Mapping[str, Any] = panel
    return loaded


def read_gold(directory: Path, unit_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """The gold labels of the named units; a unit without a gold file is unreadable input."""
    gold: dict[str, dict[str, Any]] = {}
    for unit in sorted(set(unit_ids)):
        if not campaign.UNIT_ID.fullmatch(unit):
            raise InputError(f"unit id {unit!r} is not a plain identifier")
        document = read_json(directory / f"{unit}.json")
        if not isinstance(document, dict):
            raise InputError(f"the gold file of {unit} is not an object")
        gold[unit] = document
    return gold


def write_once(out: Path, result: Mapping[str, Any]) -> bool:
    """Writes the result to a new file; False, writing nothing, when the file exists."""
    if out.exists():
        return False
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(result, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
    return True
