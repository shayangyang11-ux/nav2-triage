"""Deterministic, store-only ZIP handoff. No extraction or recursive source traversal."""

import hashlib
import os
import re
import shutil
import stat
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO
from zipfile import ZIP_STORED, BadZipFile, ZipExtFile, ZipFile, ZipInfo

from nav2_triage.adapters.recording.scan import DigestStream
from nav2_triage.adapters.recording.validation import Measurements, measure
from nav2_triage.application.bundles import (
    DOCUMENTS,
    BundleCheck,
    BundleIndex,
    describe,
    local,
    read_source,
)
from nav2_triage.application.inspect import MAX_MANIFEST_BYTES, parse_document
from nav2_triage.application.ports import InputError

INDEX = "bundle.json"
BLOCK = 1024 * 1024


def _require(ok: bool) -> None:
    if not ok:
        raise InputError("invalid_bundle", "Invalid archive layout, member list or metadata")


def _entry(name: str, size: int) -> ZipInfo:
    item = ZipInfo(name)
    item.create_system = 3
    item.external_attr = (stat.S_IFREG | 0o600) << 16
    item.file_size = size
    return item


def _write(path: Path, docs: dict[str, bytes], index: BundleIndex, recording: Path) -> None:
    manifest = (index.model_dump_json(indent=2) + "\n").encode("utf-8")
    _require(len(manifest) <= MAX_MANIFEST_BYTES)
    with path.open("xb") as output:
        with ZipFile(output, "w") as archive:
            archive.writestr(_entry(INDEX, len(manifest)), manifest)
            for name, data in sorted(docs.items()):
                archive.writestr(_entry(name, len(data)), data)
            info = _entry(index.recording.path, index.recording.bytes)
            with recording.open("rb") as source, archive.open(info, "w") as dest:
                remaining = info.file_size
                while remaining:
                    chunk = source.read(min(BLOCK, remaining))
                    if not chunk:
                        raise InputError("recording_changed", "Recording shrank during export")
                    dest.write(chunk)
                    remaining -= len(chunk)
                if source.read(1):
                    raise InputError("recording_changed", "Recording grew during export")
        output.flush()
        os.fsync(output.fileno())


def _directory(stream: BinaryIO, size: int) -> int:
    # Bound the central directory before ZipFile allocates it. No comments or split volumes.
    _require(size >= 22)
    stream.seek(-22, os.SEEK_END)
    tag, disk, volume, entries, count, length, offset, comment = struct.unpack(
        "<4s4H2IH", stream.read(22)
    )
    _require(tag == b"PK\x05\x06" and disk == volume == comment == 0 and entries == count)
    _require(4 <= count <= 6 and 0 < length <= 8192)
    stream.seek(-42, os.SEEK_END)
    if stream.read(4) == b"PK\x06\x07":
        # ZIP64 end record and locator, as emitted for large recording offsets.
        _require(size >= 98)
        stream.seek(-98, os.SEEK_END)
        end = stream.read(76)
        _require(end[:4] == b"PK\x06\x06" and end[56:60] == b"PK\x06\x07")
        n, total, length64, offset64 = struct.unpack_from("<4Q", end, 24)
        _require(n == total == count and length64 == length and offset64 + length + 98 == size)
        offset = offset64
    else:
        _require(offset + length + 22 == size)
    stream.seek(0)
    return offset


def _read(archive: ZipFile, directory: int) -> tuple[BundleIndex, Measurements]:
    members = archive.infolist()
    names = [i.filename for i in members]
    _require(4 <= len(names) <= 6 and len(set(names)) == len(names) and names[0] == INDEX)
    _require(names[1:-1] == sorted(names[1:-1]) and set(names[1:-1]) <= set(DOCUMENTS))
    cursor = 0
    for i in members:
        _require(
            i.header_offset == cursor
            and i.filename == i.orig_filename
            and i.filename.isascii()
            and not i.flag_bits
            and not i.comment
            and i.compress_type == ZIP_STORED
            and i.compress_size == i.file_size
            and stat.S_ISREG(i.external_attr >> 16)
        )
        # A stored local header is 30 bytes plus its name and optional ZIP64 size field.
        cursor += 30 + len(i.filename) + i.file_size
        if i.extract_version == 45:
            cursor += 20
    _require(cursor == directory)
    _require(all(0 < i.file_size <= MAX_MANIFEST_BYTES for i in members[:-1]))
    index = parse_document(archive.read(INDEX), BundleIndex)
    evidence = describe({name: archive.read(name) for name in names[1:-1]})
    if evidence.index != index:
        raise InputError("bundle_mismatch", "Bundle index disagrees with its evidence")
    _require(names[-1] == index.recording.path and members[-1].file_size == index.recording.bytes)
    with archive.open(members[-1]) as raw:
        if not isinstance(raw, ZipExtFile):
            raise InputError("invalid_bundle", "Unexpected archive stream")
        with DigestStream(raw) as stream:
            facts = measure(stream, index.recording.path, evidence.task)
    if facts.artifact != index.recording or facts.counts != index.counts:
        raise InputError(
            "recording_mismatch", "MCAP bytes or per-topic counts differ from the receipt"
        )
    if evidence.status and (
        facts.payload != evidence.status.payload_bytes
        or facts.first != evidence.status.first_log_ns
        or facts.last != evidence.status.last_log_ns
    ):
        raise InputError(
            "recording_mismatch", "Payload size or timestamps differ from capture status"
        )
    return index, facts


class ZipBundles:
    def export(
        self, folder: Path, output: Path, task: Path | None = None, target: Path | None = None
    ) -> BundleCheck:
        local(output)
        local(output.parent)
        if (
            output.suffix.lower() != ".zip"
            or output.exists()
            or not output.parent.is_dir()
            or output.resolve().is_relative_to(folder.resolve())
        ):
            raise InputError(
                "invalid_output", "Choose a new .zip outside the source under an existing directory"
            )
        docs, evidence, recording = read_source(folder, task, target)
        if shutil.disk_usage(output.parent).free < evidence.index.recording.bytes + BLOCK:
            raise InputError("disk_reserve", "Insufficient space for the archive")
        with TemporaryDirectory(dir=output.parent, prefix=".bundle-") as scratch:
            staged = Path(scratch) / "verified.zip"
            _write(staged, docs, evidence.index, recording)
            check = self.verify(staged)
            try:
                # Publish without replacing a racing destination. Staging is on the same volume.
                if os.name == "nt":
                    staged.rename(output)
                else:
                    os.link(staged, output)
            except FileExistsError as exc:
                raise InputError("invalid_output", "Archive already exists") from exc
            return check

    def verify(self, archive: Path, expected: str | None = None) -> BundleCheck:
        return self.inspect(archive, expected)[0]

    def inspect(
        self, archive: Path, expected: str | None = None
    ) -> tuple[BundleCheck, Measurements]:
        local(archive)
        if not archive.is_file():
            raise InputError("missing_file", "Expected a local evidence archive")
        if expected is not None and not re.fullmatch("[0-9a-f]{64}", expected):
            raise InputError("invalid_digest", "Expected a lowercase SHA-256 digest")
        with archive.open("rb") as stream:
            before = os.fstat(stream.fileno())
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if expected is not None and digest != expected:
                raise InputError("bundle_digest", "Archive differs from the supplied digest")
            try:
                directory = _directory(stream, before.st_size)
                with ZipFile(stream, "r") as opened:
                    index, facts = _read(opened, directory)
            except (
                BadZipFile,
                UnicodeError,
                struct.error,
                EOFError,
                NotImplementedError,
                ValueError,
            ) as exc:
                raise InputError(
                    "invalid_bundle", "Unreadable or corrupt evidence archive"
                ) from exc
            after = archive.stat()
            if not os.path.samestat(before, after) or (before.st_size, before.st_mtime_ns) != (
                after.st_size,
                after.st_mtime_ns,
            ):
                raise InputError("bundle_changed", "Archive changed during verification")
        return BundleCheck(archive_sha256=digest, archive_bytes=before.st_size, index=index), facts
