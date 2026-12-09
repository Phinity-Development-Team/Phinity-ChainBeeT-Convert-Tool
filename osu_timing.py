"""Bounded timing cleanup for integer-millisecond osu! hit objects.

Closest common ticks follow ppy/osu ControlPointInfo and
BindableBeatDivisor (60357ad8562db15aaf7fe0b92a33c890e8899e02).
Fine subdivisions and offsets outside the tolerance remain authored timings.
"""
from bisect import bisect_right
import math


COMMON_DIVISORS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 16)
FINE_DIVISORS = (24, 32, 48, 64)


def _round_away(value):
    return math.copysign(math.floor(abs(value) + .5), value)


class OsuTimeQuantizer:
    def __init__(self, bpm_points, tolerance_ms=2.0):
        self.tolerance = float(tolerance_ms)
        if not math.isfinite(self.tolerance) or self.tolerance < 0:
            raise ValueError("snap tolerance must be a finite, nonnegative number")
        self.points = sorted((p.time_ms, 60000 / p.bpm) for p in bpm_points)
        self.times = [p[0] for p in self.points]
        self.changed_endpoints = 0
        self.max_shift_ms = 0
        self.collapsed_holds_avoided = 0

    def _closest(self, time, divisors, *, include_next=True):
        index = max(0, bisect_right(self.times, time) - 1)
        offset, beat_length = self.points[index]
        candidates = []
        for divisor in divisors:
            step = beat_length / divisor
            tick = offset + _round_away((max(time, 0) - offset) / step) * step
            if tick < 0:
                tick += step
            candidates.append(tick)
        tick = min(candidates, key=lambda value: abs(value - time))
        if include_next and index + 1 < len(self.points):
            next_time = self.points[index + 1][0]
            if abs(time - next_time) <= abs(time - tick):
                tick = next_time
        return tick

    def _candidate(self, time):
        original = int(round(time))
        if self.tolerance == 0 or time < 0:
            return original
        tick = self._closest(original, COMMON_DIVISORS)
        distance = abs(original - tick)
        # osu's check ignores sub-millisecond residuals. Do not move those.
        if distance < 1 - 1e-7 or distance > self.tolerance:
            return original
        # A genuine 1/24, 1/32, 1/48 or 1/64 may be near a common tick at
        # high BPM. Preserve it when the authored time fits that finer grid.
        fine_tick = self._closest(time, FINE_DIVISORS, include_next=False)
        if abs(time - fine_tick) <= .5 and abs(time - fine_tick) + 1e-7 < abs(time - tick):
            return original
        snapped = int(round(tick))
        return snapped if abs(snapped - original) <= self.tolerance else original

    def _record(self, original, result):
        change = abs(result - int(round(original)))
        if change:
            self.changed_endpoints += 1
            self.max_shift_ms = max(self.max_shift_ms, change)
        return result

    def tap(self, time):
        return self._record(time, self._candidate(time))

    def hold(self, start, end):
        head, tail = self._candidate(start), self._candidate(end)
        if tail <= head:
            # Independent rounding must not turn a short Hold into a zero-length
            # object or move its tail before its head. Keep its original pair.
            head = int(round(start))
            tail = max(head + 1, int(round(end)))
            self.collapsed_holds_avoided += 1
        return self._record(start, head), self._record(end, tail)

    def report(self):
        return dict(changed_endpoints=self.changed_endpoints,
                    max_shift_ms=self.max_shift_ms,
                    collapsed_holds_avoided=self.collapsed_holds_avoided,
                    tolerance_ms=self.tolerance)
