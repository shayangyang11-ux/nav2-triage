"""File and window statistics. Neither missing data nor decode failures imply zero velocity."""

import io
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path

from mcap.exceptions import McapError
from mcap.records import Channel, ChunkIndex, DataEnd, Message, Schema
from mcap_ros2.decoder import DecoderFactory
from zstandard import ZstdError

from nav2_triage.adapters.recording.parameters import decode_parameters
from nav2_triage.adapters.recording.samples import WindowCollector
from nav2_triage.adapters.recording.scan import DigestStream, records
from nav2_triage.application.ports import InputError
from nav2_triage.domain.evidence import WindowScan
from nav2_triage.domain.incident import (
    ChannelReport,
    DecodeStatus,
    Inspection,
    Manifest,
    Span,
)


@dataclass(slots=True)
class _Counts:
    count: int = 0
    first: int = 2**64
    last: int = 0

    def add(self, timestamp: int) -> None:
        self.count += 1
        self.first = min(self.first, timestamp)
        self.last = max(self.last, timestamp)

    def span(self) -> Span:
        return Span(
            message_count=self.count,
            first_ns=str(self.first) if self.count else None,
            last_ns=str(self.last) if self.count else None,
        )


@dataclass(slots=True)
class _Track:
    channel: Channel
    schema: Schema | None
    file: _Counts = field(default_factory=_Counts)
    window: _Counts = field(default_factory=_Counts)
    status: DecodeStatus = "no_sample"

    def sample(self, decoder: DecoderFactory, data: bytes) -> None:
        try:
            decode = decoder.decoder_for(self.channel.message_encoding, self.schema)
            if decode is None:
                self.status = "unsupported"
                return
            decode(data)
            self.status = "sample_ok"
        except NotImplementedError:
            self.status = "unsupported"
        except (
            McapError,
            ValueError,
            LookupError,
            TypeError,
            struct.error,
            EOFError,
            OverflowError,
        ):
            self.status = "decode_error"

    def report(self) -> ChannelReport:
        return ChannelReport(
            channel_id=self.channel.id,
            topic=self.channel.topic,
            message_type=self.schema.name if self.schema else None,
            encoding=self.channel.message_encoding,
            schema_encoding=self.schema.encoding if self.schema else None,
            decode_status=self.status,
            file=self.file.span(),
            window=self.window.span(),
        )


def _inspect(
    stream: DigestStream, manifest: Manifest, collector: WindowCollector | None
) -> Inspection:
    start, end = int(manifest.window.start_ns), int(manifest.window.end_ns)
    schemas: dict[int, Schema] = {}
    tracks: dict[int, _Track] = {}
    whole, selected = _Counts(), _Counts()
    indexed = ended = False
    decoder = DecoderFactory()
    for item in records(stream):
        if isinstance(item, Schema):
            if item.id == 0 or schemas.setdefault(item.id, item) != item:
                raise InputError("invalid_mcap", "Invalid or conflicting schema ID")
        elif isinstance(item, Channel):
            if item.schema_id and item.schema_id not in schemas:
                raise InputError("invalid_mcap", "Channel references undefined schema")
            if item.id in tracks:
                if tracks[item.id].channel != item:
                    raise InputError("invalid_mcap", "Conflicting channel ID")
                continue
            tracks[item.id] = _Track(item, schemas.get(item.schema_id))
        elif isinstance(item, Message):
            if ended or item.channel_id not in tracks:
                raise InputError("invalid_mcap", "Message outside data section or unknown channel")
            track = tracks[item.channel_id]
            if collector is not None:
                collector.observe(track.channel, track.schema, track.file.count, item, decoder)
            if not track.file.count:
                track.sample(decoder, item.data)
            whole.add(item.log_time)
            track.file.add(item.log_time)
            if start <= item.log_time < end:
                selected.add(item.log_time)
                track.window.add(item.log_time)
        elif isinstance(item, ChunkIndex):
            indexed = True
        elif isinstance(item, DataEnd):
            ended = True

    channels = [tracks[key].report() for key in sorted(tracks)]
    present = {c.topic for c in channels}
    missing = [role for role in manifest.active_roles if manifest.topics.get(role) not in present]
    warnings: list[str] = []
    if not indexed:
        warnings.append("no_chunk_index")
    if not selected.count:
        warnings.append("empty_window")
    if missing:
        warnings.append("missing_roles")
    if any(c.decode_status in ("unsupported", "decode_error") for c in channels):
        warnings.append("undecodable_channels")
    if len(present) < len(channels):
        warnings.append("duplicate_topics")
    return Inspection(
        incident_id=manifest.incident_id,
        recording_sha256=stream.digest.hexdigest(),
        size_bytes=stream.tell(),
        window=manifest.window,
        clock_domain=manifest.clock_domain,
        has_chunk_index=indexed,
        file_stats=whole.span(),
        window_stats=selected.span(),
        channels=channels,
        missing_roles=missing,
        warnings=warnings,
    )


class McapReader:
    def decode_parameters(
        self, manifest: Manifest, data: bytes, node: str
    ) -> dict[str, object] | None:
        return decode_parameters(data, node)

    def inspect(self, recording: Path, manifest: Manifest) -> Inspection:
        return self._scan(recording, manifest, None)

    def read_window(self, recording: Path, manifest: Manifest) -> WindowScan:
        collector = WindowCollector(manifest)
        summary = self._scan(recording, manifest, collector)
        return WindowScan(summary, tuple(collector.samples), frozenset(collector.regressions))

    def _scan(
        self, recording: Path, manifest: Manifest, collector: WindowCollector | None
    ) -> Inspection:
        if manifest.recording_adapter != "ros2_mcap":
            raise InputError("unsupported_recording_adapter", "Expected ros2_mcap")
        with DigestStream(io.FileIO(recording, "rb")) as stream:
            before = os.fstat(stream.fileno())
            try:
                result = _inspect(stream, manifest, collector)
            except (
                McapError,
                ValueError,
                struct.error,
                OverflowError,
                RuntimeError,
                ZstdError,
            ) as exc:
                raise InputError("invalid_mcap", "Malformed, truncated or unreadable MCAP") from exc
            after = os.fstat(stream.fileno())
            if after.st_size != result.size_bytes or before.st_mtime_ns != after.st_mtime_ns:
                raise InputError("recording_changed", "Recording changed during inspection")
            if (
                manifest.expected_recording_sha256 is not None
                and manifest.expected_recording_sha256 != result.recording_sha256
            ):
                raise InputError("recording_mismatch", "MCAP differs from the reviewed recording")
            return result
