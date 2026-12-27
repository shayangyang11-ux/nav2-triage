"""Portable parameter evidence. No YAML nodes, arbitrary values or file paths."""

from typing import Annotated, Literal

from pydantic import Field

from nav2_triage.domain.contracts import Contract

NodeName = Annotated[str, Field(pattern=r"^(/[A-Za-z_][A-Za-z0-9_]*)+$", max_length=256)]
Name = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", max_length=96)]
Duration = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,18})$")]


class ParameterBinding(Contract):
    schema_version: Literal["nav2-jazzy/v1"]
    node: NodeName


class SourceSettings(Contract):
    name: Name
    kind: Literal["scan", "pointcloud", "range", "polygon"]
    enabled: bool
    topic: NodeName
    timeout_ns: Duration
    timeout_origin: Literal["source", "node", "jazzy_default"]


class ZoneSettings(Contract):
    name: Name
    kind: Literal["polygon", "circle", "velocity_polygon"]
    enabled: bool
    action: Literal["stop", "slowdown", "approach", "limit", "none"]


class MonitorSettings(Contract):
    base_shift_correction: bool | None = Field(default=None, exclude_if=lambda v: v is None)
    odom_frame: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,127}$")] | None = (
        Field(default=None, exclude_if=lambda v: v is None)
    )
    sources: tuple[SourceSettings, ...] = Field(max_length=32)
    zones: tuple[ZoneSettings, ...] = Field(max_length=64)
    base_frame: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_./-]{0,127}$")]
    transform_tolerance_ns: Duration
    node_timeout_ns: Duration
    defaults: tuple[str, ...]
    state_topic: NodeName | None
    input_topic: NodeName | None
    output_topic: NodeName | None


class ParameterSnapshot(Contract):
    binding: ParameterBinding
    sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None
    settings: MonitorSettings | None
    missing: tuple[str, ...] = ()


class ConfigIssue(Contract):
    code: Literal[
        "snapshot_missing",
        "event_unavailable",
        "node_missing",
        "parameter_missing",
        "topic_mismatch",
        "source_unmapped",
        "source_disabled",
        "source_ambiguous",
        "frame_mismatch",
        "timeout_mismatch",
        "zones_mismatch",
        "zone_unknown",
        "zone_disabled",
        "zone_not_stop",
        "no_timeout_source",
        "multiple_sources",
        "source_not_responsible",
    ]
    setting: str
    expected: str | None = None
    actual: str | None = None


class ConfigurationReview(Contract):
    schema_version: Literal["monitor-review/v1"] = "monitor-review/v1"
    status: Literal["consistent", "missing", "conflict", "limited"]
    selected_source: Name | None
    timeout_ns: Duration | None
    stop_zones: tuple[Name, ...]
    active_sources: tuple[Name, ...]
    timeout_sources: tuple[Name, ...]
    issues: tuple[ConfigIssue, ...]
