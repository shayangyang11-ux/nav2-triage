"""Local planning policy. The host owns the target, risk boundaries and verification set."""

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.harness.protocol import Action, Citation, Collect, Context, Inspect, Submit


class SourcePlanner(ScriptedModel):
    model_id = "source_review_v1"

    def select(self, context: Context) -> Action:
        refs = tuple(
            Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
            for r in context.receipts
        )
        if context.receipts:
            last = context.receipts[-1].result
            if last.status != "ok":
                return Collect(kind="collect", need=last.get("finding") or "source", citations=refs)
            if last.get("finding") == "member_stamp":
                return Submit(kind="submit", verdict="preserve_acquisition_stamp", citations=refs)
        if context.tools:
            return Inspect(kind="inspect", tool=context.tools[0].name, arguments=context.scope)
        return Collect(kind="collect", need="source", citations=refs)
