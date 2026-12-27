"""Cross-check measured rigid-body motion against recorded monitor output, in SI units."""

from math import isclose
from typing import Annotated, Literal

from pydantic import Field

from nav2_triage.application.experiments.simulation import (
    Channels,
    SimulationPlan,
    SimulationReview,
)
from nav2_triage.application.experiments.suite import Status
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest

Finite = Annotated[float, Field(allow_inf_nan=False)]


class AdapterRecord(Contract):
    revision: Literal["before", "after"]
    source_sha256: Digest
    stimulus_sha256: Digest


class MotionTrace(Contract):
    adapter: AdapterRecord | None = Field(default=None, exclude_if=lambda v: v is None)
    topics: Channels
    params: dict[str, object]
    states: tuple[tuple[int, int, str], ...] = Field(max_length=64)
    x_m: tuple[Finite, Finite, Finite]
    velocity_m_s: tuple[Finite, Finite]
    probe_ns: tuple[int, int]
    finish_ns: int


class BenchReceipt(Contract):
    schema_version: Literal["jazzy-bench/v1"] = "jazzy-bench/v1"
    scope: Literal["scan_injection_rigid_body"] = "scan_injection_rigid_body"
    review_sha256: Digest
    motion_sha256: tuple[Digest, ...]
    displacement_mm: tuple[Finite, ...]
    status: Status


def check_motion(
    schedule: SimulationPlan, report: SimulationReview, traces: tuple[MotionTrace, ...]
) -> BenchReceipt:
    if (
        report.origin != "external_simulation"
        or report.plan_sha256 != fingerprint(schedule)
        or len(schedule.trials) != len(report.observations)
        or len(traces) != len(schedule.trials)
    ):
        raise InputError("bench_mismatch", "Expected all external trials for this plan")
    displacements: list[float] = []
    for trial, row, trace in zip(schedule.trials, report.observations, traces, strict=True):
        step = trial.timing.tick_ms * 1_000_000
        if (
            trial.case != row.case
            or trial.arm != row.arm
            or trial.expected != row.expected
            or trace.probe_ns != tuple(map(int, trial.probes_ns))
            or trace.finish_ns != trace.probe_ns[1] + step
            or trace.params.get("source_timeout") != int(trial.timing.timeout_ns) / 1e9
            or trace.params.get("use_sim_time") is not True
            or (row.status == "passed" and len(row.probes) != 2)
        ):
            raise InputError("bench_mismatch", "Trial settings or probes differ from the plan")
        for i, velocity in enumerate(trace.velocity_m_s):
            if not isclose(trace.x_m[i + 1] - trace.x_m[i], velocity * step / 1e9, abs_tol=1e-7):
                raise InputError(
                    "motion_mismatch", "Gazebo travel inconsistent with applied velocity"
                )
            if i < len(row.probes):
                p = row.probes[i]
                last_state = next(
                    (state for state in reversed(trace.states) if state[0] <= trace.probe_ns[i]),
                    None,
                )
                if (
                    not last_state
                    or last_state[1:] != (p.monitor.action_type, p.monitor.polygon_name)
                    or int(p.tick_ns) != trace.probe_ns[i]
                    or p.output.linear_x_m_s != velocity
                    or p.output.linear_y_m_s != 0
                    or p.output.angular_z_rad_s != 0
                ):
                    raise InputError("motion_mismatch", "MCAP output differs from rigid-body input")
        displacements.append((trace.x_m[-1] - trace.x_m[0]) * 1000)
    return BenchReceipt(
        review_sha256=fingerprint(report),
        motion_sha256=tuple(map(fingerprint, traces)),
        displacement_mm=tuple(displacements),
        status=report.status,
    )
