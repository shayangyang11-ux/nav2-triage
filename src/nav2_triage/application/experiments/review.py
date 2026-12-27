"""A separate read-only Harness snapshot for experiment proposals and outcomes."""

from itertools import batched
from time import monotonic_ns
from typing import Literal

from nav2_triage.application.experiments.contracts import Engine, Experiment, Frozen, TimingInput
from nav2_triage.application.experiments.feedback import Analysis, analyze
from nav2_triage.application.experiments.runtime import Runner, WorkerFailure
from nav2_triage.application.ports import InputError
from nav2_triage.application.storage import StoreError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest
from nav2_triage.domain.incident import Window
from nav2_triage.harness.batch import run_batch
from nav2_triage.harness.budget import Budget
from nav2_triage.harness.events import Limits
from nav2_triage.harness.policy import Authorize, Halt, Registry, Tool
from nav2_triage.harness.protocol import Fact, Result, Scope, ToolSpec


class EnvironmentCheck(Contract):
    schema_version: Literal["experiment-environment/v1"] = "experiment-environment/v1"
    engine: Engine
    verified: bool
    issue: str | None


def check_environment(runner: Runner) -> EnvironmentCheck:
    """Exercise the actual launch path with two synthetic grid points and no case data."""
    engine = runner.engine()
    data = TimingInput(
        window=Window(start_ns="10000000", end_ns="30000000"),
        tick_ms=10,
        timeout_ns="10000000",
        scans=(("10000000", "9000000"),),
    )
    issue = None
    try:
        if not engine.sandbox:
            raise WorkerFailure("sandbox_unavailable")
        result = runner.execute(data, lambda: False, expected=engine)
        if not result or not result.matches(data):
            issue = "invalid_output"
    except WorkerFailure as exc:
        issue = exc.code
    except OSError:
        issue = "worker_error"
    return EnvironmentCheck(engine=engine, verified=issue is None, issue=issue)


class ExperimentReview(Contract):
    schema_version: Literal["experiment-review/v1"] = "experiment-review/v1"
    plan_sha256: Digest
    stage: Literal["proposal", "receipt"]
    tools: tuple[ToolSpec, ...]
    results: dict[str, Result]


def _facts(**items: int | str) -> Result:
    return Result(
        status="ok",
        facts=tuple(Fact(name=k, value=str(v)) for k, v in items.items()),
        evidence_ids=(),
    )


def _snapshot_tool(bound: Scope, name: str, value: Result) -> Tool:
    # The closure holds just the public projection. No ledger, runner or raw input.
    def read(scope: Scope) -> Result:
        if scope != bound:
            raise Halt("scope_denied")
        return value

    return Tool(ToolSpec(name=name, max_bytes=2048, timeout_ms=1000), read)


def experiment_registry(frozen: Frozen, job: Experiment | None = None) -> tuple[Scope, Registry]:
    scope, registry, _ = _snapshot(frozen, job)
    return scope, registry


def _snapshot(frozen: Frozen, job: Experiment | None) -> tuple[Scope, Registry, Analysis | None]:
    plan = frozen.plan
    if job and (job.plan != plan or (job.result and not job.result.matches(frozen.timing))):
        raise InputError("unrelated_experiment", "Receipt and experiment input differ")
    # An outcome transition or environment change gets a different tool cache scope.
    scope = Scope(
        recording_id=fingerprint(job or plan),
        start_ns="0",
        end_ns=str(int(plan.window.end_ns) - int(plan.window.start_ns)),
    )
    guard = plan.engine.sandbox
    limits = _facts(
        backend=guard.backend if guard else "legacy",
        memory_mib=guard.memory_mib if guard else "unknown",
        cpu_seconds=guard.cpu_seconds if guard else "unknown",
        wall_ms=plan.engine.wall_ms,
        max_ticks=plan.engine.max_ticks,
        network_isolated="no",
        dispatch="operator_only",
    )
    tools = [_snapshot_tool(scope, "inspect_execution_limits", limits)]
    if job is None:
        tools.append(
            _snapshot_tool(
                scope,
                "preview_scan_freshness",
                _facts(
                    template="scan_freshness",
                    tick_ms=plan.request.tick_ms,
                    ticks=frozen.timing.ticks,
                    scan_count=plan.scan_count,
                    timeout_ns=plan.timeout_ns,
                    scope="timing_model_only",
                ),
            )
        )
    else:
        facts: dict[str, int | str] = {
            "state": job.status,
            "attempts": job.attempts,
            "scope": "timing_model_only",
        }
        if issue := job.events[-1].issue:
            facts["issue"] = issue
        if r := job.result:
            facts.update(
                ticks=r.ticks,
                stale_ticks=r.stale_ticks,
                arrival_gap_ticks=r.arrival_gap_ticks,
                recent_arrival_stale_ticks=r.recent_arrival_stale_ticks,
                max_age_ns=r.max_age_ns,
            )
        tools.append(_snapshot_tool(scope, "inspect_timing_result", _facts(**facts)))
    analysis = None
    if job and job.result:
        analysis = analyze(job, frozen.timing)
        comparison, profile, feedback = analysis
        tools.append(
            _snapshot_tool(
                scope,
                "inspect_repeat_control",
                _facts(
                    scope=comparison.scope,
                    method="repeat_control_v1",
                    finding=comparison.finding,
                    repeated_scans=comparison.repeated_scans,
                    baseline_stale=comparison.baseline.stale_ticks,
                    candidate_stale=comparison.candidate.stale_ticks,
                    normal_stale=comparison.normal.stale_ticks,
                    blackout_stale=comparison.blackout.stale_ticks,
                    removed_ticks=comparison.removed_ticks,
                    repair_verified="no",
                ),
            )
        )
        counts = {g.pattern: g.ticks for g in profile.groups}
        tools.append(
            _snapshot_tool(
                scope,
                "inspect_timing_patterns",
                _facts(
                    scope=profile.scope,
                    method="timing_patterns_v1",
                    stale_ticks=profile.stale_ticks,
                    repeated_header=counts.get("repeated_header", 0),
                    late_on_arrival=counts.get("late_on_arrival", 0),
                    arrival_gap=counts.get("arrival_gap", 0),
                    clock_regression=counts.get("clock_regression", 0),
                    unresolved=counts.get("unresolved", 0),
                    root_cause_verified="no",
                ),
            )
        )
        tools.append(
            _snapshot_tool(
                scope,
                "inspect_hypothesis_review",
                _facts(
                    scope=feedback.scope,
                    hypothesis=feedback.hypothesis,
                    origin=feedback.origin,
                    assessment=feedback.assessment,
                    reason=feedback.reason,
                    next_check=feedback.next_check,
                    stop=feedback.stop,
                    root_cause_verified="no",
                    original_state=feedback.anchor.scan_state if feedback.anchor else "unavailable",
                    original_age_ns=feedback.anchor.observed_age_ns
                    if feedback.anchor
                    else "unknown",
                    adjusted_age_ns=feedback.adjusted_age_ns or "unknown",
                ),
            )
        )
    return scope, Registry(tuple(tools)), analysis


def review(
    frozen: Frozen, job: Experiment | None = None, *, allow: Authorize | None = None
) -> ExperimentReview:
    return review_panel(frozen, job, allow=allow)[0]


def review_panel(
    frozen: Frozen, job: Experiment | None, *, allow: Authorize | None = None
) -> tuple[ExperimentReview, Analysis | None]:
    scope, registry, analysis = _snapshot(frozen, job)
    names = tuple(spec.name for spec in registry.specs)
    budget = Budget(Limits(wall_ms=2000, tools=5), monotonic_ns, lambda: False)
    try:
        authorize: Authorize = (
            allow if allow is not None else (lambda name, s: name in names and s == scope)
        )
        # Independent read-only projections. Share one budget and publish all or none.
        values = tuple(
            item
            for cohort in batched(names, 2)
            for item in run_batch(registry, scope, (), cohort, authorize, budget)
        )
        if any(not authorize(name, scope) for name in names):
            raise Halt("permission_revoked")
    except Halt as exc:
        raise StoreError(exc.code, "Experiment review blocked by the harness") from exc
    snapshot = ExperimentReview(
        plan_sha256=fingerprint(frozen.plan),
        stage="receipt" if job else "proposal",
        tools=registry.specs,
        results={v.tool: v.result for v in values},
    )
    return snapshot, analysis
