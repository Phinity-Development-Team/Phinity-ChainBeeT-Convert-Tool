"""Shared, static-only compatibility rules audited against Phinity v24.

No expression evaluation or runtime sampling is performed here. A property can
be folded only when its complete authored track has one fixed numeric value.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
import math

SUPPORTED_PHINITY_VERSION = 24


def finite_number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("expected a finite number")
    return result


def event_address(raw, *, version=23):
    """Resolve native addressing; v24 explicit Type/Target win over columns."""
    scope = int(raw.get("Range", "0"))
    kind = int(raw.get("Type", "1"))
    target = int(raw.get("Target", "0"))
    x = finite_number(raw.get("EventX", "0"))
    if scope in (0, 1) and x < 0 and (version < 24 or "Type" not in raw or "Target" not in raw):
        slot = max(0, math.floor(-x - 1))
        return 0, (1, 2, 3, 4, 6)[4 - slot % 5], slot // 5
    return scope, kind, target


def is_track(line):
    return line is not None and line.attributes.get("Kind", "Line").strip().lower() == "track"


def extension_warnings(chart):
    descriptions = {
        "[Playback Information]": "audio looping, script score/end rules omitted; audio is not repeated or retimed",
        "[Camera Information]": "camera keyframes/perspective omitted; no camera baking",
        "[Button Information]": "interactive buttons omitted; button clicks cannot be represented",
        "[Button Script Information]": "button Action handlers omitted; no script execution",
        "[Prefab Reference Information]": "Prefab instances/local storyboards/translations omitted; no clone or judgement-query execution",
    }
    result = []
    for section in sorted(chart.extra_sections):
        description = descriptions.get(section, "runtime extension omitted (no script/prefab execution)")
        result.append(f"{section}: {description}")
        rows = chart.extension_data.get(section, [])
        if section == "[Playback Information]":
            fields = _extension_fields(rows)
            for key in ("ScoreMode", "EndMode", "AudioLoopStart", "AudioLoopEnd"):
                if key in fields:
                    result.append(f"{section}: {key}={fields[key]} omitted")
        elif section == "[Property Binding Information]":
            kinds = {value.strip().lower() for row in rows if ":" in row
                     for key, value in [row.split(":", 1)] if key.strip() == "TargetKind"}
            if "camera" in kinds:
                result.append(f"{section}: Camera bindings omitted; no variable-driven camera evaluation")
    return result


def _extension_fields(rows):
    return {key.strip(): value.strip() for row in rows if ":" in row
            for key, value in [row.split(":", 1)]}


def visual_event_name(scope, kind):
    """Range-specific names; geometry Z is distinct from EventZ layers."""
    if scope == 0 and kind == 23:
        return "Line Length"
    if scope in (0, 1, 8) and kind == 24:
        return "Z depth"
    if scope == 1 and kind == 25:
        return "Pitch"
    return ""


def _constant_value(rows, resolve_time):
    value = None
    for raw in rows:
        if finite_number(raw.get("EventZ", "0")) != 0:
            raise ValueError("EventZ layering")
        if raw.get("EaseExpression", "").strip():
            raise ValueError("custom easing")
        if not 1 <= int(raw.get("Ease", "1")) <= 32:
            raise ValueError("unknown easing")
        if (finite_number(raw.get("LeftCut", "0")), finite_number(raw.get("RightCut", "1"))) != (0, 1):
            raise ValueError("easing cuts")
        start = resolve_time(raw.get("StartTime", "0"))
        end = resolve_time(raw.get("EndTime", raw.get("StartTime", "0")))
        if end < start:
            raise ValueError("reversed event interval")
        first = finite_number(raw.get("StartValue", "0"))
        last = finite_number(raw.get("EndValue", raw.get("StartValue", "0")))
        if first != last or (value is not None and first != value):
            raise ValueError("property changes over time")
        value = first
    return value


def fold_static_properties(chart, resolve_time, *, for_pec):
    """Return an independent chart with exactly representable constants folded.

    Unconvertible groups stay intact so the exporter can diagnose the entire track.
    Type 7 is folded into PEC note speed, never into integrated line speed (cv).
    """
    groups = defaultdict(list)
    for i, raw in enumerate(chart.events):
        try:
            scope, kind, target = event_address(raw, version=int(chart.metadata.get("PhinityChartVersion", "1")))
        except ValueError:
            continue  # The exporter reports malformed events.
        if scope == 1 and kind in ((1, 7, 8, 11, 12) if for_pec else (1, 8)):
            groups[scope, target, kind].append((i, raw))
        elif for_pec and scope == 0 and kind == 7:
            groups[scope, target, kind].append((i, raw))
        elif (scope in (0, 1) and kind == 24) or (scope == 1 and kind == 25):
            groups[scope, target, kind].append((i, raw))

    constants = {}
    consumed = set()
    for key, indexed in groups.items():
        try:
            value = _constant_value([raw for _, raw in indexed], resolve_time)
            # Only the neutral 3D state is representable without projection.
            if key[2] not in (24, 25) or value == 0:
                constants[key] = value
        except ValueError:
            pass

    note_ids = {note.id for note in chart.notes}
    line_ids = {line.id for line in chart.lines} | {note.line_id for note in chart.notes}
    for key in list(constants):
        scope, target, kind = key
        if target not in (note_ids if scope == 1 else line_ids):
            del constants[key]
    # Type 11/12 both replace the same native Size curve. Conflicting values
    # or a dynamic companion must not be partially applied.
    for note in chart.notes:
        size_keys = [(1, note.id, k) for k in (11, 12) if (1, note.id, k) in groups]
        if any(k not in constants for k in size_keys) or len({constants[k] for k in size_keys}) > 1:
            for k in size_keys:
                constants.pop(k, None)

    for key in constants:
        consumed.update(i for i, _ in groups[key])
    notes = []
    for note in chart.notes:
        attrs = dict(note.attributes)
        x = constants.get((1, note.id, 1), note.x)
        if (1, note.id, 1) in constants:
            attrs["EndX"] = str(x)  # The native local-X lock also replaces EndX.
        relative = constants.get((1, note.id, 8), 0.)
        if "EndX" in attrs and relative:
            try:
                attrs["EndX"] = str(finite_number(attrs["EndX"]) + relative)
            except ValueError:
                pass  # Preserve the unsupported value for exporter diagnostics.
        x += relative
        if for_pec:
            size = constants.get((1, note.id, 11), constants.get((1, note.id, 12)))
            if size is not None:
                attrs["Size"] = str(size)
            # Note Type 7 overrides the line multiplier; it does not multiply it.
            flow = constants.get((1, note.id, 7), constants.get((0, note.line_id, 7)))
            if flow is not None:
                attrs["Speed"] = str(finite_number(attrs.get("Speed", "1")) * max(0., flow))
        notes.append(replace(note, x=x, attributes=attrs))
    return replace(chart, notes=notes,
                   events=[raw for i, raw in enumerate(chart.events) if i not in consumed])
