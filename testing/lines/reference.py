"""Double-precision screen-space oracle for patterned lines, independent of DPG."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import groupby
from math import hypot, isfinite, ulp


PATTERNS = {
    "dashed": (8, 4),
    "dotted": (0, 6),
    "dash_dot": (10, 4, 0, 4),
    "dash_dot_dot": (10, 4, 0, 4, 0, 4),
}


@dataclass
class Run:
    """One finite subpath. Each dash includes any intervening vertices."""

    length: float
    dashes: list
    dots: list
    peaks: list


def _runs(points):
    run = []
    for x, y in points:
        p = float(x), float(y)
        if not all(map(isfinite, p)):
            if len(run) >= 2:
                yield run
            run = []
        elif not run or run[-1] != p:
            run.append(p)
    if len(run) >= 2:
        yield run


def _extrema(points):
    # Test the two outside neighbours of the entire equal-height plateau.
    for _, indices in groupby(range(len(points)), key=lambda i: points[i][1]):
        first = next(indices)
        last = max(indices, default=first)
        if first == 0 or last == len(points) - 1:
            continue
        y = points[first][1]
        left, right = y - points[first - 1][1], y - points[last + 1][1]
        if min(left, right) >= 3 or max(left, right) <= -3:
            yield first
            if first != last:
                yield last


def _layout_run(points, pattern, phase, protect_peaks, dpi):
    distance = [0.0]
    for (x, y), (u, v) in zip(points, points[1:]):
        distance.append(distance[-1] + hypot(u - x, v - y))
    length = distance[-1]
    if not isfinite(length):
        raise ValueError("Non-finite path length")
    vertices = [(dpi * x, dpi * y) for x, y in points]

    def at(s):
        i = bisect_left(distance, s)
        if distance[i] == s:
            return vertices[i]
        t = (s - distance[i - 1]) / (distance[i] - distance[i - 1])
        a, b = vertices[i - 1], vertices[i]
        return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))

    # Intersect the periodic pattern with the whole arc-length axis, then
    # map the resulting intervals back to the original polyline.
    result = Run(length, [], [], [])
    candidates = set(_extrema(points)) if protect_peaks else set()
    period = sum(pattern)
    # A diagonal may be a few ulps shorter or longer than the exact period.
    tolerance = 4 * ulp(length)
    offset = phase % period
    for k in range(1 + int((length + tolerance + offset) // period)):
        start = k * period - offset
        for width, gap in zip(pattern[::2], pattern[1::2]):
            end = start + width
            if width == 0 and 0 <= start <= length + tolerance:
                result.dots.append(at(min(start, length)))
            elif width and start < length - tolerance and end > 0:
                lo, hi = max(0, start), min(length, end)
                inside = vertices[bisect_right(distance, lo):bisect_left(distance, hi)]
                result.dashes.append([at(lo), *inside, at(hi)])
            if candidates:
                candidates.difference_update(range(bisect_left(distance, start),
                                                   bisect_right(distance, end)))
            start = end + gap
    result.peaks = [vertices[i] for i in sorted(candidates)]
    return result


def layout(points, style, *, phase=0.0, protect_peaks=False, dpi=1.0):
    """Return runs in drawing order. Inputs and run lengths use logical pixels.

    Coordinates in the result are scaled by dpi. A dot at either endpoint
    belongs to the path. Non-finite coordinates restart the supplied phase.
    """
    pattern = PATTERNS[style]
    return [_layout_run(run, pattern, phase, protect_peaks, dpi) for run in _runs(points)]
