"""Join a verified investigation, isolated review and offline gate evidence."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.catalog import Catalog, RecordedVersion, link_status
from nav2_triage.application.experiments.version_gate import VersionGate
from nav2_triage.application.launch_trace import LaunchReader, prepare_launch
from nav2_triage.application.monitor_readback import RuntimeReview
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import ProjectReader
from nav2_triage.application.repair_patch import (
    Candidate,
    Decision,
    PatchStatus,
    PatchStore,
    ReviewRecord,
    check_location,
    prepare_patch,
    review_patch,
)
from nav2_triage.application.repair_plan import PlanningModel, RepairPlan
from nav2_triage.application.report import Report
from nav2_triage.application.workbench.jobs import Detail, Runtime
from nav2_triage.application.workbench.reviews import check_current, verified
from nav2_triage.application.workbench.source_review import (
    InquirySettings,
    SourceReview,
    investigate_source,
)
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest


class Project(Contract):
    repository: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    launch: str = Field(min_length=1)
    sources: tuple[str, ...] = Field(min_length=1, max_length=8)
    catalog_sha256: Digest | None = None
    demo: bool = False
    inquiry: InquirySettings | None = None

    @model_validator(mode="after")
    def demo_only(self) -> Self:
        if self.inquiry and self.inquiry.demo_comparison and not self.demo:
            raise ValueError("Comparison sample is for demo projects only")
        return self


class ReviewCommand(Contract):
    expected: Digest
    state: Digest
    reviewer: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")
    decision: Decision
    confirmed_clock: bool = False


class PatchCard(Contract):
    review_id: Digest
    state: Digest
    history: tuple[ReviewRecord, ...]
    file: str
    line: int
    commit: str
    diff: str
    monitor_id: Digest
    scan_id: Digest
    age_ns: str
    timeout_ns: str
    candidate_sha256: Digest


class GateCard(Contract):
    gate: VersionGate
    diff: str
    monitors: tuple[tuple[str, ...], ...]
    displacement_mm: tuple[float, ...]

    @classmethod
    def from_record(cls, item: RecordedVersion) -> Self:
        return cls(
            gate=item.gate,
            diff=item.diff,
            monitors=tuple(
                tuple(p.monitor.polygon_name or "pass" for p in row.probes)
                for row in item.review.observations
            ),
            displacement_mm=item.receipt.displacement_mm,
        )


CatalogState = Literal["absent", "mismatch", "inactive", "linked"]
SourceError = Literal["invalid_repository", "missing_git", "git_read"]


class EngineeringPanel(Contract):
    schema_version: Literal["engineering-panel/v1"] = "engineering-panel/v1"
    stage: Literal[
        "disabled",
        "ready",
        "patch",
        "request_evidence",
        "hold_protection",
        "no_change",
        "request_source",
        "planner_failed",
    ]
    demo: bool = False
    writable: bool = False
    patch: PatchCard | None = None
    catalog: CatalogState = "absent"
    versions: tuple[GateCard, ...] = ()
    inquiry: SourceReview | None = None
    superseded: bool = False
    source_error: SourceError | None = None


def _current(detail: Detail, run: str) -> bool:
    runs = detail.case.revisions[-1].runs
    return bool(
        runs
        and runs[-1].run_id == run
        and run == detail.selected_run_id
        and detail.workflow != "closed"
        and (
            not detail.latest_job
            or detail.latest_job.status not in ("queued", "preflight", "running", "interrupted")
        )
    )


@dataclass(frozen=True)
class Engineering:
    project: Project
    repository: Path
    output: Path
    store: PatchStore
    git: ProjectReader
    parser: LaunchReader
    planner: PlanningModel
    render: Callable[[Candidate], str]
    catalog: Catalog | None
    lock: Lock

    def panel(
        self,
        runtime: Runtime,
        cid: str,
        run: str,
        version: int | None = None,
        command: ReviewCommand | None = None,
    ) -> EngineeringPanel:
        with self.lock:
            return self._panel(runtime, cid, run, version, command)

    def _assess(
        self, runtime: Runtime, d: Detail, run: str, report: Report
    ) -> tuple[RepairPlan, SourceReview]:
        manifest = runtime.bench.verified_path(d.case.revisions[-1])
        context = prepare_launch(
            manifest,
            self.repository,
            self.project.revision,
            self.project.launch,
            {},
            runtime.bench.reader,
            self.git,
            self.parser,
            run_id=run,
        )
        if (
            context.evidence.input_sha256 != report.snapshot.input_sha256
            or context.evidence.recording_sha256 != report.snapshot.recording_sha256
        ):
            raise InputError("patch_identity", "Launch context differs from the investigation")
        return investigate_source(
            context,
            self.project.inquiry or InquirySettings(),
            self.repository,
            self.git,
            self.project.sources,
            self.planner,
        )

    def _recheck(
        self, runtime: Runtime, detail: Detail, run: str, report: Report, plan: RepairPlan
    ) -> tuple[bool, SourceReview | None]:
        """Compare saved evidence with the current selection, including movable Git refs."""
        launch = plan.launch.inputs
        if (
            launch.launch != self.project.launch
            or not plan.index
            or {file.path for file in plan.index.files} != set(self.project.sources)
        ):
            return True, None
        if self.project.inquiry:
            assessed, inquiry = self._assess(runtime, detail, run, report)
            changed = (
                plan.advice != assessed.advice
                or plan.target != assessed.target
                or plan.index != assessed.index
            )
            return changed, inquiry
        selected = self.git.snapshot(self.repository, self.project.revision, (launch.launch,))
        changed = (
            isinstance(plan.advice.basis, RuntimeReview)
            or selected.commit != launch.commit
            or launch.launch not in selected.files
        )
        return changed, None

    def _gates(
        self, status: PatchStatus, *, superseded: bool, unavailable: bool
    ) -> tuple[CatalogState, tuple[GateCard, ...]]:
        if superseded:
            return "mismatch", ()
        if not self.catalog:
            return "absent", ()
        if unavailable:
            return "inactive", ()
        link = link_status(status, self.catalog, self.project.demo)
        if link != "linked":
            return link, ()
        return link, tuple(GateCard.from_record(item) for item in self.catalog.versions)

    def _panel(
        self,
        runtime: Runtime,
        cid: str,
        run: str,
        version: int | None,
        command: ReviewCommand | None,
    ) -> EngineeringPanel:
        snap = runtime.queue.snapshot(run)
        if snap.case_id != cid or snap.status != "completed":
            raise InputError("unknown_link", "Expected a completed run in this case")
        root = self.output / run
        check_location(root, self.repository)
        if (
            self.output.is_symlink()
            or self.output.is_junction()
            or root.is_symlink()
            or root.is_junction()
        ):
            raise InputError("patch_folder", "Unexpected workspace link")
        d = runtime.queue.detail(cid)
        writable = _current(d, run)

        def guard() -> None:
            current = runtime.queue.detail(cid)
            if version is None:
                raise InputError("stale_case", "Missing revision")
            check_current(current, version, run)
            if not _current(current, run):
                raise InputError("case_busy", "Only the current completed run is writable")

        if version is not None:
            guard()
        existing = root.exists()
        if command and not existing:
            raise InputError("patch_identity", "Missing preview")
        settings = self.project.inquiry
        if not existing and version is None and (settings is None or not writable):
            return EngineeringPanel(stage="ready", demo=self.project.demo, writable=writable)
        report = verified(runtime, cid, run)
        inquiry = None
        if not existing:
            plan, result = self._assess(runtime, d, run, report)
            inquiry = result if settings else None
            advice = plan.advice
            if not advice.proposal:
                if advice.status == "offline_candidate":
                    raise InputError("patch_gate", "Missing proposal")
                return EngineeringPanel(
                    stage=advice.status, demo=self.project.demo, writable=writable, inquiry=inquiry
                )
            if not plan.target:
                return EngineeringPanel(
                    stage="planner_failed" if plan.status == "planner_failed" else "request_source",
                    inquiry=inquiry,
                    demo=self.project.demo,
                    writable=writable,
                )
            if version is None:
                return EngineeringPanel(
                    stage="ready", demo=self.project.demo, writable=writable, inquiry=inquiry
                )
            bundle = prepare_patch(plan, self.repository, self.git)
            guard()
            self.output.mkdir(mode=0o700, exist_ok=True)
            self.store.create(root, bundle, self.render(bundle))
        bundle, html, status = self.store.read(root)
        plan = status.preview.plan
        source = plan.launch.parameters
        target = plan.target
        event = plan.advice.event_check
        if (
            not event
            or not target
            or html != self.render(bundle)
            or source.run_id != run
            or source.recording_sha256 != report.snapshot.recording_sha256
            or source.baseline.input_sha256 != report.snapshot.input_sha256
            or not {target.scan_id, target.monitor_id}
            <= {e.evidence_id for e in report.snapshot.evidence}
        ):
            raise InputError("patch_identity", "Patch belongs to different investigation evidence")
        # Fail closed on damaged investigation or patch data before touching live Git.
        # A negative decision needs only the validated archive and the current case.
        source_error: SourceError | None = None
        negative = command is not None and command.decision != "approve"
        superseded = False
        if existing and writable and not negative:
            try:
                superseded, inquiry = self._recheck(runtime, d, run, report, plan)
            except InputError as exc:
                if (
                    version is not None
                    or command
                    or exc.code not in ("invalid_repository", "missing_git", "git_read")
                ):
                    raise
                source_error = exc.code
        if command:
            if self.project.demo and command.decision == "approve":
                raise InputError("patch_clock", "Demo cannot certify an acquisition clock")
            if fingerprint(status) != command.state:
                raise InputError("patch_changed", "Reload the latest review")
            if command.decision == "approve" and superseded:
                raise InputError("patch_binding", "Configured source selection changed")
            guard()
            status = review_patch(
                root,
                self.store,
                self.git,
                bundle,
                status,
                command.decision,
                command.reviewer,
                command.expected,
                confirm_clock=command.confirmed_clock,
                repository=self.repository,
            )
        card = PatchCard(
            review_id=status.review_id,
            state=fingerprint(status),
            history=status.history,
            file=target.site.file.path,
            line=target.site.stamp_line,
            commit=plan.launch.inputs.commit,
            diff=bundle.diff.decode(),
            monitor_id=target.monitor_id,
            scan_id=target.scan_id,
            age_ns=event.age_ns,
            timeout_ns=event.timeout_ns,
            candidate_sha256=status.preview.candidate_sha256,
        )
        # Do not attach unverified results to a decision made without live Git.
        link, versions = self._gates(
            status, superseded=superseded, unavailable=source_error is not None or negative
        )
        return EngineeringPanel(
            stage="patch",
            inquiry=inquiry,
            superseded=superseded,
            source_error=source_error,
            patch=card,
            demo=self.project.demo,
            writable=writable,
            catalog=link,
            versions=versions,
        )
