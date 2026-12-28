"""The model can propose a category. Only local code authors a publishable decision."""

from dataclasses import dataclass

from nav2_triage.diagnostics.baseline import diagnose
from nav2_triage.diagnostics.capabilities import FOLLOWUPS
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.verdict import Decision
from nav2_triage.harness.protocol import Collect, Final, Receipt, Rejection

BASE = frozenset({"inspect_recording", "inspect_clock"})
FULL = BASE | {"trace_velocity_chain", "inspect_navigation", "inspect_observation"}
INVALID_SOURCE = {"invalid_source_unresolved", "invalid_source_with_stale_scan"}


def references_match(report: Preflight, receipts: tuple[Receipt, ...]) -> bool:
    """Bind even the last receipt to this snapshot before exposing it to a model."""
    evidence = {e.evidence_id: e for e in report.evidence}
    for receipt in receipts:
        for ref in receipt.result.evidence_ids:
            row = evidence.get(ref)
            if (
                row is None
                or row.run_id != report.run_id
                or row.input_sha256 != report.input_sha256
                or row.recording_sha256 != report.recording_sha256
                or row.incident_id != report.incident_id
            ):
                return False
    return True


@dataclass(frozen=True, slots=True)
class Review:
    report: Preflight

    def __call__(self, action: Final, receipts: tuple[Receipt, ...]) -> Decision | Rejection:
        by_tool = {r.tool: r.result for r in receipts if not r.cached_from}
        if not BASE <= by_tool.keys():
            return Rejection(code="missing_preflight")
        if not references_match(self.report, receipts):
            return Rejection(code="foreign_evidence")
        # Re-evaluate the immutable source. Never trust model summaries or its chosen reason.
        baseline = diagnose(self.report)
        expected = baseline.decision
        if not self.report.clock.comparable:
            need = "clock_alignment"
        elif "trace_velocity_chain" not in by_tool:
            return Rejection(code="missing_motion_check")
        elif expected.reason in (
            "unconfirmed_motion_transition",
            "incomplete_velocity_chain",
            "unverified_odometry",
            "incompatible_motion_command",
        ):
            need = "motion_coverage"
        elif expected.verdict == "no_stop_observed":
            need = "none"
        elif expected.reason == "navigation_unavailable":
            need = "goal_status"
        elif "inspect_navigation" not in by_tool:
            return Rejection(code="missing_navigation_check")
        elif expected.reason == "unresolved_goal":
            need = "goal_status"
        elif expected.reason == "observation_unavailable":
            need = "review_conflict"
        elif not FULL <= by_tool.keys():
            return Rejection(code="missing_observation_check")
        else:
            need = "review_conflict"
        if (
            self.report.deployment
            and self.report.deployment.investigation
            and expected.reason in INVALID_SOURCE
            and by_tool.keys().isdisjoint(FOLLOWUPS)
        ):
            return Rejection(code="missing_followup")
        if isinstance(action, Collect):
            if expected.verdict != "inconclusive" or action.need != need:
                return Rejection(code="unsupported_collection")
        elif action.verdict != expected.verdict or expected.verdict == "inconclusive":
            return Rejection(code="unsupported_verdict")
        elif not by_tool["trace_velocity_chain"].evidence_ids:
            return Rejection(code="missing_motion_evidence")
        return expected
