"""Bounded, immutable child-indexed TF forest for a single recording cutoff."""

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from types import MappingProxyType

from nav2_triage.diagnostics.rigid import IDENTITY, compose, interpolate, inverse
from nav2_triage.domain.transforms import (
    EdgeStatus,
    LookupStatus,
    Pose,
    StampedPose,
    TransformLeg,
    TransformRef,
    TransformStep,
)

MAX_DEPTH = 64


@dataclass(frozen=True, slots=True)
class Entry:
    value: StampedPose
    ref: TransformRef
    static: bool


@dataclass(frozen=True, slots=True)
class Track:
    parent: str
    child: str
    rows: tuple[Entry, ...]
    stamps: tuple[int, ...]
    static: bool
    conflicts: tuple[TransformRef, ...]

    @classmethod
    def build(cls, entries: list[Entry]) -> "Track":
        first = entries[0]
        unique: dict[int, Entry] = {}
        conflict: tuple[TransformRef, ...] = ()
        for e in entries:
            t = 0 if e.static else int(e.value.stamp_ns)
            if e.static != first.static or e.value.parent != first.value.parent:
                conflict = (first.ref, e.ref)
                break
            old = unique.setdefault(t, e)
            if old.value.pose != e.value.pose and not (
                old.value.pose.translation == e.value.pose.translation
                and all(
                    a == -b
                    for a, b in zip(
                        old.value.pose.rotation_xyzw, e.value.pose.rotation_xyzw, strict=True
                    )
                )
            ):
                conflict = (old.ref, e.ref)
                break
        times = tuple(sorted(unique))
        return cls(
            first.value.parent,
            first.value.child,
            tuple(unique[t] for t in times),
            times,
            first.static,
            conflict,
        )

    def sample(self, at: int, reverse: bool, max_gap: int) -> tuple[TransformStep, Pose | None]:
        pos = bisect_left(self.stamps, at)
        gap = None
        value: Pose | None = None
        status: EdgeStatus
        if self.static:
            status, selected = "static", self.rows[:1]
            value = selected[0].value.pose
        elif pos < len(self.stamps) and self.stamps[pos] == at:
            status, selected = "exact", self.rows[pos : pos + 1]
            value = selected[0].value.pose
        elif pos == 0:
            status, selected = "past_extrapolation", self.rows[:1]
        elif pos == len(self.stamps):
            status, selected = "future_extrapolation", self.rows[-1:]
        else:
            selected = self.rows[pos - 1 : pos + 1]
            span = self.stamps[pos] - self.stamps[pos - 1]
            gap = str(span)
            if span > max_gap:
                status = "sampling_gap"
            else:
                status = "interpolated"
                value = interpolate(
                    selected[0].value.pose,
                    selected[1].value.pose,
                    (at - self.stamps[pos - 1]) / span,
                )
        step = TransformStep(
            parent=self.parent,
            child=self.child,
            inverse=reverse,
            status=status,
            earliest_ns=None if self.static else str(self.stamps[0]),
            latest_ns=None if self.static else str(self.stamps[-1]),
            gap_ns=gap,
            refs=tuple(e.ref for e in selected),
        )
        return step, inverse(value) if reverse and value else value


class Tree:
    def __init__(self, entries: Iterable[Entry]):
        groups: dict[str, list[Entry]] = defaultdict(list)
        for entry in entries:
            groups[entry.value.child].append(entry)
        self.tracks = MappingProxyType({child: Track.build(rows) for child, rows in groups.items()})

    def lookup(self, source: str, target: str, at: int | None, max_gap: int) -> TransformLeg:
        # None means latest common time across all dynamic edges, never latest per edge.
        def failed(
            code: LookupStatus, frames: tuple[str, ...], refs: tuple[TransformRef, ...]
        ) -> TransformLeg:
            return TransformLeg(
                source=source,
                target=target,
                time_ns=str(at) if at is not None else None,
                status=code,
                steps=(),
                frontier=frames,
                conflicts=refs,
            )

        branches: list[list[str]] = []
        for start in (source, target):
            path = [start]
            while (track := self.tracks.get(path[-1])) is not None:
                if track.conflicts:
                    return failed("conflicting_tree", (track.child,), track.conflicts)
                if track.parent in path:
                    return failed(
                        "cycle",
                        (*path, track.parent),
                        tuple(self.tracks[f].rows[0].ref for f in path),
                    )
                if len(path) > MAX_DEPTH:
                    return failed("depth_limit", tuple(path), ())
                path.append(track.parent)
            branches.append(path)
        left, right = branches
        if left[-1] != right[-1]:
            refs = tuple(self.tracks[f].rows[0].ref for path in branches for f in path[:-1])
            return failed("disconnected", (left[-1], right[-1]), refs)
        while left and right and left[-1] == right[-1]:
            left.pop()
            right.pop()
        route = [(self.tracks[f], False) for f in left] + [
            (self.tracks[f], True) for f in reversed(right)
        ]
        dynamic = [tr for tr, _ in route if not tr.static]
        time = at if at is not None else min((tr.stamps[-1] for tr in dynamic), default=0)
        status: LookupStatus = "available"
        if at is None and any(tr.stamps[0] > time for tr in dynamic):
            status = "no_common_time"
        steps: list[TransformStep] = []
        pose = IDENTITY
        for edge, reverse in route:
            step, transform = edge.sample(time, reverse, max_gap)
            steps.append(step)
            if transform:
                pose = compose(transform, pose)
            elif status == "available" and step.status in (
                "past_extrapolation",
                "future_extrapolation",
                "sampling_gap",
            ):
                status = step.status
        return TransformLeg(
            source=source,
            target=target,
            time_ns=str(time) if time else None,
            status=status,
            steps=tuple(steps),
            pose=pose if status == "available" else None,
        )
