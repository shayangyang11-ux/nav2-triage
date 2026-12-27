"""Single-pass validation shared by interruption recovery and portable archives."""

import struct
from dataclasses import dataclass

from mcap.exceptions import McapError
from mcap.records import Channel, DataEnd, Header, Message, Schema
from zstandard import ZstdError

from nav2_triage.adapters.recording.scan import DigestStream, records
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import CollectorTask, RecordedFile


@dataclass(frozen=True)
class Measurements:
    artifact: RecordedFile
    counts: dict[str, int]
    payload: int
    first: str | None
    last: str | None
    earliest: int
    latest: int


def _require(valid: bool) -> None:
    if not valid:
        raise InputError("invalid_mcap", "MCAP stream conflicts with the capture task")


def measure(stream: DigestStream, name: str, task: CollectorTask) -> Measurements:
    try:
        return _measure(stream, name, task)
    except (
        McapError,
        ValueError,
        struct.error,
        OverflowError,
        RuntimeError,
        ZstdError,
        EOFError,
    ) as exc:
        raise InputError("invalid_mcap", "MCAP record or checksum failed verification") from exc


def _measure(stream: DigestStream, name: str, task: CollectorTask) -> Measurements:
    payload = 0
    first = last = None
    earliest, latest = 2**64, 0
    allowed = {c.topic: c.message_type for c in task.channels}
    counts = dict.fromkeys(allowed, 0)
    schemas: dict[int, Schema] = {}
    channels: dict[int, Channel] = {}
    ended = False
    for item in records(stream):
        if isinstance(item, Header):
            _require(item.profile == "ros2")
        elif isinstance(item, Schema):
            _require(item.id != 0 and schemas.setdefault(item.id, item) == item)
            _require(item.encoding in ("ros2msg", "ros2idl") and item.name in allowed.values())
        elif isinstance(item, Channel):
            if item.topic not in allowed or item.message_encoding != "cdr":
                raise InputError("channel_denied", "Unexpected topic or encoding in capture")
            _require(
                item.schema_id in schemas and schemas[item.schema_id].name == allowed[item.topic]
            )
            _require(channels.setdefault(item.id, item) == item)
        elif isinstance(item, DataEnd):
            ended = True
        elif isinstance(item, Message):
            _require(not ended and item.channel_id in channels and bool(item.data))
            counts[channels[item.channel_id].topic] += 1
            payload += len(item.data)
            if first is None:
                first = str(item.log_time)
            last = str(item.log_time)
            earliest = min(earliest, item.log_time)
            latest = max(latest, item.log_time)
    if not any(counts.values()):
        raise InputError("no_complete_messages", "No complete messages in recording")
    artifact = RecordedFile(path=name, bytes=stream.tell(), sha256=stream.digest.hexdigest())
    return Measurements(artifact, counts, payload, first, last, earliest, latest)
