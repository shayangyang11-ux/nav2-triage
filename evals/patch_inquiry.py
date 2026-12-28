"""Tie verified scan-bridge trials to changed lines and isolated clock experiments."""

from dataclasses import asdict

from nav2_triage.adapters.experiments.local import LocalTiming
from nav2_triage.adapters.models.patch_inquiry import PatchPlanner
from nav2_triage.application.experiments.patch_inquiry import LIMITS, TESTS, investigate, prepare
from nav2_triage.diagnostics.stamp_delta import classify
from nav2_triage.domain.collector import fingerprint
from scripts.jazzy_bench.bridge_profile import trusted_sources
from scripts.jazzy_bench.bridge_versions import candidate_source


def evaluate(catalog, runner=None):
    runner = runner or LocalTiming()
    engine = runner.engine()
    before = trusted_sources()["bridge_after.py"]
    rows = []
    for version in catalog.versions:
        request = version.gate.request
        after = candidate_source(request.candidate.name)
        review = prepare(catalog.case, version, before, after)
        trace, decision = investigate(review, PatchPlanner(), runner)
        if runner.engine() != engine:
            raise ValueError("Execution environment changed")
        arms = {}
        for key in TESTS:
            pairs = review.tests(key)
            arms[key] = dict(effect=classify(pairs), samples=[asdict(p) for p in pairs])
        order = [r.tool for r in trace.receipts if r.tool in TESTS]
        # Baselines use the exact same archived arms. No simulations are avoided.
        first = {}
        for policy, names in (("source", order), ("recovery", TESTS), ("old_frames", TESTS[::-1])):
            first[policy] = next(
                (
                    i
                    for i, k in enumerate(names, 1)
                    if arms[k]["effect"] in ("false_stop", "missed_stop")
                ),
                None,
            )
        rows.append(
            dict(
                candidate=request.candidate.model_dump(mode="json"),
                reference_sha256=request.reference_sha256,
                original_recordings=review.anchors,
                gate_sha256=review.identity,
                diff=version.diff,
                source=asdict(review.cue),
                order=order,
                probes=arms,
                first_counterexample=first,
                decision=decision,
                gate=version.gate.status,
                failed_checks=[
                    dict(
                        case=c.observed.scenario,
                        arm=c.observed.arm,
                        reason=c.observed.reason,
                        recording=c.observed.recording_sha256,
                    )
                    for c in version.gate.checks
                    if c.observed.status != "passed"
                ],
                total=review.total,
                run_id=trace.run_id,
                scope=trace.scope.model_dump(),
                calls=[r.model_dump(mode="json", exclude={"elapsed_ms"}) for r in trace.receipts],
                accepted=trace.accepted.model_dump(mode="json"),
            )
        )
    summary = {}
    for policy in ("source", "recovery", "old_frames"):
        steps = [r["first_counterexample"][policy] for r in rows]
        summary[policy] = dict(first=steps.count(1), second=steps.count(2), none=steps.count(None))
    return dict(
        schema_version="patch-inquiry/v1",
        scope="registered_simulation_only",
        deployment_authorized=False,
        case_id=catalog.case.case_id,
        catalog_sha256=fingerprint(catalog),
        model=PatchPlanner.model_id,
        limits=LIMITS.model_dump(),
        engine=engine.model_dump(mode="json"),
        first_counterexample=summary,
        versions=rows,
    )
