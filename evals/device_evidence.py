"""Match the independent device sidecar to the verified NT bundle, never by filename."""

import json
from zipfile import ZipFile

from edge import collector_guard as guard
from edge.live import binding
from nav2_triage.adapters.storage.bundles import ZipBundles
from nav2_triage.application.bundles import local

FAILURES = {
    "missing_samples",
    "unsupported_channels",
    "model_unavailable",
    "queue_full",
    "deadline",
    "dispatch_failed",
    "worker_lost",
    "protocol_error",
    "startup_failed",
    "circuit_open",
    "alert_limit",
    "tap_failed",
}
MAX_NS = 2**63 - 1


def require(condition):
    guard.require(condition, "edge_evidence_mismatch")


def check_runtime(side):
    failure = side["failure"]
    require(failure is None or (isinstance(failure, str) and failure in FAILURES))
    require(guard.matches(side["model_sha256"], guard.DIGEST))
    stats = side["stats"]
    sensors = side["sensors"]
    if stats is None:
        require(
            sensors is None
            and side["version"] is None
            and side["alerts"] is None
            and failure in ("unsupported_channels", "model_unavailable")
        )
        return
    guard.shape(
        stats,
        "failure pid received accepted completed rejected abandoned queue_high_water child_cpu_ns child_peak_bytes latency_samples p95_step_ns p95_submit_to_reply_ns version digest",
    )
    guard.shape(sensors, "scans odometry invalid_headers submitted completed queue_peak failure")
    for name in (
        "pid",
        "child_cpu_ns",
        "child_peak_bytes",
        "p95_step_ns",
        "p95_submit_to_reply_ns",
    ):
        require(stats[name] is None or guard.number(stats[name], 0, MAX_NS))
    for name in (
        "received",
        "accepted",
        "completed",
        "rejected",
        "abandoned",
        "queue_high_water",
        "latency_samples",
    ):
        require(guard.number(stats[name], 0, MAX_NS))
    for name in ("scans", "odometry", "invalid_headers", "submitted", "completed", "queue_peak"):
        require(guard.number(sensors[name], 0, MAX_NS))
    require(
        stats["received"] == stats["accepted"] + stats["rejected"] == sensors["submitted"]
        and stats["accepted"] == stats["completed"] + stats["abandoned"]
        and stats["completed"] == sensors["completed"]
        and stats["queue_high_water"] == sensors["queue_peak"] <= 512
        and sensors["invalid_headers"] <= sensors["scans"]
        and stats["digest"] == side["model_sha256"]
        and side["binding"] is not None
        and stats["version"] == side["version"]
        and guard.matches(side["version"], r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
    )
    if failure:
        require(
            side["alerts"] is None
            and stats["failure"] in (None, failure)
            and sensors["failure"] in (None, failure)
        )
        return
    require(
        stats["failure"] is None
        and sensors["failure"] is None
        and stats["completed"] == stats["received"] > 0
        and sensors["odometry"] > 0
        and sensors["scans"] > sensors["invalid_headers"]
        and type(side["alerts"]) is list
        and len(side["alerts"]) <= min(512, stats["completed"])
    )
    last = 0
    for event in side["alerts"]:
        guard.shape(event, "kind at_ms")
        require(
            event["kind"] in ("header_repeated", "arrival_gap")
            and guard.number(event["at_ms"], last, side["elapsed_ns"] // 1000000)
        )
        last = event["at_ms"]


def read_pair(archive, path, pin):
    local(path)
    side = guard.read(path)
    require(guard.digest(side) == pin)
    guard.shape(
        side,
        "schema_version device_id task_sha256 mode status_sha256 recording_sha256 elapsed_ns clock binding model_sha256 version sensors failure stats alerts",
    )
    check = ZipBundles().verify(archive)
    index = check.index
    require(index.origin == "capture")
    with ZipFile(archive) as z:
        task = json.loads(z.read("task.json"))
        status = json.loads(z.read("status.json"))
        window = (
            json.loads(z.read("quality.json")).get("window")
            if "quality.json" in index.documents
            else None
        )
    require(
        side["schema_version"] == "edge-observation/v1"
        and side["clock"] == "capture_monotonic_ms"
        and side["device_id"] == index.device_id
        and side["mode"] == index.mode
        and side["task_sha256"] == index.task_sha256
        and side["status_sha256"] == guard.digest(status)
        and side["recording_sha256"] == index.recording.sha256
        and guard.number(side["elapsed_ns"], 0, MAX_NS)
        and side["elapsed_ns"] == status["elapsed_ns"]
        and side["binding"] == binding(task)
    )
    check_runtime(side)
    if not side["failure"] and not window:
        for role, name in (("observation", "scans"), ("odometry", "odometry")):
            require(side["sensors"][name] == index.counts[side["binding"][role]])
    return check, side, window


def link(case, check, side, window):
    rev = case.revisions[0]
    origin = rev.material.capture
    require(
        origin
        and origin.archive_sha256 == check.archive_sha256
        and origin.task_sha256 == side["task_sha256"]
        and origin.recording_sha256 == side["recording_sha256"]
    )
    alerts = []
    for alert in side["alerts"] or []:
        at = alert["at_ms"] * 1000000
        within = not window or (
            window["start_elapsed_ns"] is not None
            and window["start_elapsed_ns"] <= at < window["end_elapsed_ns"]
        )
        alerts.append({**alert, "within_window": within})
    return {
        "schema_version": "edge-case-link/v1",
        "case_id": case.case_id,
        "revision_id": rev.revision_id,
        "recording_sha256": origin.recording_sha256,
        "task_sha256": origin.task_sha256,
        "archive_sha256": origin.archive_sha256,
        "edge_sha256": guard.digest(side),
        "coverage": rev.material.coverage,
        "alerts": alerts if not side["failure"] else None,
    }
