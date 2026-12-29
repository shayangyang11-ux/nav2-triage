"""Portable observations, provenance and preflight results. No MCAP objects cross this boundary."""

import hashlib
import json
from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.incident import (
    ClockSpec,
    Contract,
    Count,
    Deployment,
    Inspection,
    Nanoseconds,
    Role,
    Window,
    active_roles,
)
from nav2_triage.domain.parameters import ParameterSnapshot
from nav2_triage.domain.stamp_integrity import StampFinding
from nav2_triage.domain.transforms import StampedPose

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
RunId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
SignedNs = Annotated[str, Field(pattern=r"^-?(0|[1-9][0-9]{0,19})$")]
Finite = Annotated[float, Field(allow_inf_nan=False)]
MappingStatus = Literal["resolved", "unmapped", "absent", "ambiguous", "shared_topic", "wrong_type"]


class Velocity(Contract):
    linear_x_m_s: Finite
    linear_y_m_s: Finite
    angular_z_rad_s: Finite


class SteeringCommand(Contract):
    speed_m_s: Finite
    steering_angle_rad: Finite


class Goal(Contract):
    goal_id: Annotated[str, Field(pattern="^[0-9a-f]{32}$")]
    status: Annotated[int, Field(ge=0, le=6)]


class Monitor(Contract):
    action_type: Annotated[int, Field(ge=0, le=4)]
    polygon_name: Annotated[str, Field(max_length=128)]


class ScanSummary(Contract):
    ray_count: Count
    valid_count: Count
    nearest_m: Finite | None


class Sample(Contract):
    transforms: tuple[StampedPose, ...] | None = Field(
        default=None, max_length=128, exclude_if=lambda v: v is None
    )
    channel_id: Count
    ordinal: Count
    sequence: Count
    log_ns: Nanoseconds
    publish_ns: Nanoseconds
    header_ns: SignedNs | None
    payload_sha256: Digest
    velocity: Velocity | None
    drive: SteeringCommand | None = Field(default=None, exclude_if=lambda v: v is None)
    quality_flags: tuple[str, ...]
    goals: tuple[Goal, ...] | None = None
    monitor: Monitor | None = None
    scan: ScanSummary | None = None
    scan_frame_matches: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    tf_log_match: bool | None = Field(default=None, exclude_if=lambda v: v is None)


@dataclass(frozen=True, slots=True)
class WindowScan:
    inspection: Inspection
    samples: tuple[Sample, ...]
    log_regressions: frozenset[int]


class Binding(Contract):
    role: Role
    topic: str | None
    status: MappingStatus
    candidates: tuple[int, ...]
    channel_id: int | None
    clock: ClockSpec
    history_count: Count
    event_count: Count


class Cadence(Contract):
    role: Role
    duplicate_log_count: Count
    largest_event_gap_ns: Nanoseconds | None
    last_to_window_end_ns: Nanoseconds | None


class ClockCheck(Contract):
    stamp_findings: tuple[StampFinding, ...] = Field(default=(), exclude_if=lambda v: not v)
    basis: Literal["log_time"] = "log_time"
    comparable: bool
    blockers: tuple[str, ...]
    roles: tuple[Role, ...]
    cadence: tuple[Cadence, ...]


def observation_id(
    run_id: str, fingerprint: str, role: str, channel_id: int, ordinal: int, payload_sha256: str
) -> str:
    """Bind the physical locator and payload to this immutable input and run."""
    key = (
        f"mcap_observation/v1:{run_id}:{fingerprint}:{role}:{channel_id}:{ordinal}:{payload_sha256}"
    )
    return hashlib.sha256(key.encode()).hexdigest()


class Evidence(Contract):
    schema_version: Literal["1"] = "1"
    algorithm: Literal["mcap_observation/v1"] = "mcap_observation/v1"
    evidence_id: Digest
    run_id: RunId
    incident_id: str
    input_sha256: Digest
    recording_sha256: Digest
    role: Role
    topic: str
    message_type: str | None
    clock: ClockSpec
    phase: Literal["history", "event"]
    sample: Sample
    log_minus_publish_ns: SignedNs | None
    log_minus_header_ns: SignedNs | None


def bind_parameters(base: str, parameters: ParameterSnapshot) -> str:
    # Commit both the exact file digest and the versioned interpretation used by tools.
    encoded = json.dumps(
        ["parameters/v1", base, parameters.model_dump(mode="json")],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


class Preflight(Contract):
    base_input_sha256: Digest | None = Field(default=None, exclude_if=lambda v: v is None)
    parameters: ParameterSnapshot | None = Field(default=None, exclude_if=lambda v: v is None)
    schema_version: Literal["1"] = "1"
    status: Literal["ok", "partial", "no_data"]
    incident_id: str
    run_id: RunId
    input_sha256: Digest
    recording_sha256: Digest
    window: Window
    history_start_ns: Nanoseconds
    bindings: tuple[Binding, ...]
    clock: ClockCheck
    warnings: tuple[str, ...]
    evidence: tuple[Evidence, ...]
    deployment: Deployment | None = None

    @model_validator(mode="after")
    def verify_chain(self) -> Self:
        expected = self.deployment.parameter_binding if self.deployment else None
        if expected != (self.parameters.binding if self.parameters else None):
            raise ValueError("Parameter snapshot does not match deployment binding")
        if self.parameters:
            if not self.base_input_sha256 or self.input_sha256 != bind_parameters(
                self.base_input_sha256, self.parameters
            ):
                raise ValueError("Parameter snapshot fingerprint mismatch")
        elif self.base_input_sha256:
            raise ValueError("Unexpected unbound input fingerprint")
        roles = active_roles(self.deployment)
        if tuple(b.role for b in self.bindings) != roles or any(
            e.role not in roles for e in self.evidence
        ):
            raise ValueError("Evidence roles do not match the deployed control chain")
        return self
