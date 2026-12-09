"""Direct osu!mania -> Phinity import with native keyboard slot bindings."""
from __future__ import annotations

import math
from pathlib import PurePosixPath

from phinity_compat import SUPPORTED_PHINITY_VERSION


# Left to right. These are physical-layout labels for the preset, not saved
# physical bindings: the file stores stable Phinity slots, which are remappable.
MANIA_KEYS = {
    1: ("Space",),
    2: ("F", "J"),
    3: ("F", "J", "K"),
    4: ("D", "F", "J", "K"),
    5: ("D", "F", "Space", "J", "K"),
    6: ("S", "D", "F", "J", "K", "L"),
    7: ("S", "D", "F", "Space", "J", "K", "L"),
    8: ("S", "D", "F", "Space", "RightAlt", "J", "K", "L"),
    9: ("S", "D", "F", "Space", "RightAlt", "J", "K", "L", ";"),
    10: ("A", "S", "D", "F", "Space", "RightAlt", "J", "K", "L", ";"),
}
PHINITY_SLOTS = {"J": 1, "F": 2, "K": 3, "D": 4, "Space": 5,
                 "L": 6, "S": 7, "RightAlt": 8, ";": 9, "A": 0}


def mania_key_slots(keys: int) -> tuple[int, ...]:
    if keys not in MANIA_KEYS:
        raise ValueError(f"Phinity keyboard mapping supports 1-10K, got {keys}K")
    return tuple(PHINITY_SLOTS[key] for key in MANIA_KEYS[keys])


def _finite(value, label):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"{label} must be finite")
    return value


def _fmt(value):
    return format(value, ".15g")


def render_mania_phinity(chart, *, center=0., rail_width=None):
    """Preserve absolute note times and red BPM points; bind every Tap/Hold."""
    if chart.mode != 3:
        raise ValueError(f"Only osu!mania is supported (Mode=3), got Mode={chart.mode}")
    slots = mania_key_slots(chart.keys)
    center = _finite(center, "Lane center")
    width = min(252.1875, 1680 / max(1, chart.keys - 1)) if rail_width is None else _finite(rail_width, "Lane spacing")
    if width <= 0:
        raise ValueError("Lane spacing must be positive")
    audio = chart.audio_filename.replace("\\", "/")
    audio_path = PurePosixPath(audio)
    if audio_path.is_absolute() or ".." in audio_path.parts or ":" in audio:
        raise ValueError("Phinity audio must be a relative path within the chart workspace")
    metadata = chart.metadata
    output = ["[General Information]", f"PhinityChartVersion: {SUPPORTED_PHINITY_VERSION}",
              f"Audio: {audio}",
              f"SongName: {metadata.get('TitleUnicode') or metadata.get('Title', 'Converted from osu!mania')}",
              f"LatinSongName: {metadata.get('Title', '')}",
              f"Composer: {metadata.get('ArtistUnicode') or metadata.get('Artist', 'Unknown')}",
              f"Charter: {metadata.get('Creator', '')}",
              f"Level: {metadata.get('Version', str(chart.keys) + 'K')}",
              "", "[BPM Information]"]
    # The final red point at a duplicate time wins, as in an osu timing section.
    bpms = {}
    for point in chart.bpm_points:
        time = _finite(point.time_ms, "BPM offset")
        bpm = _finite(point.bpm, "BPM")
        if bpm <= 0:
            raise ValueError("BPM must be positive")
        bpms[time] = bpm
    if not bpms:
        bpms[0.] = 120.
    for id_, (time, bpm) in enumerate(sorted(bpms.items())):
        output.extend((f"Id: {id_}", f"StartTime: {_fmt(time)}", "StartBeat: 0",
                       f"BPM: {_fmt(bpm)}", "Divide: 4", ""))
    output.extend(("[Line Information]", "Id: 0", "X: 0", "Y: 0", "Rotation: 0", "", "[Note Information]"))
    notes = [(1, note.lane, note.time_ms, note.time_ms) for note in chart.taps]
    notes.extend((2, note.lane, note.start_ms, note.end_ms) for note in chart.holds)
    for id_, (kind, lane, start, end) in enumerate(sorted(notes, key=lambda n: (n[2], n[1], n[0]))):
        if not 0 <= lane < chart.keys:
            raise ValueError(f"Note lane {lane} is outside {chart.keys}K")
        start, end = _finite(start, "Note start"), _finite(end, "Note end")
        if kind == 2 and end <= start:
            raise ValueError("osu!mania Hold end must be after its start")
        x = _finite(center + (lane - (chart.keys - 1) / 2) * width, "Note X")
        output.extend((f"{id_} {kind} 0 {_fmt(x)} {_fmt(start / 1000)} {_fmt(end / 1000)}",
                       f"KeySlots: [{slots[lane]}]"))
    return "\n".join(output) + "\n"
