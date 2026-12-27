"""Derive a read-only handoff from a completed investigation, never from model prose."""

# ruff: noqa: RUF001  # Chinese instructions use full-width punctuation.

from nav2_triage.application.investigate import Investigation
from nav2_triage.application.verify import INVALID_SOURCE
from nav2_triage.domain.capture import CapturePlan as CapturePlan
from nav2_triage.domain.capture import Purpose, Stream
from nav2_triage.domain.evidence import Preflight
from nav2_triage.domain.incident import Role, Window

INSTRUCTIONS: dict[Purpose, str] = {
    "clock_alignment": "核对各通道的时钟域、同步记录与录制顺序。对齐前不要计算跨通道时差。",
    "motion_coverage": "补录连续速度指令与独立里程计反馈，并核对控制链顺序和接口映射。",
    "goal_status": "保留目标 UUID、动作状态迁移和监测事件，核对停车时的活动目标。",
    "monitor_context": "同步记录监测器状态、观测源与控制输出，核对冲突信号的先后顺序。",
    "deployment_snapshot": "提供事发版本的节点参数、命名空间、启动重映射和运行时变更记录。",
    "source_attribution": "逐一提供启用且参与超时检查的观测源接收时间与状态，区分由哪个源触发停车。",
    "scan_delivery": "从节点启动时保留首帧、发布与订阅接收时间、QoS 和录制丢包统计，区分晚到与漏录。",
    "scan_timing": "对照连续扫描的消息头时间、发布和接收时间，检查传感器时钟与传输延迟。",
    "tf_query": "保留节点实际查询时刻、调用者、源帧和目标帧，并补齐查询两侧的变换记录。",
    "tf_connectivity": "从启动阶段保留静态外参与发布者，核对断点两侧的父子帧关系。",
    "tf_timing": "保留查询时刻前后的动态变换、消息头与节点接收时间，核对采样间隔和迟到记录。",
    "tf_buffer": "录制侧可计算。补充节点查询返回值、接收顺序、缓存范围与等待耗时，核对日志调用者。",
    "tf_context": "补充实际查询时间、帧对与运动补偿设置。不要使用停车时间代替查询时间。",
    "tf_clock": "核对动态变换消息头、扫描和录制时钟的时间基准及同步依据。",
    "tf_integrity": "核对变换发布者、数据有效性、父帧切换和坐标树拓扑，排查冲突记录。",
}


_MOTION_GAPS = frozenset(
    {
        "incomplete_velocity_chain",
        "unverified_odometry",
        "unconfirmed_motion_transition",
        "incompatible_motion_command",
        "no_unique_boundary",
        "inconsistent_response_time",
    }
)


def capture_plan(
    snapshot: Preflight, run: Investigation, *, from_capture: bool = False
) -> CapturePlan | None:
    decision = run.decision
    if not decision:
        return None
    reason = decision.reason
    # A verified collection task declares its motion chain even without node parameters.
    # Restrict this path to confirmed coverage gaps, never infer a scan or TF binding.
    motion_gap = from_capture and decision.verdict == "inconclusive" and reason in _MOTION_GAPS
    if not motion_gap and not any(e.guidance for e in run.trace.events):
        return None
    rows = {r.tool: r.result for r in run.trace.receipts if not r.cached_from}
    obs = rows.get("inspect_observation")
    tf = rows.get("inspect_tf_chain")
    history = rows.get("inspect_scan_history")
    topics = {b.role: b.topic for b in snapshot.bindings}
    spec = snapshot.deployment
    if not spec or not (motion_gap or spec.investigation or snapshot.parameters):
        raise ValueError("Planning requires an investigation or parameter binding")
    settings = snapshot.parameters.settings if snapshot.parameters else None
    purpose: Purpose
    roles: tuple[Role, ...]
    if reason in INVALID_SOURCE and obs:
        roles = (Role.MONITOR, Role.OBSERVATION)
        if obs.get("configuration") == "limited":
            purpose = "source_attribution"
        elif tf:
            code = tf.get("tf_result")
            if code == "available":
                purpose = "tf_buffer"
                roles += (Role.ROSOUT,)
            elif code in ("missing_context", "invalid_query"):
                purpose = "tf_context"
                roles += (Role.ROSOUT,)
            elif code == "unverified_clock":
                purpose = "tf_clock"
                roles += (Role.TF,)
            elif code in (
                "future_extrapolation",
                "past_extrapolation",
                "sampling_gap",
                "no_common_time",
            ):
                purpose = "tf_timing"
                roles += (Role.TF,)
            else:
                purpose = (
                    "tf_connectivity" if code in ("disconnected", "missing_tf") else "tf_integrity"
                )
                roles += (Role.TF, Role.TF_STATIC)
        elif obs.get("scan") == "stale" or (history and history.get("finding") == "repeated_stamp"):
            purpose = "scan_timing"
        elif "inspect_tf_log" in rows or obs.get("scan") == "fresh":
            purpose = "tf_query"
            roles += (Role.TF, Role.TF_STATIC, Role.ROSOUT)
        else:
            purpose = "scan_delivery"
    elif reason in ("configuration_missing", "configuration_conflict"):
        purpose, roles = "deployment_snapshot", (Role.MONITOR, Role.OBSERVATION, Role.OUTPUT)
    elif reason == "time_not_comparable":
        purpose, roles = "clock_alignment", tuple(topics)
    elif reason in ("navigation_unavailable", "unresolved_goal"):
        purpose, roles = "goal_status", (Role.NAVIGATION, Role.MONITOR)
    elif reason in _MOTION_GAPS:
        purpose, roles = "motion_coverage", spec.control_chain
    elif decision.verdict == "inconclusive":
        purpose, roles = (
            "monitor_context",
            (Role.MONITOR, Role.OBSERVATION, Role.NAVIGATION, Role.OUTPUT),
        )
    else:
        return None

    defaults = {Role.TF: "/tf", Role.TF_STATIC: "/tf_static", Role.ROSOUT: "/rosout"}
    streams: list[Stream] = []
    for role in roles:
        if topic := topics.get(role):
            streams.append(Stream(role=role, topic=topic, origin="manifest"))
        elif role in defaults:
            streams.append(Stream(role=role, topic=defaults[role], origin="suggested"))
        else:
            streams.append(Stream(role=role, topic=None, origin="unmapped"))
    if purpose == "source_attribution" and settings:
        for src in settings.sources:
            if (
                src.enabled
                and int(src.timeout_ns)
                and not any(s.topic == src.topic for s in streams)
            ):
                streams.append(Stream(role="source", topic=src.topic, origin="parameters"))

    anchors = [
        e.sample.log_ns
        for e in snapshot.evidence
        if obs and e.role == Role.MONITOR and e.evidence_id in obs.evidence_ids
    ]
    anchor = anchors[0] if len(anchors) == 1 and snapshot.clock.comparable else None
    start = int(snapshot.window.start_ns)
    if anchor and reason in INVALID_SOURCE and obs:
        # At least the configured timeout, plus one alignment margin.
        raw = obs.get("timeout_ns") or ""
        horizon = max(int(raw) if raw.isdecimal() else 0, 3 * int(run.rules.max_gap_ns))
        age = obs.get("age_ns")
        if age and age.isdecimal():
            horizon = max(horizon, int(age))
        if purpose == "source_attribution" and settings:
            horizon = max([horizon] + [int(s.timeout_ns) for s in settings.sources if s.enabled])
        start = max(0, min(start, int(anchor) - horizon - int(run.rules.alignment_ns)))
    refs = tuple(dict.fromkeys(ref for row in rows.values() for ref in row.evidence_ids))
    return CapturePlan(
        incident_id=snapshot.incident_id,
        run_id=run.trace.run_id,
        input_sha256=snapshot.input_sha256,
        recording_sha256=snapshot.recording_sha256,
        reason=reason,
        purpose=purpose,
        instruction=INSTRUCTIONS[purpose],
        window=Window(start_ns=str(start), end_ns=snapshot.window.end_ns),
        anchor_ns=anchor,
        include_startup=Role.TF_STATIC in roles or purpose == "scan_delivery",
        streams=tuple(streams),
        evidence_ids=refs,
    )
