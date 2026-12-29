"""Inspect recorded signals, transforms and deployment parameters."""

from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.diagnose import check_parameters, diagnose_incident, stamp_trace
from nav2_triage.application.parameter_diff import compare_parameters
from nav2_triage.application.ports import (
    Evidence,
    Inspection,
    Preflight,
    RecordingReader,
)
from nav2_triage.application.preflight import locate, preflight
from nav2_triage.application.transform_check import check_transforms
from nav2_triage.interfaces.commands import JsonOption
from nav2_triage.interfaces.parameter_diff import render as render_diff
from nav2_triage.interfaces.report import save_html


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
    for finding in report.clock.stamp_findings:
        pair = f"{finding.before.index} -> " if finding.before else ""
        lines.append(
            f"{finding.signal} {finding.axis} {finding.kind} x{finding.count} | ordinal {pair}{finding.after.index}"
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


def register(app: typer.Typer, reader: RecordingReader) -> None:
    @app.command("preflight")
    def preflight_command(manifest: Path, as_json: JsonOption = False) -> None:
        """Resolve roles, check clock comparability and extract local observations."""
        report = preflight(manifest, reader)
        typer.echo(report.model_dump_json() if as_json else render_preflight(report))

    @app.command("stamp-trace")
    def stamp_trace_command(manifest: Path, as_json: JsonOption = False) -> None:
        """Trace repeated command stamps over recorded edges, without asserting causality."""
        trace = stamp_trace(manifest, reader)
        if as_json:
            typer.echo(trace.model_dump_json())
            return
        typer.echo(f"Recorded order only | run_id={trace.run_id} | max_gap_ns={trace.max_gap_ns}")
        if trace.blockers:
            typer.echo("Clock blockers: " + ", ".join(trace.blockers))
        if not trace.paths:
            typer.echo("No qualifying event pairs in the recorded command channels.")
        for path in trace.paths:
            typer.echo(
                f"{path.signal.value} {path.trigger} x{path.count} | {path.outcome} | check {path.checked_role.value} | edge {path.divergence or '-'}"
            )
            for stage in path.stages:
                for frame in (stage.first, stage.second):
                    if frame:
                        typer.echo(
                            f"  {stage.role.value} #{frame.ordinal} log={frame.log_ns} header={frame.header_ns} {frame.evidence_id}"
                        )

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
