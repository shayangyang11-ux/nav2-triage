"""Offline D01 policy for reproducible protocol tests. Reads only the current request."""

from typing import Literal

from nav2_triage.harness.protocol import (
    Action,
    Citation,
    Collect,
    Context,
    Inspect,
    Quote,
    Reply,
    Submit,
    Usage,
)


def choose(context: Context) -> Action:
    results = {r.tool: r.result for r in context.receipts}
    refs = tuple(
        Citation(call_id=r.call_id, evidence_ids=r.result.evidence_ids)
        for r in context.receipts
        if not r.cached_from
    )

    def inspect(name: str) -> Inspect:
        return Inspect(kind="inspect", tool=name, arguments=context.scope)

    def collect(need: str) -> Collect:
        return Collect(kind="collect", need=need, citations=refs)

    def submit(verdict: str) -> Submit:
        return Submit(kind="submit", verdict=verdict, citations=refs)

    if "inspect_recording" not in results:
        return inspect("inspect_recording")
    if "inspect_clock" not in results:
        return inspect("inspect_clock")
    if results["inspect_clock"].get("comparable") != "yes":
        return collect("clock_alignment")
    motion = results.get("trace_velocity_chain")
    if motion is None:
        return inspect("trace_velocity_chain")
    if any(
        motion.get(role) == "blocked"
        for role in ("upstream", "smoothed", "arbiter", "output", "odometry")
    ):
        return collect("motion_coverage")
    if motion.get("odometry") == "moving":
        return submit("no_stop_observed")
    if motion.status != "ok" and motion.get("boundary") in (None, "unknown"):
        return collect("motion_coverage")
    nav = results.get("inspect_navigation")
    if nav is None:
        if not any(t.name == "inspect_navigation" for t in context.tools):
            return collect("goal_status")
        if context.guidance and context.guidance.options:
            return inspect(context.guidance.options[0].tool)
        return inspect("inspect_navigation")
    goal = nav.get("goal")
    if goal not in ("executing", "succeeded", "canceled"):
        return collect("goal_status")
    obs = results.get("inspect_observation")
    if obs is None:
        if not any(t.name == "inspect_observation" for t in context.tools):
            return collect("review_conflict")
        return inspect("inspect_observation")
    if context.feedback == "unsupported_verdict" or "ambiguous_monitor" in obs.quality_flags:
        return collect("review_conflict")
    monitor, scan = obs.get("monitor"), obs.get("scan")
    if motion.status != "ok" and (goal != "executing" or monitor != "none"):
        return collect("review_conflict")
    if goal in ("succeeded", "canceled"):
        return submit("expected_stop") if monitor == "none" else collect("review_conflict")
    boundary = motion.get("boundary")
    if boundary == "unknown" or (
        monitor != "none"
        and boundary not in ("upstream_to_output", "smoothed_to_output", "arbiter_to_output")
    ):
        return collect("review_conflict")
    if monitor != "none" and obs.get("configuration") in ("missing", "conflict"):
        return collect("review_conflict")
    if (
        monitor == "invalid_source"
        and not {"inspect_scan_history", "inspect_tf_log", "inspect_tf_chain"} & results.keys()
    ):
        if context.guidance and context.guidance.options:
            return inspect(context.guidance.options[0].tool)
        offered = {t.name for t in context.tools}
        if scan == "fresh" and "inspect_tf_chain" in offered:
            return inspect("inspect_tf_chain")
        if scan == "fresh" and "inspect_tf_log" in offered:
            return inspect("inspect_tf_log")
        if "inspect_scan_history" in offered:
            return inspect("inspect_scan_history")
        if "inspect_tf_log" in offered:
            return inspect("inspect_tf_log")
    if monitor == "invalid_source" and obs.get("configuration") == "limited":
        return submit("boundary_localized")
    if monitor == "invalid_source" and scan == "stale":
        return submit("mechanism_supported")
    if monitor in ("configured_stop", "other_stop") and scan == "stale":
        return collect("review_conflict")
    if monitor == "configured_stop" and scan == "fresh" and obs.get("valid_return") == "yes":
        return submit("expected_stop")
    return submit("boundary_localized")


class ScriptedModel:
    model_id = "scripted_d01_v1"
    accounting: Literal["offline_bytes", "provider_tokens"] = "offline_bytes"

    def quote(self, context: Context) -> Quote:
        return Quote(input_tokens=len(context.model_dump_json().encode()), cost_microusd=0)

    def select(self, context: Context) -> Action:
        return choose(context)

    def respond(self, context: Context, *, timeout_ms: int) -> Reply:
        raw = self.select(context).model_dump_json()
        return Reply(
            content=raw,
            usage=Usage(
                input_tokens=self.quote(context).input_tokens,
                output_tokens=len(raw.encode()),
                cost_microusd=0,
            ),
        )
