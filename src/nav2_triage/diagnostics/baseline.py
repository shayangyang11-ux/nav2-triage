"""Versioned D01 rule baseline over already-normalized evidence. No model or I/O."""

from nav2_triage.diagnostics.capabilities import selected_tools
from nav2_triage.diagnostics.configuration import review_parameters, stop_zones
from nav2_triage.diagnostics.navigation import inspect_navigation
from nav2_triage.diagnostics.observation import inspect_observation
from nav2_triage.diagnostics.velocity_chain import (
    interruption,
    localize,
    response_aligned,
    trace_velocity_chain,
)
from nav2_triage.domain.control_chain import EDGES
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.verdict import Decision, Diagnosis, Motion, Navigation, Observation, Rules


def _abstain(reason: str, *steps: str) -> Decision:
    return Decision(verdict="inconclusive", reason=reason, next_steps=steps)


def _decide(
    report: Preflight,
    rules: Rules,
    chain: tuple[Motion, ...],
    navigation: Navigation,
    observation: Observation,
) -> Decision:
    if not report.clock.comparable:
        return _abstain("time_not_comparable", "verify_recording_clocks_and_sequence")
    odom = chain[-1]
    if odom.state == "blocked":
        return _abstain("unverified_odometry", "collect_independent_odometry")
    if any(m.state == "blocked" for m in chain[:-1]):
        return _abstain("incompatible_motion_command", "check_command_mapping_and_kinematics")
    if odom.state == "moving":
        return Decision(
            verdict="no_stop_observed",
            reason="continuous_odometry_motion",
            limitations=("odometry_only",),
        )
    if odom.state != "stopped":
        return _abstain(
            "unconfirmed_motion_transition", "capture_continuous_odometry_before_and_after_stop"
        )
    missing = [m for m in chain if m.state not in ("moving", "stopped")]
    gap = interruption(report, chain, rules)
    if missing and gap is None:
        return _abstain(
            "incomplete_velocity_chain", *(f"capture_continuous:{m.role}" for m in missing)
        )
    if navigation.state == "blocked" and "inspect_navigation" not in selected_tools(report):
        return _abstain("navigation_unavailable", "check_navigation_capability_and_recording")
    if navigation.state in ("ambiguous", "aborted", "unknown", "blocked"):
        return _abstain("unresolved_goal", "check_goal_uuid_and_action_transitions")
    if observation.issue == "observation_unavailable":
        return _abstain("observation_unavailable", "check_monitor_and_scan_capabilities")
    monitor = observation.monitor
    if observation.issue == "ambiguous_monitor":
        return _abstain("conflicting_monitor_events", "check_monitor_transition_order")
    terminal = navigation.state in ("succeeded", "canceled")
    if terminal:
        if (monitor and monitor.action_type == 1) or any(m.state != "stopped" for m in chain):
            return _abstain("conflicting_stop_signals", "correlate_goal_monitor_and_motion")
        if not response_aligned(chain, rules):
            return _abstain("inconsistent_response_time", "verify_command_to_odometry_delay")
        return Decision(
            verdict="expected_stop",
            reason=f"goal_{navigation.state}",
            limitations=("temporal_association_only",),
        )
    if gap:
        if monitor and monitor.action_type == 1:
            return _abstain("conflicting_stop_signals", "correlate_goal_monitor_and_motion")
        return Decision(
            verdict="boundary_localized",
            reason="command_stream_gap",
            boundary=gap,
            limitations=("recording_loss_not_excluded",),
            next_steps=("check_publisher_and_recording",),
        )
    boundary = localize(chain, rules)
    if boundary is None:
        return _abstain("no_unique_boundary", "check_stage_timestamps_and_controller_events")
    if monitor and monitor.action_type == 1:
        if boundary != EDGES.get((chain[-3].role, chain[-2].role)):
            return _abstain("monitor_chain_conflict", "verify_monitor_routing_and_timing")
        review = review_parameters(report, monitor)
        if review and review.status in ("missing", "conflict"):
            return Decision(
                verdict="inconclusive",
                reason="configuration_" + review.status,
                boundary=boundary,
                limitations=("monitor_configuration_unverified",),
                next_steps=("capture_monitor_parameters",)
                if review.status == "missing"
                else ("reconcile_monitor_parameters",),
            )
        if monitor.polygon_name == "invalid source":
            if review and review.status == "limited":
                return Decision(
                    verdict="boundary_localized",
                    reason="invalid_source_unresolved",
                    boundary=boundary,
                    limitations=("source_attribution_unverified",),
                    next_steps=("capture_enabled_sources",),
                )
            if observation.state == "stale":
                return Decision(
                    verdict="mechanism_supported",
                    reason="invalid_source_with_stale_scan",
                    boundary=boundary,
                    limitations=(
                        "tf_failure_or_other_source_not_excluded",
                        "record_time_is_not_monitor_execution_time",
                    ),
                    next_steps=(
                        "check_tf_and_enabled_sources",
                        "verify_sensor_clock_and_transport",
                    ),
                )
            return Decision(
                verdict="boundary_localized",
                reason="invalid_source_unresolved",
                boundary=boundary,
                limitations=("invalid_source_is_not_a_sensor_diagnosis",),
                next_steps=(
                    "verify_source_timeout_and_scan_history",
                    "check_tf_and_enabled_sources",
                ),
            )
        configured = monitor.polygon_name in stop_zones(report, review)
        if configured and observation.state == "fresh" and observation.nearest_m is not None:
            return Decision(
                verdict="expected_stop",
                reason="configured_polygon_stop",
                boundary=boundary,
                limitations=("physical_obstacle_not_independently_verified",),
            )
        if observation.state == "stale":
            return _abstain("polygon_and_scan_conflict", "verify_polygon_source_and_timestamps")
        return Decision(
            verdict="boundary_localized",
            reason="unverified_polygon_stop",
            boundary=boundary,
            next_steps=("confirm_polygon_configuration_and_scan",),
        )
    return Decision(
        verdict="boundary_localized",
        reason="adjacent_motion_divergence",
        boundary=boundary,
        limitations=("no_causal_attribution",),
        next_steps=("collect_module_state_at_boundary",),
    )


def diagnose(report: Preflight, rules: Rules | None = None) -> Diagnosis:
    rules = rules or Rules()
    enabled = selected_tools(report)
    if "trace_velocity_chain" not in enabled:
        raise ValueError("D01 unavailable for this device")
    chain = trace_velocity_chain(report, rules)
    onset = chain[-2].onset_ns or chain[-1].onset_ns
    anchor = int(onset) if onset is not None else None
    navigation = (
        inspect_navigation(report, anchor, rules)
        if "inspect_navigation" in enabled
        else Navigation(state="blocked")
    )
    observation = (
        inspect_observation(report, anchor, rules)
        if "inspect_observation" in enabled
        else Observation(state="blocked", issue="observation_unavailable")
    )
    decision = _decide(report, rules, chain, navigation, observation)
    return Diagnosis(
        configuration=review_parameters(report, observation.monitor),
        incident_id=report.incident_id,
        run_id=report.run_id,
        input_sha256=report.input_sha256,
        recording_sha256=report.recording_sha256,
        window=report.window,
        rules=rules,
        deployment=report.deployment,
        bindings=report.bindings,
        clock_blockers=report.clock.blockers,
        warnings=report.warnings,
        velocity_chain=chain,
        navigation=navigation,
        observation=observation,
        decision=decision,
    )
