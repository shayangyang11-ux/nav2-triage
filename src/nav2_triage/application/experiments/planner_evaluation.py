"""Evaluate policies on recorded trials without dispatching actions or leaking future evidence."""

from typing import Literal

from nav2_triage.application.experiments.campaign import Campaign, Finding
from nav2_triage.application.experiments.guidance import (
    Choice,
    Planner,
    PlannerSpec,
    PlanningDecision,
    Threshold,
    decide,
    observe,
    selected,
)
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest

type Outcome = Literal["completed", "needs_evidence", "uncovered", "failed"]

# Independent review rubric for the repeat_cleared cohort. No physical fault labels.
FOLLOWUP: dict[str, Choice] = {
    "verify_device_timestamps": "collect_headers",
    "inspect_other_sources": "inspect_sources",
    "review_motion": "inspect_motion",
    "repeat_same_build": "repeat_build",
}


class Score(Contract):
    spec: PlannerSpec
    outcome: Outcome
    steps: tuple[PlanningDecision, ...]
    hypothesis_match: bool | None
    followup_match: bool | None
    proposed_ms: tuple[Threshold, ...]
    replayed_rounds: int
    regression_rounds: int
    replayed_segment_ms: int
    invalid_decisions: int
    elapsed_ms: int
    input_tokens: int | None
    output_tokens: int | None
    estimated_microcny: int | None
    unmetered_reserve_microcny: int


class Comparison(Contract):
    schema_version: Literal["navigation-replay/v1"] = "navigation-replay/v1"
    scope: Literal["simulation_replay_only"] = "simulation_replay_only"
    dispatched_rounds: Literal[0] = 0
    campaign_sha256: Digest
    recordings: tuple[Digest, ...]
    recorded_ms: tuple[Threshold, Threshold]
    finding: Finding
    results: tuple[Score, ...]


def evaluate(job: Campaign, planner: Planner) -> Score:
    finding = job.finding
    if job.state != "completed" or not finding:
        raise ValueError("Expected a completed navigation pair")
    pair = job.plan.thresholds_ms
    steps: list[PlanningDecision] = []
    proposed: list[Threshold] = []
    consumed = 0
    outcome: Outcome = "completed"
    for i in range(3):
        obs = observe(
            job.plan.basis,
            pair,
            tuple(steps),
            tuple(r.receipt for r in job.rounds[:i]),
            finding.assessment if i == 2 else None,
            i == 2 and finding.reason == "environment_changed",
        )
        event = decide(planner, obs, tuple(steps))
        steps.append(event)
        if not event.selection:
            outcome = "failed"
            break
        if i == 2:
            break
        if event.selection.choice not in (
            "test_stamp",
            "test_delivery",
            "compare_default",
            "compare_alternate",
        ):
            outcome = "needs_evidence"
            break
        proposed.append(selected(pair, tuple(steps))[i])
        if proposed[i] != job.thresholds()[i]:
            outcome = "uncovered"
            break
        consumed += 1

    first = steps[0].selection
    last = steps[-1].selection
    receipts = [r.receipt for r in job.rounds[:consumed]]
    usage = [s.usage for s in steps if s.usage]
    metered = planner.spec.provider == "offline" or len(usage) == len(steps)
    return Score(
        spec=planner.spec,
        outcome=outcome,
        steps=tuple(steps),
        hypothesis_match=first.choice == "test_stamp"
        if first and first.choice in ("test_stamp", "test_delivery")
        else None,
        followup_match=last.choice == FOLLOWUP[finding.next_check]
        if last and outcome == "completed"
        else None,
        proposed_ms=tuple(proposed),
        replayed_rounds=consumed,
        regression_rounds=sum(r.status == "regression" for r in receipts),
        replayed_segment_ms=sum(s.end_ms - s.start_ms for r in receipts for s in r.segments),
        invalid_decisions=sum(s.issue == "invalid_decision" for s in steps),
        elapsed_ms=sum(s.elapsed_ms for s in steps),
        input_tokens=sum(u.input_tokens for u in usage) if metered else None,
        output_tokens=sum(u.output_tokens for u in usage) if metered else None,
        estimated_microcny=sum(u.cost_microcny for u in usage) if metered else None,
        unmetered_reserve_microcny=sum(s.reserved_microcny for s in steps if not s.usage),
    )
