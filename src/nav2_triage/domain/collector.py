"""Data-only collection requests, site-owned limits and fixed MCAP assignments."""

import hashlib
import json
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import Role
from nav2_triage.domain.device import DeviceId, Identifier
from nav2_triage.domain.drivers import DomainId, RosMessage
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.incident import Count, Nanoseconds
from nav2_triage.domain.inventory import GraphTopic

Seconds = Annotated[int, Field(ge=1, le=86_400)]
ByteLimit = Annotated[int, Field(ge=1, le=2**63 - 1)]


class Channel(Contract):
    role: Role
    topic: GraphTopic
    message_type: RosMessage


Channels = Annotated[tuple[Channel, ...], Field(min_length=1, max_length=len(Role))]


def _distinct(channels: Channels) -> None:
    if len({item.role for item in channels}) != len(channels):
        raise ValueError("Repeated channel role")
    if len({item.topic for item in channels}) != len(channels):
        raise ValueError("Repeated topic")


class CollectorPolicy(Contract):
    schema_version: Literal["collector-policy/v1"]
    policy_id: DeviceId
    device_id: DeviceId
    domain_id: DomainId
    distributions: Annotated[tuple[Identifier, ...], Field(min_length=1, max_length=16)]
    max_snapshot_age_s: Seconds
    max_duration_s: Seconds
    max_bytes: ByteLimit
    allow: Channels

    @model_validator(mode="after")
    def distinct(self) -> Self:
        _distinct(self.allow)
        if len(set(self.distributions)) != len(self.distributions):
            raise ValueError("Repeated ROS distribution")
        return self


class CollectorRequest(Contract):
    schema_version: Literal["collector-request/v1"]
    task_id: DeviceId
    device_id: DeviceId
    duration_s: Seconds
    max_bytes: ByteLimit
    roles: Annotated[tuple[Role, ...], Field(min_length=1, max_length=len(Role))]

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.roles)) != len(self.roles):
            raise ValueError("Repeated requested role")
        return self


class FollowUp(Contract):
    run_id: RunId
    plan_sha256: Digest
    include_startup: bool


class CollectorTask(Contract):
    schema_version: Literal["collector-task/v1"]
    operation: Literal["subscribe_only"]
    storage: Literal["mcap"]
    task_id: DeviceId
    device_id: DeviceId
    domain_id: DomainId
    policy_sha256: Digest
    target_sha256: Digest
    duration_s: Seconds
    max_bytes: ByteLimit
    channels: Channels
    expected_publishers: dict[Role, GraphTopic]
    follow_up: FollowUp | None

    @model_validator(mode="after")
    def distinct(self) -> Self:
        _distinct(self.channels)
        if self.expected_publishers.keys() - {channel.role for channel in self.channels}:
            raise ValueError("Only selected roles can have publisher expectations")
        return self


class RecordedFile(Contract):
    path: Annotated[str, Field(pattern=r"^bag/[A-Za-z0-9_-]+\.mcap$")]
    bytes: ByteLimit
    sha256: Digest


class WindowProgress(Contract):
    phase: Literal["armed", "triggered"]
    seen: Count
    buffered_messages: Count
    buffered_bytes: Count


class CollectorStatus(Contract):
    schema_version: Literal["collector-status/v1"]
    mode: Literal["ros2", "offline_replay"]
    device_id: DeviceId
    task_id: DeviceId
    task_sha256: Digest
    state: Literal[
        "preparing", "recording", "finalizing", "blocked", "completed", "partial", "failed"
    ]
    reason: str | None
    payload_bytes: Count
    elapsed_ns: Count
    counts: Annotated[dict[GraphTopic, Count], Field(min_length=1, max_length=len(Role))]
    first_log_ns: Nanoseconds | None
    last_log_ns: Nanoseconds | None
    artifact: RecordedFile | None
    ros_distro: Identifier | None = None
    graph_sha256: Digest | None = None
    quality_sha256: Digest | None = None
    window_progress: WindowProgress | None = None

    @model_validator(mode="after")
    def check_artifact(self) -> Self:
        if self.artifact and self.state not in ("completed", "partial"):
            raise ValueError("Unsealed or failed captures cannot advertise an artifact")
        if self.state == "completed" and (not self.artifact or not all(self.counts.values())):
            raise ValueError("Completed captures require every selected topic and a closed file")
        return self


def fingerprint(document: Contract) -> str:
    data = json.dumps(document.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("ascii")).hexdigest()
