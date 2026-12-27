"""Causal detector inputs. Only sensor times enter this module, in integer milliseconds."""

from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from statistics import median
from typing import Protocol

from edge.timing import MS, TimingWatch


@dataclass(frozen=True, slots=True)
class Tick:
    at_ms: int
    stamp_ms: int | None  # None is an idle poll, zero is an unknown header
    peer_ms: int | None  # last strictly earlier reference sensor arrival


class Detector(Protocol):
    def step(self, tick: Tick) -> str | None: ...


def ticks(
    frames: Iterable[tuple[int, int]], peer: Iterable[int], start: int, end: int, poll_ms: int
) -> Iterator[Tick]:
    """Keep the EA-001 poll-before-arrival semantics, including at exact boundaries."""
    if poll_ms < 1 or not 0 <= start < end:
        raise ValueError("Invalid replay clock")
    peers = iter(peer)
    following = next(peers, None)
    last = None

    def sample(at, stamp=None):
        nonlocal following, last
        while following is not None and following < at:
            if following < start or (last is not None and following < last):
                raise ValueError("Invalid reference clock")
            last = following
            following = next(peers, None)
        return Tick(at, stamp, last)

    previous = due = start
    for at, stamp in frames:
        if not previous <= at < end:
            raise ValueError("Arrival outside replay or out of order")
        while due < at:
            yield sample(due)
            due += poll_ms
        yield sample(at)
        yield sample(at, stamp)
        previous = at
        due = at + poll_ms
    while due < end:
        yield sample(due)
        due += poll_ms


class Rules:
    def __init__(self, repeat_ms: int, silence_ms: int | None):
        self.watch = TimingWatch(repeat_ms, silence_ms)

    def step(self, tick: Tick) -> str | None:
        if tick.stamp_ms is None:
            return self.watch.poll(tick.at_ms * MS)
        return self.watch.receive(tick.at_ms * MS, tick.stamp_ms * MS)


FEATURES = ("elapsed_periods", "elapsed_seconds", "peer_age_periods", "is_repeat")


@dataclass(frozen=True, slots=True)
class Observation:
    kind: str
    since_ms: int
    values: tuple[float, ...]


class Features:
    """Bounded state, nine arrival intervals. No subtraction of clocks across devices."""

    def __init__(self):
        self.intervals: deque[int] = deque(maxlen=9)
        self.last: int | None = None
        self.stamp: int | None = None
        self.since = 0
        self.now = 0

    def step(self, tick: Tick) -> Observation | None:
        at = tick.at_ms
        if at < self.now or (tick.peer_ms is not None and not 0 <= tick.peer_ms < at):
            raise ValueError("Invalid feature clock")
        self.now = at
        if tick.stamp_ms is None:
            if self.last is None or self.last == at:
                return None
            since = self.last
            kind = "arrival_gap"
        else:
            if self.last is not None and at > self.last:
                self.intervals.append(at - self.last)
            self.last = at
            if not tick.stamp_ms or self.stamp != tick.stamp_ms:
                self.stamp = tick.stamp_ms
                self.since = at
                return None
            since = self.since
            kind = "header_repeated"
        if len(self.intervals) < 3:
            return None
        period = median(self.intervals)
        age = at - since
        peer_age = 4.0 if tick.peer_ms is None else min(4.0, (at - tick.peer_ms) / period)
        return Observation(
            kind,
            since,
            (
                min(8.0, age / period),
                min(2.0, age / 1000),
                peer_age,
                float(kind == "header_repeated"),
            ),
        )
