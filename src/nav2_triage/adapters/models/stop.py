"""Deterministic, receipt-guided local adapter for stop evidence comparisons."""

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.harness.protocol import Action, Citation, Collect, Context, Inspect, Submit


class StopPlanner(ScriptedModel):
    model_id = "local_stop_v1"

    def select(self, context: Context) -> Action:
        guide = context.guidance
        if not guide:
            raise ValueError("Expected host guidance")
        if guide.options:
            return Inspect(kind="inspect", tool=guide.options[0].tool, arguments=context.scope)
        refs = tuple(
            Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
            for r in context.receipts
        )
        if len(guide.candidates) == 1 and guide.candidates[0].status == "supported":
            return Submit(kind="submit", verdict=guide.candidates[0].name, citations=refs)
        return Collect(
            kind="collect",
            need="collect_evidence" if guide.candidates else "review_conflict",
            citations=refs,
        )
