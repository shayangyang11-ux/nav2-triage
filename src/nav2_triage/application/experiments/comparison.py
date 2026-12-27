"""Bounded, read-only counterfactual over one approved timing receipt."""

from collections.abc import Iterable
from typing import Literal

from pydantic import Field

from nav2_triage.application.experiments.contracts import (
    MAX_SCANS,
    MAX_TICKS,
    Experiment,
    TimingInput,
    TimingResult,
)
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest

Finding = Literal[
    "not_reproduced",
    "no_repeat",
    "short_window",
    "clock_regression",
    "unchanged",
    "partial",
    "cleared",
]


class TimingComparison(Contract):
    schema_version: Literal["repeat-control/v1"] = "repeat-control/v1"
    scope: Literal["timing_model_only"] = "timing_model_only"
    plan_sha256: Digest
    candidate_sha256: Digest
    repeated_scans: int = Field(ge=0, le=MAX_SCANS)
    baseline: TimingResult
    candidate: TimingResult
    normal: TimingResult
    blackout: TimingResult
    removed_ticks: int = Field(ge=0, le=MAX_TICKS)
    finding: Finding


def advance_repeats(data: TimingInput) -> tuple[TimingInput, int, bool]:
    # Compare raw consecutive stamps, never a previously synthesized stamp.
    # Keep the first observed transport lag of each run, including pre-window history.
    previous = anchor = previous_candidate = changed = 0
    regression = False
    scans: list[tuple[str, str]] = []
    for arrival, header in data.scans:
        log, stamp = int(arrival), int(header)
        if stamp == previous:
            changed += 1
        else:
            anchor = log - stamp
        candidate = log - anchor
        regression |= candidate < previous_candidate or stamp < previous
        scans.append((arrival, str(candidate)))
        previous, previous_candidate = stamp, candidate
    # Derived pairs never leave this bounded calculation. Only raw submissions have a wire cap.
    return data.model_copy(update={"scans": tuple(scans)}), changed, regression


def _evaluate(data: TimingInput, samples: Iterable[tuple[int, int]]) -> TimingResult:
    """Use the same strict predicate for recorded, transformed and synthetic timelines."""
    times = range(int(data.window.start_ns), int(data.window.end_ns), data.tick_ms * 1_000_000)
    observations = iter(samples)
    log, header = next(observations)
    pending = next(observations, None)
    timeout = int(data.timeout_ns)
    first = None
    peak = stale = gaps = 0
    for tick in times:
        while pending is not None and pending[0] <= tick:
            log, header = pending
            pending = next(observations, None)
        age = tick - header
        peak = max(peak, age)
        if age > timeout:
            first = first or str(tick)
            stale += 1
            gaps += int(tick - log > timeout)
    return TimingResult(
        scope="timing_model_only",
        ticks=len(times),
        stale_ticks=stale,
        arrival_gap_ticks=gaps,
        recent_arrival_stale_ticks=stale - gaps,
        first_stale_ns=first,
        max_age_ns=str(peak),
    )


def _replay(data: TimingInput) -> TimingResult:
    return _evaluate(data, ((int(log), int(stamp)) for log, stamp in data.scans))


def _finding(before: int, after: int, repeats: int, protected: int, regression: bool) -> Finding:
    if not before:
        return "not_reproduced"
    if not repeats:
        return "no_repeat"
    if regression:
        return "clock_regression"
    if not protected:
        return "short_window"
    if after == before:
        return "unchanged"
    return "partial" if after else "cleared"


def compare(job: Experiment, data: TimingInput) -> TimingComparison:
    """Derive a versioned comparison without dispatching a job or editing the ledger."""
    if job.status != "completed" or not job.result:
        raise InputError("missing_result", "A completed experiment is required")
    if job.plan.timing_sha256 != fingerprint(data) or not job.result.matches(data):
        raise InputError("unrelated_experiment", "Input differs from the verified experiment")
    candidate, repeats, regression = advance_repeats(data)
    start = int(data.window.start_ns)
    grid = range(start, int(data.window.end_ns), data.tick_ms * 1_000_000)
    baseline = _replay(data)
    adjusted = _replay(candidate)
    normal = _evaluate(data, ((t, t) for t in grid))
    blackout = _evaluate(data, [(start, start)])
    expected = max(0, len(grid) - 1 - int(data.timeout_ns) // grid.step)
    if (
        baseline != job.result
        or not adjusted.matches(candidate)
        or adjusted.arrival_gap_ticks != baseline.arrival_gap_ticks
        or adjusted.stale_ticks > baseline.stale_ticks
        or normal.stale_ticks
        or blackout.stale_ticks != expected
        or blackout.arrival_gap_ticks != expected
    ):
        raise InputError("comparison_failed", "Timing replay or controls failed verification")
    return TimingComparison(
        plan_sha256=job.plan_sha256,
        candidate_sha256=fingerprint(candidate),
        repeated_scans=repeats,
        baseline=baseline,
        candidate=adjusted,
        normal=normal,
        blackout=blackout,
        removed_ticks=baseline.stale_ticks - adjusted.stale_ticks,
        finding=_finding(baseline.stale_ticks, adjusted.stale_ticks, repeats, expected, regression),
    )
