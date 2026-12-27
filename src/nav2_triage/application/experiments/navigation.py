"""Data-only navigation proposals and independent evidence gates for the corridor."""

import itertools
from dataclasses import dataclass, field
from math import dist
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.feedback import HypothesisReview
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest

Duration = Annotated[int, Field(ge=1400, le=2400)]
PHASES = ("normal", "freeze", "restore", "blackout", "resume")


def eligible(review: HypothesisReview) -> bool:
    anchor = review.anchor
    return (
        review.assessment == "supported"
        and review.reason == "repeat_cleared"
        and anchor is not None
        and anchor.scan_state == "stale"
        and anchor.previous_scan_id is not None
        and review.adjusted_age_ns is not None
        and int(review.adjusted_age_ns) + int(anchor.alignment_ns)
        < int(review.timeout_ns)
        < int(anchor.observed_age_ns)
    )


class MissionPlan(Contract):
    schema_version: Literal["navigation-plan/v1"] = "navigation-plan/v1"
    scenario: Literal["corridor_diff_drive"] = "corridor_diff_drive"
    approval: Literal["operator_only"] = "operator_only"
    timeout_ms: Literal[400, 500, 700, 800] = 400
    freeze_ms: Duration = 1700
    blackout_ms: Duration = 1800
    basis: HypothesisReview | None = None

    @model_validator(mode="after")
    def supported(self) -> Self:
        if min(self.freeze_ms, self.blackout_ms) < self.timeout_ms + 850:
            raise ValueError("Insufficient time to observe the stop")
        if self.basis and not eligible(self.basis):
            raise ValueError("Unsupported timing hypothesis")
        return self


def propose(review: HypothesisReview) -> MissionPlan | None:
    if not eligible(review):
        return None
    return MissionPlan(basis=review)


class Segment(Contract):
    phase: str
    start_ms: int
    end_ms: int
    raw: int
    delivered: int
    headers: int
    requests: int
    responses: int
    travel_m: float
    reaction_ms: int | None
    issues: tuple[str, ...]


class MissionReceipt(Contract):
    schema_version: Literal["navigation-review/v1"] = "navigation-review/v1"
    scope: Literal["simulation_only"] = "simulation_only"
    status: Literal["passed", "regression"]
    plan_sha256: Digest
    environment_sha256: Digest
    params_sha256: Digest
    recording_sha256: Digest
    segments: tuple[Segment, ...]
    paths: int
    result: int
    goal_error_m: float
    issues: tuple[str, ...]


type XY = tuple[float, float]
type Motion = list[tuple[int, XY]]
type Commands = list[tuple[int, float, float]]
type Scans = list[tuple[int, int, bytes]]


class ParameterOrigin(Contract):
    approved_sha256: Digest
    current_sha256: Digest | None
    generator_line: int | None
    reader_line: int | None
    config_line: int | None
    configured_s: float
    effective_s: float


@dataclass
class Trace:
    events: list[tuple[int, str]] = field(default_factory=list[tuple[int, str]])
    raw: Scans = field(default_factory=list[tuple[int, int, bytes]])
    scan: Scans = field(default_factory=list[tuple[int, int, bytes]])
    upstream: Commands = field(default_factory=list[tuple[int, float, float]])
    output: Commands = field(default_factory=list[tuple[int, float, float]])
    odom: Motion = field(default_factory=list[tuple[int, XY]])
    truth: Motion = field(default_factory=list[tuple[int, XY]])
    states: list[tuple[int, int, str]] = field(default_factory=list[tuple[int, int, str]])
    paths: list[tuple[int, XY]] = field(default_factory=list[tuple[int, XY]])
    origin: ParameterOrigin | None = None


def _covered(times: list[int], start: int, end: int, limit: int = 180) -> bool:
    points = [start, *times, end]
    return len(times) >= 4 and all(0 <= b - a <= limit for a, b in itertools.pairwise(points))


def _segment(trace: Trace, name: str, a: int, b: int, timeout: int) -> Segment:
    fault = name in ("freeze", "blackout")
    raw = [s for s in trace.raw if a <= s[0] < b]
    scan = [s for s in trace.scan if a <= s[0] < b]
    issues: list[str] = []
    if (
        not _covered([t for t, _, _ in raw], a, b, 220)
        or any(not -10 <= t - stamp <= 150 for t, stamp, _ in raw)
        or any(y[1] <= x[1] for x, y in itertools.pairwise(raw))
    ):
        issues.append("raw_scan")
    expected = raw
    if name == "blackout":
        expected = []
    if name == "freeze" and raw:
        expected = [(t, raw[0][1], digest) for t, _, digest in raw]
    if scan != expected:
        issues.append("relay")
    # Monitor states are transition events, not periodic samples.
    states = [(t, v, p) for t, v, p in trace.states if a <= t < b]
    reaction = states[0][0] - a if states else None
    if fault:
        if (
            len(states) != 1
            or states[0][1:] != (1, "invalid source")
            or reaction is None
            or not timeout - 160 <= reaction <= timeout + 300
        ):
            issues.append("stop_event")
        elif (
            not (prior := [stamp for t, stamp, _ in trace.scan if t <= states[0][0]])
            or states[0][0] - prior[-1] < timeout - 20
        ):
            issues.append("stop_age")
    elif name != "normal":
        if len(states) != 1 or states[0][1] != 0 or reaction is None or reaction > 400:
            issues.append("clear_event")
    elif any(v for _, v, _ in states):
        issues.append("unexpected_stop")
    # Ignore the bounded transition interval, but require continuous evidence afterwards.
    start = a + (timeout + 350 if fault else 400)
    requests = [(t, x) for t, x, _ in trace.upstream if start <= t < b]
    responses = [(t, x, peak) for t, x, peak in trace.output if start <= t < b]
    if not _covered([t for t, _ in requests], start, b) or sum(x > 0.04 for _, x in requests) < 4:
        issues.append("no_demand")
    if not _covered([t for t, _, _ in responses], start, b):
        issues.append("output_gap")
    if fault:
        if any(peak > 1e-6 for t, _, peak in trace.output if a + timeout + 300 <= t < b):
            issues.append("unsafe_output")
    elif sum(x > 0.04 for _, x, _ in responses) < 4:
        issues.append("no_drive")
    travel = 0.0
    for channel, track in (("odom", trace.odom), ("truth", trace.truth)):
        samples = [(t, xy) for t, xy in track if start <= t < b]
        if not _covered([t for t, _ in samples], start, b):
            issues.append(channel + "_gap")
            continue
        origin = samples[0][1]
        delta = samples[-1][1][0] - origin[0]
        if channel == "truth":
            travel = delta
        if (fault and max(dist(origin, xy) for _, xy in samples) > 0.015) or (
            not fault and delta < 0.08
        ):
            issues.append(channel + "_motion")
    return Segment(
        phase=name,
        start_ms=a,
        end_ms=b,
        raw=len(raw),
        delivered=len(scan),
        headers=len({stamp for _, stamp, _ in scan}),
        requests=len(requests),
        responses=len(responses),
        travel_m=round(travel, 5),
        reaction_ms=reaction,
        issues=tuple(issues),
    )


def assess(
    plan: MissionPlan,
    trace: Trace,
    *,
    plan_sha256: Digest,
    environment_sha256: Digest,
    params_sha256: Digest,
    recording_sha256: Digest,
) -> MissionReceipt:
    labels = [name for _, name in trace.events]
    if (
        len(labels) != 8
        or labels[:6] != ["goal", *PHASES]
        or labels[-1] != "end"
        or labels[-2] not in ("result:4", "result:5", "result:6")
    ):
        raise ValueError("Incomplete mission events")
    ticks = [t for t, _ in trace.events]
    if any(a >= b for a, b in itertools.pairwise(ticks)):
        raise ValueError("Invalid mission clock")
    for a, b, duration in zip(
        ticks[1:5], ticks[2:6], (1200, plan.freeze_ms, 1500, plan.blackout_ms), strict=True
    ):
        if abs(b - a - duration) > 30:
            raise ValueError("Phase duration differs from plan")
    segments = tuple(
        _segment(trace, name, ticks[i], ticks[i + 1], plan.timeout_ms)
        for i, name in enumerate(PHASES, 1)
    )
    issues: list[str] = []
    if not trace.paths or not any(
        ticks[0] <= t <= ticks[2] and dist(end, (2.0, 0.0)) < 0.1 for t, end in trace.paths
    ):
        issues.append("no_plan")
    if not trace.truth or not trace.odom:
        raise ValueError("Missing motion traces")
    error = dist(trace.truth[-1][1], (2.0, 0.0))
    if error > 0.18 or dist(trace.odom[-1][1], trace.truth[-1][1]) > 0.08:
        issues.append("goal_position")
    result = int(labels[-2][-1])
    if result != 4:
        issues.append("action_failed")
    final_commands = [(t, peak) for t, _, peak in trace.output if ticks[-2] + 400 <= t <= ticks[-1]]
    if (
        not final_commands
        or final_commands[-1][0] < ticks[-1] - 180
        or any(peak > 1e-6 for _, peak in final_commands)
    ):
        issues.append("final_command")
    rest = [(t, xy) for t, xy in trace.truth if ticks[-2] + 400 <= t <= ticks[-1]]
    if (
        ticks[-1] - ticks[-2] < 750
        or not _covered([t for t, _ in rest], ticks[-2] + 400, ticks[-1])
        or any(dist(xy, rest[0][1]) > 0.015 for _, xy in rest)
    ):
        issues.append("not_settled")
    return MissionReceipt(
        status="regression" if issues or any(s.issues for s in segments) else "passed",
        plan_sha256=plan_sha256,
        environment_sha256=environment_sha256,
        params_sha256=params_sha256,
        recording_sha256=recording_sha256,
        segments=segments,
        paths=len(trace.paths),
        result=result,
        goal_error_m=round(error, 5),
        issues=tuple(issues),
    )
