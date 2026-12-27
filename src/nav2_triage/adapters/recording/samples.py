"""Decode a bounded subset in physical file order, retaining no raw messages."""

import hashlib
import math
import struct
from dataclasses import dataclass
from typing import Any

from mcap.exceptions import McapError
from mcap.records import Channel, Message, Schema
from mcap_ros2.decoder import DecoderFactory

from nav2_triage.adapters.recording.commands import extract_command
from nav2_triage.adapters.recording.transforms import decode_transforms
from nav2_triage.application.ports import InputError
from nav2_triage.domain.evidence import (
    Goal,
    Monitor,
    Sample,
    ScanSummary,
    SteeringCommand,
    Velocity,
)
from nav2_triage.domain.incident import InvestigationSpec, Manifest, Role
from nav2_triage.domain.motion import CommandAdapter
from nav2_triage.domain.transforms import StampedPose

MAX_SAMPLES = 10_000


def _stamp(message: object, flags: list[str]) -> str | None:
    header = getattr(message, "header", None)
    if header is None:
        return None
    stamp = getattr(header, "stamp", None)
    sec, ns = getattr(stamp, "sec", None), getattr(stamp, "nanosec", None)
    if type(sec) is not int or type(ns) is not int or not 0 <= ns < 1_000_000_000:
        flags.append("invalid_header")
        return None
    value = sec * 1_000_000_000 + ns
    if value == 0:
        flags.append("zero_header")
    return str(value)


def _velocity(message: Any, name: str, flags: list[str]) -> Velocity | None:
    if name == "geometry_msgs/msg/Twist":
        twist = message
    elif name == "geometry_msgs/msg/TwistStamped":
        twist = message.twist
    elif name == "nav_msgs/msg/Odometry":
        twist = message.twist.twist
    else:
        return None
    linear, angular = twist.linear, twist.angular
    values = (linear.x, linear.y, angular.z)
    if not all(math.isfinite(v) for v in values):
        flags.append("nonfinite_velocity")
        return None
    return Velocity(linear_x_m_s=values[0], linear_y_m_s=values[1], angular_z_rad_s=values[2])


@dataclass(frozen=True, slots=True)
class Decoded:
    header: str | None = None
    velocity: Velocity | None = None
    flags: tuple[str, ...] = ()
    goals: tuple[Goal, ...] | None = None
    monitor: Monitor | None = None
    scan: ScanSummary | None = None
    drive: SteeringCommand | None = None
    scan_frame_matches: bool | None = None
    tf_log_match: bool | None = None
    transforms: tuple[StampedPose, ...] | None = None


def _tf_log_match(message: Any, spec: InvestigationSpec) -> bool:
    # Match only the demo and Nav2 getTransform formats. Discard the exception text.
    source, target = spec.source_frame, spec.target_frame
    return bool(
        message.level in (40, 50)
        and message.name == spec.logger
        and (
            message.msg == f"Transform lookup failed from {source} to {target}"
            or message.msg.startswith(f'Failed to get "{source}"->"{target}" frame transform: ')
        )
    )


def _scan_summary(message: Any) -> ScanSummary:
    nearest: float | None = None
    valid = 0
    for ray in message.ranges:
        if math.isfinite(ray) and message.range_min <= ray <= message.range_max:
            nearest = ray if nearest is None else min(ray, nearest)
            valid += 1
    return ScanSummary(ray_count=len(message.ranges), valid_count=valid, nearest_m=nearest)


def _goals(message: Any) -> tuple[Goal, ...]:
    if len(message.status_list) > 64:
        raise ValueError("Goal array exceeds the preflight limit")
    return tuple(
        Goal(goal_id=bytes(g.goal_info.goal_id.uuid).hex(), status=g.status)
        for g in message.status_list
    )


def decode_fields(
    decoder: DecoderFactory,
    channel: Channel,
    schema: Schema | None,
    data: bytes,
    adapter: CommandAdapter | None = None,
    investigation: InvestigationSpec | None = None,
) -> Decoded:
    flags: list[str] = []
    try:
        decode = decoder.decoder_for(channel.message_encoding, schema)
        if decode is None or schema is None:
            return Decoded(flags=("unsupported",))
        message = decode(data)
        if schema.name == "tf2_msgs/msg/TFMessage":
            return Decoded(transforms=decode_transforms(message))
        if investigation and schema.name == "rcl_interfaces/msg/Log":
            return Decoded(tf_log_match=_tf_log_match(message, investigation))
        header = _stamp(message, flags)
        if adapter:
            try:
                value = extract_command(message, adapter)
            except (ValueError, TypeError, AttributeError, OverflowError):
                return Decoded(header=header, flags=(*flags, "invalid_command_fields"))
            if isinstance(value, SteeringCommand):
                return Decoded(header=header, drive=value, flags=tuple(flags))
            return Decoded(header=header, velocity=value, flags=tuple(flags))
        velocity = _velocity(message, schema.name, flags)
        monitor = None
        if schema.name == "nav2_msgs/msg/CollisionMonitorState":
            monitor = Monitor(action_type=message.action_type, polygon_name=message.polygon_name)
        return Decoded(
            header,
            velocity,
            tuple(flags),
            goals=_goals(message) if schema.name == "action_msgs/msg/GoalStatusArray" else None,
            monitor=monitor,
            scan_frame_matches=(
                message.header.frame_id == investigation.source_frame
                if investigation and schema.name == "sensor_msgs/msg/LaserScan"
                else None
            ),
            scan=_scan_summary(message) if schema.name == "sensor_msgs/msg/LaserScan" else None,
        )
    except NotImplementedError:
        return Decoded(flags=("unsupported",))
    except (
        McapError,
        ValueError,
        LookupError,
        TypeError,
        AttributeError,
        struct.error,
        EOFError,
        OverflowError,
    ):
        return Decoded(flags=("decode_error",))


class WindowCollector:
    def __init__(self, manifest: Manifest) -> None:
        profile = manifest.deployment.motion if manifest.deployment else None
        self.investigation = manifest.deployment.investigation if manifest.deployment else None
        self.adapters = {a.message_type: a for a in profile.mappings} if profile else {}
        self.topics = set(manifest.topics.values())
        query = manifest.deployment.transform_query if manifest.deployment else None
        self.static_topic = (
            manifest.topics.get(Role.TF_STATIC) if query and query.include_static_history else None
        )
        self.start = manifest.scan_start
        self.end = int(manifest.window.end_ns)
        self.samples: list[Sample] = []
        self.transform_count = 0
        self.regressions: set[int] = set()
        self._last: dict[int, int] = {}

    def observe(
        self,
        channel: Channel,
        schema: Schema | None,
        ordinal: int,
        message: Message,
        decoder: DecoderFactory,
    ) -> None:
        if channel.topic not in self.topics:
            return
        timestamp = message.log_time
        if timestamp < self._last.get(channel.id, timestamp):
            self.regressions.add(channel.id)
        self._last[channel.id] = timestamp
        static_history = (
            channel.topic == self.static_topic
            and schema is not None
            and schema.name == "tf2_msgs/msg/TFMessage"
        )
        if timestamp >= self.end or (timestamp < self.start and not static_history):
            return
        if len(self.samples) >= MAX_SAMPLES:
            raise InputError(
                "window_limit", f"More than {MAX_SAMPLES} mapped messages. Narrow the window"
            )
        decoded = decode_fields(
            decoder,
            channel,
            schema,
            message.data,
            self.adapters.get(schema.name) if schema else None,
            self.investigation,
        )
        self.transform_count += len(decoded.transforms or ())
        if self.transform_count > 32768:
            raise InputError("window_limit", "More than 32768 transforms. Narrow the window")
        self.samples.append(
            Sample(
                channel_id=channel.id,
                ordinal=ordinal,
                sequence=message.sequence,
                log_ns=str(timestamp),
                publish_ns=str(message.publish_time),
                header_ns=decoded.header,
                payload_sha256=hashlib.sha256(message.data).hexdigest(),
                velocity=decoded.velocity,
                drive=decoded.drive,
                quality_flags=decoded.flags,
                goals=decoded.goals,
                monitor=decoded.monitor,
                scan=decoded.scan,
                scan_frame_matches=decoded.scan_frame_matches,
                tf_log_match=decoded.tf_log_match,
                transforms=decoded.transforms,
            )
        )
