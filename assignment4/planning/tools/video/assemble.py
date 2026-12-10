#!/usr/bin/env python3
"""Front end of the demo video assembler (Assignment 4, M12 planning tool; not part of the archive).

Writes the JSON plan (schema a4-video-plan/1) that assemble.swift renders into a 1920x1080, 30 fps H.264 video
with one AAC track (MP4), runs it, and writes beside the MP4 a timestamp table (Markdown) and a JSON record with
the MP4's SHA-256, its duration as AVFoundation reads it back, and its streams.

Each beat's segment is exactly as long as its narration audio file (the TTS files of check T-GATE-83, used
unchanged; their digests are compared with planning/evidence/m10-t-gate-83-narration-tts-v2-20261207.json before
anything is rendered). The narration text and the feature captions come from the narration draft; the caption
cards are sentence groups of at most 110 characters, timed in proportion to their word counts across the measured
narration part of each file; the last card stays through the trailing silence.

Commands, run from the assignment directory with `uv run --no-sync python planning/tools/video/assemble.py`:

  fallback --run m10-g82-01
      The video from the end-of-beat screenshots of a passing M10 storyboard run (rc-4, deployed, live model),
      framed by planning/tools/video/fallback-shots-<run>.json.
  live --run-log <folder>/runs/<run>.json --frames <folder>/frames --name <name>
      The video from the frames that record_live.py captured during one live run: per beat the frames between the
      beat's start and end (UTC, from the run log), without the frames inside the logged model-wait and redeploy
      cuts (the last frame of each page inside a cut is kept), each cut labelled on screen with its measured length.
  stills --video <mp4> --at <seconds>...
      PNG stills of an MP4 (AVAssetImageGenerator), into <out>/stills.

Inputs outside the repository are found under --a4out (default: the A4OUT environment variable, otherwise
~/Documents/CSCI599-AgenticAI/Assignments/Assignment4). Outputs go to --out (default <a4out>/m12-video). The Swift
binary is compiled into <out>/build (swiftc -O) and rebuilt when assemble.swift changes. Standard library only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ASSIGNMENT = HERE.parents[2]
SWIFT_SOURCE = HERE / "assemble.swift"
TIMING = ASSIGNMENT / "planning" / "evidence" / "m10-t-gate-83-narration-tts-v2-20261207.json"
STORYBOARD = ASSIGNMENT / "docs" / "storyboard.md"

# The claimed features in the handout's words, in the README's order.
FEATURES = (
    "Multi-step planning with self-correction",
    "Human-in-the-loop approval workflows",
    "Multi-agent collaboration via A2A protocol",
    "Agentic RAG with iterative retrieval",
    "Long-term memory with cross-session persistence",
)
OPENING_TITLE = "Advanced features claimed (named in the handout's words)"
OPENING_SECONDS = 5.0
RC_LABEL = "Countersign rc-4 (commit b0b9a26d)"
RC_COMMIT = "b0b9a26de17e179f138bdb1021228868fdedcca1"
NARRATION_NOTE = "Narration: AI-generated voice (macOS say)"
CASE1_INVOICE = "MAL-9562421"
CAPTION_LIMIT = 110
CAPTION_SLACK = 8  # a sentence up to this many characters over the limit stays whole on one card
# Beat captions that docs/storyboard.md asks for besides the feature names.
BEAT_EXTRA = {
    "beat-1": ("Grants file: db/grants.sql",),
    "beat-7": ("guardrail function: scan_upload",),
}
CUT_LABEL_SECONDS = 4.5
UUID_TAIL = re.compile(r"\b([0-9a-f]{8})-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
VISIBLE_HEIGHT = 1080 - 132 - 156  # the frame area between the top band and the caption band of assemble.swift
HEADING = re.compile(r"^### (beat-\d+): (.+)$")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")
CLAUSE_END = re.compile(r"(?<=[;:,])\s+")
GUARDRAIL_TERM = re.compile(r"guardrail term: ([^;)]+)")


class AssembleError(RuntimeError):
    """An input is missing or does not match what the video needs."""


# ---------------------------------------------------------------------------------------------------------
# Small helpers


def default_a4out() -> Path:
    named = os.environ.get("A4OUT")
    if named:
        return Path(named)
    return Path.home() / "Documents" / "CSCI599-AgenticAI" / "Assignments" / "Assignment4"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AssembleError(f"cannot read {path}: {error}") from error


def write_new(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.partial")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def relative(path: Path, *roots: Path) -> str:
    """The path relative to the first root that holds it (so no record names a home folder)."""
    resolved = path.resolve()
    for root in roots:
        try:
            return resolved.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
    return path.name


def parse_utc(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(dt.UTC)


def clock(moment: dt.datetime) -> str:
    return moment.strftime("%H:%M:%S")


def mmss(seconds: float) -> str:
    whole = int(seconds + 0.5)
    return f"{whole // 60}:{whole % 60:02d}"


def png_size(path: Path) -> tuple[int, int]:
    with path.open("rb") as handle:
        head = handle.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise AssembleError(f"{path} is not a PNG file")
    width, height = struct.unpack(">II", head[16:24])
    return int(width), int(height)


def aiff_seconds(path: Path) -> float:
    """The length of an AIFF or AIFF-C file from its COMM chunk (sample frames over the sample rate)."""
    with path.open("rb") as handle:
        header = handle.read(12)
        if header[:4] != b"FORM" or header[8:12] not in (b"AIFF", b"AIFC"):
            raise AssembleError(f"{path} is not an AIFF file")
        while True:
            chunk = handle.read(8)
            if len(chunk) < 8:
                raise AssembleError(f"{path} has no COMM chunk")
            name, size = chunk[:4], struct.unpack(">I", chunk[4:])[0]
            body = handle.read(size + (size & 1))
            if name == b"COMM":
                frames = int(struct.unpack(">I", body[2:6])[0])
                exponent = int(struct.unpack(">H", body[8:10])[0])
                mantissa = int(struct.unpack(">Q", body[10:18])[0])
                rate = mantissa * 2.0 ** ((exponent & 0x7FFF) - 16383 - 63)
                return float(frames) / rate


# ---------------------------------------------------------------------------------------------------------
# Narration, captions and labels


def parse_narration(path: Path) -> dict[str, dict[str, str]]:
    """Per beat id: the heading title, the feature caption line and the narration quote of the draft."""
    beats: dict[str, dict[str, Any]] = {}
    current: dict[str, Any] | None = None
    quoting = False
    for line in path.read_text(encoding="utf-8").splitlines():
        heading = HEADING.match(line)
        if heading:
            current = {"title": heading.group(2).strip(), "feature": "", "lines": []}
            beats[heading.group(1)] = current
            quoting = False
            continue
        if current is None:
            continue
        if line.startswith("## "):
            current = None
            continue
        if line.startswith("- Feature caption on screen:"):
            current["feature"] = line.split(":", 1)[1].strip()
        elif line.strip() == "Narration:":
            quoting = True
        elif quoting and line.startswith(">"):
            current["lines"].append(line.lstrip(">").strip())
        elif quoting and current["lines"] and not line.strip():
            quoting = False
    result = {}
    for beat, entry in beats.items():
        text = " ".join(entry["lines"]).strip()
        if not text:
            raise AssembleError(f"the narration draft has no narration for {beat}")
        result[beat] = {"title": entry["title"], "feature": entry["feature"], "narration": text}
    return result


def feature_of(caption: str) -> str | None:
    return caption if caption in FEATURES else None


def guardrail_of(caption: str) -> str | None:
    found = GUARDRAIL_TERM.search(caption)
    return found.group(1).strip() if found else None


def beat_label(number: int, entry: Mapping[str, str]) -> str:
    caption = entry["feature"]
    feature = feature_of(caption)
    if feature:
        return f"Beat {number} - {feature}"
    term = guardrail_of(caption)
    if term:
        return f"Beat {number} - Guardrail: {term}"
    title = entry["title"]
    if "end-to-end" in caption:
        return f"Beat {number} - End to end: {title[:1].lower()}{title[1:]}"
    return f"Beat {number} - {title}"


def feature_named(entry: Mapping[str, str]) -> str:
    caption = entry["feature"]
    if feature_of(caption):
        return caption
    term = guardrail_of(caption)
    if term:
        return f"none (guardrail: {term})"
    if "end-to-end" in caption:
        return "none (end to end)"
    return "none"


def _balanced(parts: Sequence[str], limit: int, joiner: str = " ") -> list[str] | None:
    """Contiguous groups of the parts, each at most `limit` characters: the fewest groups, and among those the
    smallest longest group. None when one part alone is too long."""
    count = len(parts)
    best: list[tuple[int, int, int] | None] = [None] * (count + 1)
    best[0] = (0, 0, 0)
    for end in range(1, count + 1):
        for begin in range(end):
            previous = best[begin]
            length = len(joiner.join(parts[begin:end]))
            if previous is None or length > limit:
                continue
            candidate = (previous[0] + 1, max(previous[1], length), begin)
            if best[end] is None or candidate[:2] < best[end][:2]:  # type: ignore[index]
                best[end] = candidate
    if best[count] is None:
        return None
    groups: list[str] = []
    end = count
    while end > 0:
        entry = best[end]
        assert entry is not None
        groups.append(joiner.join(parts[entry[2] : end]))
        end = entry[2]
    return groups[::-1]


def _clauses(sentence: str, limit: int) -> list[str]:
    """A sentence as balanced pieces of at most `limit` characters, cut after its clause marks (semicolon, colon,
    comma) and, where a clause alone is too long, between words."""
    if len(sentence) <= limit:
        return [sentence]
    clauses = CLAUSE_END.split(sentence)
    pieces = _balanced(clauses, limit)
    if pieces is None:
        pieces = _balanced(sentence.split(" "), limit) or [sentence]
    return pieces


def split_captions(text: str, limit: int = CAPTION_LIMIT) -> list[str]:
    """Caption cards: groups of whole sentences of at most `limit` characters (one sentence alone may run a few
    characters over); a longer sentence is cut into balanced pieces at its clause marks and is never merged with a
    neighbouring sentence."""
    cards: list[str] = []
    current = ""
    for sentence in SENTENCE_END.split(text.strip()):
        sentence = sentence.strip()
        if len(sentence) > limit + CAPTION_SLACK:
            if current:
                cards.append(current)
                current = ""
            cards.extend(_clauses(sentence, limit))
            continue
        candidate = f"{current} {sentence}".strip()
        if current and len(candidate) > limit:
            cards.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        cards.append(current)
    return cards


def time_captions(cards: Sequence[str], narration_seconds: float, beat_seconds: float) -> list[dict[str, Any]]:
    """Each card's start and end in proportion to its word count across the narration part of the audio; the
    last card stays to the end of the beat (the trailing silence), nothing else does."""
    words = [max(len(card.split()), 1) for card in cards]
    total = sum(words)
    timed = []
    done = 0
    for index, card in enumerate(cards):
        start = narration_seconds * done / total
        done += words[index]
        end = beat_seconds if index == len(cards) - 1 else narration_seconds * done / total
        timed.append({"text": card, "start": round(start, 3), "end": round(end, 3)})
    return timed


# ---------------------------------------------------------------------------------------------------------
# The run log


def run_beats(log: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {str(beat["beat"]): beat for beat in log.get("beats") or [] if isinstance(beat, Mapping)}


def case1_caption(log: Mapping[str, Any]) -> str:
    case_id, invoice = "", CASE1_INVOICE
    for beat in log.get("beats") or []:
        for assertion in beat.get("assertions") or []:
            name = str(assertion.get("name") or "")
            detail = assertion.get("detail") if isinstance(assertion.get("detail"), Mapping) else {}
            if name.startswith("intake opens case1") and detail.get("case"):
                case_id = str(detail["case"])
            if name.startswith("case1's packet shows") and detail.get("vendor_invoice_number"):
                invoice = str(detail["vendor_invoice_number"])
    if not case_id:
        for route in log.get("routes") or []:
            found = re.match(r"^/cases/([0-9a-f-]{36})$", str(route.get("path") or ""))
            if found:
                case_id = found.group(1)
                break
    return f"Case 1 = vendor invoice {invoice}, case {case_id[:8] or 'unknown'}"


def cut_text(cut: Mapping[str, Any]) -> str:
    seconds = float(cut.get("seconds") or 0)
    trace = str(cut.get("trace") or "")
    if trace.startswith("redeploy:"):
        return f"redeploy cut: {seconds:.1f} s (all three services)"
    found = re.search(r"cut: case(\d) intake", str(cut.get("label") or ""))
    what = f" (case {found.group(1)} intake)" if found else ""
    return f"model wait cut: {seconds:.1f} s{what}"


def cut_window(cut: Mapping[str, Any], beat: Mapping[str, Any]) -> tuple[dt.datetime, dt.datetime] | None:
    """The UTC window a cut removed: model-call cuts name it in their trace reference (second precision, so the
    end is the start plus the measured seconds); a redeploy cut starts at its revision suffix's time."""
    trace = str(cut.get("trace") or "")
    seconds = float(cut.get("seconds") or 0)
    if trace.startswith("model-calls:"):
        window = trace.split(":", 2)[2] if trace.count(":") >= 2 else ""
        found = re.match(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ)/", window)
        if found:
            start = parse_utc(found.group(1))
            return start, start + dt.timedelta(seconds=seconds + 1)
    if trace.startswith("redeploy:"):
        found = re.match(r"^redeploy:demo-(\d{4})-(\d{6})$", trace)
        began = parse_utc(str(beat["started_at_utc"]))
        if found:
            stamp = dt.datetime.strptime(f"{began.year}{found.group(1)}{found.group(2)}", "%Y%m%d%H%M%S")
            start = max(stamp.replace(tzinfo=dt.UTC), began)
        else:
            start = began
        return start, start + dt.timedelta(seconds=seconds)
    return None


def check_run(log: Mapping[str, Any], allow_failed: bool) -> None:
    if log.get("schema") != "a4-demo-run/1":
        raise AssembleError("the run log is not schema a4-demo-run/1")
    failed = [beat["beat"] for beat in log.get("beats") or [] if beat.get("verdict") != "pass"]
    if (log.get("verdict") != "pass" or failed) and not allow_failed:
        raise AssembleError(f"the run did not pass (beats not passed: {failed or 'none'}); --allow-failed overrides")


# ---------------------------------------------------------------------------------------------------------
# The plan


def narration_inputs(a4out: Path, narration: Path, audio_folder: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The timing segments with their verified audio files, and the parsed narration."""
    timing = load_json(TIMING)
    texts = parse_narration(narration)
    segments = []
    for segment in timing["segments"]:
        beat = str(segment["beat"])
        audio = audio_folder / str(segment["audio_file"])
        if not audio.is_file():
            raise AssembleError(f"the audio file of {beat} is missing")
        if sha256(audio) != segment["audio_sha256"]:
            raise AssembleError(f"the audio file of {beat} differs from the T-GATE-83 record")
        if beat not in texts:
            raise AssembleError(f"the narration draft has no section for {beat}")
        segments.append({**segment, "path": audio, "measured": aiff_seconds(audio)})
    return segments, texts


def beat_entry(
    segment: Mapping[str, Any],
    text: Mapping[str, str],
    images: list[dict[str, Any]],
    extra: Iterable[str],
    timed: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    number = int(str(segment["beat"]).split("-")[1])
    cards = split_captions(text["narration"])
    return {
        "id": segment["beat"],
        "number": number,
        "audio": str(segment["path"]),
        "label": beat_label(number, text),
        "extra_labels": [*BEAT_EXTRA.get(str(segment["beat"]), ()), *extra],
        "captions": time_captions(cards, float(segment["narration_seconds"]), float(segment["measured"])),
        "timed_labels": timed or [],
        "images": images,
        "feature_named": feature_named(text),
    }


def make_plan(
    name: str, out: Path, run_id: str, run_date: str, case_caption: str, beats: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "schema": "a4-video-plan/1",
        "output": str(out / f"{name}.mp4"),
        "result": str(out / "build" / f"{name}-render.json"),
        "width": 1920,
        "height": 1080,
        "fps": 30,
        "video_bitrate": 8_000_000,
        "top_right": [RC_LABEL, f"recorded run {run_id}, {run_date} UTC", "frames of the deployed system, live model"],
        "footer_left": case_caption,
        "footer_right": NARRATION_NOTE,
        "opening_card": {"title": OPENING_TITLE, "lines": list(FEATURES), "seconds": OPENING_SECONDS},
        "beats": beats,
    }


def fallback_plan(arguments: argparse.Namespace) -> tuple[str, dict[str, Any], dict[str, Any]]:
    a4out: Path = arguments.a4out
    run_dir = a4out / "m10-g82" / "runs"
    log_path = run_dir / f"{arguments.run}.json"
    log = load_json(log_path)
    check_run(log, arguments.allow_failed)
    shots = load_json(arguments.shots or HERE / f"fallback-shots-{arguments.run}.json")
    if shots.get("schema") != "a4-video-shots/1" or shots.get("run") != arguments.run:
        raise AssembleError("the shot list is not schema a4-video-shots/1 for this run")
    segments, texts = narration_inputs(a4out, arguments.narration, arguments.audio)
    by_beat = run_beats(log)
    beats = []
    frames_used: dict[str, Path] = {}
    for segment in segments:
        beat = str(segment["beat"])
        logged = by_beat.get(beat)
        if logged is None:
            raise AssembleError(f"the run log has no {beat}")
        images = []
        for shot in shots["beats"].get(beat) or []:
            source_beat = by_beat[shot["frame"].removesuffix("-end")]
            path = run_dir / str(source_beat["screenshot"])
            if not path.is_file():
                raise AssembleError(f"the screenshot {path.name} of {beat} is missing")
            frames_used[str(source_beat["screenshot"])] = path
            moment = clock(parse_utc(str(source_beat["finished_at_utc"])))
            number = str(source_beat["beat"]).split("-")[1]
            images.append(
                {
                    "path": str(path),
                    "share": float(shot["share"]),
                    "regions": shot.get("regions"),
                    "trim": shot.get("trim", True),
                    "label": f"{shot['label']} (end of beat {number}, {moment} UTC)",
                    "hold_top": shot.get("hold_top"),
                    "hold_bottom": shot.get("hold_bottom"),
                    "pan_seconds": shot.get("pan_seconds"),
                }
            )
        if not images:
            raise AssembleError(f"the shot list has no frame for {beat}")
        cuts = [cut_text(cut) for cut in logged.get("cuts") or []]
        extra = [f"run log: {', '.join(cuts)}"] if cuts else []
        beats.append(beat_entry(segment, texts[beat], images, extra))
    name = arguments.name or f"countersign-demo-rc4-{arguments.run}"
    run_date = str(log["started_at_utc"])[:10]
    plan = make_plan(name, arguments.out, arguments.run, run_date, case1_caption(log), beats)
    meta = {
        "kind": "fallback: end-of-beat screenshots of one passing M10 storyboard run",
        "run": arguments.run,
        "run_log": log_path,
        "frames": frames_used,
        "commit": log.get("commit"),
    }
    return name, plan, meta


def live_frames(index_path: Path) -> list[dict[str, Any]]:
    """The captured frames of an index (entries with a file or a duplicate of one), oldest first."""
    frames = []
    for line in index_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("skipped") or entry.get("error"):
            continue
        name = entry.get("file") or entry.get("duplicate_of")
        if name:
            frames.append({**entry, "image": index_path.parent / str(name), "at": parse_utc(entry["requested_at_utc"])})
    frames.sort(key=lambda item: item["at"])
    return frames


def page_of(frame: Mapping[str, Any]) -> tuple[str, str, int]:
    viewport = frame.get("viewport") or [0, 0]
    return (str(frame.get("service") or ""), str(frame.get("path") or ""), int(viewport[0] or 0))


def pick_frames(
    frames: list[dict[str, Any]], windows: list[tuple[dt.datetime, dt.datetime, str]], seconds: float
) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    """The frames shown for one beat: inside a cut only the last frame of each page; then the last frame of each
    run of the same page; at most one image per four seconds of the segment. Returns the frames and, per cut,
    the index of the first frame shown after it with the cut's label."""
    kept: list[dict[str, Any]] = []
    for frame in frames:
        inside = next((window for window in windows if window[0] <= frame["at"] < window[1]), None)
        if inside is None:
            kept.append(frame)
            continue
        later = [
            other
            for other in frames
            if inside[0] <= other["at"] < inside[1] and other["at"] > frame["at"] and page_of(other) == page_of(frame)
        ]
        if not later:
            kept.append({**frame, "after_cut": inside[2]})
    runs: list[dict[str, Any]] = []
    for frame in kept:
        if runs and page_of(runs[-1]) == page_of(frame) and "after_cut" not in frame:
            label = runs[-1].get("after_cut")
            runs[-1] = {**frame, **({"after_cut": label} if label else {})}
        else:
            runs.append(frame)
    limit = max(1, int(seconds // 4))
    while len(runs) > limit:
        gaps = [
            ((runs[index + 1]["at"] - runs[index]["at"]).total_seconds(), index)
            for index in range(len(runs) - 1)
            if "after_cut" not in runs[index]
        ]
        if not gaps:
            break
        runs.pop(min(gaps)[1])
    labels: list[tuple[int, str]] = []
    for index, frame in enumerate(runs):  # one label per cut, at the first frame kept from its window
        text = str(frame.get("after_cut") or "")
        if text and text not in {seen for _, seen in labels}:
            labels.append((index, text))
    return runs, labels


def frame_weight(path: Path) -> float:
    width, height = png_size(path)
    scale = min(1.5, 1920 / max(width, 1))
    travel = max(0.0, height * scale - VISIBLE_HEIGHT)
    return 4.0 + travel / 120.0


def live_plan(arguments: argparse.Namespace) -> tuple[str, dict[str, Any], dict[str, Any]]:
    log_path: Path = arguments.run_log
    log = load_json(log_path)
    check_run(log, arguments.allow_failed)
    frames = live_frames(arguments.frames / "index.jsonl")
    segments, texts = narration_inputs(arguments.a4out, arguments.narration, arguments.audio)
    by_beat = run_beats(log)
    beats = []
    used: dict[str, Path] = {}
    for segment in segments:
        beat = str(segment["beat"])
        logged = by_beat.get(beat)
        if logged is None:
            raise AssembleError(f"the run log has no {beat}")
        start, end = parse_utc(str(logged["started_at_utc"])), parse_utc(str(logged["finished_at_utc"]))
        windows = []
        for cut in logged.get("cuts") or []:
            window = cut_window(cut, logged)
            if window:
                windows.append((window[0], window[1], cut_text(cut)))
        inside = [frame for frame in frames if start <= frame["at"] < end]
        chosen, cut_labels = pick_frames(inside, windows, float(segment["measured"]))
        end_shot = log_path.parent / str(logged.get("screenshot") or "")
        if logged.get("screenshot") and end_shot.is_file():
            final = {
                "image": end_shot,
                "at": end,
                "label": f"page at the end of the beat, {clock(end)} UTC (driver screenshot)",
            }
            if chosen and "after_cut" not in chosen[-1]:
                chosen[-1] = final
            else:
                chosen.append(final)
        if not chosen:
            raise AssembleError(f"no frame and no end screenshot for {beat}")
        weights = [frame_weight(Path(frame["image"])) for frame in chosen]
        total = sum(weights)
        images = []
        for frame, weight in zip(chosen, weights, strict=True):
            used[Path(frame["image"]).name] = Path(frame["image"])
            page = " ".join(part for part in page_of(frame)[:2] if part) or "page"
            page = UUID_TAIL.sub(r"\1", page)  # a case id shows its first eight characters, as in the captions
            label = frame.get("label") or f"{page} at {clock(frame['at'])} UTC"
            images.append({"path": str(frame["image"]), "share": weight / total, "label": label})
        timed = []
        seconds = float(segment["measured"])
        for index, text in cut_labels:
            begin = seconds * sum(weights[:index]) / total
            timed.append(
                {"text": text, "start": round(begin, 3), "end": round(min(seconds, begin + CUT_LABEL_SECONDS), 3)}
            )
        unseen = [cut_text(cut) for cut in logged.get("cuts") or [] if cut_text(cut) not in {t for _, t in cut_labels}]
        for text in unseen:  # a cut with no frame after it still gets its label, at the beat's start
            timed.append({"text": text, "start": 0.0, "end": CUT_LABEL_SECONDS})
        beats.append(beat_entry(segment, texts[beat], images, [], timed))
    run_id = str(log["run"])
    name = arguments.name or f"countersign-demo-rc4-{run_id}"
    plan = make_plan(name, arguments.out, run_id, str(log["started_at_utc"])[:10], case1_caption(log), beats)
    meta = {
        "kind": "live: frames captured during one storyboard run (record_live.py)",
        "run": run_id,
        "run_log": log_path,
        "frames": used,
        "commit": log.get("commit"),
    }
    return name, plan, meta


# ---------------------------------------------------------------------------------------------------------
# Rendering and the records


def binary(out: Path) -> Path:
    build = out / "build"
    build.mkdir(parents=True, exist_ok=True)
    target = build / "assemble"
    stamp = build / "assemble.source-sha256"
    digest = sha256(SWIFT_SOURCE)
    if target.is_file() and stamp.is_file() and stamp.read_text(encoding="ascii").strip() == digest:
        return target
    command = ["swiftc", "-O", "-swift-version", "5", str(SWIFT_SOURCE), "-o", str(target)]
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        raise AssembleError(f"swiftc failed:\n{done.stderr[-4000:]}")
    stamp.write_text(digest + "\n", encoding="ascii")
    return target


def table(name: str, plan: Mapping[str, Any], render: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    lines = [
        f"# Video timestamps: {name}.mp4",
        "",
        f"- MP4: `{name}.mp4`, SHA-256 `{record['sha256']}`",
        f"- Duration (AVFoundation read-back): {record['duration_seconds']:.3f} s ({mmss(record['duration_seconds'])});"
        f" sum of the narration audio files: {record['audio_sum_seconds']:.3f} s",
        f"- Streams: {record['streams_summary']}",
        f"- Source: {record['source']['kind']}; run `{record['source']['run']}`, commit `{record['source']['commit']}`",
        f"- Opening caption (0:00 to 0:{int(OPENING_SECONDS):02d}, silent, over beat 1's opening hold): "
        + "; ".join(FEATURES),
        f'- Persistent labels: "{" - ".join(plan["top_right"])}"; "{plan["footer_left"]}"; "{plan["footer_right"]}"',
        "",
        "| Segment | Time | Feature named on screen | What is shown |",
        "| --- | --- | --- | --- |",
    ]
    for beat, timing in zip(plan["beats"], render["beats"], strict=True):
        shown = []
        for image, span in zip(beat["images"], timing["images"], strict=True):
            shown.append(f"{mmss(span['start_seconds'])}-{mmss(span['end_seconds'])}: {image['label']}")
        for extra in beat["extra_labels"]:
            shown.append(f"caption: {extra}")
        for label in beat.get("timed_labels") or []:
            at = timing["start_seconds"] + float(label["start"])
            shown.append(f"label at {mmss(at)}: {label['text']}")
        cell = "; ".join(shown).replace("|", "/")
        span = f"{mmss(timing['start_seconds'])} to {mmss(timing['end_seconds'])} ({timing['seconds']:.2f} s)"
        lines.append(f"| Beat {beat['number']} | {span} | {beat['feature_named']} | {cell} |")
    lines.append("")
    return "\n".join(lines)


def render(name: str, plan: dict[str, Any], meta: Mapping[str, Any], arguments: argparse.Namespace) -> dict[str, Any]:
    out: Path = arguments.out
    a4out: Path = arguments.a4out
    tool = binary(out)
    plan_path = out / "build" / f"{name}-plan.json"
    write_new(plan_path, json.dumps(plan, indent=2) + "\n")
    done = subprocess.run([str(tool), "render", str(plan_path)], check=False)
    if done.returncode != 0:
        raise AssembleError(f"the assembler failed with exit status {done.returncode}")
    rendered = load_json(Path(plan["result"]))
    probe = rendered["probe"]
    mp4 = Path(plan["output"])
    streams = probe["streams"]
    summary = ", ".join(
        f"{stream['media_type']} {stream.get('codec', '?').strip()}"
        + (
            f" {stream.get('width')}x{stream.get('height')} {stream.get('nominal_frame_rate', 0):.0f} fps"
            f" {stream.get('h264_profile', '')}".rstrip()
            if stream["media_type"] == "vide"
            else f" {stream.get('sample_rate', 0):.0f} Hz {stream.get('channels', 0)} ch"
        )
        for stream in streams
    )
    roots = (a4out, ASSIGNMENT)
    record = {
        "schema": "a4-demo-video/1",
        "video": mp4.name,
        "sha256": sha256(mp4),
        "bytes": mp4.stat().st_size,
        "duration_seconds": probe["duration_seconds"],
        "audio_sum_seconds": rendered["audio_sum_seconds"],
        "within_5_to_10_minutes": 300 <= probe["duration_seconds"] <= 600,
        "streams": streams,
        "streams_summary": summary,
        "fps": rendered["fps"],
        "frames_written": rendered["frames_written"],
        "source": {
            "kind": meta["kind"],
            "run": meta["run"],
            "run_log": {"path": relative(meta["run_log"], *roots), "sha256": sha256(meta["run_log"])},
            "commit": meta["commit"],
            "commit_is_rc4": meta["commit"] == RC_COMMIT,
            "frames": [
                {"path": relative(path, *roots), "sha256": sha256(path)} for _, path in sorted(meta["frames"].items())
            ],
        },
        "audio": [
            {"beat": beat["id"], "path": relative(Path(beat["audio"]), *roots), "sha256": sha256(Path(beat["audio"]))}
            for beat in plan["beats"]
        ],
        "narration_text": {"path": relative(arguments.narration, *roots), "sha256": sha256(arguments.narration)},
        "beats": [
            {
                "beat": beat["id"],
                "start_seconds": round(timing["start_seconds"], 3),
                "end_seconds": round(timing["end_seconds"], 3),
                "label": beat["label"],
                "feature_named": beat["feature_named"],
                "captions": len(beat["captions"]),
            }
            for beat, timing in zip(plan["beats"], rendered["beats"], strict=True)
        ],
        "plan": {"path": relative(plan_path, *roots), "sha256": sha256(plan_path)},
        "assembler": {"path": relative(SWIFT_SOURCE, ASSIGNMENT), "sha256": sha256(SWIFT_SOURCE)},
        "created_at_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    write_new(out / f"{name}.json", json.dumps(record, indent=2) + "\n")
    write_new(out / f"video-timestamps-{name}.md", table(name, plan, rendered, record))
    if arguments.stills:
        stills(tool, mp4, out / "stills", arguments.stills)
    print(
        json.dumps(
            {
                "video": mp4.name,
                "sha256": record["sha256"],
                "duration_seconds": record["duration_seconds"],
                "streams": summary,
            }
        )
    )
    return record


def stills(tool: Path, video: Path, folder: Path, times: Sequence[float]) -> None:
    done = subprocess.run([str(tool), "stills", str(video), str(folder), *(f"{t:.3f}" for t in times)], check=False)
    if done.returncode != 0:
        raise AssembleError("the still frames could not be written")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--a4out", type=Path, default=default_a4out(), help="the folder of inputs outside the repo")
    parser.add_argument("--out", type=Path, help="the output folder (default <a4out>/m12-video)")
    commands = parser.add_subparsers(dest="command", required=True)
    fallback = commands.add_parser("fallback", help="the video from one M10 run's end-of-beat screenshots")
    fallback.add_argument("--run", default="m10-g82-01")
    fallback.add_argument("--shots", type=Path, help="the shot list (default fallback-shots-<run>.json here)")
    live = commands.add_parser("live", help="the video from the frames of one live run")
    live.add_argument("--run-log", type=Path, required=True)
    live.add_argument("--frames", type=Path, required=True)
    for sub in (fallback, live):
        sub.add_argument("--name", help="the output name (default countersign-demo-rc4-<run>)")
        sub.add_argument("--narration", type=Path, help="the narration draft (default <a4out>/m10-drafts/...)")
        sub.add_argument(
            "--audio", type=Path, help="the TTS folder (default <a4out>/m10-drafts/tts-v2-samantha-budget)"
        )
        sub.add_argument("--allow-failed", action="store_true", help="accept a run whose verdict is not pass")
        sub.add_argument("--stills", type=float, nargs="*", default=[], help="seconds of still frames to write")
        sub.add_argument("--plan-only", action="store_true", help="write the plan into <out>/build and stop")
    still = commands.add_parser("stills", help="PNG stills of an MP4")
    still.add_argument("--video", type=Path, required=True)
    still.add_argument("--at", type=float, nargs="+", required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    arguments.out = arguments.out or arguments.a4out / "m12-video"
    try:
        if arguments.command == "stills":
            stills(binary(arguments.out), arguments.video, arguments.out / "stills", arguments.at)
            return 0
        drafts = arguments.a4out / "m10-drafts"
        arguments.narration = arguments.narration or drafts / "narration-draft-v2.md"
        arguments.audio = arguments.audio or drafts / "tts-v2-samantha-budget"
        if arguments.command == "fallback":
            name, plan, meta = fallback_plan(arguments)
        else:
            name, plan, meta = live_plan(arguments)
        if arguments.plan_only:
            plan_path = arguments.out / "build" / f"{name}-plan.json"
            write_new(plan_path, json.dumps(plan, indent=2) + "\n")
            print(plan_path)
            return 0
        record = render(name, plan, meta, arguments)
    except AssembleError as error:
        print(f"assemble: {error}", file=sys.stderr)
        return 2
    return 0 if record["within_5_to_10_minutes"] else 1


if __name__ == "__main__":
    sys.exit(main())
