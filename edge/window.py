"""Single-shot incident retention. Portable across the live and replay backends."""

import shutil
import stat
from collections import deque

from edge.collector_guard import number, require, shape
from edge.quality import HEADER_FIRST, header_ns
from edge.timing import TimingWatch

MS = 1_000_000
MIB = 1 << 20


def validate_window(config, task):
    shape(
        config,
        "schema_version pre_ms post_ms buffer_bytes max_messages reserve_bytes repeat_role repeat_ms"
        + (" silence_ms" if isinstance(config, dict) and "silence_ms" in config else ""),
    )
    require(config["schema_version"] == "collector-window/v1", "window_version")
    require(
        not (task["follow_up"] and task["follow_up"]["include_startup"]),
        "startup_requires_full_capture",
    )
    require(
        number(config["pre_ms"], 1, 3_600_000)
        and number(config["post_ms"], 1, 3_600_000)
        and config["pre_ms"] + config["post_ms"] <= task["duration_s"] * 1000,
        "invalid_window_duration",
    )
    require(
        task["max_bytes"] > 65536 + 64
        and number(config["buffer_bytes"], 1, min(128 * MIB, task["max_bytes"]))
        and number(config["max_messages"], 1, 100_000)
        and number(config["reserve_bytes"], MIB, 2**63 - 1),
        "invalid_window_budget",
    )
    role = config["repeat_role"]
    if "silence_ms" in config:
        require(
            role is not None and number(config["silence_ms"], 1, config["pre_ms"]),
            "invalid_silence_threshold",
        )
    if role is None:
        require(config["repeat_ms"] is None, "unexpected_repeat_threshold")
    else:
        require(number(config["repeat_ms"], 1, config["pre_ms"]), "invalid_repeat_threshold")
        require(
            any(c["role"] == role and c["message_type"] in HEADER_FIRST for c in task["channels"]),
            "unsupported_trigger_role",
        )


class DiskBudget:
    """Leave room for the entire outstanding MCAP budget plus control files."""

    def __init__(self, folder, budget, reserve):
        self.folder = folder
        self.budget = budget
        self.reserve = reserve
        self.next_check = 0
        self.since_check = 0
        self.low_water = None

    def check(self, tick, *, force=False):
        if not force and tick < self.next_check and self.since_check < MIB:
            return None
        try:
            allocated = 0
            for path in (self.folder / "bag").glob("*.mcap"):
                info = path.lstat()
                if stat.S_ISREG(info.st_mode):
                    allocated += min(info.st_size, getattr(info, "st_blocks", 0) * 512)
            free = shutil.disk_usage(self.folder).free
        except OSError:
            return "disk_unavailable"
        self.low_water = free if self.low_water is None else min(free, self.low_water)
        self.next_check = tick + 250 * MS
        self.since_check = 0
        if free < self.reserve + MIB + max(0, self.budget - allocated):
            return "disk_reserve"
        return None


class RollingWindow:
    """All operations are on the recorder thread. An armed queue never owns files."""

    def __init__(self, config, task, folder):
        validate_window(config, task)
        self.config = config
        self.pre = config["pre_ms"] * MS
        self.post = config["post_ms"] * MS
        self.limit = task["duration_s"] * 1000 * MS
        self.disk = DiskBudget(folder, task["max_bytes"], config["reserve_bytes"])
        self.marker = folder / "trigger"
        self.next_marker = 0
        self.watch = next(
            (c["topic"] for c in task["channels"] if c["role"] == config["repeat_role"]), None
        )
        self.timing = (
            TimingWatch(config["repeat_ms"], config.get("silence_ms")) if self.watch else None
        )
        self.trigger = self.at = None
        self.pending = deque()
        self.size = self.peak = self.seen = self.expired = self.evicted = 0
        self.last_evicted = None

    def _pop(self):
        frame = self.pending.popleft()
        self.size -= len(frame[1])
        return frame

    def _fire(self, cause, tick):
        self.at, self.trigger = tick, cause
        self.disk.next_check = 0

    def interrupt(self, tick):
        # Preserve the approved history even when losing the source was the first symptom.
        if self.at is None and self.watch is not None:
            self._fire("source_lost", tick)

    def _manual(self, tick):
        if tick < self.next_marker:
            return
        self.next_marker = tick + 50 * MS
        try:
            mode = self.marker.lstat().st_mode
        except FileNotFoundError:
            return
        if stat.S_ISREG(mode):
            self._fire("operator", tick)

    def advance(self, tick, emit):
        reason = self.disk.check(tick)
        if reason:
            return reason
        if self.at is None:
            while self.pending and self.pending[0][3] < tick - self.pre:
                self._pop()
                self.expired += 1
            self._manual(tick)
            if self.at is None and self.timing and (cause := self.timing.poll(tick)):
                self._fire(cause, tick)
        if self.at is not None:
            return self.drain(tick, emit, batch=32)
        return None

    def push(self, topic, data, stamp, tick, write):
        self.seen += 1
        if len(data) > self.config["buffer_bytes"]:
            return "frame_exceeds_buffer"
        while (
            self.size + len(data) > self.config["buffer_bytes"]
            or len(self.pending) >= self.config["max_messages"]
        ):
            if self.at is not None:
                return "window_backpressure"
            self.last_evicted = self._pop()[3]
            self.evicted += 1
        self.pending.append((topic, data, stamp, tick, write))
        self.size += len(data)
        self.peak = max(self.peak, self.size)
        if self.at is None and topic == self.watch and self.timing:
            if cause := self.timing.receive(tick, header_ns(data)):
                self._fire(cause, tick)
        return None

    def drain(self, tick, emit, *, batch=None):
        if self.at is None:
            return None
        for _ in range(len(self.pending) if batch is None else min(batch, len(self.pending))):
            reason = self.disk.check(tick)
            if reason:
                return reason
            frame = self.pending[0]
            reason = emit(*frame)
            if reason:
                return reason
            self.disk.since_check += len(frame[1])
            self._pop()
        return None

    def report(self, elapsed, stored):
        start = None if self.at is None else max(0, self.at - self.pre)
        gap = self.timing.last_arrival if self.trigger == "arrival_gap" else None
        return {
            **({"last_arrival_ns": gap} if gap is not None else {}),
            "config": self.config,
            "trigger": self.trigger,
            "trigger_elapsed_ns": self.at,
            "start_elapsed_ns": start,
            "end_elapsed_ns": None
            if self.at is None
            else min(elapsed, self.at + self.post, self.limit),
            "pre_truncated": self.at is not None
            and (
                self.at < self.pre
                or (gap is not None and gap < start)
                or (self.last_evicted is not None and self.last_evicted >= start)
            ),
            "seen": self.seen,
            "expired": self.expired,
            "evicted": self.evicted,
            "unwritten": self.seen - self.expired - self.evicted - stored,
            "peak_buffer_bytes": self.peak,
            "min_free_bytes": self.disk.low_water,
        }
