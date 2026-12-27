"""Read-only, evidence-linked engineering advice in the launch report."""

from html import escape

from nav2_triage.application.monitor_readback import RuntimeReview
from nav2_triage.application.repair_advice import RepairAdvice
from nav2_triage.interfaces.parameter_diff import ms

_TITLE = {
    "offline_candidate": "建议离线验证逐帧时间戳传递",
    "hold_protection": "先复核保护设置变化",
    "request_evidence": "证据不足 · 暂缓修复建议",
    "no_change": "未发现需要修改的依据",
}
_NEED = {
    "incident_configuration": "补齐事发节点的有效参数和监测事件。核对配置冲突。",
    "source_attribution": "同时录制各启用源的输入和分源超时日志。确认触发停车的来源。",
    "monitor_event": "补录监测器状态、导航目标和限速前后的速度指令。确认停车边界。",
    "scan_history": "向前扩展录制窗口。保留重复前一帧和至少三个可解码的同源扫描。",
    "clock_alignment": "校验采集时钟和记录时钟的偏差并排查时间回跳。",
    "delivery_trace": "对齐驱动发送、队列出入和订阅接收时间。区分断流与到达前积压。",
    "tf_chain": "核对事发时传感器到车体的 TF 链及监测器日志。排除变换失败。",
    "launch_binding": "核对事发启动入口、命名空间、来源绑定及参数覆盖顺序。",
    "runtime_drift": "对照实际启动命令、部署参数和动态改参记录。定位读回差异。",
    "deployment_identity": "核实事发设备的部署版本、启动工程提交和构建记录。",
    "incident_readback": "提供与事件同一时基的窗口内节点读数。事后读数只作旁证。",
    "device_identity": "补充工单设备标识并核实读数来自同一台设备。",
    "driver_timestamps": "对齐原始采集时间、帧序号和发布帧头。区分缓存复用与重复发送。",
    "protection_baseline": "核对批准的监测源、超时和停车区域。保留现有保护并独立复测。",
}
_SIGNAL = {
    "repeat_explains_age": "按首帧延迟推算时超时消失",
    "repeat_insufficient": "推算后仍然超时",
    "arrival_gap": "出现超过阈值的到达间隔",
    "clock_regression": "时序回退",
    "missing_anchor": "缺少重复段之前的帧",
    "no_repeat": "未证实连续三帧时间戳重复",
}


def lines(advice: RepairAdvice) -> list[str]:
    result = [_TITLE[advice.status]]
    if advice.protection_fields:
        result.append("需核查字段　" + " / ".join(advice.protection_fields))
    if p := advice.proposal:
        result.extend(
            (
                f"先查 {p.target_source} 在 {p.target_topic} 发布前的采集时间传递。确认缓存复用后再验证逐帧透传原始采集时间的改动。",
                f"保留 {ms(p.keep_timeout_ns)} 超时阈值。禁止以当前时间覆盖过期帧。",
                "验收时用相同输入复现旧版停车并核对新版恢复。另测正常通行、断流、过期帧和障碍物保护。",
            )
        )
    if check := advice.event_check:
        result.append(
            f"停车时距最近到达 {ms(check.arrival_gap_ns)}　扫描年龄 {ms(check.age_ns)}　阈值 {ms(check.timeout_ns)}"
        )
        result.append(f"连续 {check.same_stamp_count} 帧使用相同时间戳　{_SIGNAL[check.result]}")
        if check.modeled_age_ns:
            result.append(
                f"假设重复段各帧保持首帧的传输延迟。推算年龄 {ms(check.modeled_age_ns)}。该数值仅用于筛选假设。"
            )
    return result


def tasks(advice: RepairAdvice) -> list[str]:
    trace = advice.basis.trace if isinstance(advice.basis, RuntimeReview) else advice.basis
    sources = trace.parameters.baseline.review.timeout_sources
    result: list[str] = []
    for key in advice.needs:
        text = _NEED[key]
        if key == "source_attribution" and sources:
            text += " 事发快照中的超时监测源　" + " / ".join(sources)
        result.append(text)
    return result


def summary(advice: RepairAdvice) -> str:
    trace = advice.basis.trace if isinstance(advice.basis, RuntimeReview) else advice.basis
    title, *body = lines(advice)
    notes = "".join(f"<p>{escape(text)}</p>" for text in body)
    pending = "".join(f"<li>{escape(text)}</li>" for text in tasks(advice))
    if pending:
        pending = f"<h3>还需核实</h3><ol>{pending}</ol>"
    anchors = ""
    for item in trace.resolutions:
        if item.field not in advice.protection_fields and not (
            advice.proposal and item.field == f"source.{advice.proposal.target_source}.timeout_ns"
        ):
            continue
        if item.definitions:
            last = item.definitions[-1]
            source = trace.inputs.layers[last.layer - 1]
            anchors += (
                f"<code>{escape(item.key)}　{escape(source.file)} · L{last.line}"
                f"　←　{escape(trace.inputs.launch)} · L{source.launch_line}</code>"
            )
    evidence = ""
    if check := advice.event_check:
        rows = "".join(
            f"<tr><th>#{f.ordinal}</th><td>{f.arrival_ns}</td><td>{f.header_ns}</td><td><code>{f.evidence_id}</code></td></tr>"
            for f in check.frames
        )
        tf = f"<code>TF 日志　{check.tf_log_id}</code>" if check.tf_log_id else ""
        evidence = f"""<details><summary>定位原始证据 · 重复段边界与最近帧</summary>
        <code>Run ID　{trace.parameters.run_id}</code><code>监测事件　{check.event_ns} ns　{check.monitor_id}</code>{tf}
        <table><thead><tr><th>序号</th><th>到达 ns</th><th>帧头 ns</th><th>证据 ID</th></tr></thead>
        <tbody>{rows}</tbody></table></details>"""
    return f"""<section class="revision"><b>修复建议　/　仅供工程师复核</b>
    <h2>{title}</h2>{notes}{anchors}{pending}{evidence}
    <small>{advice.policy}　·　未修改工程、启动节点或批准部署。</small></section>"""
