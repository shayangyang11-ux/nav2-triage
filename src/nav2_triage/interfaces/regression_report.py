"""Standalone, script-free review and CI reports. Never export the raw timelines."""

from html import escape
from pathlib import Path
from xml.etree import ElementTree as XML

from nav2_triage.application.experiments.suite import Outcome, RegressionReport

_LABELS = {
    "passed": "通过",
    "regression": "回归失败",
    "infra_error": "环境错误",
    "not_reproduced": "未复现",
}
_GOALS = {
    "recover": "重复时间戳",
    "fresh": "阈值边界",
    "gap": "持续断流",
    "late": "到达时已超时",
    "mixed": "混合异常",
}
_PATTERNS = {
    "arrival_gap": "断流",
    "late_on_arrival": "到达迟滞",
    "repeated_header": "重复",
    "clock_regression": "时钟回退",
    "unresolved": "待查",
}


def _junit(report: RegressionReport) -> XML.Element:
    rows = report.cases
    root = XML.Element(
        "testsuite",
        name="scan_freshness",
        tests=str(len(rows)),
        failures=str(sum(r.status == "regression" for r in rows)),
        errors=str(sum(r.status == "infra_error" for r in rows)),
        skipped=str(sum(r.status == "not_reproduced" for r in rows)),
    )
    for row in rows:
        node = XML.SubElement(root, "testcase", classname="timing." + row.goal, name=row.name)
        if row.status != "passed":
            tag = {"infra_error": "error", "regression": "failure", "not_reproduced": "skipped"}[
                row.status
            ]
            XML.SubElement(node, tag, type=row.status, message=row.reason).text = ", ".join(
                row.changed
            )
    return root


def _row(row: Outcome) -> str:
    value = row.observed
    start = f"<tr><td><strong>{escape(row.name)}</strong><small>{_GOALS[row.goal]}</small></td>"
    if value:
        first, last = value.original.stale_ticks, value.candidate.stale_ticks
        remaining = " · ".join(f"{_PATTERNS[k]} {v}" for k, v in value.after.items()) or "无"
        start += f"""<td>{first} → {last}<small>共 {value.original.ticks} 个采样点</small></td>
<td>{remaining}</td><td>{value.normal.stale_ticks} / {value.blackout.stale_ticks}</td>"""
    else:
        start += '<td colspan="3">未取得完整结果</td>'
    diff = ""
    if row.changed and row.expected and value:
        left, right = row.expected.model_dump(), value.model_dump()
        items = "".join(
            f"<h4>{escape(key)}</h4>基线 <code>{escape(str(left[key]))}</code><br>本次 <code>{escape(str(right[key]))}</code>"
            for key in row.changed
        )
        diff = f'<tr><td colspan="5"><details open><summary>变更字段</summary>{items}</details></td></tr>'
    return (
        start
        + f'<td><b class="{row.status}">{_LABELS[row.status]}</b><small>{escape(row.reason)}</small></td></tr>'
        + diff
    )


def render(report: RegressionReport) -> str:
    count = sum(r.status == "passed" for r in report.cases)
    mode = (
        f"{report.reference_version} → {report.version}"
        if report.reference_version
        else f"采集基线 · {report.version}"
    )
    source = ""
    if prior := report.reproduction:
        environment = "相同" if prior.same_environment else "不同或不可用"
        worker = "相同" if prior.same_worker else "不同或不可用"
        source = f"""<section><strong>复跑来源　{escape(prior.prior_version)}</strong>
　执行环境{environment}　·　数值内核{worker}<br>上一份报告 SHA-256　<code>{prior.prior_sha256}</code>
<small>本次执行 {prior.execution_id}　·　人员独立性需另行确认</small></section>"""
    guard = report.engine.sandbox if report.engine else None
    limits = f"{guard.backend} / {guard.architecture}" if guard else "不可用"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>扫描时效回归 · Nav2 Triage</title>
<style>
body{{background:#f1f5f8;color:#142e43;font:15px/1.6 system-ui,sans-serif;margin:0}}
main{{max-width:1050px;margin:4vh auto;padding:1rem}}
header,section{{border-radius:14px;margin:16px 0;padding:22px;background:white;border:1px solid #dde6eb}}
header{{background:#132f42;color:#edf8ff;border:0}}h1{{margin:10px 0}}
aside{{float:right;text-align:right}}aside strong{{font-size:28px;display:block}}
table{{width:100%;text-align:left;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}}
th,td{{padding:13px 10px;border-bottom:1px solid #e0e7ec}}th,small,footer{{color:#526a7c}}
small{{display:block}}section{{overflow:auto}}b{{padding:3px 9px;border-radius:6px;background:#ffe6e0;color:#9d2c19}}
.passed{{background:#d5f6eb;color:#076555}}.not_reproduced{{background:#ffefce;color:#805514}}
details,code{{white-space:normal;overflow-wrap:anywhere}}summary{{cursor:pointer}}
</style><main><header><aside><strong>{count} / {len(report.cases)}</strong>
<b class="{report.status}">{_LABELS[report.status]}</b></aside>NAV2 TRIAGE　 /　 TIMING
<h1>扫描时效回归</h1>{escape(mode)}　·　{escape(limits)}</header>{source}
<section><table><thead><tr><th>场景</th><th>超时点 · 原始 → 调整</th><th>调整后保留</th>
<th>正常 / 断流对照</th><th>判定</th></tr></thead><tbody>
{"".join(_row(r) for r in report.cases)}</tbody></table></section>
<p>仅验证离线时间模型。调整仅作用于重复时间戳的输入副本。断流和迟到引起的超时应当保留。通过不代表实车已修复。</p>
<footer>用例 SHA-256　<code>{report.suite_sha256}</code><br>
基线 SHA-256　<code>{report.reference_sha256 or "首次采集"}</code></footer></main></html>"""


def export(report: RegressionReport, output: Path) -> None:
    def write(name: str, text: str) -> None:
        with (output / name).open("x", encoding="utf-8", newline="\n") as file:
            file.write(text + "\n")

    write("report.json", report.model_dump_json(indent=2))
    write("junit.xml", XML.tostring(_junit(report), encoding="unicode"))
    write("index.html", render(report))
    if report.status == "passed" and report.reference_sha256 is None:
        write("reference.json", report.snapshot().model_dump_json(indent=2))
