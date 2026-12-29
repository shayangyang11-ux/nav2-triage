"""Local recording coverage and bounded feedback review."""

from pathlib import Path

import typer

from nav2_triage.application.motion_review import MotionReader, review_motion
from nav2_triage.interfaces.commands import JsonOption


def register(app: typer.Typer, reader: MotionReader) -> None:
    @app.command("motion-review")
    def motion_review(
        recording: Path,
        command_topic: str | None = None,
        odom_topic: str | None = None,
        as_json: JsonOption = False,
    ) -> None:
        """List DB3 tracks or review a confirmed command/odometry pair. No root-cause inference."""
        r = review_motion(recording, reader, command_topic, odom_topic)
        if as_json:
            typer.echo(r.model_dump_json())
            return
        typer.echo(f"{r.status} | SHA-256 {r.recording_sha256}")
        for track in r.tracks:
            typer.echo(
                f"{track.topic} {track.message_type} | {track.count} messages | CDR={track.cdr}"
            )
        if r.status == "inventory":
            typer.echo(
                "Confirm both topics belong to one robot, then supply --command-topic and --odom-topic."
            )
        for finding in r.stamp_findings:
            pair = f"#{finding.before.index} -> " if finding.before else ""
            typer.echo(
                f"{finding.signal} {finding.axis} {finding.kind} x{finding.count} | rows {pair}#{finding.after.index}"
            )
        for event in r.events:
            delta = ""
            if event.feedback_bracket:
                left, right = event.feedback_bracket
                delta = (
                    f" | moving #{left.row} {left.delta_ns / 1e6:.3f} ms"
                    f" -> quiet #{right.row} {right.delta_ns / 1e6:.3f} ms"
                )
            typer.echo(
                f"command #{event.command_rows[1]} | {event.outcome} | feedback rows {event.feedback_rows or '-'}{delta}"
            )
        typer.echo("Limits: " + ", ".join(r.limitations))
