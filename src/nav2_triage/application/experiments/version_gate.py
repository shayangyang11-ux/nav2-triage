"""Hold the reviewed scenario and assertions fixed while changing the tested publisher."""

from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.bench import BenchReceipt
from nav2_triage.application.experiments.patch_regression import build_schedule
from nav2_triage.application.experiments.regression_case import (
    CaseResult,
    CheckResult,
    RegressionCase,
    check_observations,
)
from nav2_triage.application.experiments.simulation import SimulationReview
from nav2_triage.application.experiments.suite import Name, Status, Version
from nav2_triage.application.ports import InputError
from nav2_triage.application.project_diff import Commit
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest


class GitSource(Contract):
    commit: Commit
    path: str


class CandidateVersion(Contract):
    name: Name
    sha256: Digest
    git: GitSource | None


class GateInput(Contract):
    schema_version: Literal["version-comparison/v1"] = "version-comparison/v1"
    case_id: Digest
    origin_sha256: Digest
    reference_sha256: Digest
    control_sha256: Digest
    candidate: CandidateVersion
    mode: Literal["fixture_only", "approved_patch"]
    review_id: Digest | None
    schedule_sha256: Digest

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len({self.control_sha256, self.reference_sha256, self.candidate.sha256}) != 3:
            raise ValueError("Select a version distinct from both historical publishers")
        if (self.mode == "approved_patch") != bool(self.review_id):
            raise ValueError("Approval binding missing")
        return self


def bind(case: RegressionCase, candidate: CandidateVersion) -> GateInput:
    trial = case.spec.trial
    return GateInput(
        case_id=case.case_id,
        origin_sha256=case.source.regression_sha256,
        reference_sha256=trial.after_sha256,
        control_sha256=trial.before_sha256,
        candidate=candidate,
        mode=trial.mode,
        review_id=trial.approval.review_id if trial.approval else None,
        schedule_sha256=fingerprint(build_schedule(trial)),
    )


class Comparison(Contract):
    reference: CheckResult
    observed: CheckResult

    @model_validator(mode="after")
    def same_check(self) -> Self:
        a, b = self.reference, self.observed
        if (a.scenario, a.arm) != (b.scenario, b.arm) or a.status != "passed":
            raise ValueError("Unmatched or unverified reference")
        return self


class VersionGate(Contract):
    schema_version: Literal["version-gate/v1"] = "version-gate/v1"
    scope: Literal["isolated_scan_bridge_only"] = "isolated_scan_bridge_only"
    request: GateInput
    nav2: Version
    gazebo: Version
    environment_sha256: Digest
    receipt_sha256: Digest
    checks: tuple[Comparison, ...] = Field(min_length=12, max_length=12)
    status: Status

    @model_validator(mode="after")
    def outcome(self) -> Self:
        keys = [(r.observed.scenario, r.observed.arm) for r in self.checks]
        expected = [
            (s, a)
            for s in ("event-anchors", "boundary-jitter")
            for a in ("original", "candidate", "normal", "blackout", "delayed", "obstacle")
        ]
        if keys != expected:
            raise ValueError("Missing, duplicated or reordered controls")
        order: tuple[Status, ...] = ("infra_error", "regression", "not_reproduced", "passed")
        if self.status != next(
            s for s in order if any(r.observed.status == s for r in self.checks)
        ):
            raise ValueError("Inconsistent gate outcome")
        return self


def compare(
    case: RegressionCase,
    reference: CaseResult,
    request: GateInput,
    report: SimulationReview,
    receipt: BenchReceipt,
) -> VersionGate:
    if (
        bind(case, request.candidate) != request
        or reference.case_id != case.case_id
        or reference.mode != "source_review"
        or reference.status != "passed"
        or reference.source != case.source
        or report.origin != "external_simulation"
        or report.plan_sha256 != request.schedule_sha256
        or report.nav2 != case.source.nav2
        or report.simulator != case.source.gazebo
        or receipt.review_sha256 != fingerprint(report)
        or receipt.status != report.status
        or len(receipt.motion_sha256) != 12
        or len(receipt.displacement_mm) != 12
    ):
        raise InputError("gate_binding", "Version, reference, plan or environment mismatch")
    rows = check_observations(case, report)
    return VersionGate(
        request=request,
        nav2=report.nav2,
        gazebo=report.simulator,
        environment_sha256=report.environment_sha256,
        receipt_sha256=fingerprint(receipt),
        checks=tuple(
            Comparison(reference=a, observed=b) for a, b in zip(reference.checks, rows, strict=True)
        ),
        status=report.status,
    )
