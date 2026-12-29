"""Recorded command comparisons. A matching header is not a message identity."""

from typing import Literal

from pydantic import Field

from nav2_triage.domain.control_chain import Boundary, Role
from nav2_triage.domain.evidence import Digest, RunId, SignedNs
from nav2_triage.domain.incident import Contract, Nanoseconds

Trigger = Literal[
    "unknown",
    "changed",
    "repeated",
    "header_regression",
    "log_conflict",
    "log_regression",
    "publish_regression",
]
Outcome = Literal[
    "input_repeat",
    "downstream_repeat",
    "single_input",
    "different_stamp",
    "clock_blocked",
    "missing_stage",
    "missing_header",
    "unverified_header_clock",
    "insufficient_history",
    "ambiguous_order",
    "multiple_inputs",
    "sample_gap",
    "invalid_motion",
    "future_header",
]


class CommandFrame(Contract):
    evidence_id: Digest
    ordinal: int = Field(ge=0)
    log_ns: Nanoseconds
    header_ns: SignedNs | None


class StagePair(Contract):
    role: Role
    first: CommandFrame
    second: CommandFrame | None
    motion_changed: bool | None


class StampPath(Contract):
    signal: Role
    trigger: Trigger
    outcome: Outcome
    checked_role: Role
    divergence: Boundary | None
    count: int = Field(ge=1)
    stages: tuple[StagePair, ...] = Field(min_length=1, max_length=4)


class StampTrace(Contract):
    schema_version: Literal["stamp-trace/v1"] = "stamp-trace/v1"
    scope: Literal["recorded_order_only"] = "recorded_order_only"
    run_id: RunId
    input_sha256: Digest
    comparable: bool
    blockers: tuple[str, ...]
    max_gap_ns: Nanoseconds
    command_roles: tuple[Role, ...]
    paths: tuple[StampPath, ...]
