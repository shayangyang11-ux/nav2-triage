"""Recorder lifecycle shared between the ROS worker and offline CDR replay."""

import hashlib
import json
import os
import sys
import time
from pathlib import Path

from edge.collector_guard import Denied, digest, require
from edge.quality import Quality
from edge.window import RollingWindow

MCAP_MAGIC = b"\x89MCAP0\r\n"
TERMINAL = ("completed", "partial", "failed", "blocked")


def persist(folder, document, name="status"):
    """A concurrent status reader sees the old or new document, never a torn JSON line."""
    temporary = folder / f".{name}.tmp"
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(document, stream, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(folder / f"{name}.json")
    if sys.platform == "linux":
        descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def sealed_file(folder, budget):
    files = list((folder / "bag").glob("*.mcap"))
    require(len(files) == 1 and not files[0].is_symlink(), "missing_or_split_recording")
    path = files[0]
    size = path.stat().st_size
    require(size <= budget, "recording_exceeds_budget")
    require(size >= 2 * len(MCAP_MAGIC) + 37, "truncated_mcap")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        require(stream.read(8) == MCAP_MAGIC, "invalid_mcap_header")
        stream.seek(-37, os.SEEK_END)
        require(stream.read(9) == b"\x02" + (20).to_bytes(8, "little"), "invalid_mcap_footer")
        stream.seek(-8, os.SEEK_END)
        require(stream.read() == MCAP_MAGIC, "truncated_mcap")
        stream.seek(0)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {
        "path": path.relative_to(folder).as_posix(),
        "bytes": size,
        "sha256": digest.hexdigest(),
    }


def initial(task, digest, mode):
    return {
        "schema_version": "collector-status/v1",
        "mode": mode,
        "device_id": task["device_id"],
        "task_id": task["task_id"],
        "task_sha256": digest,
        "state": "preparing",
        "reason": None,
        "payload_bytes": 0,
        "elapsed_ns": 0,
        "counts": {c["topic"]: 0 for c in task["channels"]},
        "first_log_ns": None,
        "last_log_ns": None,
        "artifact": None,
    }


class Session:
    """Single-threaded consumer. The duration is measured independently of ROS time."""

    def __init__(
        self,
        folder,
        task,
        digest,
        mode,
        *,
        clock=time.monotonic_ns,
        cancelled=lambda: False,
        window=None,
    ):
        self.folder = Path(folder)
        self.task = task
        self.status = initial(task, digest, mode)
        self.quality = Quality(task["channels"])
        self.window = RollingWindow(window, task, self.folder) if window is not None else None
        self.written = 0
        self.clock = clock
        self.cancelled = cancelled
        self.stop_reason = None
        self.started = None
        self.last_update = None
        self.advisory = None

    def transition(self, state, reason=None):
        self.status.update(state=state, reason=reason)
        self._checkpoint()

    def _checkpoint(self):
        if self.window and self.status["state"] == "recording":
            self.status["window_progress"] = {
                "phase": "armed" if self.window.at is None else "triggered",
                "seen": self.window.seen,
                "buffered_messages": len(self.window.pending),
                "buffered_bytes": self.window.size,
            }
        else:
            self.status.pop("window_progress", None)
        persist(self.folder, self.status)
        if self.advisory and self.status["state"] == "recording":
            try:
                # Transient telemetry is replaceable. Avoid an extra fsync on the ROS executor.
                temp = self.folder / ".edge-health.tmp"
                temp.write_text(
                    json.dumps(self.advisory.heartbeat(), sort_keys=True) + "\n", encoding="utf-8"
                )
                temp.replace(self.folder / "edge-health.json")
            except (OSError, ValueError):
                pass

    def stop(self, reason):
        if self.stop_reason is None:
            self.stop_reason = reason

    def disconnect(self, reason):
        if self.active():
            if self.window:
                self.window.interrupt(self.status["elapsed_ns"])
            self.stop(reason)

    def active(self):
        if self.stop_reason is not None or self.started is None:
            return False
        now = self.clock()
        elapsed = now - self.started
        if self.window:
            elapsed = min(elapsed, self.window.limit)
            if self.window.at is not None:
                elapsed = min(elapsed, self.window.at + self.window.post)
        self.status["elapsed_ns"] = elapsed
        if self.cancelled():
            self.stop("operator_stop")
        elif (
            self.window
            and self.window.at is not None
            and elapsed >= self.window.at + self.window.post
        ):
            self.stop("window_end")
        elif elapsed >= self.task["duration_s"] * 1_000_000_000:
            self.stop("duration_limit")
        elif self.window:
            reason = self.window.advance(elapsed, self._commit)
            if reason:
                self.stop(reason)
        if self.advisory and not self.stop_reason:
            self.advisory.hook("poll", elapsed)
        if not self.stop_reason and now - self.last_update >= 1_000_000_000:
            self.last_update = now
            self._checkpoint()
        return self.stop_reason is None

    def accept(self, topic, data, stamp_ns, write):
        if not self.active():
            return
        counts = self.status["counts"]
        require(topic in counts, "unexpected_topic")
        require(type(data) is bytes and len(data) > 0, "invalid_payload")
        require(type(stamp_ns) is int and 0 <= stamp_ns < 2**63, "invalid_log_time")
        elapsed = self.status["elapsed_ns"]
        if self.window:
            reason = self.window.push(topic, data, stamp_ns, elapsed, write)
            if not reason and self.window.at is not None:
                reason = self.window.drain(elapsed, self._commit, batch=32)
        else:
            reason = self._commit(topic, data, stamp_ns, elapsed, write)
        if self.advisory:
            self.advisory.hook("observe", topic, data, elapsed)
        if reason:
            self.stop(reason)

    def _commit(self, topic, data, stamp_ns, elapsed, write):
        counts = self.status["counts"]
        total = self.status["payload_bytes"] + len(data)
        overhead = 65536 + 64 * (self.written + 1) if self.window else 0
        if total + overhead > self.task["max_bytes"]:
            return "payload_limit"
        write(topic, data, stamp_ns)
        counts[topic] += 1
        self.written += 1
        self.quality.add(topic, data, stamp_ns, elapsed)
        self.status["payload_bytes"] = total
        if self.status["first_log_ns"] is None:
            self.status["first_log_ns"] = str(stamp_ns)
        self.status["last_log_ns"] = str(stamp_ns)
        return None

    def _close_window(self):
        window = self.window
        if window.at is None:
            if self.stop_reason in ("duration_limit", "replay_end"):
                self.stop_reason = "window_not_triggered"
            return
        if self.stop_reason in ("disk_reserve", "disk_unavailable", "payload_limit"):
            return
        elapsed = self.status["elapsed_ns"]
        reason = window.disk.check(elapsed, force=True) or window.drain(elapsed, self._commit)
        if reason:
            self.stop_reason = reason
        elif self.stop_reason == "window_end":
            if window.report(elapsed, self.written)["pre_truncated"]:
                self.stop_reason = "pre_window_truncated"
        elif self.stop_reason in ("duration_limit", "replay_end"):
            self.stop_reason = "post_window_truncated"

    def finish(self, state, reason):
        report = self.quality.report(self.status)
        if self.window:
            report["window"] = self.window.report(self.status["elapsed_ns"], self.written)
        try:
            persist(self.folder, report, "quality")
        except OSError:
            # Preserve the sealed recording and the original stop reason on partial runs.
            self.transition("partial", "quality_write_failed" if state == "completed" else reason)
            return
        self.status["quality_sha256"] = digest(report)
        self.transition(state, reason)

    def run(self, backend):
        """Backend must close before a file can appear as a completed artifact."""
        try:
            self.transition("preparing")
            if self.window:
                reason = self.window.disk.check(0, force=True)
                if reason:
                    raise Denied(reason)
            with backend as source:
                self.started = self.last_update = self.clock()
                if self.cancelled():
                    self.stop("operator_stop")
                else:
                    self.transition("recording")
                    source.pump(self)
                require(self.stop_reason is not None, "unexpected_recorder_exit")
                self.transition("finalizing", self.stop_reason)
                if self.window:
                    self._close_window()
            counts = self.status["counts"]
            if not any(counts.values()):
                self.finish(
                    "partial",
                    "no_messages"
                    if self.stop_reason in ("duration_limit", "window_end")
                    else self.stop_reason,
                )
                return self.status
            artifact = sealed_file(self.folder, self.task["max_bytes"])
            state = "completed"
            if self.stop_reason not in ("duration_limit", "replay_end", "window_end"):
                state = "partial"
            elif not all(counts.values()):
                state = "partial"
                self.stop_reason = "missing_channels"
            self.status["artifact"] = artifact
            self.finish(state, self.stop_reason)
        except Denied as exc:
            self.status["artifact"] = None
            self.transition("blocked" if self.started is None else "failed", str(exc))
        except Exception as exc:
            self.status["artifact"] = None
            self.transition("failed", type(exc).__name__)
        return self.status
