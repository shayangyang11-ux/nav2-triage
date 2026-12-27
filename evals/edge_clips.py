"""Export approved ROS channels from a verified mission, then reopen via NT preflight."""

import io
import json
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from mcap.records import Channel, Message, Schema
from mcap.writer import CompressionType, Writer

from edge.episodes import Interval
from edge.timing import MS
from nav2_triage.adapters.recording.mcap import McapReader
from nav2_triage.adapters.recording.scan import DigestStream, records
from nav2_triage.application.preflight import preflight
from nav2_triage.domain.incident import Manifest

# The corridor exposes the last command before the monitor, not the controller's raw command.
TOPICS = {
    "upstream": "/cmd_vel_smoothed",
    "output": "/cmd_vel",
    "odometry": "/odom",
    "observation": "/scan",
    "monitor": "/collision_monitor_state",
}


class Full(Exception):
    pass


class LimitedBuffer(io.BytesIO):
    def __init__(self, limit):
        super().__init__()
        self.limit = limit

    def write(self, data):
        if self.tell() + len(data) > self.limit:
            raise Full
        return super().write(data)


def serialize(messages, limit):
    buf = LimitedBuffer(limit)
    writer = Writer(
        buf, compression=CompressionType.NONE, use_chunking=False, enable_data_crcs=True
    )
    writer.start(profile="ros2", library="nav2-triage edge replay v1")
    channels = {}
    for schema, channel, msg in messages:
        if channel.id not in channels:
            sid = writer.register_schema(schema.name, schema.encoding, schema.data)
            channels[channel.id] = writer.register_channel(
                channel.topic, channel.message_encoding, sid, channel.metadata
            )
        writer.add_message(
            channels[channel.id], msg.log_time, msg.data, msg.publish_time, msg.sequence
        )
    writer.finish()
    return buf.getvalue()


def segments(source, expected, windows):
    """Read once in recorded order. No event channel or simulator ground truth in output."""
    index = 0
    schemas = {}
    channels = {}
    messages = []
    with DigestStream(io.FileIO(source, "r")) as stream:
        for item in records(stream):
            if isinstance(item, Schema):
                schemas[item.id] = item
            elif isinstance(item, Channel):
                channels[item.id] = item
            elif isinstance(item, Message):
                while index < len(windows) and item.log_time >= windows[index].end_ms * MS:
                    yield index, messages
                    index += 1
                    messages = []
                if index < len(windows) and item.log_time >= windows[index].start_ms * MS:
                    channel = channels[item.channel_id]
                    if channel.topic in TOPICS.values():
                        messages.append((schemas[channel.schema_id], channel, item))
        if stream.digest.hexdigest() != expected:
            raise ValueError("Mission changed during extraction")
    while index < len(windows):
        yield index, messages
        index += 1
        messages = []


def manifest(identity, window: Interval, index):
    return Manifest.model_validate_json(
        json.dumps(
            {
                "schema_version": "1",
                "incident_id": f"edge-{identity['recording_sha256'][:16]}-{index + 1}",
                "recording": "incident.mcap",
                "window": {
                    "start_ns": str(window.start_ms * MS),
                    "end_ns": str(window.end_ms * MS),
                },
                "clock_domain": "simulation",
                "role_clocks": {
                    "observation": {
                        "domain": "simulation",
                        "source": "recorder",
                        "header_on_log_clock": True,
                    }
                },
                "deployment": {
                    "control_chain": ["upstream", "output", "odometry"],
                    "config_id": "corridor-" + identity["params_sha256"][:16],
                    "source_timeout_ns": str(identity["timeout_ms"] * MS),
                },
                "topics": TOPICS,
            }
        )
    )


def artifact(path: Path, data: bytes, verify: bool):
    if verify:
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size != len(data)
            or path.read_bytes() != data
        ):
            raise ValueError(f"Evidence mismatch: {path.name}")
    else:
        with path.open("xb") as stream:
            stream.write(data)


def export_clips(source, identity, windows, limit, folder, verify):
    if verify:
        if folder.is_symlink() or folder.is_junction() or not folder.is_dir():
            raise ValueError("Missing or linked recording directory")
        return _process(source, identity, windows, limit, folder, True)
    # The mission digest is final only when the source stream is exhausted.
    # Stage on the same volume so no episode is exposed under its final name early.
    with TemporaryDirectory(dir=folder.parent) as tmp:
        staging = Path(tmp) / "pending"
        staging.mkdir()
        result = _process(source, identity, windows, limit, staging, False)
        if folder.exists() or folder.is_symlink() or folder.is_junction():
            raise FileExistsError(folder)
        staging.rename(folder)
        return result


def _process(source, identity, windows, limit, folder, verify):
    result = []
    remaining = limit
    for i, messages in segments(source, identity["recording_sha256"], windows):
        item = {**asdict(windows[i]), "index": i, "bytes": 0, "messages": 0}
        result.append(item)
        if not messages:
            item["status"] = "empty"
            continue
        try:
            raw = serialize(messages, remaining)
        except Full:
            item["status"] = "byte_limit"
            continue
        directory = folder / f"episode-{i + 1}"
        if verify:
            if (
                directory.is_symlink()
                or directory.is_junction()
                or not directory.is_dir()
                or {p.name for p in directory.iterdir()} != {"incident.json", "incident.mcap"}
            ):
                raise ValueError("Missing or linked episode")
        else:
            directory.mkdir(parents=True, exist_ok=False)
        doc = manifest(identity, windows[i], i)
        text = (doc.model_dump_json(indent=2) + "\n").encode()
        artifact(directory / "incident.mcap", raw, verify)
        artifact(directory / "incident.json", text, verify)
        snap = preflight(directory / "incident.json", McapReader())
        if snap.recording_sha256 != sha256(raw).hexdigest() or len(snap.evidence) != len(messages):
            raise ValueError("Retained messages did not round-trip")
        responses = []
        scans = []
        for e, (_, channel, msg) in zip(snap.evidence, messages, strict=True):
            s = e.sample
            if (e.topic, int(s.log_ns), int(s.publish_ns), s.sequence, s.payload_sha256) != (
                channel.topic,
                msg.log_time,
                msg.publish_time,
                msg.sequence,
                sha256(msg.data).hexdigest(),
            ):
                raise ValueError("Retained sample differs from original")
            if (
                s.monitor
                and s.monitor.action_type == 1
                and s.monitor.polygon_name == "invalid source"
            ):
                responses.append(int(s.log_ns) // MS)
            if s.scan:
                scans.append(int(s.log_ns) // MS)
        remaining -= len(raw)
        item.update(
            status="saved",
            bytes=len(raw),
            messages=len(messages),
            recording_sha256=snap.recording_sha256,
            manifest_sha256=sha256(text).hexdigest(),
            input_sha256=snap.input_sha256,
            preflight=snap.status,
            warnings=snap.warnings,
            responses_ms=responses,
            first_scan_ms=min(scans, default=None),
        )
    expected = {f"episode-{c['index'] + 1}" for c in result if c["status"] == "saved"}
    if {p.name for p in folder.iterdir()} != expected:
        raise ValueError("Unexpected episode in recording directory")
    return result
