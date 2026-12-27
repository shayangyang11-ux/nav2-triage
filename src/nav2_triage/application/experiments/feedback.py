"""One read-only feedback step over verified, plan-bound timing evidence."""

from typing import Literal, NamedTuple

from nav2_triage.application.experiments.comparison import (
    TimingComparison,
    advance_repeats,
    compare,
)
from nav2_triage.application.experiments.contracts import (
    Experiment,
    Frozen,
    TimingAnchor,
    TimingInput,
)
from nav2_triage.application.experiments.patterns import TimingPatterns, patterns
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.evidence import Digest, RunId
from nav2_triage.domain.incident import Nanoseconds

Assessment = Literal["supported", "partial", "conflict", "insufficient"]
Reason = Literal[
    "no_anchor",
    "uncertain_observation",
    "missing_history",
    "clock_regression",
    "event_fresh",
    "header_advanced",
    "unverified_control",
    "grid_missed_event",
    "residual_timeout",
    "near_threshold",
    "mixed_window",
    "repeat_cleared",
]
NextCheck = Literal[
    "collect_monitor_scan",
    "check_clock",
    "check_other_sources",
    "check_transport",
    "extend_window",
    "check_sampling",
    "review_original",
]


class Ruling(NamedTuple):
    assessment: Assessment
    reason: Reason
    next_check: NextCheck


class HypothesisReview(Contract):
    schema_version: Literal["hypothesis-review/v1"] = "hypothesis-review/v1"
    scope: Literal["timing_model_only"] = "timing_model_only"
    hypothesis: Literal["repeat_explains_event_timeout"] = "repeat_explains_event_timeout"
    origin: Literal["investigation_lead", "experiment_probe"]
    experiment_id: RunId
    run_id: RunId
    plan_sha256: Digest
    comparison_sha256: Digest
    patterns_sha256: Digest
    anchor: TimingAnchor | None
    offset_ns: Nanoseconds | None
    adjusted_age_ns: Nanoseconds | None
    timeout_ns: Nanoseconds
    assessment: Assessment
    reason: Reason
    next_check: NextCheck
    stop: Literal["await_operator"] = "await_operator"
    root_cause_verified: Literal[False] = False


class Analysis(NamedTuple):
    comparison: TimingComparison
    profile: TimingPatterns
    feedback: HypothesisReview


def _rule(
    anchor: TimingAnchor,
    candidate_age: int,
    control: TimingComparison,
    profile: TimingPatterns,
    regressed: bool,
    sampled: bool,
) -> Ruling:
    timeout = int(profile.timeout_ns)
    tolerance = int(anchor.alignment_ns)
    age = int(anchor.observed_age_ns)
    if regressed:
        return Ruling("insufficient", "clock_regression", "check_clock")
    if anchor.scan_state == "uncertain":
        return Ruling("insufficient", "uncertain_observation", "collect_monitor_scan")
    if anchor.scan_state == "fresh":
        return Ruling("conflict", "event_fresh", "check_other_sources")
    if not anchor.previous_scan_id:
        return Ruling("insufficient", "missing_history", "collect_monitor_scan")
    if candidate_age == age:
        return Ruling("conflict", "header_advanced", "check_transport")
    if not control.blackout.stale_ticks:
        return Ruling("insufficient", "unverified_control", "extend_window")
    if not sampled:
        return Ruling("insufficient", "grid_missed_event", "check_sampling")
    if candidate_age > timeout + tolerance:
        return Ruling("partial", "residual_timeout", "check_transport")
    if candidate_age + tolerance >= timeout:
        return Ruling("partial", "near_threshold", "check_sampling")
    if control.candidate.stale_ticks or len(profile.groups) > 1:
        return Ruling("partial", "mixed_window", "review_original")
    return Ruling("supported", "repeat_cleared", "review_original")


def analyze(job: Experiment, data: TimingInput) -> Analysis:
    """Rebuild all inputs from one receipt. No client summaries, new jobs or model calls."""
    control = compare(job, data)
    profile = patterns(job, data)
    anchor = Frozen(plan=job.plan, timing=data).plan.anchor
    ruling = Ruling("insufficient", "no_anchor", "collect_monitor_scan")
    offset = adjusted = None
    if anchor:
        at = int(anchor.event_ns)
        offset = str(at - int(data.window.start_ns))
        # A monitor event can fall between grid points. Never round to a future scan.
        candidate, _, regressed = advance_repeats(data)
        log, last = next(
            (int(log), int(header)) for log, header in reversed(candidate.scans) if int(log) < at
        )
        adjusted = str(at - last)
        # Require a stale grid sample of this very scan at or before the event.
        # Stale intervals later in the window must never supply this evidence.
        step = data.tick_ms * 1_000_000
        tick = at - int(offset) % step
        sampled = tick >= log and int(anchor.observed_age_ns) - (at - tick) > int(data.timeout_ns)
        ruling = _rule(anchor, int(adjusted), control, profile, regressed, sampled)
    feedback = HypothesisReview(
        origin="investigation_lead"
        if anchor and anchor.history == "repeated_stamp"
        else "experiment_probe",
        experiment_id=job.experiment_id,
        run_id=job.plan.request.run_id,
        plan_sha256=job.plan_sha256,
        comparison_sha256=fingerprint(control),
        patterns_sha256=fingerprint(profile),
        anchor=anchor,
        offset_ns=offset,
        adjusted_age_ns=adjusted,
        timeout_ns=data.timeout_ns,
        assessment=ruling.assessment,
        reason=ruling.reason,
        next_check=ruling.next_check,
    )
    return Analysis(control, profile, feedback)
