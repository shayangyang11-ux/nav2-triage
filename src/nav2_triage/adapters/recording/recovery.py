"""Conservative MCAP salvage. Never search for signatures inside damaged payloads."""

import hashlib
import io
import os
import struct
import zlib
from pathlib import Path
from typing import BinaryIO

from mcap.exceptions import McapError
from mcap.opcode import Opcode
from zstandard import ZstdError

from nav2_triage.adapters.recording.scan import MAX_RECORD_BYTES, DigestStream
from nav2_triage.adapters.recording.validation import measure
from nav2_triage.application.ports import InputError
from nav2_triage.application.recovery import RecoveredData
from nav2_triage.domain.collector import CollectorTask

MAGIC = b"\x89MCAP0\r\n"
PREFIX = struct.Struct("<BQ")
DATA_END = PREFIX.pack(Opcode.DATA_END, 4)
FOOTER = PREFIX.pack(Opcode.FOOTER, 20) + bytes(20) + MAGIC
DATA_OPS = frozenset(
    (
        Opcode.HEADER,
        Opcode.CHANNEL,
        Opcode.SCHEMA,
        Opcode.MESSAGE,
        Opcode.MESSAGE_INDEX,
        Opcode.CHUNK,
        Opcode.METADATA,
    )
)


def _require(valid: bool) -> None:
    if not valid:
        raise InputError("invalid_mcap", "Unsafe or inconsistent MCAP structure")


def _stage(
    source: BinaryIO, target: BinaryIO, size: int, budget: int
) -> tuple[int, int, int, bool]:
    """Retain a contiguous prefix. Never salvage through a corrupt complete record."""
    _require(source.read(8) == MAGIC)
    target.write(MAGIC)
    crc = zlib.crc32(MAGIC)
    checked = unchecked = 0
    data_end: int | None = None
    has_crc = False
    while source.tell() < size:
        start = source.tell()
        prefix = source.read(PREFIX.size)
        if len(prefix) < PREFIX.size:
            break
        opcode, length = PREFIX.unpack(prefix)
        if length > MAX_RECORD_BYTES:
            raise InputError("record_limit", "MCAP record exceeds 64 MiB")
        if length > size - source.tell():
            break
        body = source.read(length)
        _require(len(body) == length)
        if start == 8:
            _require(opcode == Opcode.HEADER)
        if opcode == Opcode.DATA_END:
            _require(data_end is None and length == 4)
            expected = int.from_bytes(body, "little")
            _require(expected == 0 or expected == crc)
            has_crc = bool(expected)
            data_end = source.tell()
        elif data_end is None:
            _require(opcode in DATA_OPS)
            if opcode == Opcode.CHUNK:
                _require(length >= 40)
                if struct.unpack_from("<I", body, 24)[0]:
                    checked += 1
                else:
                    unchecked += 1
            crc = zlib.crc32(body, zlib.crc32(prefix, crc))
        elif opcode == Opcode.FOOTER:
            _require(length == 20)
            tail = source.read(8)
            _require(MAGIC.startswith(tail) and source.tell() == size)
            if tail == MAGIC:
                target.write(prefix + body + tail)
                return size, checked, unchecked, has_crc
            break
        else:
            _require(
                opcode
                in (
                    Opcode.SCHEMA,
                    Opcode.CHANNEL,
                    Opcode.STATISTICS,
                    Opcode.CHUNK_INDEX,
                    Opcode.METADATA_INDEX,
                    Opcode.SUMMARY_OFFSET,
                )
            )
        target.write(prefix)
        target.write(body)

    # An incomplete summary cannot be trusted. Omit the entire index and keep the data.
    retained = data_end if data_end is not None else target.tell()
    suffix = (b"" if data_end is not None else DATA_END + struct.pack("<I", crc)) + FOOTER
    if retained + len(suffix) > budget:
        raise InputError("recording_limit", "Closing the prefix would exceed the assignment")
    target.seek(retained)
    target.write(suffix)
    target.truncate()
    return retained, checked, unchecked, has_crc


def recover_mcap(source: Path, output: Path, task: CollectorTask) -> RecoveredData:
    with source.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if before.st_size > task.max_bytes:
            raise InputError("recording_limit", "Source exceeds task budget")
        try:
            with output.open("xb") as target:
                retained, checked, unchecked, has_crc = _stage(
                    stream, target, before.st_size, task.max_bytes
                )
                target.flush()
                os.fsync(target.fileno())
            with DigestStream(io.FileIO(output, "rb")) as checked_stream:
                facts = measure(checked_stream, "bag/recovered.mcap", task)
                artifact, counts = facts.artifact, facts.counts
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
        stream.seek(0)
        original = hashlib.file_digest(stream, "sha256").hexdigest()
        after = source.stat()
        if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (
            after.st_size,
            after.st_mtime_ns,
        ):
            raise InputError("capture_active", "Recording changed during recovery")
    intact = original == artifact.sha256
    return RecoveredData(
        method="sealed_copy" if intact else "rebuilt_termination",
        source_sha256=original,
        source_bytes=before.st_size,
        retained_prefix_bytes=retained,
        artifact=artifact,
        counts=counts,
        checked_chunk_crcs=checked,
        unchecked_chunks=unchecked,
        original_data_crc=has_crc,
    )
