"""Bounded incident selection. Only trigger times enter this policy, never ground truth."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class Interval:
    start_ms: int
    end_ms: int
    triggers: int = 1


@dataclass(frozen=True)
class Allocation:
    action: Literal["open", "extend", "covered", "window_limit", "duration_limit"]
    index: int | None
    charged_ms: int


class EpisodeBudget:
    """Ordered, half-open intervals. Never replace earlier evidence to fit a later alert."""

    def __init__(
        self,
        start_ms: int,
        end_ms: int,
        *,
        pre_ms: int,
        post_ms: int,
        max_windows: int,
        max_duration_ms: int,
    ):
        values = (start_ms, end_ms, pre_ms, post_ms, max_windows, max_duration_ms)
        if (
            any(type(v) is not int for v in values)
            or not 0 <= start_ms < end_ms
            or not 1 <= max_windows <= 32
            or not 1 <= max_duration_ms <= 3_600_000
            or not 1 <= pre_ms <= 3_600_000
            or not 1 <= post_ms <= 3_600_000
        ):
            raise ValueError("Invalid retention limits")
        self.start, self.end = start_ms, end_ms
        self.pre, self.post = pre_ms, post_ms
        self.max_windows, self.max_duration = max_windows, max_duration_ms
        self._last = start_ms
        self._windows: list[Interval] = []
        self.used_ms = 0

    @property
    def windows(self) -> tuple[Interval, ...]:
        return tuple(self._windows)

    def offer(self, at_ms: int) -> Allocation:
        if type(at_ms) is not int or not self._last <= at_ms < self.end:
            raise ValueError("Invalid trigger clock")
        self._last = at_ms
        start = max(self.start, at_ms - self.pre)
        end = min(self.end, at_ms + self.post)
        previous = self._windows[-1] if self._windows else None
        if previous and start <= previous.end_ms:
            cost = end - previous.end_ms
            if self.used_ms + cost > self.max_duration:
                return Allocation("duration_limit", None, 0)
            self._windows[-1] = Interval(previous.start_ms, end, previous.triggers + 1)
            action: Literal["extend", "covered", "open"] = "extend" if cost else "covered"
        else:
            cost = end - start
            if len(self._windows) >= self.max_windows:
                return Allocation("window_limit", None, 0)
            if self.used_ms + cost > self.max_duration:
                return Allocation("duration_limit", None, 0)
            self._windows.append(Interval(start, end))
            action = "open"
        self.used_ms += cost
        return Allocation(action, len(self._windows) - 1, cost)
