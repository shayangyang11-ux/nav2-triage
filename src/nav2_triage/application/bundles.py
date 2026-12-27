"""Portable capture handoff. Reconstruct the index from evidence on both sides."""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, Protocol, get_args

from pydantic import Field

from nav2_triage.application.collector_quality import review_documents
from nav2_triage.application.inspect import (
    MAX_MANIFEST_BYTES,
    parse_document,
    relative_parts,
    resolve_file,
)
from nav2_triage.application.ports import InputError
from nav2_triage.application.recovery import RecoveryReceipt
from nav2_triage.domain.collector import CollectorStatus, CollectorTask, RecordedFile, fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.device import DeviceId
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import Count
from nav2_triage.domain.inventory import CaptureTarget, GraphTopic
from nav2_triage.domain.quality import CollectorQuality

DocumentName = Literal["task.json", "target.json", "status.json", "quality.json", "recovery.json"]
DOCUMENTS: tuple[DocumentName, ...] = get_args(DocumentName)


class Member(Contract):
    bytes: Annotated[int, Field(gt=0, le=MAX_MANIFEST_BYTES)]
    sha256: Digest


class BundleIndex(Contract):
    schema_version: Literal["collector-bundle/v1"] = "collector-bundle/v1"
    origin: Literal["capture", "recovery"]
    mode: Literal["ros2", "offline_replay"]
    state: Literal["completed", "partial"]
    device_id: DeviceId
    task_id: DeviceId
    task_sha256: Digest
    recording: RecordedFile
    counts: dict[GraphTopic, Count]
    documents: dict[DocumentName, Member]
    findings: tuple[str, ...]


class BundleCheck(Contract):
    schema_version: Literal["collector-bundle-check/v1"] = "collector-bundle-check/v1"
    archive_sha256: Digest
    archive_bytes: Count
    index: BundleIndex


class Bundles(Protocol):
    def export(
        self, folder: Path, output: Path, task: Path | None, target: Path | None
    ) -> BundleCheck: ...
    def verify(self, archive: Path, expected: str | None = None) -> BundleCheck: ...


@dataclass(frozen=True)
class Evidence:
    task: CollectorTask
    index: BundleIndex
    status: CollectorStatus | None


def check_target(task: CollectorTask, target: CaptureTarget) -> None:
    nodes = target.control_nodes
    if (
        fingerprint(target) != task.target_sha256
        or target.device.device_id != task.device_id
        or (nodes and nodes.domain_id not in (None, task.domain_id))
        or task.expected_publishers != (nodes.publishers if nodes else {})
        or not set(target.control_chain).issubset(c.role for c in task.channels)
        or any(
            target.topics.get(c.role) != c.topic
            or c.message_type not in target.accepted_types(c.role)
            for c in task.channels
        )
    ):
        raise InputError("target_mismatch", "Supply the target used to prepare this task")


def _check_recovery(receipt: RecoveryReceipt, task: CollectorTask) -> None:
    data = receipt.data
    sealed = data.method == "sealed_copy"
    if (
        receipt.source_state not in ("preparing", "recording", "finalizing", "failed")
        or receipt.checkpoint_counts.keys() != data.counts.keys()
        or data.artifact.path != "bag/recovered.mcap"
        or not 0 < data.retained_prefix_bytes <= data.source_bytes <= task.max_bytes
        or data.retained_prefix_bytes > data.artifact.bytes
        or sealed != (data.source_sha256 == data.artifact.sha256)
        or (sealed and not data.retained_prefix_bytes == data.source_bytes == data.artifact.bytes)
        or (not sealed and data.artifact.bytes - data.retained_prefix_bytes not in (37, 50))
    ):
        raise InputError("recovery_mismatch", "Invalid recovery provenance or recording bounds")


def describe(docs: dict[str, bytes]) -> Evidence:
    names = set(docs) - {"target.json"}
    if names not in (
        {"task.json", "status.json", "quality.json"},
        {"task.json", "status.json"},
        {"task.json", "recovery.json"},
    ):
        raise InputError("bundle_members", "Expected exactly one capture or recovery record")
    task = parse_document(docs["task.json"], CollectorTask)
    if "target.json" in docs:
        check_target(task, parse_document(docs["target.json"], CaptureTarget))
    status = None
    if "recovery.json" in docs:
        source = parse_document(docs["recovery.json"], RecoveryReceipt)
        _check_recovery(source, task)
        artifact, counts = source.data.artifact, source.data.counts
        findings = ("partial_capture", "recovered_recording", "quality_unavailable")
    else:
        status = parse_document(docs["status.json"], CollectorStatus)
        source = status
        artifact, counts = status.artifact, status.counts
        if status.state not in ("partial", "completed") or not artifact or status.window_progress:
            raise InputError("capture_unsealed", "Expected a finalized capture with an MCAP file")
        if status.quality_sha256 is not None:
            if "quality.json" not in docs:
                raise InputError("missing_quality", "The referenced quality report is missing")
            quality = parse_document(docs["quality.json"], CollectorQuality)
            findings = review_documents(task, status, quality).findings
        else:
            if "quality.json" in docs or status.reason == "window_end":
                raise InputError("quality_mismatch", "Unbound or missing window report")
            findings = (
                ("partial_capture", "quality_unavailable")
                if status.state == "partial"
                else ("quality_unavailable",)
            )
    if (
        task.device_id != source.device_id
        or task.task_id != source.task_id
        or fingerprint(task) != source.task_sha256
        or set(counts) != {c.topic for c in task.channels}
        or not any(counts.values())
        or artifact.bytes > task.max_bytes
    ):
        raise InputError("assignment_mismatch", "Assignment and recorded evidence disagree")
    relative_parts(artifact.path)
    if len(artifact.path) > 255:
        raise InputError("invalid_path", "Recording name is too long")
    index = BundleIndex(
        origin="recovery" if status is None else "capture",
        mode=source.mode,
        state="completed" if source.state == "completed" else "partial",
        device_id=task.device_id,
        task_id=task.task_id,
        task_sha256=source.task_sha256,
        recording=artifact,
        counts=counts,
        findings=findings,
        documents={
            name: Member(bytes=len(docs[name]), sha256=hashlib.sha256(docs[name]).hexdigest())
            for name in sorted(DOCUMENTS)
            if name in docs
        },
    )
    return Evidence(task, index, status)


def local(path: Path) -> None:
    if str(path).startswith(("//", "\\\\")) or path.is_symlink() or path.is_junction():
        raise InputError("invalid_path", "Expected a local path without links or junctions")


def read_source(
    folder: Path, task: Path | None, target: Path | None
) -> tuple[dict[str, bytes], Evidence, Path]:
    local(folder)
    root = folder.resolve()
    paths = {"task.json": task or resolve_file(root, "task.json")}
    if target is not None:
        paths["target.json"] = target
    for name in ("status.json", "quality.json", "recovery.json"):
        if (root / name).exists() or (root / name).is_symlink():
            paths[name] = resolve_file(root, name)
    docs: dict[str, bytes] = {}
    for name, path in paths.items():
        local(path)
        if not path.is_file():
            raise InputError("missing_file", "Missing local task or target")
        with path.open("rb") as stream:
            docs[name] = stream.read(MAX_MANIFEST_BYTES + 1)
    evidence = describe(docs)
    recording = resolve_file(root, evidence.index.recording.path)
    if recording.stat().st_size != evidence.index.recording.bytes:
        raise InputError("recording_mismatch", "Unexpected recording size")
    return docs, evidence, recording
