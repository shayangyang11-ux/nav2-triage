"""Data-only handoff to an external simulation bench. No commands or executable inputs."""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.contracts import TimingInput
from nav2_triage.application.experiments.suite import Name, Status, TimingSuite, Version
from nav2_triage.application.experiments.timelines import Arm, timelines
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, Monitor, Velocity
from nav2_triage.domain.incident import Nanoseconds, Topic

Origin = Literal["synthetic", "external_simulation"]
BenchArm = Arm | Literal["delayed", "obstacle"]
Response = Literal["invalid_source_stop", "forward", "obstacle_stop"]
Offset = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,18})$")]


class Trial(Contract):
    case: Name
    arm: BenchArm
    timing: TimingInput
    probes_ns: tuple[Nanoseconds, Nanoseconds]
    expected: Response


class SimulationPlan(Contract):
    schema_version: Literal["scan-bench/v1"] = "scan-bench/v1"
    suite_sha256: Digest
    trials: tuple[Trial, ...] = Field(min_length=8, max_length=32)

    def digest(self) -> str:
        return fingerprint(self)


class Channels(Contract):
    observation: Topic
    upstream: Topic
    output: Topic
    monitor: Topic

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.model_dump().values())) != 4:
            raise ValueError("Expected four distinct ROS topics")
        return self


class Capture(Contract):
    case: Name
    arm: BenchArm
    recording: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,96}\.mcap$")]
    recording_sha256: Digest
    shift_ns: Offset
    timeout_ns: Nanoseconds


class CaptureIndex(Contract):
    schema_version: Literal["scan-captures/v1"]
    plan_sha256: Digest
    origin: Origin
    clock: Literal["simulation"]
    simulator: Version
    nav2: Version
    environment_sha256: Digest
    topics: Channels
    captures: tuple[Capture, ...] = Field(min_length=8, max_length=32)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({c.recording_sha256 for c in self.captures}) != len(self.captures):
            raise ValueError("Each arm needs its own recording")
        return self


class Probe(Contract):
    tick_ns: Nanoseconds
    scan_ordinal: int = Field(ge=0)
    age_ns: Nanoseconds
    request_ordinal: int = Field(ge=0)
    output_ordinal: int = Field(ge=0)
    output: Velocity
    monitor_ordinal: int = Field(ge=0)
    monitor: Monitor


class Observation(Contract):
    case: Name
    arm: BenchArm
    expected: Response
    recording_sha256: Digest
    status: Status
    reason: Name
    command: Velocity | None
    probes: tuple[Probe, ...] = Field(max_length=2)


class SimulationReview(Contract):
    schema_version: Literal["scan-review/v1"] = "scan-review/v1"
    scope: Literal["recording_only"] = "recording_only"
    origin: Origin
    plan_sha256: Digest
    index_sha256: Digest
    simulator: Version
    nav2: Version
    environment_sha256: Digest
    status: Status
    observations: tuple[Observation, ...] = Field(min_length=8, max_length=32)


def plan(suite: TimingSuite) -> SimulationPlan:
    trials: list[Trial] = []
    for case in suite.cases:
        if case.goal != "recover":
            continue
        data = case.timing
        step = data.tick_ms * 1_000_000
        t = int(data.window.start_ns) + (data.ticks - 3) * step
        if data.ticks < 3:
            raise InputError("probe_window", "Expected three terminal grid points")
        for arm, sample in timelines(data).items():
            stop = arm in ("original", "blackout")
            for tick in (t, t + step):
                latest = next((a, h) for a, h in reversed(sample.scans) if int(a) <= tick)
                stale = tick - int(latest[1]) > int(data.timeout_ns)
                gap = tick - int(latest[0]) > int(data.timeout_ns)
                if stale != stop or gap != (arm == "blackout"):
                    raise InputError(
                        "probe_window", "Terminal probes must separate recovery and blackout"
                    )
            trials.append(
                Trial(
                    case=case.name,
                    arm=arm,
                    timing=sample,
                    probes_ns=(str(t), str(t + step)),
                    expected="invalid_source_stop" if stop else "forward",
                )
            )
    return SimulationPlan(suite_sha256=fingerprint(suite), trials=tuple(trials))
