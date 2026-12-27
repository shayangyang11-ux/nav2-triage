"""Bounded per-topic observations. No ROS imports or extra subscriptions."""

import math
import struct
from collections import deque
from statistics import median

SECOND = 1_000_000_000
# These exact ROS 2 layouts start with Header.stamp. Never scan arbitrary payloads.
HEADER_FIRST = frozenset(
    {
        "geometry_msgs/msg/TwistStamped",
        "ackermann_msgs/msg/AckermannDriveStamped",
        "nav_msgs/msg/Odometry",
        "sensor_msgs/msg/LaserScan",
        "sensor_msgs/msg/PointCloud2",
        "sensor_msgs/msg/Range",
        "sensor_msgs/msg/Imu",
        "sensor_msgs/msg/Image",
        "sensor_msgs/msg/CompressedImage",
    }
)
CDR = {b"\x00\x00": struct.Struct(">iI"), b"\x00\x01": struct.Struct("<iI")}


def header_ns(data):
    layout = CDR.get(data[:2])
    if layout is None or len(data) < 12:
        return None
    sec, nsec = layout.unpack_from(data, 4)
    return sec * SECOND + nsec if nsec < SECOND else None


class Stamps:
    def __init__(self):
        self.previous = None
        self.repeats = self.regressions = self.zero = self.unreadable = 0
        self.min_delta = self.max_delta = None
        self.run_start = None
        self.run_first = self.repeat_first = self.repeat_last = None
        self.longest_repeat_ns = 0

    def add(self, data, log_ns, tick, ordinal):
        value = header_ns(data)
        if value is None or value == 0:
            if value is None:
                self.unreadable += 1
            else:
                self.zero += 1
            self.previous = None
            return
        delta = log_ns - value
        if self.min_delta is None or delta < self.min_delta:
            self.min_delta = delta
        if self.max_delta is None or delta > self.max_delta:
            self.max_delta = delta
        if self.previous == value:
            self.repeats += 1
            if tick - self.run_start >= self.longest_repeat_ns:
                self.longest_repeat_ns = tick - self.run_start
                self.repeat_first, self.repeat_last = self.run_first, ordinal
        else:
            if self.previous is not None and value < self.previous:
                self.regressions += 1
            self.run_start = tick
            self.run_first = ordinal
        self.previous = value

    def report(self):
        return {
            "zero": self.zero,
            "unreadable": self.unreadable,
            "repeats": self.repeats,
            "regressions": self.regressions,
            "longest_repeat_ns": self.longest_repeat_ns,
            "repeat_first": self.repeat_first,
            "repeat_last": self.repeat_last,
            "log_minus_header_min_ns": None if self.min_delta is None else str(self.min_delta),
            "log_minus_header_max_ns": None if self.max_delta is None else str(self.max_delta),
        }


def offered(endpoints):
    writers = [e for e in endpoints if e["direction"] == "publisher"]

    def policies(key, known):
        return sorted({e[key] if e.get(key) in known else "UNKNOWN" for e in writers})

    return {
        "reliability": policies("reliability", ("RELIABLE", "BEST_EFFORT")),
        "durability": policies("durability", ("TRANSIENT_LOCAL", "VOLATILE")),
    }


class Subscription:
    """Keep the original request even if a later graph would select a different one."""

    def __init__(self, endpoints):
        self.first = self.latest = offered(endpoints)
        self.request = {
            "depth": 10,
            "reliability": "RELIABLE"
            if self.first["reliability"] == ["RELIABLE"]
            else "BEST_EFFORT",
            "durability": "TRANSIENT_LOCAL"
            if self.first["durability"] == ["TRANSIENT_LOCAL"]
            else "VOLATILE",
        }
        self.changes = 0
        self.unknown = False
        self.incompatible = False
        self.lost = None
        self.refresh(endpoints)

    def refresh(self, endpoints):
        current = offered(endpoints)
        self.changes += int(current != self.latest)
        self.latest = current
        self.unknown |= any("UNKNOWN" in values for values in current.values())
        self.incompatible |= (
            self.request["reliability"] == "RELIABLE" and "BEST_EFFORT" in current["reliability"]
        ) or (
            self.request["durability"] == "TRANSIENT_LOCAL" and "VOLATILE" in current["durability"]
        )

    def message_lost(self, event):
        self.lost = max(self.lost or 0, event.total_count)

    def report(self):
        return {
            "requested": self.request,
            "first_offered": self.first,
            "last_offered": self.latest,
            "changes": self.changes,
            "unknown_seen": self.unknown,
            "incompatible_seen": self.incompatible,
            "reported_lost": self.lost,
        }


class ChannelQuality:
    def __init__(self, item):
        self.item = item
        self.header = Stamps() if item["message_type"] in HEADER_FIRST else None
        self.subscription = None
        self.count = self.log_regressions = 0
        self.first = self.last = self.last_log = None
        self.mean = self.m2 = 0.0
        self.maximum = self.maximum_end = None
        self.periods = deque(maxlen=31) if item["role"] in ("odometry", "observation") else None
        self.gaps = 0

    def add(self, data, log_ns, tick):
        if self.count:
            interval = tick - self.last
            # Welford's update. Before increment, count equals the new interval count.
            delta = interval - self.mean
            self.mean += delta / self.count
            self.m2 += delta * (interval - self.mean)
            if self.maximum is None or interval > self.maximum:
                self.maximum, self.maximum_end = interval, self.count + 1
            self.log_regressions += int(log_ns < self.last_log)
            if self.periods is not None and interval > 0:
                if len(self.periods) >= 5 and interval > 3 * median(self.periods):
                    self.gaps += 1
                self.periods.append(interval)
        else:
            self.first = tick
        self.count += 1
        self.last = tick
        self.last_log = log_ns
        if self.header is not None:
            self.header.add(data, log_ns, tick, self.count)

    def report(self, elapsed):
        baseline = (
            median(self.periods) if self.periods is not None and len(self.periods) >= 5 else None
        )
        span = self.last - self.first if self.count else 0
        return {
            **self.item,
            "count": self.count,
            "first_elapsed_ns": self.first,
            "last_elapsed_ns": self.last,
            "rate_hz": (self.count - 1) * SECOND / span if span else None,
            "jitter_ns": math.sqrt(max(0, self.m2) / (self.count - 1)) if self.count >= 3 else None,
            "max_interval_ns": self.maximum,
            "max_interval_end": self.maximum_end,
            "suspected_gaps": self.gaps if baseline is not None else None,
            "trailing_silence": elapsed - self.last > 3 * baseline
            if baseline is not None
            else None,
            "log_regressions": self.log_regressions,
            "header": self.header.report() if self.header is not None else None,
            "qos": self.subscription.report() if self.subscription is not None else None,
        }


class Quality:
    def __init__(self, channels):
        self.channels = {c["topic"]: ChannelQuality(c) for c in channels}
        self.previous_log = None
        self.log_regressions = 0

    def add(self, topic, data, log_ns, elapsed):
        if self.previous_log is not None and log_ns < self.previous_log:
            self.log_regressions += 1
        self.previous_log = log_ns
        self.channels[topic].add(data, log_ns, elapsed)

    def report(self, status):
        return {
            "schema_version": "collector-quality/v1",
            "mode": status["mode"],
            "task_sha256": status["task_sha256"],
            "recording_sha256": status["artifact"]["sha256"] if status["artifact"] else None,
            "elapsed_ns": status["elapsed_ns"],
            "log_regressions": self.log_regressions,
            "channels": [
                channel.report(status["elapsed_ns"]) for channel in self.channels.values()
            ],
        }
