"""Orchestrate immutable material, optimistic updates and explicit historical links."""

import hashlib
import json
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from nav2_triage.application.collector import bind_plan
from nav2_triage.application.history import Archive
from nav2_triage.application.ports import InputError, RecordingReader
from nav2_triage.application.preflight import preflight
from nav2_triage.application.report import Report, build_report
from nav2_triage.application.storage import StoreError
from nav2_triage.domain.cases import (
    CaptureOrigin,
    Case,
    CaseList,
    Handoff,
    Material,
    Relation,
    Revision,
    RunLink,
)
from nav2_triage.domain.collector import Channel, fingerprint
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.field import FieldContext


@dataclass(frozen=True)
class ArchiveSource:
    path: Path
    target: Path | None = None
    expected_sha256: str | None = None
    context: FieldContext | None = None


Source = Path | ArchiveSource


@dataclass(frozen=True)
class Package:
    manifest: Path
    manifest_sha256: str
    recording_sha256: str
    parameters_sha256: str | None
    size_bytes: int
    capture: CaptureOrigin | None = None
    # Only needed at ingestion to recheck an externally supplied plan binding.
    channels: tuple[Channel, ...] = ()

    @property
    def bundle_id(self) -> str:
        hashes = [self.manifest_sha256, self.recording_sha256, self.parameters_sha256]
        if self.capture:
            # Exclude the derived span to preserve NT-013-E bundle identities.
            hashes.append(fingerprint(self.capture.model_copy(update={"recording_window": None})))
        return hashlib.sha256(json.dumps(hashes, separators=(",", ":")).encode()).hexdigest()


class Packages(Protocol):
    def stage(self, source: Source) -> AbstractContextManager[Package]: ...
    def publish(self, package: Package) -> None: ...
    def inspect(self, material: Material) -> Package: ...
    def export(self, material: Material, destination: Path) -> None: ...


class CaseRepository(Protocol):
    def writer(self, *, create: bool) -> AbstractContextManager[None]: ...
    def get(self, case_id: str) -> Case: ...
    def recent(self, limit: int) -> CaseList: ...
    def verify_links(self, case: Case) -> None: ...
    def check_link(self, run_id: str, material: Material) -> None: ...
    def commit(self, case: Case, revision: Revision) -> None: ...


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class Workbench:
    repository: CaseRepository
    files: Packages
    reader: RecordingReader

    def preview(self, source: Source) -> Material:
        with self.files.stage(source) as package:
            return self._material(package)

    def preview_capture(self, source: ArchiveSource) -> Material | CaptureOrigin:
        """Return verified metadata when the evidence budget needs a smaller window."""
        with self.files.stage(source) as package:
            try:
                return self._material(package)
            except InputError as exc:
                if exc.code != "window_limit" or not package.capture:
                    raise
                return package.capture

    def _material(self, package: Package, snapshot: Preflight | None = None) -> Material:
        snapshot = snapshot or preflight(package.manifest, self.reader)
        if package.capture and package.capture.field_context and snapshot.status == "no_data":
            raise InputError("empty_window", "No mapped observations in this window")
        if snapshot.recording_sha256 != package.recording_sha256:
            raise InputError("snapshot_changed", "Recording changed during preflight")
        device = snapshot.deployment.device if snapshot.deployment else None
        return Material(
            capture=package.capture,
            bundle_id=package.bundle_id,
            manifest_sha256=package.manifest_sha256,
            recording_sha256=package.recording_sha256,
            parameters_sha256=package.parameters_sha256,
            size_bytes=package.size_bytes,
            input_sha256=snapshot.input_sha256,
            incident_id=snapshot.incident_id,
            device_id=device.device_id if device else None,
            coverage=snapshot.status,
            warnings=snapshot.warnings,
        )

    def _current(self, case_id: str, version: int) -> Case:
        case = self.repository.get(case_id)
        if case.version != version:
            raise InputError("stale_case", "Read the latest case before submitting changes")
        return case

    def create(
        self,
        source: Source,
        title: str,
        *,
        run_id: str | None = None,
        expected_bundle: str | None = None,
        case_id: str | None = None,
    ) -> Case:
        with self.repository.writer(create=True):
            return self._append(
                None,
                source,
                title.strip(),
                "initial",
                "Initial import",
                None,
                run_id,
                expected_bundle,
                case_id,
            )

    def append(
        self,
        case_id: str,
        version: int,
        source: Source,
        *,
        relation: Relation,
        reason: str,
        source_run_id: str | None = None,
        run_id: str | None = None,
        expected_bundle: str | None = None,
        revision_id: str | None = None,
        handoff: Handoff | None = None,
    ) -> Case:
        with self.repository.writer(create=False):
            current = self._current(case_id, version)
            if current.reviews and current.reviews[-1].action == "close":
                raise InputError("case_closed", "Reopen this case first")
            return self._append(
                current,
                source,
                current.title,
                relation,
                reason.strip(),
                source_run_id,
                run_id,
                expected_bundle,
                revision_id=revision_id,
                handoff=handoff,
            )

    def _append(
        self,
        prior: Case | None,
        source: Source,
        title: str,
        relation: Relation,
        reason: str,
        source_run_id: str | None,
        run_id: str | None,
        expected_bundle: str | None = None,
        case_id: str | None = None,
        revision_id: str | None = None,
        handoff: Handoff | None = None,
    ) -> Case:
        version = prior.version + 1 if prior else 1
        revisions = prior.revisions if prior else ()
        with self.files.stage(source) as package:
            if expected_bundle and package.bundle_id != expected_bundle:
                raise InputError("snapshot_changed", "Import changed after preview")
            if package.capture and package.capture.follow_up:
                link = package.capture.follow_up
                review = prior.reviews[-1] if prior and prior.reviews else None
                if (
                    not review
                    or not review.plan
                    or review.run_id != link.run_id
                    or source_run_id != link.run_id
                    or not handoff
                    or handoff.review_version != review.version
                    or bind_plan(review.plan, {c.role: c for c in package.channels}) != link
                ):
                    raise InputError(
                        "follow_up_mismatch",
                        "Append to the reviewed source run and assess its plan",
                    )
            if any(r.material.bundle_id == package.bundle_id for r in revisions):
                raise InputError(
                    "duplicate_material", "This bundle already has a revision in this case"
                )
            snapshot = preflight(package.manifest, self.reader)
            material = self._material(package, snapshot)
            now = _now()
            try:
                revision = Revision(
                    revision_id=revision_id or uuid4().hex,
                    handoff=handoff,
                    ordinal=len(revisions) + 1,
                    parent_revision_id=revisions[-1].revision_id if revisions else None,
                    source_run_id=source_run_id,
                    relation=relation,
                    reason=reason,
                    created_utc=now,
                    version=version,
                    material=material,
                    runs=(RunLink(run_id=run_id, linked_utc=now, version=version),)
                    if run_id is not None
                    else (),
                )
                case = Case(
                    case_id=prior.case_id if prior else (case_id or uuid4().hex),
                    title=title,
                    version=version,
                    revisions=(*revisions, revision),
                    reviews=prior.reviews if prior else (),
                )
            except ValueError as exc:
                raise InputError(
                    "invalid_revision", "Check title, relation, device, reason and parent run"
                ) from exc
            if run_id is not None:
                self.repository.check_link(run_id, material)
            if prior and handoff and handoff.items:
                plan = prior.reviews[-1].plan
                assert plan
                rows = snapshot.evidence
                for item in handoff.items:
                    stream = plan.streams[item.item]
                    if item.status == "covered" and not any(
                        (stream.role == e.role or stream.role == "source")
                        and (not stream.topic or stream.topic == e.topic)
                        for e in rows
                    ):
                        raise InputError("unverified_coverage", "Missing matching observations")
            self.files.publish(package)
            self.repository.commit(case, revision)
            return case

    def link(self, case_id: str, version: int, ordinal: int, run_id: str) -> Case:
        with self.repository.writer(create=False):
            case = self._current(case_id, version)
            if case.reviews and case.reviews[-1].action == "close":
                raise InputError("case_closed", "Reopen this case first")
            revision = self.revision(case, ordinal)
            self.verified_path(revision)
            try:
                link = RunLink(run_id=run_id, linked_utc=_now(), version=version + 1)
                changed = revision.model_copy(update={"runs": (*revision.runs, link)})
                updated = Case(
                    case_id=case_id,
                    title=case.title,
                    reviews=case.reviews,
                    version=version + 1,
                    revisions=tuple(changed if r == revision else r for r in case.revisions),
                )
            except ValueError as exc:
                raise InputError("invalid_link", "Expected an unlinked run ID") from exc
            self.repository.commit(updated, changed)
            return updated

    @staticmethod
    def revision(case: Case, ordinal: int) -> Revision:
        if not 1 <= ordinal <= len(case.revisions):
            raise InputError("unknown_revision", "Revision does not exist in this case")
        return case.revisions[ordinal - 1]

    def verified_path(self, revision: Revision) -> Path:
        package = self.files.inspect(revision.material)
        if self._material(package) != revision.material:
            raise StoreError(
                "snapshot_changed", "Current preflight differs from the recorded material"
            )
        return package.manifest

    def report(self, case_id: str, run_id: str, archive: Archive) -> Report:
        case = self.repository.get(case_id)
        selected = next(
            (r for r in case.revisions if any(link.run_id == run_id for link in r.runs)), None
        )
        if selected is None:
            raise InputError("unknown_link", "Run is not linked to this case")
        prior = archive.replay(run_id)
        material = selected.material
        if prior.input_sha256 != material.input_sha256:
            raise StoreError("corrupt_case", "Linked investigation has different inputs")
        package = self.files.inspect(material)
        # build_report performs its own preflight against the archived run ID.
        return build_report(
            package.manifest, archive.investigator, archived=prior, capture=material.capture
        )

    def pinned_report(
        self, case_id: str, version: int, run_id: str, archive: Archive
    ) -> tuple[str, Report]:
        """Pin the latest run under the writer lock before handing off immutable data."""
        with self.repository.writer(create=False):
            case = self.verify(case_id)
            if case.version != version:
                raise InputError("stale_case", "Case changed. Review the latest revision")
            revision = case.revisions[-1]
            if not revision.runs or revision.runs[-1].run_id != run_id:
                raise InputError(
                    "not_latest_run", "Select the latest investigation on this revision"
                )
            return revision.revision_id, self.report(case.case_id, run_id, archive)

    def verify(self, case_id: str) -> Case:
        case = self.repository.get(case_id)
        self.repository.verify_links(case)
        for revision in case.revisions:
            self.verified_path(revision)
        return case

    def export(self, case_id: str, ordinal: int, destination: Path) -> Revision:
        revision = self.revision(self.repository.get(case_id), ordinal)
        self.files.export(revision.material, destination)
        return revision
