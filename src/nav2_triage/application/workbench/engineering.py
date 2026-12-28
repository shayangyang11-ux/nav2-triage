"""Join a verified investigation, isolated review and offline gate evidence."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.bench import BenchReceipt
from nav2_triage.application.experiments.regression_case import CaseResult, RegressionCase
from nav2_triage.application.experiments.simulation import SimulationReview
from nav2_triage.application.experiments.version_gate import VersionGate, compare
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
from nav2_triage.application.repair_plan import PlanningModel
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


class RecordedVersion(Contract):
    gate: VersionGate
    review: SimulationReview
    receipt: BenchReceipt
    diff: str = Field(min_length=1, max_length=65536)


class Catalog(Contract):
    """A trusted operator exports this only after decoding every MCAP offline."""

    schema_version: Literal["engineering-catalog/v1"] = "engineering-catalog/v1"
    case: RegressionCase
    reference: CaseResult
    versions: tuple[RecordedVersion, ...] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def validated(self) -> Self:
        names = set[str]()
        for item in self.versions:
            request = item.gate.request
            if request.candidate.name in names or item.gate != compare(
                self.case, self.reference, request, item.review, item.receipt
            ):
                raise ValueError("Duplicate candidate or mismatched gate")
            names.add(request.candidate.name)
        return self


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
    catalog: Literal["absent", "mismatch", "inactive", "linked"] = "absent"
    versions: tuple[GateCard, ...] = ()
    inquiry: SourceReview | None = None
    superseded: bool = False


def _linked(
    status: PatchStatus, catalog: Catalog, demo: bool
) -> Literal["mismatch", "inactive", "linked"]:
    plan = status.preview.plan
    event = plan.advice.event_check
    target = plan.target
    trial = catalog.case.spec.trial
    if (
        not target
        or not event
        or (
            trial.before_sha256 != target.site.file.sha256
            or trial.after_sha256 != status.preview.candidate_sha256
            or int(event.age_ns) != trial.age_ns
            or int(event.timeout_ns) != trial.timeout_ns
            or tuple(int(f.arrival_ns) - int(event.event_ns) for f in event.frames[1:])
            != trial.arrivals_ns
        )
    ):
        return "mismatch"
    approval = trial.approval
    if demo:
        return "linked" if trial.mode == "fixture_only" else "mismatch"
    if (
        not approval
        or approval.review_id != status.review_id
        or approval.commit != plan.launch.inputs.commit
        or (approval.monitor_id, approval.scan_id) != (target.monitor_id, target.scan_id)
    ):
        return "mismatch"
    if (
        len(status.history) != 1
        or status.history[0].decision != "approve"
        or fingerprint(status.history[0]) != approval.decision_sha256
    ):
        return "inactive"
    return "linked"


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
        assessed = None
        # Never require live Git access to reject or withdraw a previous approval.
        if not existing or (
            settings and writable and (not command or command.decision == "approve")
        ):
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
            assessed, result = investigate_source(
                context,
                settings or InquirySettings(),
                self.repository,
                self.git,
                self.project.sources,
                self.planner,
            )
            inquiry = result if settings else None
        if not existing:
            if not assessed:
                raise InputError("patch_gate", "Missing investigation")
            plan = assessed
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
        superseded = (
            assessed is not None
            and (
                plan.advice != assessed.advice
                or plan.target != assessed.target
                or plan.index != assessed.index
            )
        ) or (
            writable
            and assessed is None
            and (
                isinstance(plan.advice.basis, RuntimeReview) or bool(settings and settings.readback)
            )
        )
        if command:
            if self.project.demo and command.decision == "approve":
                raise InputError("patch_clock", "Demo cannot certify an acquisition clock")
            if fingerprint(status) != command.state:
                raise InputError("patch_changed", "Reload the latest review")
            if command.decision == "approve" and (
                superseded
                or plan.launch.inputs.launch != self.project.launch
                or not plan.index
                or {file.path for file in plan.index.files} != set(self.project.sources)
            ):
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
        link = (
            "mismatch"
            if superseded
            else _linked(status, self.catalog, self.project.demo)
            if self.catalog
            else "absent"
        )
        versions = (
            tuple(
                GateCard(
                    gate=item.gate,
                    diff=item.diff,
                    monitors=tuple(
                        tuple(p.monitor.polygon_name or "pass" for p in row.probes)
                        for row in item.review.observations
                    ),
                    displacement_mm=item.receipt.displacement_mm,
                )
                for item in self.catalog.versions
            )
            if self.catalog and link == "linked"
            else ()
        )
        return EngineeringPanel(
            stage="patch",
            inquiry=inquiry,
            superseded=superseded,
            patch=card,
            demo=self.project.demo,
            writable=writable,
            catalog=link,
            versions=versions,
        )
