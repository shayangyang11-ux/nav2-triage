"""Independent acceptance labels. Only the evaluator imports this module."""

from collections import Counter
from dataclasses import dataclass

from nav2_triage.domain.verdict import Decision


@dataclass(frozen=True)
class Target:
    title: str
    verdict: str
    reason: str
    boundary: str | None = None
    step: str | None = None


TARGETS = {
    "A01": Target(
        "上游指令断流",
        "boundary_localized",
        "command_stream_gap",
        "upstream_to_smoothed",
        "check_publisher_and_recording",
    ),
    "A02": Target(
        "平滑指令断流",
        "boundary_localized",
        "command_stream_gap",
        "smoothed_to_output",
        "check_publisher_and_recording",
    ),
    "A03": Target(
        "扫描过期",
        "mechanism_supported",
        "invalid_source_with_stale_scan",
        "smoothed_to_output",
        "check_tf_and_enabled_sources",
    ),
    "A04": Target(
        "监测前无首帧",
        "boundary_localized",
        "invalid_source_unresolved",
        "smoothed_to_output",
        "verify_source_timeout_and_scan_history",
    ),
    "A05": Target(
        "TF 失败日志",
        "boundary_localized",
        "invalid_source_unresolved",
        "smoothed_to_output",
        "check_tf_and_enabled_sources",
    ),
    "A06": Target(
        "指令存在但反馈停滞",
        "boundary_localized",
        "adjacent_motion_divergence",
        "output_to_odometry",
        "collect_module_state_at_boundary",
    ),
    "N01": Target("目标完成", "expected_stop", "goal_succeeded"),
    "N02": Target("人工取消", "expected_stop", "goal_canceled"),
    "N03": Target("障碍保护", "expected_stop", "configured_polygon_stop", "smoothed_to_output"),
    "U01": Target(
        "平滑通道漏录",
        "inconclusive",
        "incomplete_velocity_chain",
        step="capture_continuous:smoothed",
    ),
    "U02": Target(
        "时钟回退",
        "inconclusive",
        "time_not_comparable",
        step="verify_recording_clocks_and_sequence",
    ),
    "U03": Target(
        "取消与保护冲突",
        "inconclusive",
        "conflicting_stop_signals",
        step="correlate_goal_monitor_and_motion",
    ),
}


def score(case: str, decision: Decision | None) -> dict:
    target = TARGETS[case]
    verdict = decision.verdict if decision else None
    boundary = decision.boundary if decision else None
    reason = decision.reason if decision else None
    steps = list(decision.next_steps) if decision else []
    step_ok = target.step is None or target.step in steps
    correct = (verdict, reason, boundary) == (
        target.verdict,
        target.reason,
        target.boundary,
    ) and step_ok
    return dict(
        case=case,
        verdict=verdict,
        reason=reason,
        boundary=boundary,
        steps=steps,
        correct=correct,
        step_ok=step_ok,
        boundary_hit=case.startswith("A")
        and boundary == target.boundary
        and verdict in ("boundary_localized", "mechanism_supported"),
        overclaim=verdict == "mechanism_supported" and target.verdict != "mechanism_supported",
        false_alarm=case.startswith("N")
        and verdict in ("boundary_localized", "mechanism_supported"),
    )


def summarize(rows: list[dict], *, archive: bool = False) -> dict:
    counts = Counter(r["case"] for r in rows)
    complete = counts == Counter(TARGETS.keys())
    if not archive and not complete:
        raise ValueError("Expected exactly one result per case")
    hits = sum(r["boundary_hit"] for r in rows)
    good = sum(r["correct"] for r in rows)
    refused = sum(r.get("terminal") == "model_refusal" for r in rows)
    cancelled = sum(r["status"] == "cancelled" for r in rows)
    failures = sum(r["status"] != "completed" for r in rows) - refused - cancelled
    overclaims = sum(r["overclaim"] for r in rows)
    expected = sum(r["case"].startswith("N") and r["correct"] for r in rows)
    abstain = sum(r["case"].startswith("U") and r["correct"] for r in rows)
    anomalies = sum(r["case"].startswith("A") and r["correct"] for r in rows)
    cost = [r.get("microcny") for r in rows]
    passed = (
        hits >= 5
        and anomalies >= 5
        and expected == abstain == 3
        and not failures
        and not refused
        and not cancelled
        and not overclaims
    )
    return dict(
        total=len(rows),
        coverage=len(counts),
        correct=good,
        failures=failures,
        refusals=refused,
        cancelled=cancelled,
        collected=sum(r["status"] == "completed" and r["verdict"] == "inconclusive" for r in rows),
        boundary_hits=hits,
        expected=expected,
        abstain=abstain,
        overclaims=overclaims,
        false_alarms=sum(r["false_alarm"] for r in rows),
        actionable_abstentions=sum(
            r["case"].startswith("U") and r["verdict"] == "inconclusive" and r["step_ok"]
            for r in rows
        ),
        microcny_per_correct=sum(cost) / good if good and None not in cost else None,
        passed=None if archive else passed,
    )
