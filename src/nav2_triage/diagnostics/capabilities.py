"""Trusted D01 catalogue. Prerequisites and the runtime registry share this definition."""

from dataclasses import replace

from nav2_triage.domain.device import (
    DevicePlan,
    DeviceProfile,
    Plugin,
    ToolRequirement,
    resolve_device,
)
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.incident import Role

D01 = Plugin(
    "nav2_d01",
    "ros2_mcap",
    (
        ToolRequirement("inspect_recording"),
        ToolRequirement("inspect_clock", requires=("inspect_recording",)),
        ToolRequirement("trace_velocity_chain", requires=("inspect_clock",)),
        ToolRequirement("inspect_navigation", ("navigation",), ("trace_velocity_chain",)),
        ToolRequirement(
            "inspect_observation", ("obstacle_detection", "lidar"), ("trace_velocity_chain",)
        ),
    ),
    required=("motion_control", "odometry"),
    version="1.2.0",
)
CATALOGUE = (D01,)
BASIC_FOLLOWUPS = ("inspect_scan_history", "inspect_tf_log")
FOLLOWUPS = (*BASIC_FOLLOWUPS, "inspect_tf_chain")
EXTENDED = replace(
    D01,
    tools=(
        *D01.tools,
        *(
            ToolRequirement(name, requires=("inspect_navigation", "inspect_observation"))
            for name in BASIC_FOLLOWUPS
        ),
    ),
)


WITH_TRANSFORMS = replace(
    EXTENDED,
    tools=(
        *EXTENDED.tools,
        ToolRequirement("inspect_tf_chain", requires=("inspect_navigation", "inspect_observation")),
    ),
)


def plugin_for(report: Preflight) -> Plugin:
    if report.deployment and report.deployment.transform_query:
        return WITH_TRANSFORMS
    return EXTENDED if report.deployment and report.deployment.investigation else D01


def preview_device(device: DeviceProfile) -> DevicePlan:
    return resolve_device(device, CATALOGUE)


def device_plan(report: Preflight) -> DevicePlan | None:
    config = report.deployment
    if not config or not config.device:
        return None
    unavailable: dict[str, tuple[str, ...]] = {}
    if not config.motion:
        unavailable[D01.name] = ("missing_motion_profile",)
    # Keep motion inspection available for incomplete chains: gap analysis needs negative evidence.
    if not any(e.role == Role.NAVIGATION and e.sample.goals is not None for e in report.evidence):
        unavailable["inspect_navigation"] = ("missing_evidence:navigation",)
    missing: list[str] = []
    if not any(e.role == Role.MONITOR and e.sample.monitor is not None for e in report.evidence):
        missing.append("missing_evidence:monitor")
    if not any(e.role == Role.OBSERVATION and e.sample.scan is not None for e in report.evidence):
        missing.append("missing_evidence:observation")
    if missing:
        unavailable["inspect_observation"] = tuple(missing)
    if config.investigation and not any(
        e.role == Role.ROSOUT and e.sample.tf_log_match is not None for e in report.evidence
    ):
        unavailable["inspect_tf_log"] = ("missing_evidence:rosout",)
    return resolve_device(config.device, (plugin_for(report),), unavailable=unavailable)


def selected_tools(report: Preflight) -> tuple[str, ...]:
    plan = device_plan(report)
    return plan.enabled_tools if plan else tuple(t.name for t in D01.tools)
