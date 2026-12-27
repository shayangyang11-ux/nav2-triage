"""CLI boundary: a single JSON document on stdout in machine mode."""

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Annotated

import typer
from typer.exceptions import TyperException

from nav2_triage.application.bundles import BundleCheck, Bundles
from nav2_triage.application.chain_check import ChainCheck, check_chain
from nav2_triage.application.cloud import CloudGateway
from nav2_triage.application.collector import prepare_task
from nav2_triage.application.collector_quality import QualityReview, review_capture
from nav2_triage.application.comparison import compare, read_report
from nav2_triage.application.compatibility import check_compatibility, plan_profile
from nav2_triage.application.diagnose import check_parameters, diagnose_incident
from nav2_triage.application.drivers import DriverCheck, check_drivers
from nav2_triage.application.experiments.runtime import ExperimentHost
from nav2_triage.application.history import Archive, StoreError
from nav2_triage.application.inspect import inspect_incident
from nav2_triage.application.inventory import InventoryCheck, check_inventory
from nav2_triage.application.investigate import Investigation, Investigator, Limits
from nav2_triage.application.launch_trace import LaunchReader
from nav2_triage.application.parameter_diff import compare_parameters
from nav2_triage.application.ports import (
    DevicePlan,
    Evidence,
    Failure,
    InputError,
    Inspection,
    Preflight,
    RecordingReader,
)
from nav2_triage.application.preflight import locate, preflight
from nav2_triage.application.profile import apply_device, apply_profile
from nav2_triage.application.project_diff import ProjectReader
from nav2_triage.application.recovery import RecoverFile, recover_capture
from nav2_triage.application.repair_patch import PatchStore
from nav2_triage.application.repair_plan import PlanningModel
from nav2_triage.application.report import build_report, cloud_report
from nav2_triage.application.tool_audit import audit_tools
from nav2_triage.application.transform_check import check_transforms
from nav2_triage.application.workbench.cases import Workbench
from nav2_triage.application.workbench.contracts import Migration
from nav2_triage.interfaces.cases import commands
from nav2_triage.interfaces.experiments import commands as experiment_commands
from nav2_triage.interfaces.launch_trace import register_launch_trace
from nav2_triage.interfaces.parameter_diff import render as render_diff
from nav2_triage.interfaces.project_diff import register_project_diff
from nav2_triage.interfaces.repair_patch import register_patch_review
from nav2_triage.interfaces.report import save_html, save_report

JsonOption = Annotated[bool, typer.Option("--json", help="Emit a v1 JSON document.")]
Database = Annotated[Path, typer.Option("--db", help="Local SQLite run database.")]


def render_bundle(result: BundleCheck) -> str:
    index = result.index
    lines = [
        f"{index.device_id} | {index.task_id} | {index.mode} | {index.origin} | {index.state}",
        f"Verified {sum(index.counts.values())} messages | {result.archive_bytes} bytes",
        f"Archive SHA256: {result.archive_sha256}",
    ]
    lines.extend(f"Review: {item}" for item in index.findings)
    return "\n".join(lines)


def render_quality(review: QualityReview) -> str:
    report = review.quality
    lines = [
        f"{review.device_id} | {review.task_id} | {review.capture_state} | {review.status}",
        "Timeline: replay log time | QoS and middleware loss unavailable"
        if report.mode == "offline_replay"
        else "Timeline: monotonic callback time | loss counts only middleware reports",
    ]
    if w := report.window:
        at = "-" if w.trigger_elapsed_ns is None else f"{w.trigger_elapsed_ns / 1e6:g} ms"
        lines.append(
            f"Trigger: {w.trigger or 'none'} at {at} | requested -{w.config.pre_ms}/+{w.config.post_ms} ms"
        )
        lines.append(
            f"Retention: {w.seen} seen | {w.expired} expired | {w.evicted} evicted | "
            f"{w.unwritten} unwritten | {sum(c.count for c in report.channels)} stored"
        )
        lines.append(
            f"Peak payload: {w.peak_buffer_bytes} B | minimum disk free: {w.min_free_bytes} B"
        )
    for c in report.channels:
        rate = "-" if c.rate_hz is None else f"{c.rate_hz:.3g} Hz"
        jitter = "-" if c.jitter_ns is None else f"{c.jitter_ns / 1e6:.3g} ms"
        gaps = "-" if c.suspected_gaps is None else str(c.suspected_gaps)
        lines.append(
            f"{c.topic} | {c.count} messages | {rate} | jitter {jitter} | suspected gaps {gaps}"
        )
        if h := c.header:
            window = f", messages {h.repeat_first}-{h.repeat_last}" if h.repeats else ""
            lines.append(
                f"  stamps: {h.repeats} repeats (longest {h.longest_repeat_ns / 1e6:g} ms{window}), "
                f"{h.regressions} backwards, {h.zero} zero, {h.unreadable} unreadable"
            )
        if q := c.qos:
            lost = "unavailable" if q.reported_lost is None else str(q.reported_lost)
            lines.append(
                f"  requested: {q.requested.reliability}/{q.requested.durability} "
                f"| offer changes {q.changes} | reported lost {lost}"
            )
    lines.extend(f"Review: {item}" for item in review.findings)
    return "\n".join(lines)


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


def render_evidence(item: Evidence) -> str:
    value = item.sample.velocity
    speed = (
        (
            f"vx={value.linear_x_m_s:g} vy={value.linear_y_m_s:g} m/s "
            f"wz={value.angular_z_rad_s:g} rad/s"
        )
        if value
        else "velocity unavailable"
    )
    if drive := item.sample.drive:
        speed = f"speed={drive.speed_m_s:g} m/s steering={drive.steering_angle_rad:g} rad"
    return (
        f"{item.evidence_id} {item.phase} {item.role.value} {item.topic!r} "
        f"ch={item.sample.channel_id} ordinal={item.sample.ordinal} "
        f"log_ns={item.sample.log_ns} {speed}"
    )


def render_preflight(report: Preflight) -> str:
    lines = [
        f"{report.incident_id} | {report.status} | run_id={report.run_id}",
        "ROLE          MAPPING       HISTORY  EVENT  TOPIC",
    ]
    for b in report.bindings:
        lines.append(
            f"{b.role.value:12}  {b.status:12}  {b.history_count:7}  {b.event_count:5}  {b.topic!r}"
        )
    lines.append(
        "Log-time comparison: "
        + (
            "allowed"
            if report.clock.comparable
            else "blocked by " + ", ".join(report.clock.blockers)
        )
    )
    if report.warnings:
        lines.append("Warnings: " + ", ".join(report.warnings))
    lines.extend(render_evidence(item) for item in report.evidence)
    return "\n".join(lines)


def render(summary: Inspection) -> str:
    lines = [
        f"{summary.incident_id} | {summary.file_stats.message_count} messages | "
        f"{summary.window_stats.message_count} in window | {summary.read_mode}",
        "ID  FILE  WINDOW  DECODE       TOPIC  TYPE",
    ]
    for channel in summary.channels:
        lines.append(
            f"{channel.channel_id:2}  {channel.file.message_count:4}  "
            f"{channel.window.message_count:6}  {channel.decode_status:11}  "
            f"{channel.topic!r}  {channel.message_type!r}"
        )
    if summary.warnings:
        lines.append("Warnings: " + ", ".join(summary.warnings))
    return "\n".join(lines)


def execute(
    args: Sequence[str],
    reader: RecordingReader,
    investigator: Investigator | None = None,
    archive_factory: Callable[[Path], Archive] | None = None,
    cloud_factory: Callable[[str], CloudGateway] | None = None,
    workspace_factory: Callable[[Path], Workbench] | None = None,
    migrate: Callable[[Path, Path], Migration] | None = None,
    server: Callable[[Path, int, bool], None] | None = None,
    recover: RecoverFile | None = None,
    bundles: Bundles | None = None,
    experiments: ExperimentHost | None = None,
    project: ProjectReader | None = None,
    launch: LaunchReader | None = None,
    source_planner: PlanningModel | None = None,
    patch_store: PatchStore | None = None,
) -> int:
    app = typer.Typer(add_completion=False, no_args_is_help=True)
    if project:
        register_project_diff(app, reader, project)
        if patch_store:
            register_patch_review(app, project, patch_store)
        if launch:
            register_launch_trace(app, reader, project, launch, source_planner, patch_store)

    @app.callback()
    def root() -> None:
        """Inspect local Nav2 incident recordings."""

    @app.command("serve")
    def serve_command(
        db: Database,
        port: Annotated[int, typer.Option(min=1024, max=65535)] = 8765,
        upgrade: Annotated[
            bool,
            typer.Option("--upgrade", help="Back up and migrate a local v2 or v3 case database."),
        ] = False,
    ) -> None:
        """Open or create a local workbench on 127.0.0.1 only."""
        if server is None:
            raise RuntimeError("Local service is not configured")
        server(db, port, upgrade)

    @app.command("inspect")
    def inspect_command(
        manifest: Path,
        as_json: JsonOption = False,
    ) -> None:
        """Measure MCAP channels and log-time coverage without ROS or a model."""
        summary = inspect_incident(manifest, reader)
        typer.echo(summary.model_dump_json() if as_json else render(summary))

    @app.command("collector-prepare")
    def collector_prepare_command(
        request: Path,
        target: Path,
        policy: Annotated[Path, typer.Option("--policy")],
        output: Annotated[Path, typer.Option("--output", "-o")],
        plan: Annotated[Path | None, typer.Option("--plan")] = None,
        as_json: JsonOption = False,
    ) -> None:
        """Create a bounded MCAP assignment. Does not send it or start recording."""
        digest = prepare_task(request, target, policy, plan, output)
        if as_json:
            typer.echo(json.dumps({"status": "prepared", "task_sha256": digest}))
        else:
            typer.echo(f"Prepared {output}\nTask SHA256: {digest}\nNo recording started.")

    @app.command("collector-export")
    def collector_export_command(
        folder: Path,
        output: Annotated[Path, typer.Option("--output", "-o")],
        task: Annotated[Path | None, typer.Option("--task")] = None,
        target: Annotated[Path | None, typer.Option("--target")] = None,
        as_json: JsonOption = False,
    ) -> None:
        """Package and verify a finalized capture or a recovery copy in a new ZIP."""
        if bundles is None:
            raise RuntimeError("Evidence adapter unavailable")
        result = bundles.export(folder, output, task, target)
        typer.echo(result.model_dump_json() if as_json else render_bundle(result))

    @app.command("collector-verify")
    def collector_verify_command(
        archive: Path,
        sha256: Annotated[str | None, typer.Option("--sha256")] = None,
        as_json: JsonOption = False,
    ) -> None:
        """Read and verify a portable capture ZIP without extracting it."""
        if bundles is None:
            raise RuntimeError("Evidence adapter unavailable")
        result = bundles.verify(archive, sha256)
        typer.echo(result.model_dump_json() if as_json else render_bundle(result))

    @app.command("collector-recover")
    def collector_recover_command(
        folder: Path,
        task: Annotated[Path, typer.Option("--task")],
        output: Annotated[Path, typer.Option("--output", "-o")],
        as_json: JsonOption = False,
    ) -> int:
        """Salvage an interrupted local MCAP into a new directory. Always partial."""
        if recover is None:
            raise RuntimeError("Recovery adapter unavailable")
        receipt = recover_capture(folder, task, output, recover)
        data = receipt.data
        if as_json:
            typer.echo(receipt.model_dump_json())
        else:
            typer.echo(
                f"{receipt.device_id} | {receipt.source_state} -> partial | {data.method}\n"
                f"{sum(data.counts.values())} messages | kept {data.retained_prefix_bytes}/{data.source_bytes} source bytes\n"
                f"Review {output / 'recovery.json'} before using the copy."
            )
        return 1

    @app.command("collector-quality")
    def collector_quality_command(
        folder: Path,
        task: Annotated[Path | None, typer.Option("--task")] = None,
        as_json: JsonOption = False,
    ) -> int:
        """Verify capture files and review arrival, timestamp and ROS transport observations."""
        review = review_capture(folder, task)
        typer.echo(review.model_dump_json() if as_json else render_quality(review))
        return 1 if review.findings else 0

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

    @app.command("preflight")
    def preflight_command(manifest: Path, as_json: JsonOption = False) -> None:
        """Resolve roles, check clock comparability and extract local observations."""
        report = preflight(manifest, reader)
        typer.echo(report.model_dump_json() if as_json else render_preflight(report))

    @app.command("locate")
    def locate_command(
        manifest: Path,
        evidence_id: str,
        run_id: Annotated[str, typer.Option("--run-id", help="Run ID from preflight.")],
        as_json: JsonOption = False,
    ) -> None:
        """Re-read a source message and verify its evidence reference."""
        observation = locate(manifest, reader, run_id, evidence_id)
        typer.echo(observation.model_dump_json() if as_json else render_evidence(observation))

    @app.command("transforms")
    def transforms_command(manifest: Path, as_json: JsonOption = False) -> int:
        """Reconstruct the configured transform at an invalid-source event, without a model."""
        result = check_transforms(manifest, reader)
        review = result.review
        if as_json:
            typer.echo(result.model_dump_json())
        else:
            typer.echo(
                f"{review.status} | {review.mode} | exclusive_cutoff_ns={review.cutoff_ns or '-'}"
            )
            for leg in review.legs:
                typer.echo(
                    f"{leg.source} -> {leg.target} | {leg.status} | time_ns={leg.time_ns or '-'}"
                )
                for s in leg.steps:
                    typer.echo(
                        f"  {s.parent} <- {s.child} | {'inverse' if s.inverse else 'direct'} | {s.status} | coverage_ns={s.earliest_ns or '-'}..{s.latest_ns or '-'}"
                    )
            if review.pose:
                typer.echo(review.pose.model_dump_json())
        return 0 if review.status == "available" else 1

    @app.command("configuration-diff")
    def configuration_diff_command(
        manifest: Path,
        candidate: Path,
        html: Annotated[
            Path | None, typer.Option("--html", help="Write a new HTML report.")
        ] = None,
        as_json: JsonOption = False,
    ) -> int:
        """Compare a local candidate YAML with the incident snapshot on the same recording."""
        diff = compare_parameters(manifest, candidate, reader)
        if html:
            save_html(html, render_diff(diff))
        if as_json:
            typer.echo(diff.model_dump_json())
        else:
            typer.echo(f"{diff.node} | {diff.impact} | same recording only")
            for label, side in (("A", diff.baseline), ("B", diff.candidate)):
                typer.echo(f"{label} | {side.review.status} | {side.decision.reason}")
            for item in diff.changes:
                typer.echo(f"{item.field}: {item.before} -> {item.after}")
            for flag in diff.attention:
                typer.echo(f"Review: {flag}")
        return 1 if diff.attention else 0

    @app.command("configuration")
    def configuration_command(manifest: Path, as_json: JsonOption = False) -> int:
        """Check a Nav2 parameter snapshot against the recorded stop without calling a model."""
        check = check_parameters(manifest, reader)
        review, snapshot = check.review, check.parameters
        if as_json:
            typer.echo(check.model_dump_json())
        else:
            typer.echo(
                f"{snapshot.binding.node} | {review.status} | sha256={snapshot.sha256 or '-'}"
            )
            if snapshot.settings:
                for source in snapshot.settings.sources:
                    typer.echo(
                        f"{source.name} | {source.kind} {source.topic} | enabled={source.enabled} | timeout_ns={source.timeout_ns} ({source.timeout_origin})"
                    )
                typer.echo("Stop zones: " + (", ".join(review.stop_zones) or "-"))
            for issue in review.issues:
                typer.echo(
                    f"{issue.code} | {issue.setting!r} | expected={issue.expected!r} actual={issue.actual!r}"
                )
            typer.echo(f"{check.decision.verdict} | {check.decision.reason}")
        return 0 if review.status == "consistent" else 1

    @app.command("diagnose")
    def diagnose_command(manifest: Path, as_json: JsonOption = False) -> None:
        """Evaluate a single stop using the D01 offline rule baseline."""
        result = diagnose_incident(manifest, reader)
        if as_json:
            typer.echo(result.model_dump_json())
            return
        decision = result.decision
        typer.echo(f"{result.incident_id} | {decision.verdict} | {decision.reason}")
        typer.echo(f"Rules: {result.rules.version} | run_id={result.run_id}")
        for motion in result.velocity_chain:
            typer.echo(
                f"{motion.role.value:10} {motion.state:10} onset_ns={motion.onset_ns or '-'} "
                f"sustained_ns={motion.sustained_ns or '-'}"
            )
        obs = result.observation
        typer.echo(
            f"Goal: {result.navigation.state} | scan: {obs.state} | age_ns={obs.scan_age_ns or '-'}"
        )
        if decision.boundary:
            typer.echo(f"Boundary: {decision.boundary}")
        if obs.monitor:
            typer.echo(
                f"Monitor: action={obs.monitor.action_type} polygon={obs.monitor.polygon_name!r}"
            )
        if obs.issue:
            typer.echo(f"Observation limit: {obs.issue}")
        if result.configuration:
            audit = result.configuration
            typer.echo(
                f"Config: {audit.status} | source={audit.selected_source or '-'} | snapshot_timeout_ns={audit.timeout_ns or '-'}"
            )
        elif result.deployment and result.deployment.source_timeout_ns is not None:
            typer.echo(
                f"Config: {result.deployment.config_id} | source_timeout_ns={result.deployment.source_timeout_ns}"
            )
        for title, items in (
            ("Clock", result.clock_blockers),
            ("Limits", decision.limitations),
            ("Next", decision.next_steps),
        ):
            if items:
                typer.echo(f"{title}: {', '.join(items)}")

    def archive(db: Path) -> Archive:
        if archive_factory is None:
            raise RuntimeError("Archive not configured")
        return archive_factory(db)

    if workspace_factory and migrate:
        app.add_typer(commands(workspace_factory, migrate, archive), name="case")
    if workspace_factory and experiments:
        app.add_typer(
            experiment_commands(experiments, reader, workspace_factory, archive), name="experiment"
        )

    @app.command("compare-cloud")
    def compare_command(left: Path, right: Path, as_json: JsonOption = False) -> None:
        """Compare two exported JSON reports offline, retaining failed runs."""
        pair = compare(left, right)
        if as_json:
            typer.echo(pair.model_dump_json())
            return
        for row in pair.runs:
            typer.echo(
                f"{row.provider} | {row.requested_model} | {row.status} ({row.reason}) | "
                f"{row.verdict or '-'} | {row.elapsed_ms} ms | tokens {row.input_tokens}/{row.output_tokens} | "
                f"known estimate CNY {row.known_estimate_microcny / 1_000_000:.6f} | usage_known={row.usage_known}"
            )
        typer.echo(
            f"Same verified decision: {pair.same_decision if pair.same_decision is not None else 'unavailable'}"
        )

    @app.command("cloud")
    def cloud_command(
        manifest: Path,
        provider: Annotated[str, typer.Option("--provider", help="deepseek or qwen (Beijing).")],
        approve: Annotated[
            str | None, typer.Option("--approve", help="Approval digest from an offline preview.")
        ] = None,
        budget: Annotated[int, typer.Option("--budget-microcny", min=1, max=200000)] = 200000,
        output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
        as_json: JsonOption = False,
    ) -> int:
        """Preview disclosure offline. Only a matching --approve starts a paid run."""
        if cloud_factory is None:
            raise InputError("cloud_unavailable", "No cloud integration configured")
        gateway = cloud_factory(provider)
        snapshot = preflight(manifest, reader)
        if approve is None:
            plan = gateway.preview(snapshot, budget)
            if as_json:
                typer.echo(plan.model_dump_json())
            else:
                typer.echo("OFFLINE PREVIEW | no provider calls | review before sending")
                typer.echo(plan.disclosure.model_dump_json(indent=2))
                typer.echo(f"To authorize this run, append --approve {plan.approval}")
            return 0
        if output is not None:
            if (
                output.exists()
                or output.is_symlink()
                or output.suffix.lower() != ".html"
                or not output.parent.is_dir()
            ):
                raise InputError(
                    "invalid_output", "Choose a new .html file in an existing directory"
                )
        result, audit = gateway.execute(snapshot, reader, budget, approve)
        report = cloud_report(snapshot, result, audit)
        if as_json:
            typer.echo(report.model_dump_json())
        else:
            emit(result, False)
            metrics = result.trace.metrics
            u = metrics.usage
            typer.echo(
                f"{provider} | {gateway.profile.model} | tokens in={u.input_tokens} out={u.output_tokens} "
                f"| estimated CNY {u.cost_microcny / 1_000_000:.6f} (known responses, list rates) | usage_known={metrics.usage_known}"
            )
            if report.rule_fallback:
                typer.echo(
                    f"Local rules only: {report.rule_fallback.verdict} | {report.rule_fallback.reason}"
                )
        if output is not None:
            try:
                save_report(output, report)
            except (OSError, InputError):
                typer.echo(
                    "HTML save failed after execution. Do not resend automatically.", err=True
                )
                return 3
        return {"completed": 0, "failed": 3, "cancelled": 130}[result.trace.status]

    @app.command("runtime")
    def runtime_command(report_json: Path, as_json: JsonOption = False) -> int:
        """Review per-step charges and timing from a local report without model calls."""
        data = read_report(report_json).runtime
        if not data:
            raise InputError("legacy_report", "No runtime ledger in this report")
        if as_json:
            typer.echo(data.model_dump_json())
        else:
            typer.echo(f"{data.run_id} | {data.outcome} | {data.accounting} | {data.elapsed_ms} ms")
            for row in data.steps:
                typer.echo(
                    f"{row.step} | {row.selected or '-'} | {row.outcome} | model_us={row.model_us} | tool_us={row.tool_us} | microcny={row.cost_microcny}"
                )
        return 0

    @app.command("audit-tools")
    def audit_tools_command(
        manifest: Path,
        workers: Annotated[int, typer.Option(min=1, max=2)] = 1,
        as_json: JsonOption = False,
    ) -> int:
        """Measure read-only tools and separate alternative branches. No model or verdict."""
        audit = audit_tools(preflight(manifest, reader), workers=2 if workers == 2 else 1)
        if as_json:
            typer.echo(audit.model_dump_json())
        else:
            typer.echo(
                f"{audit.status} | {audit.reason} | executions={audit.executions} | elapsed_us={audit.elapsed_us}"
            )
            for row in audit.rows:
                typer.echo(
                    f"{row.tool} | {'alternative' if row.alternative else 'prefix'} | {row.duration_us} us"
                )
        return 0 if audit.status == "completed" else 3

    @app.command("capture-plan")
    def capture_plan_command(
        manifest: Path,
        as_json: JsonOption = False,
        db: Annotated[Path | None, typer.Option("--db")] = None,
        run_id: Annotated[str | None, typer.Option("--run-id")] = None,
    ) -> int:
        """Export a verified evidence request. Never dispatch a capture or device command."""
        if investigator is None:
            raise RuntimeError("Investigator is not configured")
        if (db is None) != (run_id is None):
            raise InputError("usage", "Supply --db and --run-id together")
        prior = archive(db).replay(run_id) if db is not None and run_id is not None else None
        report = build_report(manifest, investigator, archived=prior)
        plan = report.capture_plan
        if as_json:
            typer.echo(plan.model_dump_json() if plan else "null")
        elif plan:
            typer.echo(
                f"{plan.incident_id} | {plan.purpose} | [{plan.window.start_ns}, {plan.window.end_ns}) ns"
            )
            typer.echo(plan.instruction)
            for stream in plan.streams:
                typer.echo(f"{stream.role} | {stream.topic or '-'} | {stream.origin}")
        else:
            typer.echo("No verified capture plan available")
        return 0 if plan else 1

    @app.command("report")
    def report_command(
        manifest: Path,
        output: Annotated[
            Path | None, typer.Option("--output", "-o", help="New offline .html file.")
        ] = None,
        db: Annotated[Path | None, typer.Option("--db")] = None,
        run_id: Annotated[str | None, typer.Option("--run-id")] = None,
        as_json: JsonOption = False,
    ) -> None:
        """Review a fresh investigation or join a saved run to the original recording."""
        if investigator is None:
            raise RuntimeError("Investigator is not configured")
        if output is None and not as_json:
            raise InputError("usage", "Specify --output FILE.html or --json")
        if (db is None) != (run_id is None):
            raise InputError("usage", "Supply --db and --run-id together")
        prior = archive(db).replay(run_id) if db is not None and run_id is not None else None
        report = build_report(manifest, investigator, archived=prior)
        if output is not None:
            save_report(output, report)
        if as_json:
            typer.echo(report.model_dump_json())
        else:
            typer.echo(
                f"{report.snapshot.incident_id} | {len(report.snapshot.evidence)} records | {output}"
            )

    @app.command("history")
    def history_command(
        db: Database,
        as_json: JsonOption = False,
        limit: Annotated[int, typer.Option(min=1, max=500)] = 50,
    ) -> None:
        """List recent runs, including open checkpoints after interruption."""
        log = archive(db).store.history(limit)
        if as_json:
            typer.echo(log.model_dump_json())
        else:
            typer.echo(
                "RUN ID                            STATUS      SEQ  UPDATED (UTC)             INCIDENT"
            )
            for row in log.runs:
                typer.echo(
                    f"{row.run_id}  {row.status:10} {row.seq:4}  {row.updated_utc}  {row.incident_id}"
                )

    @app.command("resume")
    def resume_command(
        manifest: Path,
        run_id: Annotated[str, typer.Option("--run-id")],
        db: Database,
        as_json: JsonOption = False,
    ) -> int:
        """Resume an open run against its original input, permissions and limits."""
        return emit(archive(db).execute(manifest, resume=run_id), as_json)

    @app.command("cancel")
    def cancel_command(run_id: str, db: Database, as_json: JsonOption = False) -> None:
        """Atomically cancel an open run. Existing terminal outcomes remain unchanged."""
        result = archive(db).store.cancel(run_id).result
        if result is None:
            raise RuntimeError("Missing terminal state")
        emit(result, as_json)

    @app.command("replay")
    def replay_command(
        run_id: str,
        db: Database,
        as_json: JsonOption = False,
        policy: Annotated[
            bool,
            typer.Option(
                "--policy", help="Check each offline policy choice against recorded results."
            ),
        ] = False,
    ) -> None:
        """Read and validate a closed investigation without opening the recording."""
        result = archive(db).replay(run_id, policy=policy)
        emit(result, as_json)
        if policy and not as_json:
            typer.echo("Recorded policy choices match.")

    @app.command("investigate")
    def investigate_command(
        manifest: Path,
        as_json: JsonOption = False,
        max_steps: Annotated[int, typer.Option(min=1, max=8)] = 8,
        max_tools: Annotated[int, typer.Option(min=0, max=6)] = 6,
        max_tokens: Annotated[
            int, typer.Option(min=1, max=60000, help="Offline accounting uses UTF-8 bytes.")
        ] = 60000,
        timeout_ms: Annotated[int, typer.Option(min=1, max=120000)] = 120000,
        db: Annotated[
            Path | None, typer.Option("--db", help="Keep durable checkpoints in this SQLite file.")
        ] = None,
    ) -> int:
        """Run the offline scripted investigator. No provider or robot connection."""
        if investigator is None:
            raise RuntimeError("Investigator is not configured")
        limits = Limits(steps=max_steps, tools=max_tools, tokens=max_tokens, wall_ms=timeout_ms)
        result = (
            investigator.investigate(manifest, limits=limits)
            if db is None
            else archive(db).execute(manifest, limits=limits)
        )
        return emit(result, as_json)

    def emit(result: Investigation, as_json: bool) -> int:
        trace = result.trace
        if as_json:
            typer.echo(result.model_dump_json())
        else:
            typer.echo(f"{result.incident_id} | {trace.model_id} | {trace.status} ({trace.reason})")
            typer.echo(f"run_id={trace.run_id}")
            for receipt in trace.receipts:
                facts = " ".join(f"{f.name}={f.value}" for f in receipt.result.facts)
                typer.echo(
                    f"{receipt.call_id.split(':')[1]}. {receipt.tool} [{receipt.result.status}] {facts}"
                )
            if result.decision:
                decision = result.decision
                typer.echo(f"Verified: {decision.verdict} | {decision.reason}")
                for label, values in (
                    ("Limits", decision.limitations),
                    ("Next", decision.next_steps),
                ):
                    if values:
                        typer.echo(f"{label}: {', '.join(values)}")
            metrics = trace.metrics
            typer.echo(
                f"{metrics.steps} steps | {metrics.executions} executions | {metrics.elapsed_ms} ms"
            )
        return {"completed": 0, "failed": 3, "cancelled": 130}[trace.status]

    try:
        code = app(args=list(args), prog_name="nav2-triage", standalone_mode=False)
        return code if isinstance(code, int) else 0
    except InputError as exc:
        error = Failure(code=exc.code, message=str(exc), exit_code=2)
    except StoreError as exc:
        error = Failure(
            code=exc.code,
            message=str(exc),
            exit_code=2
            if exc.code
            in (
                "unknown_run",
                "invalid_database",
                "missing_database",
                "unsupported_database",
                "migration_required",
                "invalid_limit",
            )
            else 3,
        )
    except TyperException as exc:
        error = Failure(code="usage", message=exc.format_message(), exit_code=2)
    except OSError:
        error = Failure(code="io_error", message="Unable to access local file", exit_code=3)
    except Exception as exc:
        error = Failure(code="processing_error", message=type(exc).__name__, exit_code=3)
    if "--json" in args:
        typer.echo(error.model_dump_json())
    else:
        typer.echo(f"{error.code}: {error.message}", err=True)
    return error.exit_code
