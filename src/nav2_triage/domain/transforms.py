"""Time-indexed rigid transforms. Every stored pose maps child coordinates to parent."""

import math
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.incident import Frame, Nanoseconds

Scalar = Annotated[float, Field(allow_inf_nan=False)]
Vector = tuple[Scalar, Scalar, Scalar]
Quaternion = tuple[Scalar, Scalar, Scalar, Scalar]


class Pose(Contract):
    translation: Vector
    rotation_xyzw: Quaternion

    @model_validator(mode="after")
    def finite_rotation(self) -> Self:
        if abs(math.hypot(*self.rotation_xyzw) - 1) > 1e-4:
            raise ValueError("Not a unit quaternion")
        return self


class StampedPose(Contract):
    parent: Frame
    child: Frame
    stamp_ns: Nanoseconds
    pose: Pose

    @model_validator(mode="after")
    def check_edge(self) -> Self:
        if (
            self.parent == self.child
            or int(self.stamp_ns) >= 2**63
            or max(map(abs, self.pose.translation)) > 1e12
        ):
            raise ValueError("Invalid transform")
        return self


class TransformRef(Contract):
    evidence_id: Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
    index: int = Field(ge=0, lt=128)


EdgeStatus = Literal[
    "static", "exact", "interpolated", "past_extrapolation", "future_extrapolation", "sampling_gap"
]
LookupStatus = Literal[
    "available",
    "past_extrapolation",
    "future_extrapolation",
    "sampling_gap",
    "disconnected",
    "conflicting_tree",
    "cycle",
    "depth_limit",
    "no_common_time",
    "invalid_data",
    "missing_context",
    "unverified_clock",
    "invalid_query",
    "missing_tf",
]


class TransformStep(Contract):
    parent: Frame
    child: Frame
    inverse: bool
    status: EdgeStatus
    earliest_ns: Nanoseconds | None = None
    latest_ns: Nanoseconds | None = None
    gap_ns: Nanoseconds | None = None
    refs: tuple[TransformRef, ...]


class TransformLeg(Contract):
    source: Frame
    target: Frame
    time_ns: Nanoseconds | None
    status: LookupStatus
    steps: tuple[TransformStep, ...]
    frontier: tuple[Frame, ...] = ()
    conflicts: tuple[TransformRef, ...] = ()
    pose: Pose | None = None


class TransformReview(Contract):
    nearby_log_id: str | None = None
    schema_version: Literal["transform-review/v1"] = "transform-review/v1"
    status: LookupStatus
    mode: Literal["fixed_frame", "latest_common", "unknown"]
    cutoff_ns: Nanoseconds | None
    tolerance_ns: Nanoseconds | None
    legs: tuple[TransformLeg, ...]
    pose: Pose | None
    evidence_ids: tuple[str, ...]
