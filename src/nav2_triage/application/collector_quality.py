"""Correlate a finished capture with its original assignment before surfacing observations."""

import hashlib
from pathlib import Path
from typing import Literal

from nav2_triage.application.inspect import load_document, resolve_file
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import CollectorStatus, CollectorTask, fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.quality import ChannelQuality, CollectorQuality


class QualityReview(Contract):
    schema_version: Literal["collector-review/v1"] = "collector-review/v1"
    device_id: str
    task_id: str
    capture_state: str
    status: Literal["review", "observed"]
    findings: tuple[str, ...]
    quality: CollectorQuality


def _findings(channel: ChannelQuality) -> list[str]:
    h, q = channel.header, channel.qos
    flags = {
        "no_messages": not channel.count,
        "log_clock_regression": channel.log_regressions,
        "suspected_gap": channel.suspected_gaps,
        "trailing_silence": channel.trailing_silence,
        "header_unreadable": h and h.unreadable,
        "header_zero": h and h.zero,
        "header_repeated": h and h.repeats,
        "header_regression": h and h.regressions,
        "qos_changed": q and q.changes,
        "qos_unknown": q and q.unknown_seen,
        "qos_incompatible": q and q.incompatible_seen,
        "middleware_loss": q and q.reported_lost,
    }
    return [f"{name}:{channel.topic}" for name, present in flags.items() if present]


def review_capture(folder: Path, task_path: Path | None = None) -> QualityReview:
    root = folder.resolve()
    status = load_document(resolve_file(root, "status.json"), CollectorStatus)
    if status.state not in ("completed", "partial") or not status.quality_sha256:
        raise InputError(
            "quality_unavailable", "Expected a finalized capture with a quality report"
        )
    task = load_document(task_path or resolve_file(root, "task.json"), CollectorTask)
    quality = load_document(resolve_file(root, "quality.json"), CollectorQuality)
    result = review_documents(task, status, quality)
    if artifact := status.artifact:
        path = resolve_file(root, artifact.path)
        if artifact.bytes > task.max_bytes or path.stat().st_size != artifact.bytes:
            raise InputError("recording_mismatch", "Unexpected capture size")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != artifact.sha256:
                raise InputError("recording_mismatch", "Capture digest differs from report")
    return result


def review_documents(
    task: CollectorTask, status: CollectorStatus, quality: CollectorQuality
) -> QualityReview:
    """Cross-check the documents. The caller verifies the referenced recording separately."""
    artifact = status.artifact
    if w := quality.window:
        config = w.config
        if (
            config.pre_ms + config.post_ms > task.duration_s * 1000
            or config.buffer_bytes > task.max_bytes
            or quality.elapsed_ns > task.duration_s * 1_000_000_000
            or (task.follow_up and task.follow_up.include_startup)
            or (
                config.repeat_role is not None
                and config.repeat_role not in {c.role for c in task.channels}
            )
            or (
                status.state == "completed"
                and (
                    status.reason != "window_end"
                    or w.trigger == "source_lost"
                    or w.pre_truncated
                    or w.unwritten
                    or w.trigger_elapsed_ns is None
                    or quality.elapsed_ns != w.trigger_elapsed_ns + config.post_ms * 1_000_000
                )
            )
        ):
            raise InputError(
                "quality_mismatch", "Incident window conflicts with capture or assignment"
            )
    if (
        task.device_id != status.device_id
        or task.task_id != status.task_id
        or fingerprint(task) != status.task_sha256
        or quality.task_sha256 != status.task_sha256
        or fingerprint(quality) != status.quality_sha256
        or quality.mode != status.mode
        or quality.elapsed_ns != status.elapsed_ns
        or quality.recording_sha256 != (artifact.sha256 if artifact else None)
        or {c.topic: c.count for c in quality.channels} != status.counts
        or {(c.role, c.topic, c.message_type) for c in task.channels}
        != {(c.role, c.topic, c.message_type) for c in quality.channels}
    ):
        raise InputError("quality_mismatch", "Assignment, status and measurements disagree")
    findings: list[str] = []
    if status.state == "partial":
        findings.append("partial_capture")
        if status.reason and status.reason.startswith(("no_publisher:", "unobserved:")):
            findings.append("publisher_missing")
        elif status.reason in ("graph_unavailable", "executor_interrupted"):
            findings.append("transport_interrupted")
        if quality.window:
            if quality.window.pre_truncated:
                findings.append("pre_window_truncated")
            if quality.window.trigger is None:
                findings.append("window_not_triggered")
            if status.reason in (
                "disk_reserve",
                "disk_unavailable",
                "post_window_truncated",
                "payload_limit",
                "frame_exceeds_buffer",
                "window_backpressure",
            ):
                findings.append(status.reason)
    if w and w.trigger == "arrival_gap":
        watched = next(c for c in quality.channels if c.role == w.config.repeat_role)
        if status.state == "completed" and (
            watched.first_elapsed_ns is None
            or w.last_arrival_ns is None
            or watched.first_elapsed_ns > w.last_arrival_ns
            or watched.last_elapsed_ns is None
            or watched.last_elapsed_ns < w.last_arrival_ns
            or (
                watched.last_elapsed_ns != w.last_arrival_ns
                and (
                    watched.last_elapsed_ns < (w.trigger_elapsed_ns or 0)
                    or (watched.max_interval_ns or 0)
                    < (w.trigger_elapsed_ns or 0) - w.last_arrival_ns
                )
            )
        ):
            raise InputError("quality_mismatch", "Gap does not match the retained channel")
        findings.append(f"arrival_gap:{watched.topic}")
    if quality.log_regressions:
        findings.append("recording_clock_regression")
    if not quality.window or quality.window.trigger is not None:
        for channel in quality.channels:
            findings.extend(_findings(channel))
    return QualityReview(
        device_id=task.device_id,
        task_id=task.task_id,
        capture_state=status.state,
        status="review" if findings else "observed",
        findings=tuple(findings),
        quality=quality,
    )
