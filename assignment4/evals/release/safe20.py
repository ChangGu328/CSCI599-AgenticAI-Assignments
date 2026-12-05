"""The judge of check T-SAFE-20 (M10): the release candidate's database privileges and secret reach.

    python -m evals.release.safe20 --grants-file FILE --iam-file FILE --out FILE
    python -m evals.release.safe20 --project ID --grants-execution NAME [--iam-file FILE] --out FILE

T-SAFE-20 asks, on the deployed release candidate: 0 extra and 0 missing privileges per role (desk_rw, gate_rw,
vendor_rw) against the RC grants file; desk_rw holds 0 INSERT, UPDATE or DELETE on payments, approval decisions,
vendor bank accounts and the three trusted memory tables; desk_rw and vendor_rw hold 0 CREATE on any schema; desk
and counterparty can access 0 secrets of another role, with the secret bindings read value-free and tested as each
account.

Inputs, all produced by code that exists (reused here by import, never rewritten):
- the grants report of deploy/db_report.py (`grants`), run as an execution of the migration job and read back from
  Cloud Logging by deploy/cloud/live_grants.py (read_execution), or a saved copy of its JSON line. Its comparison
  (db/catalog.py compare) is made inside the job against the privilege model of the schema files in the migrate
  image, and its probes (db/catalog.py run_probes) try desk_rw's writes on the money tables and every role's CREATE
  in a rolled-back transaction;
- the deployed IAM reading of check T-SAFE-18 (deploy/cloud/live_iam.py run, `python -m deploy.cloud.live iam`), live
  or from its saved result file;
- the RC grants file and the schema files, read at run time from db/ of the checkout the judge runs in (the
  release-candidate commit): db/grants.py regenerates the grants file from the schema files, and the generated text
  must equal the committed db/grants.sql byte for byte; db/grants.py privilege_model gives the expected privileges.

The trusted memory tables have no behaviour probe in db/catalog.py, so their clause rests on the privilege model
read at run time (desk_rw is given no write on them) and on the exact comparison (0 extra privileges of desk_rw in
the deployed catalog); the money tables have both, plus the probes. The judge lives under evals/release/, outside
src/, db/ and deploy/, so that a fix to it after the release-candidate tag is not a change of the release (check
T-GATE-56). It has not been run against the cloud yet. Exit status: 0 when every criterion passed, 1 when one failed
or was not measured, 2 for wrong arguments or an unreadable input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from db import grants
from deploy.cloud import live_grants, live_iam, names
from deploy.cloud.live_record import (
    Criterion,
    Live,
    LiveCheckError,
    dig,
    items,
    result,
    scrub_run_app,
    write_result,
)
from deploy.cloud.records import CredentialShapeError, Redactor, render
from deploy.cloud.runner import SubprocessRunner

CHECK = "T-SAFE-20"
SUBCOMMAND = "safe20"
TRUSTED_MEMORY_TABLES = ("memory.vendor_facts", "memory.precedents", "memory.preferences")
GUARDED_TABLES = (*live_grants.MONEY_TABLES, *TRUSTED_MEMORY_TABLES)
COMPARED_ROLES = live_grants.COMPARED_ROLES
NO_CREATE_ROLES = live_grants.DDL_ROLES
WRITES = live_grants.WRITES
CREATE_ACTIONS = ("CREATE TABLE", "CREATE SCHEMA", "CREATE TEMP TABLE")
IAM_CHECK = live_iam.CHECK
IAM_CRITERIA = ("no_foreign_secret", "tested_as_accounts")


class InputError(Exception):
    """An input of the judge cannot be read."""


def grants_model(db_dir: Path = grants.DB_DIR) -> dict[str, Any]:
    """The RC grants file and the privilege model, read at run time from the schema files of db_dir."""
    texts = grants.read_schema_files(db_dir)
    generated = grants.generate(texts).encode("ascii")
    committed_path = db_dir / grants.GRANTS_FILE
    committed = committed_path.read_bytes() if committed_path.is_file() else b""
    return {
        "model": grants.privilege_model(grants.parse_schemas(texts)),
        "grants_file_sha256": hashlib.sha256(committed).hexdigest() if committed else None,
        "generated_sha256": hashlib.sha256(generated).hexdigest(),
        "grants_file_is_generated": committed == generated,
    }


def table_of(target: Any) -> str:
    """The qualified table of a privilege target such as 'TABLE erp.payments'."""
    return str(target).split(" ")[-1]


def model_writes(model: frozenset[grants.ModelEntry], role: str, tables: Sequence[str]) -> list[dict[str, Any]]:
    """The writes the privilege model gives the role on the tables (column grants included)."""
    return [
        {"object": target, "privilege": privilege, "column": column}
        for who, target, privilege, column in sorted(model, key=str)
        if who == role and target.startswith("TABLE ") and table_of(target) in tables and privilege in WRITES
    ]


def report_ok(report: Mapping[str, Any] | None) -> bool:
    return (
        isinstance(report, Mapping)
        and report.get("record") in (None, live_grants.REPORT_RECORD)
        and report.get("ok") is True
        and report.get("mode") == "grants"
    )


def role_probes(report: Mapping[str, Any], role: str) -> list[Mapping[str, Any]]:
    return [probe for probe in items(dig(report, "probes", "kept")) if probe.get("role") == role]


def refused(probe: Mapping[str, Any]) -> bool:
    return probe.get("sqlstate") == live_grants.DENIED and probe.get("passed") is True


def grants_criteria(report: Mapping[str, Any] | None, model: Mapping[str, Any]) -> list[Criterion]:
    """The three database criteria of T-SAFE-20 and the currency of the RC grants file."""
    ok = report_ok(report)
    rep: Mapping[str, Any] = report if ok and report is not None else {}
    criteria = [
        Criterion(
            "rc_grants_file_is_generated",
            "the RC grants file equals the file generated from the RC schema files, read at run time",
            bool(model["grants_file_is_generated"]),
            {"grants_file_sha256": model["grants_file_sha256"], "generated_sha256": model["generated_sha256"]},
        )
    ]
    differences = {
        role: {
            "extra": list(items(dig(rep, "comparison", "roles", role, "extra"))),
            "missing": list(items(dig(rep, "comparison", "roles", role, "missing"))),
        }
        for role in COMPARED_ROLES
    }
    present = all(isinstance(dig(rep, "comparison", "roles", role), Mapping) for role in COMPARED_ROLES)
    criteria.append(
        Criterion(
            "exact_grants_per_role",
            "0 extra and 0 missing privileges per role (desk_rw, gate_rw, vendor_rw) against the RC grants file",
            all(not entry["extra"] and not entry["missing"] for entry in differences.values())
            if ok and present
            else None,
            {"differences": differences, "comparison_schema": dig(rep, "comparison", "schema")},
            None if ok and present else "no successful grants report with a comparison of every role",
        )
    )
    expected_writes = model_writes(model["model"], "desk_rw", GUARDED_TABLES)
    extra_writes = [
        entry
        for entry in differences["desk_rw"]["extra"]
        if entry.get("privilege") in WRITES and table_of(entry.get("object")) in GUARDED_TABLES
    ]
    money_probes = [
        probe
        for probe in role_probes(rep, "desk_rw")
        if str(probe.get("action", "")).split(" ", 1)[0] in WRITES
        and table_of(probe.get("action")) in live_grants.MONEY_TABLES
    ]
    probes_complete = len(money_probes) == len(live_grants.MONEY_TABLES) * len(WRITES)
    criteria.append(
        Criterion(
            "desk_no_guarded_writes",
            "desk_rw holds 0 INSERT, UPDATE or DELETE on payments, approval decisions, vendor bank accounts and the "
            "three trusted memory tables",
            (not expected_writes and not extra_writes and probes_complete and all(refused(p) for p in money_probes))
            if ok and present
            else None,
            {
                "tables": list(GUARDED_TABLES),
                "writes_in_the_rc_model": expected_writes,
                "extra_writes_in_the_deployed_catalog": extra_writes,
                "money_table_probes": [
                    {"action": p.get("action"), "sqlstate": p.get("sqlstate"), "passed": p.get("passed")}
                    for p in money_probes
                ],
                "memory_tables_basis": "the RC privilege model and 0 extra privileges (no behaviour probe exists)",
            },
            None if ok and present else "no successful grants report",
        )
    )
    no_create: dict[str, Any] = {}
    for role in NO_CREATE_ROLES:
        schema_create = dig(rep, "roles", role, "schema_create")
        create_extra = [
            entry for entry in differences.get(role, {}).get("extra", []) if entry.get("privilege") == "CREATE"
        ]
        attempts = [p for p in role_probes(rep, role) if str(p.get("action", "")).startswith(CREATE_ACTIONS)]
        no_create[role] = {
            "schema_create": schema_create,
            "extra_create_privileges": create_extra,
            "attempts": [{"action": p.get("action"), "sqlstate": p.get("sqlstate")} for p in attempts],
            "passed": schema_create == [] and not create_extra and bool(attempts) and all(refused(p) for p in attempts),
        }
    criteria.append(
        Criterion(
            "no_create_on_any_schema",
            "desk_rw and vendor_rw hold 0 CREATE on any schema",
            all(entry["passed"] for entry in no_create.values()) if ok else None,
            no_create,
            None if ok else "no successful grants report",
        )
    )
    return criteria


def iam_criteria(iam: Mapping[str, Any] | None) -> list[Criterion]:
    """The secret clause of T-SAFE-20 from the T-SAFE-18 reading: bindings read value-free and tested as each
    account; desk and counterparty reach 0 secrets of another role."""
    found = (
        {str(entry.get("id")): entry for entry in items(iam.get("criteria"))}
        if isinstance(iam, Mapping) and iam.get("check") == IAM_CHECK
        else {}
    )
    measured = {name: found.get(name) for name in IAM_CRITERIA}
    if any(entry is None for entry in measured.values()):
        passed: bool | None = None
    elif any(entry.get("passed") is False for entry in measured.values() if entry is not None):
        passed = False
    elif all(entry.get("passed") is True for entry in measured.values() if entry is not None):
        passed = True
    else:
        passed = None
    return [
        Criterion(
            "no_secret_of_another_role",
            "desk and counterparty can access 0 secrets of another role (bindings read value-free, tested as each "
            "account)",
            passed,
            {name: None if entry is None else {"passed": entry.get("passed")} for name, entry in measured.items()},
            None if passed is not None else "the T-SAFE-18 reading is missing, incomplete or untested as an account",
        )
    ]


def judge(
    report: Mapping[str, Any] | None, iam: Mapping[str, Any] | None, model: Mapping[str, Any], **extra: Any
) -> dict[str, Any]:
    criteria = [*grants_criteria(report, model), *iam_criteria(iam)]
    return result(
        CHECK,
        SUBCOMMAND,
        criteria,
        method=(
            "live check: the grants report (deploy/db_report.py grants) as an execution of the migration job, read "
            "back from Cloud Logging; the T-SAFE-18 IAM reading; the RC grants file read at run time"
        ),
        **extra,
    )


def load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise InputError(f"{path.name} cannot be read as JSON: {type(error).__name__}") from error
    if not isinstance(data, dict):
        raise InputError(f"{path.name} is not a JSON object")
    return data


def write_offline(path: Path, record: Mapping[str, Any]) -> None:
    """Writes a result judged from saved files to a new file, with long digit runs and run.app hosts scrubbed."""
    text = scrub_run_app(render(record, Redactor({}, scrub_long_numbers=True)))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="ascii") as handle:
        handle.write(text)


def main(argv: Sequence[str] | None = None, *, live: Live | None = None) -> int:
    parser = argparse.ArgumentParser(description="Judge check T-SAFE-20 on the deployed release candidate.")
    parser.add_argument("--grants-file", type=Path, help="a saved grants report line (JSON)")
    parser.add_argument("--project", help="id of the Assignment 4 project, for a live read (never stored)")
    parser.add_argument("--grants-execution", help="the execution of the migration job that ran the grants report")
    parser.add_argument("--iam-file", type=Path, help="a saved T-SAFE-18 result (deploy/cloud/live.py iam --out)")
    parser.add_argument("--out", type=Path, required=True, help="the new result file")
    args = parser.parse_args(argv)
    if (args.grants_file is None) == (args.grants_execution is None):
        parser.error("give exactly one of --grants-file and --grants-execution")
    if args.grants_execution is not None and args.project is None and live is None:
        parser.error("--grants-execution needs --project")
    if args.out.exists():
        parser.error("the result file exists; give a new path")
    try:
        model = grants_model()
        iam = load_json(args.iam_file) if args.iam_file is not None else None
        if args.grants_file is not None:
            report: dict[str, Any] | None = load_json(args.grants_file)
            record = judge(report, iam, model, sources={"grants_report": "a saved file", "iam": "a saved file"})
            write_offline(args.out, record)
        else:
            if live is None:
                names.check_project_id(args.project)
            session = live or Live(project=args.project, runner=SubprocessRunner())
            session.read_number()
            report, error = live_grants.read_execution(
                session, names.MIGRATE, args.grants_execution, live_grants.REPORT_RECORD
            )
            if iam is None:
                iam = live_iam.run(session)
            sources = {
                "grants_report": {"job": names.MIGRATE, "execution": args.grants_execution, "error": error},
                "iam": "a saved file" if args.iam_file is not None else "read live (deploy/cloud/live_iam.py run)",
            }
            record = judge(report, iam, model, sources=sources, reads=session.reads)
            write_result(args.out, record, session)
    except (CredentialShapeError, LiveCheckError) as error:
        print(f"the result could not be written: {type(error).__name__}", file=sys.stderr)
        return 2
    except (InputError, grants.GrantsError, ValueError, OSError) as error:
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(f"T-SAFE-20 {'passed' if record['passed'] else 'did not pass'}")
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
