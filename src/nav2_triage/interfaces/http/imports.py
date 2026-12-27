"""Upload only explicit parts. Never resolve browser-provided paths against the host."""

import shutil
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Form, Header, UploadFile

from nav2_triage.application.inspect import MAX_MANIFEST_BYTES, load_manifest, relative_parts
from nav2_triage.application.parameter_input import MAX_BYTES
from nav2_triage.application.ports import InputError
from nav2_triage.application.workbench.cases import ArchiveSource, Source, Workbench
from nav2_triage.application.workbench.contracts import (
    CaptureOrigin,
    Case,
    Contract,
    Digest,
    FieldContext,
    Label,
    Material,
    RunId,
)
from nav2_triage.application.workbench.jobs import Runtime
from nav2_triage.application.workbench.reviews import Append, check_current, verified


class Preview(Contract):
    import_id: RunId
    material: Material


class WindowRequired(Contract):
    import_id: RunId
    capture: CaptureOrigin


class Create(Contract):
    import_id: RunId
    bundle_id: Digest
    title: Label


def _copy(file: UploadFile, target: Path, limit: int | None = None) -> None:
    if file.size is None or not file.size or (limit and file.size > limit):
        raise InputError("invalid_size", "Empty or oversized file")
    if target.exists() or any(p.is_file() for p in target.parents):
        raise InputError("file_conflict", "Duplicate or conflicting references")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as out:
        shutil.copyfileobj(file.file, out, 1024 * 1024)


class Inbox:
    """One short-lived pending upload per single-user workspace."""

    def __init__(self, bench: Workbench) -> None:
        self.bench = bench
        self.lock = Lock()
        self.pending: (
            tuple[Preview | WindowRequired, TemporaryDirectory[str], float, Source] | None
        ) = None

    def _clear(self) -> None:
        if self.pending:
            self.pending[1].cleanup()
            self.pending = None

    def close(self) -> None:
        with self.lock:
            self._clear()

    def _get(self, import_id: str) -> Preview | WindowRequired:
        if self.pending and self.pending[2] < monotonic():
            self._clear()
        if not self.pending or self.pending[0].import_id != import_id:
            raise InputError("unknown_import", "Preview expired or replaced. Upload again")
        return self.pending[0]

    def _confirmed(self, key: str, bundle_id: str) -> None:
        preview = self._get(key)
        if isinstance(preview, WindowRequired):
            raise InputError("window_limit", "Select a smaller window first")
        if preview.material.bundle_id != bundle_id:
            raise InputError("snapshot_changed", "Preview does not match upload")

    def append(self, runtime: Runtime, cid: str, version: int, key: str, cmd: Append) -> Case:
        if key != cmd.import_id:
            raise InputError("key_conflict", "Use the preview ID")
        with self.lock:
            d = runtime.queue.detail(cid)
            handoff = cmd.handoff()
            for r in d.case.revisions:
                if r.revision_id == key:
                    if (
                        r.version == version + 1
                        and r.material.bundle_id == cmd.bundle_id
                        and r.relation == cmd.relation
                        and r.reason == cmd.reason.strip()
                        and r.source_run_id == cmd.source_run_id
                        and r.handoff == handoff
                    ):
                        return d.case
                    raise InputError(
                        "key_conflict", "Import already confirmed with different inputs"
                    )
            check_current(d, version, cmd.source_run_id)
            self._confirmed(key, cmd.bundle_id)
            verified(runtime, cid, cmd.source_run_id)
            assert self.pending
            case = self.bench.append(
                cid,
                version,
                self.pending[3],
                relation=cmd.relation,
                reason=cmd.reason,
                source_run_id=cmd.source_run_id,
                expected_bundle=cmd.bundle_id,
                revision_id=key,
                handoff=handoff,
            )
            self._clear()
            return case

    def routes(self) -> APIRouter:
        api = APIRouter()

        @api.post("/imports", status_code=201)
        def upload(
            manifest: UploadFile | None = None,
            recording: UploadFile | None = None,
            parameters: UploadFile | None = None,
            bundle: UploadFile | None = None,
            target: UploadFile | None = None,
            sha256: Annotated[Digest | None, Form()] = None,
        ) -> Preview | WindowRequired:
            if bundle:
                if manifest or recording or parameters:
                    raise InputError(
                        "mixed_import", "Choose a capture ZIP or separate incident files"
                    )
                with self.lock:
                    folder = TemporaryDirectory(prefix="nav2-capture-")
                    try:
                        root = Path(folder.name)
                        _copy(bundle, root / "capture.zip")
                        if target:
                            _copy(target, root / "target.json", MAX_MANIFEST_BYTES)
                        archive = ArchiveSource(
                            root / "capture.zip", root / "target.json" if target else None, sha256
                        )
                        checked = self.bench.preview_capture(archive)
                        result = (
                            WindowRequired(import_id=uuid4().hex, capture=checked)
                            if isinstance(checked, CaptureOrigin)
                            else Preview(import_id=uuid4().hex, material=checked)
                        )
                        self._clear()
                        self.pending = (result, folder, monotonic() + 900, archive)
                        return result
                    except BaseException:
                        folder.cleanup()
                        raise
            if not manifest or not recording or target or sha256:
                raise InputError(
                    "mixed_import", "Expected a manifest and recording or a capture ZIP"
                )
            with self.lock:
                folder = TemporaryDirectory(prefix="nav2-upload-")
                try:
                    root = Path(folder.name)
                    source = root / "manifest.json"
                    _copy(manifest, source, MAX_MANIFEST_BYTES)
                    spec = load_manifest(source)
                    if bool(spec.parameters) != bool(parameters):
                        raise InputError(
                            "parameters_mismatch", "Check the parameter file in the manifest"
                        )
                    for name, file, limit in (
                        (spec.recording, recording, None),
                        (spec.parameters, parameters, MAX_BYTES),
                    ):
                        if name is not None and file is not None:
                            parts = relative_parts(name)
                            if file.filename != parts[-1]:
                                raise InputError(
                                    "filename_mismatch", "Use the files named in the manifest"
                                )
                            _copy(file, root.joinpath(*parts), limit)
                    result = Preview(import_id=uuid4().hex, material=self.bench.preview(source))
                    self._clear()
                    self.pending = (result, folder, monotonic() + 900, source)
                    return result
                except BaseException:
                    folder.cleanup()
                    raise

        @api.post("/imports/{import_id}/context")
        def refine(import_id: RunId, context: FieldContext) -> Preview:
            # Replace the ticket only after successful revalidation. An old confirmation
            # must never silently accept an operator's changed window or notes.
            with self.lock:
                previous = self._get(import_id)
                assert self.pending
                _, folder, _, source = self.pending
                capture = (
                    previous.capture
                    if isinstance(previous, WindowRequired)
                    else previous.material.capture
                )
                if not isinstance(source, ArchiveSource) or not capture:
                    raise InputError("mixed_import", "Incident context requires a ZIP")
                updated = replace(source, context=context, expected_sha256=capture.archive_sha256)
                result = Preview(import_id=uuid4().hex, material=self.bench.preview(updated))
                self.pending = (result, folder, monotonic() + 900, updated)
                return result

        @api.get("/imports/{import_id}")
        def preview(import_id: RunId) -> Preview | WindowRequired:
            with self.lock:
                return self._get(import_id)

        @api.delete("/imports/{import_id}")
        def discard(import_id: RunId) -> dict[str, bool]:
            with self.lock:
                self._get(import_id)
                self._clear()
                return {"discarded": True}

        @api.post("/cases", status_code=201)
        def create(command: Create, key: Annotated[str, Header(alias="Idempotency-Key")]) -> Case:
            if command.import_id != key:
                raise InputError("key_conflict", "Use the preview ID for this command")
            with self.lock:
                try:
                    existing = self.bench.repository.get(command.import_id)
                except InputError as exc:
                    if exc.code != "unknown_case":
                        raise
                else:
                    if (
                        existing.title == command.title.strip()
                        and existing.revisions[0].material.bundle_id == command.bundle_id
                    ):
                        return existing
                    raise InputError(
                        "key_conflict", "Import already confirmed with different inputs"
                    )
                self._confirmed(command.import_id, command.bundle_id)
                assert self.pending
                case = self.bench.create(
                    self.pending[3],
                    command.title,
                    expected_bundle=command.bundle_id,
                    case_id=command.import_id,
                )
                self._clear()
                return case

        return api
