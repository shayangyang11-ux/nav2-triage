"""Create and review immutable, local-only patch candidates."""

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal, Protocol, Self

from pydantic import Field, model_validator

from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import ProjectReader, Revision, validate_project_path
from nav2_triage.application.repair_plan import RepairPlan
from nav2_triage.application.source_index import index_snapshot
from nav2_triage.application.stamp_patch import transform
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest

type Decision = Literal["approve", "reject", "withdraw"]


class PatchPreview(Contract):
    schema_version: Literal["repair-patch/v1"] = "repair-patch/v1"
    scope: Literal["isolated_offline_test_only"] = "isolated_offline_test_only"
    operation: Literal["remove_first_stamp_overwrite"] = "remove_first_stamp_overwrite"
    plan: RepairPlan
    candidate_sha256: Digest
    diff_sha256: Digest

    @model_validator(mode="after")
    def check_target(self) -> Self:
        if not self.plan.target or self.candidate_sha256 == self.plan.target.site.file.sha256:
            raise ValueError("Expected one reviewed change")
        return self

    @property
    def review_id(self) -> str:
        return fingerprint(self)


@dataclass(frozen=True)
class Candidate:
    preview: PatchPreview
    baseline: bytes
    candidate: bytes
    diff: bytes


def prepare_patch(plan: RepairPlan, repository: Path, reader: ProjectReader) -> Candidate:
    if plan.status != "review_target" or not plan.target or not plan.index:
        raise InputError("patch_gate", "No verified repair target. Review the source plan first")
    inputs = plan.launch.inputs
    validate_project_path(inputs.launch, {".py", ".xml"})
    protected = {inputs.launch: inputs.launch_sha256}
    if len(inputs.layers) > 32:
        raise InputError("patch_budget", "Too many launch layers")
    for layer in inputs.layers:
        if layer.kind != "inline":
            validate_project_path(layer.file, {".yaml", ".yml"})
        elif layer.file != inputs.launch:
            raise InputError("patch_binding", "Unexpected inline layer")
        if protected.setdefault(layer.file, layer.sha256) != layer.sha256:
            raise InputError("patch_binding", "Conflicting layer hashes")
    sources = {item.path: item.sha256 for item in plan.index.files}
    if sources.keys() & protected.keys() or len(protected) > 9:
        raise InputError("patch_scope", "Launch and configuration inputs must remain separate")
    expected = protected | sources
    pinned = reader.snapshot(repository, inputs.commit, tuple(sorted(expected)))
    if (
        pinned.commit != inputs.commit
        or {name: sha256(data).hexdigest() for name, data in pinned.files.items()} != expected
    ):
        raise InputError("patch_binding", "Pinned launch, configuration or source files changed")
    snapshot = Revision(pinned.commit, {name: pinned.files[name] for name in sources})
    if index_snapshot(snapshot, plan.index.topic) != plan.index:
        raise InputError("patch_binding", "Cannot reproduce source index from pinned files")
    site = plan.target.site
    baseline = snapshot.files[site.file.path]
    candidate, diff = transform(baseline, site)
    preview = PatchPreview(
        plan=plan,
        candidate_sha256=sha256(candidate).hexdigest(),
        diff_sha256=sha256(diff).hexdigest(),
    )
    return Candidate(preview, baseline, candidate, diff)


class ReviewRecord(Contract):
    review_id: Digest
    decision: Decision
    reviewer: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
    confirmed_clock: bool
    recorded_at: datetime
    previous_sha256: Digest | None
    active_sha256: Digest

    @model_validator(mode="after")
    def check_attestation(self) -> Self:
        if self.confirmed_clock != (self.decision == "approve"):
            raise ValueError("Only approval requires acquisition clock confirmation")
        if (self.decision == "withdraw") != bool(self.previous_sha256):
            raise ValueError("Withdrawal requires prior approval")
        if not self.recorded_at.tzinfo:
            raise ValueError("Expected timestamp with timezone")
        return self


class PatchStatus(Contract):
    schema_version: Literal["patch-status/v1"] = "patch-status/v1"
    preview: PatchPreview
    review_id: Digest
    history: tuple[ReviewRecord, ...] = Field(max_length=2)
    active_file: Literal["baseline.py", "decision/active.py", "withdrawal/active.py"]

    @model_validator(mode="after")
    def check_history(self) -> Self:
        target = self.preview.plan.target
        if not target or self.review_id != self.preview.review_id:
            raise ValueError("Review identifier mismatch")
        active = "baseline.py"
        previous = None
        for record in self.history:
            approved = record.decision == "approve"
            if (
                record.review_id != self.review_id
                or record.previous_sha256 != (fingerprint(previous) if previous else None)
                or (previous and previous.decision != "approve")
                or record.active_sha256
                != (self.preview.candidate_sha256 if approved else target.site.file.sha256)
            ):
                raise ValueError("Inconsistent isolated review history")
            active = "withdrawal/active.py" if previous else "decision/active.py"
            previous = record
        if self.active_file != active:
            raise ValueError("Active copy does not match review history")
        return self


class PatchStore(Protocol):
    def create(self, root: Path, bundle: Candidate, html: str) -> None: ...
    def read(self, root: Path) -> tuple[Candidate, str, PatchStatus]: ...
    def append(self, root: Path, record: ReviewRecord, active: bytes) -> None: ...


def initial_status(preview: PatchPreview) -> PatchStatus:
    return PatchStatus(
        preview=preview, review_id=preview.review_id, history=(), active_file="baseline.py"
    )


def check_location(root: Path, repository: Path) -> None:
    if str(root).startswith(("//", "\\\\")) or root.resolve().is_relative_to(repository.resolve()):
        raise InputError(
            "patch_location", "Select a new isolated directory outside the inspected repository"
        )


def review_patch(
    root: Path,
    store: PatchStore,
    project: ProjectReader,
    bundle: Candidate,
    status: PatchStatus,
    decision: Decision,
    reviewer: str,
    expected: str,
    *,
    confirm_clock: bool,
    repository: Path | None,
) -> PatchStatus:
    if status.review_id != expected or bundle.preview != status.preview:
        raise InputError("patch_identity", "Review the exact preview ID before deciding")
    prior = status.history[-1] if status.history else None
    if (prior and (prior.decision != "approve" or decision != "withdraw")) or (
        not prior and decision == "withdraw"
    ):
        raise InputError(
            "patch_transition", "Only pending decisions and withdrawal of an approval are allowed"
        )
    if confirm_clock != (decision == "approve"):
        raise InputError(
            "patch_clock", "Use --confirm-acquisition-clock only for a verified approval"
        )
    if decision == "approve":
        if not repository:
            raise InputError(
                "patch_repository", "Approval requires --repository for pinned revalidation"
            )
        check_location(root, repository)
        if prepare_patch(bundle.preview.plan, repository, project) != bundle:
            raise InputError("patch_drift", "Candidate differs from the pinned regeneration")
    active = bundle.candidate if decision == "approve" else bundle.baseline
    try:
        record = ReviewRecord(
            review_id=expected,
            reviewer=reviewer,
            decision=decision,
            confirmed_clock=confirm_clock,
            recorded_at=datetime.now(UTC),
            previous_sha256=fingerprint(prior) if prior else None,
            active_sha256=sha256(active).hexdigest(),
        )
    except ValueError as exc:
        raise InputError(
            "patch_reviewer",
            "Use a short reviewer ID with letters, digits, dot, dash or underscore",
        ) from exc
    result = PatchStatus(
        preview=status.preview,
        review_id=expected,
        history=(*status.history, record),
        active_file="withdrawal/active.py" if prior else "decision/active.py",
    )
    store.append(root, record, active)
    return result
