"""A recorded command and feedback pair, without asserted controller topology."""

from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, Velocity
from nav2_triage.domain.incident import Nanoseconds
from nav2_triage.domain.stamp_integrity import StampFinding
from nav2_triage.domain.verdict import Rules


class Track(Contract):
    topic: str
    message_type: str
    count: int
    cdr: bool


@dataclass(frozen=True, slots=True)
class Point:
    row: int
    ns: int
    velocity: Velocity
    header_ns: int | None = None


@dataclass(frozen=True, slots=True)
class Recording:
    sha256: str
    tracks: tuple[Track, ...]
    commands: tuple[Point, ...]
    odometry: tuple[Point, ...]


class SampleRef(Contract):
    row: int
    delta_ns: int
    velocity: Velocity


Outcome = Literal[
    "both_transition",
    "straddles_reference",
    "after_reference",
    "brief_zero",
    "command_gap",
    "insufficient_tail",
    "feedback_gap",
    "already_quiet",
    "still_moving",
    "mixed_feedback",
]


class Transition(Contract):
    command_ns: Nanoseconds
    command_rows: tuple[int, int, int]  # previous, first quiet, last quiet
    command_span_ns: Nanoseconds
    feedback_rows: tuple[int, int] | None
    feedback_bracket: tuple[SampleRef, SampleRef] | None
    outcome: Outcome


class MotionReview(Contract):
    stamp_findings: tuple[StampFinding, ...] = Field(default=(), exclude_if=lambda v: not v)
    schema_version: Literal["motion-review/v1"] = "motion-review/v1"
    scope: Literal["recorded_pair_only"] = "recorded_pair_only"
    basis: Literal["recorder_time"] = "recorder_time"
    recording_sha256: Digest
    status: Literal["inventory", "missing_tracks", "reviewed"]
    tracks: tuple[Track, ...]
    command_topic: str | None
    odom_topic: str | None
    rules: Rules
    limitations: tuple[str, ...]
    events: tuple[Transition, ...]
