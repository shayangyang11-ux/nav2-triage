"""Offline preflight of explicitly identified ROS 2 control and feedback nodes."""

from pathlib import Path
from typing import Literal

from nav2_triage.application.inspect import load_document
from nav2_triage.application.ports import InputError
from nav2_triage.diagnostics.capabilities import preview_device
from nav2_triage.diagnostics.ros_graph import GraphLink, Status, context_links, control_links
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.control_chain import Role
from nav2_triage.domain.drivers import DriverSnapshot
from nav2_triage.domain.inventory import CaptureTarget


class ChainCheck(Contract):
    schema_version: Literal["chain-check/v1"] = "chain-check/v1"
    device_id: str
    observed_unix_s: int
    ros_distro: str | None
    domain_id: int | None
    graph_status: str
    control: tuple[GraphLink, ...]
    context: tuple[GraphLink, ...]
    first_blocked_role: Role | None
    blockers: tuple[str, ...]
    notes: tuple[str, ...]
    status: Status


def check_chain(path: Path, target_path: Path) -> ChainCheck:
    snapshot = load_document(path, DriverSnapshot)
    target = load_document(target_path, CaptureTarget)
    if snapshot.device_id != target.device.device_id:
        raise InputError("device_mismatch", "Use the same device alias across all inputs")
    nodes = target.control_nodes
    if not nodes:
        raise InputError(
            "missing_control_nodes", "Declare control_nodes.publishers and command_receiver"
        )
    blockers: list[str] = []
    notes: list[str] = []
    if snapshot.graph_status != "observed":
        blockers.append(f"graph:{snapshot.graph_status}")
    if nodes.domain_id is not None and snapshot.domain_id != nodes.domain_id:
        blockers.append("domain_mismatch")
    if "trace_velocity_chain" not in preview_device(target.device).enabled_tools:
        blockers.append("unsupported_d01")
    # Never assign a fault to the first topic when the entire observation is invalid.
    control = () if blockers else control_links(snapshot, target, nodes)
    context = () if blockers else context_links(snapshot, target)
    for link in (*control, *context):
        blockers.extend(f"{link.role.value}:{item}" for item in link.blockers)
        notes.extend(f"{link.role.value}:{item}" for item in link.notes)
    if target.motion.odometry_source != "measured":
        notes.append("verify_odometry_source")
    if "navigation" in target.device.capabilities and Role.NAVIGATION not in target.topics:
        notes.append("navigation_status_unmapped")
    return ChainCheck(
        device_id=snapshot.device_id,
        observed_unix_s=snapshot.observed_unix_s,
        ros_distro=snapshot.ros_distro,
        domain_id=snapshot.domain_id,
        graph_status=snapshot.graph_status,
        control=control,
        context=context,
        first_blocked_role=next((link.role for link in control if link.blockers), None),
        blockers=tuple(blockers),
        notes=tuple(notes),
        status="blocked" if blockers else "review" if notes else "matched",
    )
