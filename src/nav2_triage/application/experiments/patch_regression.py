"""Bind approved patch identity to two bounded, six-arm lockstep comparisons."""

from hashlib import sha256
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.bench import BenchReceipt
from nav2_triage.application.experiments.comparison import advance_repeats
from nav2_triage.application.experiments.contracts import TimingInput
from nav2_triage.application.experiments.repair import adapter_inputs
from nav2_triage.application.experiments.simulation import BenchArm, Response, SimulationPlan, Trial
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Commit, ProjectReader
from nav2_triage.application.repair_patch import (
    Candidate,
    PatchStatus,
    check_location,
    prepare_patch,
)
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import Window

_MS = 1_000_000


class Approval(Contract):
    review_id: Digest
    decision_sha256: Digest
    commit: Commit
    monitor_id: Digest
    scan_id: Digest


class PatchTrial(Contract):
    schema_version: Literal["patch-trial/v1"] = "patch-trial/v1"
    profile: Literal["laser_scan_first_frame_v1"] = "laser_scan_first_frame_v1"
    mode: Literal["fixture_only", "approved_patch"]
    approval: Approval | None
    before_sha256: Digest
    after_sha256: Digest
    timeout_ns: int = Field(ge=100 * _MS, le=4000 * _MS)
    age_ns: int = Field(gt=0, le=6000 * _MS)
    # Arrival offsets from the event. No clock rounding is allowed.
    arrivals_ns: tuple[int, ...] = Field(min_length=3, max_length=4)

    @model_validator(mode="after")
    def check_profile(self) -> Self:
        offsets = self.arrivals_ns
        if (
            (self.mode == "approved_patch") != bool(self.approval)
            or self.before_sha256 == self.after_sha256
            or tuple(sorted(set(offsets))) != offsets
            or any(t >= 0 or t % _MS for t in offsets)
            or self.timeout_ns % _MS
            or self.age_ns <= self.timeout_ns
            or self.age_ns + offsets[0] < 0
            or self.age_ns + offsets[0] - offsets[-1] + 10 * _MS >= self.timeout_ns
        ):
            raise ValueError(
                "Expected distinct aligned arrivals and two unambiguous recovery probes"
            )
        return self


class PatchRegression(Contract):
    schema_version: Literal["patch-regression/v1"] = "patch-regression/v1"
    scope: Literal["isolated_scan_bridge_only"] = "isolated_scan_bridge_only"
    trial: PatchTrial
    plan_sha256: Digest
    paired_stimuli: tuple[Digest, Digest]
    receipt: BenchReceipt

    @model_validator(mode="after")
    def check_binding(self) -> Self:
        schedule = build_schedule(self.trial)
        inputs = adapter_inputs(schedule)
        if (
            self.plan_sha256 != fingerprint(schedule)
            or self.paired_stimuli != tuple(fingerprint(inputs[i].stimulus) for i in (0, 6))
            or any(inputs[i].stimulus != inputs[i + 1].stimulus for i in (0, 6))
            or len(self.receipt.motion_sha256) != 12
            or len(self.receipt.displacement_mm) != 12
        ):
            raise ValueError("Regression does not match both complete comparisons")
        return self


def approved_trial(
    bundle: Candidate,
    status: PatchStatus,
    repository: Path,
    workspace: Path,
    reader: ProjectReader,
    expected: str,
) -> PatchTrial:
    check_location(workspace, repository)
    if (
        status.review_id != expected
        or status.preview != bundle.preview
        or len(status.history) != 1
        or status.history[0].decision != "approve"
        or status.active_file != "decision/active.py"
    ):
        raise InputError(
            "patch_not_approved", "Expected the current approved candidate and its review ID"
        )
    plan = status.preview.plan
    check = plan.advice.event_check
    target = plan.target
    if not check or not target or prepare_patch(plan, repository, reader) != bundle:
        raise InputError("patch_drift", "Cannot regenerate the exact approved change")
    try:
        return PatchTrial(
            mode="approved_patch",
            approval=Approval(
                review_id=expected,
                decision_sha256=fingerprint(status.history[0]),
                commit=plan.launch.inputs.commit,
                monitor_id=target.monitor_id,
                scan_id=target.scan_id,
            ),
            before_sha256=sha256(bundle.baseline).hexdigest(),
            after_sha256=sha256(bundle.candidate).hexdigest(),
            timeout_ns=int(check.timeout_ns),
            age_ns=int(check.age_ns),
            arrivals_ns=tuple(int(f.arrival_ns) - int(check.event_ns) for f in check.frames[1:]),
        )
    except ValueError as exc:
        raise InputError(
            "patch_timing", "Event outside the bounded millisecond bridge profile"
        ) from exc


def _group(
    name: str, timeout: int, age: int, offsets: tuple[int, ...], tick: Literal[10, 20]
) -> tuple[Trial, ...]:
    step = tick * _MS
    t = max(age, timeout) + 1000 * _MS
    t = ((t + _MS - 1) // _MS) * _MS
    probes = (str(t), str(t + step))

    def timing(scans: tuple[tuple[str, str], ...]) -> TimingInput:
        return TimingInput(
            window=Window(start_ns=scans[0][0], end_ns=str(t + 2 * step + 1)),
            timeout_ns=str(timeout),
            scans=scans,
            tick_ms=tick,
        )

    original = timing(tuple((str(t + offset), str(t - age)) for offset in offsets))
    candidate, _, _ = advance_repeats(original)
    start = t - timeout - 2 * step
    normal = timing(tuple((str(s), str(s)) for s in range(start, t + 1, step)))
    blackout = timing(normal.scans[:1])
    arms: tuple[tuple[BenchArm, TimingInput, Response], ...] = (
        ("original", original, "invalid_source_stop"),
        ("candidate", candidate, "forward"),
        ("normal", normal, "forward"),
        ("blackout", blackout, "invalid_source_stop"),
        ("delayed", original, "invalid_source_stop"),
        ("obstacle", normal, "obstacle_stop"),
    )
    return tuple(
        Trial(case=name, arm=arm, timing=data, probes_ns=probes, expected=expected)
        for arm, data, expected in arms
    )


def build_schedule(trial: PatchTrial) -> SimulationPlan:
    timeout = trial.timeout_ns
    anchor = _group("event-anchors", timeout, trial.age_ns, trial.arrivals_ns, 10)
    # A second, distinct cadence near the expiration boundary with a 5 ms transport lag.
    stress = _group(
        "boundary-jitter",
        timeout,
        timeout + 35 * _MS,
        (-timeout - 30 * _MS, -67 * _MS, -12 * _MS),
        20,
    )
    return SimulationPlan(suite_sha256=fingerprint(trial), trials=anchor + stress)
