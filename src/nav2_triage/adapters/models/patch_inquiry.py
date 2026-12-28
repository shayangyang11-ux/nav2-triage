"""Choose which probe to inspect first. A clean recovery never ends the review."""

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.harness.protocol import Action, Citation, Collect, Context, Inspect, Submit


class PatchPlanner(ScriptedModel):
    model_id = "patch_inquiry_v1"

    def select(self, context: Context) -> Action:
        rows = {r.tool: r.result for r in context.receipts}

        def check(name: str) -> Inspect:
            return Inspect(kind="inspect", tool=name, arguments=context.scope)

        if "inspect_change" not in rows:
            return check("inspect_change")
        first = rows["inspect_change"].get("priority")
        for name in (first, "recovery", "old_frames"):
            if name and name not in rows:
                return check(name)
        effects = {rows[k].get("effect") or "inconclusive" for k in ("recovery", "old_frames")}
        changed = effects & {"false_stop", "missed_stop"}
        if changed and "isolate_stamp" not in rows:
            return check("isolate_stamp")
        if "check_suite" not in rows:
            return check("check_suite")
        citations = tuple(
            Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
            for r in context.receipts
        )
        suite = rows["check_suite"]
        if (
            suite.get("total") != "12"
            or "inconclusive" in effects
            or len(changed) > 1
            or bool(changed) != (suite.get("failures") != "0")
        ):
            return Collect(kind="collect", need="review_conflict", citations=citations)
        return Submit(
            kind="submit",
            verdict=next(iter(changed), "no_regression_observed"),
            citations=citations,
        )
