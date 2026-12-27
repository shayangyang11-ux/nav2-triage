"""Run four isolated timelines per fixture. References are data, never executables."""

from uuid import uuid4

from nav2_triage.application.experiments.contracts import Engine, TimingInput, TimingResult
from nav2_triage.application.experiments.patterns import Pattern, group_stale
from nav2_triage.application.experiments.runtime import Runner, WorkerFailure
from nav2_triage.application.experiments.suite import (
    Goal,
    Measurement,
    Outcome,
    RegressionReport,
    Reproduction,
    Scenario,
    Status,
    TimingReference,
    TimingSuite,
)
from nav2_triage.application.experiments.timelines import timelines
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.domain.collector import fingerprint

_REQUIRED: dict[Goal, set[Pattern]] = {
    "recover": {"repeated_header"},
    "fresh": set(),
    "late": {"late_on_arrival"},
    "gap": {"arrival_gap"},
    "mixed": {"repeated_header", "arrival_gap", "late_on_arrival"},
}


def _measure(case: Scenario, runner: Runner, engine: Engine) -> Measurement:
    arms = timelines(case.timing)
    data, adjusted = arms["original"], arms["candidate"]

    def evaluate(sample: TimingInput) -> TimingResult:
        value = runner.execute(sample, lambda: False, expected=engine)
        if value is None:
            raise WorkerFailure("operator_interrupt")
        if not value.matches(sample):
            raise WorkerFailure("invalid_output")
        return value

    original = evaluate(data)
    candidate = evaluate(adjusted)
    return Measurement(
        name=case.name,
        candidate_sha256=fingerprint(adjusted),
        original=original,
        candidate=candidate,
        normal=evaluate(arms["normal"]),
        blackout=evaluate(arms["blackout"]),
        before={g.pattern: g.ticks for g in group_stale(data, original)},
        after={g.pattern: g.ticks for g in group_stale(adjusted, candidate)},
    )


def _judge(case: Scenario, row: Measurement, changed: tuple[str, ...]) -> tuple[Status, str]:
    # A green snapshot cannot waive the positive or negative control.
    data = case.timing
    expected_gap = data.ticks - 1 - int(data.timeout_ns) // (data.tick_ms * 1_000_000)
    if expected_gap <= 0:
        return "not_reproduced", "short_window"
    if row.normal.stale_ticks or row.blackout.arrival_gap_ticks != expected_gap:
        return "regression", "control_failed"
    if not row.before and case.goal != "fresh":
        return "not_reproduced", "no_stale_ticks"
    if case.goal == "fresh" and not row.before and row.original.max_age_ns != data.timeout_ns:
        return "not_reproduced", "threshold_not_reached"
    if set(row.before) != _REQUIRED[case.goal]:
        return "regression", "unexpected_pattern"
    protected = {k: v for k, v in row.before.items() if k != "repeated_header"}
    if row.after != protected:
        return (
            "regression",
            "recovery_failed" if "repeated_header" in row.after else "guard_changed",
        )
    if case.goal in ("fresh", "late", "gap") and (
        row.candidate != row.original or row.candidate_sha256 != fingerprint(data)
    ):
        return "regression", "guard_changed"
    if changed:
        return "regression", "reference_drift"
    return "passed", "verified"


def _run(
    case: Scenario, runner: Runner, engine: Engine | None, expected: Measurement | None
) -> Outcome:
    observed = None
    changed: tuple[str, ...] = ()
    status: Status
    try:
        if not engine or not engine.sandbox:
            raise WorkerFailure("sandbox_unavailable")
        observed = _measure(case, runner, engine)
        if expected:
            changed = tuple(
                k for k in Measurement.model_fields if getattr(expected, k) != getattr(observed, k)
            )
        status, reason = _judge(case, observed, changed)
    except WorkerFailure as exc:
        status = "regression" if exc.code == "invalid_output" else "infra_error"
        reason = exc.code
    except InputError as exc:
        status = "not_reproduced" if exc.code == "clock_regression" else "regression"
        reason = exc.code
    except (OSError, StoreError):
        status, reason = "infra_error", "runner_unavailable"
    return Outcome(
        name=case.name,
        goal=case.goal,
        status=status,
        reason=reason,
        expected=expected,
        observed=observed,
        changed=changed,
    )


def _check_prior(
    suite: TimingSuite, reference: TimingReference | None, prior: RegressionReport
) -> Engine:
    if (
        reference is None
        or not prior.engine
        or not prior.engine.sandbox
        or prior.status != "passed"
        or prior.reference_sha256 != fingerprint(reference)
        or prior.suite_sha256 != reference.suite_sha256
        or prior.reference_version != reference.version
        or prior.reference_worker_sha256 != reference.worker_sha256
        or len(prior.cases) != len(suite.cases)
    ):
        raise InputError(
            "prior_mismatch", "Expected a passing report from this suite and reference"
        )
    for case, row, expected in zip(suite.cases, prior.cases, reference.rows, strict=True):
        if row != Outcome(
            name=case.name,
            goal=case.goal,
            status="passed",
            reason="verified",
            expected=expected,
            observed=expected,
        ):
            raise InputError(
                "prior_mismatch", "Prior measurements differ from the approved reference"
            )
    return prior.engine


def regress(
    suite: TimingSuite,
    reference: TimingReference | None,
    runner: Runner,
    version: str,
    *,
    prior: RegressionReport | None = None,
) -> RegressionReport:
    digest = fingerprint(suite)
    if reference and (
        reference.suite_sha256 != digest
        or [r.name for r in reference.rows] != [c.name for c in suite.cases]
    ):
        raise InputError(
            "baseline_mismatch", "Reference requires the same ordered suite and input digest"
        )
    previous = _check_prior(suite, reference, prior) if prior else None
    try:
        engine = runner.engine()
    except (OSError, StoreError):
        engine = None
    rows = tuple(
        _run(c, runner, engine, reference.rows[i] if reference else None)
        for i, c in enumerate(suite.cases)
    )
    priority: tuple[Status, ...] = ("infra_error", "regression", "not_reproduced", "passed")
    return RegressionReport(
        reproduction=Reproduction(
            prior_sha256=fingerprint(prior),
            prior_version=prior.version,
            prior_engine=previous,
            same_environment=engine == previous,
            same_worker=engine is not None and engine.worker_sha256 == previous.worker_sha256,
            execution_id=uuid4().hex,
        )
        if previous and prior
        else None,
        version=version,
        engine=engine,
        suite_sha256=digest,
        reference_sha256=fingerprint(reference) if reference else None,
        reference_version=reference.version if reference else None,
        reference_worker_sha256=reference.worker_sha256 if reference else None,
        status=next(s for s in priority if any(r.status == s for r in rows)),
        cases=rows,
    )
