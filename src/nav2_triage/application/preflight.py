"""Build a bounded evidence set and re-read original observations on demand."""

import hashlib
import json
import re
from pathlib import Path
from uuid import uuid4

from nav2_triage.application.inspect import resolve_incident
from nav2_triage.application.parameter_input import read_parameters
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.diagnostics.mapping import resolve_roles
from nav2_triage.diagnostics.motion import conflict
from nav2_triage.diagnostics.timebase import check_clock
from nav2_triage.domain.evidence import (
    Binding,
    ClockCheck,
    Evidence,
    Preflight,
    Sample,
    WindowScan,
    bind_parameters,
    observation_id,
)
from nav2_triage.domain.incident import Inspection, Manifest, Role
from nav2_triage.domain.parameters import ParameterSnapshot
from nav2_triage.domain.verdict import Rules


def _fingerprint(manifest: Manifest, recording_sha256: str) -> str:
    # Preserve v1 references issued before deployment metadata was introduced.
    fields = manifest.model_dump(mode="json")
    if manifest.deployment is None:
        fields.pop("deployment")
    encoded = json.dumps(
        [fields, recording_sha256],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _observation(
    manifest: Manifest,
    run_id: str,
    fingerprint: str,
    recording: str,
    binding: Binding,
    message_type: str | None,
    sample: Sample,
    clock: ClockCheck,
) -> Evidence:
    assert binding.topic is not None
    stamp = int(sample.log_ns)
    spec = binding.clock
    publish = sample.publish_ns if spec.publish_on_log_clock and clock.comparable else None
    header = sample.header_ns if spec.header_on_log_clock and clock.comparable else None
    # Ordinals are physical, channel-local, zero-based and independent of the window.
    return Evidence(
        evidence_id=observation_id(
            run_id,
            fingerprint,
            binding.role,
            sample.channel_id,
            sample.ordinal,
            sample.payload_sha256,
        ),
        run_id=run_id,
        incident_id=manifest.incident_id,
        input_sha256=fingerprint,
        recording_sha256=recording,
        role=binding.role,
        topic=binding.topic,
        message_type=message_type,
        clock=spec,
        phase="history" if stamp < int(manifest.window.start_ns) else "event",
        sample=sample,
        log_minus_publish_ns=str(stamp - int(publish)) if publish is not None else None,
        log_minus_header_ns=str(stamp - int(header)) if header is not None else None,
    )


def preflight(path: Path, reader: RecordingReader, *, run_id: str | None = None) -> Preflight:
    return scan_incident(path, reader, run_id=run_id)[0]


def scan_incident(
    path: Path, reader: RecordingReader, *, run_id: str | None = None
) -> tuple[Preflight, Inspection]:
    run = uuid4().hex if run_id is None else run_id
    if not re.fullmatch("[0-9a-f]{32}", run):
        raise InputError("invalid_run_id", "Expected a 32-character lowercase hex run ID")
    manifest, recording = resolve_incident(path)
    parameters = read_parameters(path, manifest, reader)
    scan = reader.read_window(recording, manifest)
    return build_preflight(manifest, scan, parameters, run), scan.inspection


def build_preflight(
    manifest: Manifest, scan: WindowScan, parameters: ParameterSnapshot | None, run: str
) -> Preflight:
    """Bind immutable observations to a particular interpretation of the deployment."""
    summary = scan.inspection
    base = _fingerprint(manifest, summary.recording_sha256)
    fingerprint = bind_parameters(base, parameters) if parameters else base
    bindings = resolve_roles(manifest, scan)
    channels = {c.channel_id: c for c in summary.channels}
    resolved = {b.channel_id: b for b in bindings if b.channel_id is not None}
    clock = check_clock(bindings, scan)
    evidence = tuple(
        _observation(
            manifest,
            run,
            fingerprint,
            summary.recording_sha256,
            resolved[s.channel_id],
            channels[s.channel_id].message_type,
            s,
            clock,
        )
        for s in scan.samples
        if s.channel_id in resolved
    )
    warnings: set[str] = set()
    if manifest.parameters and not parameters:
        warnings.add("parameters_not_bound")
    if parameters and not parameters.settings:
        warnings.add("incomplete_parameters")
    for binding in bindings:
        if binding.status != "resolved":
            warnings.add(f"{binding.status}:{binding.role.value}")
            continue
        if not binding.event_count:
            warnings.add(f"empty_event:{binding.role.value}")
        if int(manifest.history_ns) and not binding.history_count:
            warnings.add(f"empty_history:{binding.role.value}")
    if int(manifest.history_ns) > int(manifest.window.start_ns):
        warnings.add("history_clamped")
    if int(manifest.history_ns) and (
        summary.file_stats.first_ns is None
        or int(summary.file_stats.first_ns) > manifest.scan_start
    ):
        warnings.add("history_before_recording")
    motion = manifest.deployment.motion if manifest.deployment else None
    rules = Rules()
    for entry in evidence:
        if entry.phase == "event" and (issue := conflict(entry, motion, rules)):
            warnings.add(f"{issue}:{entry.role.value}")
        warnings.update(f"{flag}:{entry.role.value}" for flag in entry.sample.quality_flags)
    for finding in clock.stamp_findings:
        if finding.kind != "repeated":
            warnings.add(f"stamp_{finding.axis}_{finding.kind}:{finding.signal}")
    if not any(b.event_count for b in bindings):
        status = "no_data"
    elif warnings or not clock.comparable:
        status = "partial"
    else:
        status = "ok"
    result = Preflight(
        base_input_sha256=base if parameters else None,
        parameters=parameters,
        status=status,
        incident_id=manifest.incident_id,
        run_id=run,
        input_sha256=fingerprint,
        recording_sha256=summary.recording_sha256,
        window=manifest.window,
        history_start_ns=str(
            min(
                manifest.scan_start,
                min(
                    (int(e.sample.log_ns) for e in evidence if e.role == Role.TF_STATIC),
                    default=manifest.scan_start,
                ),
            )
        ),
        bindings=bindings,
        clock=clock,
        warnings=tuple(sorted(warnings)),
        evidence=evidence,
        deployment=manifest.deployment,
    )
    return result


def locate(path: Path, reader: RecordingReader, run_id: str, evidence_id: str) -> Evidence:
    if not re.fullmatch("[0-9a-f]{64}", evidence_id):
        raise InputError("invalid_evidence_id", "Expected a 64-character lowercase hex evidence ID")
    report = preflight(path, reader, run_id=run_id)
    for item in report.evidence:
        if item.evidence_id == evidence_id:
            return item
    raise InputError("evidence_not_found", "No matching observation for this run and input")
