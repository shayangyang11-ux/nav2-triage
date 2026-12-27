"""Recover a detached interrupted capture, without inventing transport measurements."""

import hashlib
import json
import os
import re
import shutil
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from nav2_triage.application.inspect import load_document, resolve_file
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import CollectorStatus, CollectorTask, RecordedFile, fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import Count
from nav2_triage.domain.inventory import GraphTopic


class RecoveredData(Contract):
    method: Literal["sealed_copy", "rebuilt_termination"]
    source_sha256: Digest
    source_bytes: Count
    retained_prefix_bytes: Count
    artifact: RecordedFile
    counts: dict[GraphTopic, Count]
    checked_chunk_crcs: Count
    unchecked_chunks: Count
    original_data_crc: bool


class RecoveryReceipt(Contract):
    schema_version: Literal["collector-recovery/v1"] = "collector-recovery/v1"
    state: Literal["partial"] = "partial"
    device_id: str
    task_id: str
    task_sha256: Digest
    source_state: str
    source_reason: str | None
    source_status_sha256: Digest
    mode: Literal["ros2", "offline_replay"]
    data: RecoveredData
    checkpoint_counts: dict[GraphTopic, Count]


RecoverFile = Callable[[Path, Path, CollectorTask], RecoveredData]


@contextmanager
def _exclusive(root: Path) -> Generator[None]:
    if sys.platform != "linux":
        yield
        return
    import fcntl

    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise InputError(
                "capture_active", "Recorder or recovery still owns the directory"
            ) from exc
        yield
    finally:
        os.close(descriptor)


def _source(root: Path) -> Path:
    bag = root / "bag"
    if bag.is_symlink() or bag.is_junction() or not bag.is_dir():
        raise InputError("no_recording", "Expected a detached local bag directory")
    paths = list(bag.glob("*.mcap"))
    if len(paths) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]+\.mcap", paths[0].name):
        raise InputError("no_recording", "Expected one local MCAP file")
    return resolve_file(root, "bag/" + paths[0].name)


def recover_capture(
    folder: Path, task_path: Path, output: Path, recover: RecoverFile
) -> RecoveryReceipt:
    root = folder.resolve()
    if not root.is_dir() or output.resolve().is_relative_to(root):
        raise InputError(
            "invalid_path", "Select an existing capture and a separate output directory"
        )
    if output.exists() or output.is_symlink() or not output.parent.is_dir():
        raise InputError("invalid_output", "Select a new directory under an existing parent")
    task = load_document(task_path, CollectorTask)
    with _exclusive(root):
        path = resolve_file(root, "status.json")
        status = load_document(path, CollectorStatus)
        with path.open("rb") as checkpoint:
            status_digest = hashlib.sha256(checkpoint.read(65537)).hexdigest()
        if status.state in ("blocked", "completed", "partial"):
            raise InputError("not_interrupted", "Only unfinalized or failed captures are eligible")
        if (
            status.task_sha256 != fingerprint(task)
            or status.task_id != task.task_id
            or status.device_id != task.device_id
            or set(status.counts) != {c.topic for c in task.channels}
        ):
            raise InputError("assignment_mismatch", "Supply the original task for this capture")
        source = _source(root)
        size = source.stat().st_size
        if size > task.max_bytes:
            raise InputError("recording_limit", "Source exceeds task budget")
        if shutil.disk_usage(output.parent).free < size + 2**20:
            raise InputError("disk_reserve", "Insufficient space to stage the recovered copy")
        with TemporaryDirectory(dir=output.parent, prefix=".recover-") as tmp:
            staging = Path(tmp)
            (staging / "bag").mkdir()
            data = recover(source, staging / "bag/recovered.mcap", task)
            if load_document(path, CollectorStatus) != status:
                raise InputError("capture_active", "Capture changed while reading")
            result = RecoveryReceipt(
                device_id=task.device_id,
                task_id=task.task_id,
                task_sha256=status.task_sha256,
                mode=status.mode,
                source_state=status.state,
                source_reason=status.reason,
                source_status_sha256=status_digest,
                checkpoint_counts=status.counts,
                data=data,
            )
            with (staging / "recovery.json").open("x", encoding="utf-8") as stream:
                json.dump(result.model_dump(mode="json"), stream, indent=2)
                stream.write(chr(10))
                stream.flush()
                os.fsync(stream.fileno())
            try:
                output.mkdir(mode=0o700)
            except FileExistsError as exc:
                raise InputError("invalid_output", "Destination already exists") from exc
            (staging / "bag").rename(output / "bag")
            # Commit receipt last. A stranded directory without it is not published evidence.
            (staging / "recovery.json").rename(output / "recovery.json")
            return result
