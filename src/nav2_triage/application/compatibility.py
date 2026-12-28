"""Read-only motion interface check against the same scan used by D01."""

from pathlib import Path
from typing import Literal

from pydantic import Field

from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.application.preflight import scan_incident
from nav2_triage.diagnostics.capabilities import device_plan, preview_device, selected_tools
from nav2_triage.diagnostics.velocity_chain import trace_velocity_chain
from nav2_triage.domain.device import DevicePlan, DeviceProfile
from nav2_triage.domain.evidence import Digest, MappingStatus, Preflight
from nav2_triage.domain.incident import Contract, Inspection, Role
from nav2_triage.domain.motion import TWIST_TYPES
from nav2_triage.domain.verdict import Rules


class Stage(Contract):
    role: Role
    binding: MappingStatus
    message_types: tuple[str, ...]
    state: str


class Compatibility(Contract):
    plan: DevicePlan | None = Field(default=None, exclude_if=lambda v: v is None)
    schema_version: Literal["1"] = "1"
    status: Literal["ready", "review", "blocked"]
    input_sha256: Digest
    kinematics: str
    odometry_source: str
    accepted_commands: tuple[str, ...]
    stages: tuple[Stage, ...]
    issues: tuple[str, ...]


def plan_profile(path: Path) -> DevicePlan:
    return preview_device(load_document(path, DeviceProfile))


def require_d01(report: Preflight) -> tuple[str, ...]:
    tools = selected_tools(report)
    if "trace_velocity_chain" not in tools:
        raise InputError(
            "unsupported_device",
            "D01 unavailable for this device. Run compatibility to inspect adapter, profile and capability requirements.",
        )
    return tools


def check_compatibility(path: Path, reader: RecordingReader) -> Compatibility:
    report, inspection = scan_incident(path, reader)
    return assess_compatibility(report, inspection)


def assess_compatibility(report: Preflight, inspection: Inspection) -> Compatibility:
    """Apply the same D01 policy to a saved incident and an in-memory preview."""
    profile = report.deployment.motion if report.deployment else None
    bindings = {b.role: b for b in report.bindings}
    types = {c.channel_id: c.message_type or "unknown" for c in inspection.channels}
    issues = set(report.clock.blockers)
    blocked = not report.clock.comparable
    plan = device_plan(report)
    if plan:
        issues.update(plan.issues)
        for tool in plan.excluded_tools:
            issues.update(f"{tool.name}:{reason}" for reason in tool.reasons)
        if "trace_velocity_chain" not in plan.enabled_tools:
            return Compatibility(
                plan=plan,
                status="blocked",
                input_sha256=report.input_sha256,
                kinematics=profile.kinematics if profile else "unspecified",
                odometry_source=profile.odometry_source if profile else "unspecified",
                accepted_commands=(),
                stages=(),
                issues=tuple(sorted(issues)),
            )
    if not profile:
        issues.add("confirm_kinematics_and_odometry_source")
    stages: list[Stage] = []
    for motion in trace_velocity_chain(report, Rules()):
        binding = bindings[motion.role]
        stages.append(
            Stage(
                role=motion.role,
                binding=binding.status,
                state=motion.state,
                message_types=tuple(types[i] for i in binding.candidates),
            )
        )
        if binding.status != "resolved" or motion.state in ("missing", "blocked"):
            blocked = True
            code = binding.status if binding.status != "resolved" else motion.state
            issues.add(f"{code}:{motion.role.value}")
        if motion.state in ("ambiguous", "incomplete"):
            issues.add(f"review_{motion.state}:{motion.role.value}")
        issues.update(w for w in report.warnings if w.endswith(":" + motion.role.value))
        if any(
            e.role == motion.role
            and e.phase == "event"
            and not (e.sample.velocity or e.sample.drive)
            for e in report.evidence
        ):
            blocked = True
            issues.add(f"undecodable_motion:{motion.role.value}")
    return Compatibility(
        plan=plan,
        status="blocked" if blocked else "review" if issues else "ready",
        input_sha256=report.input_sha256,
        kinematics=profile.kinematics if profile else "legacy_planar",
        odometry_source=profile.odometry_source if profile else "unspecified",
        accepted_commands=profile.command_types if profile else TWIST_TYPES,
        stages=tuple(stages),
        issues=tuple(sorted(issues)),
    )
