"""Read an isolated mission capture in recording order, including raw scan payloads."""

import hashlib
import io
import math
import struct
from pathlib import Path
from typing import Any

from mcap.records import Channel, Message, Schema
from mcap_ros2.decoder import DecoderFactory

from nav2_triage.adapters.recording.scan import DigestStream, records
from nav2_triage.application.experiments.navigation import Trace
from nav2_triage.application.ports import InputError

TYPES = {
    "/bench/event": "std_msgs/msg/String",
    "/raw_scan": "sensor_msgs/msg/LaserScan",
    "/scan": "sensor_msgs/msg/LaserScan",
    "/cmd_vel": "geometry_msgs/msg/Twist",
    "/cmd_vel_smoothed": "geometry_msgs/msg/Twist",
    "/plan": "nav_msgs/msg/Path",
    "/odom": "nav_msgs/msg/Odometry",
    "/truth": "nav_msgs/msg/Odometry",
    "/collision_monitor_state": "nav2_msgs/msg/CollisionMonitorState",
}


def _xy(position: Any) -> tuple[float, float]:
    if not math.isfinite(position.x) or not math.isfinite(position.y):
        raise ValueError("Non-finite position")
    return position.x, position.y


def _append(trace: Trace, t: int, key: str, msg: Any) -> None:
    if key == "/bench/event":
        trace.events.append((t, msg.data))
    elif key == "/collision_monitor_state":
        trace.states.append((t, msg.action_type, msg.polygon_name))
    elif key == "/plan":
        if msg.poses and msg.header.frame_id == "map":
            trace.paths.append((t, _xy(msg.poses[-1].pose.position)))
    elif key in ("/odom", "/truth"):
        track = trace.odom if key == "/odom" else trace.truth
        track.append((t, _xy(msg.pose.pose.position)))
    elif key in ("/raw_scan", "/scan"):
        target = trace.raw if key == "/raw_scan" else trace.scan
        stamp = msg.header.stamp
        if (
            msg.header.frame_id != "laser"
            or len(msg.ranges) != 181
            or not any(math.isfinite(v) and msg.range_min < v < msg.range_max for v in msg.ranges)
        ):
            raise ValueError("Invalid corridor scan")
        data = struct.pack(
            "<188f",
            msg.angle_min,
            msg.angle_max,
            msg.angle_increment,
            msg.time_increment,
            msg.scan_time,
            msg.range_min,
            msg.range_max,
            *msg.ranges,
        )
        target.append(
            (t, stamp.sec * 1000 + stamp.nanosec // 1000000, hashlib.sha256(data).digest())
        )
    else:
        velocities = [abs(v) for vec in (msg.linear, msg.angular) for v in (vec.x, vec.y, vec.z)]
        if not all(math.isfinite(v) for v in velocities):
            raise ValueError("Non-finite command")
        commands = trace.output if key == "/cmd_vel" else trace.upstream
        commands.append((t, msg.linear.x, max(velocities)))


def read_mission(path: Path) -> tuple[Trace, str]:
    decoder = DecoderFactory()
    trace = Trace()
    schemas: dict[int, Schema] = {}
    channels: dict[int, Channel] = {}
    previous = count = 0
    if not 0 < path.stat().st_size <= 32 * 1024 * 1024:
        raise InputError("capture_budget", "Unexpected mission recording size")
    try:
        with DigestStream(io.FileIO(path, "r")) as stream:
            for item in records(stream):
                if isinstance(item, Schema):
                    if not item.id or schemas.setdefault(item.id, item) != item:
                        raise ValueError("Conflicting schemas")
                elif isinstance(item, Channel):
                    if (
                        item.topic not in TYPES
                        or schemas[item.schema_id].name != TYPES[item.topic]
                        or item.message_encoding != "cdr"
                        or channels.setdefault(item.id, item) != item
                        or len({v.topic for v in channels.values()}) != len(channels)
                    ):
                        raise ValueError("Unexpected mission channel")
                elif isinstance(item, Message):
                    count += 1
                    if (
                        count > 30000
                        or not previous <= item.log_time <= 120_000_000_000
                        or len(item.data) > 262144
                    ):
                        raise ValueError("Invalid mission record")
                    previous = item.log_time
                    channel = channels[item.channel_id]
                    decode = decoder.decoder_for(
                        channel.message_encoding, schemas[channel.schema_id]
                    )
                    if decode is None:
                        raise ValueError("Missing CDR decoder")
                    _append(trace, previous // 1000000, channel.topic, decode(item.data))
            if len(channels) != len(TYPES):
                raise ValueError("Missing mission channels")
            return trace, stream.digest.hexdigest()
    except Exception as exc:
        raise InputError("invalid_mission", "Cannot decode mission evidence") from exc
