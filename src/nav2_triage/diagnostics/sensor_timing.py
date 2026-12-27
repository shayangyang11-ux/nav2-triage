"""Intersect adjacent message intervals on recorder time. Never align sensor epochs."""

from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from statistics import median
from typing import Literal


@dataclass(frozen=True, slots=True)
class Point:
    row: int
    log: int
    stamp: int | None


def delta(a: Point, b: Point) -> int | None:
    return None if not a.stamp or not b.stamp else b.stamp - a.stamp


FOLLOW_PAIRS = 3


def follow_state(start: Point, tail: tuple[Point, ...], limit: int) -> str:
    """Only the immediately following pairs count. Never bridge a second anomaly."""
    if len(tail) != FOLLOW_PAIRS:
        return "short"
    compressed = True
    for a, b in pairwise((start, *tail)):
        logged = b.log - a.log
        stamp = delta(a, b)
        if stamp is None or not 0 < stamp < limit:
            return "stamp_conflict"
        if not 0 <= logged < limit:
            return "new_gap"
        if 2 * logged > stamp:
            compressed = False
    return "compressed" if compressed else "not_compressed"


@dataclass(frozen=True, slots=True)
class Gap:
    before: Point
    after: Point
    left: int
    right: int

    @property
    def duration(self) -> int:
        return self.right - self.left


@dataclass(frozen=True, slots=True)
class Reference:
    state: Literal["uncovered", "slow", "shared", "boundary", "stamp_conflict", "continuous"]
    count: int
    longest: Gap | None
    gaps: tuple[Gap, ...]
    stamp_issues: int


class Track:
    def __init__(self, points: Sequence[Point]) -> None:
        self.points = tuple(points)
        self.times = tuple(p.log for p in points)
        if any(a > b for a, b in pairwise(self.times)):
            raise ValueError("Reference clock regressed")
        steps = [b - a for a, b in pairwise(self.times) if b > a]
        self.period = median(steps) if steps else None

    def inspect(self, start: int, end: int, limit: int) -> Reference:
        if not 0 <= start < end or limit <= 0:
            raise ValueError("Expected a positive interval")
        left = bisect_right(self.times, start)
        right = bisect_left(self.times, end)
        if not left or right == len(self.times):
            return Reference("uncovered", right - left, None, (), 0)
        intervals = self.points[left - 1 : right + 1]
        # Include the two bracketing records, but count only silence inside the scan gap.
        spans = [Gap(a, b, max(a.log, start), min(b.log, end)) for a, b in pairwise(intervals)]
        longest = max(spans, key=lambda s: s.duration)
        gaps = tuple(g for g in spans if g.duration >= limit)
        issues = sum(
            1
            for a, b in pairwise(intervals)
            if (d := delta(a, b)) is None or d <= 0 or (d >= limit and b.log - a.log < limit)
        )
        state: Literal["slow", "shared", "boundary", "stamp_conflict", "continuous"]
        if self.period is None or self.period >= limit:
            state = "slow"
        elif gaps:
            state = "shared"
        elif any(b.log - a.log >= limit for a, b in pairwise(intervals)):
            state = "boundary"
        elif issues:
            state = "stamp_conflict"
        else:
            state = "continuous"
        return Reference(state, right - left, longest, gaps, issues)


def common_silence(a: Reference, b: Reference) -> tuple[int, Gap, Gap] | None:
    """Largest contiguous intersection of three channels, never a sum across gaps."""
    best: tuple[int, Gap, Gap] | None = None
    i = j = 0
    while i < len(a.gaps) and j < len(b.gaps):
        x, y = a.gaps[i], b.gaps[j]
        overlap = min(x.right, y.right) - max(x.left, y.left)
        if overlap > 0 and (best is None or overlap > best[0]):
            best = overlap, x, y
        if x.right <= y.right:
            i += 1
        else:
            j += 1
    return best
