"""Describe stale scan observations without inferring device or network failures."""

from collections import Counter
from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.contracts import (
    MAX_TICKS,
    Experiment,
    TimingInput,
    TimingResult,
)
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import Nanoseconds

Pattern = Literal[
    "repeated_header", "late_on_arrival", "arrival_gap", "clock_regression", "unresolved"
]


class TimingWitness(Contract):
    offset_ns: Nanoseconds
    age_ns: Nanoseconds
    since_arrival_ns: Nanoseconds
    age_at_arrival_ns: Nanoseconds


class TimingGroup(Contract):
    pattern: Pattern
    ticks: int = Field(ge=1, le=MAX_TICKS)
    runs: int = Field(ge=1, le=MAX_TICKS)
    first: TimingWitness


class TimingPatterns(Contract):
    schema_version: Literal["timing-patterns/v1"] = "timing-patterns/v1"
    scope: Literal["timing_model_only"] = "timing_model_only"
    plan_sha256: Digest
    tick_ms: Literal[10, 20, 50]
    timeout_ns: Nanoseconds
    ticks: int = Field(ge=1, le=MAX_TICKS)
    stale_ticks: int = Field(ge=0, le=MAX_TICKS)
    groups: tuple[TimingGroup, ...] = Field(max_length=5)

    @model_validator(mode="after")
    def partition(self) -> Self:
        if (
            self.stale_ticks > self.ticks
            or sum(g.ticks for g in self.groups) != self.stale_ticks
            or len({g.pattern for g in self.groups}) != len(self.groups)
        ):
            raise ValueError("Expected a partition of the stale samples")
        previous = -1
        step = self.tick_ms * 1_000_000
        timeout = int(self.timeout_ns)
        for group in self.groups:
            w = group.first
            offset = int(w.offset_ns)
            if (
                group.runs > group.ticks
                or offset % step
                or not previous < offset < self.ticks * step
                or int(w.age_ns) != int(w.since_arrival_ns) + int(w.age_at_arrival_ns)
                or int(w.age_ns) <= timeout
                or (group.pattern == "arrival_gap") != (int(w.since_arrival_ns) > timeout)
                or (group.pattern == "late_on_arrival" and int(w.age_at_arrival_ns) <= timeout)
            ):
                raise ValueError("Inconsistent timing witness")
            previous = offset
        return self


def _observations(data: TimingInput) -> list[tuple[int, int, Pattern]]:
    """Use every arrival, including history and those between grid points."""
    high = previous = 0
    observations: list[tuple[int, int, Pattern]] = []
    regressed = False
    for arrival, header in data.scans:
        log, stamp = int(arrival), int(header)
        # Do not interpret duplicates or apparent progress during a backwards excursion.
        regressed = stamp < high or (regressed and stamp <= high)
        kind: Pattern = "unresolved"
        if regressed:
            kind = "clock_regression"
        elif stamp == previous:
            kind = "repeated_header"
        elif previous and log - stamp > int(data.timeout_ns):
            kind = "late_on_arrival"
        observations.append((log, stamp, kind))
        high, previous = max(high, stamp), stamp
    return observations


def group_stale(data: TimingInput, result: TimingResult) -> tuple[TimingGroup, ...]:
    """One bounded witness per category. Fresh points break consecutive runs."""
    if not result.matches(data):
        raise InputError("unrelated_experiment", "Timing counts differ from the input")
    observations = _observations(data)
    cursor = 0
    start = int(data.window.start_ns)
    timeout = int(data.timeout_ns)
    counts: Counter[Pattern] = Counter()
    runs: Counter[Pattern] = Counter()
    witnesses: dict[Pattern, TimingWitness] = {}
    previous: Pattern | None = None
    for tick in range(start, int(data.window.end_ns), data.tick_ms * 1_000_000):
        while cursor + 1 < len(observations) and observations[cursor + 1][0] <= tick:
            cursor += 1
        log, header, kind = observations[cursor]
        if tick - header <= timeout:
            previous = None
            continue
        if tick - log > timeout:
            kind = "arrival_gap"
        counts[kind] += 1
        if kind != previous:
            runs[kind] += 1
        previous = kind
        if kind not in witnesses:
            witnesses[kind] = TimingWitness(
                offset_ns=str(tick - start),
                age_ns=str(tick - header),
                since_arrival_ns=str(tick - log),
                age_at_arrival_ns=str(log - header),
            )
    if (
        sum(counts.values()) != result.stale_ticks
        or counts["arrival_gap"] != result.arrival_gap_ticks
    ):
        raise InputError("comparison_failed", "Timing groups differ from the approved result")
    return tuple(
        TimingGroup(pattern=k, ticks=counts[k], runs=runs[k], first=w) for k, w in witnesses.items()
    )


def patterns(job: Experiment, data: TimingInput) -> TimingPatterns:
    if job.status != "completed" or not job.result:
        raise InputError("missing_result", "A completed experiment is required")
    if job.plan.timing_sha256 != fingerprint(data):
        raise InputError("unrelated_experiment", "Input differs from the approved plan")
    return TimingPatterns(
        plan_sha256=job.plan_sha256,
        tick_ms=data.tick_ms,
        timeout_ns=data.timeout_ns,
        ticks=data.ticks,
        stale_ticks=job.result.stale_ticks,
        groups=group_stale(data, job.result),
    )
