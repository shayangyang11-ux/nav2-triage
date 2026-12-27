"""Deterministic repair triage. Output is evidence for a reviewer, never a write capability."""

from typing import Literal, Self

from pydantic import model_validator

from nav2_triage.application.experiments.stamp_check import StampCheck, check_stamps
from nav2_triage.application.launch_trace import LaunchContext, LaunchTrace
from nav2_triage.application.monitor_readback import RuntimeReview
from nav2_triage.application.ports import InputError
from nav2_triage.domain.collector import fingerprint
from nav2_triage.domain.contracts import Contract
from nav2_triage.domain.incident import Nanoseconds

type Status = Literal["offline_candidate", "request_evidence", "hold_protection", "no_change"]
type Need = Literal[
    "incident_configuration",
    "source_attribution",
    "monitor_event",
    "scan_history",
    "clock_alignment",
    "delivery_trace",
    "tf_chain",
    "launch_binding",
    "runtime_drift",
    "deployment_identity",
    "incident_readback",
    "device_identity",
    "driver_timestamps",
    "protection_baseline",
]


class StampProposal(Contract):
    action: Literal["preserve_acquisition_stamp"] = "preserve_acquisition_stamp"
    target_source: str
    target_topic: str
    keep_timeout_ns: Nanoseconds
    verification: tuple[
        Literal["reproduce_stop"],
        Literal["same_input_recovery"],
        Literal["normal"],
        Literal["blackout"],
        Literal["expired_frames"],
        Literal["obstacle"],
    ] = (
        "reproduce_stop",
        "same_input_recovery",
        "normal",
        "blackout",
        "expired_frames",
        "obstacle",
    )


class RepairAdvice(Contract):
    schema_version: Literal["repair-advice/v1"] = "repair-advice/v1"
    policy: Literal["d01_stamp_review/v1"] = "d01_stamp_review/v1"
    scope: Literal["review_only"] = "review_only"
    status: Status
    basis: LaunchTrace | RuntimeReview
    event_check: StampCheck | None
    protection_fields: tuple[str, ...]
    needs: tuple[Need, ...]
    proposal: StampProposal | None

    @model_validator(mode="after")
    def check_scope(self) -> Self:
        runtime = self.basis if isinstance(self.basis, RuntimeReview) else None
        trace = self.basis.trace if isinstance(self.basis, RuntimeReview) else self.basis
        baseline = trace.parameters.baseline
        if self.protection_fields != _protection(trace, runtime):
            raise ValueError("Missing or unexpected protection flags")
        if self.event_check and (
            baseline.observation.evidence_ids[:2]
            != (self.event_check.monitor_id, self.event_check.frames[-1].evidence_id)
            or self.event_check.age_ns != baseline.observation.scan_age_ns
            or self.event_check.timeout_ns != baseline.review.timeout_ns
        ):
            raise ValueError("Event and incident differ")
        if (self.status == "offline_candidate") != (self.proposal is not None):
            raise ValueError("Only an offline candidate can have a proposal")
        if bool(self.protection_fields) != (self.status == "hold_protection"):
            raise ValueError("Protection changes require review")
        if self.proposal and (
            not self.event_check
            or self.event_check.result != "repeat_explains_age"
            or self.event_check.tf_log_id
            or self.proposal.keep_timeout_ns != self.event_check.timeout_ns
            or self.proposal.target_source != baseline.review.selected_source
            or baseline.decision.reason != "invalid_source_with_stale_scan"
            or baseline.review.status != "consistent"
            or self.proposal.target_source not in baseline.review.timeout_sources
            or self.proposal.keep_timeout_ns != trace.parameters.candidate.review.timeout_ns
            or (runtime and any(row.status != "same" for row in runtime.rows))
        ):
            raise ValueError("Unsupported stamp proposal")
        return self


def _protection(trace: LaunchTrace, runtime: RuntimeReview | None) -> tuple[str, ...]:
    diff = trace.parameters
    a, b = diff.baseline.review, diff.candidate.review
    fields: set[str] = {r.field for r in runtime.rows if r.risk} if runtime else set()
    if a.status != "missing" and b.status != "missing":
        for name in set(a.timeout_sources) - set(b.timeout_sources):
            fields.add(
                f"source.{name}.enabled"
                if name not in b.active_sources
                else f"source.{name}.timeout_ns"
            )
        for name in set(a.stop_zones) - set(b.stop_zones):
            fields.add(
                f"zone.{name}.enabled"
                if any(c.field == f"zone.{name}.enabled" for c in diff.changes)
                else f"zone.{name}.action_type"
            )
        timeouts = {f"source.{name}.timeout_ns" for name in a.timeout_sources}
        for c in diff.changes:
            if (
                c.field in timeouts
                and c.before
                and c.after
                and isinstance(c.before.value, str)
                and isinstance(c.after.value, str)
                and int(c.after.value) > int(c.before.value)
            ):
                fields.add(c.field)
    return tuple(sorted(fields))


def advise(context: LaunchContext, runtime: RuntimeReview | None = None) -> RepairAdvice:
    trace = context.trace
    diff = trace.parameters
    a, b = diff.baseline, diff.candidate
    evidence = context.evidence
    if (
        evidence.run_id != diff.run_id
        or evidence.input_sha256 != a.input_sha256
        or evidence.recording_sha256 != diff.recording_sha256
        or (
            runtime
            and (runtime.trace != trace or runtime.sample_sha256 != fingerprint(runtime.sample))
        )
    ):
        raise InputError("unrelated_evidence", "Rebuild advice from the same incident and launch")
    check = check_stamps(evidence, a, diff.rules)
    protection = _protection(trace, runtime)
    needs: list[Need] = []
    if protection:
        needs.append("protection_baseline")
    if not evidence.clock.comparable:
        needs.append("clock_alignment")
    if a.review.status in ("missing", "conflict") or b.review.status in ("missing", "conflict"):
        needs.append("incident_configuration")
    if a.review.status == "limited" or b.review.status == "limited":
        needs.append("source_attribution")
    if any(s.kind == "other_node" for s in trace.inputs.layers):
        needs.append("launch_binding")
    if runtime:
        if runtime.commit_declaration == "conflict" or runtime.version_declaration == "conflict":
            needs.append("deployment_identity")
        if any(row.status != "same" for row in runtime.rows):
            needs.append("runtime_drift")

    proposal = None
    status: Status
    if protection:
        status = "hold_protection"
    elif a.decision.verdict in ("expected_stop", "no_stop_observed") and not needs:
        status = "no_change"
    else:
        source = a.review.selected_source
        if not source or a.review.timeout_sources != (source,):
            needs.append("source_attribution")
        if (
            source != b.review.selected_source
            or a.review.timeout_ns != b.review.timeout_ns
            or a.review.active_sources != b.review.active_sources
            or diff.impact in ("observation_changed", "decision_changed", "unresolved")
        ):
            needs.append("launch_binding")
        if a.decision.reason != "invalid_source_with_stale_scan":
            if a.review.status != "limited":
                needs.append("monitor_event")
        elif not check or check.result == "missing_anchor":
            needs.append("scan_history")
        elif check.result == "clock_regression":
            needs.append("clock_alignment")
        elif check.result != "repeat_explains_age":
            needs.append("delivery_trace")
        if check and check.tf_log_id:
            needs.append("tf_chain")
        if not needs and check and source:
            sample = next(
                e for e in evidence.evidence if e.evidence_id == check.frames[-1].evidence_id
            )
            proposal = StampProposal(
                target_source=source, target_topic=sample.topic, keep_timeout_ns=check.timeout_ns
            )
            status = "offline_candidate"
            needs.extend(("driver_timestamps", "tf_chain"))
        else:
            status = "request_evidence"

    # Field evidence is tracked separately from eligibility for an offline experiment.
    if status != "no_change":
        if not runtime or runtime.timing != "within":
            needs.append("incident_readback")
        if (
            not runtime
            or runtime.commit_declaration != "consistent"
            or runtime.version_declaration != "consistent"
        ):
            needs.append("deployment_identity")
        if not context.manifest.deployment or not context.manifest.deployment.device:
            needs.append("device_identity")
    return RepairAdvice(
        status=status,
        basis=runtime or trace,
        event_check=check,
        protection_fields=protection,
        needs=tuple(dict.fromkeys(needs)),
        proposal=proposal,
    )
