"""Portable, read-only view of the supported monitor settings and their diagnostic impact."""

from decimal import Decimal
from html import escape

from nav2_triage.application.parameter_diff import Assessment, ParameterDiff, Value

IMPACT = {
    "unresolved": "配置缺失或与证据冲突",
    "decision_changed": "停车判断改变",
    "observation_changed": "扫描时效判断改变",
    "review_changed": "配置核查结果改变",
    "settings_changed": "参数有变化 · 本次判断相同",
    "same_supported_settings": "已支持的参数一致",
}
ATTENTION = {
    "check_evidence": "补核配置与现场证据",
    "stop_zone_removed": "原停车区域不再列为有效停车区",
    "timeout_coverage_reduced": "原超时监测源不再参与超时检查",
    "source_mapping_changed": "扫描来源映射发生变化",
    "longer_scan_timeout": "扫描超时阈值放宽",
}
VERDICT = {
    "no_stop_observed": "未观测到停车",
    "expected_stop": "符合保护停车",
    "boundary_localized": "仅定位到停车边界",
    "mechanism_supported": "证据支持停车机制",
    "inconclusive": "证据不足",
}
ORIGIN = {"explicit": "显式设置", "inherited": "继承节点", "default": "版本默认"}


def ms(ns: str | None) -> str:
    return "—" if ns is None else f"{Decimal(ns) / 1_000_000:f} ms"


def cell(field: str, entry: Value | None) -> str:
    if entry is None:
        return "未列出"
    text = ms(str(entry.value)) if field.endswith("_ns") else str(entry.value)
    if entry.value in (None, ""):
        text = "空"
    line = f" · L{entry.line}" if entry.line else ""
    return f"{escape(text)}<small>{ORIGIN[entry.origin]}{line}</small>"


def panel(label: str, side: Assessment) -> str:
    review, obs = side.review, side.observation
    issues = " / ".join(f"{i.code} ({i.setting})" for i in review.issues)
    return f"""<article><b>{label}</b><h2>{VERDICT[side.decision.verdict]}</h2>
    <code>{escape(side.decision.reason)}</code>
    <p>扫描年龄 {ms(obs.scan_age_ns)}　阈值 {ms(review.timeout_ns)}　{obs.state}</p>
    <p>选中源 {escape(review.selected_source or "—")}　超时监测源 {escape(", ".join(review.timeout_sources) or "—")}</p>
    <small>{review.status}　{escape(issues)}</small></article>"""


def render(
    diff: ParameterDiff,
    *,
    project_summary: str = "",
    source_sections: str = "",
    launch: bool = False,
    runtime: bool = False,
) -> str:
    title = "工程版本对照" if project_summary else "配置差异"
    category = "PROJECT DIFF" if project_summary else "CONFIGURATION DIFF"
    candidate = "候选配置"
    hint = "行号指向 YAML 值。"
    if launch:
        title, category = "启动参数追溯", "LAUNCH TRACE"
        candidate = "启动声明推算"
        hint = "B 的行号和输入摘要对应下方来源链。"
    rows = "".join(
        f"<tr><th>{escape(c.field)}</th><td>{cell(c.field, c.before)}</td>"
        f"<td>{cell(c.field, c.after)}</td></tr>"
        for c in diff.changes
    )
    if not rows:
        note = "缺少可比配置" if diff.impact == "unresolved" else "已支持的字段没有变化"
        rows = f'<tr><td colspan="3">{note}</td></tr>'
    flags = " · ".join(ATTENTION[f] for f in diff.attention)
    heading = IMPACT[diff.impact]
    if runtime:
        title, category = "节点参数核查", "RUNTIME REVIEW"
        heading = "工单、启动声明与节点读回"
        flags = "工单与启动声明　·　" + " · ".join(filter(None, (IMPACT[diff.impact], flags)))
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title} · Nav2 Triage</title><style>
body{{max-width:1120px;width:92%;margin:4vw auto;color:#193348;background:#f2f6f8;
font:15px/1.65 system-ui,sans-serif;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}}
header,article,section,details{{background:white;border:1px solid #d9e4e8;padding:20px;border-radius:12px}}
header{{background:#16334a;color:white}}header b{{color:#79ead6;letter-spacing:2px}}
h1,h2{{margin:.3em 0}}h1{{font-size:27px}}h2{{font-size:20px}}
main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(360px,100%),1fr));gap:14px;margin:14px 0}}
b{{color:#007165}}p{{margin:6px 0}}strong{{color:#ffd299;display:block}}
section{{overflow:auto}}table{{width:100%;border-collapse:collapse;text-align:left;min-width:600px}}
td,th{{padding:10px;border-bottom:1px solid #dce5eb;max-width:280px}}thead{{background:#eef4f8}}
small,code,details{{font-size:13px;color:#506779;display:block}}details{{margin-top:14px}}
.revision{{margin-top:14px}}.revision code{{white-space:pre-wrap;tab-size:4}}
.revision td:first-child{{width:90px;white-space:nowrap}}.revision td:last-child{{width:160px}}
.base{{background:#fff1eb}}.candidate{{background:#e2f5ed}}.revision th{{text-align:left}}
</style><header><b>NAV2 TRIAGE　 /　 {category}</b>
<h1>{heading}</h1>{escape(diff.incident_id)}　 ·　{escape(diff.node)}　 ·　同一录制　 ·　只读分析
<strong>{flags}</strong></header>
{project_summary}
<main>{panel("A　工单快照", diff.baseline)}{panel("B　" + candidate, diff.candidate)}</main>
<section><table><thead><tr><th>规范化字段</th><th>工单快照</th><th>{candidate}</th></tr></thead>
<tbody>{rows}</tbody></table>
<p>{hint}时间字段统一显示为毫秒。仅比较已支持的监测参数。</p>
<small>历史重算只说明现有证据的解释变化。没有运行候选配置。不能据此确认修复或批准部署。</small></section>
{source_sections}
<details><summary>核对规则和 SHA-256</summary>规则　{diff.rules.version}　对齐容差　{ms(diff.rules.alignment_ns)}<br>MCAP　{diff.recording_sha256}<br>
A　{diff.baseline.file_sha256}<br>B　{diff.candidate.file_sha256}</details></html>"""
