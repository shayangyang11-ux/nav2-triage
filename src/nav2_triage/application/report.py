"""Join one terminal trace to a fresh, bounded evidence snapshot for offline review."""

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from nav2_triage.application.cloud import CloudRun, approval_for
from nav2_triage.application.collection import CapturePlan, capture_plan
from nav2_triage.application.field import check_field
from nav2_triage.application.findings import findings
from nav2_triage.application.hypotheses import Hypothesis
from nav2_triage.application.investigate import Investigation, Investigator
from nav2_triage.application.ports import InputError
from nav2_triage.application.preflight import preflight
from nav2_triage.application.tools import Checks, cache_scope, snapshot_scope
from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.diagnostics.capabilities import device_plan
from nav2_triage.diagnostics.stamp_trace import trace_stamps
from nav2_triage.domain.cases import CaptureOrigin
from nav2_triage.domain.device import DevicePlan
from nav2_triage.domain.evidence import Preflight, observation_id
from nav2_triage.domain.field import FieldCheck
from nav2_triage.domain.incident import Contract
from nav2_triage.domain.stamp_trace import StampTrace
from nav2_triage.domain.transforms import TransformReview
from nav2_triage.domain.verdict import Decision, Diagnosis, Rules
from nav2_triage.harness.ledger import Ledger, ledger


def _transform_attachment(snapshot: Preflight, run: Investigation) -> TransformReview | None:
    if run.decision and any(r.tool == "inspect_tf_chain" for r in run.trace.receipts):
        return Checks(snapshot, run.rules).transform_review()
    return None


def _stamp_attachment(snapshot: Preflight, run: Investigation) -> StampTrace | None:
    # Old clock receipts did not request this projection. Keep archived reports readable.
    if any(r.tool == "inspect_clock" and r.result.get("stamp_result") for r in run.trace.receipts):
        return trace_stamps(snapshot, run.rules)
    return None


class Report(Contract):
    stamp_trace: StampTrace | None = Field(default=None, exclude_if=lambda v: v is None)
    field_check: FieldCheck | None = Field(default=None, exclude_if=lambda v: v is None)
    capture: CaptureOrigin | None = Field(default=None, exclude_if=lambda v: v is None)
    runtime: Ledger | None = Field(default=None, exclude_if=lambda v: v is None)
    capture_plan: CapturePlan | None = Field(default=None, exclude_if=lambda v: v is None)
    transform_review: TransformReview | None = Field(default=None, exclude_if=lambda v: v is None)
    hypotheses: tuple[Hypothesis, ...] = Field(default=(), exclude_if=lambda v: not v)
    plan: DevicePlan | None = Field(default=None, exclude_if=lambda v: v is None)
    schema_version: Literal["1"] = "1"
    snapshot: Preflight
    investigation: Investigation
    diagnosis: Diagnosis | None
    cloud: CloudRun | None = Field(default=None, exclude_if=lambda v: v is None)
    rule_fallback: Decision | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def check_links(self) -> Self:
        snapshot, run = self.snapshot, self.investigation
        if self.capture and (
            self.capture.task_id != snapshot.incident_id
            or self.capture.recording_sha256 != snapshot.recording_sha256
        ):
            raise ValueError("Unrelated capture provenance")
        if self.runtime != (ledger(run.trace) if run.trace.cache_scope else None):
            raise ValueError("Runtime ledger differs from the trace")
        if run.trace.cache_scope not in (None, cache_scope(run.rules)):
            raise ValueError("Unsupported cache scope for report review")
        if self.plan != device_plan(snapshot):
            raise ValueError("Device plan differs from the supplied evidence")
        if self.plan and (
            "trace_velocity_chain" not in self.plan.enabled_tools
            or run.trace.tools != Checks(snapshot, run.rules).registry().specs
        ):
            raise ValueError("Unavailable tool in investigation")
        if (self.cloud is None) != (run.trace.accounting == "offline_bytes"):
            raise ValueError("Provider provenance missing or unexpected")
        if self.cloud:
            disclosure = self.cloud.disclosure
            profile = disclosure.profile
            if (
                approval_for(disclosure) != self.cloud.approval
                or disclosure.input_sha256 != snapshot.input_sha256
                or disclosure.rule_version != run.rules.version
                or profile.model_id != run.trace.model_id
                or disclosure.limits != run.trace.limits
            ):
                raise ValueError("Provider or disclosure mismatch")
            for event in run.trace.events:
                usage = event.usage
                if event.kind == "response" and (
                    not event.returned_model or (usage is None and run.trace.metrics.usage_known)
                ):
                    raise ValueError("Incomplete cloud response provenance")
                if usage and (
                    usage.cost_microusd
                    or usage.cost_microcny
                    != (
                        usage.input_tokens * profile.input_microcny_per_token
                        + usage.output_tokens * profile.output_microcny_per_token
                    )
                ):
                    raise ValueError("Rate mismatch")
        fallback = (
            diagnose(snapshot, run.rules).decision
            if self.cloud and run.trace.status == "failed"
            else None
        )
        if self.rule_fallback != fallback:
            raise ValueError("Invalid rule fallback")
        if (
            snapshot.run_id != run.trace.run_id
            or snapshot.incident_id != run.incident_id
            or snapshot.input_sha256 != run.input_sha256
            or snapshot.recording_sha256 != run.recording_sha256
            or snapshot_scope(snapshot) != run.trace.scope
            or run.rules != Rules(version=run.rules.version)
        ):
            raise ValueError("Investigation does not match the recording or rule version")
        ids: set[str] = set()
        for row in snapshot.evidence:
            sample = row.sample
            ref = observation_id(
                snapshot.run_id,
                snapshot.input_sha256,
                row.role,
                sample.channel_id,
                sample.ordinal,
                sample.payload_sha256,
            )
            if (
                ref in ids
                or row.evidence_id != ref
                or row.run_id != snapshot.run_id
                or row.incident_id != snapshot.incident_id
                or row.recording_sha256 != snapshot.recording_sha256
                or row.input_sha256 != snapshot.input_sha256
            ):
                raise ValueError("Duplicate or unrelated observation")
            ids.add(ref)
        for receipt in run.trace.receipts:
            if not ids.issuperset(receipt.result.evidence_ids):
                raise ValueError("Unresolved receipt reference")
        if run.decision is None:
            if self.diagnosis is not None:
                raise ValueError("Unpublished decision")
        elif (
            self.diagnosis is None
            or self.diagnosis.decision != run.decision
            or self.diagnosis != diagnose(snapshot, run.rules)
        ):
            raise ValueError("Findings differ from the verified decision")
        if self.stamp_trace != _stamp_attachment(snapshot, run):
            raise ValueError("Stamp trace differs from replayed evidence")
        if self.stamp_trace:
            expected = Checks(snapshot, run.rules).clock()
            if any(r.result != expected for r in run.trace.receipts if r.tool == "inspect_clock"):
                raise ValueError("Clock receipt differs from replayed evidence")
        if self.hypotheses != findings(snapshot, run):
            raise ValueError("Hypotheses differ from replayed evidence")
        if self.transform_review != _transform_attachment(snapshot, run):
            raise ValueError("Transform attachment differs from replayed evidence")
        if self.capture_plan != capture_plan(snapshot, run, from_capture=self.capture is not None):
            raise ValueError("Capture plan differs from replayed evidence")
        if self.field_check != check_field(self.capture, snapshot, self.diagnosis):
            raise ValueError("Motion comparison differs from replayed evidence")
        return self


def cloud_report(snapshot: Preflight, result: Investigation, audit: CloudRun) -> Report:
    baseline = diagnose(snapshot, result.rules)
    return Report(
        runtime=ledger(result.trace) if result.trace.cache_scope else None,
        capture_plan=capture_plan(snapshot, result),
        stamp_trace=_stamp_attachment(snapshot, result),
        transform_review=_transform_attachment(snapshot, result),
        hypotheses=findings(snapshot, result),
        plan=device_plan(snapshot),
        snapshot=snapshot,
        investigation=result,
        cloud=audit,
        diagnosis=baseline if result.decision else None,
        rule_fallback=baseline.decision if result.trace.status == "failed" else None,
    )


def build_report(
    path: Path,
    investigator: Investigator,
    *,
    archived: Investigation | None = None,
    capture: CaptureOrigin | None = None,
) -> Report:
    snapshot = preflight(
        path, investigator.reader, run_id=archived.trace.run_id if archived else None
    )
    result = archived or investigator.run_snapshot(snapshot)
    try:
        diagnosis = diagnose(snapshot, result.rules) if result.decision else None
        return Report(
            capture=capture,
            field_check=check_field(capture, snapshot, diagnosis),
            runtime=ledger(result.trace) if result.trace.cache_scope else None,
            capture_plan=capture_plan(snapshot, result, from_capture=capture is not None),
            stamp_trace=_stamp_attachment(snapshot, result),
            transform_review=_transform_attachment(snapshot, result),
            hypotheses=findings(snapshot, result),
            plan=device_plan(snapshot),
            snapshot=snapshot,
            investigation=result,
            diagnosis=diagnosis,
        )
    except ValueError as exc:
        raise InputError(
            "snapshot_changed", "Recording, investigation or diagnosis no longer matches"
        ) from exc
