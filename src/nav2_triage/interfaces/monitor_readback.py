"""Presentation of sampled values, distinct from historical replay and version declarations."""

from datetime import UTC, datetime
from html import escape

from nav2_triage.application.monitor_readback import ParameterRow, RuntimeReview, Scalar
from nav2_triage.interfaces.parameter_diff import ms

_TIMING = {
    "before": "早于事件窗口",
    "after": "晚于事件窗口",
    "overlap": "与窗口部分重叠",
    "within": "采集区间位于窗口内",
    "incomparable": "时钟未对齐 · 不能确认事发值",
}
_MATCH = {"consistent": "声明相符", "conflict": "声明冲突", "unknown": "信息不足"}
_RISK = {
    "longer_source_timeout": "监测源阈值放宽",
    "timeout_disabled": "超时检查关闭",
    "source_disabled": "监测源关闭或缺失",
    "stop_zone_reduced": "停车区保护变化",
}
_STATUS = {
    "same": "相符",
    "different": "值不同",
    "added": "仅运行时",
    "removed": "运行时未列出",
    "unavailable": "无可比值",
}


def _utc(ns: str) -> str:
    seconds, fraction = divmod(int(ns), 1_000_000_000)
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%d %H:%M:%S") + f".{fraction:09d}"


def _value(field: str, value: Scalar) -> str:
    if value is None:
        return "—"
    if field.endswith("_ns"):
        return ms(str(value))
    return escape(str(value))


def _row(row: ParameterRow) -> str:
    values = "".join(
        f"<td>{_value(row.field, v)}</td>" for v in (row.incident, row.launch, row.observed)
    )
    style = "base" if row.status != "same" else ""
    label = _RISK[row.risk] if row.risk else _STATUS[row.status]
    return f'<tr class="{style}"><th>{escape(row.field)}</th>{values}<td>{label}</td></tr>'


def runtime_summary(report: RuntimeReview) -> str:
    sample = report.sample
    focus: list[str] = []
    others: list[str] = []
    for row in report.rows:
        important = (
            row.status != "same" or row.incident != row.launch or row.field.endswith("timeout_ns")
        )
        (focus if important else others).append(_row(row))
    head = "<thead><tr><th>字段</th><th>工单</th><th>启动推算</th><th>节点读回</th><th>启动与读回</th></tr></thead>"
    count = sum(r.status != "same" for r in report.rows)
    return f"""<section class="revision"><b>运行时核查　/　{"需复核" if report.review_required else "所选字段与声明相符"}</b>
    <h2>{len(report.rows)} 项对照　·　{count} 项差异或缺证</h2>
    <p>设备　{escape(sample.device_id)}　·　Jazzy　·　ROS 域 {sample.domain_id}　·　{_TIMING[report.timing]}</p>
    <small>采集 UTC　{_utc(sample.start_unix_ns)} 至 {_utc(sample.end_unix_ns)}</small>
    <p>软件版本　{escape(report.incident_version or "工单未声明")} → {escape(sample.software_version or "采集未声明")}　·　{_MATCH[report.version_declaration]}</p>
    <p>部署提交　{_MATCH[report.commit_declaration]}　·　{sample.deployment_commit or "未声明"}</p>
    <small>设备、版本和部署提交均由操作者填写。节点只返回采样时的参数。读回值不改写下方历史判断。</small>
    <table>{head}<tbody>{"".join(focus)}</tbody></table>
    <details><summary>其他字段 · {len(others)}　/　证据摘要</summary>
    <table>{head}<tbody>{"".join(others)}</tbody></table>
    工单设备　{escape(report.incident_device or "未声明")}<br>事件窗口　{report.incident_clock}
    [{report.incident_window.start_ns}, {report.incident_window.end_ns}) ns<br>
    读回 SHA-256　{report.sample_sha256}</details></section>"""
