"""Optional advisory sensor tap. No ROS graph access, no MCAP writes or control interface."""

from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from time import monotonic_ns

from edge.collector_guard import digest
from edge.quality import header_ns
from edge.recording import persist
from edge.runtime import Budget, Runtime
from edge.sensing import Tick

MS = 1_000_000


@dataclass(frozen=True)
class Selection:
    path: Path
    pin: str


def binding(task):
    channels = {item["role"]: item for item in task["channels"]}
    names = {}
    for role, required in (
        ("observation", "sensor_msgs/msg/LaserScan"),
        ("odometry", "nav_msgs/msg/Odometry"),
    ):
        item = channels.get(role)
        if item is None or item["message_type"] != required:
            return None
        names[role] = item["topic"]
    return names


class SensorTap:
    """Use monotonic receipt time. Do not backfill polls after an executor stall."""

    def __init__(self, names, stream):
        self.names, self.stream = names, stream
        self.scans = self.peers = self.invalid = 0
        self.previous = self.peer = self.last_poll = None
        self.next_poll = None
        self.last_scan = None
        self.failure = None

    def _offer(self, at, stamp):
        reference = self.previous if self.peer == at else self.peer
        if not self.stream.offer(Tick(at, stamp, reference)):
            self.failure = self.stream.failure or "dispatch_failed"

    def poll(self, elapsed_ns):
        at = elapsed_ns // MS
        if self.next_poll is not None and at >= self.next_poll and not self.failure:
            self._offer(at, None)
            self.last_poll = at
            self.next_poll = at + 100

    def observe(self, topic, data, elapsed_ns):
        at = elapsed_ns // MS
        if topic == self.names["odometry"]:
            self.peers += 1
            if at != self.peer:
                self.previous, self.peer = self.peer, at
        elif topic == self.names["observation"]:
            self.last_scan = at
            self.scans += 1
            stamp = header_ns(data)
            if stamp is None or stamp <= 0:
                self.invalid += 1
                stamp = 0
            if not self.failure:
                if self.last_poll != at:
                    self._offer(at, None)
                    self.last_poll = at
                self._offer(at, stamp // MS)
                self.next_poll = at + 100

    def snapshot(self):
        s = self.stream
        return {
            "scans": self.scans,
            "odometry": self.peers,
            "invalid_headers": self.invalid,
            "submitted": s.received,
            "completed": s.completed,
            "queue_peak": s.high_water,
            "failure": self.failure or s.failure,
        }


class Advisory:
    def __init__(self, session, selection):
        self.session = session
        self.selection = selection
        self.names = binding(session.task)
        self.tap = None
        self.reason = None
        self.stack = ExitStack()

    def start(self):
        if self.names is None:
            self.reason = "unsupported_channels"
            return
        try:
            # Leave ample room for the collector supervisor's startup and shutdown budgets.
            self.runtime = self.stack.enter_context(Runtime(Budget(startup_ms=5000)))
            self.runtime.switch(self.selection.path, self.selection.pin)
            self.tap = SensorTap(self.names, self.runtime.begin())
        except Exception:
            self.reason = "model_unavailable"

    def hook(self, method, *args):
        if self.tap is not None and not self.reason:
            try:
                getattr(self.tap, method)(*args)
            except Exception:
                self.reason = "tap_failed"

    def heartbeat(self):
        status = self.session.status
        state = self.tap.snapshot() if self.tap else {}
        now = status["elapsed_ns"] // MS
        ages = {}
        if self.tap:
            for role, arrival in (("observation", self.tap.last_scan), ("odometry", self.tap.peer)):
                ages[role] = None if arrival is None else now - arrival
        return {
            "schema_version": "edge-health/v1",
            "heartbeat_monotonic_ns": monotonic_ns(),
            "age_ms": ages,
            "device_id": status["device_id"],
            "task_sha256": status["task_sha256"],
            "elapsed_ns": status["elapsed_ns"],
            "capture": status["state"],
            "sensors": state,
            "failure": self.reason or state.get("failure"),
        }

    def finish(self):
        stats = alerts = version = None
        status = self.session.status
        if self.tap:
            stats = self.runtime.finish()
            version = stats["version"]
            self.reason = self.reason or self.tap.failure or stats["failure"]
            if not self.reason and (not self.tap.peers or self.tap.scans == self.tap.invalid):
                self.reason = "missing_samples"
            if not self.reason:
                alerts = [{"kind": kind, "at_ms": at} for kind, at in self.tap.stream.alerts]
        artifact = status["artifact"]
        return {
            "schema_version": "edge-observation/v1",
            "device_id": status["device_id"],
            "task_sha256": status["task_sha256"],
            "mode": status["mode"],
            "status_sha256": digest(status),
            "recording_sha256": artifact["sha256"] if artifact else None,
            "elapsed_ns": status["elapsed_ns"],
            "clock": "capture_monotonic_ms",
            "binding": self.names,
            "model_sha256": self.selection.pin,
            "version": version,
            "sensors": self.tap.snapshot() if self.tap else None,
            "failure": self.reason,
            "stats": stats,
            "alerts": alerts,
        }


def run_capture(session, backend, selection=None):
    if selection is None:
        return session.run(backend)
    advisory = Advisory(session, selection)
    with advisory.stack:
        advisory.start()
        session.advisory = advisory
        try:
            status = session.run(backend)
        finally:
            session.advisory = None
        # Only publish advisory results after the recorder has finalized its own status.
        try:
            result = advisory.finish()
            persist(session.folder, result, "edge")
            persist(session.folder, advisory.heartbeat(), "edge-health")
        except (OSError, ValueError, RuntimeError):
            # The absent sidecar is not evidence of a healthy runtime.
            pass
        return status
