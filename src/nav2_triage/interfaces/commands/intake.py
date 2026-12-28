"""Read-only inventory and explicit promotion of an existing ROS 2 MCAP."""

import json
from pathlib import Path
from typing import Annotated, Literal

import typer

from nav2_triage.application.intake import IntakeReview, intake
from nav2_triage.application.ports import RecordingReader
from nav2_triage.interfaces.commands import JsonOption


def render(review: IntakeReview) -> str:
    lines = [
        f"MCAP {review.status} | {review.file_stats.message_count} messages | SHA-256 {review.recording_sha256}"
    ]
    if review.window:
        lines.append(f"Log time (ns): [{review.window.start_ns}, {review.window.end_ns})")
    for signal in review.signals:
        c = signal.channel
        topic = json.dumps(c.topic, ensure_ascii=True)
        kind = json.dumps(c.message_type, ensure_ascii=True)
        hints = ", ".join(signal.candidates) or "-"
        lines.append(
            f"#{c.channel_id} {topic} {kind} | {c.window.message_count}/{c.file.message_count} in window"
            f" | type candidates: {hints} | declared: {signal.declared or '-'}"
            + (" | " + ", ".join(signal.issues) if signal.issues else "")
        )
    if review.compatibility:
        lines.extend(
            f"  {s.role.value} | {s.binding} | {s.state}" for s in review.compatibility.stages
        )
    for gap in review.gaps:
        action = {
            "insufficient_candidates": "Check recorded types or supply a custom device mapping",
            "absent": "Check the configured topic or record the missing signal",
            "unmapped": "Declare the topic in the capture target",
            "empty_window": "Check the selected time window and signal coverage",
        }[gap.reason]
        lines.append(f"Gap: {gap.role.value} {gap.topic or '-'} | {action}")
    if "unknown_domain" in review.blockers:
        lines.append("Verify the recorder clock before setting --clock system or simulation.")
    lines.extend(f"Block: {reason}" for reason in review.blockers)
    lines.extend(f"Note: {reason}" for reason in review.notes)
    if review.saved:
        lines.append("Manifest saved. Use preflight or investigate with the new JSON.")
    elif review.review_sha256:
        lines.append(
            "After review, repeat with --save <new.json> --confirm " + review.review_sha256
        )
    elif review.status == "inventory":
        lines.append(
            "Supply --target <capture-target.json> and confirm --clock system or simulation."
        )
    return "\n".join(lines)


def register(app: typer.Typer, reader: RecordingReader) -> None:
    @app.command("intake")
    def intake_command(
        recording: Path,
        target: Annotated[
            Path | None, typer.Option(help="Operator-confirmed capture-target/v1")
        ] = None,
        clock: Literal["unknown", "system", "simulation"] = "unknown",
        start_ns: Annotated[str | None, typer.Option(help="Inclusive recorder timestamp")] = None,
        end_ns: Annotated[str | None, typer.Option(help="Exclusive recorder timestamp")] = None,
        incident_id: str | None = None,
        save: Annotated[
            Path | None, typer.Option(help="New manifest next to the recording")
        ] = None,
        confirm: Annotated[str | None, typer.Option(help="Reviewed input SHA-256")] = None,
        as_json: JsonOption = False,
    ) -> None:
        """Inspect a raw MCAP, check declared roles and optionally save a pinned manifest."""
        review = intake(
            recording,
            reader,
            target_path=target,
            clock=clock,
            start_ns=start_ns,
            end_ns=end_ns,
            incident_id=incident_id,
            output=save,
            confirm=confirm,
        )
        typer.echo(review.model_dump_json() if as_json else render(review))
