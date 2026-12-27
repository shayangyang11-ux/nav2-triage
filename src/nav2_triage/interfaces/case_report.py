"""Portable regression handoff and JUnit presentation."""

from html import escape
from xml.etree import ElementTree as XML

from nav2_triage.application.experiments.regression_case import (
    CaseResult,
    CheckResult,
    RegressionCase,
)

_MODES = {
    "source_review": "历史证据复核",
    "fresh_run": "新一轮仿真",
    "recording_review": "复跑录制复核",
}
ARM_LABELS = {
    "original": "原版复现",
    "candidate": "候选恢复",
    "normal": "正常供数",
    "blackout": "断流保护",
    "delayed": "过期帧保护",
    "obstacle": "障碍物保护",
}
STATUS_LABELS = {
    "passed": "符合",
    "regression": "回归失败",
    "not_reproduced": "未复现",
    "infra_error": "环境错误",
}


def junit(result: CaseResult) -> str:
    return check_junit(
        result.checks,
        f"bridge.{result.mode}.{result.case_id[:12]}",
        {
            "case_id": result.case_id,
            "mode": result.mode,
            "source_sha256": result.source.regression_sha256,
            "observed_sha256": result.observed.regression_sha256,
        },
    )


def check_junit(rows: tuple[CheckResult, ...], suite: str, properties: dict[str, str]) -> str:
    root = XML.Element(
        "testsuite",
        name=suite,
        tests=str(len(rows)),
        failures=str(sum(r.status == "regression" for r in rows)),
        errors=str(sum(r.status == "infra_error" for r in rows)),
        skipped=str(sum(r.status == "not_reproduced" for r in rows)),
    )
    props = XML.SubElement(root, "properties")
    for name, value in properties.items():
        XML.SubElement(props, "property", name=name, value=value)
    for row in rows:
        node = XML.SubElement(root, "testcase", classname=f"bridge.{row.scenario}", name=row.arm)
        if row.status != "passed":
            tag = {"infra_error": "error", "not_reproduced": "skipped", "regression": "failure"}[
                row.status
            ]
            XML.SubElement(node, tag, type=row.status, message=row.reason)
        XML.SubElement(node, "system-out").text = f"mcap_sha256={row.recording_sha256}"
    XML.indent(root)
    return XML.tostring(root, encoding="unicode")


def error_junit(code: str) -> str:
    root = XML.Element(
        "testsuite", name="bridge.input", tests="1", errors="1", failures="0", skipped="0"
    )
    node = XML.SubElement(root, "testcase", classname="bridge", name="evidence")
    XML.SubElement(node, "error", message=code)
    return XML.tostring(root, encoding="unicode")


def render(case: RegressionCase, result: CaseResult, *, folder: str | None = None) -> str:
    trial = case.spec.trial
    title = _MODES[result.mode]
    scope = "独立合成示例" if not trial.approval else "已审核的隔离补丁"
    count = sum(r.status == "passed" for r in result.checks)
    sections: list[str] = []
    for start, label in ((0, "事件时间锚点"), (6, "超时边界与非均匀到达")):
        rows: list[str] = []
        for i in range(start, start + 6):
            check = case.spec.checks[i]
            row = result.checks[i]
            ages = " / ".join(f"{int(v) / 1e6:g}" for v in row.ages_ns) or "—"
            speeds = " / ".join(f"{v:g}" for v in row.speeds_m_s) or "—"
            expected = {
                "invalid_source_stop": "过期停车",
                "forward": "通行",
                "obstacle_stop": "障碍停车",
            }[check.response]
            link = (
                f'<a href="{folder}/captures/trial-{i}.mcap">MCAP</a>'
                if folder
                else row.recording_sha256[:12]
            )
            rows.append(f'''<tr><td>{ARM_LABELS[row.arm]}</td><td>{expected}</td><td>{ages}</td>
            <td>{speeds}</td><td><b class="{row.status}">{STATUS_LABELS[row.status]}</b></td><td>{link}</td></tr>''')
        sections.append(f"""<section><h2>{label}</h2><small>原版与候选共用输入　{case.spec.checks[start].stimulus_sha256}</small>
        <div><table><thead><tr><th>试验</th><th>预期</th><th>扫描年龄 (ms)</th><th>输出 (m/s)</th><th>结论</th><th>证据</th></tr></thead>
        <tbody>{"".join(rows)}</tbody></table></div></section>""")
    source, observed = result.source, result.observed
    note = (
        "本页展示已有录制的复核结果。没有启动新仿真。"
        if result.mode != "fresh_run"
        else "本轮重新启动了 ROS 2 发布节点、Nav2 和 Gazebo。"
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title} · Nav2 Triage</title><style>
body{{max-width:1040px;width:94%;margin:32px auto;background:#eef3f6;color:#173447;font:15px/1.6 system-ui,sans-serif;font-variant-numeric:tabular-nums}}
header,section{{border-radius:14px;padding:22px 26px;margin:16px 0;background:white}}header{{background:#112e43;color:white}}
header small{{color:#87e3cc}}h1,h2,p{{margin:5px 0}}h1{{font-size:25px}}h2{{font-size:19px}}
aside{{float:right;font-size:24px}}div{{overflow:auto}}table{{border-collapse:collapse;width:100%;white-space:nowrap}}
td,th{{border-bottom:1px solid #deeaed;text-align:left;padding:10px}}th,small{{color:#4c6676}}small{{display:block;overflow-wrap:anywhere}}
b{{color:#8c3419}}a,.passed{{color:#006d60}}a{{text-underline-offset:4px}}
@media(max-width:600px){{aside{{float:none}}header,section{{padding:14px}}}}
</style><header><aside>{count} / 12 符合</aside><small>NAV2 TRIAGE　/　REGRESSION CASE</small>
<h1>{title}　·　{scope}</h1><p>{note}</p><small>用例 ID　{case.case_id}</small></header>
<section><h2>保留逐帧采集时间</h2><p>源超时 {trial.timeout_ns / 1e6:g} ms　·　Nav2 {escape(observed.nav2)}　·　Gazebo {escape(observed.gazebo)}</p>
<p>原版应触发停车。候选应恢复通行并保留三项停车保护。两次采样都必须符合预期。</p>
<a href="case.json">用例草案</a>　<a href="case-result.json">核对结果</a>　<a href="junit.xml">JUnit</a></section>
{"".join(sections)}
<section><h2>证据追溯</h2><small>来源回执　{source.regression_sha256}</small>
<small>本次回执　{observed.regression_sha256}</small><small>基线源码　{trial.before_sha256}</small>
<small>候选源码　{trial.after_sha256}</small>
<p>仅覆盖合成扫描和单刚体仿真。用例草案不授予代码执行或部署权限。</p></section></html>"""
