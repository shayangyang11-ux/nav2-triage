"""Bind offline version comparisons to the exact approved candidate and event."""

from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.bench import BenchReceipt
from nav2_triage.application.experiments.regression_case import CaseResult, RegressionCase
from nav2_triage.application.experiments.simulation import SimulationReview
from nav2_triage.application.experiments.version_gate import VersionGate, compare
from nav2_triage.application.repair_patch import PatchStatus
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract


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


def link_status(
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
