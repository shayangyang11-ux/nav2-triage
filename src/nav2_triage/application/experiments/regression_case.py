"""Freeze the approved stimuli and host expectations separately from one observed run."""

from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.experiments.patch_regression import (
    PatchRegression,
    PatchTrial,
    build_schedule,
)
from nav2_triage.application.experiments.repair import adapter_inputs
from nav2_triage.application.experiments.simulation import (
    BenchArm,
    Response,
    SimulationReview,
)
from nav2_triage.application.experiments.suite import Name, Status, Version
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import Nanoseconds

type Mode = Literal["source_review", "fresh_run", "recording_review"]


class Assertion(Contract):
    scenario: Name
    arm: BenchArm
    revision: Literal["before", "after"]
    stimulus_sha256: Digest
    probes_ns: tuple[Nanoseconds, Nanoseconds]
    expected_age_ns: tuple[Nanoseconds, Nanoseconds]
    response: Response
    speed_mm_s: Literal[0, 200]
    polygon: Literal["invalid source", "Guard", ""]


def _age(tick: str, scans: tuple[tuple[str, str], ...]) -> str:
    stamp = next(h for a, h in reversed(scans) if int(a) <= int(tick))
    return str(int(tick) - int(stamp))


def assertions(trial: PatchTrial) -> tuple[Assertion, ...]:
    schedule = build_schedule(trial)
    rows: list[Assertion] = []
    for item, data in zip(schedule.trials, adapter_inputs(schedule), strict=True):
        first, second = item.probes_ns
        rows.append(
            Assertion(
                scenario=item.case,
                arm=item.arm,
                revision=data.adapter,
                stimulus_sha256=fingerprint(data.stimulus),
                probes_ns=item.probes_ns,
                expected_age_ns=(_age(first, item.timing.scans), _age(second, item.timing.scans)),
                response=item.expected,
                speed_mm_s=200 if item.expected == "forward" else 0,
                polygon="Guard"
                if item.expected == "obstacle_stop"
                else "invalid source"
                if item.expected == "invalid_source_stop"
                else "",
            )
        )
    return tuple(rows)


class Specification(Contract):
    policy: Literal["bridge_lockstep/v1"] = "bridge_lockstep/v1"
    trial: PatchTrial
    checks: tuple[Assertion, ...] = Field(min_length=12, max_length=12)

    @model_validator(mode="after")
    def check_expectations(self) -> Self:
        if self.checks != assertions(self.trial):
            raise ValueError("Case assertions differ from the host's complete schedule")
        return self


class Provenance(Contract):
    regression_sha256: Digest
    report_sha256: Digest
    environment_sha256: Digest
    nav2: Version
    gazebo: Version


class RegressionCase(Contract):
    schema_version: Literal["regression-case/v1"] = "regression-case/v1"
    stage: Literal["draft"] = "draft"
    case_id: Digest
    spec: Specification
    source: Provenance

    @model_validator(mode="after")
    def check_id(self) -> Self:
        if self.case_id != fingerprint(self.spec):
            raise ValueError("Case identity differs from its specification")
        return self


class CheckResult(Contract):
    scenario: Name
    arm: BenchArm
    recording_sha256: Digest
    status: Status
    reason: Name
    ages_ns: tuple[Nanoseconds, ...] = Field(max_length=2)
    speeds_m_s: tuple[float, ...] = Field(max_length=2)


class CaseResult(Contract):
    schema_version: Literal["case-result/v1"] = "case-result/v1"
    case_id: Digest
    mode: Mode
    source: Provenance
    observed: Provenance
    status: Status
    checks: tuple[CheckResult, ...] = Field(min_length=12, max_length=12)

    @model_validator(mode="after")
    def check_summary(self) -> Self:
        priority: tuple[Status, ...] = ("infra_error", "regression", "not_reproduced", "passed")
        if self.status != next(s for s in priority if any(c.status == s for c in self.checks)):
            raise ValueError("Unexpected case status")
        if self.mode == "source_review" and self.source != self.observed:
            raise ValueError("Expected the original evidence")
        return self


def _provenance(result: PatchRegression, report: SimulationReview) -> Provenance:
    if (
        report.origin != "external_simulation"
        or report.plan_sha256 != result.plan_sha256
        or fingerprint(report) != result.receipt.review_sha256
        or report.status != result.receipt.status
        or len(report.observations) != 12
    ):
        raise InputError("case_evidence", "Expected all twelve reviewed external observations")
    return Provenance(
        regression_sha256=fingerprint(result),
        report_sha256=fingerprint(report),
        environment_sha256=report.environment_sha256,
        nav2=report.nav2,
        gazebo=report.simulator,
    )


def evaluate_case(
    case: RegressionCase, result: PatchRegression, report: SimulationReview, mode: Mode
) -> CaseResult:
    observed = _provenance(result, report)
    if case.spec.trial != result.trial or (mode == "source_review" and observed != case.source):
        raise InputError("case_mismatch", "Evidence or trial does not match this case")
    return CaseResult(
        case_id=case.case_id,
        mode=mode,
        source=case.source,
        observed=observed,
        status=report.status,
        checks=check_observations(case, report),
    )


def check_observations(case: RegressionCase, report: SimulationReview) -> tuple[CheckResult, ...]:
    if len(report.observations) != len(case.spec.checks):
        raise InputError("case_order", "Expected all trial observations")
    rows: list[CheckResult] = []
    for check, row in zip(case.spec.checks, report.observations, strict=True):
        if (check.scenario, check.arm, check.response) != (row.case, row.arm, row.expected):
            raise InputError("case_order", "Missing, reordered or substituted trial")
        ages = tuple(p.age_ns for p in row.probes)
        speeds = tuple(p.output.linear_x_m_s for p in row.probes)
        if row.status == "passed" and (
            tuple(p.tick_ns for p in row.probes) != check.probes_ns
            or ages != check.expected_age_ns
            or any(v != check.speed_mm_s / 1000 for v in speeds)
            or any(
                p.monitor.polygon_name != check.polygon
                or p.monitor.action_type != int(bool(check.polygon))
                or p.output.linear_y_m_s
                or p.output.angular_z_rad_s
                for p in row.probes
            )
        ):
            raise InputError(
                "case_assertion", "Passing observation conflicts with fixed expectations"
            )
        rows.append(
            CheckResult(
                scenario=row.case,
                arm=row.arm,
                recording_sha256=row.recording_sha256,
                status=row.status,
                reason=row.reason,
                ages_ns=ages,
                speeds_m_s=speeds,
            )
        )
    return tuple(rows)


def draft_case(result: PatchRegression, report: SimulationReview) -> RegressionCase:
    if result.receipt.status != "passed" or any(
        row.status != "passed" for row in report.observations
    ):
        raise InputError(
            "case_unconfirmed", "Drafts require reproduction, recovery and all protection checks"
        )
    spec = Specification(trial=result.trial, checks=assertions(result.trial))
    case = RegressionCase(case_id=fingerprint(spec), spec=spec, source=_provenance(result, report))
    evaluate_case(case, result, report, "source_review")
    return case
