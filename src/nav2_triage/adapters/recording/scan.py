"""Bounded record inspection using the MCAP streaming reader, including unindexed bags."""

import hashlib
import io
import zlib
from collections.abc import Iterator
from typing import override

from mcap.records import Chunk, DataEnd, Footer, Header, McapRecord
from mcap.stream_reader import StreamReader, breakup_chunk

from nav2_triage.application.ports import InputError

MAX_RECORD_BYTES = 64 * 1024 * 1024


class DigestStream(io.BufferedReader):
    """Hash the exact bytes consumed, avoiding a separate file digest pass."""

    def __init__(self, raw: io.FileIO | io.BufferedIOBase) -> None:
        super().__init__(raw)
        self.digest = hashlib.sha256()
        self.summary_crc: int | None = None
        self._tail = b""

    @override
    def read(self, size: int | None = -1, /) -> bytes:
        if size is None or not 0 <= size <= MAX_RECORD_BYTES:
            raise InputError("record_limit", "Read exceeds the 64 MiB record budget")
        data = super().read(size)
        self.digest.update(data)
        if self.summary_crc is not None:
            # The last four bytes of the footer are the CRC itself.
            pending = self._tail + data
            self.summary_crc = zlib.crc32(pending[:-4], self.summary_crc)
            self._tail = pending[-4:]
        return data


def records(stream: DigestStream) -> Iterator[McapRecord]:
    reader = StreamReader(
        stream, emit_chunks=True, validate_crcs=True, record_size_limit=MAX_RECORD_BYTES
    )
    header = ended = footer = False
    for item in reader.records:
        if isinstance(item, Header):
            if header:
                raise InputError("invalid_mcap", "Duplicate header")
            header = True
        elif not header:
            raise InputError("invalid_mcap", "Missing MCAP header")
        if isinstance(item, DataEnd):
            if ended:
                raise InputError("invalid_mcap", "Duplicate data end")
            ended = True
            stream.summary_crc = 0
        if isinstance(item, Footer):
            if item.summary_crc and stream.summary_crc != item.summary_crc:
                raise InputError("invalid_mcap", "MCAP summary checksum mismatch")
            stream.summary_crc = None
            footer = True
        if isinstance(item, Chunk):
            if ended or item.compression not in {"", "lz4", "zstd"}:
                raise InputError("invalid_mcap", "Unexpected or unsupported chunk")
            if item.uncompressed_size > MAX_RECORD_BYTES:
                raise InputError("record_limit", "Declared chunk exceeds 64 MiB")
            yield from breakup_chunk(item, validate_crc=True)
        else:
            yield item
    if not ended or not footer or stream.read(1):
        raise InputError("invalid_mcap", "Invalid MCAP termination")
