"""Read-only site review. Scenario labels never enter a diagnostic run."""

from collections import Counter
from typing import Annotated, Literal, Self, get_args

from pydantic import Field, model_validator

from nav2_triage.application.history import Archive
from nav2_triage.application.ports import InputError
from nav2_triage.application.report import Report
from nav2_triage.application.storage import StoreError
from nav2_triage.application.workbench.cases import Workbench
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.device import DeviceId, Identifier
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.verdict import Boundary, Verdict

Scenario = Literal["continuous_motion", "expected_stop", "unexpected_stop", "insufficient"]
SCENARIOS: tuple[Scenario, ...] = get_args(Scenario)


class Trial(Contract):
    case_id: RunId
    version: int = Field(ge=1)
    run_id: RunId
    scenario: Scenario
    expected_reason: Identifier
    expected_boundary: Boundary | None = None

    @model_validator(mode="after")
    def location(self) -> Self:
        if (self.scenario == "unexpected_stop") != bool(self.expected_boundary):
            raise ValueError("Specify the expected boundary only for unexpected stops")
        return self


class SitePlan(Contract):
    schema_version: Literal["site-plan/v1"]
    device_id: DeviceId
    software_version: Annotated[str, Field(pattern=r"^[a-zA-Z0-9_.+/-]{1,96}$")]
    target_sha256: Digest
    physical_session: DeviceId | None = None
    read_only_audit: DeviceId | None = None
    trials: tuple[Trial, ...] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len({t.case_id for t in self.trials}) != len(self.trials) or len(
            {t.run_id for t in self.trials}
        ) != len(self.trials):
            raise ValueError("Every trial requires an independent case and run")
        return self


class TrialResult(Contract):
    trial: Trial
    recording_sha256: Digest | None = None
    archive_sha256: Digest | None = None
    reference_id: DeviceId | None = None
    input_sha256: Digest | None = None
    verdict: Verdict | None = None
    reason: str | None = None
    boundary: Boundary | None = None
    evidence_id: Digest | None = None
    findings: tuple[str, ...] = ()
    blockers: tuple[str, ...]


class SiteReview(Contract):
    schema_version: Literal["site-review/v1"] = "site-review/v1"
    plan_sha256: Digest
    device_id: DeviceId
    software_version: str
    status: Literal["blocked", "ready_for_signoff"]
    blockers: tuple[str, ...]
    missing: tuple[Scenario, ...]
    eligible: int
    results: tuple[TrialResult, ...]


def _assess(plan: SitePlan, trial: Trial, report: Report, closed: bool) -> TrialResult:
    snap, capture, check = report.snapshot, report.capture, report.field_check
    diagnosis = report.diagnosis
    problems: list[str] = []
    if not closed:
        problems.append("review_not_closed")
    if not diagnosis or report.investigation.trace.status != "completed":
        problems.append("incomplete_run")
    deployment = snap.deployment
    if not deployment or not deployment.device or deployment.device.device_id != plan.device_id:
        problems.append("device_mismatch")
    if not deployment or deployment.config_id != "target-" + plan.target_sha256:
        problems.append("target_mismatch")
    if not deployment or deployment.software_version != plan.software_version:
        problems.append("software_mismatch")
    if not capture:
        problems.append("no_capture")
    elif capture.mode != "ros2":
        problems.append("offline_replay")
    gap = trial.scenario == "insufficient"
    if capture and (capture.origin != "capture" or capture.state != "completed") and not gap:
        problems.append("partial_capture")
    ref = capture.field_context.reference if capture and capture.field_context else None
    if not ref:
        problems.append("missing_reference")
    elif ref.source == "synthetic":
        problems.append("synthetic_reference")
    elif not gap and ref.motion != (
        "moving" if trial.scenario == "continuous_motion" else "stopped"
    ):
        problems.append("reference_mismatch")
    if not check or check.comparison == "conflicts" or (not gap and check.comparison != "agrees"):
        problems.append("motion_not_confirmed")
    actual = diagnosis.decision if diagnosis else None
    if actual:
        allowed = {
            "continuous_motion": ("no_stop_observed",),
            "expected_stop": ("expected_stop",),
            "unexpected_stop": ("boundary_localized", "mechanism_supported"),
            "insufficient": ("inconclusive",),
        }
        if actual.verdict not in allowed[trial.scenario]:
            problems.append("wrong_verdict")
        if actual.reason != trial.expected_reason:
            problems.append("wrong_reason")
        if trial.expected_boundary and trial.expected_boundary != actual.boundary:
            problems.append("wrong_boundary")
        if gap and not actual.next_steps and not report.capture_plan:
            problems.append("missing_next_step")
    return TrialResult(
        trial=trial,
        recording_sha256=snap.recording_sha256,
        archive_sha256=capture.archive_sha256 if capture else None,
        input_sha256=snap.input_sha256,
        reference_id=ref.reference_id if ref else None,
        verdict=actual.verdict if actual else None,
        reason=actual.reason if actual else None,
        boundary=actual.boundary if actual else None,
        evidence_id=check.evidence_id if check else None,
        findings=capture.findings if capture else (),
        blockers=tuple(problems),
    )


def _inspect(plan: SitePlan, trial: Trial, bench: Workbench, archive: Archive) -> TrialResult:
    try:
        case = bench.verify(trial.case_id)
        if case.version != trial.version:
            return TrialResult(trial=trial, blockers=("stale_case",))
        current = case.revisions[-1]
        if not current.runs or current.runs[-1].run_id != trial.run_id:
            return TrialResult(trial=trial, blockers=("not_latest_run",))
        report = bench.report(case.case_id, trial.run_id, archive)
        return _assess(plan, trial, report, case.workflow(trial.run_id) == "closed")
    except (InputError, StoreError) as exc:
        return TrialResult(trial=trial, blockers=(exc.code,))
    except OSError:
        return TrialResult(trial=trial, blockers=("io_error",))


def assess_site(plan: SitePlan, bench: Workbench, archive: Archive) -> SiteReview:
    # Keep revisions stable throughout the batch, including review closure and replay.
    with bench.repository.writer(create=False):
        rows = [_inspect(plan, t, bench, archive) for t in plan.trials]
    recordings = Counter(r.recording_sha256 for r in rows if r.recording_sha256)
    references = Counter(r.reference_id for r in rows if r.reference_id)
    results: list[TrialResult] = []
    for row in rows:
        problems = list(row.blockers)
        if row.recording_sha256 and recordings[row.recording_sha256] > 1:
            problems.append("duplicate_recording")
        if row.reference_id and references[row.reference_id] > 1:
            problems.append("duplicate_reference")
        results.append(row.model_copy(update={"blockers": tuple(problems)}))
    missing: tuple[Scenario, ...] = tuple(
        k for k in SCENARIOS if not any(r.trial.scenario == k for r in results)
    )
    blockers: list[str] = []
    if not plan.physical_session:
        blockers.append("missing_physical_session")
    if not plan.read_only_audit:
        blockers.append("missing_read_only_audit")
    eligible = sum(not r.blockers for r in results)
    return SiteReview(
        plan_sha256=fingerprint(plan),
        device_id=plan.device_id,
        software_version=plan.software_version,
        status="blocked"
        if blockers or missing or eligible != len(results)
        else "ready_for_signoff",
        blockers=tuple(blockers),
        missing=missing,
        eligible=eligible,
        results=tuple(results),
    )
