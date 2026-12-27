"""Local content-addressed bundles. Copy only files named by the frozen manifest."""

import hashlib
import os
import shutil
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from nav2_triage.adapters.storage.bundles import ZipBundles
from nav2_triage.application.inspect import (
    MAX_MANIFEST_BYTES,
    load_document,
    load_manifest,
    parse_document,
    resolve_file,
)
from nav2_triage.application.parameter_input import MAX_BYTES
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.capture import investigation_input
from nav2_triage.application.workbench.cases import ArchiveSource, Package, Source
from nav2_triage.domain.cases import CaptureOrigin, Material
from nav2_triage.domain.collector import CollectorTask
from nav2_triage.domain.inventory import CaptureTarget

_MANIFEST = "manifest.json"
_CHUNK = 1024 * 1024


def _local(path: Path) -> None:
    if str(path).startswith(("//", "\\\\")) or path.is_symlink() or path.is_junction():
        raise InputError("invalid_path", "Expected a local path without links or junctions")


def _transfer(source: Path, target: Path | None, limit: int | None = None) -> tuple[str, int]:
    size = source.stat().st_size
    if limit is not None and size > limit:
        raise InputError("file_too_large", "Manifest or parameter file exceeds its size limit")
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(target.parent).free < size:
            raise StoreError("disk_full", "Insufficient space for a managed copy")
    digest = hashlib.sha256()
    count = 0
    with source.open("rb") as stream:
        output = target.open("xb") if target else None
        try:
            while chunk := stream.read(_CHUNK):
                count += len(chunk)
                if count > size:
                    raise InputError("snapshot_changed", "Source grew during import")
                digest.update(chunk)
                if output:
                    output.write(chunk)
            if count != size:
                raise InputError("snapshot_changed", "Source shrank during import")
            if output:
                output.flush()
                os.fsync(output.fileno())
        finally:
            if output:
                output.close()
    return digest.hexdigest(), count


def _stage_archive(source: ArchiveSource, folder: Path) -> Package:
    # Verify an isolated, byte-for-byte snapshot. Never extract user-provided names.
    _local(source.path)
    if not source.path.is_file():
        raise InputError("missing_file", "Expected a local capture ZIP")
    archive = folder / "capture.zip"
    digest, size = _transfer(source.path, archive)
    check, facts = ZipBundles().inspect(archive, source.expected_sha256 or digest)
    index = check.index
    if shutil.disk_usage(folder).free < index.recording.bytes + 1024 * 1024:
        raise StoreError("disk_full", "Insufficient space for the investigation copy")
    external = None
    with ZipFile(archive) as z:
        task = parse_document(z.read("task.json"), CollectorTask)
        if "target.json" in index.documents:
            if source.target:
                raise InputError("duplicate_target", "Target is already included in the archive")
            target = parse_document(z.read("target.json"), CaptureTarget)
        elif source.target:
            _local(source.target)
            if not source.target.is_file():
                raise InputError("missing_file", "Expected a local target file")
            external, length = _transfer(source.target, folder / "target.json", MAX_MANIFEST_BYTES)
            size += length
            target = load_document(folder / "target.json", CaptureTarget)
        else:
            raise InputError("missing_target", "Select the original target for this capture")
        spec, origin = investigation_input(
            check, task, target, external, facts.earliest, facts.latest, source.context
        )
        recording = folder / spec.recording
        with z.open(index.recording.path) as data, recording.open("xb") as out:
            shutil.copyfileobj(data, out, _CHUNK)
            out.flush()
            os.fsync(out.fileno())
    manifest = folder / _MANIFEST
    raw = (spec.model_dump_json(indent=2) + chr(10)).encode("utf-8")
    with manifest.open("xb") as out:
        out.write(raw)
        out.flush()
        os.fsync(out.fileno())
    return Package(
        manifest,
        hashlib.sha256(raw).hexdigest(),
        index.recording.sha256,
        None,
        size + len(raw) + index.recording.bytes,
        origin,
        task.channels,
    )


def _package(source: Path, dest: Path | None, capture: CaptureOrigin | None = None) -> Package:
    _local(source)
    if not source.is_file():
        raise InputError("missing_manifest", "Expected a local manifest")
    root = source.resolve().parent
    target = dest / _MANIFEST if dest else None
    manifest_hash, size = _transfer(source, target, MAX_MANIFEST_BYTES)
    manifest = load_manifest(target or source)
    names = {PureWindowsPath(_MANIFEST), PureWindowsPath(source.name)}

    def copy_reference(name: str, limit: int | None = None) -> str:
        nonlocal size
        path = resolve_file(root, name)
        relative = PureWindowsPath(name)
        if any(relative == p or p in relative.parents or relative in p.parents for p in names):
            raise InputError("file_conflict", "Manifest and data file names must be distinct")
        names.add(relative)
        digest, length = _transfer(path, dest.joinpath(*relative.parts) if dest else None, limit)
        size += length
        return digest

    recording = copy_reference(manifest.recording)
    parameters = copy_reference(manifest.parameters, MAX_BYTES) if manifest.parameters else None
    if capture:
        if manifest.recording != "recording.mcap" or manifest.parameters is not None:
            raise InputError("corrupt_material", "Unexpected capture references")
        if copy_reference("capture.zip") != capture.archive_sha256:
            raise InputError("corrupt_material", "Capture archive changed")
        if (
            capture.external_target_sha256
            and copy_reference("target.json", MAX_MANIFEST_BYTES) != capture.external_target_sha256
        ):
            raise InputError("corrupt_material", "Capture target changed")
    return Package(target or source, manifest_hash, recording, parameters, size, capture)


def _verify(package: Package, material: Material) -> None:
    if (
        package.bundle_id,
        package.manifest_sha256,
        package.recording_sha256,
        package.parameters_sha256,
        package.size_bytes,
    ) != (
        material.bundle_id,
        material.manifest_sha256,
        material.recording_sha256,
        material.parameters_sha256,
        material.size_bytes,
    ):
        raise StoreError("corrupt_material", "Managed files do not match their recorded digests")


class LocalPackages:
    def __init__(self, database: Path) -> None:
        self.root = database.with_name(database.name + ".assets")

    @contextmanager
    def stage(self, source: Source) -> Generator[Package]:
        _local(self.root)
        self.root.mkdir(mode=0o700, exist_ok=True)
        with TemporaryDirectory(dir=self.root, prefix=".import-") as scratch:
            folder = Path(scratch) / "bundle"
            folder.mkdir(mode=0o700)
            if isinstance(source, Path) and source.suffix.lower() == ".zip":
                source = ArchiveSource(source)
            if isinstance(source, ArchiveSource):
                yield _stage_archive(source, folder)
            else:
                yield _package(source, folder)

    def _manifest(self, bundle_id: str) -> Path:
        _local(self.root)
        folder = self.root / bundle_id
        _local(folder)
        return folder / _MANIFEST

    def publish(self, package: Package) -> None:
        target = self._manifest(package.bundle_id)
        if target.parent.exists():
            # A prior import or a crash between rename and commit may have published it.
            if _package(target, None, package.capture).bundle_id != package.bundle_id:
                raise StoreError("corrupt_material", "Existing managed copy failed verification")
            return
        package.manifest.parent.rename(target.parent)

    def inspect(self, material: Material) -> Package:
        try:
            package = _package(self._manifest(material.bundle_id), None, material.capture)
        except (InputError, OSError) as exc:
            raise StoreError("corrupt_material", "Managed files are missing or unreadable") from exc
        _verify(package, material)
        return package

    def export(self, material: Material, destination: Path) -> None:
        _local(destination)
        if destination.exists():
            raise InputError("destination_exists", "Choose a new export directory")
        if destination.resolve().is_relative_to(self.root.resolve()):
            raise InputError("invalid_path", "Export outside the managed directory")
        with TemporaryDirectory(dir=destination.parent) as scratch:
            folder = Path(scratch) / "export"
            folder.mkdir(mode=0o700)
            try:
                copied = _package(self._manifest(material.bundle_id), folder, material.capture)
                if material.capture and material.capture.field_context:
                    (folder / "context.json").write_text(
                        material.capture.field_context.model_dump_json(indent=2) + "\n",
                        encoding="utf-8",
                    )
            except InputError as exc:
                raise StoreError("corrupt_material", "Cannot export invalid managed files") from exc
            _verify(copied, material)
            folder.rename(destination)
