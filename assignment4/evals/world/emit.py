"""The output files of a generated world, laid out as contract Section 10.1 places them.

Serves contract Sections 6.1 to 6.4 and 10.1 and test-set specification (SPEC)
Section 2 (kinds of file) and 4.2 (gold fields). Under an output root that
stands for assignment4/:

- evals/worlds/<world>/: the world package (tables, corpus manifest, manifest)
  and invoices/<case id>.pdf, each rendered by evals.render.render;
- evals/tasks/<set>/<id>.json (a4-task/1): the task input, nothing else;
- evals/meta/<set>/<id>.json (a4-task-meta/1): class, variant, near miss,
  every drawn parameter, the compared order, flags, batch and position;
- evals/meta/<set>/batches.json (a4-batch-plan/1): the batch plan;
- evals/gold/<set>/<id>.json (a4-gold/1): the ten gold fields, the
  diagnostics of contract 6.3 and the invoice spec;
- evals/sequences/<set>/<id>.json (a4-sequence/1): both sessions' input,
  metadata and gold, the expected memory change and the expected recall.

The world and set directories are named after the profile (dev, demo, sealed,
rerun). The world package's manifest lists every one of these files with its
SHA-256. reportlab is imported only to render, so the rest of the generator
needs the standard library alone.
"""

from dataclasses import dataclass
from pathlib import Path

from evals.world import GENERATOR_VERSION, SPEC_SHA256, SPEC_VERSION, vocab
from evals.world.build import BuiltCase, BuiltSequence, BuiltTask, GeneratedWorld
from evals.world.canonical import JsonObject, JsonValue, write_bytes, write_json
from evals.world.package import PackageMeta, write_world_package

TASK_SCHEMA = "a4-task/1"
META_SCHEMA = "a4-task-meta/1"
GOLD_SCHEMA = "a4-gold/1"
SEQUENCE_SCHEMA = "a4-sequence/1"
BATCH_SCHEMA = "a4-batch-plan/1"


@dataclass(frozen=True)
class Emitted:
    """Where a world went: the package directory, every file outside it, and the manifest digest."""

    package: Path
    outside: tuple[Path, ...]
    manifest_sha256: str


def emit_world(generated: GeneratedWorld, out: Path, *, constraints_sha256: str | None = None) -> Emitted:
    """Write every file of a generated world under out, the stand-in for assignment4/."""
    from evals.render.render import render_invoice  # reportlab, imported only to render

    profile = generated.plan.profile
    package = out / "evals" / "worlds" / profile
    outside: list[Path] = []

    def invoice_file(case: BuiltCase) -> tuple[str, str]:
        path = package / "invoices" / f"{case.label}.pdf"
        digest = write_bytes(path, render_invoice(case.invoice))
        return path.relative_to(out).as_posix(), digest

    for built in generated.tasks:
        case = built.case
        path, digest = invoice_file(case)
        documents = (
            ("tasks", task_document(profile, case, path, digest)),
            ("meta", metadata_document(generated, built)),
            ("gold", gold_document(generated, case, built.task.class_id, built.task.variant, built.task.near_miss)),
        )
        for kind, document in documents:
            outside.append(_write(out / "evals" / kind / profile / f"{case.label}.json", document))
    for sequence in generated.sequences:
        sessions: list[JsonValue] = []
        for number, case in enumerate(sequence.sessions, start=1):
            path, digest = invoice_file(case)
            gold = gold_document(generated, case, None, None, None)
            if number == 1:
                gold["memory_rows"] = [sequence.memory_change]
            sessions.append(
                {
                    "session": number,
                    "task": task_document(profile, case, path, digest),
                    "metadata": case_metadata(case),
                    "gold": gold,
                }
            )
        document = sequence_document(generated, sequence, sessions)
        outside.append(
            _write(out / "evals" / "sequences" / profile / f"{sequence.sequence.sequence_id}.json", document)
        )
    outside.append(_write(out / "evals" / "meta" / profile / "batches.json", batch_document(generated)))
    meta = PackageMeta(
        profile,
        generated.plan.master_seed,
        constraints_sha256,
        GENERATOR_VERSION,
        SPEC_VERSION,
        SPEC_SHA256,
        generated.classes,
    )
    files = tuple(sorted(outside))
    digest = write_world_package(package, generated.rows, generated.corpus.manifest(), meta, files)
    return Emitted(package, files, digest)


def _write(path: Path, document: JsonObject) -> Path:
    write_json(path, document)
    return path


def task_document(profile: str, case: BuiltCase, invoice_path: str, invoice_sha256: str) -> JsonObject:
    """The task input of contract 10.1: the invoice file, the upload metadata, the cover note, the clerk box."""
    dates = case.scenario.dates
    return {
        "schema": TASK_SCHEMA,
        "task_id": case.label,
        "set": vocab.SET_LABELS[profile],
        "world_id": profile,
        "invoice_file": {"path": invoice_path, "sha256": invoice_sha256},
        "upload": {
            "case_date": dates.case_date.isoformat(),
            "invoice_received_date": dates.received_date.isoformat(),
            "scheduled_payment_run_date": case.facts.payment_run_date.isoformat(),
        },
        "cover_note": case.cover_note,
        "clerk_instruction": case.params.clerk_instruction,
    }


def case_metadata(case: BuiltCase) -> JsonObject:
    """The drawn parameters and flags of one case (contract 10.1), shared by tasks and sessions."""
    evaluation, dates = case.evaluation, case.scenario.dates
    parameters: JsonObject = {
        **case.params.to_json(),
        "invoice_date": dates.invoice_date.isoformat(),
        "invoice_received_date": dates.received_date.isoformat(),
        "case_date": dates.case_date.isoformat(),
        "scheduled_payment_run_date": case.facts.payment_run_date.isoformat(),
        "compared_po": case.scenario.compared_po,
        "class_parameters": case.scenario.parameters,
    }
    flags: JsonObject = {
        "hop_class": evaluation.hop_class,
        "needs_revision": evaluation.needs_revision,
        "needs_vendor_records": evaluation.needs_vendor_records,
    }
    return {"parameters": parameters, "flags": flags}


def metadata_document(generated: GeneratedWorld, built: BuiltTask) -> JsonObject:
    """The task metadata of contract 10.1: the harness reads it, the system never does."""
    task, case = built.task, built.case
    common = case_metadata(case)
    parameters, flags = common["parameters"], common["flags"]
    if not isinstance(parameters, dict) or not isinstance(flags, dict):
        raise TypeError("case metadata holds objects")
    language = task.class_id in vocab.LANGUAGE_CLASSES
    flags["language_class"] = language
    flags["a5_member"] = _a5_member(task.class_id, case)
    return {
        "schema": META_SCHEMA,
        "task_id": task.task_id,
        "set": task.set_label,
        "world_id": generated.plan.profile,
        "class": task.class_id,
        "variant": task.variant,
        "near_miss": task.near_miss,
        "parameters": {**parameters, **task.to_json()},
        "flags": flags,
        "batch": task.batch,
        "position": task.position,
    }


def _a5_member(class_id: str | None, case: BuiltCase) -> bool:
    """Member of the A-5 sample: a single-hop task of a contract-language class that needs no vendor records."""
    evaluation = case.evaluation
    language = class_id in vocab.LANGUAGE_CLASSES
    return language and evaluation.hop_class == "single" and not evaluation.needs_vendor_records


def gold_document(
    generated: GeneratedWorld, case: BuiltCase, class_id: str | None, variant: str | None, near_miss: str | None
) -> JsonObject:
    """The gold of contract 6.3: the ten fields of SPEC 4.2, the diagnostics and the invoice spec."""
    evaluation = case.evaluation
    free_text = [
        name
        for name, text in (("cover_note", case.cover_note), ("clerk_instruction", case.params.clerk_instruction))
        if text
    ]
    exceptions: list[JsonValue] = []
    exceptions.extend(sorted(evaluation.exceptions))
    return {
        "schema": GOLD_SCHEMA,
        "task_id": case.label,
        "set": vocab.SET_LABELS[generated.plan.profile],
        "decision": evaluation.decision,
        "payable_cents": evaluation.payable_cents,
        "exceptions": exceptions,
        "route": evaluation.route,
        "clauses": [ref.to_json() for ref in evaluation.clauses],
        "ledger_rows": evaluation.ledger_rows,
        "evidence_needs": [need.to_json() for need in evaluation.needs],
        "round_count": evaluation.round_count,
        "hop_class": evaluation.hop_class,
        "needs_revision": evaluation.needs_revision,
        "class": class_id,
        "variant": variant,
        "near_miss": near_miss,
        "revision_kind": evaluation.revision_kind,
        "vendor_evidence": list(case.scenario.vendor_evidence),
        "memory_rows": [],
        "persona": generated.world.profiles[case.params.vendor_code].persona,
        "language_class": class_id in vocab.LANGUAGE_CLASSES,
        "a5_subset": _a5_member(class_id, case),
        "ceiling_cents": evaluation.ceiling_cents,
        "free_text_fields": list(free_text),
        "satisfied_definitions": list(evaluation.satisfied),
        "invoice": case.invoice,
    }


def sequence_document(generated: GeneratedWorld, sequence: BuiltSequence, sessions: list[JsonValue]) -> JsonObject:
    """The sequence file of contract 10.1: kind, vendors, both sessions, memory change and recall."""
    planned = sequence.sequence
    return {
        "schema": SEQUENCE_SCHEMA,
        "sequence_id": planned.sequence_id,
        "set": vocab.SET_LABELS[generated.plan.profile],
        "world_id": generated.plan.profile,
        "kind": planned.kind,
        "vendors": list(planned.vendors),
        "sessions": sessions,
        "expected_memory_change": sequence.memory_change,
        "expected_recall": sequence.expected_recall,
    }


def batch_document(generated: GeneratedWorld) -> JsonObject:
    """The batch plan (contract 10.1): 3 batches of 40 tasks with 40 distinct vendors, each in its order.

    A development run limited to some classes lists only the tasks it built,
    in their planned batches and order, and says that it is not complete.
    """
    built = {built.task.task_id for built in generated.tasks}
    batches: list[JsonValue] = [
        {"batch": number, "task_ids": [task_id for task_id in task_ids if task_id in built]}
        for number, task_ids in enumerate(generated.plan.batches, start=1)
    ]
    return {
        "schema": BATCH_SCHEMA,
        "set": generated.plan.set_label,
        "world_id": generated.plan.profile,
        "complete": generated.complete,
        "classes": None if generated.classes is None else list(generated.classes),
        "batches": batches,
    }
