"""Compile a local request. No ROS discovery, shell calls, or job dispatch."""

from pathlib import Path

from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.diagnostics.capabilities import preview_device
from nav2_triage.domain.capture import CapturePlan
from nav2_triage.domain.collector import (
    Channel,
    CollectorPolicy,
    CollectorRequest,
    CollectorTask,
    FollowUp,
    fingerprint,
)
from nav2_triage.domain.control_chain import Role
from nav2_triage.domain.inventory import CaptureTarget


def bind_plan(plan: CapturePlan, selected: dict[Role, Channel]) -> FollowUp:
    # Historical timestamps, free text and suggested names never configure the recorder.
    for stream in plan.streams:
        if stream.role == "source" or stream.origin == "unmapped" or not stream.topic:
            raise InputError(
                "unresolved_stream", "Resolve unmapped or external sources before handoff"
            )
        channel = selected.get(stream.role)
        if channel is None or channel.topic != stream.topic:
            raise InputError("plan_mismatch", f"No exact requested channel for {stream.role.value}")
    return FollowUp(
        run_id=plan.run_id,
        plan_sha256=fingerprint(plan),
        include_startup=plan.include_startup,
    )


def compile_task(
    request: CollectorRequest,
    target: CaptureTarget,
    policy: CollectorPolicy,
    plan: CapturePlan | None = None,
) -> CollectorTask:
    if not request.device_id == policy.device_id == target.device.device_id:
        raise InputError("device_mismatch", "Request, policy and target must refer to one device")
    if target.control_nodes and target.control_nodes.domain_id not in (None, policy.domain_id):
        raise InputError("domain_mismatch", "The deployment and policy use different ROS domains")
    if "trace_velocity_chain" not in preview_device(target.device).enabled_tools:
        raise InputError("unsupported_device", "The target does not support the D01 motion check")
    if request.duration_s > policy.max_duration_s or request.max_bytes > policy.max_bytes:
        raise InputError("over_budget", "Requested duration or byte budget exceeds the site policy")
    if not set(target.control_chain).issubset(request.roles):
        raise InputError("incomplete_chain", "An incident requires every declared motion role")

    allowed = {c.role: c for c in policy.allow}
    selected: dict[Role, Channel] = {}
    for role in request.roles:
        channel = allowed.get(role)
        if not channel or channel.topic != target.topics.get(role):
            raise InputError("topic_denied", f"No exact policy and target match for {role.value}")
        if channel.message_type not in target.accepted_types(role):
            raise InputError("type_denied", f"Incompatible policy message type for {role.value}")
        selected[role] = channel
    return CollectorTask(
        schema_version="collector-task/v1",
        operation="subscribe_only",
        storage="mcap",
        task_id=request.task_id,
        device_id=request.device_id,
        domain_id=policy.domain_id,
        policy_sha256=fingerprint(policy),
        target_sha256=fingerprint(target),
        duration_s=request.duration_s,
        max_bytes=request.max_bytes,
        channels=tuple(selected.values()),
        expected_publishers=target.control_nodes.publishers if target.control_nodes else {},
        follow_up=bind_plan(plan, selected) if plan else None,
    )


def prepare_task(request: Path, target: Path, policy: Path, plan: Path | None, output: Path) -> str:
    task = compile_task(
        load_document(request, CollectorRequest),
        load_document(target, CaptureTarget),
        load_document(policy, CollectorPolicy),
        load_document(plan, CapturePlan) if plan else None,
    )
    if output.suffix.lower() != ".json":
        raise InputError("invalid_output", "Choose a new .json file")
    try:
        with output.open("xb") as stream:
            stream.write((task.model_dump_json(indent=2) + "\n").encode("utf-8"))
    except FileExistsError as exc:
        raise InputError("output_exists", "Choose a new task filename") from exc
    return fingerprint(task)
