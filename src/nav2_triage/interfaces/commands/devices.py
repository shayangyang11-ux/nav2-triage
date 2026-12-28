"""Inspect device capabilities, driver bindings and ROS graphs."""

from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.chain_check import ChainCheck, check_chain
from nav2_triage.application.compatibility import check_compatibility, plan_profile
from nav2_triage.application.drivers import DriverCheck, check_drivers
from nav2_triage.application.inventory import InventoryCheck, check_inventory
from nav2_triage.application.ports import (
    DevicePlan,
    RecordingReader,
)
from nav2_triage.application.profile import apply_device, apply_profile
from nav2_triage.interfaces.commands import JsonOption


def render_chain(check: ChainCheck) -> str:
    lines = [
        f"{check.device_id} | {check.status} | ROS {check.ros_distro or '?'} | domain {check.domain_id}",
        f"Graph: {check.graph_status} | first blocked control role: {check.first_blocked_role or '-'}",
    ]
    for group, links in (("Control", check.control), ("Context", check.context)):
        for link in links:
            source = link.expected_publisher or "*"
            dest = f" -> {link.expected_subscriber}" if link.expected_subscriber else ""
            lines.append(
                f"{group} {link.role.value} [{link.status}] {source} -> {link.topic or '?'}{dest}"
            )
            if link.status != "matched":
                lines.append("  Expected type: " + ", ".join(link.accepted_types))
                for ep in link.observed:
                    lines.append(
                        f"  {ep.direction} {ep.node or '?'} | {ep.message_type} | {ep.reliability} {ep.durability}"
                    )
    lines.extend(f"Block: {reason}" for reason in check.blockers)
    lines.extend(f"Note: {reason}" for reason in check.notes)
    return "\n".join(lines)


def render_drivers(check: DriverCheck) -> str:
    writer = {True: "registered", False: "missing", None: "unknown"}[check.mcap_writer]
    lines = [
        f"{check.device_id} | {check.status} | ROS {check.ros_distro or '?'} | domain {check.domain_id}",
        f"Graph: {check.graph_status} | MCAP writer: {writer}",
    ]
    for component in check.components:
        mode = "required" if component.required else "optional"
        lines.append(f"{component.name} ({mode}): {component.status}")
        lines.extend(f"  Missing package: {name}" for name in component.missing_packages)
        lines.extend(f"  Unverified package: {name}" for name in component.unknown_packages)
        for entry in component.interfaces:
            req = entry.expected
            lines.append(f"  {req.direction} {req.topic} [{entry.status}]")
            if entry.status != "matched":
                lines.append(f"    Expected {req.node or '*'} | {', '.join(req.types)}")
            for ep in entry.observed:
                lines.append(
                    f"    {ep.node or '?'} | {ep.message_type} | {ep.reliability} {ep.durability}"
                )
    lines.extend(f"Block: {reason}" for reason in check.blockers)
    lines.extend(f"Note: {reason}" for reason in check.notes)
    return "\n".join(lines)


def render_inventory(check: InventoryCheck) -> str:
    host = check.inventory
    lines = [
        f"{host.device_id} | {check.status} | {host.board or '?'} | {host.architecture or '?'}",
        f"{host.os or '?'} | {host.memory_mib or '?'} MiB | root {host.root_device or '?'} ({host.root_medium})",
        f"ROS {host.ros_version or '?'} {host.ros_distro or '?'} | /opt/ros: {', '.join(host.ros_installations) or '?'}",
        f"Graph: {host.graph_status} | published topics: {len(host.published)}",
    ]
    for item in host.usb:
        lines.append(f"USB {item.port} | {item.usb_id} | {', '.join(item.ttys) or '-'}")
    for change in check.changes:
        lines.append(f"Change {change.port}: {change.before or '-'} -> {change.after or '-'}")
    if check.plan:
        lines.append(render_device(check.plan))
    lines.extend(f"Block: {reason}" for reason in check.blockers)
    lines.extend(f"Note: {reason}" for reason in check.notes)
    if check.candidate_topics:
        lines.append("Candidate topics: " + ", ".join(check.candidate_topics))
    return "\n".join(lines)


def render_device(plan: DevicePlan) -> str:
    lines = [
        f"{plan.device_id} | {plan.kind} | {plan.basis} | {plan.status}",
        "Enabled tools: " + (", ".join(plan.enabled_tools) or "none"),
    ]
    lines.extend(f"- {reason}" for reason in plan.issues)
    lines.extend(f"- {item.name}: {', '.join(item.reasons)}" for item in plan.excluded_tools)
    return "\n".join(lines)


def register(app: typer.Typer, reader: RecordingReader) -> None:
    @app.command("chain-check")
    def chain_check_command(snapshot: Path, target: Path, as_json: JsonOption = False) -> int:
        """Check declared ROS control endpoints and QoS using an offline graph snapshot."""
        result = check_chain(snapshot, target)
        typer.echo(result.model_dump_json() if as_json else render_chain(result))
        return 0 if result.status == "matched" else 1

    @app.command("driver-check")
    def driver_check_command(
        snapshot: Path,
        profile: Path,
        target: Annotated[Path | None, typer.Option("--target")] = None,
        as_json: JsonOption = False,
    ) -> int:
        """Check ROS 2 driver endpoints and optional motion boundaries offline."""
        result = check_drivers(snapshot, profile, target)
        typer.echo(result.model_dump_json() if as_json else render_drivers(result))
        return 0 if result.status == "matched" else 1

    @app.command("device-check")
    def device_check_command(
        inventory: Path,
        target: Annotated[Path | None, typer.Option("--target")] = None,
        baseline: Annotated[Path | None, typer.Option("--baseline")] = None,
        as_json: JsonOption = False,
    ) -> int:
        """Inspect a Linux snapshot and optionally compare USB locations and ROS publishers."""
        result = check_inventory(inventory, target, baseline)
        typer.echo(result.model_dump_json() if as_json else render_inventory(result))
        return 1 if result.status in ("blocked", "review") else 0

    @app.command("device-plan")
    def device_plan_command(profile: Path, as_json: JsonOption = False) -> int:
        """Preview local adapter and plugin support without a recording or model."""
        plan = plan_profile(profile)
        typer.echo(plan.model_dump_json() if as_json else render_device(plan))
        return 0 if plan.status == "available" else 1

    @app.command("apply-device")
    def apply_device_command(
        manifest: Path, profile: Path, output: Annotated[Path, typer.Option("--output", "-o")]
    ) -> None:
        """Embed device capabilities into a new manifest without modifying motion settings."""
        apply_device(manifest, profile, output)
        typer.echo(str(output))

    @app.command("apply-profile")
    def apply_profile_command(
        manifest: Path, profile: Path, output: Annotated[Path, typer.Option("--output", "-o")]
    ) -> None:
        """Embed a reusable motion profile in a new manifest beside the original."""
        apply_profile(manifest, profile, output)
        typer.echo(str(output))

    @app.command("compatibility")
    def compatibility_command(manifest: Path, as_json: JsonOption = False) -> int:
        """Check recorded motion interfaces, mappings and feedback for D01."""
        check = check_compatibility(manifest, reader)
        if as_json:
            typer.echo(check.model_dump_json())
        else:
            typer.echo(f"{check.kinematics} | odometry={check.odometry_source} | {check.status}")
            if check.plan:
                typer.echo("Device: " + check.plan.device_id + " | " + check.plan.kind)
                typer.echo("Enabled tools: " + (", ".join(check.plan.enabled_tools) or "none"))
            for stage in check.stages:
                typer.echo(
                    f"{stage.role.value:10} {stage.binding:12} {stage.state:12} {', '.join(stage.message_types) or '-'}"
                )
            for issue in check.issues:
                typer.echo(f"- {issue}")
            if check.accepted_commands:
                typer.echo("Accepted commands: " + ", ".join(check.accepted_commands))
        return 0 if check.status == "ready" else 1
