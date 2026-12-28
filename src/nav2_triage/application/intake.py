"""Review an unbundled recording against an operator's D01 declaration."""

from collections import Counter
from dataclasses import replace
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from nav2_triage.application.compatibility import Compatibility, assess_compatibility
from nav2_triage.application.inspect import (
    MAX_MANIFEST_BYTES,
    load_document,
    relative_parts,
    resolve_file,
)
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.application.preflight import build_preflight
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import COMMAND_ROLES
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import (
    ChannelReport,
    ClockDomain,
    Deployment,
    Manifest,
    Role,
    Span,
    Window,
    active_roles,
)
from nav2_triage.domain.inventory import CONTEXT_TYPES, CaptureTarget
from nav2_triage.domain.motion import ACKERMANN, TWIST_TYPES


class Signal(Contract):
    channel: ChannelReport
    candidates: tuple[Role, ...]
    declared: Role | None
    issues: tuple[str, ...]


class Gap(Contract):
    role: Role
    topic: str | None
    reason: Literal["unmapped", "absent", "empty_window", "insufficient_candidates"]


class IntakeReview(Contract):
    schema_version: Literal["intake-review/v1"] = "intake-review/v1"
    status: Literal["inventory", "blocked", "review", "ready"]
    recording_sha256: Digest
    file_stats: Span
    window: Window | None
    signals: tuple[Signal, ...]
    gaps: tuple[Gap, ...]
    blockers: tuple[str, ...]
    notes: tuple[str, ...]
    compatibility: Compatibility | None
    review_sha256: Digest | None
    saved: bool = False


def _signals(channels: list[ChannelReport], target: CaptureTarget | None) -> tuple[Signal, ...]:
    # Distinguish type hints from an exact deployment binding, even for one candidate.
    commands = (*TWIST_TYPES, *(a.message_type for a in ACKERMANN))
    roles = {
        role: target.accepted_types(role)
        if target
        else (commands if role in COMMAND_ROLES else (CONTEXT_TYPES[role],))
        for role in Role
    }
    declared = {v: k for k, v in target.topics.items()} if target else {}
    counts = Counter(c.topic for c in channels)
    signals: list[Signal] = []
    for c in channels:
        candidates = tuple(role for role, types in roles.items() if c.message_type in types)
        selected = declared.get(c.topic)
        issues: list[str] = []
        if counts[c.topic] > 1:
            issues.append("duplicate_topic")
        if selected and selected not in candidates:
            issues.append("wrong_type")
        if not c.window.message_count:
            issues.append("empty_window")
        if c.decode_status != "sample_ok":
            issues.append(c.decode_status)
        signals.append(
            Signal(channel=c, candidates=candidates, declared=selected, issues=tuple(issues))
        )
    return tuple(signals)


def _declaration(target: CaptureTarget) -> Deployment:
    return Deployment(
        config_id="target-" + fingerprint(target),
        device=target.device,
        motion=target.motion,
        control_chain=target.control_chain,
    )


def _gaps(signals: tuple[Signal, ...], target: CaptureTarget | None) -> tuple[Gap, ...]:
    if target is None:
        usable = [s for s in signals if not s.issues]
        missing: list[Role] = []
        if sum(Role.OUTPUT in s.candidates for s in usable) < 2:
            # A single command channel cannot establish which side was recorded.
            missing.extend((Role.UPSTREAM, Role.OUTPUT))
        if not any(Role.ODOMETRY in s.candidates for s in usable):
            missing.append(Role.ODOMETRY)
        return tuple(Gap(role=r, topic=None, reason="insufficient_candidates") for r in missing)
    gaps: list[Gap] = []
    for role in target.control_chain:
        topic = target.topics.get(role)
        matching = [s for s in signals if s.declared == role]
        if not matching:
            gaps.append(Gap(role=role, topic=topic, reason="absent" if topic else "unmapped"))
        elif not any(s.channel.window.message_count for s in matching):
            gaps.append(Gap(role=role, topic=topic, reason="empty_window"))
    return tuple(gaps)


def _save(recording: Path, output: Path, manifest: Manifest) -> None:
    if (
        output.parent.resolve() != recording.parent
        or output.suffix.lower() != ".json"
        or relative_parts(output.name) != (output.name,)
    ):
        raise InputError("invalid_output", "Choose a new JSON beside the recording")
    data = (manifest.model_dump_json(indent=2) + "\n").encode()
    if len(data) > MAX_MANIFEST_BYTES:
        raise InputError("invalid_manifest", "Intake manifest exceeds 64 KiB")
    try:
        with output.open("xb") as stream:
            stream.write(data)
    except FileExistsError as exc:
        raise InputError("output_exists", "Refusing to overwrite an existing file") from exc


def intake(
    path: Path,
    reader: RecordingReader,
    *,
    target_path: Path | None = None,
    clock: ClockDomain = "unknown",
    start_ns: str | None = None,
    end_ns: str | None = None,
    incident_id: str | None = None,
    output: Path | None = None,
    confirm: str | None = None,
) -> IntakeReview:
    if (output is None) != (confirm is None):
        raise InputError("confirmation_required", "Pass --save and --confirm together")
    if (start_ns is None) != (end_ns is None):
        raise InputError("invalid_window", "Supply both --start-ns and --end-ns")
    if str(path).startswith(("//", "\\\\")) or path.suffix.lower() != ".mcap":
        raise InputError("invalid_path", "Expected one local MCAP recording")
    if relative_parts(path.name) != (path.name,):
        raise InputError("invalid_path", "Expected a portable recording name")
    recording = resolve_file(path.parent.resolve(), path.name)
    target = load_document(target_path, CaptureTarget) if target_path else None
    deployment = _declaration(target) if target else None
    roles = active_roles(deployment)
    topics = {r: t for r, t in target.topics.items() if r in roles} if target else {}
    try:
        provisional = Manifest(
            schema_version="1",
            incident_id=incident_id if incident_id is not None else "intake",
            recording=recording.name,
            clock_domain=clock,
            deployment=deployment,
            topics=topics,
            window=Window(
                start_ns="0" if start_ns is None else start_ns,
                end_ns=str(2**64) if end_ns is None else end_ns,
            ),
        )
    except ValidationError as exc:
        raise InputError("invalid_intake", "Check incident ID, clock and log-time window") from exc

    # One pass. Only declared D01 channels enter the bounded sample collector.
    scan = reader.read_window(recording, provisional) if target else None
    inspection = scan.inspection if scan else reader.inspect(recording, provisional)
    span = inspection.file_stats
    digest = inspection.recording_sha256
    window = provisional.window
    blockers: set[str] = set()
    notes = set(inspection.warnings) - {"missing_roles"}
    if span.first_ns is None or span.last_ns is None:
        window = None
        blockers.add("empty_recording")
    elif start_ns is None:
        window = Window(start_ns=span.first_ns, end_ns=str(int(span.last_ns) + 1))
    elif int(window.start_ns) < int(span.first_ns) or int(window.end_ns) > int(span.last_ns) + 1:
        blockers.add("window_outside_recording")
    signals = _signals(inspection.channels, target)
    gaps = _gaps(signals, target)
    compatibility = None
    approval = None
    if target and scan and window:
        manifest = provisional.model_copy(
            update={
                "window": window,
                "expected_recording_sha256": digest,
                "incident_id": incident_id if incident_id is not None else "mcap-" + digest[:16],
            }
        )
        scoped = replace(scan, inspection=inspection.model_copy(update={"window": window}))
        report = build_preflight(manifest, scoped, None, "0" * 32)
        compatibility = assess_compatibility(report, scoped.inspection)
        blockers.update(f"{gap.reason}:{gap.role.value}" for gap in gaps)
        blockers.update(report.clock.blockers)
        if compatibility.status == "blocked":
            blockers.add("motion_unavailable")
        notes.update(report.warnings)
        notes.update(compatibility.issues)
        notes.update("context_only:" + r.value for r in target.topics if r not in roles)
        for signal in signals:
            role = signal.declared
            if role in roles and role is not None:
                for issue in signal.issues:
                    bucket = (
                        blockers
                        if role in target.control_chain
                        or issue in ("wrong_type", "duplicate_topic")
                        else notes
                    )
                    bucket.add(f"{issue}:{role.value}")
        if not blockers:
            approval = report.input_sha256
            if output:
                if confirm != approval:
                    raise InputError(
                        "stale_review",
                        "Recording, target or incident settings changed. Preview again",
                    )
                _save(recording, output, manifest)
    if output and not approval:
        raise InputError(
            "intake_blocked",
            "Review the recording with --target and resolve blockers before saving",
        )
    return IntakeReview(
        status="blocked"
        if blockers
        else "inventory"
        if not target
        else "review"
        if notes
        else "ready",
        recording_sha256=digest,
        file_stats=span,
        window=window,
        signals=signals,
        gaps=gaps,
        blockers=tuple(sorted(blockers)),
        notes=tuple(sorted(notes - blockers)),
        compatibility=compatibility,
        review_sha256=approval,
        saved=output is not None,
    )
