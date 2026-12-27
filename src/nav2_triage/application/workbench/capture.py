"""Translate verified capture facts into a conservative investigation input."""

from nav2_triage.application.bundles import BundleCheck, check_target
from nav2_triage.application.ports import InputError
from nav2_triage.domain.cases import CaptureOrigin
from nav2_triage.domain.collector import CollectorTask
from nav2_triage.domain.field import FieldContext
from nav2_triage.domain.incident import (
    ClockDomain,
    ClockSpec,
    Deployment,
    Manifest,
    Role,
    Window,
    active_roles,
)
from nav2_triage.domain.inventory import CaptureTarget


def investigation_input(
    receipt: BundleCheck,
    task: CollectorTask,
    target: CaptureTarget,
    external_digest: str | None,
    earliest: int,
    latest: int,
    context: FieldContext | None = None,
) -> tuple[Manifest, CaptureOrigin]:
    check_target(task, target)
    index = receipt.index
    span = Window(start_ns=str(earliest), end_ns=str(latest + 1))
    clock: ClockDomain = "system" if index.mode == "ros2" else "simulation"
    role_clocks: dict[Role, ClockSpec] = {}
    if context:
        if context.archive_sha256 != receipt.archive_sha256:
            raise InputError("context_mismatch", "Incident refers to another ZIP")
        if (
            int(context.window.start_ns) - int(context.history_ns) < earliest
            or int(context.window.end_ns) > latest + 1
        ):
            raise InputError("window_outside_capture", "Event and history must fit the recording")
        selected = {c.role for c in task.channels}
        if context.goal_id and Role.NAVIGATION not in selected:
            raise InputError("goal_unmapped", "Goal selection requires a navigation channel")
        if context.observation_header_on_log_clock:
            if Role.OBSERVATION not in selected:
                raise InputError("observation_unmapped", "No observation channel in this task")
            role_clocks[Role.OBSERVATION] = ClockSpec(
                domain=clock, source="recorder", header_on_log_clock=True
            )
    deployment = Deployment(
        config_id="target-" + task.target_sha256,
        device=target.device,
        motion=target.motion,
        control_chain=target.control_chain,
        software_version=context.software_version if context else None,
        goal_id=context.goal_id if context else None,
        source_timeout_ns=context.source_timeout_ns if context else None,
        investigation=context.investigation if context else None,
    )
    roles = active_roles(deployment)
    # External motion assertions never enter the investigation manifest or agent input.
    manifest = Manifest(
        schema_version="1",
        incident_id=task.task_id,
        recording="recording.mcap",
        window=context.window if context else span,
        history_ns=context.history_ns if context else "0",
        clock_domain=clock,
        role_clocks=role_clocks,
        topics={c.role: c.topic for c in task.channels if c.role in roles},
        deployment=deployment,
    )
    excluded = tuple(f"context_only:{c.role.value}" for c in task.channels if c.role not in roles)
    origin = CaptureOrigin(
        recording_window=span,
        field_context=context,
        archive_sha256=receipt.archive_sha256,
        recording_sha256=index.recording.sha256,
        external_target_sha256=external_digest,
        task_sha256=index.task_sha256,
        task_id=index.task_id,
        mode=index.mode,
        origin=index.origin,
        state=index.state,
        messages=sum(index.counts.values()),
        findings=(*index.findings, *excluded),
        follow_up=task.follow_up,
    )
    return manifest, origin
