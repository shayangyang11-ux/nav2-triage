"""Immutable handoff shared by the report and the review history."""

from typing import Literal

from pydantic import Field

from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.incident import Contract, Nanoseconds, Role, Topic, Window

Purpose = Literal[
    "clock_alignment",
    "motion_coverage",
    "goal_status",
    "monitor_context",
    "deployment_snapshot",
    "source_attribution",
    "scan_delivery",
    "scan_timing",
    "tf_query",
    "tf_connectivity",
    "tf_timing",
    "tf_buffer",
    "tf_context",
    "tf_clock",
    "tf_integrity",
]


class Stream(Contract):
    role: Role | Literal["source"]
    topic: Topic | None
    origin: Literal["manifest", "parameters", "suggested", "unmapped"]


class CapturePlan(Contract):
    schema_version: Literal["capture-plan/v1"] = "capture-plan/v1"
    incident_id: str
    run_id: RunId
    input_sha256: Digest
    recording_sha256: Digest
    reason: str
    purpose: Purpose
    instruction: str
    window: Window
    anchor_ns: Nanoseconds | None
    include_startup: bool
    streams: tuple[Stream, ...] = Field(min_length=1, max_length=48)
    evidence_ids: tuple[Digest, ...] = Field(max_length=96)
