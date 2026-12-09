#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from osu_timing import OsuTimeQuantizer
from phinity_compat import (SUPPORTED_PHINITY_VERSION, extension_warnings,
                            event_address, fold_static_properties, is_track, visual_event_name)


SUPPORTED_CHAIN_TAP_TYPES = {10, 40}
SUPPORTED_CHAIN_HOLD_BEGIN_TYPES = {20, 50}
SUPPORTED_CHAIN_HOLD_END_TYPES = {21, 51}
FILTERED_CHAIN_TYPES = {22, 30, 31, 32, 33}


@dataclass
class Tap:
    lane: int
    time_ms: float


@dataclass
class Hold:
    lane: int
    start_ms: float
    end_ms: float


@dataclass
class BpmPointMs:
    time_ms: float
    bpm: float


@dataclass
class BpmPointBeat:
    beat: float
    bpm: float


@dataclass
class OsuChart:
    mode: int
    keys: int
    audio_filename: str
    metadata: dict[str, str]
    bpm_points: list[BpmPointMs]
    taps: list[Tap]
    holds: list[Hold]


@dataclass
class PhiChart:
    delay_ms: float
    bpm_points: list[BpmPointBeat]
    taps: list[tuple[float, float]]  # (beat, x)
    holds: list[tuple[float, float, float]]  # (start_beat, end_beat, x)
    flicks: list[tuple[float, float]] = field(default_factory=list)  # (beat, x)
    drags: list[tuple[float, float]] = field(default_factory=list)  # (beat, x)


@dataclass
class PhinityBpm:
    id: int
    start_time_ms: float
    start_beat: float
    bpm: float
    divide: int = 4


@dataclass
class PhinityLine:
    id: int
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    father: int = -1
    attributes: dict[str, str] = field(default_factory=dict)


@dataclass
class PhinityNote:
    id: int
    note_type: int
    line_id: int
    x: float
    start_time: str
    end_time: str
    variant: str = ""
    attributes: dict[str, str] = field(default_factory=dict)


@dataclass
class PhinityChart:
    audio: str
    metadata: dict[str, str]
    bpms: list[PhinityBpm]
    lines: list[PhinityLine]
    notes: list[PhinityNote]
    event_count: int = 0
    events: list[dict[str, str]] = field(default_factory=list)
    extra_sections: set[str] = field(default_factory=set)
    chart_information: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    extension_data: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class ChainChart:
    bpm: float
    delay_ms: int
    directory: str
    notes: list[list]


def approx_fraction(x: float, max_den: int = 768, tolerance: float = 0.002) -> tuple[int, int]:
    best_n = round(x)
    best_d = 1
    best_err = abs(best_n - x)
    for d in range(1, max_den + 1):
        n = round(x * d)
        err = abs((n / d) - x)
        if err < best_err:
            best_n, best_d, best_err = n, d, err
        if err <= tolerance:
            return n, d
    return best_n, best_d


def lane_to_osu_x(lane: int, keys: int = 7) -> int:
    lane = max(0, min(keys - 1, lane))
    return int((lane + 0.5) * 512 / keys)


def osu_x_to_lane(x: int, keys: int = 7) -> int:
    lane = int(x * keys / 512)
    return max(0, min(keys - 1, lane))


def chain_note_beat(raw_note: list) -> float:
    beat_plus = float(raw_note[0])
    beat_split = float(raw_note[2])
    beat_idx = float(raw_note[4])
    return (beat_plus + beat_idx / beat_split) * 4.0


def chain_note_lane(raw_note: list) -> int:
    position_split = float(raw_note[1])
    position_idx = float(raw_note[3])
    if position_split <= 1:
        return 3
    pos = position_idx / (position_split - 1.0)
    lane = int(round(pos * 6))
    return max(0, min(6, lane))


def beat_to_chain_time_fields(total_beat: float, tolerance: float) -> tuple[int, int, int]:
    beat_plus = int(math.floor(total_beat / 4.0 + 1e-9))
    frac_bar = total_beat / 4.0 - beat_plus
    n, d = approx_fraction(frac_bar, tolerance=tolerance)
    if n < 0:
        n = 0
    if n >= d:
        beat_plus += n // d
        n = n % d
    return beat_plus, d, n


class BeatTimelineByBeat:
    def __init__(self, base_bpm: float, bpm_changes: Iterable[BpmPointBeat]):
        self.base_bpm = float(base_bpm)
        unique: dict[float, float] = {}
        for p in bpm_changes:
            unique[float(p.beat)] = float(p.bpm)
        self.points = [BpmPointBeat(0.0, self.base_bpm)] + [
            BpmPointBeat(k, v) for k, v in sorted(unique.items()) if k > 0
        ]
        dedup: list[BpmPointBeat] = []
        for p in self.points:
            if dedup and abs(dedup[-1].beat - p.beat) < 1e-9:
                dedup[-1] = p
            else:
                dedup.append(p)
        self.points = dedup
        self.start_ms: list[float] = [0.0]
        for i in range(1, len(self.points)):
            prev = self.points[i - 1]
            curr = self.points[i]
            delta_beat = curr.beat - prev.beat
            delta_ms = delta_beat * 60000.0 / prev.bpm
            self.start_ms.append(self.start_ms[-1] + delta_ms)

    def beat_to_ms(self, beat: float) -> float:
        idx = 0
        for i in range(len(self.points)):
            if self.points[i].beat <= beat:
                idx = i
            else:
                break
        seg = self.points[idx]
        return self.start_ms[idx] + (beat - seg.beat) * 60000.0 / seg.bpm


class BeatTimelineByMs:
    def __init__(self, bpm_points: Iterable[BpmPointMs], default_bpm: float = 120.0):
        raw = sorted((float(x.time_ms), float(x.bpm)) for x in bpm_points)
        if not raw:
            raw = [(0.0, float(default_bpm))]
        unique: dict[float, float] = {}
        for t, bpm in raw:
            unique[t] = bpm
        points = [BpmPointMs(t, bpm) for t, bpm in sorted(unique.items())]
        first = points[0]
        if first.time_ms > 0:
            points.insert(0, BpmPointMs(0.0, first.bpm))
        elif first.time_ms < 0:
            points = [BpmPointMs(0.0, first.bpm)] + [p for p in points if p.time_ms >= 0]
        self.points = points
        self.start_beat: list[float] = [0.0]
        for i in range(1, len(self.points)):
            prev = self.points[i - 1]
            curr = self.points[i]
            delta_ms = curr.time_ms - prev.time_ms
            delta_beat = delta_ms * prev.bpm / 60000.0
            self.start_beat.append(self.start_beat[-1] + delta_beat)

    def ms_to_beat(self, time_ms: float) -> float:
        idx = 0
        for i in range(len(self.points)):
            if self.points[i].time_ms <= time_ms:
                idx = i
            else:
                break
        seg = self.points[idx]
        return self.start_beat[idx] + (time_ms - seg.time_ms) * seg.bpm / 60000.0

    def beat_to_ms(self, beat: float) -> float:
        idx = 0
        for i in range(len(self.start_beat)):
            if self.start_beat[i] <= beat:
                idx = i
            else:
                break
        seg = self.points[idx]
        return seg.time_ms + (beat - self.start_beat[idx]) * 60000.0 / seg.bpm


def parse_osu(path: Path, *, project_keys: int | None = None,
              preserve_hold_times: bool = False) -> OsuChart:
    text = path.read_text(encoding="utf-8-sig")
    section = ""
    general: dict[str, str] = {}
    metadata: dict[str, str] = {}
    difficulty: dict[str, str] = {}
    timing_lines: list[str] = []
    hit_lines: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("//"):
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s
            continue
        if section in ("[General]", "[Metadata]", "[Difficulty]") and ":" in s:
            k, v = s.split(":", 1)
            k = k.strip()
            v = v.strip()
            if section == "[General]":
                general[k] = v
            elif section == "[Metadata]":
                metadata[k] = v
            else:
                difficulty[k] = v
        elif section == "[TimingPoints]":
            timing_lines.append(s)
        elif section == "[HitObjects]":
            hit_lines.append(s)

    mode = int(general.get("Mode", "0"))
    raw_keys = float(difficulty.get("CircleSize", "7"))
    if not math.isfinite(raw_keys) or raw_keys < 1 or not raw_keys.is_integer():
        raise ValueError("osu!mania CircleSize must be a positive integer key count")
    keys = int(raw_keys)
    lane_keys = keys if project_keys is None else project_keys
    if lane_keys < 1:
        raise ValueError("Projected key count must be positive")
    audio = general.get("AudioFilename", "audio.mp3")
    bpm_points: list[BpmPointMs] = []
    for line in timing_lines:
        p = [x.strip() for x in line.split(",")]
        if len(p) < 2:
            continue
        time_ms = float(p[0])
        beat_length = float(p[1])
        uninherited = int(p[6]) if len(p) > 6 and p[6].lstrip("-").isdigit() else 1
        if beat_length > 0 and uninherited == 1:
            bpm = 60000.0 / beat_length
            bpm_points.append(BpmPointMs(time_ms, bpm))

    taps: list[Tap] = []
    holds: list[Hold] = []
    for line in hit_lines:
        p = [x.strip() for x in line.split(",")]
        if len(p) < 5:
            continue
        x = int(float(p[0]))
        t = float(p[2])
        typ = int(p[3])
        lane = osu_x_to_lane(x, lane_keys)
        if typ & 128:
            if len(p) < 6:
                continue
            end_ms = float(p[5].split(":")[0])
            holds.append(Hold(lane, t, end_ms if preserve_hold_times else max(t + 1.0, end_ms)))
        elif typ & 1:
            taps.append(Tap(lane, t))
    return OsuChart(
        mode=mode,
        keys=keys,
        audio_filename=audio,
        metadata=metadata,
        bpm_points=bpm_points,
        taps=taps,
        holds=holds,
    )


def export_osu(path: Path, chart: OsuChart, *, snap_tolerance_ms: float = 2.0) -> dict:
    bpm = chart.bpm_points if chart.bpm_points else [BpmPointMs(0.0, 120.0)]
    bpm = sorted(bpm, key=lambda x: x.time_ms)
    quantizer = OsuTimeQuantizer(bpm, snap_tolerance_ms)
    timing_lines = [
        f"{p.time_ms:.15g},{60000.0 / p.bpm:.15g},4,2,1,60,1,0" for p in bpm
    ]
    hit_lines: list[str] = []
    for n in sorted(chart.taps, key=lambda x: (x.time_ms, x.lane)):
        x = lane_to_osu_x(n.lane, 7)
        hit_lines.append(f"{x},192,{quantizer.tap(n.time_ms)},1,0,0:0:0:0:")
    for n in sorted(chart.holds, key=lambda x: (x.start_ms, x.lane)):
        x = lane_to_osu_x(n.lane, 7)
        head, tail = quantizer.hold(n.start_ms, n.end_ms)
        hit_lines.append(
            f"{x},192,{head},128,0,{tail}:0:0:0:0:"
        )
    title = chart.metadata.get("Title", "Converted")
    artist = chart.metadata.get("Artist", "Unknown")
    creator = chart.metadata.get("Creator", "cbt_osu_tool")
    version = chart.metadata.get("Version", "7K")
    lines = [
        "osu file format v14",
        "",
        "[General]",
        f"AudioFilename: {chart.audio_filename}",
        "AudioLeadIn: 0",
        "PreviewTime: -1",
        "Countdown: 0",
        "SampleSet: Soft",
        "StackLeniency: 0.7",
        "Mode: 3",
        "LetterboxInBreaks: 0",
        "SpecialStyle: 0",
        "WidescreenStoryboard: 0",
        "",
        "[Editor]",
        "DistanceSpacing: 1",
        "BeatDivisor: 4",
        "GridSize: 4",
        "TimelineZoom: 1",
        "",
        "[Metadata]",
        f"Title:{title}",
        f"TitleUnicode:{chart.metadata.get('TitleUnicode', title)}",
        f"Artist:{artist}",
        f"ArtistUnicode:{artist}",
        f"Creator:{creator}",
        f"Version:{version}",
        "Source:",
        "Tags:",
        "BeatmapID:0",
        "BeatmapSetID:-1",
        "",
        "[Difficulty]",
        "HPDrainRate:5",
        "CircleSize:7",
        "OverallDifficulty:8",
        "ApproachRate:5",
        "SliderMultiplier:1.4",
        "SliderTickRate:1",
        "",
        "[Events]",
        "//Background and Video events",
        "",
        "[TimingPoints]",
        *timing_lines,
        "",
        "[HitObjects]",
        *hit_lines,
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return quantizer.report()


def _export_osu_with_options(args: argparse.Namespace, chart: OsuChart) -> None:
    report = export_osu(Path(args.output), chart,
                        snap_tolerance_ms=getattr(args, "snap_tolerance_ms", 2.0))
    if report["changed_endpoints"]:
        print(f"Timing: snapped={report['changed_endpoints']}, max_adjustment_ms={report['max_shift_ms']}, tolerance_ms={report['tolerance_ms']:g}")


def parse_chain(path: Path) -> ChainChart:
    raw = json.loads(path.read_text(encoding="utf-8"))
    info = raw.get("info", {})
    return ChainChart(
        bpm=float(info.get("bpm", 120.0)),
        delay_ms=int(info.get("delay", 0)),
        directory=str(info.get("dir", "")),
        notes=list(raw.get("notes", [])),
    )


def export_chain(path: Path, chart: ChainChart) -> None:
    payload = {
        "info": {"bpm": chart.bpm, "delay": chart.delay_ms, "dir": chart.directory},
        "notes": chart.notes,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def parse_phi(path: Path) -> PhiChart:
    lines = path.read_text(encoding="utf-8").splitlines()
    delay_ms = 0.0
    bpm_points: list[BpmPointBeat] = []
    taps: list[tuple[float, float]] = []
    holds: list[tuple[float, float, float]] = []
    flicks: list[tuple[float, float]] = []
    drags: list[tuple[float, float]] = []
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("&"):
            continue
        parts = s.split()
        head = parts[0]
        if i == 0:
            try:
                delay_ms = float(s)
                continue
            except ValueError:
                pass
        if head in {"bp", "b"} and len(parts) >= 3:
            beat = float(parts[1])
            bpm = float(parts[2])
            bpm_points.append(BpmPointBeat(beat, bpm))
        elif head == "n1" and len(parts) >= 4:
            beat = float(parts[2])
            x = float(parts[3])
            taps.append((beat, x))
        elif head == "n2" and len(parts) >= 5:
            start = float(parts[2])
            end = float(parts[3])
            x = float(parts[4])
            holds.append((start, end, x))
        elif head in {"n3", "n4"} and len(parts) >= 4:
            beat = float(parts[2])
            x = float(parts[3])
            (flicks if head == "n3" else drags).append((beat, x))
    if not bpm_points:
        bpm_points = [BpmPointBeat(0.0, 120.0)]
    bpm_points = sorted(bpm_points, key=lambda x: x.beat)
    return PhiChart(
        delay_ms=delay_ms,
        bpm_points=bpm_points,
        taps=taps,
        holds=holds,
        flicks=flicks,
        drags=drags,
    )


def export_phi(path: Path, chart: PhiChart) -> None:
    bp = sorted(chart.bpm_points, key=lambda x: x.beat)
    base = bp[0]
    lines = [f"{chart.delay_ms:.0f}", f"bp {base.beat:.3f} {base.bpm:.6g}"]
    for p in bp[1:]:
        lines.append(f"b {p.beat:.3f} {p.bpm:.6g}")
    for beat, x in sorted(chart.taps, key=lambda x: x[0]):
        lines.append(f"n1 0 {beat:.3f} {x:.3f} 1 0")
    for start, end, x in sorted(chart.holds, key=lambda x: x[0]):
        lines.append(f"n2 0 {start:.3f} {end:.3f} {x:.3f} 1 0")
    for beat, x in sorted(chart.flicks, key=lambda x: x[0]):
        lines.append(f"n3 0 {beat:.3f} {x:.3f} 1 0")
    for beat, x in sorted(chart.drags, key=lambda x: x[0]):
        lines.append(f"n4 0 {beat:.3f} {x:.3f} 1 0")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


_PHINITY_TIME_RE = re.compile(
    r"^\[\s*(-?\d+)\s*:\s*"
    r"([-+]?\d+(?:\.\d*)?)"
    r"(?:\s*\+\s*([-+]?\d+)\s*/\s*(\d+))?\s*\]$"
)


def _parse_float(value: str, default: float = 0.0) -> float:
    try:
        return float(value.strip())
    except (TypeError, ValueError):
        return default


def _parse_phinity_time(value: str, bpms: dict[int, PhinityBpm]) -> float:
    """Resolve a Phinity time expression to milliseconds.

    Bare note/event times are seconds, unlike BPM StartTime (milliseconds).
    Standard values use ``[id:beat+n/d]``.
    """
    text = value.strip()
    match = _PHINITY_TIME_RE.match(text)
    if not match:
        if text.startswith("["):
            raise ValueError(f"Invalid Phinity time expression: {value}")
        try:
            value_ms = float(text) * 1000.0
            if not math.isfinite(value_ms):
                raise ValueError("Time must be finite")
            return value_ms
        except ValueError as exc:
            raise ValueError(f"Invalid Phinity time value: {value}") from exc
    bpm_id = int(match.group(1))
    beat = float(match.group(2))
    if match.group(3) is not None:
        denominator = int(match.group(4))
        if denominator <= 0:
            raise ValueError(f"Invalid Phinity denominator in time expression: {value}")
        beat += int(match.group(3)) / denominator
    point = bpms.get(bpm_id)
    if point is None:
        raise ValueError(f"Unknown Phinity BPM id {bpm_id} in time expression: {value}")
    result = point.start_time_ms + (beat - point.start_beat) * 60000.0 / point.bpm
    if not math.isfinite(result):
        raise ValueError(f"Non-finite Phinity time: {value}")
    return result


def parse_phinity(path: Path) -> PhinityChart:
    """Read native static records through v24; retain event/extension payloads.

    Runtime extensions are not evaluated by this lossy format converter.
    """
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    section = ""
    general: dict[str, str] = {}
    chart_information: dict[str, str] = {}
    warnings: list[str] = []
    bpm_objects: list[dict[str, str]] = []
    line_objects: list[dict[str, str]] = []
    note_objects: list[dict[str, str]] = []
    event_objects: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    current_section = ""
    current_note: dict[str, str] | None = None
    extra_sections: set[str] = set()
    extension_data: dict[str, list[str]] = {}

    def finish_object() -> None:
        nonlocal current
        if current is None:
            return
        target = {
            "[BPM Information]": bpm_objects,
            "[Line Information]": line_objects,
            "[Event Information]": event_objects,
        }.get(current_section)
        if target is not None:
            target.append(current)
        current = None

    for raw_line in lines:
        text = raw_line.strip()
        if not text or text.startswith("//"):
            continue
        if text.startswith("[") and text.endswith("]"):
            finish_object()
            section = text
            current_section = section
            current_note = None
            continue
        if section in {"[General Information]", "[Chart Information]"} and ":" in text:
            key, value = text.split(":", 1)
            target = general if section == "[General Information]" else chart_information
            target[key.strip()] = value.strip()
            continue
        if section == "[Note Information]":
            # A compact note row starts a new object. Optional Key: Value
            # fields are attached to that row; Variant is retained so Hold
            # variants (keep/release) follow the Type=2 path.
            parts = text.split()
            if len(parts) >= 5 and re.fullmatch(r"-?\d+", parts[0]):
                current_note = {
                    "Id": parts[0],
                    "Type": parts[1],
                    "LineId": parts[2],
                    "X": parts[3],
                    "StartTime": parts[4],
                    "EndTime": parts[5] if len(parts) > 5 else parts[4],
                }
                note_objects.append(current_note)
            elif text.startswith("Id:"):
                current_note = {"Id": text.split(":", 1)[1].strip()}
                note_objects.append(current_note)
            elif ":" in text and current_note is not None:
                key, value = text.split(":", 1)
                current_note[key.strip()] = value.strip()
            continue
        if section in {"[BPM Information]", "[Line Information]", "[Event Information]"}:
            if text.startswith("Id:"):
                finish_object()
                current = {"Id": text.split(":", 1)[1].strip()}
                current_section = section
            elif ":" in text and current is not None:
                key, value = text.split(":", 1)
                current[key.strip()] = value.strip()
        elif section not in {"[General Information]", "[Editor Information]",
                              "[Community Information]", "[Chart Information]"}:
            extra_sections.add(section)
            extension_data.setdefault(section, []).append(raw_line)

    finish_object()

    bpms: list[PhinityBpm] = []
    for obj in bpm_objects:
        try:
            bpm = float(obj.get("BPM", "120"))
            if not math.isfinite(bpm) or bpm <= 0:
                raise ValueError("BPM must be positive")
            bpms.append(
                PhinityBpm(
                    id=int(obj.get("Id", "0")),
                    start_time_ms=float(obj.get("StartTime", "0")),
                    start_beat=float(obj.get("StartBeat", "0")),
                    bpm=bpm,
                    divide=max(1, int(_parse_float(obj.get("Divide", "4"), 4))),
                )
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid Phinity BPM object: {obj}") from exc
    if not bpms:
        bpms = [PhinityBpm(0, 0.0, 0.0, 120.0, 4)]
    if len({p.id for p in bpms}) != len(bpms):
        raise ValueError("Duplicate Phinity BPM id")
    if any(not math.isfinite(p.start_time_ms) or not math.isfinite(p.start_beat) for p in bpms):
        raise ValueError("Phinity BPM time/beat must be finite")
    version = int(general.get("PhinityChartVersion", "1"))
    if version <= 1:
        offset = min(p.start_time_ms for p in bpms)
        for p in bpms:
            p.start_time_ms += offset
    elif version > SUPPORTED_PHINITY_VERSION:
        warnings.append(f"Phinity v{version} is newer than supported v{SUPPORTED_PHINITY_VERSION}; exporting known static fields only")
    if any(key.startswith("SongName_") for key in general):
        warnings.append("SongName_* localized titles retained on input; target exports the base title only")
    if general.get("IsNsfw", "0") != "0":
        warnings.append("IsNsfw content classification has no target-format equivalent; omitted")

    lines_out: list[PhinityLine] = []
    for obj in line_objects:
        try:
            lines_out.append(
                PhinityLine(
                    id=int(obj.get("Id", "0")),
                    x=float(obj.get("X", "0")),
                    y=float(obj.get("Y", "0")),
                    rotation=float(obj.get("Rotation", "0")),
                    father=int(obj.get("Father", "-1")),
                    attributes=dict(obj),
                )
            )
        except ValueError as exc:
            raise ValueError(f"Invalid Phinity line object: {obj}") from exc
    if not lines_out:
        lines_out = [PhinityLine(0)]
    if len({line.id for line in lines_out}) != len(lines_out):
        raise ValueError("Duplicate Phinity line id")
    if any(line.id < 0 or not all(math.isfinite(v) for v in (line.x, line.y, line.rotation)) for line in lines_out):
        raise ValueError("Phinity line id must be nonnegative and transform must be finite")

    notes_out: list[PhinityNote] = []
    for obj in note_objects:
        try:
            notes_out.append(
                PhinityNote(
                    id=int(obj["Id"]),
                    note_type=int(obj["Type"]),
                    line_id=int(obj["LineId"]),
                    x=float(obj["X"]),
                    start_time=obj["StartTime"],
                    end_time=obj.get("EndTime", obj["StartTime"]),
                    variant=obj.get("Variant", "").lower(),
                    attributes=dict(obj),
                )
            )
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Invalid Phinity note row: {obj}") from exc
    if len({note.id for note in notes_out}) != len(notes_out):
        raise ValueError("Duplicate Phinity note id")
    if any(note.id < 0 or note.line_id < 0 or not math.isfinite(note.x) for note in notes_out):
        raise ValueError("Phinity note ids must be nonnegative and X must be finite")

    return PhinityChart(
        audio=general.get("Audio", ""),
        metadata=general,
        bpms=sorted(bpms, key=lambda p: p.start_time_ms),
        lines=lines_out,
        notes=notes_out,
        event_count=len(event_objects),
        events=event_objects,
        extra_sections=extra_sections,
        chart_information=chart_information,
        warnings=warnings,
        extension_data=extension_data,
    )


def _phinity_line_world_x(lines: list[PhinityLine], line_id: int) -> float:
    by_id = {line.id: line for line in lines}
    visiting: set[int] = set()
    done: dict[int, float] = {}

    def resolve(current_id: int) -> float:
        if current_id in done:
            return done[current_id]
        line = by_id.get(current_id)
        if line is None:
            return 0.0
        if current_id in visiting:
            raise ValueError(f"Cyclic Phinity line parent reference at line {current_id}")
        visiting.add(current_id)
        # X is sufficient for the 7K projection. Rotation/Y remain available
        # to a future renderer but cannot be represented by these target formats.
        value = line.x + (resolve(line.father) if line.father >= 0 else 0.0)
        visiting.remove(current_id)
        done[current_id] = value
        return value

    return resolve(line_id)


def _phinity_note_times(chart: PhinityChart, note: PhinityNote) -> tuple[float, float]:
    by_id = {p.id: p for p in chart.bpms}
    return (
        _parse_phinity_time(note.start_time, by_id),
        _parse_phinity_time(note.end_time, by_id),
    )


def _phinity_bpm_points_ms(chart: PhinityChart) -> list[BpmPointMs]:
    return [BpmPointMs(p.start_time_ms, p.bpm) for p in chart.bpms]


def convert_chain_to_osu(args: argparse.Namespace) -> None:
    chain = parse_chain(Path(args.input))
    parsed = []
    for n in chain.notes:
        if len(n) < 6:
            continue
        note_type = int(n[5])
        beat = chain_note_beat(n)
        parsed.append((beat, note_type, n))
    parsed.sort(key=lambda x: x[0])

    bpm_changes = [
        BpmPointBeat(beat, float(raw[6]))
        for beat, note_type, raw in parsed
        if note_type == 2 and len(raw) >= 7
    ]
    timeline = BeatTimelineByBeat(chain.bpm, bpm_changes)

    taps: list[Tap] = []
    hold_begin: dict[int, tuple[int, float]] = {}
    holds: list[Hold] = []
    filtered = 0

    for beat, note_type, raw in parsed:
        if note_type in FILTERED_CHAIN_TYPES:
            filtered += 1
            continue
        time_ms = timeline.beat_to_ms(beat) + chain.delay_ms
        lane = chain_note_lane(raw)
        if note_type in SUPPORTED_CHAIN_TAP_TYPES:
            taps.append(Tap(lane, time_ms))
        elif note_type in SUPPORTED_CHAIN_HOLD_BEGIN_TYPES:
            group = int(raw[6]) if len(raw) >= 7 else lane * 100000 + int(round(time_ms))
            hold_begin[group] = (lane, time_ms)
        elif note_type in SUPPORTED_CHAIN_HOLD_END_TYPES:
            group = int(raw[6]) if len(raw) >= 7 else None
            if group is not None and group in hold_begin:
                s_lane, s_time = hold_begin.pop(group)
                holds.append(Hold(s_lane, s_time, max(s_time + 1.0, time_ms)))

    chart = OsuChart(
        mode=3,
        keys=7,
        audio_filename=args.audio,
        metadata={
            "Title": args.title,
            "Artist": args.artist,
            "Creator": args.creator,
            "Version": args.version,
        },
        bpm_points=[BpmPointMs(timeline.beat_to_ms(p.beat) + chain.delay_ms, p.bpm) for p in timeline.points],
        taps=taps,
        holds=holds,
    )
    _export_osu_with_options(args, chart)
    print(f"Done: chain2osu, taps={len(taps)}, holds={len(holds)}, filtered={filtered}")


def convert_osu_to_chain(args: argparse.Namespace) -> None:
    osu = parse_osu(Path(args.input), project_keys=7)
    if osu.mode != 3:
        raise ValueError(f"Only osu!mania is supported (Mode=3), got Mode={osu.mode}")
    if args.strict_7k and osu.keys != 7:
        raise ValueError(f"Only 7K charts are supported, got CircleSize={osu.keys}")
    timeline = BeatTimelineByMs(osu.bpm_points, default_bpm=120.0)

    def make_note(beat: float, lane: int, note_type: int, extra: int | float | None = None) -> list:
        beat_plus, beat_split, beat_idx = beat_to_chain_time_fields(beat, args.tolerance)
        row = [beat_plus, 7, beat_split, lane, beat_idx, note_type]
        if extra is not None:
            row.append(extra)
        return row

    notes: list[tuple[float, int, list]] = []
    for p in timeline.points[1:]:
        beat = timeline.ms_to_beat(p.time_ms)
        notes.append((beat, 0, make_note(beat, 0, 2, p.bpm)))

    for t in osu.taps:
        beat = timeline.ms_to_beat(t.time_ms)
        notes.append((beat, 1, make_note(beat, t.lane, 10)))

    group_id = 1
    for h in osu.holds:
        s_beat = timeline.ms_to_beat(h.start_ms)
        e_beat = timeline.ms_to_beat(h.end_ms)
        notes.append((s_beat, 1, make_note(s_beat, h.lane, 20, group_id)))
        notes.append((e_beat, 2, make_note(e_beat, h.lane, 21, group_id)))
        group_id += 1

    notes.sort(key=lambda x: (x[0], x[1]))
    out = ChainChart(
        bpm=timeline.points[0].bpm,
        delay_ms=int(round(args.delay_ms)),
        directory=args.directory,
        notes=[x[2] for x in notes],
    )
    export_chain(Path(args.output), out)
    print(f"Done: osu2chain, taps={len(osu.taps)}, holds={len(osu.holds)}, bpm_changes={len(timeline.points)-1}")


def convert_phi_to_osu(args: argparse.Namespace) -> None:
    phi = parse_phi(Path(args.input))
    timeline = BeatTimelineByBeat(phi.bpm_points[0].bpm, phi.bpm_points[1:])
    taps: list[Tap] = []
    holds: list[Hold] = []
    # n3/n4 are valid PEC notes but have no osu!mania equivalent.
    filtered = len(phi.flicks) + len(phi.drags)

    for beat, x in phi.taps:
        lane_f = (x - args.center) / args.rail_width + 3.0
        lane = int(round(lane_f))
        if lane < 0 or lane > 6 or abs(lane_f - lane) > args.lane_tolerance:
            filtered += 1
            continue
        taps.append(Tap(lane, timeline.beat_to_ms(beat) + phi.delay_ms))

    for start, end, x in phi.holds:
        lane_f = (x - args.center) / args.rail_width + 3.0
        lane = int(round(lane_f))
        if lane < 0 or lane > 6 or abs(lane_f - lane) > args.lane_tolerance:
            filtered += 1
            continue
        s = timeline.beat_to_ms(start) + phi.delay_ms
        e = timeline.beat_to_ms(end) + phi.delay_ms
        holds.append(Hold(lane, s, max(s + 1.0, e)))

    bpm_points = [BpmPointMs(timeline.beat_to_ms(p.beat) + phi.delay_ms, p.bpm) for p in timeline.points]
    chart = OsuChart(
        mode=3,
        keys=7,
        audio_filename=args.audio,
        metadata={
            "Title": args.title,
            "Artist": args.artist,
            "Creator": args.creator,
            "Version": args.version,
        },
        bpm_points=bpm_points,
        taps=taps,
        holds=holds,
    )
    _export_osu_with_options(args, chart)
    print(f"Done: phi2osu, taps={len(taps)}, holds={len(holds)}, filtered={filtered}")


def convert_osu_to_phi(args: argparse.Namespace) -> None:
    osu = parse_osu(Path(args.input), project_keys=7)
    if osu.mode != 3:
        raise ValueError(f"Only osu!mania is supported (Mode=3), got Mode={osu.mode}")
    if args.strict_7k and osu.keys != 7:
        raise ValueError(f"Only 7K charts are supported, got CircleSize={osu.keys}")
    timeline = BeatTimelineByMs(osu.bpm_points, default_bpm=120.0)

    taps: list[tuple[float, float]] = []
    holds: list[tuple[float, float, float]] = []
    for t in osu.taps:
        beat = timeline.ms_to_beat(t.time_ms)
        x = (t.lane - 3) * args.rail_width + args.center
        taps.append((beat, x))
    for h in osu.holds:
        s_beat = timeline.ms_to_beat(h.start_ms)
        e_beat = timeline.ms_to_beat(h.end_ms)
        x = (h.lane - 3) * args.rail_width + args.center
        holds.append((s_beat, e_beat, x))
    bpm = [BpmPointBeat(timeline.start_beat[i], timeline.points[i].bpm) for i in range(len(timeline.points))]
    out = PhiChart(delay_ms=args.delay_ms, bpm_points=bpm, taps=taps, holds=holds)
    export_phi(Path(args.output), out)
    print(f"Done: osu2phi, taps={len(taps)}, holds={len(holds)}, bpm_changes={len(bpm)-1}")


def convert_osu_to_phinity(args: argparse.Namespace) -> None:
    from mania_phinity import render_mania_phinity, mania_key_slots

    source, dest = Path(args.input), Path(args.output)
    if source.resolve() == dest.resolve():
        raise ValueError("osu input and Phinity output must be different files")
    chart = parse_osu(source, preserve_hold_times=True)
    text = render_mania_phinity(chart, center=args.center, rail_width=args.rail_width)
    dest.write_text(text, encoding="utf-8")
    slots = ",".join(str(slot) for slot in mania_key_slots(chart.keys))
    print("Warning: osu inherited SV, hitsounds, samples and storyboard are not converted")
    print(f"Done: osu2phinity, keys={chart.keys}, slots=[{slots}], taps={len(chart.taps)}, holds={len(chart.holds)}")


def _phinity_lane(chart: PhinityChart, note: PhinityNote, args: argparse.Namespace) -> int | None:
    line = next((line for line in chart.lines if line.id == note.line_id), None)
    # Track note X is visual-only; judgement remains at the track origin.
    world_x = _phinity_line_world_x(chart.lines, note.line_id) + (0. if is_track(line) else note.x)
    lane_f = (world_x - args.center) / args.rail_width + 3.0
    lane = int(round(lane_f))
    if lane < 0 or lane > 6 or abs(lane_f - lane) > args.lane_tolerance:
        return None
    return lane


def _phinity_7k_notes(chart: PhinityChart, args: argparse.Namespace, target: str):
    bpms = {p.id: p for p in chart.bpms}
    chart = fold_static_properties(chart, lambda s: _parse_phinity_time(s, bpms), for_pec=False)
    warnings = list(chart.warnings) + extension_warnings(chart)
    bound_notes = sum(note.attributes.get("KeySlots", "").strip() not in ("", "[]", "-1", "[-1]")
                      for note in chart.notes)
    if bound_notes:
        warnings.append(f"KeySlots on {bound_notes} note(s) omitted for {target}; lanes use the position projection")
    if chart.events:
        warnings.append(f"ignored {len(chart.events)} Phinity event object(s) for {target}; animated judgement positions are not projected")
    for raw in chart.events:
        try:
            scope, kind, _ = event_address(raw, version=int(chart.metadata.get("PhinityChartVersion", "1")))
            name = visual_event_name(scope, kind)
            if name:
                warnings.append(f"event {raw.get('Id', '?')}: {name} (Range/Type {scope}/{kind}) omitted for {target}")
        except ValueError:
            pass  # Counted in the aggregate omitted-events diagnostic.
    for line in chart.lines:
        if "LineLength" in line.attributes and not is_track(line):
            warnings.append(f"line {line.id}: LineLength is visual-only; omitted for {target}")
    notes = []
    filtered = 0
    for note in chart.notes:
        if note.note_type == 5:
            warnings.append(f"note {note.id}: reserved Bomb Type 5 omitted; not a Tap")
            filtered += 1
            continue
        if int(note.attributes.get("Fake", "0")) == 1:
            warnings.append(f"note {note.id}: Fake omitted from scoring {target} notes")
            filtered += 1
            continue
        kind = note.note_type
        if kind not in (1, 2, 3, 4):
            warnings.append(f"note {note.id}: unknown Type {kind} treated as Tap")
            kind = 1
        if kind not in (1, 2):
            filtered += 1
            continue
        lane = _phinity_lane(chart, note, args)
        if lane is None:
            filtered += 1
            continue
        start, end = _phinity_note_times(chart, note)
        if kind == 2 and end < start:
            raise ValueError(f"note {note.id}: end precedes start")
        if int(note.attributes.get("AlwaysPerfect", "0")) == 1:
            warnings.append(f"note {note.id}: AlwaysPerfect judgement rule omitted")
        notes.append((kind, lane, start, end))
    for line in chart.lines:
        if is_track(line):
            warnings.append(f"line {line.id}: Track projected by judgement origin; path, appearance and Range 8 motion omitted")
    for warning in warnings:
        print(f"Warning: {warning}")
    return notes, filtered


def convert_phinity_to_osu(args: argparse.Namespace) -> None:
    chart = parse_phinity(Path(args.input))
    taps: list[Tap] = []
    holds: list[Hold] = []
    notes, filtered = _phinity_7k_notes(chart, args, "osu!mania")
    for note_type, lane, start_ms, end_ms in notes:
        if note_type == 1:
            taps.append(Tap(lane, start_ms))
        else:
            holds.append(Hold(lane, start_ms, max(start_ms + 1.0, end_ms)))
    chart_out = OsuChart(
        mode=3,
        keys=7,
        audio_filename=args.audio or chart.audio or "audio.mp3",
        metadata={
            "Title": args.title or chart.metadata.get("LatinSongName") or chart.metadata.get("SongName", "Converted from Phinity"),
            "TitleUnicode": args.title or chart.metadata.get("SongName") or chart.metadata.get("LatinSongName", "Converted from Phinity"),
            "Artist": args.artist or chart.metadata.get("Composer", "Unknown"),
            "Creator": args.creator or chart.metadata.get("Charter", "cbt_osu_tool"),
            "Version": args.version,
        },
        bpm_points=_phinity_bpm_points_ms(chart),
        taps=taps,
        holds=holds,
    )
    _export_osu_with_options(args, chart_out)
    print(f"Done: phinity2osu, taps={len(taps)}, holds={len(holds)}, filtered={filtered}")


def convert_phinity_to_phi(args: argparse.Namespace) -> None:
    from phinity_pe import render_pec

    chart = parse_phinity(Path(args.input))
    bpms = {p.id: p for p in chart.bpms}
    text, warnings = render_pec(chart, lambda value: _parse_phinity_time(value, bpms))
    Path(args.output).write_text(text, encoding="utf-8")
    for warning in warnings:
        print(f"Warning: {warning}")
    note_count = sum(line.startswith(("n1 ", "n2 ", "n3 ", "n4 ")) for line in text.splitlines())
    print(f"Done: phinity2phi, notes={note_count}, filtered={len(chart.notes)-note_count}, warnings={len(warnings)}")


def convert_phinity_to_chain(args: argparse.Namespace) -> None:
    chart = parse_phinity(Path(args.input))
    timeline = BeatTimelineByMs(_phinity_bpm_points_ms(chart), default_bpm=120.0)
    notes: list[tuple[float, int, list]] = []
    for i, point in enumerate(timeline.points[1:], start=1):
        beat = timeline.start_beat[i]
        beat_plus, beat_split, beat_idx = beat_to_chain_time_fields(beat, args.tolerance)
        notes.append((beat, 0, [beat_plus, 7, beat_split, 0, beat_idx, 2, point.bpm]))

    group_id = 1
    projected, filtered = _phinity_7k_notes(chart, args, "ChainBeeT")
    for note_type, lane, start_ms, end_ms in projected:
        start_beat = timeline.ms_to_beat(start_ms)
        s_plus, s_split, s_idx = beat_to_chain_time_fields(start_beat, args.tolerance)
        if note_type == 1:
            notes.append((start_beat, 1, [s_plus, 7, s_split, lane, s_idx, 10]))
        else:
            e_beat = timeline.ms_to_beat(end_ms)
            e_plus, e_split, e_idx = beat_to_chain_time_fields(e_beat, args.tolerance)
            notes.append((start_beat, 1, [s_plus, 7, s_split, lane, s_idx, 20, group_id]))
            notes.append((e_beat, 2, [e_plus, 7, e_split, lane, e_idx, 21, group_id]))
            group_id += 1
    notes.sort(key=lambda x: (x[0], x[1]))
    out = ChainChart(
        bpm=timeline.points[0].bpm,
        delay_ms=0,
        directory=args.directory,
        notes=[row for _, _, row in notes],
    )
    export_chain(Path(args.output), out)
    print(f"Done: phinity2chain, notes={len(out.notes)}, filtered={filtered}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="ChainBeeT / PhiEditer / Phinity / osu!mania converter"
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    c2o = sub.add_parser("chain2osu", help="Convert ChainBeeT JSON to .osu (7K)")
    c2o.add_argument("-i", "--input", required=True, help="Input ChainBeeT JSON")
    c2o.add_argument("-o", "--output", required=True, help="Output .osu path")
    c2o.add_argument("--audio", default="audio.mp3")
    c2o.add_argument("--title", default="Converted from ChainBeeT")
    c2o.add_argument("--artist", default="Unknown")
    c2o.add_argument("--creator", default="cbt_osu_tool")
    c2o.add_argument("--version", default="7K")
    c2o.add_argument("--snap-tolerance-ms", type=float, default=2.0,
                     help="Correct near-grid osu timings within this many ms (default: 2; 0 preserves raw times)")
    c2o.set_defaults(func=convert_chain_to_osu)

    o2c = sub.add_parser("osu2chain", help="Convert .osu (7K mania) to ChainBeeT JSON")
    o2c.add_argument("-i", "--input", required=True, help="Input .osu path")
    o2c.add_argument("-o", "--output", required=True, help="Output ChainBeeT JSON")
    o2c.add_argument("--directory", default="")
    o2c.add_argument("--delay-ms", type=float, default=0.0)
    o2c.add_argument("--tolerance", type=float, default=0.002, help="Beat fraction tolerance")
    o2c.add_argument("--strict-7k", action="store_true")
    o2c.set_defaults(func=convert_osu_to_chain)

    p2o = sub.add_parser("phi2osu", help="Convert PhiEditer .pec to .osu (7K)")
    p2o.add_argument("-i", "--input", required=True, help="Input .pec path")
    p2o.add_argument("-o", "--output", required=True, help="Output .osu path")
    p2o.add_argument("--audio", default="audio.mp3")
    p2o.add_argument("--title", default="Converted from PhiEditer")
    p2o.add_argument("--artist", default="Unknown")
    p2o.add_argument("--creator", default="cbt_osu_tool")
    p2o.add_argument("--version", default="7K")
    p2o.add_argument("--center", type=float, default=0.0)
    p2o.add_argument("--rail-width", type=float, default=269.0)
    p2o.add_argument("--lane-tolerance", type=float, default=0.2)
    p2o.add_argument("--snap-tolerance-ms", type=float, default=2.0,
                     help="Correct near-grid osu timings within this many ms (default: 2; 0 preserves raw times)")
    p2o.set_defaults(func=convert_phi_to_osu)

    o2p = sub.add_parser("osu2phi", help="Convert .osu (7K mania) to PhiEditer .pec")
    o2p.add_argument("-i", "--input", required=True, help="Input .osu path")
    o2p.add_argument("-o", "--output", required=True, help="Output .pec path")
    o2p.add_argument("--center", type=float, default=0.0)
    o2p.add_argument("--rail-width", type=float, default=269.0)
    o2p.add_argument("--delay-ms", type=float, default=0.0)
    o2p.add_argument("--strict-7k", action="store_true")
    o2p.set_defaults(func=convert_osu_to_phi)

    o2ph = sub.add_parser("osu2phinity", help="Convert osu!mania 1-10K to Phinity with per-note KeySlots")
    o2ph.add_argument("-i", "--input", required=True, help="Input osu!mania .osu")
    o2ph.add_argument("-o", "--output", required=True, help="Output .phinity path")
    o2ph.add_argument("--center", type=float, default=0.0, help="Phinity local X center")
    o2ph.add_argument("--rail-width", type=float, default=None,
                      help="Phinity lane spacing (default: automatic, fitting up to 10 lanes)")
    o2ph.set_defaults(func=convert_osu_to_phinity)

    ph2o = sub.add_parser("phinity2osu", help="Convert Phinity .phinity to .osu (7K)")
    ph2o.add_argument("-i", "--input", required=True, help="Input Phinity .phinity path")
    ph2o.add_argument("-o", "--output", required=True, help="Output .osu path")
    ph2o.add_argument("--audio", default="", help="Audio filename (defaults to Phinity Audio)")
    ph2o.add_argument("--title", default="", help="Title (defaults to SongName)")
    ph2o.add_argument("--artist", default="", help="Artist (defaults to Composer)")
    ph2o.add_argument("--creator", default="", help="Creator (defaults to Charter)")
    ph2o.add_argument("--version", default="7K")
    ph2o.add_argument("--center", type=float, default=0.0)
    ph2o.add_argument("--rail-width", type=float, default=269.0)
    ph2o.add_argument("--lane-tolerance", type=float, default=0.2)
    ph2o.add_argument("--snap-tolerance-ms", type=float, default=2.0,
                      help="Correct near-grid osu timings within this many ms (default: 2; 0 preserves raw times)")
    ph2o.set_defaults(func=convert_phinity_to_osu)

    ph2p = sub.add_parser(
        "phinity2phi",
        aliases=["phinity2pec"],
        help="Convert Phinity .phinity to PhiEditer .pec",
    )
    ph2p.add_argument("-i", "--input", required=True, help="Input Phinity .phinity path")
    ph2p.add_argument("-o", "--output", required=True, help="Output PhiEditer .pec path")
    ph2p.set_defaults(func=convert_phinity_to_phi)

    ph2c = sub.add_parser(
        "phinity2chain",
        aliases=["phinity2cbt"],
        help="Convert Phinity .phinity to ChainBeeT JSON",
    )
    ph2c.add_argument("-i", "--input", required=True, help="Input Phinity .phinity path")
    ph2c.add_argument("-o", "--output", required=True, help="Output ChainBeeT JSON")
    ph2c.add_argument("--directory", default="")
    ph2c.add_argument("--center", type=float, default=0.0)
    ph2c.add_argument("--rail-width", type=float, default=269.0)
    ph2c.add_argument("--lane-tolerance", type=float, default=0.2)
    ph2c.add_argument("--tolerance", type=float, default=0.002, help="Beat fraction tolerance")
    ph2c.set_defaults(func=convert_phinity_to_chain)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
