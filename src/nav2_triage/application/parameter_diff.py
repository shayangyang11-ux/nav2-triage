"""Explain two parameter snapshots against one immutable scan. No deployment or model access."""

from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import uuid4

from nav2_triage.application.compatibility import require_d01
from nav2_triage.application.inspect import resolve_file, resolve_incident
from nav2_triage.application.parameter_input import MAX_BYTES, decode_snapshot, read_parameter_file
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.application.preflight import build_preflight
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, Preflight, RunId
from nav2_triage.domain.incident import Manifest
from nav2_triage.domain.parameters import ConfigurationReview, MonitorSettings, ParameterSnapshot
from nav2_triage.domain.verdict import Decision, Observation, Rules


class Value(Contract):
    value: str | bool | None
    origin: Literal["explicit", "inherited", "default"]
    line: int | None


class Change(Contract):
    field: str
    before: Value | None
    after: Value | None


class Assessment(Contract):
    input_sha256: Digest
    file_sha256: Digest
    review: ConfigurationReview
    observation: Observation
    decision: Decision


type Impact = Literal[
    "unresolved",
    "decision_changed",
    "observation_changed",
    "review_changed",
    "settings_changed",
    "same_supported_settings",
]


class ParameterDiff(Contract):
    schema_version: Literal["monitor-diff/v1"] = "monitor-diff/v1"
    scope: Literal["same_recording_only"] = "same_recording_only"
    run_id: RunId
    incident_id: str
    rules: Rules
    recording_sha256: Digest
    node: str
    baseline: Assessment
    candidate: Assessment
    changes: tuple[Change, ...]
    impact: Impact
    attention: tuple[str, ...]


def setting_values(
    settings: MonitorSettings, lines: dict[str, int], *, keys: dict[str, str] | None = None
) -> dict[str, Value]:
    items: dict[str, Value] = {}

    def add(field: str, key: str, value: str | bool | None) -> None:
        if keys is not None:
            keys[field] = key
        default = key in settings.defaults
        items[field] = Value(
            value=value,
            origin="default" if default else "explicit",
            line=None if default else lines.get(key),
        )

    add("node.source_timeout_ns", "source_timeout", settings.node_timeout_ns)
    add("node.transform_tolerance_ns", "transform_tolerance", settings.transform_tolerance_ns)
    add("node.base_frame_id", "base_frame_id", settings.base_frame)
    add("node.state_topic", "state_topic", settings.state_topic)
    add("node.cmd_vel_in_topic", "cmd_vel_in_topic", settings.input_topic)
    add("node.cmd_vel_out_topic", "cmd_vel_out_topic", settings.output_topic)
    if settings.base_shift_correction is not None:
        add("node.base_shift_correction", "base_shift_correction", settings.base_shift_correction)
        add("node.odom_frame_id", "odom_frame_id", settings.odom_frame)
    add(
        "node.observation_sources",
        "observation_sources",
        ", ".join(s.name for s in settings.sources),
    )
    add("node.polygons", "polygons", ", ".join(z.name for z in settings.zones))
    for source in settings.sources:
        name = source.name + "."
        prefix = "source." + name
        add(prefix + "enabled", name + "enabled", source.enabled)
        add(prefix + "type", name + "type", source.kind)
        add(prefix + "topic", name + "topic", source.topic)
        inherited = source.timeout_origin == "node"
        default = source.timeout_origin == "jazzy_default"
        key = "source_timeout" if inherited else name + "source_timeout"
        if keys is not None:
            keys[prefix + "timeout_ns"] = key
        items[prefix + "timeout_ns"] = Value(
            value=source.timeout_ns,
            origin="default" if default else "inherited" if inherited else "explicit",
            line=None if default else lines.get(key),
        )
    for zone in settings.zones:
        name = zone.name + "."
        prefix = "zone." + name
        add(prefix + "enabled", name + "enabled", zone.enabled)
        add(prefix + "type", name + "type", zone.kind)
        add(prefix + "action_type", name + "action_type", zone.action)
    return items


def _attention(a: ConfigurationReview, b: ConfigurationReview) -> tuple[str, ...]:
    flags: list[str] = []
    if a.status != "consistent" or b.status != "consistent":
        flags.append("check_evidence")
    if a.status == "missing" or b.status == "missing":
        return tuple(flags)
    if set(a.stop_zones) - set(b.stop_zones):
        flags.append("stop_zone_removed")
    if set(a.timeout_sources) - set(b.timeout_sources):
        flags.append("timeout_coverage_reduced")
    if a.selected_source != b.selected_source:
        flags.append("source_mapping_changed")
    elif a.timeout_ns and b.timeout_ns and 0 < int(a.timeout_ns) < int(b.timeout_ns):
        flags.append("longer_scan_timeout")
    return tuple(flags)


def compare_parameters(path: Path, candidate: Path, reader: RecordingReader) -> ParameterDiff:
    if str(candidate).startswith(("//", "\\\\")) or candidate.suffix.lower() not in (
        ".yaml",
        ".yml",
    ):
        raise InputError("invalid_path", "Select a local candidate YAML file")
    target = resolve_file(candidate.parent.resolve(), candidate.name)
    with target.open("rb") as stream:
        return compare_snapshot(path, stream.read(MAX_BYTES + 1), reader)


def compare_snapshot(
    path: Path, candidate: bytes, reader: RecordingReader, *, expected_baseline: bytes | None = None
) -> ParameterDiff:
    manifest, recording = resolve_incident(path)
    if not manifest.parameters:
        raise InputError("missing_parameters", "A baseline parameter file is required")
    baseline = resolve_file(path.resolve().parent, manifest.parameters)
    before, left = read_parameter_file(baseline, manifest, reader)
    if expected_baseline is not None and before.sha256 != sha256(expected_baseline).hexdigest():
        raise InputError(
            "baseline_mismatch", "Git baseline YAML differs from the incident snapshot"
        )
    after, right = decode_snapshot(candidate, manifest, reader)
    return compare_resolved(manifest, recording, reader, (before, left), (after, right))


def compare_resolved(
    manifest: Manifest,
    recording: Path,
    reader: RecordingReader,
    baseline: tuple[ParameterSnapshot, dict[str, int]],
    candidate: tuple[ParameterSnapshot, dict[str, int]],
) -> ParameterDiff:
    return compare_with_evidence(manifest, recording, reader, baseline, candidate)[0]


def compare_with_evidence(
    manifest: Manifest,
    recording: Path,
    reader: RecordingReader,
    baseline: tuple[ParameterSnapshot, dict[str, int]],
    candidate: tuple[ParameterSnapshot, dict[str, int]],
    *,
    run_id: str | None = None,
) -> tuple[ParameterDiff, Preflight]:
    before, left = baseline
    after, right = candidate
    scan = reader.read_window(recording, manifest)
    run = run_id if run_id is not None else uuid4().hex
    rules = Rules()

    def assess(snapshot: ParameterSnapshot) -> tuple[Assessment, Preflight]:
        report = build_preflight(manifest, scan, snapshot, run)
        require_d01(report)
        result = diagnose(report, rules)
        assert result.configuration is not None and snapshot.sha256
        return Assessment(
            input_sha256=report.input_sha256,
            file_sha256=snapshot.sha256,
            review=result.configuration,
            observation=result.observation,
            decision=result.decision,
        ), report

    a, original = assess(before)
    b, _ = assess(after)
    changes: tuple[Change, ...] = ()
    if before.settings and after.settings:
        old, new = setting_values(before.settings, left), setting_values(after.settings, right)
        changes = tuple(
            Change(field=k, before=old.get(k), after=new.get(k))
            for k in sorted(old.keys() | new.keys())
            if k not in old
            or k not in new
            or (old[k].value, old[k].origin) != (new[k].value, new[k].origin)
        )
    impact: Impact
    if any(x.review.status in ("missing", "conflict") for x in (a, b)):
        impact = "unresolved"
    elif a.decision != b.decision:
        impact = "decision_changed"
    elif (a.observation.state, a.observation.issue) != (b.observation.state, b.observation.issue):
        impact = "observation_changed"
    elif a.review != b.review:
        impact = "review_changed"
    elif changes:
        impact = "settings_changed"
    else:
        impact = "same_supported_settings"
    attention = _attention(a.review, b.review)
    if (
        any(x.decision.verdict == "inconclusive" for x in (a, b))
        and "check_evidence" not in attention
    ):
        attention += ("check_evidence",)
    return ParameterDiff(
        run_id=run,
        incident_id=manifest.incident_id,
        rules=rules,
        recording_sha256=scan.inspection.recording_sha256,
        node=before.binding.node,
        baseline=a,
        candidate=b,
        changes=changes,
        impact=impact,
        attention=attention,
    ), original
