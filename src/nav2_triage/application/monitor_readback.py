"""Compare a read-only monitor sample with launch declarations, never rewriting the incident."""

import re
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.inspect import load_document
from nav2_triage.application.launch_trace import LaunchContext, LaunchTrace
from nav2_triage.application.parameter_diff import Assessment, setting_values
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Commit
from nav2_triage.diagnostics.jazzy import normalize
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.device import DeviceId
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import ClockDomain, Nanoseconds, Window
from nav2_triage.domain.parameters import Name, NodeName, ParameterBinding

type Version = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.+/-]{1,96}$")]
type Match = Literal["consistent", "conflict", "unknown"]
type Timing = Literal["within", "before", "after", "overlap", "incomparable"]
type Scalar = str | bool | None
type Risk = Literal[
    "longer_source_timeout", "timeout_disabled", "source_disabled", "stop_zone_reduced"
]

_BASE = {
    "observation_sources",
    "polygons",
    "source_timeout",
    "transform_tolerance",
    "base_frame_id",
    "state_topic",
    "cmd_vel_in_topic",
    "cmd_vel_out_topic",
    "base_shift_correction",
    "odom_frame_id",
}


class MonitorReadback(Contract):
    schema_version: Literal["monitor-readback/v1"]
    device_id: DeviceId
    node: NodeName
    ros_distro: Literal["jazzy"]
    domain_id: int = Field(ge=0, le=232)
    start_unix_ns: Nanoseconds
    end_unix_ns: Nanoseconds
    software_version: Version | None
    deployment_commit: Commit | None
    values: dict[str, Scalar | tuple[Name, ...]]

    @model_validator(mode="after")
    def check_selection(self) -> Self:
        start, end = int(self.start_unix_ns), int(self.end_unix_ns)
        if not 0 < start <= end < 2**64 or end - start > 15_000_000_000:
            raise ValueError("Invalid observation interval")
        expected = _BASE.copy()
        seen: set[str] = set()
        for key, limit, fields in (
            ("observation_sources", 32, ("type", "topic", "enabled", "source_timeout")),
            ("polygons", 64, ("type", "action_type", "enabled")),
        ):
            group = self.values.get(key)
            if not isinstance(group, tuple) or len(group) > limit:
                raise ValueError("Invalid selection")
            for name in group:
                if name in seen:
                    raise ValueError("Ambiguous name")
                seen.add(name)
                expected.update(f"{name}.{field}" for field in fields)
        if self.values.keys() != expected:
            raise ValueError("Unexpected or incomplete parameter selection")
        for key, value in self.values.items():
            if value is None or key in ("observation_sources", "polygons"):
                continue
            boolean = key.endswith(".enabled") or key == "base_shift_correction"
            if not isinstance(value, bool if boolean else str):
                raise ValueError("Unexpected parameter type")
        return self


class ParameterRow(Contract):
    field: str
    incident: Scalar
    launch: Scalar
    observed: Scalar
    risk: Risk | None
    status: Literal["same", "different", "added", "removed", "unavailable"]


class RuntimeReview(Contract):
    schema_version: Literal["runtime-review/v1"] = "runtime-review/v1"
    scope: Literal["readback_only"] = "readback_only"
    trace: LaunchTrace
    sample: MonitorReadback
    sample_sha256: Digest
    incident_device: DeviceId | None
    incident_version: Version | None
    incident_window: Window
    incident_clock: ClockDomain
    shared_system_clock: bool
    timing: Timing
    version_declaration: Match
    commit_declaration: Match
    rows: tuple[ParameterRow, ...]
    review_required: bool


def _timing(window: Window, sample: MonitorReadback, shared: bool) -> Timing:
    if not shared:
        return "incomparable"
    start, end = int(sample.start_unix_ns), int(sample.end_unix_ns)
    left, right = int(window.start_ns), int(window.end_ns)
    if end < left:
        return "before"
    if start >= right:
        return "after"
    return "within" if left <= start and end < right else "overlap"


def _declaration(actual: str | None, expected: str | None) -> Match:
    if actual is None or expected is None:
        return "unknown"
    return "consistent" if actual == expected else "conflict"


def _values(
    sample: MonitorReadback, binding: ParameterBinding, transforms: bool
) -> dict[str, Scalar]:
    params: dict[str, object] = {}
    for key, value in sample.values.items():
        if value is None:
            raise InputError("incomplete_readback", f"Parameter unavailable: {key}")
        if key in ("source_timeout", "transform_tolerance") or key.endswith(".source_timeout"):
            if not isinstance(value, str) or not re.fullmatch(
                r"(0|[1-9]\d{0,9})(\.\d{1,9})?", value, re.ASCII
            ):
                raise InputError("invalid_readback", "Expected decimal seconds")
            params[key] = Decimal(value)
        else:
            params[key] = value
    try:
        snapshot = normalize(binding, fingerprint(sample), params, transforms=transforms)
    except (ValueError, OverflowError) as exc:
        raise InputError("invalid_readback", "Invalid parameter types or values") from exc
    if not snapshot.settings:
        raise InputError("incomplete_readback", "Incomplete monitor parameters")
    return {key: v.value for key, v in setting_values(snapshot.settings, {}).items()}


def _risk(field: str, expected: Scalar, observed: Scalar, candidate: Assessment) -> Risk | None:
    monitor = candidate.review
    for source in monitor.timeout_sources:
        if field == f"source.{source}.enabled" and observed is not True:
            return "source_disabled"
        if (
            field == f"source.{source}.timeout_ns"
            and isinstance(expected, str)
            and isinstance(observed, str)
        ):
            if int(observed) == 0:
                return "timeout_disabled"
            if int(observed) > int(expected):
                return "longer_source_timeout"
    for zone in monitor.stop_zones:
        if field in (f"zone.{zone}.enabled", f"zone.{zone}.action_type") and expected != observed:
            return "stop_zone_reduced"
    return None


def review_readback(
    context: LaunchContext, path: Path, *, same_clock: bool = False
) -> RuntimeReview:
    if str(path).startswith(("//", "\\\\")):
        raise InputError("invalid_path", "Choose a local monitor snapshot")
    try:
        sample = load_document(path, MonitorReadback)
    except InputError as exc:
        raise InputError("invalid_readback", "Expected a valid monitor-readback/v1 file") from exc
    return review_sample(context, sample, same_clock=same_clock)


def review_sample(
    context: LaunchContext, sample: MonitorReadback, *, same_clock: bool = False
) -> RuntimeReview:
    """Apply identical identity and clock checks to file and registered samples."""
    manifest, trace = context.manifest, context.trace
    deployment = manifest.deployment
    if not deployment or not deployment.parameter_binding or sample.node != trace.inputs.node:
        raise InputError("node_mismatch", "Readback and launch must select the same full node name")
    device = deployment.device.device_id if deployment.device else None
    if device and sample.device_id != device:
        raise InputError("device_mismatch", "Readback belongs to a different device")
    if same_clock and manifest.clock_domain != "system":
        raise InputError(
            "clock_mismatch", "Cannot compare wall-clock reads to a non-system recording"
        )
    timing = _timing(manifest.window, sample, same_clock)
    version = _declaration(sample.software_version, deployment.software_version)
    commit = _declaration(sample.deployment_commit, trace.inputs.commit)
    live = _values(sample, deployment.parameter_binding, deployment.transform_query is not None)
    launch = {item.field: item.result.value for item in trace.resolutions}
    incident = {key: v.value for key, v in (context.baseline or {}).items()}
    rows: list[ParameterRow] = []
    for field in sorted(launch.keys() | live.keys() | incident.keys()):
        status: Literal["same", "different", "added", "removed", "unavailable"]
        if field not in launch:
            status = "added" if field in live else "unavailable"
        elif field not in live:
            status = "removed"
        elif launch[field] != live[field]:
            status = "different"
        else:
            status = "same"
        rows.append(
            ParameterRow(
                field=field,
                incident=incident.get(field),
                launch=launch.get(field),
                observed=live.get(field),
                risk=_risk(field, launch.get(field), live.get(field), trace.parameters.candidate),
                status=status,
            )
        )
    return RuntimeReview(
        trace=trace,
        sample=sample,
        sample_sha256=fingerprint(sample),
        incident_device=device,
        incident_version=deployment.software_version,
        incident_window=manifest.window,
        incident_clock=manifest.clock_domain,
        shared_system_clock=same_clock,
        timing=timing,
        version_declaration=version,
        commit_declaration=commit,
        rows=tuple(rows),
        review_required=trace.review_required
        or not device
        or timing != "within"
        or version != "consistent"
        or commit != "consistent"
        or any(row.status != "same" for row in rows),
    )
