"""Conservative static Phinity -> PEC export, audited against Phinity v24.

No runtime expressions, scripts, prefabs or additive layers are evaluated.
Unsupported tracks are omitted as a whole so their remaining segments cannot
silently acquire a different starting value.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
import math

from phinity_compat import (event_address, extension_warnings,
                            fold_static_properties, is_track, visual_event_name)

PE_X = 2048 / 1920
PE_Y = 1400 / 1080
PE_SPEED = 18.0


def number(value: str | float) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("expected a finite number")
    return result


def fmt(value: float) -> str:
    return format(value, ".12g")


@dataclass
class Event:
    id: int
    start: float
    end: float
    first: float
    last: float
    ease: int


def render_pec(chart, resolve_time):
    """Return PEC text and diagnostics. resolve_time returns absolute ms."""
    chart = fold_static_properties(chart, resolve_time, for_pec=True)
    warnings = list(chart.warnings) + extension_warnings(chart)
    by_id = {line.id: line for line in chart.lines}
    track_ids = {line.id for line in chart.lines if is_track(line)}
    for line_id in sorted(track_ids):
        warnings.append(f"line {line_id}: Track path/body/head and attached notes omitted; PEC cannot preserve origin judgement and curved motion")
    viewport = chart.chart_information.get("ViewportMode", "ScaleFit")
    if viewport.lower() != "scalefit":
        warnings.append(f"ViewportMode {viewport}: viewport adaptation omitted in PEC")
    groups = defaultdict(list)
    for raw in chart.events:
        event_id = raw.get("Id", "?")
        try:
            scope = int(raw.get("Range", "0"))
            if scope not in (0, 1):
                name = visual_event_name(scope, int(raw.get("Type", "1")))
                detail = f" ({name})" if name else ""
                warnings.append(f"event {event_id}: unsupported Range {scope}{detail}; omitted")
                continue
            kind = int(raw.get("Type", "1"))
            target = int(raw.get("Target", "0"))
            derived = event_address(raw, version=int(chart.metadata.get("PhinityChartVersion", "1")))
            if derived != (scope, kind, target):
                warnings.append(f"event {event_id}: negative EventX overrides Range/Type/Target")
            scope, kind, target = derived
            if scope == 0 and target in track_ids:
                warnings.append(f"event {event_id}: Track line {target} event omitted")
                continue
            if scope != 0 or kind not in (1, 2, 3, 4, 6) or target < 0:
                name = visual_event_name(scope, kind)
                detail = f" ({name})" if name else ""
                warnings.append(f"event {event_id}: unsupported Range/Type {scope}/{kind}{detail}; omitted")
                continue
            groups[target, kind].append(raw)
        except ValueError as exc:
            warnings.append(f"event {event_id}: {exc}; omitted")

    bpm = sorted(chart.bpms, key=lambda p: p.start_time_ms)
    bpm_times = [p.start_time_ms for p in bpm]
    if len(set(bpm_times)) != len(bpm_times):
        raise ValueError("Ambiguous Phinity BPM changes at the same StartTime")
    tracks = {}
    for (target, kind), rows in groups.items():
        try:
            events = []
            for raw in rows:
                if number(raw.get("EventZ", "0")) != 0:
                    raise ValueError("EventZ layering is unsupported")
                if raw.get("EaseExpression", "").strip():
                    raise ValueError("custom easing is unsupported")
                if number(raw.get("LeftCut", "0")) != 0 or number(raw.get("RightCut", "1")) != 1:
                    raise ValueError("easing cuts are unsupported")
                start = resolve_time(raw.get("StartTime", "0"))
                end = resolve_time(raw.get("EndTime", raw.get("StartTime", "0")))
                first = number(raw.get("StartValue", "0"))
                last = number(raw.get("EndValue", raw.get("StartValue", "0")))
                ease = int(raw.get("Ease", "1"))
                if end < start:
                    raise ValueError("reversed event interval")
                if not (1 <= ease <= 29 or ease in (31, 32)):
                    raise ValueError(f"easing {ease} has no verified PEC equivalent")
                if kind == 6 and start != end and first != last and ease not in (31, 32):
                    raise ValueError("continuous speed curves cannot be expressed by cv")
                if kind == 4 and (min(first, last) < 0 or max(first, last) > 1):
                    raise ValueError("negative/out-of-range alpha has different PEC semantics")
                if kind == 4 and start != end and first != last and ease not in (1, 31, 32):
                    raise ValueError("standard PEC cf only supports linear alpha")
                if ease not in (1, 31, 32) and first != last and any(start < t < end for t in bpm_times):
                    raise ValueError("nonlinear curve crosses a BPM change")
                events.append(Event(int(raw["Id"]), start, end, first, last, ease))
            events.sort(key=lambda e: (e.start, e.id))
            previous_end = -math.inf
            previous_start = None
            for e in events:
                if e.start < previous_end or e.start == previous_start:
                    raise ValueError("overlapping or simultaneous events are ambiguous in PEC")
                previous_end = e.end
                previous_start = e.start
            tracks[target, kind] = events
        except ValueError as exc:
            warnings.append(f"line {target} Type {kind}: entire track omitted: {exc}")

    notes = []
    times = [0.0, *bpm_times]
    for n in chart.notes:
        if n.note_type == 5:
            warnings.append(f"note {n.id}: reserved Bomb Type 5 omitted; not a Tap")
            continue
        if n.line_id in track_ids:
            continue
        start = resolve_time(n.start_time)
        end = resolve_time(n.end_time) if n.note_type == 2 else start
        if end < start:
            raise ValueError(f"note {n.id}: end precedes start")
        if not math.isfinite(n.x):
            raise ValueError(f"note {n.id}: non-finite X")
        notes.append((n, start, end))
        times.extend((start, end))
    for events in tracks.values():
        times.extend(t for e in events for t in (e.start, e.end))
    origin = math.floor(min(times))
    knots = sorted(set([float(origin), *bpm_times]))
    speeds = [bpm[max(0, bisect_right(bpm_times, t) - 1)].bpm for t in knots]
    beats = [0.0]
    for i in range(1, len(knots)):
        beats.append(beats[-1] + (knots[i] - knots[i-1]) * speeds[i-1] / 60000)

    def beat(t):
        i = max(0, bisect_right(knots, t) - 1)
        return beats[i] + (t - knots[i]) * speeds[i] / 60000

    output = [str(origin)]
    output.extend(f"bp {fmt(beats[i])} {fmt(speeds[i])}" for i in range(len(knots)))
    if len(by_id) != len(chart.lines):
        raise ValueError("Duplicate Phinity line id")
    line_ids = (set(by_id) - track_ids) | {n.line_id for n, _, _ in notes} | {key[0] for key in tracks}
    if any(i < 0 for i in line_ids):
        raise ValueError("Negative line id")
    # PEC consumers commonly index contiguous arrays.
    line_map = {id_: i for i, id_ in enumerate(sorted(line_ids))}
    world = {}

    def static_transform(id_, visiting=None):
        if id_ in world:
            return world[id_]
        visiting = set() if visiting is None else visiting
        if id_ in visiting:
            raise ValueError(f"Cyclic Phinity parent line at {id_}")
        visiting.add(id_)
        line = by_id.get(id_)
        if line is None:
            warnings.append(f"line {id_}: missing line; using default transform")
            result = (0., 0., 0.)
        else:
            x, y, rotation = number(line.x), number(line.y), number(line.rotation)
            if line.father >= 0:
                px, py, pr = static_transform(line.father, visiting)
                angle = math.radians(pr)
                x, y = px + x*math.cos(angle) - y*math.sin(angle), py + y*math.cos(angle) + x*math.sin(angle)
                if int(line.attributes.get("RotateWithFather", "1")) != 0:
                    rotation += pr
                warnings.append(f"line {id_}: parent relationship reduced to static transform; inherited motion omitted")
                for kind in (1, 2, 3):
                    if tracks.pop((id_, kind), None):
                        warnings.append(f"line {id_} Type {kind}: parented transform animation omitted")
            result = (x, y, rotation)
        visiting.remove(id_)
        world[id_] = result
        return result

    def at(events, t, default, left=False):
        value = events[0].first if events else default
        for e in events:
            if e.start > t or (left and e.start == t):
                break
            if e.end <= t:
                value = e.first if left and e.end == t and e.ease == 31 else e.last
            elif e.start <= t:
                u = (t - e.start) / (e.end - e.start)
                if e.ease == 31:
                    return e.first
                if e.ease == 32:
                    return e.last
                if u == 0:
                    return e.first
                if e.ease != 1 and e.first != e.last:
                    raise ValueError("independent X/Y curves require splitting nonlinear easing")
                return e.first + (e.last-e.first)*u
        return value

    for id_ in sorted(line_ids):
        dest = line_map[id_]
        x, y, rotation = static_transform(id_)
        line = by_id.get(id_)
        alpha = number(line.attributes.get("Alpha", "1")) if line else 1.
        if not 0 <= alpha <= 1:
            warnings.append(f"line {id_}: base alpha clamped; negative-alpha note hiding omitted")
            alpha = min(1., max(0., alpha))
        if line and number(line.attributes.get("GlobalAlpha", "1")) != 1:
            warnings.append(f"line {id_}: GlobalAlpha omitted")
        if line and int(line.attributes.get("HideVisual", "0")) != 0:
            alpha = 0.
            # HideVisual is independent of the Alpha curve, and does not hide notes.
            tracks.pop((id_, 4), None)
        if line and "LineLength" in line.attributes:
            try:
                length = number(line.attributes["LineLength"])
                if not 0 <= length <= 65536:
                    raise ValueError("outside native range")
                if length == 0:
                    alpha = 0.
                    tracks.pop((id_, 4), None)
                else:
                    warnings.append(f"line {id_}: LineLength={fmt(length)} omitted; PEC has no finite line-length property")
            except ValueError:
                warnings.append(f"line {id_}: invalid LineLength; using default length as native fallback")
        if line and line.attributes.get("UI", "-1").strip().lower() not in ("-1", "0", "none", "null", ""):
            warnings.append(f"line {id_}: UI attachment omitted")
        xs, ys = tracks.get((id_, 1), []), tracks.get((id_, 2), [])
        boundaries = sorted({float(origin), *(t for e in xs+ys for t in (e.start, e.end))})
        if xs or ys:
            boundaries = sorted(set(boundaries) | {t for t in bpm_times if boundaries[0] < t < boundaries[-1]})
        movement = []
        try:
            for j, t in enumerate(boundaries):
                sx, sy = at(xs, t, x), at(ys, t, y)
                movement.append(f"cp {dest} {fmt(beat(t))} {fmt(1024+sx*PE_X)} {fmt(700+sy*PE_Y)}")
                if j+1 == len(boundaries):
                    continue
                end = boundaries[j+1]
                ex, ey = at(xs, end, x, left=True), at(ys, end, y, left=True)
                active = [e for e in xs+ys if e.start <= t < e.end and e.first != e.last and e.ease not in (31, 32)]
                eases = {e.ease for e in active}
                if len(eases) > 1 or any(e.ease != 1 and (e.start != t or e.end != end) for e in active):
                    raise ValueError("independent X/Y curves have incompatible easing or boundaries")
                ease = next(iter(eases), 1)
                if (sx, sy) != (ex, ey):
                    movement.append(f"cm {dest} {fmt(beat(t))} {fmt(beat(end))} {fmt(1024+ex*PE_X)} {fmt(700+ey*PE_Y)} {ease}")
        except ValueError as exc:
            warnings.append(f"line {id_}: X/Y animation omitted: {exc}")
            movement = [f"cp {dest} 0 {fmt(1024+x*PE_X)} {fmt(700+y*PE_Y)}"]
        output.extend(movement)

        for kind, default, scale, instant, animated in (
            (3, rotation, -1., "cd", "cr"),
            (4, alpha, 255., "ca", "cf"),
            (6, 1., PE_SPEED, "cv", None),
        ):
            events = tracks.get((id_, kind), [])
            value = events[0].first if events else default
            output.append(f"{instant} {dest} 0 {fmt(value*scale)}")
            for e in events:
                if e.start == e.end:
                    output.append(f"{instant} {dest} {fmt(beat(e.start))} {fmt(e.last*scale)}")
                    continue
                if e.ease in (31, 32):
                    output.append(f"{instant} {dest} {fmt(beat(e.start))} {fmt((e.first if e.ease == 31 else e.last)*scale)}")
                    if e.ease == 31:
                        output.append(f"{instant} {dest} {fmt(beat(e.end))} {fmt(e.last*scale)}")
                    continue
                cuts = [e.start, *(t for t in bpm_times if e.start < t < e.end), e.end]
                for start, end in zip(cuts, cuts[1:]):
                    first = e.first if start == e.start else e.first+(e.last-e.first)*(start-e.start)/(e.end-e.start)
                    last = e.last if end == e.end else e.first+(e.last-e.first)*(end-e.start)/(e.end-e.start)
                    output.append(f"{instant} {dest} {fmt(beat(start))} {fmt(first*scale)}")
                    if first != last:
                        suffix = f" {e.ease}" if kind == 3 else ""
                        output.append(f"{animated} {dest} {fmt(beat(start))} {fmt(beat(end))} {fmt(last*scale)}{suffix}")

    unsupported_defaults = {"Alpha": 1., "EndX": None, "VisibleTime": -1.,
                            "YOffset": 0., "JudgeMultiplier": 1., "IsHiddenUnderLine": 0.}
    for n, start, end in sorted(notes, key=lambda item: (item[1], item[0].id)):
        kind = n.note_type
        if kind not in (1, 2, 3, 4):
            warnings.append(f"note {n.id}: unknown Type {kind} treated as Tap")
            kind = 1
        attrs = n.attributes
        speed = number(attrs.get("Speed", "1")) * (1 if int(attrs.get("Upright", "1")) == 1 else -1)
        fake = int(attrs.get("Fake", "0")) == 1
        size = number(attrs.get("Size", "1"))
        unsupported = []
        for key, default in unsupported_defaults.items():
            if key in attrs:
                try:
                    value = {"true": 1., "false": 0.}.get(attrs[key].lower())
                    value = number(attrs[key]) if value is None else value
                    if value != (n.x if key == "EndX" else default):
                        unsupported.append(key)
                except ValueError:
                    unsupported.append(key)
        unsupported.extend(key for key in ("HoldLength", "NoteColor", "FxColor") if attrs.get(key, ""))
        if attrs.get("Appearance", "").strip():
            unsupported.append("Appearance")
        if attrs.get("KeySlots", "").strip() not in ("", "[]", "-1", "[-1]"):
            unsupported.append("KeySlots")
        if int(attrs.get("AlwaysPerfect", "0")) == 1:
            unsupported.append("AlwaysPerfect")
        if fake and attrs.get("IsDisappearImmediately", "1").strip().lower() in ("0", "false"):
            unsupported.append("IsDisappearImmediately")
        if unsupported:
            warnings.append(f"note {n.id}: omitted properties {', '.join(unsupported)}")
        tail = f" {fmt(beat(end))}" if kind == 2 else ""
        output.append(f"n{kind} {line_map[n.line_id]} {fmt(beat(start))}{tail} {fmt(n.x*PE_X)} {1 if speed >= 0 else 2} {int(fake)}")
        output.extend((f"# {fmt(abs(speed))}", f"& {fmt(size)}"))
    return "\n".join(output) + "\n", warnings
