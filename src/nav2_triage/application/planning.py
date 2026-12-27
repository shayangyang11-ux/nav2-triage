"""Versioned D01 policy. Only the authorized catalogue and committed receipt prefix are inputs."""

from dataclasses import dataclass

from nav2_triage.application.hypotheses import reduce_hypotheses
from nav2_triage.harness.events import Journal
from nav2_triage.harness.policy import Halt
from nav2_triage.harness.protocol import Candidate, Guidance, Option, Receipt, ToolSpec

POLICY = "d01_evidence_v1"
BASIS = {
    "scan_timeout": ("inspect_observation",),
    "scan_delivery": ("inspect_scan_history",),
    "tf_lookup": ("inspect_tf_chain", "inspect_tf_log"),
}


def _candidates(rows: dict[str, Receipt], logs: bool) -> tuple[Candidate, ...]:
    obs = rows.get("inspect_observation")
    nav = rows.get("inspect_navigation")
    if not obs:
        if nav and nav.result.get("goal") != "executing":
            return ()
        return tuple(
            Candidate(name=k, status="unresolved", signal="not_checked", references=())
            for k in BASIS
        )
    if (
        obs.result.get("monitor") != "invalid_source"
        or obs.result.get("configuration") in ("missing", "conflict")
        or (nav and nav.result.get("goal") != "executing")
    ):
        return ()
    numbers = {name: i for i, name in enumerate(rows, 1)}
    return tuple(
        Candidate(
            name=h.name,
            status=h.status,
            signal=h.signal,
            references=tuple(numbers[t] for t in BASIS[h.name] if t in numbers),
        )
        for h in reduce_hypotheses(rows, logs)
    )


def _order(
    rows: dict[str, Receipt], candidates: tuple[Candidate, ...]
) -> tuple[tuple[str, str], ...]:
    if "inspect_recording" not in rows:
        return (("inspect_recording", "map_channels"),)
    if "inspect_clock" not in rows:
        return (("inspect_clock", "verify_clock"),)
    if rows["inspect_clock"].result.get("comparable") != "yes":
        return ()
    if "trace_velocity_chain" not in rows:
        return (("trace_velocity_chain", "locate_stop"),)
    motion = rows["trace_velocity_chain"].result
    boundary = motion.get("boundary")
    if (
        motion.get("odometry") == "moving"
        or (motion.status != "ok" and boundary in (None, "unknown"))
        or any(f.value == "blocked" for f in motion.facts)
    ):
        return ()
    recording = rows["inspect_recording"].result
    nav = rows.get("inspect_navigation")
    if nav and nav.result.get("goal") not in ("executing", "succeeded", "canceled"):
        return ()
    if not nav or "inspect_observation" not in rows:
        goal = ("inspect_navigation", "verify_goal")
        monitor = ("inspect_observation", "separate_monitor_stop")
        # With a localized output edge and monitor data, evaluate protection first.
        output = boundary in ("upstream_to_output", "smoothed_to_output", "arbiter_to_output")
        if output and int(recording.get("monitor_count") or "0"):
            return (monitor, goal)
        return (goal, monitor)
    if (
        not candidates
        or motion.status != "ok"
        or boundary not in ("upstream_to_output", "smoothed_to_output", "arbiter_to_output")
    ):
        return ()
    history = ("inspect_scan_history", "check_delivery")
    log = ("inspect_tf_log", "check_log")
    if not any(c.name == "scan_timeout" and c.status == "counterevidence" for c in candidates):
        return (history, log)
    chain = ("inspect_tf_chain", "resolve_transform")
    # A log can be more informative than a chain with no mapped TF input at all.
    if not any(recording.get(k) == "resolved" for k in ("tf", "tf_static")):
        return (log, history, chain)
    return (chain, log, history)


@dataclass(frozen=True, slots=True)
class EvidencePlanner:
    catalogue: tuple[ToolSpec, ...]

    def __call__(
        self,
        offered: tuple[ToolSpec, ...],
        prior: tuple[Receipt, ...],
        tools_left: int,
        steps_left: int,
    ) -> Guidance:
        rows = {r.tool: r for r in prior if not r.cached_from}
        candidates = _candidates(rows, any(s.name == "inspect_tf_log" for s in self.catalogue))
        fresh = {s.name: s for s in offered if s.name not in rows}
        order = _order(rows, candidates)
        if "inspect_navigation" not in rows and "inspect_navigation" not in fresh:
            order = tuple(item for item in order if item[0] != "inspect_observation")
        options = tuple(
            Option(tool=tool, reason=reason, timeout_ms=fresh[tool].timeout_ms)
            for tool, reason in order
            if tool in fresh
        )
        # Remaining mandatory work needs at least one check and a separate final turn.
        if options and not tools_left:
            raise Halt("tool_limit")
        if options and steps_left < 2:
            raise Halt("step_limit")
        return Guidance(
            policy=POLICY,
            tools_left=tools_left,
            steps_left=steps_left,
            candidates=candidates,
            options=options,
        )


def validate_guidance(journal: Journal) -> None:
    """Recompute advice before trusting persisted steps, including corrected requests."""
    if not any(e.guidance for e in journal.events):
        return  # Pre-policy archives and baseline runs.
    planner = EvidencePlanner(journal.tools)
    specs = {s.name: s for s in journal.tools}
    committed = spent = 0
    for e in journal.events:
        if e.kind in ("receipt", "cache_hit"):
            committed += 1
        if e.kind in ("receipt", "redispatch"):
            spent += 1
        if e.kind == "request":
            offered = tuple(specs[name] for name in e.offered or ())
            try:
                expected = planner(
                    offered,
                    journal.receipts[:committed],
                    journal.limits.tools - spent,
                    journal.limits.steps - e.step + 1,
                )
            except Halt as exc:
                raise ValueError("Unavailable planning budget") from exc
            if expected != e.guidance:
                raise ValueError("Guidance differs from the committed evidence prefix")
