"""Prepare, verify and recover local evidence without contacting a device."""

import json
from pathlib import Path
from typing import Annotated

import typer

from nav2_triage.application.bundles import BundleCheck, Bundles
from nav2_triage.application.collector import prepare_task
from nav2_triage.application.collector_quality import QualityReview, review_capture
from nav2_triage.application.recovery import RecoverFile, recover_capture
from nav2_triage.interfaces.commands import JsonOption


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


def register(app: typer.Typer, recover: RecoverFile | None, bundles: Bundles | None) -> None:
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
