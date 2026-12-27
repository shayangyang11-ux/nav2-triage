"""Local policy for scoped timing investigations. No raw bag access or remote calls."""

from nav2_triage.adapters.models.scripted import ScriptedModel
from nav2_triage.harness.protocol import Action, Citation, Collect, Context, Inspect, Submit


class SensorPlanner(ScriptedModel):
    model_id = "sensor_timing_v1"

    def select(self, context: Context) -> Action:
        results = {r.tool: r.result for r in context.receipts}
        refs = tuple(
            Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
            for r in context.receipts
        )

        def collect(need: str) -> Collect:
            return Collect(kind="collect", need=need, citations=refs)

        def inspect(tool: str) -> Inspect:
            return Inspect(kind="inspect", tool=tool, arguments=context.scope)

        if "scan_clocks" not in results:
            return inspect("scan_clocks")
        kind = results["scan_clocks"].get("pattern")
        if kind in ("header_only", "unknown"):
            return collect("source_clock")
        for tool in ("odom_continuity", "imu_continuity", "common_overlap"):
            if tool not in results and any(t.name == tool for t in context.tools):
                return inspect(tool)
        states = {r.get("state") for k, r in results.items() if k.endswith("_continuity")}
        if not states or not states <= {"continuous", "shared"}:
            return collect("reference_coverage")
        if len(states) > 1 or (
            "common_overlap" in results and results["common_overlap"].get("aligned") != "yes"
        ):
            return collect("split_paths")
        if "shared" in states:
            limit = int(results["scan_clocks"].get("threshold_ns") or "0")
            joint = results.get("common_overlap")
            stamps = (
                [joint.get("odom_header_ns"), joint.get("imu_header_ns")]
                if joint
                else [results["odom_continuity"].get("pair_header_ns")]
            )
            supported = all(d and d != "unknown" and int(d) >= limit for d in stamps)
            verdict = "shared_stamps" if kind == "both" and supported else "shared_gap"
        else:
            verdict = "record_gap" if kind == "record_only" else "scan_gap"
        return Submit(kind="submit", verdict=verdict, citations=refs)
